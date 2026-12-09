from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import Any

from scribeforge.workers.protocol import (
    block_document,
    canonical_block_label,
    reported_direction,
    result_document,
    run_engine_command,
)

PARSE_TIER = "basic"


def build_command(image: str, output_dir: Path) -> list[str]:
    return [
        "mineru-kit",
        "parse",
        image,
        "-o",
        str(output_dir),
        "-f",
        "middle_json",
        "--tier",
        PARSE_TIER,
    ]


def _box(raw: Any) -> list[float]:
    """Clamp a normalized MinerU block bbox into a constructible page box.

    MinerU emits block boxes in normalized page coordinates, but a block flush
    against the trim (or a page whose margins the scanner cropped) can come back
    slightly outside 0..1. Clamping keeps that evidence usable instead of
    failing the page on an otherwise valid detection.
    """

    if not isinstance(raw, list) or len(raw) != 4:
        raise ValueError("MinerU block is missing a normalized bbox")
    x1, y1, x2, y2 = (min(max(float(value), 0.0), 1.0) for value in raw)
    return [x1, y1, max(x2 - x1, 0.0), max(y2 - y1, 0.0)]


def _page_blocks(raw: Any) -> list[Any]:
    if not isinstance(raw, dict):
        raise TypeError("unexpected MinerU JSON output")
    pages = raw.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("MinerU output has no pages")
    page = pages[0]
    if not isinstance(page, dict):
        raise TypeError("MinerU page must be an object")
    blocks = page.get("blocks")
    if not isinstance(blocks, list):
        raise TypeError("MinerU page blocks must be a list")
    return blocks


def _item_box(item: dict[str, Any], fallback: list[float]) -> list[float]:
    """Prefer a content item's own bbox, else fall back to the block bbox.

    MinerU 4 reports a paragraph bbox for the block; some tiers also attach a
    bbox to each content item. Using the item bbox when it exists gives real
    line-level geometry, which alignment and review crops depend on.
    """

    raw = item.get("bbox")
    if isinstance(raw, list) and len(raw) == 4:
        return _box(raw)
    return fallback


class MinerUStructureError(TypeError):
    """Unsupported middle-JSON structure; path identifies the offending value."""

    def __init__(self, path: str, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(f"MinerU structure error at {path}: {reason}")


def _inline_text(value: Any, path: str) -> str:
    """Read a typed inline span tree without coercing or inventing separators.

    MinerU 4.0.12's DocVortex schema uses text/code/equation spans and
    hyperlinks whose content is another span list. A nested text block is a
    paragraph, not a collection of visual OCR lines.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_inline_text(item, f"{path}[{index}]") for index, item in enumerate(value))
    if isinstance(value, dict):
        kind = value.get("type")
        if kind not in {"text", "hyperlink", "equation_inline", "code_inline"}:
            raise MinerUStructureError(path, f"unsupported inline type {kind!r}")
        if "content" not in value or value["content"] is None:
            raise MinerUStructureError(path + ".content", "missing inline content")
        return _inline_text(value["content"], path + ".content")
    raise MinerUStructureError(path, f"unsupported inline value {type(value).__name__}")


def _nested_blocks(
    block: dict[str, Any], path: str, fallback: list[float] | None = None
) -> list[dict[str, Any]]:
    """Expand index/list containers in source order, retaining leaf geometry."""
    kind = block.get("type")
    if kind not in {"index", "list"}:
        if fallback is not None and block.get("bbox") is None:
            block = {**block, "bbox": fallback}
        return [block]
    content = block.get("content")
    if not isinstance(content, list):
        raise MinerUStructureError(path + ".content", "container must contain a list")
    box = block.get("bbox") if block.get("bbox") is not None else fallback
    output: list[dict[str, Any]] = []
    for index, child in enumerate(content):
        if not isinstance(child, dict):
            raise MinerUStructureError(f"{path}.content[{index}]", "block must be an object")
        child_path = f"{path}.content[{index}]"
        if child.get("type") in {"text", "ref_text", "doc_title", "paragraph_title"}:
            content_value = child.get("content")
            if not isinstance(content_value, list):
                raise MinerUStructureError(child_path + ".content", "inline content must be a list")
            # The children here are inline spans, not individual visual lines.
            child = {
                **child,
                "content": [
                    {
                        "type": "text",
                        "content": _inline_text(content_value, child_path + ".content"),
                    }
                ],
            }
        output.extend(_nested_blocks(child, child_path, box))
    return output


def extract_page(raw: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Flatten MinerU middle-JSON into the contract v2 lines and blocks.

    MinerU groups visual lines into blocks and labels each block. Those labels
    (title, footnote, header, footer, figure, table) are the evidence the
    downstream layers need to drop page furniture, recognise chapter headings
    and keep figures out of the text layer, so they are preserved here instead
    of being flattened away.
    """

    lines: list[dict[str, Any]] = []
    reported_blocks: list[dict[str, Any]] = []
    flattened: list[dict[str, Any]] = []
    for index, block in enumerate(_page_blocks(raw)):
        if not isinstance(block, dict):
            raise MinerUStructureError(f"pages[0].blocks[{index}]", "block must be an object")
        flattened.extend(_nested_blocks(block, f"pages[0].blocks[{index}]"))
    for block_index, block in enumerate(flattened):
        content = block.get("content")
        block_label = canonical_block_label(block.get("type"))
        if content is None:
            # Figure/table blocks often contain an image rather than text.
            # Preserve the region rather than silently dropping it; a missing
            # box is an error, not permission to fabricate coordinates.
            if block_label in {"figure", "table"}:
                box = _box(block.get("bbox"))
                reported_blocks.append(block_document(block_label, box, len(lines), len(lines)))
                continue
            raise MinerUStructureError(
                f"pages[0].blocks[flattened:{block_index}].content",
                "missing text content cannot be interpreted as a blank page",
            )
        if not isinstance(content, list):
            raise TypeError("MinerU block content must be a list")

        block_box = _box(block.get("bbox"))
        start = len(lines)
        for item in content:
            if not isinstance(item, dict):
                raise MinerUStructureError(
                    f"pages[0].blocks[flattened:{block_index}].content", "item must be an object"
                )
            kind = item.get("type")
            if kind == "image" and block_label == "figure":
                # Legacy figure reference; the figure region is retained below.
                continue
            if kind in {"image_body", "table_body", "chart_body"}:
                # A nonempty HTML/table body cannot be represented faithfully as
                # OCR lines. Fail closed rather than silently discard it.
                if item.get("content") not in (None, ""):
                    raise MinerUStructureError(
                        f"pages[0].blocks[flattened:{block_index}].content",
                        f"{kind} payload cannot be represented by OCR line contract",
                    )
                continue
            if kind not in {"text", "hyperlink", "code_inline", "equation_inline"}:
                raise MinerUStructureError(
                    f"pages[0].blocks[flattened:{block_index}].content",
                    f"unsupported item type {kind!r}",
                )
            text = item.get("content")
            if not isinstance(text, str):
                text = _inline_text(text, f"pages[0].blocks[flattened:{block_index}].content")
            entry: dict[str, Any] = {
                "text": text,
                "box": _item_box(item, block_box),
                # MinerU middle-JSON supplies line/item boxes and scores, but no
                # native token geometry. Do not mislabel a line box as a token.
                "tokens": None,
            }
            score = item.get("score")
            if isinstance(score, (int, float)) and not isinstance(score, bool):
                entry["confidence"] = min(max(float(score), 0.0), 1.0)
            lines.append(entry)
        if len(lines) > start or block_label in {"figure", "table"}:
            reported_blocks.append(block_document(block_label, block_box, start, len(lines)))
    return lines, reported_blocks


def extract_lines(raw: Any) -> list[dict[str, Any]]:
    """Flatten MinerU middle-JSON into the worker line contract only."""

    lines, _blocks = extract_page(raw)
    return lines


def _version(raw: Any) -> str:
    if isinstance(raw, dict):
        metadata = raw.get("metadata")
        if isinstance(metadata, dict):
            producer = metadata.get("producer")
            if isinstance(producer, dict):
                version = producer.get("version")
                if isinstance(version, str) and version.strip():
                    return version
    return "4.x"


def _result_path(output_dir: Path, image: str) -> Path:
    expected = output_dir / f"{Path(image).stem}.json"
    if expected.is_file():
        return expected
    candidates = sorted(output_dir.glob("*.json"))
    if len(candidates) != 1:
        raise FileNotFoundError(f"unexpected MinerU output: {output_dir}")
    return candidates[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--page-index", required=True, type=int)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="scribeforge-mineru-") as tmp:
        output_dir = Path(tmp)
        # The adapter captures this worker's stderr into a bounded, disk-backed
        # log. Inherit that stream so MinerU diagnostics stay bounded instead of
        # accumulating unbounded ``capture_output`` bytes in worker memory.
        run_engine_command(build_command(args.image, output_dir))
        raw_bytes = _result_path(output_dir, args.image).read_bytes()
        try:
            raw = json.loads(raw_bytes)
            lines, blocks = extract_page(raw)
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            # Keep the exact input on failure, outside the temporary output dir.
            # A private directory avoids overwriting an earlier attempt. It may
            # contain sensitive book text; the operator owns its cleanup.
            evidence_dir = Path(mkdtemp(prefix="scribeforge-mineru-failed-"))
            evidence = evidence_dir / "middle.json"
            with evidence.open("xb") as handle:
                handle.write(raw_bytes)
            digest = hashlib.sha256(raw_bytes).hexdigest()
            raise RuntimeError(
                f"MinerU JSON parse failed on page_index={args.page_index}; "
                f"sha256={digest}; evidence={os.fspath(evidence)}; "
                f"{type(exc).__name__}: {exc}"
            ) from exc
    sys.stdout.buffer.write(
        (
            json.dumps(
                result_document(
                    "mineru",
                    _version(raw),
                    args.page_index,
                    lines,
                    blocks=blocks,
                    direction=reported_direction(
                        raw.get("direction") if isinstance(raw, dict) else None
                    ),
                ),
                ensure_ascii=False,
            )
            + "\n"
        ).encode("utf-8")
    )
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()

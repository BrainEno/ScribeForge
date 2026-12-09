from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from scribeforge.workers.protocol import (
    block_document,
    canonical_block_label,
    reported_direction,
    result_document,
    run_engine_command,
)

PARSE_TIER = "basic"

# MinerU 4 middle-JSON uses structured inline spans. A text item's ``content``
# can therefore be a string, a list of spans, or a nested span object. These are
# the span discriminators that carry visible text; unknown discriminators are
# retained in diagnostics instead of being coerced or silently discarded.
_TEXT_INLINE_TYPES = frozenset(
    {"text", "equation_inline", "code_inline", "hyperlink", "phonetic", "md"}
)
_NON_TEXT_BLOCK_LABELS = frozenset({"figure", "table"})
_MINERU_BLOCK_TYPES = frozenset(
    {
        "text",
        "ref_text",
        "doc_title",
        "paragraph_title",
        "header",
        "footer",
        "page_number",
        "aside_text",
        "page_footnote",
        "image",
        "image_body",
        "image_caption",
        "image_footnote",
        "table",
        "table_body",
        "table_caption",
        "table_footnote",
        "chart",
        "chart_body",
        "chart_caption",
        "chart_footnote",
        "code",
        "code_body",
        "code_caption",
        "code_footnote",
        "algorithm_body",
        "equation",
        "list",
        "index",
    }
)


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


def _value_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return type(value).__name__


def _diagnostic(
    code: str,
    *,
    severity: str,
    path: str,
    block_index: int,
    block_type: str,
    value: Any,
    message: str,
) -> dict[str, Any]:
    """Build a JSON-safe diagnostic that retains the unrecognised raw value."""

    return {
        "code": code,
        "severity": severity,
        "path": path,
        "block_index": block_index,
        "block_type": block_type,
        "value_type": _value_type(value),
        "raw": value,
        "message": message,
    }


def _collect_text(
    value: Any,
    *,
    path: str,
    block_index: int,
    block_type: str,
    diagnostics: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    """Recursively collect visible text without coercing unsupported values.

    Lists are inline-span sequences and are concatenated in source order. The
    returned paths identify every contributing leaf so callers can trace the
    emitted line back to the unmodified middle-JSON.
    """

    if isinstance(value, str):
        return value, [path]
    if isinstance(value, list):
        parts: list[str] = []
        paths: list[str] = []
        for index, child in enumerate(value):
            text, child_paths = _collect_text(
                child,
                path=f"{path}[{index}]",
                block_index=block_index,
                block_type=block_type,
                diagnostics=diagnostics,
            )
            parts.append(text)
            paths.extend(child_paths)
        return "".join(parts), paths
    if isinstance(value, dict):
        item_type = value.get("type")
        if item_type is not None and not isinstance(item_type, str):
            diagnostics.append(
                _diagnostic(
                    "unsupported_item_type",
                    severity="error",
                    path=path,
                    block_index=block_index,
                    block_type=block_type,
                    value=value,
                    message="MinerU item type must be a string when present",
                )
            )
            return "", []
        if isinstance(item_type, str) and item_type not in _TEXT_INLINE_TYPES:
            diagnostics.append(
                _diagnostic(
                    "unknown_item_type",
                    severity="error",
                    path=path,
                    block_index=block_index,
                    block_type=block_type,
                    value=value,
                    message="MinerU item type has no supported text extractor",
                )
            )
            return "", []
        if "content" in value:
            return _collect_text(
                value["content"],
                path=f"{path}.content",
                block_index=block_index,
                block_type=block_type,
                diagnostics=diagnostics,
            )
        for key in ("text", "latex"):
            candidate = value.get(key)
            if isinstance(candidate, str):
                return candidate, [f"{path}.{key}"]
        diagnostics.append(
            _diagnostic(
                "unsupported_dict",
                severity="error",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=value,
                message="MinerU object has no recognized text field",
            )
        )
        return "", []
    if value is None:
        diagnostics.append(
            _diagnostic(
                "null_content",
                severity="warning",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=value,
                message="MinerU text content is null",
            )
        )
        return "", []
    diagnostics.append(
        _diagnostic(
            "unsupported_content_type",
            severity="error",
            path=path,
            block_index=block_index,
            block_type=block_type,
            value=value,
            message="MinerU content must be a string, list, object, or null",
        )
    )
    return "", []


def _extract_item(
    item: Any,
    *,
    path: str,
    fallback_box: list[float],
    block_index: int,
    block_type: str,
    lines: list[dict[str, Any]],
    diagnostics: list[dict[str, Any]],
) -> None:
    """Extract one logical line/item, recursively joining its inline spans."""

    diagnostic_start = len(diagnostics)
    if item is None:
        diagnostics.append(
            _diagnostic(
                "null_item",
                severity="warning",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=item,
                message="MinerU content item is null",
            )
        )
        return
    if isinstance(item, str):
        text = item
        source_paths = [path]
        source_type = None
        source_bbox = None
        score = None
        box = fallback_box
    elif isinstance(item, list):
        text, source_paths = _collect_text(
            item,
            path=path,
            block_index=block_index,
            block_type=block_type,
            diagnostics=diagnostics,
        )
        source_type = None
        source_bbox = None
        score = None
        box = fallback_box
    elif isinstance(item, dict):
        source_type = item.get("type")
        if source_type is not None and not isinstance(source_type, str):
            diagnostics.append(
                _diagnostic(
                    "unsupported_item_type",
                    severity="error",
                    path=path,
                    block_index=block_index,
                    block_type=block_type,
                    value=item,
                    message="MinerU item type must be a string when present",
                )
            )
            return
        if isinstance(source_type, str) and source_type not in _TEXT_INLINE_TYPES:
            diagnostics.append(
                _diagnostic(
                    "unknown_item_type",
                    severity="error",
                    path=path,
                    block_index=block_index,
                    block_type=block_type,
                    value=item,
                    message="MinerU item type has no supported text extractor",
                )
            )
            return
        if "content" not in item:
            diagnostics.append(
                _diagnostic(
                    "missing_content",
                    severity="error",
                    path=path,
                    block_index=block_index,
                    block_type=block_type,
                    value=item,
                    message="MinerU text item has no content field",
                )
            )
            return
        text, source_paths = _collect_text(
            item["content"],
            path=f"{path}.content",
            block_index=block_index,
            block_type=block_type,
            diagnostics=diagnostics,
        )
        raw_bbox = item.get("bbox")
        source_bbox = raw_bbox if isinstance(raw_bbox, list) else None
        box = _item_box(item, fallback_box)
        score = item.get("score")
    else:
        diagnostics.append(
            _diagnostic(
                "unsupported_item_type",
                severity="error",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=item,
                message="MinerU content item must be a string, list, object, or null",
            )
        )
        return

    if text == "":
        if len(diagnostics) == diagnostic_start:
            diagnostics.append(
                _diagnostic(
                    "empty_text",
                    severity="info",
                    path=path,
                    block_index=block_index,
                    block_type=block_type,
                    value=item,
                    message="MinerU text item contains no visible characters",
                )
            )
        return

    entry: dict[str, Any] = {
        "text": text,
        "box": box,
        # MinerU middle-JSON supplies line/item boxes and scores, but no native
        # token geometry. Do not mislabel a line box as a token.
        "tokens": None,
        "reading_order": len(lines),
        "source_paths": source_paths,
        "source_path": source_paths[0] if source_paths else path,
    }
    if source_type is not None:
        entry["source_type"] = source_type
    if source_bbox is not None:
        entry["source_bbox"] = source_bbox
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        entry["confidence"] = min(max(float(score), 0.0), 1.0)
    lines.append(entry)


def _is_nested_block(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    item_type = item.get("type")
    if not isinstance(item_type, str):
        return False
    if item_type == "text":
        return "index" in item and "content" in item
    return item_type in _MINERU_BLOCK_TYPES


def _next_reading_order(counter: list[int]) -> int:
    value = counter[0]
    counter[0] += 1
    return value


def _block_entry(
    block: dict[str, Any],
    *,
    path: str,
    label: str,
    box: list[float],
    line_start: int,
    line_end: int,
    reading_order: int,
    preserve_raw_content: bool,
) -> dict[str, Any]:
    entry = block_document(label, box, line_start, line_end)
    source_type = block.get("type")
    if isinstance(source_type, str):
        entry["source_type"] = source_type
    source_index = block.get("index")
    if isinstance(source_index, int) and not isinstance(source_index, bool):
        entry["source_index"] = source_index
    if isinstance(block.get("bbox"), list):
        entry["source_bbox"] = block["bbox"]
    entry["reading_order"] = reading_order
    entry["source_path"] = path
    if preserve_raw_content and "content" in block:
        entry["raw_content"] = block["content"]
    return entry


def _append_inline_block(
    *,
    path: str,
    box: list[float],
    line_start: int,
    lines: list[dict[str, Any]],
    reported_blocks: list[dict[str, Any]],
    counter: list[int],
) -> None:
    if len(lines) == line_start:
        return
    entry = block_document("text", box, line_start, len(lines))
    entry["source_type"] = "text"
    entry["reading_order"] = _next_reading_order(counter)
    entry["source_path"] = path
    reported_blocks.append(entry)


def _extract_block(
    block: dict[str, Any],
    *,
    path: str,
    fallback_box: list[float] | None,
    lines: list[dict[str, Any]],
    reported_blocks: list[dict[str, Any]],
    diagnostics: list[dict[str, Any]],
    counter: list[int],
) -> None:
    raw_bbox = block.get("bbox")
    box = _box(raw_bbox) if raw_bbox is not None else fallback_box
    if box is None:
        raise ValueError("MinerU block is missing a normalized bbox")

    source_type = block.get("type")
    label = canonical_block_label(source_type)
    reading_order = _next_reading_order(counter)
    source_index = block.get("index")
    block_index = (
        source_index
        if isinstance(source_index, int) and not isinstance(source_index, bool)
        else reading_order
    )
    if label == "unknown":
        diagnostics.append(
            _diagnostic(
                "unknown_block_type",
                severity="warning",
                path=path,
                block_index=block_index,
                block_type=label,
                value=source_type,
                message="MinerU block type has no canonical structural label",
            )
        )

    if "content" not in block:
        diagnostics.append(
            _diagnostic(
                "missing_content",
                severity="error",
                path=f"{path}.content",
                block_index=block_index,
                block_type=label,
                value=None,
                message="MinerU block has no content field",
            )
        )
        reported_blocks.append(
            _block_entry(
                block,
                path=path,
                label=label,
                box=box,
                line_start=len(lines),
                line_end=len(lines),
                reading_order=reading_order,
                preserve_raw_content=False,
            )
        )
        return

    content = block["content"]
    if content is None:
        if label not in _NON_TEXT_BLOCK_LABELS:
            diagnostics.append(
                _diagnostic(
                    "null_content",
                    severity="warning",
                    path=f"{path}.content",
                    block_index=block_index,
                    block_type=label,
                    value=None,
                    message="MinerU text block content is null",
                )
            )
        reported_blocks.append(
            _block_entry(
                block,
                path=path,
                label=label,
                box=box,
                line_start=len(lines),
                line_end=len(lines),
                reading_order=reading_order,
                preserve_raw_content=True,
            )
        )
        return

    if label in _NON_TEXT_BLOCK_LABELS:
        # Visual bodies are evidence, not readable body text. Nested captions
        # and footnotes are separate structural children and remain extractable.
        reported_blocks.append(
            _block_entry(
                block,
                path=path,
                label=label,
                box=box,
                line_start=len(lines),
                line_end=len(lines),
                reading_order=reading_order,
                preserve_raw_content=True,
            )
        )
        if isinstance(content, list):
            for item_index, item in enumerate(content):
                if _is_nested_block(item):
                    # The visual parent's raw_content already retains its body.
                    # Do not duplicate an image/table body as a second empty
                    # region; annotations such as captions remain independent.
                    if canonical_block_label(item.get("type")) == label:
                        continue
                    _extract_block(
                        item,
                        path=f"{path}.content[{item_index}]",
                        fallback_box=box,
                        lines=lines,
                        reported_blocks=reported_blocks,
                        diagnostics=diagnostics,
                        counter=counter,
                    )
        return

    if isinstance(content, list):
        if not content:
            diagnostics.append(
                _diagnostic(
                    "empty_content",
                    severity="info",
                    path=f"{path}.content",
                    block_index=block_index,
                    block_type=label,
                    value=content,
                    message="MinerU text block content is an empty list",
                )
            )
            reported_blocks.append(
                _block_entry(
                    block,
                    path=path,
                    label=label,
                    box=box,
                    line_start=len(lines),
                    line_end=len(lines),
                    reading_order=reading_order,
                    preserve_raw_content=True,
                )
            )
            return

        if any(_is_nested_block(item) for item in content):
            # A container block is retained as an empty structural parent. Its
            # children carry the readable line ranges, so a table parent cannot
            # accidentally hide a caption from the text layer.
            reported_blocks.append(
                _block_entry(
                    block,
                    path=path,
                    label=label,
                    box=box,
                    line_start=len(lines),
                    line_end=len(lines),
                    reading_order=reading_order,
                    preserve_raw_content=True,
                )
            )
            inline_start = len(lines)
            for item_index, item in enumerate(content):
                if _is_nested_block(item):
                    _append_inline_block(
                        path=f"{path}.content[{item_index}]",
                        box=box,
                        line_start=inline_start,
                        lines=lines,
                        reported_blocks=reported_blocks,
                        counter=counter,
                    )
                    _extract_block(
                        item,
                        path=f"{path}.content[{item_index}]",
                        fallback_box=box,
                        lines=lines,
                        reported_blocks=reported_blocks,
                        diagnostics=diagnostics,
                        counter=counter,
                    )
                    inline_start = len(lines)
                else:
                    _extract_item(
                        item,
                        path=f"{path}.content[{item_index}]",
                        fallback_box=box,
                        block_index=block_index,
                        block_type=label,
                        lines=lines,
                        diagnostics=diagnostics,
                    )
            _append_inline_block(
                path=f"{path}.content[{len(content)}]",
                box=box,
                line_start=inline_start,
                lines=lines,
                reported_blocks=reported_blocks,
                counter=counter,
            )
            return

        start = len(lines)
        diagnostic_start = len(diagnostics)
        for item_index, item in enumerate(content):
            _extract_item(
                item,
                path=f"{path}.content[{item_index}]",
                fallback_box=box,
                block_index=block_index,
                block_type=label,
                lines=lines,
                diagnostics=diagnostics,
            )
        reported_blocks.append(
            _block_entry(
                block,
                path=path,
                label=label,
                box=box,
                line_start=start,
                line_end=len(lines),
                reading_order=reading_order,
                preserve_raw_content=len(diagnostics) > diagnostic_start or len(lines) == start,
            )
        )
        return

    if not isinstance(content, (str, dict)):
        diagnostics.append(
            _diagnostic(
                "unsupported_content_type",
                severity="error",
                path=f"{path}.content",
                block_index=block_index,
                block_type=label,
                value=content,
                message="MinerU content must be a string, list, object, or null",
            )
        )
        reported_blocks.append(
            _block_entry(
                block,
                path=path,
                label=label,
                box=box,
                line_start=len(lines),
                line_end=len(lines),
                reading_order=reading_order,
                preserve_raw_content=True,
            )
        )
        return

    start = len(lines)
    diagnostic_start = len(diagnostics)
    _extract_item(
        content,
        path=f"{path}.content",
        fallback_box=box,
        block_index=block_index,
        block_type=label,
        lines=lines,
        diagnostics=diagnostics,
    )
    reported_blocks.append(
        _block_entry(
            block,
            path=path,
            label=label,
            box=box,
            line_start=start,
            line_end=len(lines),
            reading_order=reading_order,
            preserve_raw_content=len(diagnostics) > diagnostic_start or len(lines) == start,
        )
    )


def extract_page(
    raw: Any, *, diagnostics: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Flatten MinerU middle-JSON into contract-v2 lines, blocks, and diagnostics.

    MinerU groups visual lines into blocks and labels each block. Those labels
    (title, footnote, header, footer, figure, table) are evidence the downstream
    layers need, so both the canonical label and the original block type/index/
    bbox are retained. Nested inline content is expanded recursively in source
    order; unsupported values are recorded with their raw JSON value rather than
    coerced with ``str()`` or silently dropped.
    """

    lines: list[dict[str, Any]] = []
    reported_blocks: list[dict[str, Any]] = []
    collected_diagnostics: list[dict[str, Any]] = []
    counter = [0]
    for block_index, block in enumerate(_page_blocks(raw)):
        if not isinstance(block, dict):
            raise TypeError("MinerU block must be an object")
        _extract_block(
            block,
            path=f"pages[0].blocks[{block_index}]",
            fallback_box=None,
            lines=lines,
            reported_blocks=reported_blocks,
            diagnostics=collected_diagnostics,
            counter=counter,
        )
    if diagnostics is not None:
        diagnostics.extend(collected_diagnostics)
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
        raw = json.loads(_result_path(output_dir, args.image).read_text(encoding="utf-8"))
    diagnostics: list[dict[str, Any]] = []
    lines, blocks = extract_page(raw, diagnostics=diagnostics)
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
                    diagnostics=diagnostics,
                ),
                ensure_ascii=False,
            )
            + "\n"
        ).encode("utf-8")
    )
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()

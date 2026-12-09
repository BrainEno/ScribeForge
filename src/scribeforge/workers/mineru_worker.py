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

#: Bounded number of characters kept from an offending value in a parse error so
#: a failing page stays diagnosable without shipping the whole document back
#: through stderr.
_ERROR_SNIPPET_CHARS = 240


class MinerUContentError(TypeError):
    """A MinerU ``content`` value has no structure this parser recognises.

    Middle JSON 2.0 types ``content`` as a union -- a bare string, a list of
    InlineSpans, a list of child blocks for the recursive ``list``/``index``
    containers, plus several block-specific string fields.  Anything outside
    that union is a schema violation, not permission to guess: the error keeps
    the JSON path and a bounded snippet of the original value so the failure can
    be traced back to the exact node that produced it.
    """

    def __init__(self, message: str, *, path: str, value: Any) -> None:
        self.path = path
        self.value_snippet = _snippet(value)
        super().__init__(f"{message} at {path}: {self.value_snippet}")


def _snippet(value: Any) -> str:
    """Render a bounded, JSON-safe description of an unparseable value."""

    try:
        rendered = json.dumps(value, ensure_ascii=False, default=repr)
    except (TypeError, ValueError):  # pragma: no cover - repr always succeeds
        rendered = repr(value)
    if len(rendered) > _ERROR_SNIPPET_CHARS:
        return rendered[:_ERROR_SNIPPET_CHARS] + "...<truncated>"
    return rendered


#: Block-level fields that hold markup or media rather than reader-visible text.
#: Middle JSON 2.0 keeps these out of the InlineSpan pipeline on purpose (HTML
#: must not be re-parsed as spans), so their presence is a recognised shape and
#: is not an error -- but their value never enters the text layer, because the
#: page does not print HTML or LaTeX source as prose.
_NON_TEXT_STRING_FIELDS = frozenset(
    {"table_body", "code_body", "image_body", "chart_body", "equation"}
)

#: Sequence fields that carry plain strings instead of spans or child blocks.
_STRING_LIST_FIELDS = ("list_items",)

#: Types whose ``content`` is media or markup rather than reader-visible text.
#: Middle JSON 2.0 keeps image/table/chart payloads out of the InlineSpan
#: pipeline precisely because they are not text; reading them into the text
#: layer would fabricate content the page does not print.  Captions and
#: footnotes are separate child blocks and are still collected.
_VISUAL_CONTENT_TYPES = frozenset(
    {"image", "table", "chart", "image_body", "table_body", "chart_body"}
)

#: Types whose ``content`` is reader-visible text even though it is not prose:
#: inline/display LaTeX and source code are what the page prints.
_TEXTUAL_CONTENT_TYPES = frozenset(
    {
        "text",
        "ref_text",
        "doc_title",
        "paragraph_title",
        "title",
        "header",
        "footer",
        "page_number",
        "page_header",
        "page_footer",
        "aside_text",
        "page_footnote",
        "footnote",
        "caption",
        "image_caption",
        "image_footnote",
        "table_caption",
        "table_footnote",
        "chart_caption",
        "chart_footnote",
        "code_caption",
        "code_footnote",
        "algorithm_body",
        "equation",
        "inline_equation",
        "interline_equation",
        "equation_inline",
        "code_inline",
        "code",
        "list",
        "index",
        "paragraph",
        "text_block",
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


def _geometry_source(candidate: dict[str, Any], inherited: dict[str, Any] | None) -> dict[str, Any]:
    """Pick the nearest ancestor that actually carries geometry or a score."""

    if isinstance(candidate.get("bbox"), list) or isinstance(
        candidate.get("score"), (int, float)
    ):
        return candidate
    return inherited if inherited is not None else candidate


def _collect_text(
    content: Any,
    *,
    path: str,
    inherited: dict[str, Any] | None,
    out: list[tuple[str, dict[str, Any]]],
) -> None:
    """Collect ``(text, geometry_source)`` leaves from a Middle JSON value.

    Middle JSON 2.0 types ``content`` as a union, so every branch has to be
    handled explicitly rather than coerced:

    * ``str`` -- a leaf string (InlineSpan ``content``, ``text``, or one of the
      dedicated block strings such as ``table_body``).
    * ``list`` -- either InlineSpans or, for the recursive ``list``/``index``
      containers, child blocks; both are walked.
    * ``dict`` -- a span (``hyperlink`` wraps nested spans in ``content``) or a
      child block whose own ``content`` is another list.
    * ``None`` -- absence of text, which the caller interprets against the
      block's role (a figure without a caption is normal, a text block without
      content is not).
    * anything else -- a schema violation, reported with its JSON path instead
      of being stringified or dropped.

    Geometry is inherited from the nearest ancestor that carries a bbox or score
    so a nested span still lands on the box the engine actually reported.
    """

    if content is None:
        return
    if isinstance(content, str):
        if content:
            out.append((content, inherited if inherited is not None else {}))
        return
    if isinstance(content, list):
        for index, item in enumerate(content):
            _collect_text(item, path=f"{path}[{index}]", inherited=inherited, out=out)
        return
    if not isinstance(content, dict):
        raise MinerUContentError(
            "unsupported MinerU content value", path=path, value=content
        )

    source = _geometry_source(content, inherited)
    kind = content.get("type")
    kind_key = kind.strip().lower() if isinstance(kind, str) else None

    nested = content.get("content")
    if isinstance(nested, list):
        # A container: InlineSpans for a leaf block, or child blocks for the
        # recursive ``list``/``index`` containers. Walk it either way.
        _collect_text(nested, path=f"{path}.content", inherited=source, out=out)
        return
    if isinstance(nested, str):
        if kind_key in _VISUAL_CONTENT_TYPES:
            # Media payload (image path, table HTML, chart markup): recognised,
            # deliberately not text. Captions arrive as their own child blocks.
            return
        if kind_key is not None and kind_key not in _TEXTUAL_CONTENT_TYPES:
            raise MinerUContentError(
                f"unrecognised MinerU content type {kind!r}", path=path, value=content
            )
        if nested:
            out.append((nested, source))
        return
    if nested is not None:
        raise MinerUContentError(
            "MinerU content must be a string or a list", path=f"{path}.content", value=nested
        )

    # Some producers label a leaf with ``text`` instead of ``content``.
    text = content.get("text")
    if text is not None:
        if not isinstance(text, str):
            raise MinerUContentError(
                "MinerU text field must be a string", path=f"{path}.text", value=text
            )
        if kind_key in _VISUAL_CONTENT_TYPES:
            return
        if text:
            out.append((text, source))
        return
    for field in _STRING_LIST_FIELDS:
        items = content.get(field)
        if items is None:
            continue
        if not isinstance(items, list):
            raise MinerUContentError(
                f"MinerU {field} must be a list", path=f"{path}.{field}", value=items
            )
        for index, item in enumerate(items):
            if not isinstance(item, str):
                raise MinerUContentError(
                    f"MinerU {field} entries must be strings",
                    path=f"{path}.{field}[{index}]",
                    value=item,
                )
            if item:
                out.append((item, source))
        return
    if any(content.get(field) is not None for field in _NON_TEXT_STRING_FIELDS):
        # Recognised markup/media field; presence alone is enough to accept the
        # node, but the value stays out of the text layer.
        return
    raise MinerUContentError("unrecognised MinerU content structure", path=path, value=content)


def extract_page(raw: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Flatten MinerU middle-JSON into the contract v2 lines and blocks.

    MinerU groups visual lines into blocks and labels each block. Those labels
    (title, footnote, header, footer, figure, table) are the evidence the
    downstream layers need to drop page furniture, recognise chapter headings
    and keep figures out of the text layer, so they are preserved here instead
    of being flattened away.

    ``content`` is walked recursively because Middle JSON 2.0 allows a block's
    ``content`` to hold child blocks (``list``/``index``) or nested spans
    (``hyperlink``); flattening one level would either crash on a nested list or
    silently discard the nested text. Each leaf keeps the geometry of the
    nearest ancestor that reported a box, so line-level evidence stays
    traceable to the region MinerU actually detected.
    """

    lines: list[dict[str, Any]] = []
    reported_blocks: list[dict[str, Any]] = []
    for block_index, block in enumerate(_page_blocks(raw)):
        if not isinstance(block, dict):
            raise TypeError("MinerU block must be an object")
        content = block.get("content")
        block_label = canonical_block_label(block.get("type"))
        block_path = f"pages[0].blocks[{block_index}]"
        if content is None:
            # Figure/table blocks often contain an image rather than text.
            # Preserve the region rather than silently dropping it; a missing
            # box is an error, not permission to fabricate coordinates.
            if block_label in {"figure", "table"}:
                box = _box(block.get("bbox"))
                reported_blocks.append(block_document(block_label, box, len(lines), len(lines)))
            continue
        if not isinstance(content, list):
            # Middle JSON 2.0 types every block's ``content`` as a list (of
            # InlineSpans, or of child blocks for the recursive containers).
            # A bare string here is a schema violation, not a text leaf.
            raise MinerUContentError(
                "MinerU block content must be a list", path=f"{block_path}.content", value=content
            )
        block_box = _box(block.get("bbox"))
        start = len(lines)
        collected: list[tuple[str, dict[str, Any]]] = []
        _collect_text(
            content, path=f"{block_path}.content", inherited=block, out=collected
        )
        for text, source in collected:
            entry: dict[str, Any] = {
                "text": text,
                "box": _item_box(source, block_box),
                # MinerU middle-JSON supplies line/item boxes and scores, but no
                # native token geometry. Do not mislabel a line box as a token.
                "tokens": None,
            }
            score = source.get("score")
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
        raw = json.loads(_result_path(output_dir, args.image).read_text(encoding="utf-8"))
    lines, blocks = extract_page(raw)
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

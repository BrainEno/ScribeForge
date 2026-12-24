from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import traceback
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, BinaryIO

from scribeforge.workers.protocol import (
    block_document,
    canonical_block_label,
    isolate_protocol_stdout,
    reported_direction,
    result_document,
    run_engine_command,
    serve_jsonl_requests,
    write_json_line,
)

PARSE_TIER = "basic"

#: Bumped whenever the parse/evidence layout changes, so a stored payload can be
#: traced to the code that produced it.
PARSER_VERSION = "scribeforge-mineru-worker/3"

#: A single page's middle-JSON is inlined into the worker document only when it
#: is needed as failure evidence and stays below this size. Larger payloads keep
#: their SHA-256 and byte count so the original file remains identifiable
#: without letting one pathological page bloat SQLite.
MAX_INLINE_SOURCE_BYTES = 512 * 1024

#: Bounded number of characters kept from an offending value in a diagnostic so
#: a failing page stays diagnosable without shipping the whole document back
#: through stderr.
_ERROR_SNIPPET_CHARS = 240


class MinerUContentError(TypeError):
    """A MinerU ``content`` value has no structure this parser recognises.

    Middle JSON 2.0 types ``content`` as a union -- a bare string, a list of
    InlineSpans, a list of child blocks for the recursive ``list``/``index``
    containers, plus several block-specific string fields.  Page-level schema
    violations (no pages, blocks that are not objects) still raise this error;
    content-level problems are reported as structured diagnostics so a mixed
    page keeps its valid text instead of failing whole.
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


#: Block types whose ``content`` is a list of child blocks rather than inline
#: spans (Middle JSON 2.0 recursive containers). Schema 2.0 defines
#: ``ListBlock.content`` as ``TextBlock | RefTextBlock | ListBlock`` and
#: ``IndexBlock.content`` as ``TextBlock | DocTitleBlock | ParagraphTitleBlock |
#: IndexBlock``; every dict element under such a parent is therefore a block.
_CONTAINER_BLOCK_TYPES = frozenset({"list", "index"})

#: Span discriminators that carry visible text. Unknown discriminators are
#: retained in diagnostics instead of being coerced or silently discarded.
_TEXT_INLINE_TYPES = frozenset(
    {"text", "equation_inline", "code_inline", "hyperlink", "phonetic", "md"}
)

#: Block labels whose payload is media/markup rather than reader-visible text.
_VISUAL_BLOCK_LABELS = frozenset({"figure", "table"})

#: Content types whose value is media or markup. Captions and footnotes are
#: separate child blocks and remain extractable.
_VISUAL_CONTENT_TYPES = frozenset(
    {"image", "table", "chart", "image_body", "table_body", "chart_body"}
)

#: Block-level fields that hold markup or media rather than reader-visible
#: text. Their presence is a recognised shape and is not an error -- but their
#: value never enters the text layer, because the page does not print HTML or
#: LaTeX source as prose.
_NON_TEXT_STRING_FIELDS = frozenset(
    {"table_body", "code_body", "image_body", "chart_body", "equation"}
)

#: Sequence fields that carry plain strings instead of spans or child blocks.
_STRING_LIST_FIELDS = ("list_items",)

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

#: Textual block types that, when they appear as items inside another block's
#: ``content`` list, are emitted as their own child block (with a separate line
#: range) rather than merged into the parent block's inline text.  Inline span
#: types (``text``, ``hyperlink``, …) stay merged; only genuine block-level
#: types such as ``table_caption`` get their own region.
_TEXTUAL_BLOCK_TYPES = (
    _TEXTUAL_CONTENT_TYPES
    - _TEXT_INLINE_TYPES
    - frozenset({"list", "index", "paragraph", "text_block", "algorithm_body"})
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


def _box(raw: Any) -> list[float] | None:
    """Clamp a normalized MinerU block bbox into a constructible page box.

    Returns ``None`` when the bbox is missing or malformed so callers can
    distinguish real geometry from absent geometry instead of faking zero
    coordinates.  A valid bbox is clamped into 0..1 as before.
    """

    if not isinstance(raw, list) or len(raw) != 4:
        return None
    try:
        x1, y1, x2, y2 = (min(max(float(value), 0.0), 1.0) for value in raw)
    except (TypeError, ValueError):
        return None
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


def _item_box(item: dict[str, Any], fallback: list[float]) -> list[float] | None:
    """Prefer a content item's own bbox, else fall back to the block bbox.

    MinerU 4 reports a paragraph bbox for the block; some tiers also attach a
    bbox to each content item. Using the item bbox when it exists gives real
    line-level geometry, which alignment and review crops depend on.

    Returns ``None`` when the item's bbox is malformed and no fallback exists.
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
    out: list[dict[str, Any]],
) -> None:
    """Append a JSON-safe diagnostic that retains the unrecognised raw value."""

    out.append(
        {
            "code": code,
            "severity": severity,
            "path": path,
            "block_index": block_index,
            "block_type": block_type,
            "value_type": _value_type(value),
            "raw": _json_safe(value),
            "message": message,
        }
    )


def _json_safe(value: Any) -> Any:
    """Return ``value`` when it survives ``json.dumps``; else a bounded repr.

    A diagnostic must never be the reason the worker document fails to
    serialise, so an exotic value degrades to a snippet rather than taking the
    whole page down.
    """

    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return _snippet(value)
    return value


def _is_child_block(item: Any, *, parent_type: Any) -> bool:
    """True when a content element is a child block rather than an inline span.

    Two signals decide this. The schema one: under a recursive container
    (``list``/``index``) every dict element is a block. The structural one: an
    element that carries a block-level ``index`` or is itself a container type
    is a block even under a leaf parent. A span's own ``bbox`` is *not* a
    signal -- MinerU attaches line geometry to spans too.
    """

    if not isinstance(item, dict):
        return False
    item_type = item.get("type")
    if not isinstance(item_type, str):
        return False
    if isinstance(parent_type, str) and parent_type in _CONTAINER_BLOCK_TYPES:
        return True
    source_index = item.get("index")
    if isinstance(source_index, int) and not isinstance(source_index, bool):
        return True
    if item_type in _CONTAINER_BLOCK_TYPES:
        return True
    # Genuine block-level types (e.g. table_caption, footnote, caption) used as
    # content items are child blocks with their own region; inline span types
    # (text, hyperlink, …) stay merged into the parent block's text.
    return item_type in _TEXTUAL_BLOCK_TYPES


def _collect_spans(
    value: Any,
    *,
    path: str,
    block_index: int,
    block_type: str,
    out: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    """Join an inline-span value into one visible string plus its leaf paths.

    Inline spans describe one visual line, so their texts concatenate in source
    order. Every contributing leaf path is kept so a caller can trace the line
    back to the exact JSON nodes that produced it.
    """

    if value is None:
        _diagnostic(
            "null_item",
            severity="warning",
            path=path,
            block_index=block_index,
            block_type=block_type,
            value=None,
            message="MinerU inline content item is null",
            out=out,
        )
        return "", []
    if isinstance(value, str):
        return value, [path]
    if isinstance(value, list):
        parts: list[str] = []
        paths: list[str] = []
        for index, child in enumerate(value):
            text, child_paths = _collect_spans(
                child,
                path=f"{path}[{index}]",
                block_index=block_index,
                block_type=block_type,
                out=out,
            )
            parts.append(text)
            paths.extend(child_paths)
        return "".join(parts), paths
    if isinstance(value, dict):
        kind = value.get("type")
        if kind is not None and not isinstance(kind, str):
            _diagnostic(
                "unsupported_item_type",
                severity="error",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=value,
                message="MinerU item type must be a string when present",
                out=out,
            )
            return "", []
        if isinstance(kind, str) and kind in _VISUAL_CONTENT_TYPES:
            # Media payload (image path, table HTML, chart markup): recognised,
            # deferred to the block-level caption/footnote child, never injected
            # into reader-visible text.
            return "", [path]
        if isinstance(kind, str) and kind in _TEXT_INLINE_TYPES:
            if "content" in value:
                return _collect_spans(
                    value["content"],
                    path=f"{path}.content",
                    block_index=block_index,
                    block_type=block_type,
                    out=out,
                )
            for key in ("text", "latex"):
                candidate = value.get(key)
                if isinstance(candidate, str):
                    return candidate, [f"{path}.{key}"]
            _diagnostic(
                "unsupported_dict",
                severity="error",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=value,
                message="MinerU inline object has no recognized text field",
                out=out,
            )
            return "", []
        if kind is None:
            # A dict with no type cannot be classified as a span or block.
            _diagnostic(
                "unsupported_dict",
                severity="error",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=value,
                message="MinerU inline object has no recognized type",
                out=out,
            )
            return "", []
        # Unknown dict under inline content: keep it diagnosable, do not coerce.
        _diagnostic(
            "unknown_item_type",
            severity="error",
            path=path,
            block_index=block_index,
            block_type=block_type,
            value=value,
            message="MinerU item type has no supported text extractor",
            out=out,
        )
        return "", []
    if isinstance(value, (int, float, bool)):
        _diagnostic(
            "unsupported_content_type",
            severity="error",
            path=path,
            block_index=block_index,
            block_type=block_type,
            value=value,
            message="MinerU content must be a string, list, object, or null",
            out=out,
        )
        return "", []
    _diagnostic(
        "unsupported_content_type",
        severity="error",
        path=path,
        block_index=block_index,
        block_type=block_type,
        value=value,
        message="MinerU content must be a string, list, object, or null",
        out=out,
    )
    return "", []


def _extract_span_item(
    item: Any,
    *,
    path: str,
    fallback_box: list[float],
    block_index: int,
    block_type: str,
    source_type: str | None,
    lines: list[dict[str, Any]],
    diagnostics: list[dict[str, Any]],
) -> None:
    """Extract one logical line/item from inline content, recursively joining spans."""

    if item is None:
        diagnostics.append(
            {
                "code": "null_item",
                "severity": "warning",
                "path": path,
                "block_index": block_index,
                "block_type": block_type,
                "value_type": "null",
                "raw": None,
                "message": "MinerU content item is null",
            }
        )
        return
    item_bbox_missing = False
    if isinstance(item, str):
        text = item
        source_paths = [path]
        source_type_resolved = None
        source_bbox = None
        score = None
        box = fallback_box
    elif isinstance(item, list):
        text, source_paths = _collect_spans(
            item,
            path=path,
            block_index=block_index,
            block_type=block_type,
            out=diagnostics,
        )
        source_type_resolved = None
        source_bbox = None
        score = None
        box = fallback_box
    elif isinstance(item, dict):
        source_type_resolved = item.get("type")
        if source_type_resolved is not None and not isinstance(source_type_resolved, str):
            diagnostics.append(
                {
                    "code": "unsupported_item_type",
                    "severity": "error",
                    "path": path,
                    "block_index": block_index,
                    "block_type": block_type,
                    "value_type": "object",
                    "raw": _json_safe(item),
                    "message": "MinerU item type must be a string when present",
                }
            )
            return
        if isinstance(source_type_resolved, str) and source_type_resolved in _VISUAL_CONTENT_TYPES:
            # Media payload (image path, table HTML, chart markup): recognised,
            # deferred to the block-level caption/footnote child, never emitted
            # as a reader-visible line.
            return
        if isinstance(source_type_resolved, str) and source_type_resolved not in _TEXT_INLINE_TYPES:
            if source_type_resolved in _TEXTUAL_CONTENT_TYPES and source_type_resolved not in {
                "list",
                "index",
                "paragraph",
                "text_block",
                "algorithm_body",
            }:
                # Textual block types (e.g. table_caption) used as inline
                # content are extracted as text spans rather than diagnosed.
                pass
            else:
                diagnostics.append(
                    {
                        "code": "unknown_item_type",
                        "severity": "error",
                        "path": path,
                        "block_index": block_index,
                        "block_type": block_type,
                        "value_type": "object",
                        "raw": _json_safe(item),
                        "message": "MinerU item type has no supported text extractor",
                    }
                )
                return
        if "content" not in item:
            diagnostics.append(
                {
                    "code": "missing_content",
                    "severity": "error",
                    "path": path,
                    "block_index": block_index,
                    "block_type": block_type,
                    "value_type": "object",
                    "raw": _json_safe(item),
                    "message": "MinerU text item has no content field",
                }
            )
            return
        text, source_paths = _collect_spans(
            item["content"],
            path=f"{path}.content",
            block_index=block_index,
            block_type=block_type,
            out=diagnostics,
        )
        raw_bbox = item.get("bbox")
        source_bbox = raw_bbox if isinstance(raw_bbox, list) else None
        item_box = _item_box(item, fallback_box)
        item_bbox_missing = item_box is None
        box = (
            item_box
            if item_box is not None
            else (fallback_box if fallback_box is not None else [0.0, 0.0, 0.0, 0.0])
        )
        score = item.get("score")
    else:
        diagnostics.append(
            {
                "code": "unsupported_item_type",
                "severity": "error",
                "path": path,
                "block_index": block_index,
                "block_type": block_type,
                "value_type": _value_type(item),
                "raw": _json_safe(item),
                "message": "MinerU content item must be a string, list, object, or null",
            }
        )
        return

    if not text:
        return

    entry: dict[str, Any] = {
        "text": text,
        "box": box,
        "tokens": None,
    }
    if item_bbox_missing:
        entry["bbox_missing"] = True
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        entry["confidence"] = min(max(float(score), 0.0), 1.0)
    if source_type_resolved is not None:
        entry["source_type"] = source_type_resolved
    if source_paths:
        entry["source_path"] = source_paths[0]
        entry["source_paths"] = source_paths
    if source_bbox is not None:
        entry["source_bbox"] = source_bbox

    lines.append(entry)


def _block_entry(
    block: dict[str, Any],
    *,
    path: str,
    label: str,
    box: list[float] | None,
    line_start: int,
    line_end: int,
    reading_order: int,
    counter: list[int],
    preserve_raw_content: bool = False,
    parent_path: str | None = None,
    bbox_missing: bool = False,
) -> dict[str, Any]:
    """Build one v2 block entry with provenance fields.

    When ``bbox_missing`` is true, ``box`` is a placeholder (``[0, 0, 0, 0]``)
    and must not be interpreted as valid geometry by downstream consumers.
    """

    entry = block_document(
        label, box if box is not None else [0.0, 0.0, 0.0, 0.0], line_start, line_end
    )
    if bbox_missing:
        entry["bbox_missing"] = True
    #: ``source_type`` keeps the engine's original label (e.g. ``paragraph_title``,
    #: ``index``) for provenance, while ``type`` (from ``block_document``) is the
    #: canonical label used by downstream filters.
    entry["source_type"] = block.get("type", label) if isinstance(block, dict) else label
    if isinstance(block, dict) and "index" in block:
        entry["source_index"] = block["index"]
    if isinstance(block, dict) and isinstance(block.get("bbox"), list):
        entry["source_bbox"] = list(block["bbox"])
    entry["reading_order"] = counter[0]
    counter[0] += 1
    entry["source_path"] = path
    if parent_path is not None:
        entry["parent_path"] = parent_path
    if preserve_raw_content:
        entry["preserve_raw_content"] = True
        entry["raw_content"] = block.get("content")
    return entry


def _append_inline_block(
    *,
    path: str,
    box: list[float] | None,
    line_start: int,
    lines: list[dict[str, Any]],
    reported_blocks: list[dict[str, Any]],
    counter: list[int],
    bbox_missing: bool = False,
) -> None:
    """Report the span lines that sit between children of a container."""

    if line_start >= len(lines):
        return
    entry = _block_entry(
        {},
        path=path,
        label="text",
        box=box,
        line_start=line_start,
        line_end=len(lines),
        reading_order=counter[0],
        counter=counter,
        preserve_raw_content=False,
        bbox_missing=bbox_missing,
    )
    entry["source_type"] = "text"
    reported_blocks.append(entry)


def _extract_block(
    block: dict[str, Any],
    *,
    path: str,
    parent_path: str | None,
    fallback_box: list[float] | None,
    lines: list[dict[str, Any]],
    blocks: list[dict[str, Any]],
    diagnostics: list[dict[str, Any]],
    counter: list[int],
) -> None:
    """Recursively extract one MinerU block into lines, blocks, and diagnostics.

    Container blocks (``list``/``index``) keep an empty parent region and give
    each child its own reported block with ``parent_path``/``source_path``/
    ``reading_order``.  Leaf blocks emit their inline spans as lines.  Unknown
    values are recorded with their raw JSON value rather than coerced with
    ``str()`` or silently dropped.
    """

    if not isinstance(block, dict):
        diagnostics.append(
            {
                "code": "unsupported_block",
                "severity": "error",
                "path": path,
                "block_index": -1,
                "block_type": "unknown",
                "value_type": _value_type(block),
                "raw": _json_safe(block),
                "message": "MinerU block must be an object",
            }
        )
        return

    raw_type = block.get("type")
    label = canonical_block_label(raw_type)
    source_type = raw_type if isinstance(raw_type, str) else None
    block_source_index = block.get("index", -1)
    if isinstance(raw_type, str) and label == "unknown":
        _diagnostic(
            "unknown_block_type",
            severity="error",
            path=path,
            block_index=block_source_index,
            block_type="unknown",
            value=raw_type,
            message="MinerU block type is not recognised",
            out=diagnostics,
        )
    raw_box = block.get("bbox")
    bbox_missing = False
    box = None
    if isinstance(raw_box, list):
        box = _box(raw_box)
        if box is None:
            # Malformed bbox: wrong length or non-numeric values.
            bbox_missing = True
            _diagnostic(
                "malformed_bbox",
                severity="error",
                path=f"{path}.bbox",
                block_index=block_source_index,
                block_type=label,
                value=raw_box,
                message="MinerU block bbox is malformed; geometry treated as missing",
                out=diagnostics,
            )
            box = None
    elif raw_box is None:
        # Missing bbox entirely: only diagnose if no ancestor fallback can
        # rescue it.  Inherited geometry is real, not faked zero coordinates.
        if fallback_box is None:
            bbox_missing = True
            _diagnostic(
                "missing_bbox",
                severity="warning",
                path=f"{path}.bbox",
                block_index=block_source_index,
                block_type=label,
                value=None,
                message="MinerU block is missing a normalized bbox; geometry treated as missing",
                out=diagnostics,
            )
    else:
        # bbox present but not a list (e.g. string, number): malformed.
        bbox_missing = True
        _diagnostic(
            "malformed_bbox",
            severity="error",
            path=f"{path}.bbox",
            block_index=block_source_index,
            block_type=label,
            value=raw_box,
            message="MinerU block bbox is not a list; geometry treated as missing",
            out=diagnostics,
        )
        box = None

    # Inherit the nearest ancestor box when this block reports none of its own
    # and a fallback is available (common for nested TOC entries under an index
    # container).  Inherited geometry is real, not faked zero coordinates.
    if box is None and fallback_box is not None:
        box = [float(value) for value in fallback_box]
        bbox_missing = False

    # Final placeholder: only when no real geometry and no fallback exists.
    if box is None:
        box = [0.0, 0.0, 0.0, 0.0]

    content = block.get("content")

    # Null content: figure/table blocks keep their region; everything else is
    # a diagnosed empty block.
    if content is None:
        if label in _VISUAL_BLOCK_LABELS:
            blocks.append(
                _block_entry(
                    block,
                    path=path,
                    label=label,
                    box=box,
                    line_start=len(lines),
                    line_end=len(lines),
                    reading_order=counter[0],
                    counter=counter,
                    preserve_raw_content=True,
                    parent_path=parent_path,
                    bbox_missing=bbox_missing,
                )
            )
        else:
            _diagnostic(
                "null_content",
                severity="warning",
                path=f"{path}.content",
                block_index=block_source_index,
                block_type=label,
                value=None,
                message="MinerU block content is null",
                out=diagnostics,
            )
            blocks.append(
                _block_entry(
                    block,
                    path=path,
                    label=label,
                    box=box,
                    line_start=len(lines),
                    line_end=len(lines),
                    reading_order=counter[0],
                    counter=counter,
                    preserve_raw_content=True,
                    parent_path=parent_path,
                    bbox_missing=bbox_missing,
                )
            )
        return

    # String content: one line directly under this block.
    if isinstance(content, str):
        start = len(lines)
        diagnostic_start = len(diagnostics)
        _extract_span_item(
            content,
            path=f"{path}.content",
            fallback_box=box,
            block_index=block_source_index,
            block_type=label,
            source_type=source_type,
            lines=lines,
            diagnostics=diagnostics,
        )
        blocks.append(
            _block_entry(
                block,
                path=path,
                label=label,
                box=box,
                line_start=start,
                line_end=len(lines),
                reading_order=counter[0],
                counter=counter,
                preserve_raw_content=len(diagnostics) > diagnostic_start or len(lines) == start,
                parent_path=parent_path,
                bbox_missing=bbox_missing,
            )
        )
        return

    # List content: either inline spans or nested child blocks.
    if isinstance(content, list):
        if not content:
            diagnostics.append(
                {
                    "code": "empty_content",
                    "severity": "info",
                    "path": f"{path}.content",
                    "block_index": -1,
                    "block_type": label,
                    "value_type": "array",
                    "raw": [],
                    "message": "MinerU text block content is an empty list",
                }
            )
            blocks.append(
                _block_entry(
                    block,
                    path=path,
                    label=label,
                    box=box,
                    line_start=len(lines),
                    line_end=len(lines),
                    reading_order=counter[0],
                    counter=counter,
                    preserve_raw_content=True,
                    parent_path=parent_path,
                    bbox_missing=bbox_missing,
                )
            )
            return

        if any(_is_child_block(item, parent_type=raw_type) for item in content):
            # A container block is retained as an empty structural parent. Its
            # children carry the readable line ranges, so a table parent cannot
            # accidentally hide a caption from the text layer.
            blocks.append(
                _block_entry(
                    block,
                    path=path,
                    label=label,
                    box=box,
                    line_start=len(lines),
                    line_end=len(lines),
                    reading_order=counter[0],
                    counter=counter,
                    preserve_raw_content=True,
                    parent_path=parent_path,
                    bbox_missing=bbox_missing,
                )
            )
            inline_start = len(lines)
            for item_index, item in enumerate(content):
                if _is_child_block(item, parent_type=raw_type):
                    _append_inline_block(
                        path=f"{path}.content[{item_index}]",
                        box=box,
                        line_start=inline_start,
                        lines=lines,
                        reported_blocks=blocks,
                        counter=counter,
                        bbox_missing=bbox_missing,
                    )
                    _extract_block(
                        item,
                        path=f"{path}.content[{item_index}]",
                        parent_path=path,
                        fallback_box=box,
                        lines=lines,
                        blocks=blocks,
                        diagnostics=diagnostics,
                        counter=counter,
                    )
                    inline_start = len(lines)
                else:
                    _extract_span_item(
                        item,
                        path=f"{path}.content[{item_index}]",
                        fallback_box=box,
                        block_index=block_source_index,
                        block_type=label,
                        source_type=source_type,
                        lines=lines,
                        diagnostics=diagnostics,
                    )
            _append_inline_block(
                path=f"{path}.content[{len(content)}]",
                box=box,
                line_start=inline_start,
                lines=lines,
                reported_blocks=blocks,
                counter=counter,
                bbox_missing=bbox_missing,
            )
            return

        start = len(lines)
        diagnostic_start = len(diagnostics)
        for item_index, item in enumerate(content):
            _extract_span_item(
                item,
                path=f"{path}.content[{item_index}]",
                fallback_box=box,
                block_index=block_source_index,
                block_type=label,
                source_type=source_type,
                lines=lines,
                diagnostics=diagnostics,
            )
        blocks.append(
            _block_entry(
                block,
                path=path,
                label=label,
                box=box,
                line_start=start,
                line_end=len(lines),
                reading_order=counter[0],
                counter=counter,
                preserve_raw_content=len(diagnostics) > diagnostic_start or len(lines) == start,
                parent_path=parent_path,
                bbox_missing=bbox_missing,
            )
        )
        return

    # Dict content: a single structured item (inline span or nested block).
    if isinstance(content, dict):
        if _is_child_block(content, parent_type=raw_type):
            blocks.append(
                _block_entry(
                    block,
                    path=path,
                    label=label,
                    box=box,
                    line_start=len(lines),
                    line_end=len(lines),
                    reading_order=counter[0],
                    counter=counter,
                    preserve_raw_content=True,
                    parent_path=parent_path,
                    bbox_missing=bbox_missing,
                )
            )
            _extract_block(
                content,
                path=f"{path}.content",
                parent_path=path,
                fallback_box=box,
                lines=lines,
                blocks=blocks,
                diagnostics=diagnostics,
                counter=counter,
            )
            return
        start = len(lines)
        diagnostic_start = len(diagnostics)
        _extract_span_item(
            content,
            path=f"{path}.content",
            fallback_box=box,
            block_index=block_source_index,
            block_type=label,
            source_type=source_type,
            lines=lines,
            diagnostics=diagnostics,
        )
        blocks.append(
            _block_entry(
                block,
                path=path,
                label=label,
                box=box,
                line_start=start,
                line_end=len(lines),
                reading_order=counter[0],
                counter=counter,
                preserve_raw_content=len(diagnostics) > diagnostic_start or len(lines) == start,
                parent_path=parent_path,
                bbox_missing=bbox_missing,
            )
        )
        return

    # Anything else: unsupported content type.
    _diagnostic(
        "unsupported_content_type",
        severity="error",
        path=f"{path}.content",
        block_index=block_source_index,
        block_type=label,
        value=content,
        message="MinerU content must be a string, list, object, or null",
        out=diagnostics,
    )
    blocks.append(
        _block_entry(
            block,
            path=path,
            label=label,
            box=box,
            line_start=len(lines),
            line_end=len(lines),
            reading_order=counter[0],
            counter=counter,
            preserve_raw_content=True,
            parent_path=parent_path,
            bbox_missing=bbox_missing,
        )
    )


def extract_page(
    raw: Any, *, diagnostics: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Flatten MinerU middle-JSON into contract-v2 lines, blocks, diagnostics.

    MinerU groups visual lines into blocks and labels each block. Those labels
    (title, footnote, header, footer, figure, table) are evidence the downstream
    layers need, so both the canonical label and the original block type/index/
    bbox are retained. Nested content is expanded recursively in source order:
    container blocks keep an empty parent region and give each child its own
    reported block with ``parent_path``/``source_path``/``reading_order``, and
    unsupported values are recorded with their raw JSON value rather than
    coerced with ``str()`` or silently dropped.

    ``diagnostics`` is appended in place (not copied) so a caller that passes a
    list still sees everything collected before a later hard failure.
    """

    lines: list[dict[str, Any]] = []
    reported_blocks: list[dict[str, Any]] = []
    collected = diagnostics if diagnostics is not None else []
    counter = [0]
    for block_index, block in enumerate(_page_blocks(raw)):
        if not isinstance(block, dict):
            raise TypeError("MinerU block must be an object")
        _extract_block(
            block,
            path=f"pages[0].blocks[{block_index}]",
            parent_path=None,
            fallback_box=None,
            lines=lines,
            blocks=reported_blocks,
            diagnostics=collected,
            counter=counter,
        )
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


def build_raw_evidence(
    *,
    raw_bytes: bytes,
    sha256: str,
    engine_version: str,
    page_index: int,
    image_path: str,
    diagnostics: list[dict[str, Any]],
    parse_error: dict[str, Any] | None,
) -> dict[str, Any]:
    """Assemble the failure/success evidence blob carried on the document.

    The complete middle-JSON is inlined only when the page needs it as
    evidence (an error diagnostic or a hard parse failure) and stays under
    ``MAX_INLINE_SOURCE_BYTES``; everything else keeps the digest and size so
    the original file stays identifiable without bloating SQLite.
    """

    error_count = sum(1 for item in diagnostics if item.get("severity") == "error")
    evidence: dict[str, Any] = {
        "parser_version": PARSER_VERSION,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "engine": "mineru",
        "engine_version": engine_version,
        "page_index": page_index,
        "image_path": image_path,
        "source_sha256": sha256,
        "source_bytes": len(raw_bytes),
        "diagnostics_error_count": error_count,
    }
    if parse_error is not None:
        evidence["parse_error"] = parse_error
    if parse_error is not None or error_count:
        if len(raw_bytes) <= MAX_INLINE_SOURCE_BYTES:
            evidence["source_json"] = raw_bytes.decode("utf-8")
        else:
            evidence["source_json_omitted"] = "exceeds_inline_limit"
    return evidence


def _document_from_raw_bytes(
    raw_bytes: bytes,
    *,
    page_index: int,
    image_path: str,
) -> dict[str, Any]:
    """Turn MinerU middle-JSON bytes into the canonical worker result document."""

    raw = json.loads(raw_bytes)
    engine_version = _version(raw)
    diagnostics: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []
    blocks: list[dict[str, Any]] = []
    parse_error: dict[str, Any] | None = None
    try:
        lines, blocks = extract_page(raw, diagnostics=diagnostics)
    except Exception as exc:  # noqa: BLE001 - evidence must survive any failure
        parse_error = {
            "type": type(exc).__name__,
            "message": str(exc),
            "path": getattr(exc, "path", None),
            "traceback": traceback.format_exc(),
        }
    evidence = build_raw_evidence(
        raw_bytes=raw_bytes,
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
        engine_version=engine_version,
        page_index=page_index,
        image_path=image_path,
        diagnostics=diagnostics,
        parse_error=parse_error,
    )
    # Exit code 0 even on a parse failure: the document itself carries the
    # structured error plus the raw evidence, and the adapter turns that into a
    # typed exception. A non-zero exit would discard stdout and lose the only
    # copy of the original JSON.
    return result_document(
        "mineru",
        engine_version,
        page_index,
        lines,
        blocks=blocks,
        direction=reported_direction(raw.get("direction") if isinstance(raw, dict) else None),
        diagnostics=diagnostics,
        raw_evidence=evidence,
    )


def configure_mineru_device() -> str:
    """Propagate ``SCRIBEFORGE_OCR_DEVICE`` into MinerU 4.x runtime env vars.

    Honors explicit ``MINERU_MODEL_ONNX_DEVICE`` / ``MINERU_DEVICE_MODE`` if the
    operator set them directly; otherwise translates ``SCRIBEFORGE_OCR_DEVICE``
    (``cpu``, ``gpu``, ``gpu:0``, ``cuda``) before MinerU resolves its backend.
    """

    override = os.environ.get("SCRIBEFORGE_OCR_DEVICE", "").strip().lower()
    if override == "cpu":
        os.environ.setdefault("MINERU_MODEL_ONNX_DEVICE", "cpu")
        os.environ.setdefault("MINERU_DEVICE_MODE", "cpu")
        return "cpu"
    if override.startswith(("gpu", "cuda")):
        os.environ.setdefault("MINERU_MODEL_ONNX_DEVICE", "gpu")
        os.environ.setdefault("MINERU_DEVICE_MODE", "cuda")
        return "gpu"
    configured_onnx = os.environ.get("MINERU_MODEL_ONNX_DEVICE", "").strip().lower()
    if configured_onnx in {"cpu", "gpu"}:
        return configured_onnx
    configured_torch = os.environ.get("MINERU_DEVICE_MODE", "").strip().lower()
    if configured_torch:
        return configured_torch
    return "auto"


class _PersistentMinerURuntime:
    """In-process MinerU 4.x parser reusing ``HybridLocalModelContextSingleton``.

    Mirrors ``mineru-kit parse <image> -f middle_json --tier basic`` exactly:
    ``MinerUParser(tier="basic", parse_mode="auto", image_analysis=True)``.
    Each worker process handles one page sequentially, eliminating per-page
    subprocess spawn and ONNX/Torch model re-initialization without exposing
    MinerU's non-thread-safe model singletons to concurrent threads.
    """

    def __init__(self, *, tier: str = PARSE_TIER, prewarm: bool = True) -> None:
        from mineru.model.runtime.hybrid import (  # type: ignore[import-not-found]
            HybridLocalModelContextSingleton,
        )
        from mineru.model.runtime.memory import clean_memory  # type: ignore[import-not-found]
        from mineru.model.runtime.ownership import (  # type: ignore[import-not-found]
            RuntimeOwner,
            release_runtime_owner,
            runtime_document_scope,
            runtime_owner,
        )
        from mineru.parser import MinerUParser  # type: ignore[import-not-found]

        self._clean_memory = clean_memory
        self._release_runtime_owner = release_runtime_owner
        self._runtime_owner_var = runtime_owner
        self._owner = RuntimeOwner()
        self._owner_token = runtime_owner.set(self._owner)
        self._closed = False
        self._device_label = configure_mineru_device()
        self._small_backend = "unknown"
        self._torch_device = "cpu"
        try:
            self._parser = MinerUParser(tier=tier, parse_mode="auto", image_analysis=True)
            if prewarm:
                with runtime_document_scope():
                    ctx = HybridLocalModelContextSingleton().get_model()
                    self._small_backend = str(getattr(ctx, "small_backend", "unknown"))
                    self._torch_device = str(getattr(ctx, "device", "cpu"))
                    if self._small_backend == "onnx":
                        from mineru.model.runtime.onnx_device import (  # type: ignore[import-not-found]
                            resolve_onnx_device,
                        )

                        selection = resolve_onnx_device()
                        backend_name = selection.backend or "cpu"
                        self._device_label = f"onnx:{selection.device}:{backend_name}"
                    else:
                        self._device_label = f"{self._small_backend}:{self._torch_device}"
        except BaseException:
            self.close()
            raise

    @property
    def device_label(self) -> str:
        return self._device_label

    def parse_page_bytes(self, image_path: str) -> bytes:
        """Parse one page image into MinerU middle-JSON UTF-8 bytes."""

        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"input page image not found: {image_path}")
        result = self._parser.parse(path)
        try:
            raw_json = str(result.to_json())
            return raw_json.encode("utf-8", errors="replace")
        finally:
            del result
            if self._small_backend == "torch" and self._torch_device != "cpu":
                self._clean_memory(self._torch_device)
            else:
                gc.collect()

    def close(self) -> None:
        """Deterministically release cached MinerU models and device memory."""

        if self._closed:
            return
        self._closed = True
        try:
            self._release_runtime_owner(self._owner)
        except Exception:  # noqa: BLE001, S110 - best-effort teardown
            pass
        try:
            self._runtime_owner_var.reset(self._owner_token)
        except Exception:  # noqa: BLE001, S110 - token may belong to another context
            pass
        try:
            if self._small_backend == "torch" and self._torch_device != "cpu":
                self._clean_memory(self._torch_device)
            else:
                gc.collect()
        except Exception:  # noqa: BLE001, S110 - never fail during teardown
            pass


def _build_persistent_runtime() -> _PersistentMinerURuntime:
    """Factory hook for constructing the warm MinerU runtime (patchable in tests)."""

    return _PersistentMinerURuntime(tier=PARSE_TIER, prewarm=True)


def _run_persistent_server(
    *,
    stdin: BinaryIO | None = None,
    protocol_out: BinaryIO | None = None,
) -> None:
    """Keep MinerU models warm in memory and serve JSONL page requests on stdio."""

    out_stream = protocol_out if protocol_out is not None else isolate_protocol_stdout()
    configure_mineru_device()
    runtime = _build_persistent_runtime()

    def handle_page(image: str, page_index: int) -> dict[str, Any]:
        raw_bytes = runtime.parse_page_bytes(image)
        return _document_from_raw_bytes(raw_bytes, page_index=page_index, image_path=image)

    try:
        serve_jsonl_requests(
            handle_page,
            ready_payload={
                "ready": True,
                "engine": "mineru",
                "device": runtime.device_label,
                "tier": PARSE_TIER,
            },
            stdin=stdin,
            protocol_out=out_stream,
            on_shutdown=runtime.close,
        )
    finally:
        runtime.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image")
    parser.add_argument("--page-index", type=int)
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Keep MinerU models warm in memory and process JSONL requests on stdin.",
    )
    args = parser.parse_args()
    if args.serve:
        _run_persistent_server()
        return
    if not args.image or args.page_index is None:
        parser.error("--image and --page-index are required unless --serve is set")
    configure_mineru_device()
    with TemporaryDirectory(prefix="scribeforge-mineru-") as tmp:
        output_dir = Path(tmp)
        # The adapter captures this worker's stderr into a bounded, disk-backed
        # log. Inherit that stream so MinerU diagnostics stay bounded instead of
        # accumulating unbounded ``capture_output`` bytes in worker memory.
        run_engine_command(build_command(args.image, output_dir))
        raw_bytes = _result_path(output_dir, args.image).read_bytes()
    document = _document_from_raw_bytes(
        raw_bytes, page_index=args.page_index, image_path=args.image
    )
    write_json_line(document)


if __name__ == "__main__":
    main()

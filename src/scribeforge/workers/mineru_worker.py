from __future__ import annotations

import argparse
import hashlib
import json
import sys
import traceback
from datetime import datetime, timezone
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
    return item_type in _CONTAINER_BLOCK_TYPES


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
            "null_content",
            severity="warning",
            path=path,
            block_index=block_index,
            block_type=block_type,
            value=None,
            message="MinerU inline content is null",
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
            # deliberately not text. Captions arrive as their own child blocks.
            return "", []
        if (
            isinstance(kind, str)
            and kind not in _TEXT_INLINE_TYPES
            and kind not in _TEXTUAL_CONTENT_TYPES
        ):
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
        for field in _STRING_LIST_FIELDS:
            items = value.get(field)
            if items is None:
                continue
            if not isinstance(items, list):
                _diagnostic(
                    "unsupported_content_type",
                    severity="error",
                    path=f"{path}.{field}",
                    block_index=block_index,
                    block_type=block_type,
                    value=items,
                    message=f"MinerU {field} must be a list",
                    out=out,
                )
                return "", []
            parts = []
            paths = []
            for index, item in enumerate(items):
                if not isinstance(item, str):
                    _diagnostic(
                        "unsupported_item_type",
                        severity="error",
                        path=f"{path}.{field}[{index}]",
                        block_index=block_index,
                        block_type=block_type,
                        value=item,
                        message=f"MinerU {field} entries must be strings",
                        out=out,
                    )
                    continue
                parts.append(item)
                paths.append(f"{path}.{field}[{index}]")
            return "".join(parts), paths
        if any(value.get(field) is not None for field in _NON_TEXT_STRING_FIELDS):
            # Recognised markup/media field; presence alone is enough to accept
            # the node, but the value stays out of the text layer.
            return "", []
        _diagnostic(
            "unsupported_dict",
            severity="error",
            path=path,
            block_index=block_index,
            block_type=block_type,
            value=value,
            message="MinerU object has no recognized text field",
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


def _append_line(
    text: str,
    *,
    box: list[float],
    path: str,
    source_paths: list[str],
    lines: list[dict[str, Any]],
    source_type: str | None = None,
    source_bbox: Any = None,
    score: Any = None,
) -> None:
    entry: dict[str, Any] = {
        "text": text,
        "box": box,
        # MinerU middle-JSON supplies line/item boxes and scores, but no native
        # token geometry. Do not mislabel a line box as a token.
        "tokens": None,
        "reading_order": len(lines),
        "source_path": source_paths[0] if source_paths else path,
        "source_paths": source_paths or [path],
    }
    if source_type is not None:
        entry["source_type"] = source_type
    if isinstance(source_bbox, list):
        entry["source_bbox"] = source_bbox
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        entry["confidence"] = min(max(float(score), 0.0), 1.0)
    lines.append(entry)


def _emit_block(
    block: dict[str, Any],
    *,
    path: str,
    label: str,
    box: list[float],
    line_start: int,
    line_end: int,
    reading_order: int,
    parent_path: str | None,
    preserve_raw: bool,
    blocks: list[dict[str, Any]],
    is_container: bool = False,
) -> None:
    """Append one reported block with its provenance fields.

    The canonical ``type``/``box``/``line_start``/``line_end`` tuple is what the
    contract carries; the ``source_*``/``parent_path``/``reading_order`` extras
    travel beside it as evidence so nested structure survives without widening
    the block contract itself. Empty ranges (container parents, failed
    content) are legal here: the adapter keeps them as evidence and drops them
    from the canonical OCR block list, whose table forbids empty ranges.
    """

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
    if parent_path is not None:
        entry["parent_path"] = parent_path
    if is_container:
        entry["is_container"] = True
    if preserve_raw and "content" in block:
        entry["raw_content"] = _json_safe(block["content"])
    blocks.append(entry)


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
    """Extract one inline position into at most one line, diagnosing the rest."""

    diagnostic_start = len(diagnostics)
    if item is None:
        _diagnostic(
            "null_item",
            severity="warning",
            path=path,
            block_index=block_index,
            block_type=block_type,
            value=None,
            message="MinerU content item is null",
            out=diagnostics,
        )
        return
    if isinstance(item, str):
        if item:
            _append_line(
                item,
                box=fallback_box,
                path=path,
                source_paths=[path],
                lines=lines,
                source_type=source_type,
            )
        else:
            _diagnostic(
                "empty_text",
                severity="info",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=item,
                message="MinerU text item contains no visible characters",
                out=diagnostics,
            )
        return
    if isinstance(item, list):
        text, paths = _collect_spans(
            item,
            path=path,
            block_index=block_index,
            block_type=block_type,
            out=diagnostics,
        )
        if text:
            _append_line(
                text,
                box=fallback_box,
                path=path,
                source_paths=paths,
                lines=lines,
                source_type=source_type,
            )
        elif len(diagnostics) == diagnostic_start:
            _diagnostic(
                "empty_text",
                severity="info",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=item,
                message="MinerU text item contains no visible characters",
                out=diagnostics,
            )
        return
    if isinstance(item, dict):
        item_type = item.get("type")
        if item_type is not None and not isinstance(item_type, str):
            _diagnostic(
                "unsupported_item_type",
                severity="error",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=item,
                message="MinerU item type must be a string when present",
                out=diagnostics,
            )
            return
        if isinstance(item_type, str) and item_type not in _TEXT_INLINE_TYPES:
            _diagnostic(
                "unknown_item_type",
                severity="error",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=item,
                message="MinerU item type has no supported text extractor",
                out=diagnostics,
            )
            return
        if "content" not in item:
            _diagnostic(
                "missing_content",
                severity="error",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=item,
                message="MinerU text item has no content field",
                out=diagnostics,
            )
            return
        box = _item_box(item, fallback_box)
        text, paths = _collect_spans(
            item["content"],
            path=f"{path}.content",
            block_index=block_index,
            block_type=block_type,
            out=diagnostics,
        )
        if text:
            _append_line(
                text,
                box=box,
                path=f"{path}.content",
                source_paths=paths,
                lines=lines,
                source_type=source_type if source_type is not None else item_type,
                source_bbox=item.get("bbox"),
                score=item.get("score"),
            )
        elif len(diagnostics) == diagnostic_start:
            _diagnostic(
                "empty_text",
                severity="info",
                path=path,
                block_index=block_index,
                block_type=block_type,
                value=item,
                message="MinerU text item contains no visible characters",
                out=diagnostics,
            )
        return
    _diagnostic(
        "unsupported_item_type",
        severity="error",
        path=path,
        block_index=block_index,
        block_type=block_type,
        value=item,
        message="MinerU content item must be a string, list, object, or null",
        out=diagnostics,
    )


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
    """Extract one MinerU block into reported blocks, lines and diagnostics.

    A recursive container (``list``/``index``) becomes an empty structural
    parent plus one reported block per child, so a table of contents keeps its
    eighteen entries as eighteen traceable regions instead of collapsing into a
    single text block. Leaf blocks keep their line range on the parent and let
    the children's ranges speak for the hierarchy through ``parent_path``.
    """

    raw_bbox = block.get("bbox")
    box = _box(raw_bbox) if isinstance(raw_bbox, list) else fallback_box
    if box is None:
        raise ValueError("MinerU block is missing a normalized bbox")

    source_type = block.get("type")
    label = canonical_block_label(source_type)
    reading_order = counter[0]
    counter[0] += 1
    source_index = block.get("index")
    block_index = (
        source_index
        if isinstance(source_index, int) and not isinstance(source_index, bool)
        else reading_order
    )
    if label == "unknown":
        _diagnostic(
            "unknown_block_type",
            severity="warning",
            path=path,
            block_index=block_index,
            block_type=label,
            value=source_type,
            message="MinerU block type has no canonical structural label",
            out=diagnostics,
        )

    def emit(
        *, line_start: int, line_end: int, preserve_raw: bool, container: bool = False
    ) -> None:
        _emit_block(
            block,
            path=path,
            label=label,
            box=box,
            line_start=line_start,
            line_end=line_end,
            reading_order=reading_order,
            parent_path=parent_path,
            preserve_raw=preserve_raw,
            blocks=blocks,
            is_container=container,
        )

    if "content" not in block:
        _diagnostic(
            "missing_content",
            severity="error",
            path=f"{path}.content",
            block_index=block_index,
            block_type=label,
            value=None,
            message="MinerU block has no content field",
            out=diagnostics,
        )
        emit(line_start=len(lines), line_end=len(lines), preserve_raw=False)
        return

    content = block["content"]
    if content is None:
        if label not in _VISUAL_BLOCK_LABELS:
            _diagnostic(
                "null_content",
                severity="warning",
                path=f"{path}.content",
                block_index=block_index,
                block_type=label,
                value=None,
                message="MinerU text block content is null",
                out=diagnostics,
            )
        emit(line_start=len(lines), line_end=len(lines), preserve_raw=True)
        return

    if label in _VISUAL_BLOCK_LABELS:
        # Visual bodies are evidence, not readable body text. Nested captions
        # and footnotes are separate structural children and remain extractable.
        emit(line_start=len(lines), line_end=len(lines), preserve_raw=True)
        if isinstance(content, list):
            for item_index, item in enumerate(content):
                item_type = item.get("type") if isinstance(item, dict) else None
                if isinstance(item_type, str) and item_type in _VISUAL_CONTENT_TYPES:
                    # Table/image/chart body payload: evidence, never prose.
                    continue
                annotation_child = (
                    isinstance(item_type, str)
                    and item_type in _TEXTUAL_CONTENT_TYPES
                    and item_type not in _TEXT_INLINE_TYPES
                )
                if _is_child_block(item, parent_type=source_type) or annotation_child:
                    # The visual parent's raw_content already retains its body.
                    # Do not duplicate an image/table body as a second empty
                    # region; annotations such as captions remain independent.
                    if canonical_block_label(item.get("type")) == label:
                        continue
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
                elif isinstance(item, (dict, str)):
                    # Middle JSON 2.0 keeps the caption's InlineSpans directly
                    # in the visual block's content list.
                    _extract_span_item(
                        item,
                        path=f"{path}.content[{item_index}]",
                        fallback_box=box,
                        block_index=block_index,
                        block_type=label,
                        source_type=source_type if isinstance(source_type, str) else None,
                        lines=lines,
                        diagnostics=diagnostics,
                    )
        return

    if isinstance(content, str):
        # MinerU 4 can emit a plain string for a leaf block: valid evidence,
        # not a schema violation.
        start = len(lines)
        if content:
            _append_line(
                content,
                box=box,
                path=f"{path}.content",
                source_paths=[f"{path}.content"],
                lines=lines,
                source_type=source_type if isinstance(source_type, str) else None,
            )
        else:
            _diagnostic(
                "empty_text",
                severity="info",
                path=f"{path}.content",
                block_index=block_index,
                block_type=label,
                value=content,
                message="MinerU text block content is empty",
                out=diagnostics,
            )
        emit(line_start=start, line_end=len(lines), preserve_raw=False)
        return

    if isinstance(content, dict):
        if _is_child_block(content, parent_type=source_type):
            emit(line_start=len(lines), line_end=len(lines), preserve_raw=False, container=True)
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
        _extract_span_item(
            content,
            path=f"{path}.content",
            fallback_box=box,
            block_index=block_index,
            block_type=label,
            source_type=source_type if isinstance(source_type, str) else None,
            lines=lines,
            diagnostics=diagnostics,
        )
        emit(line_start=start, line_end=len(lines), preserve_raw=False)
        return

    if isinstance(content, list):
        if not content:
            _diagnostic(
                "empty_content",
                severity="info",
                path=f"{path}.content",
                block_index=block_index,
                block_type=label,
                value=content,
                message="MinerU text block content is an empty list",
                out=diagnostics,
            )
            emit(line_start=len(lines), line_end=len(lines), preserve_raw=True)
            return

        child_flags = [_is_child_block(item, parent_type=source_type) for item in content]
        if any(child_flags):
            # Recursive container: keep the parent as an empty structural
            # region and give every child its own reported block, so the
            # hierarchy and each child's line range stay addressable. The
            # children carry the readable text, so the parent does not also
            # inline raw_content -- that would duplicate a whole TOC payload
            # on every successful page.
            emit(line_start=len(lines), line_end=len(lines), preserve_raw=False, container=True)
            inline_start = len(lines)
            for item_index, (item, is_child) in enumerate(zip(content, child_flags)):
                child_path = f"{path}.content[{item_index}]"
                if is_child:
                    if len(lines) > inline_start:
                        _emit_inline_span_block(
                            path=f"{path}.content[inline:{inline_start}]",
                            box=box,
                            line_start=inline_start,
                            line_end=len(lines),
                            blocks=blocks,
                            counter=counter,
                        )
                        inline_start = len(lines)
                    _extract_block(
                        item,
                        path=child_path,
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
                        path=child_path,
                        fallback_box=box,
                        block_index=block_index,
                        block_type=label,
                        source_type=source_type if isinstance(source_type, str) else None,
                        lines=lines,
                        diagnostics=diagnostics,
                    )
            if len(lines) > inline_start:
                _emit_inline_span_block(
                    path=f"{path}.content[inline:{inline_start}]",
                    box=box,
                    line_start=inline_start,
                    line_end=len(lines),
                    blocks=blocks,
                    counter=counter,
                )
            return

        start = len(lines)
        diagnostic_start = len(diagnostics)
        for item_index, item in enumerate(content):
            _extract_span_item(
                item,
                path=f"{path}.content[{item_index}]",
                fallback_box=box,
                block_index=block_index,
                block_type=label,
                source_type=source_type if isinstance(source_type, str) else None,
                lines=lines,
                diagnostics=diagnostics,
            )
        emit(
            line_start=start,
            line_end=len(lines),
            preserve_raw=len(diagnostics) > diagnostic_start or len(lines) == start,
        )
        return

    _diagnostic(
        "unsupported_content_type",
        severity="error",
        path=f"{path}.content",
        block_index=block_index,
        block_type=label,
        value=content,
        message="MinerU content must be a string, list, object, or null",
        out=diagnostics,
    )
    emit(line_start=len(lines), line_end=len(lines), preserve_raw=True)


def _emit_inline_span_block(
    *,
    path: str,
    box: list[float],
    line_start: int,
    line_end: int,
    blocks: list[dict[str, Any]],
    counter: list[int],
) -> None:
    """Report the span lines that sit between children of a container."""

    if line_end <= line_start:
        return
    entry = block_document("text", box, line_start, line_end)
    entry["source_type"] = "text"
    entry["reading_order"] = counter[0]
    counter[0] += 1
    entry["source_path"] = path
    blocks.append(entry)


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
        page_index=args.page_index,
        image_path=args.image,
        diagnostics=diagnostics,
        parse_error=parse_error,
    )
    # Exit code 0 even on a parse failure: the document itself carries the
    # structured error plus the raw evidence, and the adapter turns that into a
    # typed exception. A non-zero exit would discard stdout and lose the only
    # copy of the original JSON.
    document = result_document(
        "mineru",
        engine_version,
        args.page_index,
        lines,
        blocks=blocks,
        direction=reported_direction(raw.get("direction") if isinstance(raw, dict) else None),
        diagnostics=diagnostics,
        raw_evidence=evidence,
    )
    sys.stdout.buffer.write((json.dumps(document, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()

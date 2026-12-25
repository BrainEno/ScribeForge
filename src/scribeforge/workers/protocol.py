from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from typing import Any, BinaryIO

SUPPORTED_SCHEMA_VERSIONS = (1, 2)


def write_json_line(payload: dict[str, Any], stream: BinaryIO | None = None) -> None:
    """Write one UTF-8 JSON line to ``stream`` (defaulting to ``sys.stdout.buffer``)."""

    target = stream if stream is not None else sys.stdout.buffer
    target.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
    target.flush()


def isolate_protocol_stdout() -> BinaryIO:
    """Reserve the original stdout pipe for JSONL and route stray output to stderr.

    In-process OCR/layout libraries (ONNX Runtime, loguru, PyTorch, Paddle)
    occasionally print diagnostics directly to ``sys.stdout`` or OS file
    descriptor 1. Duplicating FD 1 into a private binary stream and pointing
    FD 1 and ``sys.stdout`` at ``sys.stderr`` guarantees those logs never
    corrupt the worker's JSONL protocol.
    """

    if os.environ.get("SCRIBEFORGE_WORKER_KEEP_FD1", "").strip() != "1":
        try:
            stdout_fd = sys.stdout.fileno()
            stderr_fd = sys.stderr.fileno()
        except Exception:  # noqa: BLE001 - test streams without OS fds
            stdout_fd = -1
            stderr_fd = -1
        if stdout_fd >= 0 and stderr_fd >= 0:
            try:
                sys.stdout.flush()
                sys.stderr.flush()
                protocol_fd = os.dup(stdout_fd)
                os.dup2(stderr_fd, stdout_fd)
                sys.stdout = sys.stderr
                return os.fdopen(protocol_fd, "wb", buffering=0)
            except OSError:
                pass
    return sys.stdout.buffer


def serve_jsonl_requests(
    handler: Callable[[str, int], dict[str, Any]],
    *,
    ready_payload: dict[str, Any],
    stdin: BinaryIO | None = None,
    protocol_out: BinaryIO | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> None:
    """Run the shared UTF-8 JSONL persistent-worker loop over stdio.

    Emits ``ready_payload`` once, then serves ``{"image": ..., "page_index": ...}``
    requests sequentially until ``{"shutdown": true}`` or stdin EOF. Per-page
    exceptions are isolated into ``{"ok": false, "error": ...}`` responses so
    a single corrupt page never terminates the warm worker process.
    """

    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = protocol_out if protocol_out is not None else sys.stdout.buffer
    shutdown_called = False

    def _run_shutdown() -> None:
        nonlocal shutdown_called
        if shutdown_called:
            return
        shutdown_called = True
        if on_shutdown is not None:
            on_shutdown()

    write_json_line(ready_payload, stream=out_stream)
    try:
        for raw_line in in_stream:
            text = raw_line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                request = json.loads(text)
                if not isinstance(request, dict):
                    raise TypeError("request must be a JSON object")
                if request.get("shutdown"):
                    _run_shutdown()
                    write_json_line({"ok": True, "shutdown": True}, stream=out_stream)
                    break
                image = str(request["image"])
                page_index = int(request["page_index"])
                document = handler(image, page_index)
                write_json_line({"ok": True, "document": document}, stream=out_stream)
            except Exception as exc:  # noqa: BLE001 - isolate per-page errors in warm loop
                write_json_line(
                    {"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                    stream=out_stream,
                )
    finally:
        _run_shutdown()


def run_engine_command(command: list[str] | tuple[str, ...]) -> None:
    """Forward engine diagnostics without buffering them inside the worker.

    The parent Python launcher owns bounded capture and process-tree cleanup.
    Engine stdout is routed to stderr so the worker's final JSON remains the
    only stdout payload.
    """

    subprocess.run(command, check=True, stdout=sys.stderr, stderr=sys.stderr)


#: Canonical structural labels shared by the worker contract and the domain
#: layer. Workers translate engine-specific labels into these values; anything
#: unrecognised becomes ``unknown`` so a new engine category never fails a page.
CANONICAL_BLOCK_LABELS = (
    "text",
    "title",
    "footnote",
    "figure",
    "table",
    "header",
    "footer",
    "formula",
    "marginalia",
    "unknown",
)

_ENGINE_LABEL_ALIASES = {
    "paragraph": "text",
    "heading": "title",
    "page_footnote": "footnote",
    "image": "figure",
    "page_header": "header",
    "page_footer": "footer",
    "interline_equation": "formula",
    "aside_text": "marginalia",
    "list": "text",
    "ref_text": "text",
    # MinerU Middle JSON 2.0 block types. Without these a real MinerU title or
    # table of contents collapses to "unknown", and chapter detection plus the
    # furniture filter lose the structure the engine actually reported.
    "doc_title": "title",
    "paragraph_title": "title",
    "index": "text",
    "page_number": "footer",
    "equation": "formula",
    "inline_equation": "formula",
    "algorithm_body": "text",
    "image_caption": "text",
    "table_caption": "text",
    "chart_caption": "text",
    "code_caption": "text",
    "image_footnote": "footnote",
    "table_footnote": "footnote",
    "chart_footnote": "footnote",
    "code_footnote": "footnote",
    # Visual bodies report their parent's canonical label so a stray body block
    # still lands in the right structural bucket instead of "unknown".
    "image_body": "figure",
    "table_body": "table",
    "chart_body": "figure",
    "code_body": "text",
    # Surya layout labels.
    "picture": "figure",
    "diagram": "figure",
    "caption": "text",
    "listitem": "text",
    "list_item": "text",
    "sectionheader": "title",
    "section_header": "title",
    "pageheader": "header",
    "pagefooter": "footer",
    "textinlinemath": "formula",
    "subsectionheader": "title",
    "code": "text",
    "reference": "text",
    "tableofcontents": "text",
    "chemicalformula": "formula",
    "footnote_marker": "text",
}


PAGE_DIRECTIONS = ("horizontal-lr", "horizontal-rl", "vertical-rl", "vertical-lr")


def reported_direction(value: object) -> str | None:
    """Return a canonical direction string only if the engine actually gave one.

    Workers must not substitute a constant for a missing value: a fabricated
    ``horizontal-lr`` is indistinguishable from an engine asserting horizontal
    text, and that suppresses the geometry-based direction detection the
    pipeline relies on for vertical pages.
    """

    if not isinstance(value, str):
        return None
    candidate = value.strip().lower()
    return candidate if candidate in PAGE_DIRECTIONS else None


def canonical_block_label(label: object) -> str:
    """Map an engine block label to a canonical label without ever raising."""

    if not isinstance(label, str):
        return "unknown"
    value = label.strip().lower()
    value = _ENGINE_LABEL_ALIASES.get(value, value)
    return value if value in CANONICAL_BLOCK_LABELS else "unknown"


def normalize_polygon(points: list[list[float]], width: float, height: float) -> list[float]:
    """Convert a pixel polygon into a normalized box clamped to the page.

    Real engines routinely return detection polygons that touch or spill a few
    pixels past the page edge (margins cropped by the scanner, deskewed images,
    blocks flush against the trim). Clamping keeps that evidence usable instead
    of rejecting the entire page because the geometry left the 0..1 range. A
    box that lands entirely outside the page collapses onto the nearest edge
    rather than describing area that the page does not contain.
    """

    if width <= 0 or height <= 0:
        raise ValueError("page dimensions must be positive")
    if not points:
        raise ValueError("polygon must not be empty")
    xs = [float(point[0]) for point in points]
    ys = [float(point[1]) for point in points]
    # Clamp in pixel space so the normalized width/height stay the exact
    # difference of two in-range coordinates.
    left = min(max(min(xs), 0.0), width)
    right = min(max(max(xs), 0.0), width)
    top = min(max(min(ys), 0.0), height)
    bottom = min(max(max(ys), 0.0), height)
    return [
        left / width,
        top / height,
        (right - left) / width,
        (bottom - top) / height,
    ]


def clamp_box(values: list[float]) -> list[float]:
    """Clamp an already-normalized ``[x, y, w, h]`` box into the page."""

    if len(values) != 4:
        raise ValueError("box must contain x, y, width, height")
    x, y, width, height = (float(value) for value in values)
    x = min(max(x, 0.0), 1.0)
    y = min(max(y, 0.0), 1.0)
    width = min(max(width, 0.0), 1.0 - x)
    height = min(max(height, 0.0), 1.0 - y)
    return [x, y, width, height]


def result_document(
    engine: str,
    engine_version: str,
    page_index: int,
    lines: list[dict[str, Any]],
    *,
    blocks: list[dict[str, Any]] | None = None,
    direction: str | None = None,
    diagnostics: list[dict[str, Any]] | None = None,
    raw_evidence: dict[str, Any] | None = None,
    schema_version: int = 2,
) -> dict[str, Any]:
    """Build the versioned JSON document a worker prints on stdout.

    Version 2 adds ``blocks`` (structural regions with a label and a line range)
    and ``direction`` (reading order). Version 1 remains supported by the adapter
    so an out-of-date worker degrades to "no block evidence" instead of failing.

    ``diagnostics`` records content the parser could not turn into text (with
    the raw value and its JSON path) and ``raw_evidence`` carries provenance
    for the run: parser version, source digest, capture time and, when the page
    failed to parse, the original middle-JSON plus the traceback. Both are
    optional so v1/v2 workers that predate them keep working unchanged.

    ``direction`` is omitted unless the worker really knows it. Emitting a
    constant ``horizontal-lr`` would be read as "this engine inspected the page
    and it is horizontal", which suppresses geometry-based direction detection
    and mis-pairs every vertical page. Silence is the honest answer for engines
    that do not report a direction.
    """

    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(f"unsupported worker schema version: {schema_version}")
    if direction is not None and direction not in PAGE_DIRECTIONS:
        raise ValueError(f"unknown page direction: {direction}")
    document: dict[str, Any] = {
        "schema_version": schema_version,
        "engine": engine,
        "engine_version": engine_version,
        "page_index": page_index,
        "lines": lines,
    }
    if schema_version >= 2:
        if direction is not None:
            document["direction"] = direction
        document["blocks"] = blocks if blocks is not None else []
        if diagnostics is not None:
            document["diagnostics"] = diagnostics
        if raw_evidence is not None:
            document["raw_evidence"] = raw_evidence
    return document


def block_document(
    block_type: str,
    box: list[float] | None,
    line_start: int,
    line_end: int,
    *,
    bbox_missing: bool = False,
) -> dict[str, Any]:
    """Build one v2 block entry covering ``lines[line_start:line_end]``.

    When ``bbox_missing`` is true, ``box`` is a placeholder and must not be
    interpreted as valid geometry by downstream consumers.
    """

    if line_start < 0 or line_end < line_start:
        raise ValueError("block line range must be a non-empty forward range")
    entry: dict[str, Any] = {
        "type": block_type,
        "box": clamp_box(box) if box is not None else [0.0, 0.0, 0.0, 0.0],
        "line_start": line_start,
        "line_end": line_end,
    }
    if bbox_missing:
        entry["bbox_missing"] = True
    return entry

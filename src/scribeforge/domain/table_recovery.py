"""Geometry-based OCR table grid reconstructor with prose false-positive guards.

Recovers structured tables from OCR bounding-box fragments without relying on
brittle ruled lines (which often vanish on aged or low-contrast scans):
- X-interval column track clustering & Y-baseline row track clustering
- Multi-column (`colspan`) and multi-row (`rowspan`) span inference
- Header-row detection (typography + numeric-below-text heuristic)
- Strict anti-false-positive prose guard so 2-column body prose is not misclassified
- Semantic HTML `<table>`, GitHub-flavored Markdown, and RFC-4180 CSV emitters
"""

from __future__ import annotations

import csv
import html
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

BBox = tuple[float, float, float, float]

_NUMERIC_CELL_RE = re.compile(r"^[+-]?[$¥€£]?\s*\d[\d,.\s/%-]*$")
_PROSE_SENTENCE_RE = re.compile(r"[。！？.!?]\s*$")


@dataclass(frozen=True)
class TableCellFragment:
    """Single OCR text box candidate inside a potential table region."""

    text: str
    bbox: BBox
    font_size: float = 11.0
    is_bold: bool = False
    confidence: float = 0.95

    @property
    def x0(self) -> float:
        return float(self.bbox[0])

    @property
    def y0(self) -> float:
        return float(self.bbox[1])

    @property
    def x1(self) -> float:
        return float(self.bbox[2])

    @property
    def y1(self) -> float:
        return float(self.bbox[3])

    @property
    def cx(self) -> float:
        return 0.5 * (self.x0 + self.x1)

    @property
    def cy(self) -> float:
        return 0.5 * (self.y0 + self.y1)

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)


@dataclass(frozen=True)
class TableRecoveryConfig:
    """Tunable thresholds for table grid clustering and prose rejection."""

    min_rows: int = 2
    min_cols: int = 2
    row_merge_tolerance_ratio: float = 0.55
    col_overlap_min_ratio: float = 0.15
    min_grid_density: float = 0.42
    max_prose_cell_avg_chars: float = 65.0
    max_prose_sentence_ratio: float = 0.55


@dataclass(frozen=True)
class GridCell:
    """Resolved logical cell in a reconstructed table grid."""

    row: int
    col: int
    text: str
    rowspan: int = 1
    colspan: int = 1
    is_header: bool = False
    is_numeric: bool = False


@dataclass(frozen=True)
class ReconstructedTable:
    """Complete reconstructed table with logical grid, spans, and confidence."""

    num_rows: int
    num_cols: int
    header_row_count: int
    cells: tuple[GridCell, ...]
    density: float
    confidence: float
    column_bounds: tuple[tuple[float, float], ...]
    row_bounds: tuple[tuple[float, float], ...]
    diagnostics: tuple[str, ...] = field(default_factory=tuple)

    def to_matrix(self) -> list[list[str]]:
        """Materialize a rectangular 2D text matrix (expanding spans cleanly)."""
        matrix = [["" for _ in range(self.num_cols)] for _ in range(self.num_rows)]
        for cell in self.cells:
            if 0 <= cell.row < self.num_rows and 0 <= cell.col < self.num_cols:
                matrix[cell.row][cell.col] = cell.text
        return matrix

    def to_html(self, caption: str = "") -> str:
        """Emit semantic HTML5 `<table>` preserving `<thead>`, `colspan`, and `rowspan`."""
        by_row: dict[int, list[GridCell]] = {}
        for cell in self.cells:
            by_row.setdefault(cell.row, []).append(cell)
        for row_cells in by_row.values():
            row_cells.sort(key=lambda c: c.col)

        parts: list[str] = ['<table class="sf-table">']
        if caption.strip():
            parts.append(f"  <caption>{html.escape(caption.strip())}</caption>")

        if self.header_row_count > 0:
            parts.append("  <thead>")
            for r in range(self.header_row_count):
                parts.append(_render_html_row(by_row.get(r, []), is_header_row=True))
            parts.append("  </thead>")

        parts.append("  <tbody>")
        for r in range(self.header_row_count, self.num_rows):
            parts.append(_render_html_row(by_row.get(r, []), is_header_row=False))
        parts.append("  </tbody>")
        parts.append("</table>")
        return "\n".join(parts)

    def to_markdown(self) -> str:
        """Emit GitHub-flavored Markdown table."""
        matrix = self.to_matrix()
        if not matrix:
            return ""
        escaped = [
            [cell.replace("|", "\\|").replace("\n", " ").strip() for cell in row] for row in matrix
        ]
        header = escaped[0]
        sep = ["---" for _ in header]
        lines = [
            "| " + " | ".join(header) + " |",
            "| " + " | ".join(sep) + " |",
        ]
        for row in escaped[1:]:
            lines.append("| " + " | ".join(row) + " |")
        return "\n".join(lines)

    def to_csv(self) -> str:
        """Emit RFC-4180 CSV representation."""
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        for row in self.to_matrix():
            writer.writerow(row)
        return buf.getvalue()


def _render_html_row(cells: Sequence[GridCell], *, is_header_row: bool) -> str:
    tag = "th" if is_header_row else "td"
    rendered: list[str] = []
    for cell in cells:
        attrs: list[str] = []
        if cell.colspan > 1:
            attrs.append(f'colspan="{cell.colspan}"')
        if cell.rowspan > 1:
            attrs.append(f'rowspan="{cell.rowspan}"')
        if cell.is_numeric and not is_header_row:
            attrs.append('class="num"')
        attr_str = (" " + " ".join(attrs)) if attrs else ""
        rendered.append(f"<{tag}{attr_str}>{html.escape(cell.text)}</{tag}>")
    return "    <tr>" + "".join(rendered) + "</tr>"


def _cluster_1d_tracks(
    intervals: Sequence[tuple[float, float]],
    tolerance: float,
) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda iv: (iv[0], iv[1]))
    tracks: list[tuple[float, float]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_s, prev_e = tracks[-1]
        if start <= prev_e + tolerance:
            tracks[-1] = (prev_s, max(prev_e, end))
        else:
            tracks.append((start, end))
    return tracks


def cluster_row_tracks(
    fragments: Sequence[TableCellFragment],
    config: TableRecoveryConfig | None = None,
) -> list[tuple[float, float]]:
    """Cluster cell fragments into horizontal row bands."""
    if not fragments:
        return []
    cfg = config or TableRecoveryConfig()
    heights = sorted(f.height for f in fragments if f.height > 0.0)
    med_h = heights[len(heights) // 2] if heights else 16.0
    tol = max(2.0, med_h * (cfg.row_merge_tolerance_ratio * 0.25))
    # Use core vertical interval (slightly shrunk) so touching lines don't falsely merge
    core_intervals: list[tuple[float, float]] = []
    for f in fragments:
        pad = min(f.height * 0.18, med_h * 0.20)
        core_intervals.append((f.y0 + pad, max(f.y0 + pad + 1.0, f.y1 - pad)))
    return _cluster_1d_tracks(core_intervals, tolerance=tol)


def cluster_column_tracks(
    fragments: Sequence[TableCellFragment],
    row_tracks: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Cluster cell fragments into vertical column tracks, ignoring spanning cells."""
    if not fragments:
        return []
    # Estimate typical single-cell width from rows with >= 2 cells so spanning headers
    # don't collapse distinct columns into one merged interval.
    by_row: dict[int, list[TableCellFragment]] = {}
    for frag in fragments:
        r_idx = _find_primary_track(frag.y0, frag.y1, row_tracks)
        if r_idx is not None:
            by_row.setdefault(r_idx, []).append(frag)

    multi_cell_frags = [f for row_list in by_row.values() if len(row_list) >= 2 for f in row_list]
    basis = multi_cell_frags if multi_cell_frags else list(fragments)
    if not basis:
        return []

    widths = sorted(f.width for f in basis if f.width > 0.0)
    med_w = widths[len(widths) // 2] if widths else 80.0
    # Exclude unusually wide spanning cells (> 1.85x median single-cell width) from track seeding
    seed_frags = [f for f in basis if f.width <= med_w * 1.85]
    if len(seed_frags) < 2:
        seed_frags = basis

    intervals = [(f.x0, f.x1) for f in seed_frags]
    return _cluster_1d_tracks(intervals, tolerance=2.0)


def _find_primary_track(
    start: float,
    end: float,
    tracks: Sequence[tuple[float, float]],
) -> int | None:
    best_idx: int | None = None
    best_overlap = -1.0
    mid = 0.5 * (start + end)
    for idx, (t0, t1) in enumerate(tracks):
        ov = max(0.0, min(end, t1) - max(start, t0))
        if ov > best_overlap:
            best_overlap = ov
            best_idx = idx
    if best_overlap > 0.0:
        return best_idx
    # Nearest track by midpoint
    if not tracks:
        return None
    return min(range(len(tracks)), key=lambda i: abs(mid - 0.5 * (tracks[i][0] + tracks[i][1])))


def _find_spanned_tracks(
    start: float,
    end: float,
    tracks: Sequence[tuple[float, float]],
    min_overlap_ratio: float = 0.25,
) -> tuple[int, int]:
    """Return (first_index, span_count) of tracks substantially overlapped by [start, end]."""
    matched: list[int] = []
    for idx, (t0, t1) in enumerate(tracks):
        track_len = max(1e-6, t1 - t0)
        ov = max(0.0, min(end, t1) - max(start, t0))
        if (ov / track_len) >= min_overlap_ratio:
            matched.append(idx)
    if not matched:
        primary = _find_primary_track(start, end, tracks)
        return (primary or 0, 1)
    return matched[0], (matched[-1] - matched[0] + 1)


def is_probable_table_region(
    fragments: Sequence[TableCellFragment],
    config: TableRecoveryConfig | None = None,
) -> tuple[bool, str]:
    """Guard against misclassifying 2-column body prose as a data table."""
    cfg = config or TableRecoveryConfig()
    if len(fragments) < cfg.min_rows * cfg.min_cols:
        return False, "too_few_fragments"

    avg_chars = sum(len(f.text.strip()) for f in fragments) / len(fragments)
    if avg_chars > cfg.max_prose_cell_avg_chars:
        return False, f"avg_cell_chars_too_high:{avg_chars:.1f}"

    prose_like = sum(
        1
        for f in fragments
        if len(f.text.strip()) >= 28 and _PROSE_SENTENCE_RE.search(f.text.strip())
    )
    prose_ratio = prose_like / len(fragments)
    if prose_ratio >= cfg.max_prose_sentence_ratio:
        return False, f"prose_sentence_ratio_too_high:{prose_ratio:.2f}"

    return True, "ok"


def reconstruct_table_from_fragments(
    fragments: Sequence[TableCellFragment],
    config: TableRecoveryConfig | None = None,
) -> ReconstructedTable | None:
    """Reconstruct a structured table grid from OCR cell fragments, or return None if prose."""
    cfg = config or TableRecoveryConfig()
    ok, _reason = is_probable_table_region(fragments, cfg)
    if not ok:
        return None

    row_tracks = cluster_row_tracks(fragments, cfg)
    if len(row_tracks) < cfg.min_rows:
        return None

    col_tracks = cluster_column_tracks(fragments, row_tracks)
    if len(col_tracks) < cfg.min_cols:
        return None

    num_rows = len(row_tracks)
    num_cols = len(col_tracks)

    # Map fragments to (row, col, rowspan, colspan) slots
    slot_texts: dict[tuple[int, int], list[TableCellFragment]] = {}
    slot_spans: dict[tuple[int, int], tuple[int, int]] = {}
    occupied: set[tuple[int, int]] = set()

    ordered_frags = sorted(fragments, key=lambda f: (f.y0, f.x0))
    for frag in ordered_frags:
        r0, rspan = _find_spanned_tracks(frag.y0, frag.y1, row_tracks, min_overlap_ratio=0.35)
        c0, cspan = _find_spanned_tracks(frag.x0, frag.x1, col_tracks, min_overlap_ratio=0.25)
        key = (r0, c0)
        slot_texts.setdefault(key, []).append(frag)
        prev_rs, prev_cs = slot_spans.get(key, (1, 1))
        slot_spans[key] = (max(prev_rs, rspan), max(prev_cs, cspan))
        for rr in range(r0, min(num_rows, r0 + rspan)):
            for cc in range(c0, min(num_cols, c0 + cspan)):
                occupied.add((rr, cc))

    density = len(occupied) / max(1, num_rows * num_cols)
    if density < cfg.min_grid_density:
        return None

    # Infer whether row 0 is a header row
    row0_frags = [f for (r, _), flist in slot_texts.items() if r == 0 for f in flist]
    body_frags = [f for (r, _), flist in slot_texts.items() if r > 0 for f in flist]
    row0_bold = bool(row0_frags) and all(f.is_bold for f in row0_frags)
    row0_non_numeric = bool(row0_frags) and not any(
        _NUMERIC_CELL_RE.match(f.text.strip()) for f in row0_frags
    )
    body_has_numeric = any(_NUMERIC_CELL_RE.match(f.text.strip()) for f in body_frags)
    row0_spans = any(cs > 1 for (r, _), (_, cs) in slot_spans.items() if r == 0)
    header_rows = 1 if (row0_bold or (row0_non_numeric and body_has_numeric) or row0_spans) else 0

    cells: list[GridCell] = []
    covered_by_span: set[tuple[int, int]] = set()

    for r in range(num_rows):
        for c in range(num_cols):
            if (r, c) in covered_by_span:
                continue
            frags_here = slot_texts.get((r, c), [])
            rspan, cspan = slot_spans.get((r, c), (1, 1))
            # Clamp span so it does not overrun table bounds
            rspan = min(rspan, num_rows - r)
            cspan = min(cspan, num_cols - c)
            for rr in range(r, r + rspan):
                for cc in range(c, c + cspan):
                    if (rr, cc) != (r, c):
                        covered_by_span.add((rr, cc))
            joined = " ".join(f.text.strip() for f in frags_here if f.text.strip())
            is_num = bool(joined) and bool(_NUMERIC_CELL_RE.match(joined))
            cells.append(
                GridCell(
                    row=r,
                    col=c,
                    text=joined,
                    rowspan=rspan,
                    colspan=cspan,
                    is_header=r < header_rows,
                    is_numeric=is_num,
                )
            )

    mean_conf = sum(f.confidence for f in fragments) / len(fragments)
    confidence = round(min(0.99, max(0.30, 0.55 * density + 0.45 * mean_conf)), 4)

    diagnostics: list[str] = [f"grid:{num_rows}x{num_cols}", f"density:{density:.2f}"]
    if header_rows:
        diagnostics.append(f"header_rows:{header_rows}")

    return ReconstructedTable(
        num_rows=num_rows,
        num_cols=num_cols,
        header_row_count=header_rows,
        cells=tuple(cells),
        density=round(density, 4),
        confidence=confidence,
        column_bounds=tuple(col_tracks),
        row_bounds=tuple(row_tracks),
        diagnostics=tuple(diagnostics),
    )

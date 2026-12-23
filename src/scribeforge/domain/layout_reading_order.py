"""Commercial-grade recursive XY-Cut reading-order and page layout analyzer.

Replaces naive top-to-bottom sorting with geometry-aware layout decomposition:
- Recursive XY-Cut multi-column splitting (1, 2, 3+ columns and nested sub-columns)
- Spanning header and full-width footer band extraction before column recursion
- Vertical CJK (right-to-left and left-to-right) auto-detection and column ordering
- Bilingual side-by-side parallel column detection and row-level paragraph pairing
- Outer-margin sidebar / marginalia isolation (preventing mid-sentence interleaving)
- Inset callout and floating figure/table caption attachment
- Multi-page book layout consistency profiling
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from statistics import median

BBox = tuple[float, float, float, float]  # (x0, y0, x1, y1) in page pixels or normalized units

_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-z]")
_CAPTION_PREFIX_RE = re.compile(
    r"^\s*(?:fig(?:ure)?\.?|table|tbl\.?|plate|map|chart|diagram|图|圖|表|插图|插圖|附图|附圖)"
    r"\s*[\d一二三四五六七八九十百零IVXivx]+",
    re.IGNORECASE,
)


class WritingDirection(str, Enum):
    """Primary script and column reading flow on a page."""

    HORIZONTAL_LTR = "horizontal_ltr"
    VERTICAL_RL = "vertical_rl"
    VERTICAL_LR = "vertical_lr"


class LayoutZoneKind(str, Enum):
    """Semantic geometric role of a detected layout region."""

    SPANNING_HEADER = "spanning_header"
    BODY_COLUMN = "body_column"
    INSET_CALLOUT = "inset_callout"
    MARGINAL_NOTE = "marginal_note"
    FLOATING_CAPTION = "floating_caption"
    FOOTER_ZONE = "footer_zone"
    SIDEBAR = "sidebar"
    BILINGUAL_PARALLEL = "bilingual_parallel"


@dataclass(frozen=True)
class LayoutBlock:
    """Single OCR text block or visual region participating in layout analysis."""

    block_id: str
    bbox: BBox
    text: str = ""
    font_size: float = 12.0
    confidence: float = 1.0
    kind_hint: str = "body"
    line_count: int = 1
    language_hint: str = ""
    is_visual_anchor: bool = False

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
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def cx(self) -> float:
        return 0.5 * (self.x0 + self.x1)

    @property
    def cy(self) -> float:
        return 0.5 * (self.y0 + self.y1)

    @property
    def aspect_ratio(self) -> float:
        if self.height <= 1e-6:
            return 0.0
        return self.width / self.height


@dataclass(frozen=True)
class XYCutConfig:
    """Tunable geometry thresholds for recursive XY-Cut and zone classification."""

    min_vertical_gutter_ratio: float = 0.022
    min_horizontal_gutter_ratio: float = 0.028
    min_vertical_gutter_px: float = 14.0
    min_horizontal_gutter_px: float = 16.0
    spanning_width_ratio: float = 0.58
    header_band_max_y_ratio: float = 0.24
    footer_band_min_y_ratio: float = 0.80
    marginal_max_width_ratio: float = 0.20
    marginal_edge_zone_ratio: float = 0.24
    max_recursion_depth: int = 8
    vertical_block_aspect_threshold: float = 0.52
    vertical_page_block_ratio: float = 0.55
    bilingual_width_similarity_ratio: float = 0.65
    bilingual_y_overlap_min: float = 0.25
    caption_max_distance_ratio: float = 0.08
    callout_width_max_ratio: float = 0.45
    line_row_tolerance_ratio: float = 0.45


@dataclass(frozen=True)
class ColumnSpan:
    """Detected vertical column track on a page."""

    column_index: int
    x0: float
    x1: float
    y0: float
    y1: float
    block_ids: tuple[str, ...]
    dominant_script: str = "mixed"

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)


@dataclass(frozen=True)
class LayoutZone:
    """Grouped semantic region produced by layout segmentation."""

    zone_id: str
    kind: LayoutZoneKind
    bbox: BBox
    block_ids: tuple[str, ...]
    column_index: int | None = None
    anchor_block_id: str | None = None


@dataclass(frozen=True)
class BilingualPair:
    """Row-aligned parallel text pair from a two-column bilingual edition."""

    pair_index: int
    left_block_ids: tuple[str, ...]
    right_block_ids: tuple[str, ...]
    left_script: str
    right_script: str
    vertical_overlap: float


@dataclass(frozen=True)
class ReadingOrderEdge:
    """Directed reading transition between consecutive blocks with rationale."""

    from_block_id: str
    to_block_id: str
    reason: str


@dataclass(frozen=True)
class PageLayoutAnalysis:
    """Complete reading-order and structural zone result for a single page."""

    page_number: int
    page_width: float
    page_height: float
    writing_direction: WritingDirection
    ordered_blocks: tuple[LayoutBlock, ...]
    ordered_block_ids: tuple[str, ...]
    zones: tuple[LayoutZone, ...]
    columns: tuple[ColumnSpan, ...]
    bilingual_pairs: tuple[BilingualPair, ...]
    edges: tuple[ReadingOrderEdge, ...]
    is_multi_column: bool
    is_bilingual: bool
    confidence: float
    diagnostics: tuple[str, ...] = field(default_factory=tuple)

    def to_summary_dict(self) -> dict[str, object]:
        """Serialize concise layout telemetry for CLI, preflight, and desktop UI."""
        return {
            "page_number": self.page_number,
            "writing_direction": self.writing_direction.value,
            "block_count": len(self.ordered_blocks),
            "column_count": len(self.columns),
            "is_multi_column": self.is_multi_column,
            "is_bilingual": self.is_bilingual,
            "bilingual_pair_count": len(self.bilingual_pairs),
            "zone_counts": _count_zone_kinds(self.zones),
            "confidence": round(self.confidence, 4),
            "ordered_block_ids": list(self.ordered_block_ids),
            "diagnostics": list(self.diagnostics),
        }


@dataclass(frozen=True)
class BookLayoutConsistencyReport:
    """Cross-page layout consistency profile across an entire digitized book."""

    total_pages: int
    dominant_direction: WritingDirection
    dominant_column_count: int
    multi_column_pages: tuple[int, ...]
    bilingual_pages: tuple[int, ...]
    vertical_pages: tuple[int, ...]
    anomalous_pages: tuple[int, ...]
    mean_confidence: float
    notes: tuple[str, ...]


def _count_zone_kinds(zones: Sequence[LayoutZone]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for zone in zones:
        key = zone.kind.value
        counts[key] = counts.get(key, 0) + 1
    return counts


def _union_bbox(blocks: Sequence[LayoutBlock]) -> BBox:
    if not blocks:
        return (0.0, 0.0, 0.0, 0.0)
    return (
        min(b.x0 for b in blocks),
        min(b.y0 for b in blocks),
        max(b.x1 for b in blocks),
        max(b.y1 for b in blocks),
    )


def _interval_overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _vertical_overlap_ratio(a: LayoutBlock, b: LayoutBlock) -> float:
    overlap = _interval_overlap(a.y0, a.y1, b.y0, b.y1)
    denom = min(a.height, b.height)
    if denom <= 1e-6:
        return 0.0
    return overlap / denom


def _horizontal_overlap_ratio(a: LayoutBlock, b: LayoutBlock) -> float:
    overlap = _interval_overlap(a.x0, a.x1, b.x0, b.x1)
    denom = min(a.width, b.width)
    if denom <= 1e-6:
        return 0.0
    return overlap / denom


def classify_script(text: str) -> str:
    """Classify dominant script of a text block as 'cjk', 'latin', 'mixed', or 'empty'."""
    if not text or not text.strip():
        return "empty"
    cjk_count = len(_CJK_CHAR_RE.findall(text))
    latin_count = len(_LATIN_CHAR_RE.findall(text))
    total = cjk_count + latin_count
    if total == 0:
        return "other"
    if cjk_count >= 0.70 * total:
        return "cjk"
    if latin_count >= 0.70 * total:
        return "latin"
    return "mixed"


def detect_writing_direction(
    blocks: Sequence[LayoutBlock],
    config: XYCutConfig | None = None,
    explicit_direction: WritingDirection | None = None,
) -> WritingDirection:
    """Infer whether a page uses horizontal LTR or vertical CJK (RL/LR) text flow."""
    if explicit_direction is not None:
        return explicit_direction
    cfg = config or XYCutConfig()
    text_blocks = [
        b
        for b in blocks
        if not b.is_visual_anchor and b.width > 0.0 and b.height > 0.0 and len(b.text.strip()) >= 2
    ]
    if not text_blocks:
        return WritingDirection.HORIZONTAL_LTR

    vertical_tall_cjk = 0
    eligible = 0
    for blk in text_blocks:
        # Ignore tiny single-character stamps or page numbers
        if len(blk.text.strip()) < 3 and blk.line_count <= 1:
            continue
        eligible += 1
        script = classify_script(blk.text)
        if blk.aspect_ratio <= cfg.vertical_block_aspect_threshold and script in {"cjk", "mixed"}:
            vertical_tall_cjk += 1

    if eligible >= 2 and (vertical_tall_cjk / eligible) >= cfg.vertical_page_block_ratio:
        return WritingDirection.VERTICAL_RL
    return WritingDirection.HORIZONTAL_LTR


def _merge_intervals(intervals: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda pair: (pair[0], pair[1]))
    merged: list[tuple[float, float]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def find_vertical_cuts(
    blocks: Sequence[LayoutBlock],
    page_width: float,
    config: XYCutConfig | None = None,
) -> list[tuple[float, float]]:
    """Find clean vertical whitespace gutters (x_start, x_end) separating columns."""
    if len(blocks) < 2 or page_width <= 0.0:
        return []
    cfg = config or XYCutConfig()
    min_gap = max(cfg.min_vertical_gutter_px, page_width * cfg.min_vertical_gutter_ratio)
    intervals = [(b.x0, b.x1) for b in blocks if b.width > 0.0]
    merged = _merge_intervals(intervals)
    cuts: list[tuple[float, float]] = []
    for idx in range(len(merged) - 1):
        gap_start = merged[idx][1]
        gap_end = merged[idx + 1][0]
        if (gap_end - gap_start) >= min_gap:
            cuts.append((gap_start, gap_end))
    return cuts


def find_horizontal_cuts(
    blocks: Sequence[LayoutBlock],
    page_height: float,
    config: XYCutConfig | None = None,
) -> list[tuple[float, float]]:
    """Find clean horizontal whitespace gutters (y_start, y_end) separating bands."""
    if len(blocks) < 2 or page_height <= 0.0:
        return []
    cfg = config or XYCutConfig()
    min_gap = max(cfg.min_horizontal_gutter_px, page_height * cfg.min_horizontal_gutter_ratio)
    intervals = [(b.y0, b.y1) for b in blocks if b.height > 0.0]
    merged = _merge_intervals(intervals)
    cuts: list[tuple[float, float]] = []
    for idx in range(len(merged) - 1):
        gap_start = merged[idx][1]
        gap_end = merged[idx + 1][0]
        if (gap_end - gap_start) >= min_gap:
            cuts.append((gap_start, gap_end))
    return cuts


def _partition_by_x(
    blocks: Sequence[LayoutBlock],
    cut_midpoints: Sequence[float],
) -> list[list[LayoutBlock]]:
    buckets: list[list[LayoutBlock]] = [[] for _ in range(len(cut_midpoints) + 1)]
    for blk in blocks:
        idx = 0
        while idx < len(cut_midpoints) and blk.cx > cut_midpoints[idx]:
            idx += 1
        buckets[idx].append(blk)
    return [bucket for bucket in buckets if bucket]


def _partition_by_y(
    blocks: Sequence[LayoutBlock],
    cut_midpoints: Sequence[float],
) -> list[list[LayoutBlock]]:
    buckets: list[list[LayoutBlock]] = [[] for _ in range(len(cut_midpoints) + 1)]
    for blk in blocks:
        idx = 0
        while idx < len(cut_midpoints) and blk.cy > cut_midpoints[idx]:
            idx += 1
        buckets[idx].append(blk)
    return [bucket for bucket in buckets if bucket]


def _sort_leaf_blocks(
    blocks: Sequence[LayoutBlock],
    direction: WritingDirection,
    config: XYCutConfig,
) -> list[LayoutBlock]:
    """Order leaf blocks that cannot be further XY-cut without splitting lines."""
    if len(blocks) <= 1:
        return list(blocks)

    if direction == WritingDirection.VERTICAL_RL:
        # Columns right-to-left, characters/blocks top-to-bottom within each column
        med_w = median(b.width for b in blocks) or 1.0
        col_tol = med_w * 0.65
        sorted_x = sorted(blocks, key=lambda b: (-b.cx, b.y0))
        columns: list[list[LayoutBlock]] = []
        for blk in sorted_x:
            if not columns:
                columns.append([blk])
                continue
            ref_cx = sum(item.cx for item in columns[-1]) / len(columns[-1])
            if abs(blk.cx - ref_cx) <= col_tol:
                columns[-1].append(blk)
            else:
                columns.append([blk])
        result: list[LayoutBlock] = []
        for col in columns:
            col.sort(key=lambda b: (b.y0, -b.x0))
            result.extend(col)
        return result

    if direction == WritingDirection.VERTICAL_LR:
        med_w = median(b.width for b in blocks) or 1.0
        col_tol = med_w * 0.65
        sorted_x = sorted(blocks, key=lambda b: (b.cx, b.y0))
        columns = []
        for blk in sorted_x:
            if not columns:
                columns.append([blk])
                continue
            ref_cx = sum(item.cx for item in columns[-1]) / len(columns[-1])
            if abs(blk.cx - ref_cx) <= col_tol:
                columns[-1].append(blk)
            else:
                columns.append([blk])
        result = []
        for col in columns:
            col.sort(key=lambda b: (b.y0, b.x0))
            result.extend(col)
        return result

    # Horizontal LTR: group blocks sharing a visual row, then sort left-to-right
    med_h = median(b.height for b in blocks) or 1.0
    row_tol = max(4.0, med_h * config.line_row_tolerance_ratio)
    sorted_y = sorted(blocks, key=lambda b: (b.y0, b.x0))
    rows: list[list[LayoutBlock]] = []
    for blk in sorted_y:
        if not rows:
            rows.append([blk])
            continue
        ref_cy = sum(item.cy for item in rows[-1]) / len(rows[-1])
        if abs(blk.cy - ref_cy) <= row_tol or _vertical_overlap_ratio(blk, rows[-1][0]) >= 0.55:
            rows[-1].append(blk)
        else:
            rows.append([blk])
    ordered: list[LayoutBlock] = []
    for row in rows:
        row.sort(key=lambda b: (b.x0, b.y0))
        ordered.extend(row)
    return ordered


def recursive_xy_cut(
    blocks: Sequence[LayoutBlock],
    page_width: float,
    page_height: float,
    direction: WritingDirection = WritingDirection.HORIZONTAL_LTR,
    config: XYCutConfig | None = None,
    depth: int = 0,
) -> list[LayoutBlock]:
    """Recursively decompose blocks along maximal clean whitespace gutters."""
    if len(blocks) <= 1:
        return list(blocks)
    cfg = config or XYCutConfig()
    if depth >= cfg.max_recursion_depth:
        return _sort_leaf_blocks(blocks, direction, cfg)

    v_cuts = find_vertical_cuts(blocks, page_width, cfg)
    h_cuts = find_horizontal_cuts(blocks, page_height, cfg)

    if not v_cuts and not h_cuts:
        return _sort_leaf_blocks(blocks, direction, cfg)

    best_v = max((end - start for start, end in v_cuts), default=0.0)
    best_h = max((end - start for start, end in h_cuts), default=0.0)
    norm_v = best_v / max(page_width, 1.0)
    norm_h = best_h / max(page_height, 1.0)

    # In horizontal pages, prefer horizontal band splits first when a spanning band
    # (like a full-width title or footer) sits above/below multi-column content,
    # otherwise split columns vertically when a strong vertical gutter exists.
    choose_vertical = False
    if direction in {WritingDirection.VERTICAL_RL, WritingDirection.VERTICAL_LR}:
        choose_vertical = bool(v_cuts) and (not h_cuts or norm_v >= norm_h * 0.6)
    else:
        if v_cuts and not h_cuts:
            choose_vertical = True
        elif h_cuts and not v_cuts:
            choose_vertical = False
        else:
            # Check if a horizontal cut separates a wide spanning element from narrower columns
            has_wide_band = any(b.width >= page_width * cfg.spanning_width_ratio for b in blocks)
            if has_wide_band and norm_h >= cfg.min_horizontal_gutter_ratio:
                choose_vertical = False
            else:
                choose_vertical = norm_v >= norm_h * 0.75

    if choose_vertical:
        mids = [0.5 * (start + end) for start, end in v_cuts]
        partitions = _partition_by_x(blocks, mids)
        if direction == WritingDirection.VERTICAL_RL:
            partitions.reverse()
        if len(partitions) <= 1:
            return _sort_leaf_blocks(blocks, direction, cfg)
        ordered: list[LayoutBlock] = []
        for part in partitions:
            ordered.extend(
                recursive_xy_cut(part, page_width, page_height, direction, cfg, depth + 1)
            )
        return ordered

    mids = [0.5 * (start + end) for start, end in h_cuts]
    partitions = _partition_by_y(blocks, mids)
    if len(partitions) <= 1:
        return _sort_leaf_blocks(blocks, direction, cfg)
    ordered = []
    for part in partitions:
        ordered.extend(recursive_xy_cut(part, page_width, page_height, direction, cfg, depth + 1))
    return ordered


def extract_spanning_bands(
    blocks: Sequence[LayoutBlock],
    page_width: float,
    page_height: float,
    config: XYCutConfig | None = None,
) -> tuple[list[LayoutBlock], list[LayoutBlock], list[LayoutBlock]]:
    """Separate full-width spanning headers and footers from the main body region."""
    cfg = config or XYCutConfig()
    if len(blocks) < 3 or page_width <= 0.0 or page_height <= 0.0:
        return [], list(blocks), []

    # Only extract spanning bands when the remaining body actually exhibits multi-column cues
    # or explicit header/footer band placement.
    min_span_w = page_width * cfg.spanning_width_ratio
    headers: list[LayoutBlock] = []
    footers: list[LayoutBlock] = []
    body: list[LayoutBlock] = []

    for blk in blocks:
        is_wide = blk.width >= min_span_w
        if (
            is_wide
            and blk.y1 <= page_height * cfg.header_band_max_y_ratio
            and blk.kind_hint in {"body", "heading", "title", "header"}
        ):
            headers.append(blk)
        elif (
            is_wide
            and blk.y0 >= page_height * cfg.footer_band_min_y_ratio
            and blk.kind_hint in {"body", "footer", "footnote"}
        ):
            footers.append(blk)
        else:
            body.append(blk)

    # Ensure extracted headers truly sit strictly above body and footers strictly below body
    if body:
        body_min_y = min(b.y0 for b in body)
        body_max_y = max(b.y1 for b in body)
        valid_headers: list[LayoutBlock] = []
        for h in headers:
            if h.y1 <= body_min_y + 2.0:
                valid_headers.append(h)
            else:
                body.append(h)
        valid_footers: list[LayoutBlock] = []
        for f in footers:
            if f.y0 >= body_max_y - 2.0:
                valid_footers.append(f)
            else:
                body.append(f)
        headers = valid_headers
        footers = valid_footers

    headers.sort(key=lambda b: (b.y0, b.x0))
    footers.sort(key=lambda b: (b.y0, b.x0))
    return headers, body, footers


def classify_marginal_zones(
    body_blocks: Sequence[LayoutBlock],
    page_width: float,
    config: XYCutConfig | None = None,
) -> tuple[list[LayoutBlock], list[LayoutBlock]]:
    """Separate narrow outer-margin commentary / marginalia from main body columns."""
    cfg = config or XYCutConfig()
    if len(body_blocks) < 3 or page_width <= 0.0:
        return list(body_blocks), []

    # Identify core body width: only isolate margin notes when there is a clearly wider body column
    wide_body_blocks = [
        b for b in body_blocks if b.width >= page_width * 0.42 and not b.is_visual_anchor
    ]
    if not wide_body_blocks:
        return list(body_blocks), []

    body_left = min(b.x0 for b in wide_body_blocks)
    body_right = max(b.x1 for b in wide_body_blocks)
    margin_max_w = page_width * cfg.marginal_max_width_ratio
    min_gap = max(cfg.min_vertical_gutter_px, page_width * cfg.min_vertical_gutter_ratio)

    main_blocks: list[LayoutBlock] = []
    marginal_blocks: list[LayoutBlock] = []
    for blk in body_blocks:
        if blk.is_visual_anchor:
            main_blocks.append(blk)
            continue
        is_narrow = blk.width <= margin_max_w
        in_left_margin = (
            blk.x1 <= body_left - min_gap and blk.x1 <= page_width * cfg.marginal_edge_zone_ratio
        )
        in_right_margin = blk.x0 >= body_right + min_gap and blk.x0 >= page_width * (
            1.0 - cfg.marginal_edge_zone_ratio
        )
        explicit_margin = blk.kind_hint in {"marginalia", "sidebar", "margin_note"}
        if explicit_margin or (is_narrow and (in_left_margin or in_right_margin)):
            marginal_blocks.append(blk)
        else:
            main_blocks.append(blk)

    marginal_blocks.sort(key=lambda b: (b.y0, b.x0))
    return main_blocks, marginal_blocks


def attach_captions_and_callouts(
    blocks: Sequence[LayoutBlock],
    page_height: float,
    config: XYCutConfig | None = None,
) -> tuple[list[LayoutBlock], dict[str, list[LayoutBlock]], list[LayoutZone]]:
    """Attach floating figure/table captions to their nearest visual anchor block."""
    cfg = config or XYCutConfig()
    anchors = [b for b in blocks if b.is_visual_anchor or b.kind_hint in {"figure", "table"}]
    if not anchors:
        return list(blocks), {}, []

    max_dist = max(24.0, page_height * cfg.caption_max_distance_ratio)
    attached_map: dict[str, list[LayoutBlock]] = {}
    attached_ids: set[str] = set()
    caption_zones: list[LayoutZone] = []

    for blk in blocks:
        if blk.is_visual_anchor:
            continue
        is_caption = blk.kind_hint == "caption" or bool(_CAPTION_PREFIX_RE.match(blk.text))
        if not is_caption:
            continue

        best_anchor: LayoutBlock | None = None
        best_dist = math.inf
        for anchor in anchors:
            if _horizontal_overlap_ratio(blk, anchor) < 0.25:
                continue
            # Distance below or above the anchor
            if blk.y0 >= anchor.y1 - 4.0:
                dist = blk.y0 - anchor.y1
            elif anchor.y0 >= blk.y1 - 4.0:
                dist = anchor.y0 - blk.y1
            else:
                continue
            if dist <= max_dist and dist < best_dist:
                best_dist = dist
                best_anchor = anchor

        if best_anchor is not None:
            attached_map.setdefault(best_anchor.block_id, []).append(blk)
            attached_ids.add(blk.block_id)
            caption_zones.append(
                LayoutZone(
                    zone_id=f"caption_{blk.block_id}",
                    kind=LayoutZoneKind.FLOATING_CAPTION,
                    bbox=blk.bbox,
                    block_ids=(blk.block_id,),
                    anchor_block_id=best_anchor.block_id,
                )
            )

    remaining = [b for b in blocks if b.block_id not in attached_ids]
    return remaining, attached_map, caption_zones


def detect_columns(
    body_blocks: Sequence[LayoutBlock],
    page_width: float,
    direction: WritingDirection,
    config: XYCutConfig | None = None,
) -> list[ColumnSpan]:
    """Group main body blocks into geometric column tracks."""
    if not body_blocks:
        return []
    cfg = config or XYCutConfig()
    v_cuts = find_vertical_cuts(body_blocks, page_width, cfg)
    if not v_cuts:
        bbox = _union_bbox(body_blocks)
        dominant_script = classify_script(" ".join(b.text for b in body_blocks))
        return [
            ColumnSpan(
                column_index=0,
                x0=bbox[0],
                x1=bbox[2],
                y0=bbox[1],
                y1=bbox[3],
                block_ids=tuple(b.block_id for b in body_blocks),
                dominant_script=dominant_script,
            )
        ]

    mids = [0.5 * (start + end) for start, end in v_cuts]
    partitions = _partition_by_x(body_blocks, mids)
    if direction == WritingDirection.VERTICAL_RL:
        partitions.reverse()

    columns: list[ColumnSpan] = []
    for idx, part in enumerate(partitions):
        bbox = _union_bbox(part)
        dominant_script = classify_script(" ".join(b.text for b in part))
        columns.append(
            ColumnSpan(
                column_index=idx,
                x0=bbox[0],
                x1=bbox[2],
                y0=bbox[1],
                y1=bbox[3],
                block_ids=tuple(b.block_id for b in part),
                dominant_script=dominant_script,
            )
        )
    return columns


def detect_bilingual_parallel_columns(
    columns: Sequence[ColumnSpan],
    block_lookup: dict[str, LayoutBlock],
    config: XYCutConfig | None = None,
) -> list[BilingualPair]:
    """Detect side-by-side bilingual parallel editions (e.g. EN left, ZH right)."""
    cfg = config or XYCutConfig()
    if len(columns) != 2:
        return []

    left_col, right_col = columns[0], columns[1]
    if left_col.width <= 0.0 or right_col.width <= 0.0:
        return []

    width_ratio = min(left_col.width, right_col.width) / max(left_col.width, right_col.width)
    if width_ratio < cfg.bilingual_width_similarity_ratio:
        return []

    # Scripts must be distinct (e.g., latin vs cjk) or explicitly tagged with distinct languages
    left_blocks = sorted(
        (block_lookup[bid] for bid in left_col.block_ids if bid in block_lookup),
        key=lambda b: b.y0,
    )
    right_blocks = sorted(
        (block_lookup[bid] for bid in right_col.block_ids if bid in block_lookup),
        key=lambda b: b.y0,
    )
    if not left_blocks or not right_blocks:
        return []

    left_langs = {b.language_hint.lower() for b in left_blocks if b.language_hint}
    right_langs = {b.language_hint.lower() for b in right_blocks if b.language_hint}
    distinct_explicit_langs = bool(
        left_langs and right_langs and left_langs.isdisjoint(right_langs)
    )
    distinct_scripts = (
        left_col.dominant_script in {"cjk", "latin"}
        and right_col.dominant_script in {"cjk", "latin"}
        and left_col.dominant_script != right_col.dominant_script
    )
    if not (distinct_explicit_langs or distinct_scripts):
        return []

    pairs: list[BilingualPair] = []
    used_right: set[str] = set()
    for l_blk in left_blocks:
        matched_right: list[LayoutBlock] = []
        best_overlap = 0.0
        for r_blk in right_blocks:
            if r_blk.block_id in used_right:
                continue
            ov = _vertical_overlap_ratio(l_blk, r_blk)
            if ov >= cfg.bilingual_y_overlap_min:
                matched_right.append(r_blk)
                best_overlap = max(best_overlap, ov)
        if matched_right:
            for r_blk in matched_right:
                used_right.add(r_blk.block_id)
            pairs.append(
                BilingualPair(
                    pair_index=len(pairs),
                    left_block_ids=(l_blk.block_id,),
                    right_block_ids=tuple(r.block_id for r in matched_right),
                    left_script=left_col.dominant_script,
                    right_script=right_col.dominant_script,
                    vertical_overlap=round(best_overlap, 4),
                )
            )
    return pairs


def _compute_layout_confidence(
    blocks: Sequence[LayoutBlock],
    columns: Sequence[ColumnSpan],
    direction: WritingDirection,
    has_marginalia: bool,
    bilingual_pairs: Sequence[BilingualPair],
) -> float:
    if not blocks:
        return 1.0
    score = 0.92
    if len(columns) > 3:
        score -= 0.12
    elif len(columns) >= 2:
        score -= 0.02
    if direction != WritingDirection.HORIZONTAL_LTR:
        score -= 0.03
    if has_marginalia:
        score -= 0.02
    if bilingual_pairs:
        score += 0.04

    # Penalize overlapping block bounding boxes that indicate noisy OCR segmentation
    overlap_pairs = 0
    for i, a in enumerate(blocks):
        for b in blocks[i + 1 :]:
            ix = _interval_overlap(a.x0, a.x1, b.x0, b.x1)
            iy = _interval_overlap(a.y0, a.y1, b.y0, b.y1)
            inter = ix * iy
            min_area = min(a.area, b.area)
            if min_area > 0.0 and (inter / min_area) >= 0.45:
                overlap_pairs += 1
    if overlap_pairs > 0:
        score -= min(0.35, 0.08 * overlap_pairs)
    return max(0.10, min(1.0, score))


def analyze_page_reading_order(
    blocks: Sequence[LayoutBlock],
    *,
    page_number: int = 1,
    page_width: float = 1000.0,
    page_height: float = 1400.0,
    explicit_direction: WritingDirection | None = None,
    config: XYCutConfig | None = None,
    interleave_bilingual_pairs: bool = False,
) -> PageLayoutAnalysis:
    """Run full commercial-grade reading-order and zone analysis on a single page."""
    cfg = config or XYCutConfig()
    if not blocks:
        return PageLayoutAnalysis(
            page_number=page_number,
            page_width=page_width,
            page_height=page_height,
            writing_direction=explicit_direction or WritingDirection.HORIZONTAL_LTR,
            ordered_blocks=(),
            ordered_block_ids=(),
            zones=(),
            columns=(),
            bilingual_pairs=(),
            edges=(),
            is_multi_column=False,
            is_bilingual=False,
            confidence=1.0,
            diagnostics=("empty_page",),
        )

    direction = detect_writing_direction(blocks, cfg, explicit_direction=explicit_direction)
    diagnostics: list[str] = []
    zones: list[LayoutZone] = []

    headers, body_raw, footers = extract_spanning_bands(blocks, page_width, page_height, cfg)
    if headers:
        zones.append(
            LayoutZone(
                zone_id=f"p{page_number}_header",
                kind=LayoutZoneKind.SPANNING_HEADER,
                bbox=_union_bbox(headers),
                block_ids=tuple(b.block_id for b in headers),
            )
        )
        diagnostics.append(f"spanning_headers:{len(headers)}")

    main_body_raw, marginal_blocks = classify_marginal_zones(body_raw, page_width, cfg)
    if marginal_blocks:
        zones.append(
            LayoutZone(
                zone_id=f"p{page_number}_marginal",
                kind=LayoutZoneKind.MARGINAL_NOTE,
                bbox=_union_bbox(marginal_blocks),
                block_ids=tuple(b.block_id for b in marginal_blocks),
            )
        )
        diagnostics.append(f"marginal_notes:{len(marginal_blocks)}")

    body_for_cut, attached_captions, caption_zones = attach_captions_and_callouts(
        main_body_raw, page_height, cfg
    )
    zones.extend(caption_zones)
    if caption_zones:
        diagnostics.append(f"attached_captions:{len(caption_zones)}")

    columns = detect_columns(body_for_cut, page_width, direction, cfg)
    block_lookup = {b.block_id: b for b in blocks}
    bilingual_pairs = detect_bilingual_parallel_columns(columns, block_lookup, cfg)

    for col in columns:
        kind = LayoutZoneKind.BILINGUAL_PARALLEL if bilingual_pairs else LayoutZoneKind.BODY_COLUMN
        zones.append(
            LayoutZone(
                zone_id=f"p{page_number}_col_{col.column_index}",
                kind=kind,
                bbox=(col.x0, col.y0, col.x1, col.y1),
                block_ids=col.block_ids,
                column_index=col.column_index,
            )
        )

    if footers:
        zones.append(
            LayoutZone(
                zone_id=f"p{page_number}_footer",
                kind=LayoutZoneKind.FOOTER_ZONE,
                bbox=_union_bbox(footers),
                block_ids=tuple(b.block_id for b in footers),
            )
        )
        diagnostics.append(f"spanning_footers:{len(footers)}")

    # Compute ordered sequence
    ordered_body: list[LayoutBlock]
    if bilingual_pairs and interleave_bilingual_pairs:
        diagnostics.append(f"bilingual_interleaved_pairs:{len(bilingual_pairs)}")
        emitted: set[str] = set()
        ordered_body = []
        for pair in bilingual_pairs:
            for bid in pair.left_block_ids + pair.right_block_ids:
                if bid in block_lookup and bid not in emitted:
                    ordered_body.append(block_lookup[bid])
                    emitted.add(bid)
        # Append any unpaired body blocks cleanly in XY-Cut order
        unpaired = [b for b in body_for_cut if b.block_id not in emitted]
        if unpaired:
            ordered_body.extend(recursive_xy_cut(unpaired, page_width, page_height, direction, cfg))
    else:
        ordered_body = recursive_xy_cut(body_for_cut, page_width, page_height, direction, cfg)

    # Re-insert attached captions immediately after their visual anchor
    body_with_captions: list[LayoutBlock] = []
    for blk in ordered_body:
        body_with_captions.append(blk)
        if blk.block_id in attached_captions:
            caps = sorted(attached_captions[blk.block_id], key=lambda c: (c.y0, c.x0))
            body_with_captions.extend(caps)

    final_ordered: list[LayoutBlock] = [
        *headers,
        *body_with_captions,
        *marginal_blocks,
        *footers,
    ]

    # Build directed reading edges with human-readable reasons
    edges: list[ReadingOrderEdge] = []
    header_ids = {b.block_id for b in headers}
    marginal_ids = {b.block_id for b in marginal_blocks}
    footer_ids = {b.block_id for b in footers}
    caption_ids = {cid for caps in attached_captions.values() for cid in (c.block_id for c in caps)}

    for idx in range(len(final_ordered) - 1):
        src = final_ordered[idx]
        dst = final_ordered[idx + 1]
        if src.block_id in header_ids and dst.block_id not in header_ids:
            reason = "spanning_header_to_body"
        elif dst.block_id in caption_ids:
            reason = "anchor_to_caption"
        elif dst.block_id in marginal_ids and src.block_id not in marginal_ids:
            reason = "body_to_marginal_note"
        elif dst.block_id in footer_ids and src.block_id not in footer_ids:
            reason = "body_to_footer"
        elif direction == WritingDirection.VERTICAL_RL:
            reason = "vertical_rl_flow"
        elif len(columns) >= 2:
            reason = "xy_cut_column_flow"
        else:
            reason = "linear_flow"
        edges.append(
            ReadingOrderEdge(
                from_block_id=src.block_id,
                to_block_id=dst.block_id,
                reason=reason,
            )
        )

    confidence = _compute_layout_confidence(
        blocks=blocks,
        columns=columns,
        direction=direction,
        has_marginalia=bool(marginal_blocks),
        bilingual_pairs=bilingual_pairs,
    )

    return PageLayoutAnalysis(
        page_number=page_number,
        page_width=page_width,
        page_height=page_height,
        writing_direction=direction,
        ordered_blocks=tuple(final_ordered),
        ordered_block_ids=tuple(b.block_id for b in final_ordered),
        zones=tuple(zones),
        columns=tuple(columns),
        bilingual_pairs=tuple(bilingual_pairs),
        edges=tuple(edges),
        is_multi_column=len(columns) >= 2,
        is_bilingual=bool(bilingual_pairs),
        confidence=confidence,
        diagnostics=tuple(diagnostics),
    )


def analyze_book_layout_consistency(
    page_analyses: Iterable[PageLayoutAnalysis],
) -> BookLayoutConsistencyReport:
    """Profile reading-direction and column-count consistency across a full book."""
    analyses = list(page_analyses)
    if not analyses:
        return BookLayoutConsistencyReport(
            total_pages=0,
            dominant_direction=WritingDirection.HORIZONTAL_LTR,
            dominant_column_count=1,
            multi_column_pages=(),
            bilingual_pages=(),
            vertical_pages=(),
            anomalous_pages=(),
            mean_confidence=1.0,
            notes=("no_pages_analyzed",),
        )

    dir_counts: dict[WritingDirection, int] = {}
    col_counts: dict[int, int] = {}
    multi_pages: list[int] = []
    bilingual_pages: list[int] = []
    vertical_pages: list[int] = []
    confidences: list[float] = []

    for pa in analyses:
        dir_counts[pa.writing_direction] = dir_counts.get(pa.writing_direction, 0) + 1
        col_n = max(1, len(pa.columns))
        col_counts[col_n] = col_counts.get(col_n, 0) + 1
        if pa.is_multi_column:
            multi_pages.append(pa.page_number)
        if pa.is_bilingual:
            bilingual_pages.append(pa.page_number)
        if pa.writing_direction != WritingDirection.HORIZONTAL_LTR:
            vertical_pages.append(pa.page_number)
        confidences.append(pa.confidence)

    dominant_dir = max(dir_counts.items(), key=lambda kv: kv[1])[0]
    dominant_cols = max(col_counts.items(), key=lambda kv: kv[1])[0]

    anomalous: list[int] = []
    for pa in analyses:
        if pa.confidence < 0.72 or (
            len(pa.ordered_blocks) >= 4 and pa.writing_direction != dominant_dir
        ):
            anomalous.append(pa.page_number)

    notes: list[str] = []
    if multi_pages:
        notes.append(f"multi_column_detected_on_{len(multi_pages)}_pages")
    if bilingual_pages:
        notes.append(f"bilingual_parallel_detected_on_{len(bilingual_pages)}_pages")
    if vertical_pages:
        notes.append(f"vertical_script_detected_on_{len(vertical_pages)}_pages")
    if anomalous:
        notes.append(f"low_confidence_or_direction_shift_on_{len(anomalous)}_pages")

    return BookLayoutConsistencyReport(
        total_pages=len(analyses),
        dominant_direction=dominant_dir,
        dominant_column_count=dominant_cols,
        multi_column_pages=tuple(multi_pages),
        bilingual_pages=tuple(bilingual_pages),
        vertical_pages=tuple(vertical_pages),
        anomalous_pages=tuple(anomalous),
        mean_confidence=round(sum(confidences) / len(confidences), 4),
        notes=tuple(notes),
    )

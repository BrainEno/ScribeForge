"""Large-volume (300–600+ page) scan batch triage & anomaly detection planner.

Helps operators process thick scanned books efficiently without wasting GPU/CPU
time on clean pages or missing corrupted/skipped pages:
1. Partitions pages into 4 processing lanes: ``fast_track``, ``standard``,
   ``heavy_restoration``, and ``manual_escalation``.
2. Detects missing page numbers, duplicate page numbers, and Roman-to-Arabic
   frontmatter pagination transitions.
3. Detects mid-book scanner drift (sudden DPI or aspect-ratio shifts).
4. Produces worker batch scheduling estimates and prioritized triage queues.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum


class TriageLane(str, Enum):
    """Processing lane assigned to a scanned page."""

    FAST_TRACK = "fast_track"
    STANDARD = "standard"
    HEAVY_RESTORATION = "heavy_restoration"
    MANUAL_ESCALATION = "manual_escalation"


class SequenceAnomalyKind(str, Enum):
    """Book-level page sequence or scanner consistency anomalies."""

    MISSING_PAGE_NUMBERS = "missing_page_numbers"
    DUPLICATE_PAGE_NUMBER = "duplicate_page_number"
    OUT_OF_ORDER_PAGE = "out_of_order_page"
    DPI_DRIFT = "dpi_drift"
    ASPECT_RATIO_SHIFT = "aspect_ratio_shift"


@dataclass(frozen=True, slots=True)
class PageScanTelemetry:
    """Lightweight optical & geometric telemetry for a single scanned page."""

    scan_index: int
    width_px: int
    height_px: int
    dpi: int
    skew_deg: float
    blur_score: float  # 0.0 (severely blurred) .. 1.0 (crisp)
    contrast_score: float  # 0.0 .. 1.0
    bleed_through_score: float  # 0.0 (none) .. 1.0 (severe)
    curl_severity: float  # 0.0 .. 1.0
    is_two_page_spread: bool = False
    detected_folio: str | None = None  # e.g. "iv", "1", "2", "142"
    ocr_confidence: float | None = None


@dataclass(frozen=True, slots=True)
class PageTriageDecision:
    """Assigned lane, estimated runtime, and rationale for a single page."""

    scan_index: int
    lane: TriageLane
    estimated_seconds: float
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SequenceAnomaly:
    """Book-level pagination or scanner consistency warning."""

    kind: SequenceAnomalyKind
    scan_index: int
    severity: str  # "info", "warning", "critical"
    message: str


@dataclass(frozen=True, slots=True)
class BatchTriagePlan:
    """Complete triage plan for a scanned volume."""

    decisions: tuple[PageTriageDecision, ...]
    anomalies: tuple[SequenceAnomaly, ...]
    lane_counts: dict[str, int]
    estimated_total_seconds: float
    recommended_workers: int
    estimated_wall_seconds: float
    priority_escalation_indices: tuple[int, ...]

    def to_markdown(self) -> str:
        lines = [
            "# 大部头扫描件批量分诊与调度计划",
            "",
            f"- 总页数: {len(self.decisions)}",
            f"- 预计总计算耗时: {self.estimated_total_seconds:.1f}s",
            f"- 建议并发 Worker 数: {self.recommended_workers}",
            f"- 预计墙钟耗时: {self.estimated_wall_seconds:.1f}s",
            f"- 检测到序列/扫描仪异常: {len(self.anomalies)} 项",
            "",
            "## 车道分布",
            "",
            "| 车道 | 页数 |",
            "| --- | ---: |",
        ]
        for lane in TriageLane:
            lines.append(f"| {lane.value} | {self.lane_counts.get(lane.value, 0)} |")
        if self.anomalies:
            lines.extend(["", "## 序列与一致性告警"])
            for anom in self.anomalies[:20]:
                lines.append(
                    f"- [{anom.severity.upper()}] 扫描页 #{anom.scan_index}: {anom.message}"
                )
        return "\n".join(lines)


_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def parse_roman_numeral(token: str) -> int | None:
    """Parse a lowercase/uppercase Roman numeral (1..3999) or return None."""
    s = token.strip().lower()
    if not s or any(ch not in _ROMAN_VALUES for ch in s):
        return None
    total = 0
    prev = 0
    for ch in reversed(s):
        val = _ROMAN_VALUES[ch]
        if val < prev:
            total -= val
        else:
            total += val
            prev = val
    return total if 1 <= total <= 3999 else None


def classify_page_lane(page: PageScanTelemetry) -> PageTriageDecision:
    """Assign a single scanned page to one of the 4 triage lanes."""
    reasons: list[str] = []

    # Manual escalation triggers (unreadable / severely corrupted).
    if page.width_px < 400 or page.height_px < 400:
        reasons.append(f"分辨率过低 ({page.width_px}x{page.height_px})")
    if page.blur_score < 0.22:
        reasons.append(f"严重失焦模糊 (blur={page.blur_score:.2f})")
    if page.contrast_score < 0.18:
        reasons.append(f"极低对比度 (contrast={page.contrast_score:.2f})")
    if page.ocr_confidence is not None and page.ocr_confidence < 0.45:
        reasons.append(f"OCR 置信度过低 ({page.ocr_confidence:.2f})")
    if reasons:
        return PageTriageDecision(
            scan_index=page.scan_index,
            lane=TriageLane.MANUAL_ESCALATION,
            estimated_seconds=12.0,
            reasons=tuple(reasons),
        )

    # Heavy restoration triggers.
    heavy_reasons: list[str] = []
    if page.is_two_page_spread:
        heavy_reasons.append("跨页双面扫描需中缝拆分")
    if page.bleed_through_score >= 0.45:
        heavy_reasons.append(f"显著透印 (bleed={page.bleed_through_score:.2f})")
    if page.curl_severity >= 0.40:
        heavy_reasons.append(f"书脊弯曲需展平 (curl={page.curl_severity:.2f})")
    if abs(page.skew_deg) >= 3.0:
        heavy_reasons.append(f"大角度倾斜 ({page.skew_deg:+.1f}°)")
    if heavy_reasons:
        return PageTriageDecision(
            scan_index=page.scan_index,
            lane=TriageLane.HEAVY_RESTORATION,
            estimated_seconds=6.5,
            reasons=tuple(heavy_reasons),
        )

    # Fast-track clean scans.
    if (
        page.dpi >= 280
        and abs(page.skew_deg) <= 0.6
        and page.blur_score >= 0.78
        and page.contrast_score >= 0.72
        and page.bleed_through_score <= 0.12
        and page.curl_severity <= 0.10
    ):
        return PageTriageDecision(
            scan_index=page.scan_index,
            lane=TriageLane.FAST_TRACK,
            estimated_seconds=1.2,
            reasons=("清晰规范扫描件，可走快速通道",),
        )

    std_reasons: list[str] = []
    if abs(page.skew_deg) > 0.6:
        std_reasons.append(f"轻微倾斜 ({page.skew_deg:+.1f}°)")
    if page.contrast_score < 0.72:
        std_reasons.append("需自适应对比度增强")
    if not std_reasons:
        std_reasons.append("常规预处理与版面分析")
    return PageTriageDecision(
        scan_index=page.scan_index,
        lane=TriageLane.STANDARD,
        estimated_seconds=2.8,
        reasons=tuple(std_reasons),
    )


def detect_sequence_anomalies(pages: Sequence[PageScanTelemetry]) -> tuple[SequenceAnomaly, ...]:
    """Detect missing/duplicate page numbers and mid-book scanner drift."""
    if not pages:
        return ()
    anomalies: list[SequenceAnomaly] = []
    ordered = sorted(pages, key=lambda p: p.scan_index)

    # 1. DPI & aspect ratio drift against book median.
    median_dpi = statistics.median(p.dpi for p in ordered)
    ratios = [
        (p.width_px / max(p.height_px, 1)) / (2.0 if p.is_two_page_spread else 1.0) for p in ordered
    ]
    median_ratio = statistics.median(ratios)

    for page, norm_ratio in zip(ordered, ratios, strict=True):
        if median_dpi > 0 and abs(page.dpi - median_dpi) / median_dpi >= 0.25:
            anomalies.append(
                SequenceAnomaly(
                    kind=SequenceAnomalyKind.DPI_DRIFT,
                    scan_index=page.scan_index,
                    severity="warning",
                    message=f"DPI 漂移: 当前 {page.dpi} DPI，全书中位数 {int(median_dpi)} DPI",
                )
            )
        if median_ratio > 0 and abs(norm_ratio - median_ratio) / median_ratio >= 0.25:
            anomalies.append(
                SequenceAnomaly(
                    kind=SequenceAnomalyKind.ASPECT_RATIO_SHIFT,
                    scan_index=page.scan_index,
                    severity="warning",
                    message=f"幅面比例突变: 归一化宽高比 {norm_ratio:.2f} (全书中位数 {median_ratio:.2f})",
                )
            )

    # 2. Pagination continuity (Roman frontmatter + Arabic body).
    seen_arabic: dict[int, int] = {}
    last_arabic: int | None = None
    last_roman: int | None = None

    for page in ordered:
        folio = (page.detected_folio or "").strip()
        if not folio:
            continue
        if folio.isdigit():
            num = int(folio)
            if num in seen_arabic:
                anomalies.append(
                    SequenceAnomaly(
                        kind=SequenceAnomalyKind.DUPLICATE_PAGE_NUMBER,
                        scan_index=page.scan_index,
                        severity="critical",
                        message=f"重复页码 {num}（首次出现于扫描页 #{seen_arabic[num]}）",
                    )
                )
            else:
                seen_arabic[num] = page.scan_index

            if last_arabic is not None:
                if num < last_arabic:
                    anomalies.append(
                        SequenceAnomaly(
                            kind=SequenceAnomalyKind.OUT_OF_ORDER_PAGE,
                            scan_index=page.scan_index,
                            severity="critical",
                            message=f"页码倒序: 当前第 {num} 页位于第 {last_arabic} 页之后",
                        )
                    )
                elif num > last_arabic + 1:
                    missing_range = (
                        f"{last_arabic + 1}"
                        if num == last_arabic + 2
                        else f"{last_arabic + 1}–{num - 1}"
                    )
                    anomalies.append(
                        SequenceAnomaly(
                            kind=SequenceAnomalyKind.MISSING_PAGE_NUMBERS,
                            scan_index=page.scan_index,
                            severity="critical",
                            message=f"疑似漏扫页码: 第 {missing_range} 页",
                        )
                    )
            last_arabic = num
        else:
            roman_val = parse_roman_numeral(folio)
            if roman_val is not None:
                if last_roman is not None and roman_val > last_roman + 1:
                    anomalies.append(
                        SequenceAnomaly(
                            kind=SequenceAnomalyKind.MISSING_PAGE_NUMBERS,
                            scan_index=page.scan_index,
                            severity="warning",
                            message=f"前言罗马页码跳跃: {last_roman} -> {roman_val} ({folio})",
                        )
                    )
                last_roman = roman_val

    return tuple(anomalies)


def plan_scan_batch_triage(
    pages: Sequence[PageScanTelemetry],
    *,
    max_workers: int = 8,
) -> BatchTriagePlan:
    """Create a complete triage & scheduling plan for a scanned book."""
    ordered = sorted(pages, key=lambda p: p.scan_index)
    decisions = tuple(classify_page_lane(p) for p in ordered)
    anomalies = detect_sequence_anomalies(ordered)

    lane_counts = {lane.value: 0 for lane in TriageLane}
    total_seconds = 0.0
    escalations: list[int] = []
    for dec in decisions:
        lane_counts[dec.lane.value] += 1
        total_seconds += dec.estimated_seconds
        if dec.lane == TriageLane.MANUAL_ESCALATION:
            escalations.append(dec.scan_index)

    n_pages = len(decisions)
    if n_pages <= 20:
        workers = min(2, max_workers)
    elif n_pages <= 150:
        workers = min(4, max_workers)
    else:
        workers = min(8, max_workers)
    workers = max(1, workers)
    wall_seconds = round(total_seconds / workers, 1)

    return BatchTriagePlan(
        decisions=decisions,
        anomalies=anomalies,
        lane_counts=lane_counts,
        estimated_total_seconds=round(total_seconds, 1),
        recommended_workers=workers,
        estimated_wall_seconds=wall_seconds,
        priority_escalation_indices=tuple(escalations),
    )

"""Commercial scan defect taxonomy, illumination gradient analysis, and repair planner.

Analyzes per-page scan metrics (contrast, background uniformity, noise density,
skew angle, spine warp, yellowing warmth, stamp saturation, and estimated DPI)
to produce structured defect diagnostics and deterministic repair action plans.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum


class ScanDefectKind(str, Enum):
    """Taxonomy of physical and scanning defects in digitized books."""

    LOW_RESOLUTION = "low_resolution"
    SEVERE_SKEW = "severe_skew"
    SPINE_CURVATURE = "spine_curvature"
    PAPER_YELLOWING = "paper_yellowing"
    DARK_SCANNER_BORDER = "dark_scanner_border"
    INK_BLEED_THROUGH = "ink_bleed_through"
    FOXING_AND_SPECKLES = "foxing_and_speckles"
    LIBRARY_STAMP_OVERLAY = "library_stamp_overlay"
    UNEVEN_ILLUMINATION = "uneven_illumination"
    LOW_CONTRAST_FADED_INK = "low_contrast_faded_ink"


class DefectSeverity(str, Enum):
    """Impact severity of a detected scan defect on OCR accuracy."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True)
class RawScanMetrics:
    """Measured optical and geometric properties of a single scanned page."""

    page_number: int
    width_px: int
    height_px: int
    estimated_dpi: float = 300.0
    skew_angle_deg: float = 0.0
    max_spine_shift_px: float = 0.0
    contrast_ratio: float = 0.78  # 0..1
    background_uniformity: float = 0.90  # 0..1
    yellowing_index: float = 0.05  # 0..1
    border_darkness_ratio: float = 0.02  # 0..1
    bleed_through_index: float = 0.04  # 0..1
    speckle_density: float = 0.01  # 0..1
    colored_stamp_ratio: float = 0.0  # 0..1


@dataclass(frozen=True)
class DetectedScanDefect:
    """Structured defect finding with concrete automated repair step."""

    kind: ScanDefectKind
    severity: DefectSeverity
    measured_value: float
    threshold: float
    recommended_action: str


@dataclass(frozen=True)
class PageScanDiagnosticReport:
    """Complete defect diagnosis and repair plan for a single scanned page."""

    page_number: int
    health_score: float  # 0..100
    defects: tuple[DetectedScanDefect, ...]
    repair_pipeline: tuple[str, ...]
    needs_human_rescan: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "page_number": self.page_number,
            "health_score": round(self.health_score, 2),
            "defect_count": len(self.defects),
            "defects": [
                {
                    "kind": d.kind.value,
                    "severity": d.severity.value,
                    "measured_value": round(d.measured_value, 4),
                    "recommended_action": d.recommended_action,
                }
                for d in self.defects
            ],
            "repair_pipeline": list(self.repair_pipeline),
            "needs_human_rescan": self.needs_human_rescan,
        }


@dataclass(frozen=True)
class BookScanHealthSummary:
    """Book-wide scan quality diagnostic summary across all pages."""

    total_pages: int
    mean_health_score: float
    defect_counts: dict[str, int] = field(default_factory=dict)
    rescan_candidate_pages: tuple[int, ...] = ()
    recommended_global_steps: tuple[str, ...] = ()


def diagnose_page_scan(metrics: RawScanMetrics) -> PageScanDiagnosticReport:
    """Diagnose scan defects and assemble an ordered automated repair pipeline."""
    defects: list[DetectedScanDefect] = []
    actions: list[str] = []
    penalty = 0.0

    if metrics.estimated_dpi < 200.0:
        sev = DefectSeverity.HIGH if metrics.estimated_dpi < 140.0 else DefectSeverity.MEDIUM
        penalty += 22.0 if sev == DefectSeverity.HIGH else 12.0
        defects.append(
            DetectedScanDefect(
                ScanDefectKind.LOW_RESOLUTION,
                sev,
                metrics.estimated_dpi,
                200.0,
                "upscale_lanczos_2x_or_rescan_300dpi",
            )
        )
        actions.append("upscale_lanczos_2x")

    if metrics.border_darkness_ratio >= 0.08:
        sev = (
            DefectSeverity.HIGH if metrics.border_darkness_ratio >= 0.18 else DefectSeverity.MEDIUM
        )
        penalty += 10.0 if sev == DefectSeverity.HIGH else 5.0
        defects.append(
            DetectedScanDefect(
                ScanDefectKind.DARK_SCANNER_BORDER,
                sev,
                metrics.border_darkness_ratio,
                0.08,
                "auto_crop_dark_scanner_borders",
            )
        )
        actions.append("auto_crop_borders")

    if abs(metrics.skew_angle_deg) >= 0.35:
        sev = DefectSeverity.HIGH if abs(metrics.skew_angle_deg) >= 2.0 else DefectSeverity.MEDIUM
        penalty += 14.0 if sev == DefectSeverity.HIGH else 6.0
        defects.append(
            DetectedScanDefect(
                ScanDefectKind.SEVERE_SKEW,
                sev,
                abs(metrics.skew_angle_deg),
                0.35,
                "fine_deskew_subdegree",
            )
        )
        actions.append("fine_deskew")

    if metrics.max_spine_shift_px >= 6.0:
        sev = DefectSeverity.HIGH if metrics.max_spine_shift_px >= 16.0 else DefectSeverity.MEDIUM
        penalty += 16.0 if sev == DefectSeverity.HIGH else 8.0
        defects.append(
            DetectedScanDefect(
                ScanDefectKind.SPINE_CURVATURE,
                sev,
                metrics.max_spine_shift_px,
                6.0,
                "polynomial_spine_dewarp",
            )
        )
        actions.append("spine_dewarp")

    if metrics.colored_stamp_ratio >= 0.015:
        sev = DefectSeverity.MEDIUM if metrics.colored_stamp_ratio >= 0.05 else DefectSeverity.LOW
        penalty += 8.0 if sev == DefectSeverity.MEDIUM else 3.0
        defects.append(
            DetectedScanDefect(
                ScanDefectKind.LIBRARY_STAMP_OVERLAY,
                sev,
                metrics.colored_stamp_ratio,
                0.015,
                "suppress_red_blue_library_stamps",
            )
        )
        actions.append("suppress_stamps")

    if metrics.yellowing_index >= 0.22:
        sev = DefectSeverity.MEDIUM if metrics.yellowing_index >= 0.45 else DefectSeverity.LOW
        penalty += 9.0 if sev == DefectSeverity.MEDIUM else 4.0
        defects.append(
            DetectedScanDefect(
                ScanDefectKind.PAPER_YELLOWING,
                sev,
                metrics.yellowing_index,
                0.22,
                "neutralize_aged_paper_yellowing",
            )
        )
        actions.append("neutralize_yellowing")

    if metrics.bleed_through_index >= 0.18:
        sev = DefectSeverity.HIGH if metrics.bleed_through_index >= 0.35 else DefectSeverity.MEDIUM
        penalty += 15.0 if sev == DefectSeverity.HIGH else 8.0
        defects.append(
            DetectedScanDefect(
                ScanDefectKind.INK_BLEED_THROUGH,
                sev,
                metrics.bleed_through_index,
                0.18,
                "suppress_reverse_ink_bleed_through",
            )
        )
        actions.append("suppress_bleed_through")

    if metrics.speckle_density >= 0.04:
        sev = DefectSeverity.MEDIUM if metrics.speckle_density >= 0.10 else DefectSeverity.LOW
        penalty += 8.0 if sev == DefectSeverity.MEDIUM else 4.0
        defects.append(
            DetectedScanDefect(
                ScanDefectKind.FOXING_AND_SPECKLES,
                sev,
                metrics.speckle_density,
                0.04,
                "punctuation_safe_despeckle",
            )
        )
        actions.append("despeckle_safe")

    if metrics.background_uniformity < 0.72:
        sev = DefectSeverity.HIGH if metrics.background_uniformity < 0.50 else DefectSeverity.MEDIUM
        penalty += 12.0 if sev == DefectSeverity.HIGH else 6.0
        defects.append(
            DetectedScanDefect(
                ScanDefectKind.UNEVEN_ILLUMINATION,
                sev,
                metrics.background_uniformity,
                0.72,
                "sauvola_local_adaptive_binarization",
            )
        )
        actions.append("sauvola_binarize")

    if metrics.contrast_ratio < 0.48:
        sev = DefectSeverity.HIGH if metrics.contrast_ratio < 0.30 else DefectSeverity.MEDIUM
        penalty += 18.0 if sev == DefectSeverity.HIGH else 9.0
        defects.append(
            DetectedScanDefect(
                ScanDefectKind.LOW_CONTRAST_FADED_INK,
                sev,
                metrics.contrast_ratio,
                0.48,
                "wolf_jolion_contrast_binarization",
            )
        )
        actions.append("wolf_jolion_binarize")

    health_score = max(0.0, min(100.0, 100.0 - penalty))
    needs_rescan = health_score < 42.0 or metrics.estimated_dpi < 120.0
    return PageScanDiagnosticReport(
        page_number=metrics.page_number,
        health_score=health_score,
        defects=tuple(defects),
        repair_pipeline=tuple(actions),
        needs_human_rescan=needs_rescan,
    )


def summarize_book_scan_health(
    pages: Sequence[RawScanMetrics],
) -> BookScanHealthSummary:
    """Aggregate per-page diagnostics across an entire scanned book."""
    if not pages:
        return BookScanHealthSummary(total_pages=0, mean_health_score=100.0)

    reports = [diagnose_page_scan(p) for p in pages]
    defect_counts: dict[str, int] = {}
    action_counts: dict[str, int] = {}
    rescan_pages: list[int] = []

    for rep in reports:
        if rep.needs_human_rescan:
            rescan_pages.append(rep.page_number)
        for d in rep.defects:
            defect_counts[d.kind.value] = defect_counts.get(d.kind.value, 0) + 1
        for act in rep.repair_pipeline:
            action_counts[act] = action_counts.get(act, 0) + 1

    threshold = max(1, round(len(reports) * 0.25))
    global_steps = tuple(
        act
        for act, cnt in sorted(action_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        if cnt >= threshold
    )
    mean_health = sum(r.health_score for r in reports) / len(reports)
    return BookScanHealthSummary(
        total_pages=len(reports),
        mean_health_score=round(mean_health, 2),
        defect_counts=defect_counts,
        rescan_candidate_pages=tuple(rescan_pages),
        recommended_global_steps=global_steps,
    )

"""Commercial book-era scan restoration profiles and automatic preset recommender."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class BinarizationStrategy(str, Enum):
    """Adaptive thresholding mode for scan restoration."""

    NONE = "none"
    SAUVOLA = "sauvola"
    WOLF_JOLION = "wolf_jolion"


class BookEraCategory(str, Enum):
    """Historical/physical category of the source printed book."""

    CLASSICAL_WOODBLOCK = "classical_woodblock"
    REPUBLIC_LEAD_TYPE = "republic_lead_type"
    AGED_PAPERBACK = "aged_paperback"
    ACADEMIC_SCAN = "academic_scan"
    LIBRARY_MICROFILM = "library_microfilm"
    BILINGUAL_EDITION = "bilingual_edition"
    MODERN_PRINT = "modern_print"


@dataclass(frozen=True)
class RestorationProfileSpec:
    """Complete preprocessing, layout, and noise-filter configuration preset."""

    profile_id: str
    display_name: str
    display_name_zh: str
    era: BookEraCategory
    description: str
    enable_spread_split: bool
    spread_rtl: bool
    enable_dewarp: bool
    enable_border_crop: bool
    enable_yellowing_neutralize: bool
    enable_stamp_suppression: bool
    enable_bleed_through_reduction: bool
    enable_despeckle: bool
    binarization: BinarizationStrategy
    sauvola_window: int
    sauvola_k: float
    expected_vertical_cjk: bool
    interleave_bilingual: bool
    aggressive_edge_noise_filter: bool
    recommended_theme_id: str

    def to_dict(self) -> dict[str, object]:
        return {
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "display_name_zh": self.display_name_zh,
            "era": self.era.value,
            "description": self.description,
            "enable_spread_split": self.enable_spread_split,
            "spread_rtl": self.spread_rtl,
            "enable_dewarp": self.enable_dewarp,
            "enable_border_crop": self.enable_border_crop,
            "enable_yellowing_neutralize": self.enable_yellowing_neutralize,
            "enable_stamp_suppression": self.enable_stamp_suppression,
            "enable_bleed_through_reduction": self.enable_bleed_through_reduction,
            "enable_despeckle": self.enable_despeckle,
            "binarization": self.binarization.value,
            "sauvola_window": self.sauvola_window,
            "sauvola_k": self.sauvola_k,
            "expected_vertical_cjk": self.expected_vertical_cjk,
            "interleave_bilingual": self.interleave_bilingual,
            "aggressive_edge_noise_filter": self.aggressive_edge_noise_filter,
            "recommended_theme_id": self.recommended_theme_id,
        }


@dataclass(frozen=True)
class ScanSampleTelemetry:
    """Aggregate sample-page metrics used to recommend a restoration profile."""

    mean_quality_score: float
    spread_page_ratio: float = 0.0
    curved_page_ratio: float = 0.0
    yellowed_page_ratio: float = 0.0
    stamp_detected_ratio: float = 0.0
    bleed_through_ratio: float = 0.0
    vertical_cjk_ratio: float = 0.0
    multi_column_ratio: float = 0.0
    bilingual_page_ratio: float = 0.0


@dataclass(frozen=True)
class ProfileRecommendation:
    """Recommended restoration profile with confidence and rationale."""

    profile: RestorationProfileSpec
    confidence: float
    reasons: tuple[str, ...]
    runner_up_profile_id: str | None = None


_PROFILES: dict[str, RestorationProfileSpec] = {
    "woodblock-classic-cjk": RestorationProfileSpec(
        profile_id="woodblock-classic-cjk",
        display_name="Classical CJK Woodblock",
        display_name_zh="古籍木刻雕版 / 线装书",
        era=BookEraCategory.CLASSICAL_WOODBLOCK,
        description="Optimized for vertical right-to-left woodblock editions with double-page spreads, red collector seals, and aged xuan paper.",
        enable_spread_split=True,
        spread_rtl=True,
        enable_dewarp=True,
        enable_border_crop=True,
        enable_yellowing_neutralize=True,
        enable_stamp_suppression=True,
        enable_bleed_through_reduction=True,
        enable_despeckle=True,
        binarization=BinarizationStrategy.WOLF_JOLION,
        sauvola_window=31,
        sauvola_k=0.22,
        expected_vertical_cjk=True,
        interleave_bilingual=False,
        aggressive_edge_noise_filter=True,
        recommended_theme_id="classic-cjk-vertical",
    ),
    "republic-lead-type": RestorationProfileSpec(
        profile_id="republic-lead-type",
        display_name="Republic-Era Lead Type",
        display_name_zh="民国铅印 / 早期平装旧书",
        era=BookEraCategory.REPUBLIC_LEAD_TYPE,
        description="Tuned for 1910s-1950s lead-type books with uneven ink density, foxing spots, yellowing, and library stamps.",
        enable_spread_split=True,
        spread_rtl=False,
        enable_dewarp=True,
        enable_border_crop=True,
        enable_yellowing_neutralize=True,
        enable_stamp_suppression=True,
        enable_bleed_through_reduction=True,
        enable_despeckle=True,
        binarization=BinarizationStrategy.SAUVOLA,
        sauvola_window=25,
        sauvola_k=0.26,
        expected_vertical_cjk=False,
        interleave_bilingual=False,
        aggressive_edge_noise_filter=True,
        recommended_theme_id="modern-cjk-literary",
    ),
    "yellowed-paperback-1970s": RestorationProfileSpec(
        profile_id="yellowed-paperback-1970s",
        display_name="Aged Yellowed Paperback",
        display_name_zh="泛黄平装旧书 (1960–1990s)",
        era=BookEraCategory.AGED_PAPERBACK,
        description="Removes warm paper oxidation, spine-shadow gradients, and reverse-side ink bleed without breaking fine strokes.",
        enable_spread_split=False,
        spread_rtl=False,
        enable_dewarp=True,
        enable_border_crop=True,
        enable_yellowing_neutralize=True,
        enable_stamp_suppression=False,
        enable_bleed_through_reduction=True,
        enable_despeckle=True,
        binarization=BinarizationStrategy.SAUVOLA,
        sauvola_window=21,
        sauvola_k=0.28,
        expected_vertical_cjk=False,
        interleave_bilingual=False,
        aggressive_edge_noise_filter=False,
        recommended_theme_id="modern-cjk-literary",
    ),
    "academic-two-column": RestorationProfileSpec(
        profile_id="academic-two-column",
        display_name="Academic Multi-Column Scan",
        display_name_zh="学术专著 / 双栏论文扫描件",
        era=BookEraCategory.ACADEMIC_SCAN,
        description="Preserves fine mathematical subscripts, multi-column XY-Cut reading order, tables, and scholarly footnotes.",
        enable_spread_split=False,
        spread_rtl=False,
        enable_dewarp=False,
        enable_border_crop=True,
        enable_yellowing_neutralize=False,
        enable_stamp_suppression=True,
        enable_bleed_through_reduction=False,
        enable_despeckle=False,
        binarization=BinarizationStrategy.NONE,
        sauvola_window=21,
        sauvola_k=0.25,
        expected_vertical_cjk=False,
        interleave_bilingual=False,
        aggressive_edge_noise_filter=True,
        recommended_theme_id="academic-monograph",
    ),
    "library-microfilm-heavy": RestorationProfileSpec(
        profile_id="library-microfilm-heavy",
        display_name="Library Microfilm / Heavy Noise",
        display_name_zh="图书馆缩微胶片 / 重度噪点扫描",
        era=BookEraCategory.LIBRARY_MICROFILM,
        description="Maximum restoration mode for low-contrast archival microfilm with heavy salt-and-pepper noise, dark borders, and watermarks.",
        enable_spread_split=True,
        spread_rtl=False,
        enable_dewarp=True,
        enable_border_crop=True,
        enable_yellowing_neutralize=True,
        enable_stamp_suppression=True,
        enable_bleed_through_reduction=True,
        enable_despeckle=True,
        binarization=BinarizationStrategy.WOLF_JOLION,
        sauvola_window=35,
        sauvola_k=0.32,
        expected_vertical_cjk=False,
        interleave_bilingual=False,
        aggressive_edge_noise_filter=True,
        recommended_theme_id="eink-minimal",
    ),
    "bilingual-parallel-edition": RestorationProfileSpec(
        profile_id="bilingual-parallel-edition",
        display_name="Bilingual Parallel Edition",
        display_name_zh="中英双语对照版",
        era=BookEraCategory.BILINGUAL_EDITION,
        description="Detects side-by-side bilingual columns and pairs corresponding paragraphs cleanly across scripts.",
        enable_spread_split=False,
        spread_rtl=False,
        enable_dewarp=True,
        enable_border_crop=True,
        enable_yellowing_neutralize=True,
        enable_stamp_suppression=False,
        enable_bleed_through_reduction=False,
        enable_despeckle=False,
        binarization=BinarizationStrategy.NONE,
        sauvola_window=21,
        sauvola_k=0.25,
        expected_vertical_cjk=False,
        interleave_bilingual=True,
        aggressive_edge_noise_filter=False,
        recommended_theme_id="academic-monograph",
    ),
    "clean-modern-print": RestorationProfileSpec(
        profile_id="clean-modern-print",
        display_name="Clean Modern Print",
        display_name_zh="现代清晰印刷版 (无损直通)",
        era=BookEraCategory.MODERN_PRINT,
        description="Lightweight pass-through profile for clean high-DPI modern scans; avoids unnecessary sharpening or binarization.",
        enable_spread_split=False,
        spread_rtl=False,
        enable_dewarp=False,
        enable_border_crop=True,
        enable_yellowing_neutralize=False,
        enable_stamp_suppression=False,
        enable_bleed_through_reduction=False,
        enable_despeckle=False,
        binarization=BinarizationStrategy.NONE,
        sauvola_window=21,
        sauvola_k=0.25,
        expected_vertical_cjk=False,
        interleave_bilingual=False,
        aggressive_edge_noise_filter=False,
        recommended_theme_id="classic-western-serif",
    ),
}


def list_restoration_profiles() -> tuple[RestorationProfileSpec, ...]:
    """Return all 7 built-in commercial restoration profiles."""
    return tuple(_PROFILES.values())


def get_restoration_profile(profile_id: str) -> RestorationProfileSpec:
    """Look up a restoration profile by ID."""
    key = profile_id.strip().lower()
    if key not in _PROFILES:
        valid = ", ".join(sorted(_PROFILES))
        raise KeyError(f"Unknown restoration profile {profile_id!r}. Valid profiles: {valid}")
    return _PROFILES[key]


def recommend_restoration_profile(telemetry: ScanSampleTelemetry) -> ProfileRecommendation:
    """Score all 7 profiles against sample-page telemetry and return the best match."""
    scores: dict[str, float] = {pid: 0.0 for pid in _PROFILES}
    reasons_by_id: dict[str, list[str]] = {pid: [] for pid in _PROFILES}

    if telemetry.vertical_cjk_ratio >= 0.45:
        scores["woodblock-classic-cjk"] += 60.0
        reasons_by_id["woodblock-classic-cjk"].append("vertical_cjk_layout_detected")
    if telemetry.bilingual_page_ratio >= 0.35:
        scores["bilingual-parallel-edition"] += 62.0
        reasons_by_id["bilingual-parallel-edition"].append("bilingual_parallel_columns_detected")
    if telemetry.multi_column_ratio >= 0.40 and telemetry.bilingual_page_ratio < 0.35:
        scores["academic-two-column"] += 45.0
        reasons_by_id["academic-two-column"].append("multi_column_academic_layout")

    if telemetry.mean_quality_score < 55.0:
        scores["library-microfilm-heavy"] += 52.0
        reasons_by_id["library-microfilm-heavy"].append(
            f"very_low_scan_quality({telemetry.mean_quality_score:.0f})"
        )
    elif telemetry.mean_quality_score >= 86.0 and telemetry.yellowed_page_ratio < 0.2:
        scores["clean-modern-print"] += 48.0
        reasons_by_id["clean-modern-print"].append(
            f"high_clean_scan_quality({telemetry.mean_quality_score:.0f})"
        )

    if telemetry.yellowed_page_ratio >= 0.40:
        scores["yellowed-paperback-1970s"] += 34.0
        scores["republic-lead-type"] += 26.0
        reasons_by_id["yellowed-paperback-1970s"].append("paper_yellowing_detected")
        reasons_by_id["republic-lead-type"].append("paper_yellowing_detected")

    if telemetry.stamp_detected_ratio >= 0.25:
        scores["republic-lead-type"] += 24.0
        scores["woodblock-classic-cjk"] += 18.0
        reasons_by_id["republic-lead-type"].append("library_stamps_detected")

    if telemetry.bleed_through_ratio >= 0.30:
        scores["yellowed-paperback-1970s"] += 22.0
        scores["republic-lead-type"] += 18.0
        scores["library-microfilm-heavy"] += 16.0
        reasons_by_id["yellowed-paperback-1970s"].append("ink_bleed_through_detected")

    if telemetry.spread_page_ratio >= 0.40:
        scores["republic-lead-type"] += 16.0
        scores["woodblock-classic-cjk"] += 16.0
        scores["library-microfilm-heavy"] += 12.0
        reasons_by_id["republic-lead-type"].append("two_page_spreads_detected")

    if telemetry.curved_page_ratio >= 0.35:
        scores["yellowed-paperback-1970s"] += 12.0
        scores["republic-lead-type"] += 12.0
        reasons_by_id["yellowed-paperback-1970s"].append("spine_curvature_detected")

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    best_id, best_score = ranked[0]
    runner_id = ranked[1][0] if len(ranked) > 1 and ranked[1][1] > 0.0 else None

    if best_score <= 0.0:
        best_id = "clean-modern-print"
        reasons: tuple[str, ...] = ("default_clean_baseline",)
        conf = 0.70
    else:
        reasons = tuple(reasons_by_id[best_id]) or ("telemetry_score_winner",)
        second_score = ranked[1][1] if len(ranked) > 1 else 0.0
        margin = best_score - second_score
        conf = round(min(0.98, 0.65 + min(0.30, margin / 100.0)), 4)

    return ProfileRecommendation(
        profile=_PROFILES[best_id],
        confidence=conf,
        reasons=reasons,
        runner_up_profile_id=runner_id,
    )

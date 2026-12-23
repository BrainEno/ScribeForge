"""Domain models and geometry contracts for two-page spread detection and splitting.

Many real-world book scans are captured two facing pages at a time on a flatbed
scanner or overhead cradle. Feeding an unsplit double-page spread into OCR
causes left and right page lines to merge across the binding gutter, ruins
running-head detection, and doubles alignment errors.

This module defines the pure, deterministic domain models and coordinate-mapping
primitives for deciding whether an image is a double-page spread and mapping
OCR boxes between split halves and the original spread canvas.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from scribeforge.domain.ocr import BoundingBox


class SpreadReadingOrder(str, Enum):
    """Order in which the two halves of a facing-page spread should be read."""

    LEFT_TO_RIGHT = "left_to_right"
    RIGHT_TO_LEFT = "right_to_left"


class SpreadConfidenceLevel(str, Enum):
    """Qualitative confidence tier for a spread-split decision."""

    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True, slots=True)
class SpreadSplitConfig:
    """Tunable, conservative parameters for double-page spread detection."""

    min_aspect_ratio: float = 1.22
    search_band_start: float = 0.38
    search_band_end: float = 0.62
    min_gutter_score: float = 0.42
    gutter_trim_fraction: float = 0.012
    min_half_width_px: int = 240
    reading_order: SpreadReadingOrder = SpreadReadingOrder.LEFT_TO_RIGHT
    allow_asymmetric_gutter: bool = True

    def __post_init__(self) -> None:
        if self.min_aspect_ratio <= 1.0:
            raise ValueError("min_aspect_ratio must be > 1.0")
        if not (0.1 <= self.search_band_start < self.search_band_end <= 0.9):
            raise ValueError("search_band must satisfy 0.1 <= start < end <= 0.9")
        if not (0.0 <= self.min_gutter_score <= 1.0):
            raise ValueError("min_gutter_score must be in [0.0, 1.0]")
        if not (0.0 <= self.gutter_trim_fraction <= 0.1):
            raise ValueError("gutter_trim_fraction must be in [0.0, 0.1]")
        if self.min_half_width_px < 32:
            raise ValueError("min_half_width_px must be >= 32")


@dataclass(frozen=True, slots=True)
class GutterAnalysis:
    """Measured optical and geometric evidence around a candidate center gutter."""

    image_width: int
    image_height: int
    aspect_ratio: float
    is_spread: bool
    split_x: int
    split_ratio: float
    gutter_width_px: int
    gutter_score: float
    shadow_depth: float
    ink_valley_ratio: float
    symmetry_score: float
    confidence: SpreadConfidenceLevel
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "image_width": self.image_width,
            "image_height": self.image_height,
            "aspect_ratio": round(self.aspect_ratio, 4),
            "is_spread": self.is_spread,
            "split_x": self.split_x,
            "split_ratio": round(self.split_ratio, 4),
            "gutter_width_px": self.gutter_width_px,
            "gutter_score": round(self.gutter_score, 4),
            "shadow_depth": round(self.shadow_depth, 4),
            "ink_valley_ratio": round(self.ink_valley_ratio, 4),
            "symmetry_score": round(self.symmetry_score, 4),
            "confidence": self.confidence.value,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class SplitPageRegion:
    """Exact pixel crop rectangle of one logical page extracted from a spread."""

    logical_side: str  # "left" or "right"
    reading_rank: int  # 0 = first page read, 1 = second page read
    x0: int
    y0: int
    x1: int
    y1: int
    source_width: int
    source_height: int

    @property
    def width(self) -> int:
        return max(0, self.x1 - self.x0)

    @property
    def height(self) -> int:
        return max(0, self.y1 - self.y0)

    def map_box_to_source(self, box: BoundingBox) -> BoundingBox:
        """Map a normalized box from this half-page back to the full spread."""

        if self.source_width <= 0 or self.source_height <= 0:
            raise ValueError("source dimensions must be positive")
        abs_x = self.x0 + box.x * self.width
        abs_y = self.y0 + box.y * self.height
        abs_w = box.width * self.width
        abs_h = box.height * self.height
        norm_x = max(0.0, min(1.0, abs_x / self.source_width))
        norm_y = max(0.0, min(1.0, abs_y / self.source_height))
        norm_w = max(0.0, min(1.0 - norm_x, abs_w / self.source_width))
        norm_h = max(0.0, min(1.0 - norm_y, abs_h / self.source_height))
        return BoundingBox(x=norm_x, y=norm_y, width=norm_w, height=norm_h)

    def to_dict(self) -> dict[str, Any]:
        return {
            "logical_side": self.logical_side,
            "reading_rank": self.reading_rank,
            "x0": self.x0,
            "y0": self.y0,
            "x1": self.x1,
            "y1": self.y1,
            "width": self.width,
            "height": self.height,
        }


def compute_split_regions(
    analysis: GutterAnalysis,
    config: SpreadSplitConfig | None = None,
) -> tuple[SplitPageRegion, ...]:
    """Build ordered logical page crop regions from a :class:`GutterAnalysis`.

    When ``analysis.is_spread`` is ``False``, returns a single full-page region.
    When ``True``, returns two regions ordered according to
    ``config.reading_order`` (LTR: left then right; RTL: right then left).
    """

    cfg = config or SpreadSplitConfig()
    w = analysis.image_width
    h = analysis.image_height
    if not analysis.is_spread:
        return (
            SplitPageRegion(
                logical_side="full",
                reading_rank=0,
                x0=0,
                y0=0,
                x1=w,
                y1=h,
                source_width=w,
                source_height=h,
            ),
        )

    trim = max(0, round(min(analysis.gutter_width_px * 0.35, w * cfg.gutter_trim_fraction)))
    left_x1 = max(cfg.min_half_width_px, min(w - 1, analysis.split_x - trim))
    right_x0 = min(w - cfg.min_half_width_px, max(1, analysis.split_x + trim))
    if left_x1 <= 0 or right_x0 >= w or left_x1 > right_x0:
        left_x1 = analysis.split_x
        right_x0 = analysis.split_x

    left = SplitPageRegion(
        logical_side="left",
        reading_rank=0 if cfg.reading_order is SpreadReadingOrder.LEFT_TO_RIGHT else 1,
        x0=0,
        y0=0,
        x1=left_x1,
        y1=h,
        source_width=w,
        source_height=h,
    )
    right = SplitPageRegion(
        logical_side="right",
        reading_rank=1 if cfg.reading_order is SpreadReadingOrder.LEFT_TO_RIGHT else 0,
        x0=right_x0,
        y0=0,
        x1=w,
        y1=h,
        source_width=w,
        source_height=h,
    )
    if cfg.reading_order is SpreadReadingOrder.RIGHT_TO_LEFT:
        return (right, left)
    return (left, right)


def classify_spread_confidence(score: float, *, is_spread: bool) -> SpreadConfidenceLevel:
    """Map a continuous gutter score in ``[0, 1]`` to a confidence tier."""

    if not is_spread:
        return SpreadConfidenceLevel.NONE
    if score >= 0.75:
        return SpreadConfidenceLevel.HIGH
    if score >= 0.55:
        return SpreadConfidenceLevel.MEDIUM
    return SpreadConfidenceLevel.LOW

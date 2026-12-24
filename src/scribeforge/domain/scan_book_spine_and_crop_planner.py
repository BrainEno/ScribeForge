"""Book-wide margin standardization, recto/verso gutter symmetry & crop planner.

Individual page auto-cropping often produces jittery text-box sizes across a
300-page scanned book. This module computes book-wide median content boxes for
odd (recto) and even (verso) pages separately, enforces a uniform safety margin
around the ink bounding box, flags outlier pages (full-bleed illustrations or
cropped marginalia), and emits deterministic crop rectangles.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum


class PageParity(str, Enum):
    """Odd/even page parity in a bound book."""

    RECTO_ODD = "recto_odd"
    VERSO_EVEN = "verso_even"


@dataclass(frozen=True, slots=True)
class InkBoundingBox:
    """Detected ink content bounding box on a scanned page (pixels)."""

    page_number: int
    page_width: int
    page_height: int
    left: int
    top: int
    right: int
    bottom: int
    is_full_bleed_plate: bool = False

    @property
    def content_width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def content_height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def parity(self) -> PageParity:
        return PageParity.RECTO_ODD if self.page_number % 2 == 1 else PageParity.VERSO_EVEN


@dataclass(frozen=True, slots=True)
class CropRectangle:
    """Standardized pixel crop rectangle for a single page."""

    page_number: int
    left: int
    top: int
    right: int
    bottom: int
    clipped_ink: bool
    is_outlier: bool
    note: str = ""

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


@dataclass(frozen=True, slots=True)
class ParityMarginProfile:
    """Book-level median content geometry for recto or verso pages."""

    parity: PageParity
    sample_count: int
    median_left: int
    median_top: int
    median_content_width: int
    median_content_height: int


@dataclass(frozen=True, slots=True)
class BookCropPlan:
    """Book-wide standardized crop plan and gutter symmetry diagnostics."""

    recto_profile: ParityMarginProfile | None
    verso_profile: ParityMarginProfile | None
    crops: tuple[CropRectangle, ...]
    gutter_asymmetry_px: float
    outlier_pages: tuple[int, ...]
    clipped_pages: tuple[int, ...]

    def to_markdown(self) -> str:
        lines = [
            "# 整书版心统一裁切规划报告",
            "",
            f"- 规划页数: {len(self.crops)}",
            f"- 奇偶页装订中缝对称偏差: {self.gutter_asymmetry_px:.1f} px",
            f"- 异常幅面页（插图/跨版）: {', '.join(f'P.{p}' for p in self.outlier_pages) or '无'}",
            f"- 潜在裁切风险页: {', '.join(f'P.{p}' for p in self.clipped_pages) or '无'}",
        ]
        return "\n".join(lines)


def _build_parity_profile(
    parity: PageParity,
    boxes: Sequence[InkBoundingBox],
) -> ParityMarginProfile | None:
    usable = [
        b
        for b in boxes
        if not b.is_full_bleed_plate and b.content_width > 0 and b.content_height > 0
    ]
    if not usable:
        return None
    return ParityMarginProfile(
        parity=parity,
        sample_count=len(usable),
        median_left=round(statistics.median(b.left for b in usable)),
        median_top=round(statistics.median(b.top for b in usable)),
        median_content_width=round(statistics.median(b.content_width for b in usable)),
        median_content_height=round(statistics.median(b.content_height for b in usable)),
    )


def plan_book_crop_standardization(
    boxes: Sequence[InkBoundingBox],
    *,
    safety_padding_px: int = 48,
    outlier_ratio_threshold: float = 0.22,
    preserve_all_ink: bool = True,
) -> BookCropPlan:
    """Compute uniform recto/verso crop boxes across a scanned book."""
    if not boxes:
        return BookCropPlan(
            recto_profile=None,
            verso_profile=None,
            crops=(),
            gutter_asymmetry_px=0.0,
            outlier_pages=(),
            clipped_pages=(),
        )

    ordered = sorted(boxes, key=lambda b: b.page_number)
    recto_boxes = [b for b in ordered if b.parity == PageParity.RECTO_ODD]
    verso_boxes = [b for b in ordered if b.parity == PageParity.VERSO_EVEN]

    recto_prof = _build_parity_profile(PageParity.RECTO_ODD, recto_boxes)
    verso_prof = _build_parity_profile(PageParity.VERSO_EVEN, verso_boxes)

    # Estimate recto/verso gutter symmetry: recto left margin should mirror verso right margin.
    asymmetry = 0.0
    if recto_prof and verso_prof and verso_boxes:
        verso_right_margins = [
            b.page_width - b.right for b in verso_boxes if not b.is_full_bleed_plate
        ]
        if verso_right_margins:
            median_verso_right = statistics.median(verso_right_margins)
            asymmetry = round(abs(recto_prof.median_left - median_verso_right), 1)

    crops: list[CropRectangle] = []
    outliers: list[int] = []
    clipped_pages: list[int] = []

    for box in ordered:
        if box.is_full_bleed_plate:
            outliers.append(box.page_number)
            crops.append(
                CropRectangle(
                    page_number=box.page_number,
                    left=0,
                    top=0,
                    right=box.page_width,
                    bottom=box.page_height,
                    clipped_ink=False,
                    is_outlier=True,
                    note="全幅插图/图版页，保留完整边界",
                )
            )
            continue

        prof = recto_prof if box.parity == PageParity.RECTO_ODD else verso_prof
        if prof is None:
            prof = recto_prof or verso_prof

        if prof is None:
            crops.append(
                CropRectangle(
                    page_number=box.page_number,
                    left=0,
                    top=0,
                    right=box.page_width,
                    bottom=box.page_height,
                    clipped_ink=False,
                    is_outlier=False,
                    note="空白页保留原幅面",
                )
            )
            continue

        target_w = prof.median_content_width + 2 * safety_padding_px
        target_h = prof.median_content_height + 2 * safety_padding_px

        cx = (box.left + box.right) / 2.0
        cy = (box.top + box.bottom) / 2.0

        crop_l = max(0, round(cx - target_w / 2.0))
        crop_r = min(box.page_width, round(cx + target_w / 2.0))
        crop_t = max(0, round(cy - target_h / 2.0))
        crop_b = min(box.page_height, round(cy + target_h / 2.0))

        w_dev = abs(box.content_width - prof.median_content_width) / max(
            prof.median_content_width, 1
        )
        h_dev = abs(box.content_height - prof.median_content_height) / max(
            prof.median_content_height, 1
        )
        is_outlier = w_dev > outlier_ratio_threshold or h_dev > outlier_ratio_threshold

        would_clip = (
            crop_l > box.left or crop_r < box.right or crop_t > box.top or crop_b < box.bottom
        )
        note = ""
        if would_clip and preserve_all_ink:
            crop_l = max(0, min(crop_l, box.left - safety_padding_px // 2))
            crop_r = min(box.page_width, max(crop_r, box.right + safety_padding_px // 2))
            crop_t = max(0, min(crop_t, box.top - safety_padding_px // 2))
            crop_b = min(box.page_height, max(crop_b, box.bottom + safety_padding_px // 2))
            would_clip = False
            note = "已自动外扩裁切框以保护边缘墨迹/旁注"
        elif would_clip:
            clipped_pages.append(box.page_number)
            note = "固定版心裁切触及墨迹边界，需人工复核"

        if is_outlier:
            outliers.append(box.page_number)

        crops.append(
            CropRectangle(
                page_number=box.page_number,
                left=crop_l,
                top=crop_t,
                right=crop_r,
                bottom=crop_b,
                clipped_ink=would_clip,
                is_outlier=is_outlier,
                note=note,
            )
        )

    return BookCropPlan(
        recto_profile=recto_prof,
        verso_profile=verso_prof,
        crops=tuple(crops),
        gutter_asymmetry_px=asymmetry,
        outlier_pages=tuple(outliers),
        clipped_pages=tuple(clipped_pages),
    )

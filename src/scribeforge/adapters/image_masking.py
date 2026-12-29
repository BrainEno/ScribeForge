"""Pre-OCR adaptive image masking & visual overlay rendering for ignore regions (#321).

- ``apply_ignore_regions_to_image`` fills excluded regions with a locally sampled
  paper-tone median color (or white/black/blur), eliminating stamps, watermarks,
  and dark scan borders BEFORE layout analysis and OCR.
- Enforces a hard safety ceiling (default 60% of total page area) to prevent
  accidentally blanking out an entire book page.
- ``render_ignore_regions_overlay`` renders a color-coded, semi-transparent
  hatched visual preview PNG so humans or multimodal agents can verify region
  placement against the original scan.
- ``mask_page_file`` writes outputs atomically via ``tempfile.mkstemp`` +
  ``os.fsync`` + ``os.replace``.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from scribeforge.domain.ignore_regions import (
    IgnoreRegion,
    IgnoreRegionCategory,
    MaskFillMode,
)

MAX_SAFE_MASKED_AREA_RATIO = 0.60

_CATEGORY_RGBA: dict[IgnoreRegionCategory, tuple[int, int, int, int]] = {
    IgnoreRegionCategory.HEADER: (220, 68, 55, 72),
    IgnoreRegionCategory.FOOTER: (234, 140, 0, 72),
    IgnoreRegionCategory.PAGE_NUMBER: (156, 39, 176, 72),
    IgnoreRegionCategory.STAMP: (198, 40, 40, 88),
    IgnoreRegionCategory.WATERMARK: (0, 137, 123, 72),
    IgnoreRegionCategory.MARGIN_NOTE: (30, 136, 229, 72),
    IgnoreRegionCategory.BINDING_SHADOW: (84, 110, 122, 92),
    IgnoreRegionCategory.CUSTOM: (109, 76, 65, 72),
}


class UnsafeMaskAreaError(ValueError):
    """Raised when combined ignore regions exceed the safe maximum page area ratio."""


@dataclass(frozen=True, slots=True)
class AppliedMaskEntry:
    """One region applied to a raster page."""

    region_id: str
    region_name: str
    category: str
    pixel_box: tuple[int, int, int, int]
    fill_mode: str
    fill_color_rgb: tuple[int, int, int] | None
    area_ratio: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "region_id": self.region_id,
            "region_name": self.region_name,
            "category": self.category,
            "pixel_box": list(self.pixel_box),
            "fill_mode": self.fill_mode,
            "fill_color_rgb": list(self.fill_color_rgb) if self.fill_color_rgb else None,
            "area_ratio": round(self.area_ratio, 4),
        }


@dataclass(frozen=True, slots=True)
class ImageMaskReport:
    """Structured summary of Pre-OCR image masking on one page."""

    page_index: int
    image_width: int
    image_height: int
    applied_regions: tuple[AppliedMaskEntry, ...]
    total_masked_area_ratio: float

    @property
    def modified(self) -> bool:
        return len(self.applied_regions) > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "page_number": self.page_index + 1,
            "image_width": self.image_width,
            "image_height": self.image_height,
            "modified": self.modified,
            "applied_region_count": len(self.applied_regions),
            "total_masked_area_ratio": round(self.total_masked_area_ratio, 4),
            "applied_regions": [entry.to_dict() for entry in self.applied_regions],
        }


def estimate_local_paper_tone(
    arr: np.ndarray,
    pixel_box: tuple[int, int, int, int],
    *,
    ring_px: int = 12,
) -> tuple[int, int, int]:
    """Estimate local paper color from a border ring around ``pixel_box``.

    Uses the 75th-percentile luminance pixels in the surrounding ring so yellowed
    or aged paper is matched naturally without leaving bright white blocks that
    confuse layout analyzers.
    """
    h, w = arr.shape[:2]
    x0, y0, x1, y1 = pixel_box
    ox0 = max(0, x0 - ring_px)
    oy0 = max(0, y0 - ring_px)
    ox1 = min(w, x1 + ring_px)
    oy1 = min(h, y1 + ring_px)

    strips: list[np.ndarray] = []
    if oy0 < y0:
        strips.append(arr[oy0:y0, ox0:ox1])
    if y1 < oy1:
        strips.append(arr[y1:oy1, ox0:ox1])
    if ox0 < x0:
        strips.append(arr[y0:y1, ox0:x0])
    if x1 < ox1:
        strips.append(arr[y0:y1, x1:ox1])

    samples: list[np.ndarray] = [s.reshape(-1, arr.shape[2]) for s in strips if s.size > 0]
    if not samples:
        flat = arr.reshape(-1, arr.shape[2])
    else:
        flat = np.concatenate(samples, axis=0)

    if flat.shape[0] == 0:
        return (248, 246, 240)

    # Prefer the brighter half (paper, not ink strokes) in the ring
    lum = flat[:, :3].mean(axis=1)
    cutoff = float(np.percentile(lum, 65))
    bright = flat[lum >= cutoff]
    if bright.shape[0] == 0:
        bright = flat
    median_rgb = np.median(bright[:, :3], axis=0)
    return (
        int(max(0, min(255, round(float(median_rgb[0]))))),
        int(max(0, min(255, round(float(median_rgb[1]))))),
        int(max(0, min(255, round(float(median_rgb[2]))))),
    )


def apply_ignore_regions_to_image(
    image: Image.Image,
    regions: Sequence[IgnoreRegion],
    *,
    page_index: int = 0,
    total_pages: int | None = None,
    max_safe_area_ratio: float = MAX_SAFE_MASKED_AREA_RATIO,
) -> tuple[Image.Image, ImageMaskReport]:
    """Return a masked copy of ``image`` with active ignore regions filled out."""
    width, height = image.size
    active = [r for r in regions if r.applies_to_page(page_index, total_pages=total_pages)]
    if not active:
        return (
            image.copy(),
            ImageMaskReport(
                page_index=page_index,
                image_width=width,
                image_height=height,
                applied_regions=(),
                total_masked_area_ratio=0.0,
            ),
        )

    # Compute exact union masked pixel area via boolean mask to enforce safety guard
    mask_grid = np.zeros((height, width), dtype=bool)
    pixel_boxes: list[tuple[IgnoreRegion, tuple[int, int, int, int]]] = []
    for region in active:
        px_box = region.rect.to_pixel_box(width, height)
        pixel_boxes.append((region, px_box))
        mask_grid[px_box[1] : px_box[3], px_box[0] : px_box[2]] = True

    total_area_ratio = float(mask_grid.mean())
    if total_area_ratio > max_safe_area_ratio:
        raise UnsafeMaskAreaError(
            f"combined ignore regions cover {total_area_ratio * 100:.1f}% of page "
            f"{page_index + 1}, exceeding safe limit ({max_safe_area_ratio * 100:.0f}%)"
        )

    orig_mode = image.mode
    rgb_img = image.convert("RGB")
    arr = np.array(rgb_img, dtype=np.uint8)
    entries: list[AppliedMaskEntry] = []

    for region, px_box in pixel_boxes:
        x0, y0, x1, y1 = px_box
        box_area_ratio = ((x1 - x0) * (y1 - y0)) / float(width * height)
        fill_rgb: tuple[int, int, int] | None = None

        if region.fill_mode == MaskFillMode.PAPER_TONE:
            fill_rgb = estimate_local_paper_tone(arr, px_box)
            arr[y0:y1, x0:x1] = fill_rgb
        elif region.fill_mode == MaskFillMode.WHITE:
            fill_rgb = (255, 255, 255)
            arr[y0:y1, x0:x1] = fill_rgb
        elif region.fill_mode == MaskFillMode.BLACK:
            fill_rgb = (0, 0, 0)
            arr[y0:y1, x0:x1] = fill_rgb
        elif region.fill_mode == MaskFillMode.BLUR:
            crop = Image.fromarray(arr[y0:y1, x0:x1]).filter(ImageFilter.GaussianBlur(radius=12))
            arr[y0:y1, x0:x1] = np.array(crop, dtype=np.uint8)

        entries.append(
            AppliedMaskEntry(
                region_id=region.region_id,
                region_name=region.name,
                category=region.category.value,
                pixel_box=px_box,
                fill_mode=region.fill_mode.value,
                fill_color_rgb=fill_rgb,
                area_ratio=box_area_ratio,
            )
        )

    result = Image.fromarray(arr, mode="RGB")
    if orig_mode in ("L", "RGBA"):
        result = result.convert(orig_mode)

    return (
        result,
        ImageMaskReport(
            page_index=page_index,
            image_width=width,
            image_height=height,
            applied_regions=tuple(entries),
            total_masked_area_ratio=total_area_ratio,
        ),
    )


def render_ignore_regions_overlay(
    image: Image.Image,
    regions: Sequence[IgnoreRegion],
    *,
    page_index: int = 0,
    total_pages: int | None = None,
    highlight_region_id: str | None = None,
    show_inactive_outline: bool = True,
) -> Image.Image:
    """Render a semi-transparent hatched visual preview of ignore regions on ``image``."""
    base = image.convert("RGBA")
    width, height = base.size
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    for region in regions:
        applies = region.applies_to_page(page_index, total_pages=total_pages)
        if not applies and not show_inactive_outline:
            continue

        x0, y0, x1, y1 = region.rect.to_pixel_box(width, height)
        r, g, b, alpha = _CATEGORY_RGBA.get(region.category, (120, 120, 120, 72))
        is_highlighted = highlight_region_id is not None and region.region_id == highlight_region_id

        if applies:
            fill_rgba = (r, g, b, min(140, alpha + 36) if is_highlighted else alpha)
            border_rgba = (r, g, b, 240)
            draw.rectangle([x0, y0, x1, y1], fill=fill_rgba, outline=border_rgba, width=3)
            # Diagonal hatch lines for crisp visual distinction
            step = max(14, min(width, height) // 48)
            hatch_rgba = (r, g, b, 130)
            span = (x1 - x0) + (y1 - y0)
            for offset in range(-span, span, step):
                lx0 = x0 + offset
                ly0 = y0
                lx1 = x0 + offset - (y1 - y0)
                ly1 = y1
                # Clip line to rectangle bounds
                if lx0 < x0:
                    ly0 += x0 - lx0
                    lx0 = x0
                if lx0 > x1:
                    ly0 += lx0 - x1
                    lx0 = x1
                if lx1 < x0:
                    ly1 -= x0 - lx1
                    lx1 = x0
                if lx1 > x1:
                    ly1 -= lx1 - x1
                    lx1 = x1
                if y0 <= ly0 <= y1 and y0 <= ly1 <= y1 and x0 <= lx0 <= x1 and x0 <= lx1 <= x1:
                    draw.line([(lx0, ly0), (lx1, ly1)], fill=hatch_rgba, width=1)
        else:
            # Subtle gray outline for disabled / out-of-scope regions
            draw.rectangle([x0, y0, x1, y1], outline=(140, 140, 140, 140), width=1)

        # Label pill
        label = f"{region.region_id} ({region.scope.kind.value})"
        tag_y0 = max(0, y0)
        tag_x0 = max(0, x0)
        tag_x1 = min(width, tag_x0 + max(80, len(label) * 7 + 12))
        tag_y1 = min(height, tag_y0 + 18)
        if tag_x1 > tag_x0 and tag_y1 > tag_y0:
            bg_rgba = (r, g, b, 210) if applies else (110, 110, 110, 160)
            draw.rectangle([tag_x0, tag_y0, tag_x1, tag_y1], fill=bg_rgba)
            draw.text((tag_x0 + 4, tag_y0 + 3), label, fill=(255, 255, 255, 255))

    return Image.alpha_composite(base, overlay).convert("RGB")


def _atomic_save_png(image: Image.Image, output_path: Path) -> str:
    """Atomically save ``image`` as PNG using unique temp file + fsync + os.replace."""
    resolved = output_path.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=f".{resolved.name}.",
        suffix=".tmp",
        dir=str(resolved.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as fh:
            image.save(fh, format="PNG")
            fh.flush()
            os.fsync(fh.fileno())
        digest = hashlib.sha256(tmp_path.read_bytes()).hexdigest()
        os.replace(tmp_path, resolved)
        return digest
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def mask_page_file(
    input_path: Path,
    output_path: Path,
    regions: Sequence[IgnoreRegion],
    *,
    page_index: int = 0,
    total_pages: int | None = None,
    overlay_output_path: Path | None = None,
) -> dict[str, Any]:
    """Apply ignore regions to an image file on disk and atomically save the result."""
    src = input_path.resolve()
    if not src.is_file():
        raise FileNotFoundError(f"page image not found: {src}")
    input_sha256 = hashlib.sha256(src.read_bytes()).hexdigest()
    with Image.open(src) as img:
        masked_img, report = apply_ignore_regions_to_image(
            img,
            regions,
            page_index=page_index,
            total_pages=total_pages,
        )
        output_sha256 = _atomic_save_png(masked_img, output_path)
        overlay_sha256: str | None = None
        if overlay_output_path is not None:
            overlay_img = render_ignore_regions_overlay(
                img,
                regions,
                page_index=page_index,
                total_pages=total_pages,
            )
            overlay_sha256 = _atomic_save_png(overlay_img, overlay_output_path)

    return {
        "input_path": str(src),
        "input_sha256": input_sha256,
        "output_path": str(output_path.resolve()),
        "output_sha256": output_sha256,
        "overlay_path": str(overlay_output_path.resolve()) if overlay_output_path else None,
        "overlay_sha256": overlay_sha256,
        "mask_report": report.to_dict(),
    }

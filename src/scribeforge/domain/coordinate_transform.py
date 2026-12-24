"""Composable non-destructive image coordinate transforms.

Every scan preprocessing operation (spread split, border crop, scaling, vertical
dewarp) records a ``CoordinateTransform`` so OCR bounding boxes produced on a
processed page image can always be mapped back to exact coordinates on the
original untouched raw scan.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class CoordinateTransform:
    """Maps coordinates from a processed image back to its source image."""

    stage: str
    src_width: int
    src_height: int
    dst_width: int
    dst_height: int
    offset_x: float = 0.0
    offset_y: float = 0.0
    scale_x: float = 1.0
    scale_y: float = 1.0
    vertical_poly_abc: tuple[float, float, float] | None = None

    def map_point_to_source(self, x: float, y: float) -> tuple[float, float]:
        """Map a point ``(x, y)`` in processed-image pixels back to source pixels."""
        sx = self.scale_x if abs(self.scale_x) > 1e-9 else 1.0
        sy = self.scale_y if abs(self.scale_y) > 1e-9 else 1.0
        shift_y = 0.0
        if self.vertical_poly_abc is not None and self.dst_width > 0:
            a, b, c = self.vertical_poly_abc
            u = max(0.0, min(1.0, x / float(self.dst_width)))
            shift_y = a * (u * u) + b * u + c
        orig_x = max(0.0, min(float(self.src_width), x / sx + self.offset_x))
        orig_y = max(0.0, min(float(self.src_height), (y + shift_y) / sy + self.offset_y))
        return (orig_x, orig_y)

    def map_bbox_to_source(
        self,
        bbox: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        """Map ``(x0, y0, x1, y1)`` from processed pixels back to source pixels."""
        x0, y0, x1, y1 = bbox
        p_tl = self.map_point_to_source(x0, y0)
        p_br = self.map_point_to_source(x1, y1)
        p_tr = self.map_point_to_source(x1, y0)
        p_bl = self.map_point_to_source(x0, y1)
        xs = (p_tl[0], p_br[0], p_tr[0], p_bl[0])
        ys = (p_tl[1], p_br[1], p_tr[1], p_bl[1])
        return (min(xs), min(ys), max(xs), max(ys))

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "src_width": self.src_width,
            "src_height": self.src_height,
            "dst_width": self.dst_width,
            "dst_height": self.dst_height,
            "offset_x": round(self.offset_x, 4),
            "offset_y": round(self.offset_y, 4),
            "scale_x": round(self.scale_x, 6),
            "scale_y": round(self.scale_y, 6),
            "vertical_poly_abc": (
                [round(v, 6) for v in self.vertical_poly_abc]
                if self.vertical_poly_abc is not None
                else None
            ),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CoordinateTransform:
        poly = data.get("vertical_poly_abc")
        poly_tuple: tuple[float, float, float] | None = None
        if isinstance(poly, (list, tuple)) and len(poly) == 3:
            poly_tuple = (float(poly[0]), float(poly[1]), float(poly[2]))
        return cls(
            stage=str(data["stage"]),
            src_width=int(data["src_width"]),
            src_height=int(data["src_height"]),
            dst_width=int(data["dst_width"]),
            dst_height=int(data["dst_height"]),
            offset_x=float(data.get("offset_x", 0.0)),
            offset_y=float(data.get("offset_y", 0.0)),
            scale_x=float(data.get("scale_x", 1.0)),
            scale_y=float(data.get("scale_y", 1.0)),
            vertical_poly_abc=poly_tuple,
        )


@dataclass(frozen=True, slots=True)
class CoordinateTransformChain:
    """Ordered sequence of ``CoordinateTransform`` steps from raw scan to final image."""

    steps: tuple[CoordinateTransform, ...] = ()

    def append(self, step: CoordinateTransform) -> CoordinateTransformChain:
        return CoordinateTransformChain(steps=(*self.steps, step))

    def map_point_to_raw(self, x: float, y: float) -> tuple[float, float]:
        cx, cy = x, y
        for step in reversed(self.steps):
            cx, cy = step.map_point_to_source(cx, cy)
        return (cx, cy)

    def map_bbox_to_raw(
        self,
        bbox: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        current = bbox
        for step in reversed(self.steps):
            current = step.map_bbox_to_source(current)
        return current

    def to_list(self) -> list[dict[str, Any]]:
        return [s.to_dict() for s in self.steps]

    @classmethod
    def from_list(cls, items: list[dict[str, Any]]) -> CoordinateTransformChain:
        return cls(steps=tuple(CoordinateTransform.from_dict(item) for item in items))

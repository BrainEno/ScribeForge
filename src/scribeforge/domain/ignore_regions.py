"""Visual Ignore Regions & geometric masking domain engine (issue #321).

Provides Umi-OCR / MinerU style normalized exclusion regions for scanned books:
- Normalized rectangle geometry ``[x0, y0, x1, y1]`` with validation, tolerance
  expansion, pixel coordinate projection, line coverage ratio, and IoU metrics.
- Page scope matching with explicit 1-based printed-page parity semantics
  (``page_number = page_index + 1``, so ``odd`` matches 0-based indices 0, 2, 4...
  and ``even`` matches 1, 3, 5...), plus ``all``, ``first``, ``last``, and
  human-readable page range specs (e.g. ``"1, 3-10, 42"``).
- Evidence-first, non-destructive filtering for both ``PageOCRResult`` and
  ``VerifiedBook`` that records every excluded line in an auditable trail.
- Excessive-coverage safety guard flagging regions that accidentally mask a
  dangerous fraction of body text.
- Smart candidate discovery clustering recurring header/footer/margin boxes
  independently across odd, even, and all pages.
- Built-in scan mask presets tailored for CJK literature, asymmetric odd/even
  headers, library stamps, dual-page gutter shadows, and dark scan borders.
"""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any

from scribeforge.domain.content import VerifiedBook, VerifiedInlineFigure, VerifiedPage
from scribeforge.domain.ocr import BoundingBox, OCRLine, PageOCRResult
from scribeforge.domain.paragraphs import LineRole

EXCESSIVE_COVERAGE_WARNING_RATIO = 0.35
DEFAULT_MIN_LINE_COVERAGE = 0.50
DEFAULT_MARGIN_TOLERANCE = 0.005


class IgnoreRegionCategory(str, Enum):
    """Semantic category of an ignore region for UI color coding and audit trails."""

    HEADER = "header"
    FOOTER = "footer"
    PAGE_NUMBER = "page_number"
    STAMP = "stamp"
    WATERMARK = "watermark"
    MARGIN_NOTE = "margin_note"
    BINDING_SHADOW = "binding_shadow"
    CUSTOM = "custom"


class PageScopeKind(str, Enum):
    """Which physical pages an ignore region applies to."""

    ALL = "all"
    ODD = "odd"
    EVEN = "even"
    FIRST = "first"
    LAST = "last"
    RANGES = "ranges"


class MatchStrategy(str, Enum):
    """Geometric criterion deciding whether an OCR line box falls inside a region."""

    LINE_COVERAGE = "line_coverage"
    CENTER_INSIDE = "center_inside"
    ANY_TOUCH = "any_touch"


class MaskFillMode(str, Enum):
    """How Pre-OCR image masking fills excluded regions before sending to OCR."""

    PAPER_TONE = "paper_tone"
    WHITE = "white"
    BLACK = "black"
    BLUR = "blur"


@dataclass(frozen=True, slots=True)
class NormalizedRect:
    """Axis-aligned normalized bounding box in ``[0.0, 1.0]`` page coordinates."""

    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        for name, val in (
            ("x0", self.x0),
            ("y0", self.y0),
            ("x1", self.x1),
            ("y1", self.y1),
        ):
            if not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                raise ValueError(f"{name} must be a finite number, got {val!r}")
            if float(val) < 0.0 or float(val) > 1.0:
                raise ValueError(f"{name} must be within [0.0, 1.0], got {val!r}")
        if self.x0 >= self.x1:
            raise ValueError(f"x0 ({self.x0}) must be strictly less than x1 ({self.x1})")
        if self.y0 >= self.y1:
            raise ValueError(f"y0 ({self.y0}) must be strictly less than y1 ({self.y1})")

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x0 + self.x1) / 2.0, (self.y0 + self.y1) / 2.0)

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)

    def expanded_by(self, tolerance: float) -> NormalizedRect:
        """Expand the rectangle symmetrically by ``tolerance`` clamped to ``[0, 1]``."""
        if tolerance < 0.0 or not math.isfinite(tolerance):
            raise ValueError(f"margin_tolerance must be >= 0, got {tolerance!r}")
        if tolerance == 0.0:
            return self
        return NormalizedRect(
            x0=max(0.0, self.x0 - tolerance),
            y0=max(0.0, self.y0 - tolerance),
            x1=min(1.0, self.x1 + tolerance),
            y1=min(1.0, self.y1 + tolerance),
        )

    def contains_point(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1

    def intersection_area(self, other: NormalizedRect) -> float:
        ix0 = max(self.x0, other.x0)
        iy0 = max(self.y0, other.y0)
        ix1 = min(self.x1, other.x1)
        iy1 = min(self.y1, other.y1)
        if ix1 <= ix0 or iy1 <= iy0:
            return 0.0
        return (ix1 - ix0) * (iy1 - iy0)

    def line_coverage_of(self, line_rect: NormalizedRect) -> float:
        """Fraction of ``line_rect``'s area covered by ``self`` in ``[0.0, 1.0]``."""
        line_area = line_rect.area
        if line_area <= 1e-12:
            cx, cy = line_rect.center
            return 1.0 if self.contains_point(cx, cy) else 0.0
        return min(1.0, self.intersection_area(line_rect) / line_area)

    def iou_with(self, other: NormalizedRect) -> float:
        inter = self.intersection_area(other)
        if inter <= 0.0:
            return 0.0
        union = self.area + other.area - inter
        if union <= 1e-12:
            return 0.0
        return inter / union

    def to_pixel_box(self, image_width: int, image_height: int) -> tuple[int, int, int, int]:
        """Convert normalized coordinates to clamped integer pixel ``(x0, y0, x1, y1)``."""
        if image_width <= 0 or image_height <= 0:
            raise ValueError(f"image dimensions must be positive, got {image_width}x{image_height}")
        px0 = max(0, min(image_width - 1, math.floor(self.x0 * image_width)))
        py0 = max(0, min(image_height - 1, math.floor(self.y0 * image_height)))
        px1 = max(px0 + 1, min(image_width, math.ceil(self.x1 * image_width)))
        py1 = max(py0 + 1, min(image_height, math.ceil(self.y1 * image_height)))
        return (px0, py0, px1, py1)

    @classmethod
    def from_pixel_box(
        cls,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        image_width: int,
        image_height: int,
    ) -> NormalizedRect:
        if image_width <= 0 or image_height <= 0:
            raise ValueError("image dimensions must be positive")
        nx0 = max(0.0, min(1.0, x0 / float(image_width)))
        ny0 = max(0.0, min(1.0, y0 / float(image_height)))
        nx1 = max(0.0, min(1.0, x1 / float(image_width)))
        ny1 = max(0.0, min(1.0, y1 / float(image_height)))
        return cls(x0=nx0, y0=ny0, x1=nx1, y1=ny1)

    @classmethod
    def from_bbox(cls, box: BoundingBox) -> NormalizedRect:
        """Convert an OCR ``BoundingBox(x, y, width, height)`` to ``NormalizedRect``."""
        x0 = max(0.0, min(1.0, float(box.x)))
        y0 = max(0.0, min(1.0, float(box.y)))
        x1 = max(0.0, min(1.0, float(box.x + box.width)))
        y1 = max(0.0, min(1.0, float(box.y + box.height)))
        if x1 <= x0:
            x1 = min(1.0, x0 + 1e-4)
            if x1 <= x0:
                x0 = max(0.0, x1 - 1e-4)
        if y1 <= y0:
            y1 = min(1.0, y0 + 1e-4)
            if y1 <= y0:
                y0 = max(0.0, y1 - 1e-4)
        return cls(x0=x0, y0=y0, x1=x1, y1=y1)

    @classmethod
    def parse(cls, raw: str) -> NormalizedRect:
        """Parse ``'x0,y0,x1,y1'`` string into a validated ``NormalizedRect``."""
        parts = [p.strip() for p in raw.split(",")]
        if len(parts) != 4:
            raise ValueError(f"rect must have 4 comma-separated floats 'x0,y0,x1,y1', got {raw!r}")
        try:
            vals = [float(p) for p in parts]
        except ValueError as exc:
            raise ValueError(f"invalid float in rect {raw!r}: {exc}") from exc
        return cls(x0=vals[0], y0=vals[1], x1=vals[2], y1=vals[3])

    def to_dict(self) -> dict[str, float]:
        return {
            "x0": round(self.x0, 6),
            "y0": round(self.y0, 6),
            "x1": round(self.x1, 6),
            "y1": round(self.y1, 6),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> NormalizedRect:
        return cls(
            x0=float(raw["x0"]),
            y0=float(raw["y0"]),
            x1=float(raw["x1"]),
            y1=float(raw["y1"]),
        )


@dataclass(frozen=True, slots=True)
class PageRange:
    """Inclusive 1-based page number range ``[start, end]``."""

    start: int
    end: int

    def __post_init__(self) -> None:
        if self.start < 1 or self.end < 1:
            raise ValueError(f"page range must be 1-based (>= 1), got {self.start}-{self.end}")
        if self.start > self.end:
            raise ValueError(f"page range start ({self.start}) cannot exceed end ({self.end})")

    def contains_page_number(self, page_number: int) -> bool:
        return self.start <= page_number <= self.end

    def format(self) -> str:
        return str(self.start) if self.start == self.end else f"{self.start}-{self.end}"


def parse_page_ranges(spec: str) -> tuple[PageRange, ...]:
    """Parse a 1-based range specification like ``'1, 3-10, 42'`` into sorted ranges."""
    cleaned = spec.strip()
    if not cleaned:
        raise ValueError("page range specification cannot be empty")
    ranges: list[PageRange] = []
    for token in cleaned.split(","):
        part = token.strip()
        if not part:
            continue
        if "-" in part:
            pieces = [p.strip() for p in part.split("-", 1)]
            if len(pieces) != 2 or not pieces[0].isdigit() or not pieces[1].isdigit():
                raise ValueError(f"invalid page range token: {part!r}")
            ranges.append(PageRange(start=int(pieces[0]), end=int(pieces[1])))
        else:
            if not part.isdigit():
                raise ValueError(f"invalid page number token: {part!r}")
            num = int(part)
            ranges.append(PageRange(start=num, end=num))
    if not ranges:
        raise ValueError(f"no valid page ranges found in {spec!r}")
    ranges.sort(key=lambda r: (r.start, r.end))
    merged: list[PageRange] = [ranges[0]]
    for current in ranges[1:]:
        prev = merged[-1]
        if current.start <= prev.end + 1:
            merged[-1] = PageRange(start=prev.start, end=max(prev.end, current.end))
        else:
            merged.append(current)
    return tuple(merged)


@dataclass(frozen=True, slots=True)
class PageScope:
    """Declarative page selector with explicit 1-based parity conventions.

    Convention: ``page_number = page_index + 1``.
    - ``ODD`` matches physical pages 1, 3, 5... (``page_index % 2 == 0``).
    - ``EVEN`` matches physical pages 2, 4, 6... (``page_index % 2 == 1``).
    """

    kind: PageScopeKind = PageScopeKind.ALL
    ranges: tuple[PageRange, ...] = ()

    def __post_init__(self) -> None:
        if self.kind == PageScopeKind.RANGES and not self.ranges:
            raise ValueError("PageScope with kind='ranges' requires at least one PageRange")
        if self.kind != PageScopeKind.RANGES and self.ranges:
            raise ValueError(f"PageScope with kind={self.kind.value!r} cannot specify ranges")

    def matches(self, page_index: int, *, total_pages: int | None = None) -> bool:
        """Return True if 0-based ``page_index`` falls inside this scope."""
        if page_index < 0:
            raise ValueError(f"page_index must be >= 0, got {page_index}")
        page_number = page_index + 1
        if self.kind == PageScopeKind.ALL:
            return True
        if self.kind == PageScopeKind.ODD:
            return page_number % 2 == 1
        if self.kind == PageScopeKind.EVEN:
            return page_number % 2 == 0
        if self.kind == PageScopeKind.FIRST:
            return page_index == 0
        if self.kind == PageScopeKind.LAST:
            if total_pages is None or total_pages <= 0:
                return False
            return page_index == total_pages - 1
        if self.kind == PageScopeKind.RANGES:
            return any(r.contains_page_number(page_number) for r in self.ranges)
        return False

    def format_ranges(self) -> str:
        return ", ".join(r.format() for r in self.ranges)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"kind": self.kind.value}
        if self.ranges:
            payload["ranges"] = self.format_ranges()
        return payload

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | str) -> PageScope:
        if isinstance(raw, str):
            return cls.parse(raw)
        kind = PageScopeKind(str(raw.get("kind", "all")).strip().lower())
        if kind == PageScopeKind.RANGES:
            ranges_raw = str(raw.get("ranges", "")).strip()
            return cls(kind=kind, ranges=parse_page_ranges(ranges_raw))
        return cls(kind=kind)

    @classmethod
    def parse(cls, spec: str) -> PageScope:
        """Parse ``'all'``, ``'odd'``, ``'even'``, ``'first'``, ``'last'``, or ``'ranges:1-5,9'``."""
        text = spec.strip()
        lower = text.lower()
        if lower in ("all", "odd", "even", "first", "last"):
            return cls(kind=PageScopeKind(lower))
        if lower.startswith("ranges:"):
            return cls(kind=PageScopeKind.RANGES, ranges=parse_page_ranges(text.split(":", 1)[1]))
        # Allow bare range strings like "1-3, 7"
        return cls(kind=PageScopeKind.RANGES, ranges=parse_page_ranges(text))


@dataclass(frozen=True, slots=True)
class IgnoreRegion:
    """One persistent visual exclusion region configured for a book/project."""

    region_id: str
    name: str
    rect: NormalizedRect
    scope: PageScope = PageScope(PageScopeKind.ALL)
    category: IgnoreRegionCategory = IgnoreRegionCategory.CUSTOM
    enabled: bool = True
    match_strategy: MatchStrategy = MatchStrategy.LINE_COVERAGE
    min_coverage: float = DEFAULT_MIN_LINE_COVERAGE
    margin_tolerance: float = DEFAULT_MARGIN_TOLERANCE
    fill_mode: MaskFillMode = MaskFillMode.PAPER_TONE
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.region_id or not self.region_id.strip():
            raise ValueError("region_id cannot be empty")
        if not self.name or not self.name.strip():
            raise ValueError("name cannot be empty")
        if not (0.0 < self.min_coverage <= 1.0):
            raise ValueError(f"min_coverage must be in (0.0, 1.0], got {self.min_coverage!r}")
        if self.margin_tolerance < 0.0 or self.margin_tolerance > 0.25:
            raise ValueError(
                f"margin_tolerance must be in [0.0, 0.25], got {self.margin_tolerance!r}"
            )

    def applies_to_page(self, page_index: int, *, total_pages: int | None = None) -> bool:
        return self.enabled and self.scope.matches(page_index, total_pages=total_pages)

    def evaluate_box(self, line_rect: NormalizedRect) -> tuple[bool, float]:
        """Evaluate whether ``line_rect`` is excluded by this region.

        Returns ``(matched, coverage_ratio)``.
        """
        effective = self.rect.expanded_by(self.margin_tolerance)
        coverage = effective.line_coverage_of(line_rect)
        if self.match_strategy == MatchStrategy.LINE_COVERAGE:
            return (coverage >= self.min_coverage, coverage)
        if self.match_strategy == MatchStrategy.CENTER_INSIDE:
            cx, cy = line_rect.center
            return (effective.contains_point(cx, cy), coverage)
        if self.match_strategy == MatchStrategy.ANY_TOUCH:
            return (effective.intersection_area(line_rect) > 0.0, coverage)
        return (False, coverage)

    def to_dict(self) -> dict[str, Any]:
        return {
            "region_id": self.region_id,
            "name": self.name,
            "rect": self.rect.to_dict(),
            "scope": self.scope.to_dict(),
            "category": self.category.value,
            "enabled": self.enabled,
            "match_strategy": self.match_strategy.value,
            "min_coverage": round(self.min_coverage, 4),
            "margin_tolerance": round(self.margin_tolerance, 4),
            "fill_mode": self.fill_mode.value,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> IgnoreRegion:
        return cls(
            region_id=str(raw["region_id"]),
            name=str(raw["name"]),
            rect=NormalizedRect.from_dict(raw["rect"]),
            scope=PageScope.from_dict(raw.get("scope", {"kind": "all"})),
            category=IgnoreRegionCategory(str(raw.get("category", "custom"))),
            enabled=bool(raw.get("enabled", True)),
            match_strategy=MatchStrategy(str(raw.get("match_strategy", "line_coverage"))),
            min_coverage=float(raw.get("min_coverage", DEFAULT_MIN_LINE_COVERAGE)),
            margin_tolerance=float(raw.get("margin_tolerance", DEFAULT_MARGIN_TOLERANCE)),
            fill_mode=MaskFillMode(str(raw.get("fill_mode", "paper_tone"))),
            notes=str(raw.get("notes", "")),
        )


def make_deterministic_region_id(
    name: str,
    rect: NormalizedRect,
    scope: PageScope,
    category: IgnoreRegionCategory,
) -> str:
    """Create a short, deterministic region ID from its defining properties."""
    seed = (
        f"{name.strip()}|{category.value}|{scope.kind.value}|{scope.format_ranges()}|"
        f"{rect.x0:.4f},{rect.y0:.4f},{rect.x1:.4f},{rect.y1:.4f}"
    )
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10]
    return f"ir_{digest}"


@dataclass(frozen=True, slots=True)
class IgnoredLineMatch:
    """Auditable record of a single OCR or book line excluded by an ignore region."""

    page_index: int
    line_index: int
    region_id: str
    region_name: str
    category: str
    coverage_ratio: float
    text: str
    box: NormalizedRect | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "page_number": self.page_index + 1,
            "line_index": self.line_index,
            "region_id": self.region_id,
            "region_name": self.region_name,
            "category": self.category,
            "coverage_ratio": round(self.coverage_ratio, 4),
            "text": self.text,
            "box": self.box.to_dict() if self.box is not None else None,
        }


@dataclass(frozen=True, slots=True)
class OCRFilterResult:
    """Outcome of applying ignore regions to one ``PageOCRResult``."""

    filtered_ocr: PageOCRResult
    excluded_lines: tuple[IgnoredLineMatch, ...]
    original_line_count: int
    kept_line_count: int

    @property
    def excluded_count(self) -> int:
        return len(self.excluded_lines)


def filter_ocr_result_by_ignore_regions(
    ocr_result: PageOCRResult,
    regions: Sequence[IgnoreRegion],
    *,
    total_pages: int | None = None,
) -> OCRFilterResult:
    """Filter a ``PageOCRResult`` using active ignore regions without losing auditability."""
    active_regions = [
        r for r in regions if r.applies_to_page(ocr_result.page_index, total_pages=total_pages)
    ]
    if not active_regions or not ocr_result.lines:
        return OCRFilterResult(
            filtered_ocr=ocr_result,
            excluded_lines=(),
            original_line_count=len(ocr_result.lines),
            kept_line_count=len(ocr_result.lines),
        )

    kept: list[OCRLine] = []
    excluded: list[IgnoredLineMatch] = []

    for idx, line in enumerate(ocr_result.lines):
        line_rect = NormalizedRect.from_bbox(line.box)
        best_match: tuple[IgnoreRegion, float] | None = None
        for region in active_regions:
            matched, cov = region.evaluate_box(line_rect)
            if matched and (best_match is None or cov > best_match[1]):
                best_match = (region, cov)
        if best_match is not None:
            region, cov = best_match
            excluded.append(
                IgnoredLineMatch(
                    page_index=ocr_result.page_index,
                    line_index=idx,
                    region_id=region.region_id,
                    region_name=region.name,
                    category=region.category.value,
                    coverage_ratio=cov,
                    text=line.text,
                    box=line_rect,
                )
            )
        else:
            kept.append(line)

    filtered = PageOCRResult(
        page_index=ocr_result.page_index,
        engine=ocr_result.engine,
        engine_version=ocr_result.engine_version,
        lines=tuple(kept),
        direction=ocr_result.direction,
        blocks=ocr_result.blocks,
    )
    return OCRFilterResult(
        filtered_ocr=filtered,
        excluded_lines=tuple(excluded),
        original_line_count=len(ocr_result.lines),
        kept_line_count=len(kept),
    )


@dataclass(frozen=True, slots=True)
class SafetyWarning:
    """Safety alert emitted when an ignore region risks stripping real body content."""

    code: str
    severity: str
    region_id: str | None
    page_index: int | None
    message_zh: str
    message_en: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "region_id": self.region_id,
            "page_index": self.page_index,
            "message_zh": self.message_zh,
            "message_en": self.message_en,
        }


@dataclass(frozen=True, slots=True)
class RegionHitSummary:
    """Per-region impact statistics across a book."""

    region_id: str
    region_name: str
    category: str
    scope: str
    enabled: bool
    matched_lines: int
    affected_pages: int
    body_lines_matched: int
    sample_texts: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "region_id": self.region_id,
            "region_name": self.region_name,
            "category": self.category,
            "scope": self.scope,
            "enabled": self.enabled,
            "matched_lines": self.matched_lines,
            "affected_pages": self.affected_pages,
            "body_lines_matched": self.body_lines_matched,
            "sample_texts": list(self.sample_texts),
        }


@dataclass(frozen=True, slots=True)
class BookFilterResult:
    """Outcome of filtering a ``VerifiedBook`` with ignore regions + safety diagnostics."""

    filtered_book: VerifiedBook
    excluded_lines: tuple[IgnoredLineMatch, ...]
    region_summaries: tuple[RegionHitSummary, ...]
    warnings: tuple[SafetyWarning, ...]
    total_pages: int
    total_original_lines: int
    total_kept_lines: int
    pages_without_geometry: int

    @property
    def total_excluded_lines(self) -> int:
        return len(self.excluded_lines)

    @property
    def has_high_severity_warnings(self) -> bool:
        return any(w.severity == "high" for w in self.warnings)

    def to_report_dict(self, *, max_samples: int = 100) -> dict[str, Any]:
        return {
            "total_pages": self.total_pages,
            "total_original_lines": self.total_original_lines,
            "total_kept_lines": self.total_kept_lines,
            "total_excluded_lines": self.total_excluded_lines,
            "pages_without_geometry": self.pages_without_geometry,
            "has_high_severity_warnings": self.has_high_severity_warnings,
            "warnings": [w.to_dict() for w in self.warnings],
            "region_summaries": [s.to_dict() for s in self.region_summaries],
            "excluded_lines": [m.to_dict() for m in self.excluded_lines[:max_samples]],
            "excluded_lines_truncated": len(self.excluded_lines) > max_samples,
        }


def filter_verified_book_by_ignore_regions(
    book: VerifiedBook,
    regions: Sequence[IgnoreRegion],
    *,
    excessive_body_ratio: float = EXCESSIVE_COVERAGE_WARNING_RATIO,
) -> BookFilterResult:
    """Apply ignore regions to a ``VerifiedBook`` without re-running OCR.

    Pages that lack ``line_boxes`` geometry are preserved untouched (fail-safe)
    and counted in ``pages_without_geometry``.
    """
    total_pages = len(book.pages)
    new_pages: list[VerifiedPage] = []
    all_excluded: list[IgnoredLineMatch] = []
    warnings: list[SafetyWarning] = []

    region_line_counts: dict[str, int] = defaultdict(int)
    region_body_counts: dict[str, int] = defaultdict(int)
    region_pages: dict[str, set[int]] = defaultdict(set)
    region_samples: dict[str, list[str]] = defaultdict(list)

    total_original_lines = 0
    total_body_lines = 0
    pages_without_geometry = 0
    kept_indices_by_page: dict[int, list[int]] = {}

    for page in book.pages:
        line_count = len(page.lines)
        total_original_lines += line_count
        roles = page.line_roles
        for i in range(line_count):
            if not roles or (i < len(roles) and roles[i] == LineRole.BODY):
                total_body_lines += 1

        active_regions = [
            r for r in regions if r.applies_to_page(page.page_index, total_pages=total_pages)
        ]
        if not active_regions or line_count == 0:
            new_pages.append(page)
            continue

        if len(page.line_boxes) != line_count:
            pages_without_geometry += 1
            new_pages.append(page)
            continue

        kept_lines: list[str] = []
        kept_boxes: list[BoundingBox | None] = []
        kept_roles: list[LineRole] = []
        kept_indices: list[int] = []
        page_excluded = 0

        for idx, (text, bbox) in enumerate(zip(page.lines, page.line_boxes, strict=True)):
            if bbox is None:
                kept_lines.append(text)
                kept_boxes.append(None)
                kept_indices.append(idx)
                if idx < len(roles):
                    kept_roles.append(roles[idx])
                continue
            line_rect = NormalizedRect.from_bbox(bbox)
            best_match: tuple[IgnoreRegion, float] | None = None
            for region in active_regions:
                matched, cov = region.evaluate_box(line_rect)
                if matched and (best_match is None or cov > best_match[1]):
                    best_match = (region, cov)

            if best_match is not None:
                region, cov = best_match
                page_excluded += 1
                all_excluded.append(
                    IgnoredLineMatch(
                        page_index=page.page_index,
                        line_index=idx,
                        region_id=region.region_id,
                        region_name=region.name,
                        category=region.category.value,
                        coverage_ratio=cov,
                        text=text,
                        box=line_rect,
                    )
                )
                region_line_counts[region.region_id] += 1
                region_pages[region.region_id].add(page.page_index)
                is_body = not roles or (idx < len(roles) and roles[idx] == LineRole.BODY)
                if is_body:
                    region_body_counts[region.region_id] += 1
                if len(region_samples[region.region_id]) < 5:
                    region_samples[region.region_id].append(text[:80])
            else:
                kept_lines.append(text)
                kept_boxes.append(bbox)
                kept_indices.append(idx)
                if idx < len(roles):
                    kept_roles.append(roles[idx])

        kept_indices_by_page[page.page_index] = kept_indices

        if page_excluded == line_count and line_count >= 3:
            warnings.append(
                SafetyWarning(
                    code="page_completely_emptied",
                    severity="high",
                    region_id=None,
                    page_index=page.page_index,
                    message_zh=f"第 {page.page_index + 1} 页全部 {line_count} 行均被忽略区域排除，请检查遮罩范围是否过大。",
                    message_en=(
                        f"Page {page.page_index + 1} had all {line_count} lines excluded by ignore regions; "
                        "verify mask bounds."
                    ),
                )
            )

        new_pages.append(
            replace(
                page,
                lines=tuple(kept_lines),
                line_boxes=tuple(kept_boxes),
                line_roles=tuple(kept_roles) if roles else (),
            )
        )

    summaries: list[RegionHitSummary] = []
    for region in regions:
        matched_n = region_line_counts.get(region.region_id, 0)
        body_n = region_body_counts.get(region.region_id, 0)
        pages_n = len(region_pages.get(region.region_id, set()))
        scope_label = (
            f"{region.scope.kind.value}:{region.scope.format_ranges()}"
            if region.scope.kind == PageScopeKind.RANGES
            else region.scope.kind.value
        )
        summaries.append(
            RegionHitSummary(
                region_id=region.region_id,
                region_name=region.name,
                category=region.category.value,
                scope=scope_label,
                enabled=region.enabled,
                matched_lines=matched_n,
                affected_pages=pages_n,
                body_lines_matched=body_n,
                sample_texts=tuple(region_samples.get(region.region_id, [])),
            )
        )
        if total_body_lines > 0 and (body_n / total_body_lines) >= excessive_body_ratio:
            pct = round((body_n / total_body_lines) * 100.0, 1)
            warnings.append(
                SafetyWarning(
                    code="excessive_coverage",
                    severity="high",
                    region_id=region.region_id,
                    page_index=None,
                    message_zh=(
                        f"忽略区域「{region.name}」命中了全书 {pct}% 的正文行（{body_n}/{total_body_lines}），"
                        "存在误删正文风险。"
                    ),
                    message_en=(
                        f"Ignore region '{region.name}' excludes {pct}% of body lines "
                        f"({body_n}/{total_body_lines}); high risk of stripping real prose."
                    ),
                )
            )

    remapped_figures: list[VerifiedInlineFigure] = []
    for figure in book.inline_figures:
        page_kept_indices = kept_indices_by_page.get(figure.page_index)
        if page_kept_indices is None:
            remapped_figures.append(figure)
        else:
            new_pos = sum(1 for old_idx in page_kept_indices if old_idx < figure.reading_position)
            remapped_figures.append(replace(figure, reading_position=new_pos))
    remapped_figures.sort(
        key=lambda fig: (fig.page_index, fig.reading_position, fig.confirmation_id)
    )

    filtered_book = replace(
        book,
        pages=tuple(new_pages),
        inline_figures=tuple(remapped_figures),
    )
    total_kept = sum(len(p.lines) for p in new_pages)
    return BookFilterResult(
        filtered_book=filtered_book,
        excluded_lines=tuple(all_excluded),
        region_summaries=tuple(summaries),
        warnings=tuple(warnings),
        total_pages=total_pages,
        total_original_lines=total_original_lines,
        total_kept_lines=total_kept,
        pages_without_geometry=pages_without_geometry,
    )


@dataclass(frozen=True, slots=True)
class CandidateIgnoreRegion:
    """Auto-discovered recurring header/footer/margin region candidate."""

    region: IgnoreRegion
    matched_pages: int
    total_eligible_pages: int
    confidence: float
    sample_texts: tuple[str, ...]
    rationale_zh: str
    rationale_en: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "region": self.region.to_dict(),
            "matched_pages": self.matched_pages,
            "total_eligible_pages": self.total_eligible_pages,
            "confidence": round(self.confidence, 3),
            "sample_texts": list(self.sample_texts),
            "rationale_zh": self.rationale_zh,
            "rationale_en": self.rationale_en,
        }


def _cluster_margin_observations(
    observations: list[tuple[int, NormalizedRect, str]],
    *,
    y_band_tolerance: float = 0.035,
    x_overlap_min: float = 0.15,
) -> list[list[tuple[int, NormalizedRect, str]]]:
    """Cluster margin observations with similar vertical bands and horizontal alignment."""
    clusters: list[list[tuple[int, NormalizedRect, str]]] = []
    for obs in sorted(observations, key=lambda item: (item[1].y0, item[1].x0)):
        _, rect, _ = obs
        placed = False
        for cluster in clusters:
            anchor = cluster[0][1]
            same_y = (
                abs(rect.y0 - anchor.y0) <= y_band_tolerance
                and abs(rect.y1 - anchor.y1) <= y_band_tolerance
            )
            if not same_y:
                continue
            # Check horizontal overlap or proximity within 12% of page width
            ix0 = max(rect.x0, anchor.x0)
            ix1 = min(rect.x1, anchor.x1)
            horiz_gap = max(0.0, ix0 - ix1)
            union_w = max(rect.x1, anchor.x1) - min(rect.x0, anchor.x0)
            horiz_overlap = max(0.0, ix1 - ix0) / max(union_w, 1e-6)
            if horiz_overlap >= x_overlap_min or horiz_gap <= 0.12:
                cluster.append(obs)
                placed = True
                break
        if not placed:
            clusters.append([obs])
    return clusters


def discover_candidate_ignore_regions(
    pages: Sequence[VerifiedPage],
    *,
    header_y_max: float = 0.14,
    footer_y_min: float = 0.86,
    max_line_chars: int = 36,
    min_support_ratio: float = 0.5,
    min_pages: int = 2,
    pad: float = 0.012,
) -> tuple[CandidateIgnoreRegion, ...]:
    """Discover recurring header/footer/page-number bands across odd/even/all pages.

    Separates odd (1-based) and even pages so asymmetric running headers (e.g.
    book title on even verso left, chapter title on odd recto right) are cleanly
    proposed as distinct parity-scoped ignore regions.
    """
    if len(pages) < min_pages:
        return ()

    odd_pages = [p for p in pages if (p.page_index + 1) % 2 == 1]
    even_pages = [p for p in pages if (p.page_index + 1) % 2 == 0]

    candidates: list[CandidateIgnoreRegion] = []

    def _collect_zone(
        subset: Sequence[VerifiedPage],
        zone: str,
    ) -> list[tuple[int, NormalizedRect, str]]:
        obs: list[tuple[int, NormalizedRect, str]] = []
        for page in subset:
            if len(page.line_boxes) != len(page.lines):
                continue
            for text, bbox in zip(page.lines, page.line_boxes, strict=True):
                stripped = text.strip()
                if not stripped or len(stripped) > max_line_chars:
                    continue
                if bbox is None:
                    continue
                rect = NormalizedRect.from_bbox(bbox)
                if (zone == "header" and rect.y1 <= header_y_max) or (
                    zone == "footer" and rect.y0 >= footer_y_min
                ):
                    obs.append((page.page_index, rect, stripped))
        return obs

    for zone, category, label_zh, label_en in (
        ("header", IgnoreRegionCategory.HEADER, "页眉", "Header"),
        ("footer", IgnoreRegionCategory.FOOTER, "页脚/页码", "Footer / Page Number"),
    ):
        # First check if a single ALL-pages cluster explains both parities cleanly
        all_obs = _collect_zone(pages, zone)
        all_clusters = _cluster_margin_observations(all_obs)
        covered_by_all: list[NormalizedRect] = []

        for cluster in all_clusters:
            unique_pages = {p_idx for p_idx, _, _ in cluster}
            if len(unique_pages) < min_pages:
                continue
            ratio = len(unique_pages) / len(pages)
            odd_hits = sum(1 for p_idx in unique_pages if (p_idx + 1) % 2 == 1)
            even_hits = sum(1 for p_idx in unique_pages if (p_idx + 1) % 2 == 0)
            # Only emit an ALL-pages candidate if it appears on BOTH odd and even pages
            if ratio >= min_support_ratio and (odd_hits > 0 and even_hits > 0):
                env = NormalizedRect(
                    x0=max(0.0, min(r.x0 for _, r, _ in cluster) - pad),
                    y0=max(0.0, min(r.y0 for _, r, _ in cluster) - pad),
                    x1=min(1.0, max(r.x1 for _, r, _ in cluster) + pad),
                    y1=min(1.0, max(r.y1 for _, r, _ in cluster) + pad),
                )
                scope = PageScope(PageScopeKind.ALL)
                name = f"自动推荐：{label_zh}（全部页）"
                reg = IgnoreRegion(
                    region_id=make_deterministic_region_id(name, env, scope, category),
                    name=name,
                    rect=env,
                    scope=scope,
                    category=category,
                )
                samples = tuple(dict.fromkeys(t for _, _, t in cluster))[:5]
                candidates.append(
                    CandidateIgnoreRegion(
                        region=reg,
                        matched_pages=len(unique_pages),
                        total_eligible_pages=len(pages),
                        confidence=min(0.99, ratio),
                        sample_texts=samples,
                        rationale_zh=f"在 {len(unique_pages)}/{len(pages)} 页的相同位置检测到重复{label_zh}短行。",
                        rationale_en=(
                            f"Recurring {label_en.lower()} band detected on "
                            f"{len(unique_pages)}/{len(pages)} pages."
                        ),
                    )
                )
                covered_by_all.append(env)

        # Next check parity-specific asymmetric bands (odd vs even)
        for parity_kind, subset, parity_zh, parity_en in (
            (PageScopeKind.ODD, odd_pages, "奇数页", "Odd pages"),
            (PageScopeKind.EVEN, even_pages, "偶数页", "Even pages"),
        ):
            if len(subset) < min_pages:
                continue
            sub_obs = _collect_zone(subset, zone)
            for cluster in _cluster_margin_observations(sub_obs):
                unique_pages = {p_idx for p_idx, _, _ in cluster}
                if len(unique_pages) < min_pages:
                    continue
                ratio = len(unique_pages) / len(subset)
                if ratio < min_support_ratio:
                    continue
                env = NormalizedRect(
                    x0=max(0.0, min(r.x0 for _, r, _ in cluster) - pad),
                    y0=max(0.0, min(r.y0 for _, r, _ in cluster) - pad),
                    x1=min(1.0, max(r.x1 for _, r, _ in cluster) + pad),
                    y1=min(1.0, max(r.y1 for _, r, _ in cluster) + pad),
                )
                if any(existing.iou_with(env) >= 0.45 for existing in covered_by_all):
                    continue
                scope = PageScope(parity_kind)
                name = f"自动推荐：{parity_zh}{label_zh}"
                reg = IgnoreRegion(
                    region_id=make_deterministic_region_id(name, env, scope, category),
                    name=name,
                    rect=env,
                    scope=scope,
                    category=category,
                )
                samples = tuple(dict.fromkeys(t for _, _, t in cluster))[:5]
                candidates.append(
                    CandidateIgnoreRegion(
                        region=reg,
                        matched_pages=len(unique_pages),
                        total_eligible_pages=len(subset),
                        confidence=min(0.98, ratio),
                        sample_texts=samples,
                        rationale_zh=f"在 {len(unique_pages)}/{len(subset)} 个{parity_zh}的相同位置检测到不对称{label_zh}。",
                        rationale_en=(
                            f"Asymmetric {label_en.lower()} band detected on "
                            f"{len(unique_pages)}/{len(subset)} {parity_en.lower()}."
                        ),
                    )
                )

    candidates.sort(key=lambda c: (-c.confidence, c.region.rect.y0, c.region.rect.x0))
    return tuple(candidates)


@dataclass(frozen=True, slots=True)
class IgnoreRegionPreset:
    """Named preset bundle of ignore regions for common scanned-book layouts."""

    preset_id: str
    title_zh: str
    title_en: str
    description_zh: str
    description_en: str
    regions: tuple[IgnoreRegion, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "title_zh": self.title_zh,
            "title_en": self.title_en,
            "description_zh": self.description_zh,
            "description_en": self.description_en,
            "regions": [r.to_dict() for r in self.regions],
        }


def list_ignore_region_presets() -> tuple[IgnoreRegionPreset, ...]:
    """Return built-in scan masking presets for literary & archival digitization."""
    return (
        IgnoreRegionPreset(
            preset_id="cjk_running_headers",
            title_zh="标准中文平装书页眉与页脚",
            title_en="Standard CJK Running Header & Footer",
            description_zh="屏蔽页面顶部 9% 页眉书名条与底部 8% 页码条（适用于全部页）。",
            description_en="Masks top 9% running header strip and bottom 8% page-number band on all pages.",
            regions=(
                IgnoreRegion(
                    region_id="preset_cjk_top_header",
                    name="顶部页眉条",
                    rect=NormalizedRect(0.05, 0.0, 0.95, 0.09),
                    scope=PageScope(PageScopeKind.ALL),
                    category=IgnoreRegionCategory.HEADER,
                ),
                IgnoreRegion(
                    region_id="preset_cjk_bottom_footer",
                    name="底部页码条",
                    rect=NormalizedRect(0.05, 0.92, 0.95, 1.0),
                    scope=PageScope(PageScopeKind.ALL),
                    category=IgnoreRegionCategory.PAGE_NUMBER,
                ),
            ),
        ),
        IgnoreRegionPreset(
            preset_id="odd_even_asymmetric_headers",
            title_zh="奇偶页不对称书眉/页码",
            title_en="Asymmetric Odd/Even Running Headers",
            description_zh="奇数页屏蔽右上角章节眉，偶数页屏蔽左上角书名眉，避免误伤居中标题。",
            description_en="Masks upper-right header on odd pages and upper-left header on even pages.",
            regions=(
                IgnoreRegion(
                    region_id="preset_odd_right_header",
                    name="奇数页右上角书眉",
                    rect=NormalizedRect(0.45, 0.0, 0.98, 0.09),
                    scope=PageScope(PageScopeKind.ODD),
                    category=IgnoreRegionCategory.HEADER,
                ),
                IgnoreRegion(
                    region_id="preset_even_left_header",
                    name="偶数页左上角书眉",
                    rect=NormalizedRect(0.02, 0.0, 0.55, 0.09),
                    scope=PageScope(PageScopeKind.EVEN),
                    category=IgnoreRegionCategory.HEADER,
                ),
            ),
        ),
        IgnoreRegionPreset(
            preset_id="bottom_page_numbers",
            title_zh="底部居中页码",
            title_en="Centered Bottom Page Numbers",
            description_zh="仅屏蔽底部居中页码区域，保留页面底部脚注不被误删。",
            description_en="Masks only the centered bottom page-number zone while keeping lower footnotes intact.",
            regions=(
                IgnoreRegion(
                    region_id="preset_bottom_center_pageno",
                    name="底部居中页码",
                    rect=NormalizedRect(0.35, 0.93, 0.65, 1.0),
                    scope=PageScope(PageScopeKind.ALL),
                    category=IgnoreRegionCategory.PAGE_NUMBER,
                ),
            ),
        ),
        IgnoreRegionPreset(
            preset_id="library_corner_stamps",
            title_zh="图书馆藏书章与右下角水印",
            title_en="Library Stamps & Corner Watermarks",
            description_zh="屏蔽老书扫描件常见的左上/右下角图书馆馆藏章与数字水印。",
            description_en="Masks common library acquisition stamps and digital corner watermarks.",
            regions=(
                IgnoreRegion(
                    region_id="preset_stamp_bottom_right",
                    name="右下角藏书章/水印",
                    rect=NormalizedRect(0.76, 0.86, 1.0, 1.0),
                    scope=PageScope(PageScopeKind.ALL),
                    category=IgnoreRegionCategory.STAMP,
                ),
                IgnoreRegion(
                    region_id="preset_stamp_top_left",
                    name="左上角馆藏印章",
                    rect=NormalizedRect(0.0, 0.0, 0.22, 0.11),
                    scope=PageScope(PageScopeKind.ALL),
                    category=IgnoreRegionCategory.STAMP,
                ),
            ),
        ),
        IgnoreRegionPreset(
            preset_id="dual_page_gutter_shadow",
            title_zh="装订中缝阴影遮罩（奇偶页）",
            title_en="Binding Gutter Shadow Mask (Odd/Even)",
            description_zh="奇数页屏蔽左侧装订黑影，偶数页屏蔽右侧装订黑影，减少版面误切。",
            description_en="Masks left binding gutter on odd pages and right gutter on even pages.",
            regions=(
                IgnoreRegion(
                    region_id="preset_odd_left_gutter",
                    name="奇数页左侧中缝阴影",
                    rect=NormalizedRect(0.0, 0.0, 0.055, 1.0),
                    scope=PageScope(PageScopeKind.ODD),
                    category=IgnoreRegionCategory.BINDING_SHADOW,
                ),
                IgnoreRegion(
                    region_id="preset_even_right_gutter",
                    name="偶数页右侧中缝阴影",
                    rect=NormalizedRect(0.945, 0.0, 1.0, 1.0),
                    scope=PageScope(PageScopeKind.EVEN),
                    category=IgnoreRegionCategory.BINDING_SHADOW,
                ),
            ),
        ),
        IgnoreRegionPreset(
            preset_id="scan_outer_borders",
            title_zh="四边扫描黑边清理",
            title_en="Scan Outer Black Borders",
            description_zh="屏蔽扫描仪四周 2.5% 的边缘黑框与装订孔噪声。",
            description_en="Masks 2.5% outer dark scanner edges around all four margins.",
            regions=(
                IgnoreRegion(
                    region_id="preset_border_top",
                    name="顶部黑边",
                    rect=NormalizedRect(0.0, 0.0, 1.0, 0.025),
                    scope=PageScope(PageScopeKind.ALL),
                    category=IgnoreRegionCategory.BINDING_SHADOW,
                ),
                IgnoreRegion(
                    region_id="preset_border_bottom",
                    name="底部黑边",
                    rect=NormalizedRect(0.0, 0.975, 1.0, 1.0),
                    scope=PageScope(PageScopeKind.ALL),
                    category=IgnoreRegionCategory.BINDING_SHADOW,
                ),
                IgnoreRegion(
                    region_id="preset_border_left",
                    name="左侧黑边",
                    rect=NormalizedRect(0.0, 0.0, 0.025, 1.0),
                    scope=PageScope(PageScopeKind.ALL),
                    category=IgnoreRegionCategory.BINDING_SHADOW,
                ),
                IgnoreRegion(
                    region_id="preset_border_right",
                    name="右侧黑边",
                    rect=NormalizedRect(0.975, 0.0, 1.0, 1.0),
                    scope=PageScope(PageScopeKind.ALL),
                    category=IgnoreRegionCategory.BINDING_SHADOW,
                ),
            ),
        ),
    )


def get_ignore_region_preset(preset_id: str) -> IgnoreRegionPreset:
    """Look up a built-in preset by ID or raise ``KeyError``."""
    for preset in list_ignore_region_presets():
        if preset.preset_id == preset_id:
            return preset
    available = ", ".join(p.preset_id for p in list_ignore_region_presets())
    raise KeyError(f"unknown ignore region preset {preset_id!r}; available: {available}")


def merge_ignore_regions(
    existing: Iterable[IgnoreRegion],
    additions: Iterable[IgnoreRegion],
) -> tuple[IgnoreRegion, ...]:
    """Merge regions by ``region_id`` preserving insertion order (latest wins)."""
    merged: dict[str, IgnoreRegion] = {}
    for region in existing:
        merged[region.region_id] = region
    for region in additions:
        merged[region.region_id] = region
    return tuple(merged.values())

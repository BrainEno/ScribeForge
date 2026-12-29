"""Comprehensive unit tests for scribeforge.domain.ignore_regions (#321)."""

from __future__ import annotations

import math

import pytest

from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.ignore_regions import (
    IgnoreRegion,
    IgnoreRegionCategory,
    MaskFillMode,
    MatchStrategy,
    NormalizedRect,
    PageRange,
    PageScope,
    PageScopeKind,
    discover_candidate_ignore_regions,
    filter_ocr_result_by_ignore_regions,
    filter_verified_book_by_ignore_regions,
    get_ignore_region_preset,
    list_ignore_region_presets,
    make_deterministic_region_id,
    merge_ignore_regions,
    parse_page_ranges,
)
from scribeforge.domain.ocr import BoundingBox, OCRLine, PageOCRResult
from scribeforge.domain.paragraphs import LineRole


def _bbox(x0: float, y0: float, x1: float, y1: float) -> BoundingBox:
    return BoundingBox(x=x0, y=y0, width=x1 - x0, height=y1 - y0)


class TestNormalizedRect:
    def test_valid_geometry_and_pixel_conversion(self) -> None:
        rect = NormalizedRect(0.1, 0.2, 0.6, 0.7)
        assert math.isclose(rect.width, 0.5)
        assert math.isclose(rect.height, 0.5)
        assert math.isclose(rect.area, 0.25)
        assert rect.center == pytest.approx((0.35, 0.45))

        px0, py0, px1, py1 = rect.to_pixel_box(1000, 2000)
        assert (px0, py0, px1, py1) == (100, 400, 600, 1400)

    def test_rejects_out_of_bounds_or_inverted_coords(self) -> None:
        with pytest.raises(ValueError):
            NormalizedRect(-0.1, 0.0, 0.5, 0.5)
        with pytest.raises(ValueError):
            NormalizedRect(0.5, 0.2, 0.5, 0.8)
        with pytest.raises(ValueError):
            NormalizedRect(0.2, 0.8, 0.5, 0.2)
        with pytest.raises(ValueError):
            NormalizedRect(0.0, 0.0, 1.2, 0.5)
        with pytest.raises(ValueError):
            NormalizedRect(0.1, 0.1, 0.5, 0.5).to_pixel_box(0, 100)

    def test_coverage_iou_expansion_and_from_bbox(self) -> None:
        mask = NormalizedRect(0.0, 0.0, 1.0, 0.1)
        inside = NormalizedRect.from_bbox(_bbox(0.2, 0.02, 0.8, 0.08))
        half = NormalizedRect(0.2, 0.05, 0.8, 0.15)
        outside = NormalizedRect(0.2, 0.30, 0.8, 0.35)

        assert mask.line_coverage_of(inside) == pytest.approx(1.0)
        assert mask.line_coverage_of(half) == pytest.approx(0.5)
        assert mask.line_coverage_of(outside) == pytest.approx(0.0)
        assert mask.iou_with(outside) == pytest.approx(0.0)
        assert mask.iou_with(mask) == pytest.approx(1.0)

        expanded = NormalizedRect(0.002, 0.002, 0.998, 0.05).expanded_by(0.01)
        assert expanded.x0 == 0.0
        assert expanded.y0 == 0.0
        assert expanded.x1 == 1.0
        assert expanded.y1 == pytest.approx(0.06)


class TestPageScopeAndParity:
    def test_one_based_odd_and_even_parity(self) -> None:
        odd = PageScope(kind=PageScopeKind.ODD)
        even = PageScope(kind=PageScopeKind.EVEN)

        # page_index=0 -> 1st page (odd); page_index=1 -> 2nd page (even)
        assert odd.matches(0) is True
        assert odd.matches(1) is False
        assert odd.matches(2) is True
        assert even.matches(0) is False
        assert even.matches(1) is True
        assert even.matches(3) is True

    def test_first_last_and_ranges(self) -> None:
        first = PageScope(kind=PageScopeKind.FIRST)
        last = PageScope(kind=PageScopeKind.LAST)
        assert first.matches(0, total_pages=5) is True
        assert first.matches(1, total_pages=5) is False
        assert last.matches(4, total_pages=5) is True
        assert last.matches(3, total_pages=5) is False
        assert last.matches(4, total_pages=None) is False

        ranges = parse_page_ranges("1, 3-5, 10")
        assert ranges == (PageRange(1, 1), PageRange(3, 5), PageRange(10, 10))
        scoped = PageScope.parse("1, 3-5, 10")
        assert scoped.kind == PageScopeKind.RANGES
        assert scoped.matches(0) is True
        assert scoped.matches(1) is False
        assert scoped.matches(2) is True
        assert scoped.matches(4) is True
        assert scoped.matches(5) is False
        assert scoped.matches(9) is True

    def test_invalid_page_range_specs_raise(self) -> None:
        with pytest.raises(ValueError):
            parse_page_ranges("")
        with pytest.raises(ValueError):
            parse_page_ranges("5-3")
        with pytest.raises(ValueError):
            parse_page_ranges("0")


class TestIgnoreRegionEvaluationAndSerialization:
    def test_strategies_and_margin_tolerance(self) -> None:
        base_rect = NormalizedRect(0.0, 0.0, 1.0, 0.10)
        straddling = NormalizedRect(0.1, 0.06, 0.9, 0.14)  # 50% overlap, center y=0.10

        cov_high = IgnoreRegion(
            region_id="r1",
            name="Header",
            category=IgnoreRegionCategory.HEADER,
            rect=base_rect,
            match_strategy=MatchStrategy.LINE_COVERAGE,
            min_coverage=0.75,
            margin_tolerance=0.0,
        )
        assert cov_high.evaluate_box(straddling)[0] is False

        cov_half = IgnoreRegion(
            region_id="r2",
            name="Header",
            category=IgnoreRegionCategory.HEADER,
            rect=base_rect,
            match_strategy=MatchStrategy.LINE_COVERAGE,
            min_coverage=0.50,
            margin_tolerance=0.0,
        )
        matched, cov = cov_half.evaluate_box(straddling)
        assert matched is True
        assert cov == pytest.approx(0.50)

        any_touch = IgnoreRegion(
            region_id="r3",
            name="Header",
            category=IgnoreRegionCategory.HEADER,
            rect=base_rect,
            match_strategy=MatchStrategy.ANY_TOUCH,
            margin_tolerance=0.0,
        )
        assert any_touch.evaluate_box(NormalizedRect(0.1, 0.095, 0.9, 0.20))[0] is True

        center_in = IgnoreRegion(
            region_id="r4",
            name="Header",
            category=IgnoreRegionCategory.HEADER,
            rect=base_rect,
            match_strategy=MatchStrategy.CENTER_INSIDE,
            margin_tolerance=0.0,
        )
        assert center_in.evaluate_box(NormalizedRect(0.1, 0.04, 0.9, 0.12))[0] is True
        assert center_in.evaluate_box(NormalizedRect(0.1, 0.09, 0.9, 0.20))[0] is False

    def test_deterministic_id_and_dict_round_trip(self) -> None:
        rect = NormalizedRect(0.0, 0.0, 1.0, 0.085)
        scope = PageScope(kind=PageScopeKind.ODD)
        id_a = make_deterministic_region_id("Odd Header", rect, scope, IgnoreRegionCategory.HEADER)
        id_b = make_deterministic_region_id("Odd Header", rect, scope, IgnoreRegionCategory.HEADER)
        assert id_a == id_b
        assert id_a.startswith("ir_")

        region = IgnoreRegion(
            region_id=id_a,
            name="Odd Header",
            category=IgnoreRegionCategory.HEADER,
            rect=rect,
            scope=scope,
            fill_mode=MaskFillMode.PAPER_TONE,
            notes="Right-hand page running title",
        )
        restored = IgnoreRegion.from_dict(region.to_dict())
        assert restored == region


class TestOCRAndBookFiltering:
    def test_filter_ocr_result_respects_page_scope(self) -> None:
        ocr_page_0 = PageOCRResult(
            page_index=0,
            engine="mineru",
            engine_version="1.0.0",
            lines=(
                OCRLine(text="第一章 远方", box=_bbox(0.55, 0.02, 0.95, 0.07), confidence=0.98),
                OCRLine(
                    text="正文第一行内容。", box=_bbox(0.10, 0.20, 0.90, 0.25), confidence=0.97
                ),
                OCRLine(text="1", box=_bbox(0.47, 0.94, 0.53, 0.98), confidence=0.99),
            ),
        )
        regions = (
            IgnoreRegion(
                region_id="odd_hdr",
                name="Odd Header",
                category=IgnoreRegionCategory.HEADER,
                rect=NormalizedRect(0.50, 0.0, 1.0, 0.09),
                scope=PageScope(kind=PageScopeKind.ODD),
            ),
            IgnoreRegion(
                region_id="even_hdr",
                name="Even Header",
                category=IgnoreRegionCategory.HEADER,
                rect=NormalizedRect(0.0, 0.0, 0.50, 0.09),
                scope=PageScope(kind=PageScopeKind.EVEN),
            ),
            IgnoreRegion(
                region_id="footer_num",
                name="Footer",
                category=IgnoreRegionCategory.PAGE_NUMBER,
                rect=NormalizedRect(0.0, 0.92, 1.0, 1.0),
                scope=PageScope(kind=PageScopeKind.ALL),
            ),
        )
        res = filter_ocr_result_by_ignore_regions(ocr_page_0, regions, total_pages=4)
        assert res.original_line_count == 3
        assert res.kept_line_count == 1
        assert [line.text for line in res.filtered_ocr.lines] == ["正文第一行内容。"]
        assert {m.region_id for m in res.excluded_lines} == {"odd_hdr", "footer_num"}

    def test_filter_verified_book_emits_safety_warnings_and_preserves_none_boxes(self) -> None:
        book = VerifiedBook(
            title="测试书稿",
            pages=(
                VerifiedPage(
                    page_index=0,
                    lines=("页眉", "正文甲", "正文乙", "正文丙", "无框行"),
                    line_boxes=(
                        _bbox(0.1, 0.02, 0.9, 0.07),
                        _bbox(0.1, 0.20, 0.9, 0.25),
                        _bbox(0.1, 0.30, 0.9, 0.35),
                        _bbox(0.1, 0.40, 0.9, 0.45),
                        None,
                    ),
                    line_roles=(
                        LineRole.MARGINALIA,
                        LineRole.BODY,
                        LineRole.BODY,
                        LineRole.BODY,
                        LineRole.BODY,
                    ),
                ),
                VerifiedPage(
                    page_index=1,
                    lines=("整页甲", "整页乙", "整页丙"),
                    line_boxes=(
                        _bbox(0.1, 0.20, 0.9, 0.25),
                        _bbox(0.1, 0.30, 0.9, 0.35),
                        _bbox(0.1, 0.40, 0.9, 0.45),
                    ),
                ),
            ),
        )
        huge_region = IgnoreRegion(
            region_id="too_big",
            name="Oversized Mask",
            category=IgnoreRegionCategory.CUSTOM,
            rect=NormalizedRect(0.0, 0.0, 1.0, 0.55),
            scope=PageScope(kind=PageScopeKind.ALL),
        )
        report = filter_verified_book_by_ignore_regions(book, (huge_region,))
        assert report.total_excluded_lines == 7
        assert report.filtered_book.pages[0].lines == ("无框行",)
        assert report.filtered_book.pages[1].lines == ()
        warning_codes = {w.code for w in report.warnings}
        assert "excessive_coverage" in warning_codes
        assert "page_completely_emptied" in warning_codes
        assert report.has_high_severity_warnings is True


class TestAutoDiscoveryAndPresets:
    def test_discover_asymmetric_odd_even_headers_and_uniform_footer(self) -> None:
        pages: list[VerifiedPage] = []
        for idx in range(8):
            page_num = idx + 1
            if page_num % 2 == 1:
                hdr_box = _bbox(0.58, 0.02, 0.92, 0.06)
                hdr_text = "第一章 远行"
            else:
                hdr_box = _bbox(0.08, 0.02, 0.42, 0.06)
                hdr_text = "现代文学选集"
            pages.append(
                VerifiedPage(
                    page_index=idx,
                    lines=(
                        hdr_text,
                        f"这是第 {page_num} 页的正文内容，包含完整的文学叙述与对话。",
                        f"第二段正文继续推进叙事，位于页面中部安全区域，编号 {page_num}。",
                        str(page_num),
                    ),
                    line_boxes=(
                        hdr_box,
                        _bbox(0.10, 0.25, 0.90, 0.31),
                        _bbox(0.10, 0.45, 0.90, 0.51),
                        _bbox(0.46, 0.94, 0.54, 0.98),
                    ),
                )
            )
        book = VerifiedBook(title="现代文学选集", pages=tuple(pages))
        candidates = discover_candidate_ignore_regions(book.pages, min_support_ratio=0.5)
        assert len(candidates) >= 3

        scopes_by_cat = {(c.region.category, c.region.scope.kind) for c in candidates}
        assert (IgnoreRegionCategory.HEADER, PageScopeKind.ODD) in scopes_by_cat
        assert (IgnoreRegionCategory.HEADER, PageScopeKind.EVEN) in scopes_by_cat
        assert (IgnoreRegionCategory.FOOTER, PageScopeKind.ALL) in scopes_by_cat

    def test_builtin_presets_and_merge(self) -> None:
        presets = list_ignore_region_presets()
        assert len(presets) == 6
        cjk = get_ignore_region_preset("cjk_running_headers")
        assert len(cjk.regions) == 2

        merged = merge_ignore_regions(cjk.regions, cjk.regions)
        assert len(merged) == 2
        with pytest.raises(KeyError):
            get_ignore_region_preset("nonexistent_preset")

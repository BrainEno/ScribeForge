"""Comprehensive commercial regression tests for scan diagnostics & bilingual alignment."""

from __future__ import annotations

import pytest

from scribeforge.domain.bilingual_alignment_engine import align_bilingual_paragraphs
from scribeforge.domain.scan_quality_diagnostics import (
    RawScanMetrics,
    ScanDefectKind,
    diagnose_page_scan,
    summarize_book_scan_health,
)


def test_scan_quality_diagnostics_clean_vs_degraded() -> None:
    clean = diagnose_page_scan(RawScanMetrics(page_number=1, width_px=1200, height_px=1800))
    assert clean.health_score == 100.0
    assert clean.defects == ()
    assert clean.needs_human_rescan is False

    degraded = diagnose_page_scan(
        RawScanMetrics(
            page_number=2,
            width_px=600,
            height_px=900,
            estimated_dpi=110.0,
            skew_angle_deg=2.8,
            max_spine_shift_px=19.0,
            contrast_ratio=0.25,
            background_uniformity=0.45,
            yellowing_index=0.55,
            border_darkness_ratio=0.22,
            bleed_through_index=0.40,
            speckle_density=0.14,
            colored_stamp_ratio=0.07,
        )
    )
    assert degraded.needs_human_rescan is True
    assert degraded.health_score < 20.0
    kinds = {d.kind for d in degraded.defects}
    assert ScanDefectKind.LOW_RESOLUTION in kinds
    assert ScanDefectKind.SPINE_CURVATURE in kinds
    assert ScanDefectKind.INK_BLEED_THROUGH in kinds
    assert ScanDefectKind.LIBRARY_STAMP_OVERLAY in kinds
    assert degraded.to_dict()["defect_count"] == len(degraded.defects)

    summary = summarize_book_scan_health(
        [
            RawScanMetrics(page_number=1, width_px=1200, height_px=1800, yellowing_index=0.35),
            RawScanMetrics(page_number=2, width_px=1200, height_px=1800, yellowing_index=0.40),
            RawScanMetrics(page_number=3, width_px=1200, height_px=1800, estimated_dpi=100.0),
        ]
    )
    assert summary.total_pages == 3
    assert 3 in summary.rescan_candidate_pages
    assert "neutralize_yellowing" in summary.recommended_global_steps


@pytest.mark.parametrize(
    ("src", "tgt", "expected_units"),
    [
        (
            ["In 1923 the publisher issued a new edition.", "The second volume appeared in 1926."],
            ["1923年出版社推出了新版。", "第二卷于1926年面世。"],
            2,
        ),
        (
            [
                "First sentence in English.",
                "Second closely related sentence in English.",
                "Final closing remark in 1930.",
            ],
            [
                "英文的第一句与紧密相关的第二句合并译为一段中文。",
                "1930年的结语。",
            ],
            2,
        ),
    ],
)
def test_bilingual_alignment_1to1_and_2to1(
    src: list[str], tgt: list[str], expected_units: int
) -> None:
    res = align_bilingual_paragraphs(src, tgt, source_lang="en", target_lang="zh-Hans")
    assert len(res.units) == expected_units
    assert res.mean_confidence > 0.45
    assert '<table class="sf-table sf-bilingual-parallel">' in res.to_parallel_html()
    assert "| en | zh-Hans |" in res.to_parallel_markdown()

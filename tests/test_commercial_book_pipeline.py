"""End-to-end integration tests for the commercial book digitization pipeline."""

from __future__ import annotations

from scribeforge.domain.book_preflight import PreflightGateStatus
from scribeforge.domain.layout_reading_order import LayoutBlock
from scribeforge.pipeline.commercial_book_pipeline import (
    PageDigitizationInput,
    run_commercial_book_pipeline,
)


def test_commercial_book_pipeline_end_to_end() -> None:
    pages = [
        PageDigitizationInput(
            page_number=1,
            page_width=1000.0,
            page_height=1400.0,
            scan_quality_score=88.0,
            is_yellowed=True,
            blocks=(
                LayoutBlock(
                    "h1",
                    (100, 120, 700, 170),
                    "第一章 江南旧事",
                    font_size=18.0,
                    kind_hint="heading",
                ),
                LayoutBlock(
                    "p1",
                    (100, 220, 900, 300),
                    "他在旧书摊上偶然翻到一本泛黄的诗集①，自已读来爱不",
                    font_size=12.0,
                ),
                LayoutBlock(
                    "fn1",
                    (100, 1120, 880, 1150),
                    "① 1934年上海初版。",
                    font_size=9.5,
                    kind_hint="footnote",
                ),
                LayoutBlock(
                    "wm1", (100, 1310, 650, 1345), "超星数字图书馆 仅供学习交流", font_size=9.0
                ),
            ),
        ),
        PageDigitizationInput(
            page_number=2,
            page_width=1000.0,
            page_height=1400.0,
            scan_quality_score=90.0,
            is_yellowed=True,
            blocks=(
                LayoutBlock(
                    "p2", (100, 180, 900, 260), "释手，遂决定连夜抄录全篇。", font_size=12.0
                ),
                LayoutBlock(
                    "h2",
                    (100, 320, 700, 370),
                    "第二章 梅雨时节",
                    font_size=18.0,
                    kind_hint="heading",
                ),
                LayoutBlock(
                    "p3", (100, 420, 900, 500), "窗外细雨绵绵，茶香萦绕书房。", font_size=12.0
                ),
            ),
        ),
    ]

    result = run_commercial_book_pipeline(
        pages,
        title="江南旧事",
        author="测试作者",
        language="zh-Hans",
        has_cover_image=True,
    )
    summary = result.to_executive_summary()
    assert summary["total_pages"] == 2
    assert summary["quarantined_noise_lines"] == 1
    assert summary["toc_entries"] == 2
    assert summary["toc_anomalies"] == 0
    assert summary["footnotes_linked"] == 1
    assert summary["cross_page_merges"] == 1
    assert summary["proofing_suggestions"] >= 1
    assert result.preflight_report.gate_status == PreflightGateStatus.PASS
    assert "table.sf-table" in result.compiled_css

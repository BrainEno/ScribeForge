"""Stress and unit tests for 300-600 page large-book batch proofing & triage operations."""

from __future__ import annotations

import pytest

from scribeforge.domain.large_book_batch_ops import (
    LargeBookBlock,
    build_priority_triage_queue,
    compute_proofing_velocity_report,
    preview_and_apply_bulk_replace,
    revert_bulk_replace,
)


def _generate_400_page_book() -> list[LargeBookBlock]:
    blocks: list[LargeBookBlock] = []
    for page in range(400):
        ch = f"第 {(page // 40) + 1} 章"
        # Mix clean blocks, low-confidence blocks, glossary hits, and mojibake
        blocks.append(
            LargeBookBlock(
                page_index=page,
                block_id=f"p{page}-b0",
                chapter_title=ch,
                text="江南书林记旧版刻本正文。"
                if page % 10 != 0
                else "辨证法与\ufffd乱码测试。。。",
                confidence=0.62 if page % 10 == 0 else (0.80 if page % 7 == 0 else 0.97),
                reviewed=page < 100,
                has_glossary_hit=(page % 10 == 0),
                has_continuity_seam=(page % 25 == 0),
            )
        )
    return blocks


def test_priority_triage_queue_scales_to_400_pages() -> None:
    book = _generate_400_page_book()
    report = build_priority_triage_queue(book, sprint_size=20, min_severity="low")

    assert report.total_pages == 400
    assert report.total_blocks == 400
    assert report.unreviewed_blocks == 300
    assert report.flagged_items_count > 50
    assert report.severity_counts["critical"] >= 30
    assert len(report.sprints) >= 3
    # Highest-risk critical items come first
    assert report.sprints[0].items[0].severity == "critical"
    assert report.to_dict()["total_pages"] == 400


def test_bulk_replace_dry_run_apply_and_undo() -> None:
    blocks = [
        LargeBookBlock(page_index=0, block_id="p0-b0", chapter_title="Ch1", text="辨证法第一条"),
        LargeBookBlock(page_index=5, block_id="p5-b0", chapter_title="Ch1", text="辨证法第二条"),
        LargeBookBlock(page_index=15, block_id="p15-b0", chapter_title="Ch2", text="辨证法第三条"),
    ]

    with pytest.raises(ValueError, match="pattern"):
        preview_and_apply_bulk_replace(blocks, pattern="", replacement="x")

    # Dry run does not mutate updated_blocks
    dry = preview_and_apply_bulk_replace(
        blocks,
        pattern="辨证法",
        replacement="辩证法",
        page_start=0,
        page_end=10,
        dry_run=True,
    )
    assert dry.total_replacements == 2
    assert dry.pages_affected == (0, 5)
    assert dry.updated_blocks[0].text == "辨证法第一条"

    # Real apply mutates only pages 0..10 and supports full undo
    applied = preview_and_apply_bulk_replace(
        blocks,
        pattern="辨证法",
        replacement="辩证法",
        page_start=0,
        page_end=10,
        dry_run=False,
    )
    assert applied.modified_block_count == 2
    assert applied.updated_blocks[0].text == "辩证法第一条"
    assert applied.updated_blocks[1].text == "辩证法第二条"
    assert applied.updated_blocks[2].text == "辨证法第三条"
    assert applied.to_dict()["modified_block_count"] == 2

    reverted = revert_bulk_replace(applied.updated_blocks, applied.undo_snapshot)
    assert [b.text for b in reverted] == [b.text for b in blocks]


def test_proofing_velocity_report_empty_and_400_pages() -> None:
    empty = compute_proofing_velocity_report([])
    assert empty.overall_completion_pct == 100.0
    assert empty.estimated_remaining_hours == 0.0

    book = _generate_400_page_book()
    velocity = compute_proofing_velocity_report(book, elapsed_hours=2.0)
    assert velocity.total_pages == 400
    assert velocity.reviewed_pages == 100
    assert velocity.overall_completion_pct == 25.0
    assert velocity.pages_per_hour == 50.0
    assert velocity.estimated_remaining_hours == 6.0
    assert len(velocity.chapters) == 10
    assert velocity.to_dict()["reviewed_pages"] == 100

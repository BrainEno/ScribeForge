"""Tests for large-book (300-600p) batch review triage, find/replace, undo, and heatmap."""

from __future__ import annotations

import pytest

from scribeforge.domain.batch_review import (
    BatchActionKind,
    BatchFilterCriteria,
    BatchReviewItem,
    BatchUndoStack,
    FindReplaceSpec,
    TriagePreset,
    build_batch_decision_plan,
    filter_review_items,
    preset_counts,
    preview_find_replace,
    summarize_book_progress,
)


def _sample_items() -> list[BatchReviewItem]:
    return [
        BatchReviewItem(
            item_key="p0-i0",
            page_index=0,
            pair_index=0,
            primary_text="1955年，北京出版社出版。",
            secondary_text="1955年, 北京出版社出版。",
            risk_level="low",
            confidence=0.92,
        ),
        BatchReviewItem(
            item_key="p0-i1",
            page_index=0,
            pair_index=1,
            primary_text="第一章 导论",
            secondary_text="第—章 导论",
            vlm_text="第一章 导论",
            risk_level="high",
            confidence=0.68,
            is_multiline_group=True,
            is_bookmarked=True,
        ),
        BatchReviewItem(
            item_key="p1-i0",
            page_index=1,
            pair_index=0,
            primary_text="古籍整理丛书 12",
            secondary_text="",
            risk_level="medium",
            confidence=0.55,
        ),
        BatchReviewItem(
            item_key="p2-i0",
            page_index=2,
            pair_index=0,
            primary_text="已人工复核确认的句子。",
            secondary_text="已人工复核确认的句子。",
            current_draft="已人工复核确认的句子。",
            risk_level="low",
            confidence=0.99,
            is_resolved=True,
        ),
    ]


def test_filter_review_items_and_preset_counts() -> None:
    items = _sample_items()
    counts = preset_counts(items)
    assert counts[TriagePreset.ALL] == 4
    assert counts[TriagePreset.PUNCTUATION_ONLY] == 1
    assert counts[TriagePreset.HIGH_RISK] == 1
    assert counts[TriagePreset.MULTILINE_MISMATCH] == 1
    assert counts[TriagePreset.LOW_CONFIDENCE] == 2
    assert counts[TriagePreset.BOOKMARKED] == 1

    punct = filter_review_items(items, BatchFilterCriteria(preset=TriagePreset.PUNCTUATION_ONLY))
    assert [c.item_key for c in punct] == ["p0-i0"]

    page_range = filter_review_items(
        items, BatchFilterCriteria(page_start=2, page_end=3, unresolved_only=True)
    )
    assert [c.item_key for c in page_range] == ["p1-i0"]

    query_hits = filter_review_items(
        items, BatchFilterCriteria(search_query="古籍整理", unresolved_only=True)
    )
    assert [c.item_key for c in query_hits] == ["p1-i0"]


def test_build_batch_decision_plan_variants() -> None:
    items = _sample_items()
    all_keys = {i.item_key for i in items}
    plan_primary = build_batch_decision_plan(items, all_keys, action=BatchActionKind.ACCEPT_PRIMARY)
    assert plan_primary.applied_count >= 3

    plan_secondary = build_batch_decision_plan(
        items, all_keys, action=BatchActionKind.ACCEPT_SECONDARY
    )
    # p1-i0 has empty secondary_text -> skipped
    skipped_keys = [c.item_key for c in plan_secondary.changes if c.skipped_reason]
    assert "p1-i0" in skipped_keys

    plan_vlm = build_batch_decision_plan(items, all_keys, action=BatchActionKind.ACCEPT_VLM)
    applied_vlm = [c.item_key for c in plan_vlm.changes if not c.skipped_reason]
    assert applied_vlm == ["p0-i1"]

    plan_custom = build_batch_decision_plan(
        items,
        {"p0-i0"},
        action=BatchActionKind.SET_CUSTOM_TEXT,
        custom_text="1955年，北京出版社出版。",
    )
    assert plan_custom.applied_count == 1
    assert plan_custom.changes[0].after_text == "1955年，北京出版社出版。"


def test_preview_find_replace_plain_and_regex() -> None:
    items = _sample_items()
    plain = preview_find_replace(
        items,
        FindReplaceSpec(pattern="第一章", replacement="第壹章", use_regex=False),
    )
    assert plain.matched_items == 1
    assert plain.total_replacements == 1
    assert plain.matches[0].item_key == "p0-i1"
    assert plain.matches[0].after_text == "第壹章 导论"

    plan = plain.to_decision_plan()
    assert plan.applied_count == 1

    regex = preview_find_replace(
        items,
        FindReplaceSpec(pattern=r"(\d{4})年", replacement=r"\1 年", use_regex=True),
    )
    assert regex.matched_items == 1
    assert regex.matches[0].after_text == "1955 年，北京出版社出版。"

    with pytest.raises(ValueError, match="empty"):
        preview_find_replace(items, FindReplaceSpec(pattern="", replacement="x"))

    with pytest.raises(ValueError, match="regex"):
        preview_find_replace(
            items, FindReplaceSpec(pattern="[unclosed", replacement="x", use_regex=True)
        )


def test_batch_undo_stack_push_undo_redo_and_capacity() -> None:
    items = _sample_items()
    stack = BatchUndoStack(max_depth=2)
    p1 = build_batch_decision_plan(
        items, {"p0-i0"}, action=BatchActionKind.ACCEPT_PRIMARY, label="p1"
    )
    p2 = build_batch_decision_plan(items, {"p0-i1"}, action=BatchActionKind.ACCEPT_VLM, label="p2")
    p3 = build_batch_decision_plan(
        items,
        {"p0-i0"},
        action=BatchActionKind.SET_CUSTOM_TEXT,
        custom_text="custom",
        label="p3",
    )

    stack.push(p1)
    stack.push(p2)
    stack.push(p3)
    assert stack.undo_depth == 2
    assert stack.can_undo is True
    assert stack.can_redo is False

    undone = stack.pop_undo()
    assert undone == p3
    assert stack.can_redo is True
    redone = stack.pop_redo()
    assert redone == p3

    assert stack.pop_undo() == p3
    assert stack.pop_undo() == p2
    assert stack.pop_undo() is None


def test_summarize_book_progress_heatmap_and_eta() -> None:
    items = _sample_items()
    summary = summarize_book_progress(
        items,
        total_pages=5,
        session_resolved_count=20,
        session_elapsed_seconds=120.0,
    )
    assert summary.total_pages == 5
    assert summary.total_items == 4
    assert summary.resolved_items == 1
    assert summary.high_risk_remaining == 1
    assert summary.bookmarked_count == 1
    assert summary.items_per_minute == 10.0
    assert summary.estimated_remaining_minutes == 0.3
    assert len(summary.pages) == 5
    assert summary.pages[0].status == "high_risk"
    assert summary.pages[2].status == "done"
    assert summary.pages[3].status == "done"
    payload = summary.to_dict()
    assert payload["total_pages"] == 5
    assert len(payload["pages"]) == 5

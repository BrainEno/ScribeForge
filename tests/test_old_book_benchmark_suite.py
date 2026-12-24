"""Reproducible old-book digitization benchmark verification test."""

from __future__ import annotations

from scribeforge.domain.old_book_benchmark_runner import run_old_book_benchmark


def test_old_book_benchmark_suite_metrics() -> None:
    report = run_old_book_benchmark()
    assert report.sample_count == 6
    assert report.split_accuracy >= 0.80
    assert report.dewarp_safe_fallback_rate == 1.0
    assert report.reading_order_accuracy >= 0.90
    assert report.footnote_link_accuracy >= 0.90
    assert report.table_cell_accuracy >= 0.80
    assert 0.0 <= report.mean_cer <= 0.25
    assert 0.0 <= report.human_review_ratio <= 1.0

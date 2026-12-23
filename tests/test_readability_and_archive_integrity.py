"""Tests for manuscript readability analytics & BagIt archive integrity verifier."""

from __future__ import annotations

from scribeforge.domain.book_typography_metrics_and_readability import (
    analyze_book_readability,
    analyze_chapter_metrics,
)
from scribeforge.domain.scan_archive_integrity_verifier import (
    FileVerificationStatus,
    build_bagit_manifest,
    detect_filename_sequence_gaps,
    parse_bagit_manifest,
    verify_archive_payload,
)


def test_analyze_chapter_and_book_readability_balance() -> None:
    empty = analyze_book_readability([])
    assert empty.total_cjk_chars == 0
    assert empty.chapter_length_cv == 0.0

    normal_ch = (
        "「这是一段对话。」"
        + "古典文献数字化工作需要严谨的校勘与版式设计。" * 12
        + " English notes."
    )
    stub_ch = "极短章节。"
    merged_ch = normal_ch * 4

    report = analyze_book_readability(
        [
            (1, "第一章", normal_ch),
            (2, "第二章", normal_ch),
            (3, "第三章残缺", stub_ch),
            (4, "第四章合并", merged_ch),
        ]
    )
    assert report.total_cjk_chars > 500
    assert report.total_latin_words >= 12
    assert report.estimated_total_read_minutes > 1.0
    assert 3 in report.anomalous_chapters
    assert 4 in report.anomalous_chapters
    assert report.chapters[2].balance_flag == "too_short_stub"
    assert report.chapters[3].balance_flag == "possible_merged_chapter"
    assert report.chapters[0].dialogue_ratio > 0.0
    assert "全书字数、可读性与章节均衡度分析" in report.to_markdown()

    single = analyze_chapter_metrics(1, "空", "")
    assert single.total_units == 0
    assert single.sentence_count == 0


def test_bagit_manifest_build_verify_and_sequence_gaps() -> None:
    payload = {
        "pages/page_0001.png": b"img-1",
        "pages/page_0002.png": b"img-2",
        "pages/page_0003.png": b"img-3",
        "metadata/book.json": b'{"title":"test"}',
    }
    manifest = build_bagit_manifest(payload)
    parsed = parse_bagit_manifest(manifest)
    assert len(parsed) == 4

    ok = verify_archive_payload(manifest, payload)
    assert ok.is_intact is True
    assert ok.valid_count == 4
    assert ok.sequence_gaps == ()
    assert "PASS" in ok.to_markdown()

    # Tampered + missing + unexpected + sequence gap (page_0002 removed, page_0005 added)
    broken = {
        "pages/page_0001.png": b"img-1",
        "pages/page_0003.png": b"TAMPERED",
        "pages/page_0005.png": b"extra-page",
        "metadata/book.json": b'{"title":"test"}',
    }
    bad = verify_archive_payload(manifest, broken)
    assert bad.is_intact is False
    assert bad.valid_count == 2
    assert bad.missing_count == 1
    assert bad.corrupted_count == 1
    assert bad.unexpected_count == 1
    assert set(bad.sequence_gaps) == {2, 4}
    statuses = {item.relative_path: item.status for item in bad.items}
    assert statuses["pages/page_0002.png"] == FileVerificationStatus.MISSING
    assert statuses["pages/page_0003.png"] == FileVerificationStatus.CORRUPTED
    assert statuses["pages/page_0005.png"] == FileVerificationStatus.UNEXPECTED
    assert "FAIL" in bad.to_markdown()
    assert detect_filename_sequence_gaps(["single.png"]) == ()

"""Tests for restoration profiles, EPUB 3 archive auditor, and batch proofing engine."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from scribeforge.domain.batch_proofing_engine import (
    normalize_cjk_punctuation_line,
    plan_batch_replace,
    scan_book_for_proofing_suggestions,
)
from scribeforge.domain.epub_quality_auditor import (
    AuditSeverity,
    audit_epub_archive,
)
from scribeforge.domain.scan_pipeline_profiles import (
    ScanSampleTelemetry,
    get_restoration_profile,
    list_restoration_profiles,
    recommend_restoration_profile,
)


def _write_minimal_valid_epub(path: Path, *, break_anchor: bool = False) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:identifier id='uid'>urn:uuid:12345</dc:identifier>"
            "<dc:title>Test Book</dc:title>"
            "<dc:language>zh-Hans</dc:language>"
            '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>'
            "</metadata>"
            "<manifest>"
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
            '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            "</manifest>"
            '<spine><itemref idref="ch1"/></spine>'
            "</package>",
        )
        target_href = "ch1.xhtml#missing_fn" if break_anchor else "ch1.xhtml#fn1"
        zf.writestr(
            "OEBPS/nav.xhtml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Nav</title></head>'
            f'<body><nav><ol><li><a href="{target_href}">Chapter 1</a></li></ol></nav></body></html>',
        )
        zf.writestr(
            "OEBPS/ch1.xhtml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Ch1</title></head>'
            '<body><h1 id="fn1">第一章</h1><p>正文内容。</p></body></html>',
        )


def test_restoration_profiles_catalog_and_recommender() -> None:
    profiles = list_restoration_profiles()
    assert len(profiles) == 7
    assert get_restoration_profile("republic-lead-type").enable_stamp_suppression is True

    with pytest.raises(KeyError):
        get_restoration_profile("unknown-era")

    rec_vertical = recommend_restoration_profile(
        ScanSampleTelemetry(mean_quality_score=62.0, vertical_cjk_ratio=0.85, spread_page_ratio=0.7)
    )
    assert rec_vertical.profile.profile_id == "woodblock-classic-cjk"

    rec_bilingual = recommend_restoration_profile(
        ScanSampleTelemetry(
            mean_quality_score=80.0, bilingual_page_ratio=0.60, multi_column_ratio=0.8
        )
    )
    assert rec_bilingual.profile.profile_id == "bilingual-parallel-edition"

    rec_microfilm = recommend_restoration_profile(
        ScanSampleTelemetry(mean_quality_score=38.0, bleed_through_ratio=0.5)
    )
    assert rec_microfilm.profile.profile_id == "library-microfilm-heavy"

    rec_clean = recommend_restoration_profile(ScanSampleTelemetry(mean_quality_score=94.0))
    assert rec_clean.profile.profile_id == "clean-modern-print"


def test_epub_quality_auditor_valid_and_broken_archives(tmp_path: Path) -> None:
    good_epub = tmp_path / "good.epub"
    _write_minimal_valid_epub(good_epub, break_anchor=False)
    report = audit_epub_archive(good_epub)
    assert report.is_valid is True
    assert report.score == 100.0
    assert report.title == "Test Book"
    assert "mimetype_entry_valid" in report.passed_checks

    warn_epub = tmp_path / "warn.epub"
    _write_minimal_valid_epub(warn_epub, break_anchor=True)
    warn_report = audit_epub_archive(warn_epub)
    assert warn_report.is_valid is True
    assert warn_report.warning_count >= 1
    assert any(f.code == "BROKEN_INTERNAL_ANCHOR" for f in warn_report.findings)

    bad_epub = tmp_path / "bad.epub"
    with zipfile.ZipFile(bad_epub, "w") as zf:
        zf.writestr("other.txt", "hello")
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_DEFLATED)
    bad_report = audit_epub_archive(bad_epub)
    assert bad_report.is_valid is False
    assert any(f.severity == AuditSeverity.ERROR for f in bad_report.findings)


def test_batch_proofing_punctuation_confusions_and_undo() -> None:
    norm, changes = normalize_cjk_punctuation_line(
        "他说:今天天气真好,详见 https://example.com/a,b?x=1 !"
    )
    assert changes >= 2
    assert "他说：" in norm
    assert "真好，" in norm
    assert "https://example.com/a,b?x=1" in norm

    pages: dict[int, list[str]] = {
        1: ["他自已己经决定了,周未去边疆戊守。", "The old b0ok sat on the desk."],
        2: ["子日:学而时习之。"],
    }
    audit = scan_book_for_proofing_suggestions(pages)
    rule_ids = {s.rule_id for s in audit.suggestions}
    assert "cjk_confusion_zi_ji" in rule_ids
    assert "cjk_confusion_yi_jing" in rule_ids
    assert "cjk_confusion_zhou_mo" in rule_ids
    assert "cjk_confusion_shu_shou" in rule_ids
    assert "en_ocr_zero_for_o" in rule_ids
    assert audit.auto_safe_count >= 3

    plan = plan_batch_replace(pages, "自已", "自己")
    assert plan.total_replacements == 1
    applied = plan.apply_to_pages(pages)
    assert "自己" in applied[1][0]
    reverted = plan.revert_pages(applied)
    assert reverted[1][0] == pages[1][0]

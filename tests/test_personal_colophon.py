"""Tests for personal restoration colophon & Ex-Libris SVG embedding (#318)."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from xml.etree import ElementTree

import pytest

from scribeforge.adapters.epub import build_epub
from scribeforge.domain.acceptance import AcceptanceSummary
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.personal_colophon import (
    ExLibrisStyle,
    PersonalColophonSpec,
    colophon_sidecar_json,
    render_ex_libris_svg,
    render_personal_colophon_xhtml,
)


def _sample_book() -> VerifiedBook:
    return VerifiedBook(
        title="旧版诗集",
        pages=(
            VerifiedPage(
                page_index=1,
                lines=("山月照松风，", "孤灯映旧书。"),
            ),
        ),
        acceptance=AcceptanceSummary(pairs=2, spot_check=(), max_machine_risk=0.05),
    )


@pytest.mark.parametrize("style", list(ExLibrisStyle))
def test_render_ex_libris_svg_valid_xml_for_all_styles(style: ExLibrisStyle) -> None:
    spec = PersonalColophonSpec(
        book_title="旧版诗集",
        owner_name="林清玄",
        motto="字句归真，纸墨长存",
        style=style,
        restored_at="2026-12-28T03:00:00+00:00",
        source_sha256="abcdef1234567890" * 4,
    )
    svg = render_ex_libris_svg(spec)
    root = ElementTree.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "林清玄" in svg
    assert "SF-2026-ABCDEF12" in svg


def test_render_personal_colophon_xhtml_bilingual() -> None:
    zh_spec = PersonalColophonSpec(
        book_title="旧版诗集",
        owner_name="藏书人甲",
        page_count=128,
        chapter_count=12,
        accepted_pairs=340,
        language="zh-CN",
        restored_at="2026-12-28T00:00:00Z",
        source_sha256="1234567890abcdef" * 4,
    )
    zh_xhtml = render_personal_colophon_xhtml(zh_spec)
    ElementTree.fromstring(zh_xhtml)
    assert 'epub:type="colophon"' in zh_xhtml
    assert "藏书票与修复牌记" in zh_xhtml
    assert "128 页" in zh_xhtml

    en_spec = PersonalColophonSpec(
        book_title="Collected Poems",
        owner_name="A. Reader",
        page_count=90,
        chapter_count=6,
        accepted_pairs=150,
        language="en",
        restored_at="2026-12-28T00:00:00Z",
        source_sha256="fedcba0987654321" * 4,
    )
    en_xhtml = render_personal_colophon_xhtml(en_spec)
    ElementTree.fromstring(en_xhtml)
    assert "Colophon &amp; Ex Libris" in en_xhtml
    assert "90 pages" in en_xhtml


def test_build_epub_with_colophon_passes_integrity_check() -> None:
    book = _sample_book()
    spec = PersonalColophonSpec(
        book_title=book.title,
        owner_name="星野藏书",
        motto="纸墨常新",
        style=ExLibrisStyle.EDITORIAL_CREST,
        restored_at="2026-12-28T00:00:00Z",
        page_count=1,
        chapter_count=0,
        accepted_pairs=2,
        source_sha256="a1b2c3d4" * 8,
        language="zh-CN",
    )
    epub_bytes = build_epub(
        book,
        identifier="urn:scribeforge:test-colophon-001",
        language="zh-CN",
        modified=datetime(2026, 12, 28, 0, 0, 0, tzinfo=timezone.utc),
        colophon=spec,
    )
    import io

    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as zf:
        names = set(zf.namelist())
        assert "OEBPS/colophon.xhtml" in names
        colophon_xml = zf.read("OEBPS/colophon.xhtml").decode("utf-8")
        assert "星野藏书" in colophon_xml
        assert "纸墨常新" in colophon_xml
        assert 'epub:type="colophon"' in colophon_xml
        opf_xml = zf.read("OEBPS/content.opf").decode("utf-8")
        assert 'id="colophon"' in opf_xml
        assert 'properties="svg"' in opf_xml
        css = zf.read("OEBPS/styles/book.css").decode("utf-8")
        assert "section.personal-colophon" in css


def test_colophon_omits_missing_provenance_and_clamps_long_text() -> None:
    spec = PersonalColophonSpec(
        book_title="旧版诗集",
        owner_name="非常非常长的一段藏书人签名超过十八个汉字用来测试边界截断",
        motto="这是一句非常长的座右铭测试文本确保在藏书票矢量图内不会溢出边界框",
        style=ExLibrisStyle.CLASSIC_SEAL,
        restored_at="",
        source_sha256="",
        language="zh-CN",
    )
    assert spec.resolved_serial() == "SF-00000000"
    svg = render_ex_libris_svg(spec)
    ElementTree.fromstring(svg)
    assert "…" in svg
    assert "Songti SC" in svg

    xhtml = render_personal_colophon_xhtml(spec)
    ElementTree.fromstring(xhtml)
    assert "N/A" not in xhtml
    assert "修复日期" not in xhtml
    assert "底本指纹" not in xhtml


def test_build_epub_without_colophon_omits_colophon_document() -> None:
    book = _sample_book()
    epub_bytes = build_epub(
        book,
        identifier="urn:scribeforge:test-no-colophon",
        language="zh-CN",
        modified=datetime(2026, 12, 28, 0, 0, 0, tzinfo=timezone.utc),
    )
    import io

    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as zf:
        assert "OEBPS/colophon.xhtml" not in zf.namelist()


def test_colophon_sidecar_json_roundtrip() -> None:
    spec = PersonalColophonSpec(
        book_title="旧版诗集",
        owner_name="山居书屋",
        style=ExLibrisStyle.MINIMAL_PRESS,
        archive_serial="SF-CUSTOM-0042",
        restored_at="2026-12-28T00:00:00Z",
        page_count=42,
        chapter_count=4,
        accepted_pairs=88,
        source_sha256="deadbeef" * 8,
    )
    raw = colophon_sidecar_json(spec, output_file="poems.epub", output_sha256="cafe" * 16)
    data = json.loads(raw)
    assert data["schema_version"] == 1
    assert data["owner_name"] == "山居书屋"
    assert data["ex_libris_style"] == "minimal_press"
    assert data["archive_serial"] == "SF-CUSTOM-0042"
    assert data["output_file"] == "poems.epub"

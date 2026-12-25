"""Tests for commercial publishing theme engine and 6-format direct verified export."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from scribeforge.adapters.epub import (
    AVAILABLE_EXPORT_THEMES,
    BOOK_STYLESHEET,
    DEFAULT_THEME,
    build_epub,
    resolve_epub_theme,
)
from scribeforge.adapters.html_markdown_export import build_html5, build_markdown
from scribeforge.cli import main as cli_main
from scribeforge.domain.content import (
    PageImageRole,
    VerifiedBook,
    VerifiedChapter,
    VerifiedImage,
    VerifiedPage,
)
from scribeforge.domain.ocr import BoundingBox
from scribeforge.domain.paragraphs import LineRole
from scribeforge.domain.publishing_themes import list_publishing_themes

_MODIFIED = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _sample_book(*, with_cover: bool = False) -> VerifiedBook:
    pages: list[VerifiedPage] = []
    images: list[VerifiedImage] = []
    offset = 0
    if with_cover:
        pages.append(VerifiedPage(page_index=0, lines=()))
        images.append(
            VerifiedImage(
                page_index=0,
                file_name="page-0000.png",
                media_type="image/png",
                role=PageImageRole.COVER,
                sha256=hashlib.sha256(_TINY_PNG).hexdigest(),
                data=_TINY_PNG,
                alt="Cover",
            )
        )
        offset = 1

    pages.append(
        VerifiedPage(
            page_index=offset,
            lines=(
                "第一章 缘起",
                "夫天地者，万物之逆旅也；光阴者，百代之过客也。",
                "床前明月光",
                "疑是地上霜",
                "注：此句出自李白《春夜宴从弟桃花园序》。",
            ),
            line_boxes=(
                BoundingBox(0.1, 0.08, 0.4, 0.06),
                BoundingBox(0.1, 0.20, 0.8, 0.08),
                BoundingBox(0.2, 0.36, 0.5, 0.06),
                BoundingBox(0.2, 0.44, 0.5, 0.06),
                BoundingBox(0.1, 0.84, 0.75, 0.06),
            ),
            line_roles=(
                LineRole.HEADING,
                LineRole.BODY,
                LineRole.VERSE,
                LineRole.VERSE,
                LineRole.FOOTNOTE,
            ),
            printed_label="1",
        )
    )
    pages.append(
        VerifiedPage(
            page_index=offset + 1,
            lines=(
                "第二章 终篇",
                "开琼筵以坐花，飞羽觞而醉月。",
            ),
            line_boxes=(
                BoundingBox(0.1, 0.08, 0.4, 0.06),
                BoundingBox(0.1, 0.22, 0.8, 0.08),
            ),
            line_roles=(
                LineRole.HEADING,
                LineRole.BODY,
            ),
            printed_label="2",
        )
    )
    return VerifiedBook(
        title="古籍测试集",
        pages=tuple(pages),
        chapters=(
            VerifiedChapter(title="第一章 缘起", level=1, page_index=offset, printed_page="1"),
            VerifiedChapter(title="第二章 终篇", level=1, page_index=offset + 1, printed_page="2"),
        ),
        images=tuple(images),
    )


def test_resolve_epub_theme_default_and_invalid() -> None:
    css, direction = resolve_epub_theme(None)
    assert css == BOOK_STYLESHEET
    assert direction is None

    css_default, direction_default = resolve_epub_theme(DEFAULT_THEME)
    assert css_default == BOOK_STYLESHEET
    assert direction_default is None

    with pytest.raises(ValueError, match="Unknown publishing theme"):
        resolve_epub_theme("nonexistent-theme")


def test_epub_default_theme_is_byte_identical_to_none() -> None:
    book = _sample_book(with_cover=True)
    raw_none = build_epub(
        book,
        identifier="urn:scribeforge:test-theme-default",
        language="zh",
        modified=_MODIFIED,
        author="李白",
    )
    raw_default = build_epub(
        book,
        identifier="urn:scribeforge:test-theme-default",
        language="zh",
        modified=_MODIFIED,
        author="李白",
        theme="default",
    )
    assert raw_none == raw_default
    with zipfile.ZipFile(io.BytesIO(raw_none)) as archive:
        opf = archive.read("OEBPS/content.opf").decode("utf-8")
        assert "page-progression-direction" not in opf


@pytest.mark.parametrize("theme_spec", list_publishing_themes(), ids=lambda t: t.theme_id)
def test_epub_all_commercial_themes_compile_and_verify(theme_spec) -> None:
    book = _sample_book(with_cover=True)
    data = build_epub(
        book,
        identifier=f"urn:scribeforge:test-{theme_spec.theme_id}",
        language="zh",
        modified=_MODIFIED,
        author="李白",
        theme=theme_spec.theme_id,
    )
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        css = archive.read("OEBPS/styles/book.css").decode("utf-8")
        opf = archive.read("OEBPS/content.opf").decode("utf-8")

    assert "ScribeForge Commercial Publishing Theme:" in css
    assert f"({theme_spec.theme_id})" in css
    assert "div.verse" in css
    if theme_spec.theme_id == "classic-cjk-vertical":
        assert 'page-progression-direction="rtl"' in opf
        assert "writing-mode: vertical-rl;" in css
    else:
        assert 'page-progression-direction="rtl"' not in opf


def test_html5_reader_edition_embeds_theme_toc_and_images_deterministically() -> None:
    book = _sample_book(with_cover=True)
    first = build_html5(
        book,
        identifier="urn:scribeforge:html5-test",
        language="zh",
        modified=_MODIFIED,
        author="李白",
        theme="classic-cjk-vertical",
    )
    second = build_html5(
        book,
        identifier="urn:scribeforge:html5-test",
        language="zh",
        modified=_MODIFIED,
        author="李白",
        theme="classic-cjk-vertical",
    )
    assert first == second

    text = first.decode("utf-8")
    assert text.startswith("<!DOCTYPE html>")
    assert '<meta name="scribeforge:theme" content="classic-cjk-vertical">' in text
    assert "ScribeForge Commercial Publishing Theme:" in text
    assert "(classic-cjk-vertical)" in text
    assert 'dir="rtl"' in text
    assert "data:image/png;base64," in text
    assert '<nav class="sf-toc"' in text
    assert "第一章 缘起" in text
    assert "第二章 终篇" in text
    assert '<div class="verse">' in text
    assert '<aside class="footnote">' in text


def test_markdown_export_has_frontmatter_semantics_and_is_deterministic() -> None:
    book = _sample_book(with_cover=False)
    first = build_markdown(
        book,
        identifier="urn:scribeforge:md-test",
        language="zh",
        modified=_MODIFIED,
        author="李白",
    )
    second = build_markdown(
        book,
        identifier="urn:scribeforge:md-test",
        language="zh",
        modified=_MODIFIED,
        author="李白",
    )
    assert first == second

    text = first.decode("utf-8")
    assert text.startswith("---\n")
    assert 'title: "古籍测试集"' in text
    assert 'author: "李白"' in text
    assert 'language: "zh"' in text
    assert "# 古籍测试集" in text
    assert "## 第一章 缘起" in text
    assert "<!-- page: 0 (folio: 1) -->" in text
    assert "> 床前明月光  \n> 疑是地上霜" in text
    assert "> *[Footnote]* 注：此句出自李白《春夜宴从弟桃花园序》。" in text


def test_cli_export_supports_themes_html5_markdown_and_receipt_verification(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from scribeforge.storage.sqlite import SQLiteStore

    store_dir = tmp_path / "book.scribeforge"
    store_dir.mkdir()
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    source_sha256 = "a" * 64
    store.create_project(
        title="古籍测试集",
        source_uri=str(tmp_path / "source.pdf"),
        source_sha256=source_sha256,
    )
    store.close()

    book = _sample_book(with_cover=True)
    outputs = [
        (tmp_path / "out.epub", "modern-cjk-literary"),
        (tmp_path / "out.html", "eink-minimal"),
        (tmp_path / "out.md", "default"),
    ]

    with patch("scribeforge.cli.assemble_verified_content", return_value=book):
        for out_path, theme in outputs:
            capsys.readouterr()
            rc = cli_main(
                [
                    "export",
                    "--store",
                    str(store_dir),
                    "--out",
                    str(out_path),
                    "--language",
                    "zh",
                    "--modified",
                    "2026-12-25T12:00:00Z",
                    "--theme",
                    theme,
                    "--json",
                ],
            )
            assert rc == 0, f"CLI export failed for {out_path}"
            payload = json.loads(capsys.readouterr().out)
            assert payload["theme"] == theme
            assert out_path.exists()
            assert Path(payload["receipt"]).exists()

            verify_rc = cli_main(
                [
                    "verify-export",
                    "--file",
                    str(out_path),
                    "--source-sha256",
                    source_sha256,
                ],
            )
            assert verify_rc == 0
            verify_payload = json.loads(capsys.readouterr().out)
            assert verify_payload["status"] == "consistent"
            assert verify_payload["project_source_matches"] is True
            assert verify_payload["normalization_matches_artifact"] is True

    assert "default" in AVAILABLE_EXPORT_THEMES
    assert "classic-cjk-vertical" in AVAILABLE_EXPORT_THEMES

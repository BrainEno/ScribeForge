"""Tests for book-wide visual heading clustering on chapterless scanned books."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from scribeforge.adapters.docx import build_docx
from scribeforge.adapters.epub import build_epub
from scribeforge.adapters.export_check import check_docx, check_epub, check_mobi
from scribeforge.adapters.mobi import build_mobi
from scribeforge.domain.content import VerifiedBook, VerifiedChapter, VerifiedPage
from scribeforge.domain.flow import CHAPTER_LAYOUT
from scribeforge.domain.ocr import BoundingBox, OCRLine, PageDirection, PageOCRResult
from scribeforge.domain.structure import NumberingScheme, PageLabel, PageRole
from scribeforge.pipeline.structure import build_book_structure, infer_visual_chapters
from scribeforge.storage.sqlite import SQLiteStore

_MODIFIED = datetime(2026, 12, 26, 6, 0, 0, tzinfo=timezone.utc)


def _line(text: str, x: float, y: float, w: float, h: float) -> OCRLine:
    return OCRLine(
        text=text,
        box=BoundingBox(x=x, y=y, width=w, height=h),
        confidence=0.98,
    )


def _body_page(page_index: int, lines: list[OCRLine]) -> PageOCRResult:
    return PageOCRResult(
        page_index=page_index,
        engine="paddleocr",
        engine_version="1.0",
        lines=tuple(lines),
        blocks=(),
    )


def _prose_lines(start_y: float = 0.28, count: int = 5, prefix: str = "正文段落") -> list[OCRLine]:
    return [
        _line(
            f"{prefix}第{i + 1}行文字内容较长用于代表标准正文行宽与行高。",
            x=0.12,
            y=start_y + i * 0.045,
            w=0.76,
            h=0.024,
        )
        for i in range(count)
    ]


def test_infer_visual_chapters_detects_centered_enlarged_literary_titles() -> None:
    results = {
        0: _body_page(0, [_line("初雪", 0.42, 0.16, 0.16, 0.038), *_prose_lines(0.28)]),
        1: _body_page(1, _prose_lines(0.16, count=6)),
        2: _body_page(2, [_line("归途", 0.42, 0.16, 0.16, 0.038), *_prose_lines(0.28)]),
        3: _body_page(3, _prose_lines(0.16, count=6)),
        4: _body_page(4, [_line("长夜", 0.42, 0.16, 0.16, 0.038), *_prose_lines(0.28)]),
        5: _body_page(5, _prose_lines(0.16, count=6)),
    }
    roles = {i: PageRole.BODY for i in results}
    labels = {i: PageLabel(str(i + 1), NumberingScheme.ARABIC, i + 1) for i in results}

    chapters = infer_visual_chapters(results, roles, labels)
    assert [(c.title, c.start_page_index, c.level, c.source) for c in chapters] == [
        ("初雪", 0, 1, "heading"),
        ("归途", 2, 1, "heading"),
        ("长夜", 4, 1, "heading"),
    ]


def test_infer_visual_chapters_clusters_two_tier_part_and_poem_levels() -> None:
    results = {
        0: _body_page(0, [_line("上卷", 0.40, 0.20, 0.20, 0.046), *_prose_lines(0.36)]),
        1: _body_page(1, [_line("雨巷", 0.43, 0.16, 0.14, 0.033), *_prose_lines(0.28)]),
        2: _body_page(2, _prose_lines(0.16, count=6)),
        3: _body_page(3, [_line("秋夜", 0.43, 0.16, 0.14, 0.033), *_prose_lines(0.28)]),
        4: _body_page(4, _prose_lines(0.16, count=6)),
        5: _body_page(5, [_line("下卷", 0.40, 0.20, 0.20, 0.046), *_prose_lines(0.36)]),
        6: _body_page(6, [_line("海风", 0.43, 0.16, 0.14, 0.033), *_prose_lines(0.28)]),
    }
    roles = {i: PageRole.BODY for i in results}
    labels = {i: PageLabel(str(i + 1), NumberingScheme.ARABIC, i + 1) for i in results}

    chapters = infer_visual_chapters(results, roles, labels)
    assert [(c.title, c.level) for c in chapters] == [
        ("上卷", 1),
        ("雨巷", 2),
        ("秋夜", 2),
        ("下卷", 1),
        ("海风", 2),
    ]


def test_infer_visual_chapters_rejects_headers_dialogue_scene_breaks_and_centered_poems() -> None:
    results = {
        0: _body_page(
            0,
            [
                _line("现代诗选", 0.40, 0.12, 0.20, 0.034),
                _line("“你终于来了。”", 0.38, 0.22, 0.24, 0.034),
                *_prose_lines(0.34),
            ],
        ),
        1: _body_page(
            1,
            [
                _line("现代诗选", 0.40, 0.12, 0.20, 0.034),
                _line("* * *", 0.44, 0.22, 0.12, 0.034),
                *_prose_lines(0.34),
            ],
        ),
        2: _body_page(
            2,
            [
                _line("现代诗选", 0.40, 0.12, 0.20, 0.034),
                _line("轻轻的我走了", 0.38, 0.22, 0.24, 0.025),
                _line("正如我轻轻的来", 0.38, 0.28, 0.24, 0.025),
                _line("我轻轻的招手", 0.38, 0.34, 0.24, 0.025),
                _line("作别西天的云彩", 0.38, 0.40, 0.24, 0.025),
            ],
        ),
        3: _body_page(3, _prose_lines(0.16, count=6)),
    }
    roles = {i: PageRole.BODY for i in results}
    labels = {i: PageLabel(str(i + 1), NumberingScheme.ARABIC, i + 1) for i in results}

    chapters = infer_visual_chapters(results, roles, labels)
    assert chapters == ()


def test_build_book_structure_uses_visual_clustering_and_exports_all_formats(
    tmp_path: Path,
) -> None:
    store = SQLiteStore(tmp_path / "visual_novel.scribeforge")
    store.initialize()
    project_id = store.create_project("Visual Novel", "visual.pdf", "hash")
    pages_ocr = {
        0: _body_page(0, [_line("序幕", 0.42, 0.16, 0.16, 0.038), *_prose_lines(0.28)]),
        1: _body_page(1, _prose_lines(0.16, count=5)),
        2: _body_page(2, [_line("远行", 0.42, 0.16, 0.16, 0.038), *_prose_lines(0.28)]),
        3: _body_page(3, _prose_lines(0.16, count=5)),
    }
    for pi, result in pages_ocr.items():
        store.add_page(project_id, pi, f"page_{pi}.png", 100, 150)
        store.record_ocr(project_id, result)

    structure = build_book_structure(
        store,
        project_id,
        engine="paddleocr",
        measure_ink_ratio=False,
    )

    assert [c.title for c in structure.chapters] == ["序幕", "远行"]

    verified_pages = tuple(
        VerifiedPage(
            page_index=pi,
            direction=PageDirection.HORIZONTAL_LR,
            lines=tuple(ln.text for ln in pages_ocr[pi].lines),
            line_boxes=tuple(ln.box for ln in pages_ocr[pi].lines),
        )
        for pi in sorted(pages_ocr)
    )
    verified_chapters = tuple(
        VerifiedChapter(
            title=c.title,
            page_index=c.start_page_index,
            level=c.level,
            printed_page=c.printed_page,
        )
        for c in structure.chapters
    )
    book = VerifiedBook(
        title="Visual Novel",
        pages=verified_pages,
        chapters=verified_chapters,
    )

    epub_bytes = build_epub(
        book,
        identifier="urn:uuid:visual-toc-test",
        language="zh",
        modified=_MODIFIED,
        layout=CHAPTER_LAYOUT,
    )
    check_epub(epub_bytes, book)

    mobi_bytes = build_mobi(
        book,
        identifier="urn:uuid:visual-toc-test",
        language="zh",
        modified=_MODIFIED,
        layout=CHAPTER_LAYOUT,
    )
    check_mobi(mobi_bytes, book, layout=CHAPTER_LAYOUT)

    docx_bytes = build_docx(
        book,
        identifier="urn:uuid:visual-toc-test",
        language="zh",
        modified=_MODIFIED,
        layout=CHAPTER_LAYOUT,
    )
    check_docx(docx_bytes, book, layout=CHAPTER_LAYOUT)

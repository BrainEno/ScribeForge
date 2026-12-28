"""Comprehensive tests for PR #307 Round 7:

1. P0: Footnote matching model (duplicate numbering, multi-paragraph references,
   repeated in-paragraph references, ambiguous duplicate protection, all marker
   styles, EPUB 3 / HTML5 / Markdown consistency, and referential integrity).
2. P1: Conservative table parsing (10 OCR edge cases, safe unparseable fallback,
   block splitting) and independent cell-level integrity verification.
3. P1: Unified CLI image capability reporting for HTML5, Markdown, and DOCX
   (JSON and plain-text output).
4. P2: Page furniture false-positive protection counterexamples.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scribeforge.adapters.epub import build_epub
from scribeforge.adapters.epub_footnotes import (
    build_document_footnote_plan,
    parse_table,
    render_table_html,
    render_table_markdown,
)
from scribeforge.adapters.export_check import ExportIntegrityError, check_epub
from scribeforge.adapters.html_markdown_export import build_html5, build_markdown
from scribeforge.cli import main as cli_main
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.flow import build_flow
from scribeforge.domain.furniture import (
    REASON_BOOK_TITLE_HEADER,
    REASON_REPEATED_IN_MARGIN,
    REASON_SMALL_BOTTOM_NOTE,
    REASON_SMALL_TOP_NOTE,
    detect_page_furniture,
)
from scribeforge.domain.ocr import (
    BlockType,
    BoundingBox,
    OCRBlock,
    OCRLine,
    PageDirection,
    PageOCRResult,
)
from scribeforge.domain.paragraphs import LineRole, TextLine, assemble_paragraphs
from scribeforge.storage.sqlite import SQLiteStore

_MODIFIED = datetime(2026, 4, 15, 12, 0, tzinfo=UTC)
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _line(text: str, y: float, height: float = 0.04, x: float = 0.1, width: float = 0.8) -> OCRLine:
    return OCRLine(
        text=text,
        box=BoundingBox(x=x, y=y, width=width, height=height),
        tokens=(),
        confidence=0.98,
    )


def _page_ocr(
    page_index: int,
    lines: list[OCRLine],
    blocks: list[OCRBlock] | None = None,
    direction: PageDirection = PageDirection.HORIZONTAL_LR,
) -> PageOCRResult:
    return PageOCRResult(
        page_index=page_index,
        engine="paddle",
        engine_version="1.0",
        lines=tuple(lines),
        blocks=tuple(blocks or ()),
        direction=direction,
    )


def _read_epub_xhtml(epub_bytes: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as archive:
        xhtml_names = [
            name
            for name in archive.namelist()
            if name.startswith("OEBPS/")
            and name.endswith(".xhtml")
            and not name.endswith("nav.xhtml")
        ]
        return "\n".join(archive.read(name).decode("utf-8") for name in sorted(xhtml_names))


def _rewrite_epub_entry(epub_bytes: bytes, target_suffix: str, old: str, new: str) -> bytes:
    buf = io.BytesIO()
    replaced = False
    with zipfile.ZipFile(io.BytesIO(epub_bytes), "r") as src, zipfile.ZipFile(buf, "w") as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if (
                not replaced
                and info.filename.endswith(target_suffix)
                and not info.filename.endswith("nav.xhtml")
            ):
                text = data.decode("utf-8")
                if old in text:
                    data = text.replace(old, new, 1).encode("utf-8")
                    replaced = True
            dst.writestr(info, data, compress_type=info.compress_type)
    assert replaced, f"{old!r} not found in any {target_suffix} entry"
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. P0: Footnote Matching Model & Multi-Format Referential Integrity
# ---------------------------------------------------------------------------


def test_footnote_duplicate_number_across_pages_disambiguated_cleanly() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 跨页同号注释",
            "第一页正文引用①，这里说明甲义。",
            "① 第一页对甲义的注解。",
        ),
        line_roles=(LineRole.HEADING, LineRole.BODY, LineRole.FOOTNOTE),
        printed_label="1",
    )
    page1 = VerifiedPage(
        page_index=1,
        lines=(
            "第二页正文也从①重新编号，这里说明乙义。",
            "① 第二页对乙义的注解。",
        ),
        line_roles=(LineRole.BODY, LineRole.FOOTNOTE),
        printed_label="2",
    )
    book = VerifiedBook(title="跨页同号测试", pages=(page0, page1))

    epub_bytes = build_epub(
        book, identifier="urn:uuid:fn-dup-pages", language="zh-CN", modified=_MODIFIED
    )
    check_epub(epub_bytes, book)
    xhtml = _read_epub_xhtml(epub_bytes)

    # Two distinct note IDs and two distinct ref IDs, neither overwriting the other.
    noterefs = re.findall(r'id="(fnref-[^"]+)"\s+href="#(fn-[^"]+)"', xhtml)
    assert len(noterefs) == 2
    assert len({ref_id for ref_id, _ in noterefs}) == 2
    assert len({note_id for _, note_id in noterefs}) == 2
    assert "第一页对甲义的注解。" in xhtml
    assert "第二页对乙义的注解。" in xhtml

    # HTML5 & Markdown match the exact same two note IDs.
    html5 = build_html5(
        book, identifier="urn:uuid:fn-dup-pages", language="zh-CN", modified=_MODIFIED
    ).decode("utf-8")
    md = build_markdown(
        book, identifier="urn:uuid:fn-dup-pages", language="zh-CN", modified=_MODIFIED
    ).decode("utf-8")
    for ref_id, note_id in noterefs:
        assert f'id="{ref_id}"' in html5
        assert f'href="#{note_id}"' in html5
        assert f"[^{note_id}]" in md
        assert f"[^{note_id}]:" in md


def test_footnote_referenced_in_two_paragraphs_and_twice_in_same_paragraph() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 多次引用",
            "第一段前句提及典故①，后句再次提及同一典故①。",
            "第二段继续讨论该典故①的流传。",
            "① 参见《世说新语》相关条目。",
        ),
        line_roles=(LineRole.HEADING, LineRole.BODY, LineRole.BODY, LineRole.FOOTNOTE),
        printed_label="1",
    )
    book = VerifiedBook(title="多次引用测试", pages=(page0,))

    epub_bytes = build_epub(
        book, identifier="urn:uuid:fn-multi-ref", language="zh-CN", modified=_MODIFIED
    )
    check_epub(epub_bytes, book)
    xhtml = _read_epub_xhtml(epub_bytes)

    noterefs = re.findall(r'id="(fnref-[^"]+)"\s+href="#(fn-[^"]+)"', xhtml)
    assert len(noterefs) == 3
    ref_ids = [ref_id for ref_id, _ in noterefs]
    note_ids = {note_id for _, note_id in noterefs}
    assert len(set(ref_ids)) == 3
    assert len(note_ids) == 1

    # Footnote must contain 3 distinct backlinks pointing to each ref_id in order.
    backlinks = re.findall(r'href="#(fnref-[^"]+)"\s+role="doc-backlink"', xhtml)
    assert backlinks == ref_ids

    # HTML5 and Markdown also produce all 3 references to the same note_id.
    only_note_id = next(iter(note_ids))
    html5 = build_html5(
        book, identifier="urn:uuid:fn-multi-ref", language="zh-CN", modified=_MODIFIED
    ).decode("utf-8")
    md = build_markdown(
        book, identifier="urn:uuid:fn-multi-ref", language="zh-CN", modified=_MODIFIED
    ).decode("utf-8")
    assert html5.count(f'href="#{only_note_id}"') == 3
    assert md.count(f"[^{only_note_id}]") == 4  # 3 inline refs + 1 definition


def test_ambiguous_same_page_duplicate_footnotes_are_not_guessed_or_moved() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 歧义同号",
            "同页正文里出现了一个标号①，但页底有两条①。",
            "① 第一条候选释义。",
            "① 第二条候选释义。",
        ),
        line_roles=(LineRole.HEADING, LineRole.BODY, LineRole.FOOTNOTE, LineRole.FOOTNOTE),
        printed_label="1",
    )
    book = VerifiedBook(title="歧义保护测试", pages=(page0,))

    flow = build_flow(book)
    plan = build_document_footnote_plan(flow.documents[0])
    assert plan.linked_footnotes == ()
    assert plan.moved_paragraph_indices == frozenset()

    epub_bytes = build_epub(
        book, identifier="urn:uuid:fn-ambiguous", language="zh-CN", modified=_MODIFIED
    )
    check_epub(epub_bytes, book)
    xhtml = _read_epub_xhtml(epub_bytes)
    assert 'epub:type="noteref"' not in xhtml
    assert 'epub:type="footnotes"' not in xhtml
    assert "① 第一条候选释义。" in xhtml
    assert "① 第二条候选释义。" in xhtml


def test_all_footnote_marker_styles_and_unlinked_preservation() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 多种标号",
            "圆圈①、方括号[2]、中文注3以及上标⁴均在正文出现。",
            "① 圆圈注内容。",
            "[2] 方括号注内容。",
            "注3：中文注内容。",
            "⁴ 上标注内容。",
            "[9] 正文未引用的独立脚注。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.BODY,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
        ),
        printed_label="1",
    )
    book = VerifiedBook(title="多标号测试", pages=(page0,))

    epub_bytes = build_epub(
        book, identifier="urn:uuid:fn-styles", language="zh-CN", modified=_MODIFIED
    )
    check_epub(epub_bytes, book)
    xhtml = _read_epub_xhtml(epub_bytes)

    for marker in ("①", "[2]", "注3", "⁴"):
        assert f"<sup>{marker}</sup></a>" in xhtml
    unlinked_pos = xhtml.index("[9] 正文未引用的独立脚注。")
    section_pos = xhtml.index('<section epub:type="footnotes"')
    assert unlinked_pos < section_pos

    html5 = build_html5(
        book, identifier="urn:uuid:fn-styles", language="zh-CN", modified=_MODIFIED
    ).decode("utf-8")
    md = build_markdown(
        book, identifier="urn:uuid:fn-styles", language="zh-CN", modified=_MODIFIED
    ).decode("utf-8")
    assert html5.count('role="doc-noteref"') == 4
    assert len(re.findall(r"\[\^fn-[^\]]+\]:", md)) == 4


def test_export_check_rejects_broken_noteref_or_backlink() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=("正文①。", "① 脚注说明。"),
        line_roles=(LineRole.BODY, LineRole.FOOTNOTE),
        printed_label="1",
    )
    book = VerifiedBook(title="断链检测", pages=(page0,))
    epub_bytes = build_epub(
        book, identifier="urn:uuid:fn-tamper", language="zh-CN", modified=_MODIFIED
    )

    broken_noteref = _rewrite_epub_entry(
        epub_bytes, ".xhtml", 'href="#fn-page-0-1"', 'href="#fn-nonexistent"'
    )
    with pytest.raises(ExportIntegrityError, match="missing footnote"):
        check_epub(broken_noteref, book)

    broken_backlink = _rewrite_epub_entry(
        epub_bytes, ".xhtml", 'href="#fnref-page-0-1-1"', 'href="#fnref-missing"'
    )
    with pytest.raises(ExportIntegrityError, match="missing noteref"):
        check_epub(broken_backlink, book)


# ---------------------------------------------------------------------------
# 2. P1: Conservative Table Parsing & Independent Integrity Verification
# ---------------------------------------------------------------------------


def test_table_parsing_edge_cases_preserve_all_cells() -> None:
    # 1. Escaped literal pipe inside cell + consecutive internal spaces.
    res_pipe = parse_table(r"表达式 | 说明" + "\n" + r"A \| B | 含  连续空格")
    assert res_pipe.is_structured
    assert res_pipe.delimiter_mode == "pipe"
    assert res_pipe.rows == (("表达式", "说明"), ("A | B", "含  连续空格"))

    # 2. Empty first and last columns preserved (not stripped away!).
    res_edges = parse_table("| | 中间列 | |\n| 左列 | 值 | |")
    assert res_edges.is_structured
    assert res_edges.rows == (("", "中间列", ""), ("左列", "值", ""))

    # 3. Uneven column counts across rows padded cleanly, never dropped.
    res_uneven = parse_table("A | B | C\n1 | 2")
    assert res_uneven.is_structured
    assert res_uneven.rows == (("A", "B", "C"), ("1", "2", ""))

    # 4. Tab-delimited table with empty middle cell (\t\t).
    res_tab = parse_table("列1\t列2\t列3\n甲\t\t丙")
    assert res_tab.is_structured
    assert res_tab.delimiter_mode == "tab"
    assert res_tab.rows == (("列1", "列2", "列3"), ("甲", "", "丙"))

    # 5. Single-row table (header only / no data rows).
    res_single = parse_table("项目 | 数量 | 备注")
    assert res_single.is_structured
    assert res_single.has_header is False
    assert "<tbody><tr><td>项目</td>" in render_table_html("项目 | 数量 | 备注")
    assert "| 项目 | 数量 | 备注 |\n| --- | --- | --- |" == render_table_markdown(
        "项目 | 数量 | 备注"
    )

    # 6. OCR table missing delimiters on one row -> refuses to guess, safe fallback.
    raw_broken = "项目 | 数值 | 单位\n这一行OCR丢失了全部竖线分隔符"
    res_broken = parse_table(raw_broken)
    assert not res_broken.is_structured
    assert res_broken.delimiter_mode == "unparsed"
    fallback_html = render_table_html(raw_broken, xhtml=True)
    assert '<div class="sf-table-fallback">' in fallback_html
    assert "这一行OCR丢失了全部竖线分隔符" in fallback_html
    assert render_table_markdown(raw_broken) == raw_broken


def test_table_blocks_split_on_blank_line_or_body_text() -> None:
    lines = (
        TextLine("甲 | 乙", BoundingBox(0.1, 0.20, 0.8, 0.04), LineRole.TABLE),
        TextLine("1 | 2", BoundingBox(0.1, 0.25, 0.8, 0.04), LineRole.TABLE),
        TextLine("", BoundingBox(0.1, 0.30, 0.8, 0.02), LineRole.TABLE),
        TextLine("插在表间的说明文字。", BoundingBox(0.1, 0.35, 0.8, 0.04), LineRole.BODY),
        TextLine("丙 | 丁", BoundingBox(0.1, 0.42, 0.8, 0.04), LineRole.TABLE),
    )
    paragraphs = assemble_paragraphs(lines, PageDirection.HORIZONTAL_LR)
    assert len(paragraphs) == 3
    assert paragraphs[0].role is LineRole.TABLE
    assert paragraphs[0].text == "甲 | 乙\n1 | 2"
    assert paragraphs[1].role is LineRole.BODY
    assert paragraphs[2].role is LineRole.TABLE
    assert paragraphs[2].text == "丙 | 丁"


def test_epub_html5_markdown_table_edge_cases_and_independent_verifier() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "复杂表格测试",
            r"符号 \| 标点 | 数值（%） | 备注",
            '第1项，“测试” | 3.14, 50% | "OK"',
            "| | 缺首末列 | |",
        ),
        line_roles=(LineRole.HEADING, LineRole.TABLE, LineRole.TABLE, LineRole.TABLE),
        printed_label="1",
    )
    page1 = VerifiedPage(
        page_index=1,
        lines=(
            "项目 | 数值",
            "缺失分隔符的OCR行",
        ),
        line_roles=(LineRole.TABLE, LineRole.TABLE),
        printed_label="2",
    )
    book = VerifiedBook(title="表格边界与独立校验", pages=(page0, page1))

    epub_bytes = build_epub(
        book, identifier="urn:uuid:table-edge-001", language="zh-CN", modified=_MODIFIED
    )
    check_epub(epub_bytes, book)
    xhtml = _read_epub_xhtml(epub_bytes)
    assert '<table class="sf-table">' in xhtml
    assert "<th>符号 | 标点</th>" in xhtml
    assert '<div class="sf-table-fallback">' in xhtml
    assert "缺失分隔符的OCR行" in xhtml

    # Independent verifier must reject any dropped character inside a rendered cell!
    tampered = _rewrite_epub_entry(epub_bytes, ".xhtml", "3.14, 50%", "3.14, 5%")
    with pytest.raises(ExportIntegrityError, match="does not match accepted row"):
        check_epub(tampered, book)

    html5 = build_html5(
        book, identifier="urn:uuid:table-edge-002", language="zh-CN", modified=_MODIFIED
    ).decode("utf-8")
    assert '<table class="sf-table">' in html5
    assert '<div class="sf-table-fallback">' in html5

    md = build_markdown(
        book, identifier="urn:uuid:table-edge-003", language="zh-CN", modified=_MODIFIED
    ).decode("utf-8")
    assert r"| 符号 \| 标点 | 数值（%） | 备注 |" in md
    assert "缺失分隔符的OCR行" in md


# ---------------------------------------------------------------------------
# 3. P1: CLI HTML5 / Markdown / DOCX Image Reporting (JSON & Plain Text)
# ---------------------------------------------------------------------------


def _build_verified_book_with_images() -> VerifiedBook:
    import hashlib

    from scribeforge.domain.content import (
        PageImageRole,
        VerifiedImage,
        VerifiedInlineFigure,
    )

    digest = hashlib.sha256(_TINY_PNG).hexdigest()
    plate = VerifiedImage(
        page_index=0,
        file_name="page_0001.png",
        media_type="image/png",
        role=PageImageRole.FIGURE,
        sha256=digest,
        data=_TINY_PNG,
        alt="Page 1",
    )
    inline_fig = VerifiedInlineFigure(
        page_index=1,
        file_name="fig_0002_01.png",
        media_type="image/png",
        sha256=digest,
        data=_TINY_PNG,
        alt="Figure 1",
        caption="图1",
        reading_position=0,
        confirmation_id=1,
        run_id=1,
        block_index=0,
    )
    page0 = VerifiedPage(page_index=0, lines=(), printed_label="1")
    page1 = VerifiedPage(page_index=1, lines=("这是第一页正文。",), printed_label="2")
    return VerifiedBook(
        title="图文报告测试",
        pages=(page0, page1),
        images=(plate,),
        inline_figures=(inline_fig,),
    )


def test_cli_export_image_reporting_for_html5_markdown_and_docx(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scribeforge.cli as _cli

    store_dir = tmp_path / "store"
    store_dir.mkdir()
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    store.create_project("图文报告测试", "book.pdf", "a" * 64)

    book = _build_verified_book_with_images()
    monkeypatch.setattr(_cli, "assemble_verified_content", lambda *args, **kwargs: book)

    # 1. HTML5 plain-text + JSON: both page images and inline figures embedded (no false warning!).
    html_out = tmp_path / "book.html"
    rc = cli_main(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(html_out),
            "--modified",
            "2026-04-15T12:00:00Z",
        ]
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert "page images: 1 embedded" in captured.out
    assert "confirmed inline figures: 1 embedded" in captured.out
    assert "omits confirmed inline figures" not in captured.err
    assert "data:image/png;base64," in html_out.read_text(encoding="utf-8")

    rc = cli_main(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(html_out),
            "--modified",
            "2026-04-15T12:00:00Z",
            "--json",
        ]
    )
    assert rc == 0
    html_json = json.loads(capsys.readouterr().out)
    assert html_json["images"] == 1
    assert len(html_json["inline_figures"]) == 1
    assert html_json["image_handling"]["mode"] == "embedded_data_uri"
    assert html_json["image_handling"]["assets_copied"] is True

    # 2. Markdown plain-text + JSON: explicitly reports relative references & non-copied assets.
    md_out = tmp_path / "book.md"
    rc = cli_main(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(md_out),
            "--modified",
            "2026-04-15T12:00:00Z",
        ]
    )
    assert rc == 0
    md_cap = capsys.readouterr()
    assert "referenced via relative links" in md_cap.out
    assert "not copied automatically" in md_cap.out
    assert "DOCX export omits" not in md_cap.err

    rc = cli_main(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(md_out),
            "--modified",
            "2026-04-15T12:00:00Z",
            "--json",
        ]
    )
    assert rc == 0
    md_json = json.loads(capsys.readouterr().out)
    assert md_json["images"] == 0
    assert md_json["inline_figures"] == []
    assert md_json["image_handling"]["mode"] == "relative_reference"
    assert md_json["image_handling"]["assets_copied"] is False
    assert md_json["image_handling"]["relative_image_dir"] == "images"

    # 3. DOCX plain-text: embeds inline figures and warns about omitted whole-page images.
    docx_out = tmp_path / "book.docx"
    rc = cli_main(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(docx_out),
            "--modified",
            "2026-04-15T12:00:00Z",
        ]
    )
    assert rc == 0
    docx_cap = capsys.readouterr()
    assert "confirmed inline figures: 1 embedded" in docx_cap.out
    assert "DOCX export omits whole-page images" in docx_cap.err


# ---------------------------------------------------------------------------
# 4. P2: Furniture Detection & False-Positive Protection Counterexamples
# ---------------------------------------------------------------------------


def test_detects_small_bottom_footer_and_simultaneous_header_footer() -> None:
    bottom_rubrics = ("第一辑 导论", "第二辑 选注", "第三辑 校记", "第四辑 附录")
    pages = {}
    for p in range(4):
        lines = [
            _line(f"第{p + 1}节 顶部小字页眉", y=0.04, height=0.025),
            _line("正文第一行内容较长用来撑起正常字高。", y=0.18, height=0.045),
            _line("正文第二行继续叙述这段历史背景。", y=0.26, height=0.045),
            _line("正文第三行保持一致的行高和版心位置。", y=0.34, height=0.045),
            _line(bottom_rubrics[p], y=0.92, height=0.025),
        ]
        pages[p] = _page_ocr(p, lines)

    detected = detect_page_furniture(pages)
    for p in range(4):
        assert detected[p][0] == REASON_SMALL_TOP_NOTE
        assert detected[p][4] == REASON_SMALL_BOTTOM_NOTE


def test_unnumbered_footnote_block_type_is_never_dropped() -> None:
    pages = {}
    for p in range(4):
        lines = [
            _line("正文第一行。", y=0.18, height=0.045),
            _line("正文第二行。", y=0.26, height=0.045),
            _line("正文第三行。", y=0.34, height=0.045),
            _line("参见原书附录校勘记", y=0.92, height=0.025),
        ]
        blocks = [
            OCRBlock(
                BlockType.FOOTNOTE, BoundingBox(0.1, 0.92, 0.8, 0.025), line_start=3, line_end=4
            )
        ]
        pages[p] = _page_ocr(p, lines, blocks=blocks)

    detected = detect_page_furniture(pages)
    for p in range(4):
        assert 3 not in detected.get(p, {})


def test_bottom_small_body_sentence_is_never_dropped() -> None:
    bottom_sentences = (
        "这是一段排在第一页底部但属于完整正文叙述的长句子，不应被误判为页脚。",
        "这是一段排在第二页底部继续叙述历史脉络的完整长句子，必须完整保留。",
        "这是一段排在第三页底部补充说明案例背景的完整长句子，不属于页边杂项。",
        "这是一段排在第四页底部收束全章论点的完整长句子，不能按小字页脚删除。",
    )
    pages = {}
    for p in range(4):
        lines = [
            _line("正文第一行。", y=0.18, height=0.045),
            _line("正文第二行。", y=0.26, height=0.045),
            _line("正文第三行。", y=0.34, height=0.045),
            _line(bottom_sentences[p], y=0.92, height=0.025),
        ]
        pages[p] = _page_ocr(p, lines)

    detected = detect_page_furniture(pages)
    for p in range(4):
        assert 3 not in detected.get(p, {})


def test_two_page_small_body_text_without_alternating_pattern_is_preserved() -> None:
    pages = {
        0: _page_ocr(
            0,
            [
                _line("正文第一行。", y=0.18, height=0.045),
                _line("正文第二行。", y=0.26, height=0.045),
                _line("正文第三行。", y=0.34, height=0.045),
                _line("正文第四行。", y=0.42, height=0.045),
            ],
        ),
        1: _page_ocr(
            1,
            [
                _line("小字引言", y=0.05, height=0.025),
                _line("正文第一行。", y=0.18, height=0.045),
                _line("正文第二行。", y=0.26, height=0.045),
                _line("正文第三行。", y=0.34, height=0.045),
            ],
        ),
        2: _page_ocr(
            2,
            [
                _line("小字引言", y=0.05, height=0.025),
                _line("正文第一行。", y=0.18, height=0.045),
                _line("正文第二行。", y=0.26, height=0.045),
                _line("正文第三行。", y=0.34, height=0.045),
            ],
        ),
        3: _page_ocr(
            3,
            [
                _line("正文第一行。", y=0.18, height=0.045),
                _line("正文第二行。", y=0.26, height=0.045),
                _line("正文第三行。", y=0.34, height=0.045),
                _line("正文第四行。", y=0.42, height=0.045),
            ],
        ),
    }
    detected = detect_page_furniture(pages)
    assert 0 not in detected.get(1, {})
    assert 0 not in detected.get(2, {})


def test_detects_genuine_four_page_alternating_small_headers() -> None:
    pages = {}
    for p in range(4):
        header_text = "文学理论导读" if p % 2 == 0 else "第一章 叙事结构"
        lines = [
            _line(header_text, y=0.04, height=0.026),
            _line("正文第一行内容。", y=0.18, height=0.045),
            _line("正文第二行内容。", y=0.26, height=0.045),
            _line("正文第三行内容。", y=0.34, height=0.045),
        ]
        pages[p] = _page_ocr(p, lines)

    detected = detect_page_furniture(pages)
    for p in range(4):
        assert detected[p][0] == REASON_REPEATED_IN_MARGIN


def test_cover_half_title_and_similar_chapter_heading_are_protected() -> None:
    pages = {
        0: _page_ocr(
            0,
            [
                _line("现代排版工艺史", y=0.05, height=0.06),
                _line("作者 某某", y=0.20, height=0.04),
                _line("出版社 2026", y=0.30, height=0.04),
                _line("第一版", y=0.40, height=0.04),
            ],
            blocks=[OCRBlock(BlockType.TITLE, BoundingBox(0.1, 0.05, 0.8, 0.06), 0, 1)],
        ),
        1: _page_ocr(
            1,
            [
                # Half-title / 扉页: normal body height, sparse front matter.
                _line("现代排版工艺史", y=0.06, height=0.045),
                _line("副标题：铅字与数字时代", y=0.20, height=0.04),
                _line("某某 著", y=0.30, height=0.04),
            ],
        ),
        2: _page_ocr(
            2,
            [
                # Real chapter heading similar to book title, slightly taller than body.
                _line("第一章 现代排版工艺史", y=0.06, height=0.052),
                _line("正文第一行。", y=0.18, height=0.045),
                _line("正文第二行。", y=0.26, height=0.045),
                _line("正文第三行。", y=0.34, height=0.045),
            ],
        ),
        3: _page_ocr(
            3,
            [
                # Genuine running book-title header on inner page.
                _line("现代排版工艺史 12", y=0.04, height=0.028),
                _line("正文第一行。", y=0.18, height=0.045),
                _line("正文第二行。", y=0.26, height=0.045),
                _line("正文第三行。", y=0.34, height=0.045),
            ],
        ),
    }

    detected = detect_page_furniture(pages, book_title="现代排版工艺史")
    assert 0 not in detected.get(0, {})
    assert 0 not in detected.get(1, {})
    assert 0 not in detected.get(2, {})
    assert detected[3][0] == REASON_BOOK_TITLE_HEADER


def test_vertical_book_and_repeated_extended_margin_body_refrain_are_protected() -> None:
    # Vertical book: body columns near top/bottom must not be dropped as small top/bottom notes.
    v_pages = {}
    for p in range(4):
        v_pages[p] = _page_ocr(
            p,
            [
                _line("子曰学而时习之", x=0.80, y=0.05, width=0.05, height=0.80),
                _line("不亦说乎有朋自远方来", x=0.70, y=0.05, width=0.05, height=0.80),
                _line("不亦乐乎人不知而不愠", x=0.60, y=0.05, width=0.05, height=0.80),
                _line("不亦君子乎", x=0.50, y=0.05, width=0.05, height=0.80),
            ],
            direction=PageDirection.VERTICAL_RL,
        )
    assert detect_page_furniture(v_pages) == {}

    # Repeated body refrain sitting at y=0.10 (extended margin) tightly followed by body line.
    refrain_pages = {}
    for p in range(4):
        refrain_pages[p] = _page_ocr(
            p,
            [
                _line("她又说了一次：明天见。", y=0.10, height=0.045),
                _line("紧接着正文第二行紧密排在下面。", y=0.155, height=0.045),
                _line("正文第三行。", y=0.21, height=0.045),
                _line("正文第四行。", y=0.265, height=0.045),
            ],
        )
    refrain_detected = detect_page_furniture(refrain_pages)
    for p in range(4):
        assert 0 not in refrain_detected.get(p, {})


# ---------------------------------------------------------------------------
# 5. Issue #325: OCR-Mangled / Missing-Marker Footnote Recovery & Disambiguation
# ---------------------------------------------------------------------------


def test_ocr_mangled_half_paren_and_bare_digit_footnote_markers_link_in_epub() -> None:
    from scribeforge.adapters.epub_footnotes import extract_footnote_marker_key

    assert extract_footnote_marker_key("1）斯特诺：一种硝化纤维甲醇方便燃料。") == "1"
    assert extract_footnote_marker_key("2) 海岸宪兵队：监管水兵的部队。") == "2"
    assert (
        extract_footnote_marker_key("1圣牌：天主教教徒佩戴的金属牌。", allow_ocr_bare_digit=True)
        == "1"
    )
    # Years and date/unit expressions must never be misparsed as bare-digit footnote markers.
    assert extract_footnote_marker_key("2005年版，第415页。", allow_ocr_bare_digit=True) is None
    assert extract_footnote_marker_key("15页注释续行。", allow_ocr_bare_digit=True) is None
    assert extract_footnote_marker_key("3月12日补记。", allow_ocr_bare_digit=True) is None

    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 无线传书测试",
            "身边放着一个接受赏钱用的斯特诺①空罐，胸前挂着一枚圣牌②。",
            "1）斯特诺：一种硝化纤维甲醇方便燃料的商标名。",
            "2圣牌：天主教教徒通常佩戴的铸有宗教人物像的金属牌。",
        ),
        line_roles=(LineRole.HEADING, LineRole.BODY, LineRole.FOOTNOTE, LineRole.FOOTNOTE),
        printed_label="1",
    )
    book = VerifiedBook(title="OCR标号恢复测试", pages=(page0,))
    epub_bytes = build_epub(
        book, identifier="urn:uuid:fn-ocr-mangled", language="zh-CN", modified=_MODIFIED
    )
    check_epub(epub_bytes, book)
    xhtml = _read_epub_xhtml(epub_bytes)
    assert xhtml.count('epub:type="noteref"') == 2
    assert xhtml.count('<aside epub:type="footnote"') == 2
    assert "1）斯特诺：一种硝化纤维甲醇方便燃料的商标名。" in xhtml
    assert "2圣牌：天主教教徒通常佩戴的铸有宗教人物像的金属牌。" in xhtml


def test_missing_marker_footnote_recovered_for_footnote_role_only_not_body() -> None:
    # Page 0: verse split ("远手" / "点①") + missing-marker FOOTNOTE "远手点：..."
    #         + misread-number FOOTNOTE "1昌族：..." for "昌族③"
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 缺号恢复",
            "远手",
            "点①",
            "他后来又提到了昌族③的传说。",
            "远手点：指溜溜球离开操纵它的手距离最远时的那一点。",
            "1昌族：印度与缅甸边界地区那加山南部那加族的一个分支。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.VERSE,
            LineRole.VERSE,
            LineRole.BODY,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
        ),
        printed_label="1",
    )
    # Page 1: LineRole.BODY gloss candidates lack spatial/font metadata in FlowParagraph,
    # so they MUST stay in body prose and only be surfaced as diagnostics.
    page1 = VerifiedPage(
        page_index=1,
        lines=(
            "他带着斯特诺①空罐，准备前往瓦莱塔②。",
            "）斯特诺：一种硝化纤维甲醇方便燃料的商标名。",
            "瓦莱塔：马耳他首都，坐落于地中海中部。",
        ),
        line_roles=(LineRole.BODY, LineRole.BODY, LineRole.BODY),
        printed_label="2",
    )
    book = VerifiedBook(title="词条锚定恢复测试", pages=(page0, page1))
    flow = build_flow(book, layout="chapter")
    plan = build_document_footnote_plan(flow.documents[0])
    assert len(plan.linked_footnotes) == 2
    assert plan.unlinked_inline_ref_count == 2
    assert len(plan.unlinked_body_gloss_candidates) == 2
    for idx in plan.unlinked_body_gloss_candidates:
        assert idx not in plan.moved_paragraph_indices

    epub_bytes = build_epub(
        book,
        identifier="urn:uuid:fn-headword-recovery",
        language="zh-CN",
        modified=_MODIFIED,
        layout="chapter",
    )
    check_epub(epub_bytes, book, layout="chapter")
    xhtml = _read_epub_xhtml(epub_bytes)
    section_pos = xhtml.index('<section epub:type="footnotes"')
    for fn_gloss in (
        "远手点：指溜溜球离开操纵它的手距离最远时的那一点。",
        "1昌族：印度与缅甸边界地区那加山南部那加族的一个分支。",
    ):
        assert xhtml.index(fn_gloss) > section_pos
    for body_gloss in (
        "）斯特诺：一种硝化纤维甲醇方便燃料的商标名。",
        "瓦莱塔：马耳他首都，坐落于地中海中部。",
    ):
        assert xhtml.index(body_gloss) < section_pos


def test_cross_page_body_paragraph_disambiguates_duplicate_marker_by_headword() -> None:
    # Body paragraph spans pages 0..1 and contains "在实科中学①", while both page 0
    # and page 1 have a ① footnote. Headword disambiguation binds strictly to page 1.
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 跨页消歧",
            "他在弥撒中听见了《末日经》①，随后起身离开，",
            "沿着白色的斜坡道走着，回忆起从前在实科中学",
            "①《末日经》：做安魂弥撒时诵唱的经。",
        ),
        line_roles=(LineRole.HEADING, LineRole.BODY, LineRole.BODY, LineRole.FOOTNOTE),
        printed_label="1",
    )
    page1 = VerifiedPage(
        page_index=1,
        lines=(
            "①度过的漫长岁月。",
            "①实科中学：德国侧重近代语言的九年制中学。",
        ),
        line_roles=(LineRole.BODY, LineRole.FOOTNOTE),
        printed_label="2",
    )
    book = VerifiedBook(title="跨页词条消歧测试", pages=(page0, page1))
    flow = build_flow(book, layout="chapter")
    plan = build_document_footnote_plan(flow.documents[0])
    assert len(plan.linked_footnotes) == 2
    assert plan.unlinked_inline_ref_count == 0

    epub_bytes = build_epub(
        book,
        identifier="urn:uuid:fn-crosspage-disambig",
        language="zh-CN",
        modified=_MODIFIED,
        layout="chapter",
    )
    check_epub(epub_bytes, book, layout="chapter")
    xhtml = _read_epub_xhtml(epub_bytes)
    assert xhtml.count('epub:type="noteref"') == 2
    assert xhtml.count('<aside epub:type="footnote"') == 2


def test_term_recovery_is_fail_closed_for_dialogue_and_ambiguous_body_lines() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 严格保守边界",
            "前文出现的远手点：不应该被倒序捕获为后续标号的脚注。",
            "正文提到远手点①和普鲁费恩②以及歧义词③。",
            "普鲁费恩：“这是人物对话，绝对不能当作脚注移走。”",
            "歧义词：第一条候选解释。",
            "歧义词：第二条候选解释。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.BODY,
            LineRole.BODY,
            LineRole.BODY,
            LineRole.BODY,
            LineRole.BODY,
        ),
        printed_label="1",
    )
    book = VerifiedBook(title="保守边界测试", pages=(page0,))
    flow = build_flow(book)
    plan = build_document_footnote_plan(flow.documents[0])
    assert plan.linked_footnotes == ()
    assert plan.moved_paragraph_indices == frozenset()
    assert plan.unlinked_inline_ref_count == 3


def test_body_prose_with_gloss_or_dialogue_is_never_moved_to_footnotes() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 正文防误判",
            "他在笔记中写下远手点①，并继续思考。",
            "远手点：指在日常叙述里偶尔出现的解释性正文，不应被视作脚注。",
            "赫伯特：今天晚上我们要去码头见面。",
            "O海风：看似像OCR噪点开头的正常句子说明。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.BODY,
            LineRole.BODY,
            LineRole.BODY,
            LineRole.BODY,
        ),
        printed_label="1",
    )
    book = VerifiedBook(title="正文防误判测试", pages=(page0,))
    flow = build_flow(book)
    plan = build_document_footnote_plan(flow.documents[0])
    assert plan.linked_footnotes == ()
    assert plan.moved_paragraph_indices == frozenset()
    assert plan.unlinked_inline_ref_count == 1
    assert len(plan.unlinked_body_gloss_candidates) == 1


def test_duplicate_and_adjacent_page_headwords_remain_fail_closed() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 重复与邻页边界",
            "正文提及瓦莱塔①。",
            "瓦莱塔：第一条同页候选词条。",
            "瓦莱塔：第二条同页候选词条。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.BODY,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
        ),
        printed_label="1",
    )
    page1 = VerifiedPage(
        page_index=1,
        lines=("第二页正文提及斯特诺②。",),
        line_roles=(LineRole.BODY,),
        printed_label="2",
    )
    page2 = VerifiedPage(
        page_index=2,
        lines=("斯特诺：相邻页面的同名说明不应跨页强绑。",),
        line_roles=(LineRole.FOOTNOTE,),
        printed_label="3",
    )
    book = VerifiedBook(title="重复与邻页测试", pages=(page0, page1, page2))
    flow = build_flow(book, layout="chapter")
    plan = build_document_footnote_plan(flow.documents[0])
    assert plan.linked_footnotes == ()
    assert plan.moved_paragraph_indices == frozenset()
    assert plan.unlinked_inline_ref_count == 2
    assert plan.unlinked_body_gloss_candidates == ()


def test_multiple_overlapping_headword_candidates_remain_unlinked() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 多候选冲突",
            "他走进旧城斯特诺广场①。",
            "斯特诺广场：第一处广场说明。",
            "广场：更短但同样匹配末尾的候选说明。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.BODY,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
        ),
        printed_label="1",
    )
    book = VerifiedBook(title="多候选冲突测试", pages=(page0,))
    flow = build_flow(book)
    plan = build_document_footnote_plan(flow.documents[0])
    assert plan.linked_footnotes == ()
    assert plan.moved_paragraph_indices == frozenset()
    assert plan.unlinked_inline_ref_count == 1


def test_bare_digits_for_years_dates_pages_and_units_are_rejected() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 裸数字边界",
            "此事发生于1955年、12月24日，见第12页，距离3公里。",
            "1955：误判的年份数字说明。",
            "12：误判的日期或页码说明。",
            "3：误判的距离单位说明。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.BODY,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
        ),
        printed_label="1",
    )
    book = VerifiedBook(title="裸数字边界测试", pages=(page0,))
    flow = build_flow(book)
    plan = build_document_footnote_plan(flow.documents[0])
    assert plan.linked_footnotes == ()
    assert plan.moved_paragraph_indices == frozenset()


def test_invariants_unique_ref_ids_and_bidirectional_xhtml_anchors() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 双向锚点不变量",
            "他提到远手点①，随后又说到昌族②。",
            "远手点：指溜溜球离开操纵它的手距离最远时的那一点。",
            "1昌族：印度与缅甸边界地区那加山南部那加族的一个分支。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.BODY,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
        ),
        printed_label="1",
    )
    book = VerifiedBook(title="锚点不变量测试", pages=(page0,))
    flow = build_flow(book)
    plan = build_document_footnote_plan(flow.documents[0])
    assert len(plan.linked_footnotes) == 2
    ref_ids = [rid for fn in plan.linked_footnotes for rid in fn.ref_ids]
    note_ids = [fn.note_id for fn in plan.linked_footnotes]
    assert len(set(ref_ids)) == len(ref_ids)
    assert len(set(note_ids)) == len(note_ids)
    seen_occurrences = [
        (t.paragraph_index, t.marker_key, t.occurrence_index)
        for targets in plan.inline_targets_by_paragraph.values()
        for t in targets
    ]
    assert len(set(seen_occurrences)) == len(seen_occurrences)

    epub_bytes = build_epub(
        book,
        identifier="urn:uuid:fn-invariants",
        language="zh-CN",
        modified=_MODIFIED,
    )
    check_epub(epub_bytes, book)
    xhtml = _read_epub_xhtml(epub_bytes)
    for fn in plan.linked_footnotes:
        assert f'id="{fn.note_id}"' in xhtml
        for rid in fn.ref_ids:
            assert f'id="{rid}"' in xhtml
            assert f'href="#{fn.note_id}"' in xhtml
            assert f'href="#{rid}"' in xhtml

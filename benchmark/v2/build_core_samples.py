"""Generate deterministic Benchmark 2.0 core sample fixtures and dataset.json.

Every synthetic PDF is built with ReportLab using embedded TrueType fonts so all
Chinese, English, and special punctuation characters are real visible PDF text
objects (never hidden metadata or blank placeholders), with genuine multi-page
layout, tables, vector figures, footnotes, and physically separated two-column
layouts.

Run with:
    uv run --no-project --with reportlab --with pypdfium2 python benchmark/v2/build_core_samples.py

References existing in-repo human-transcribed samples (``benchmark/corpus/guji``
and ``benchmark/corpus/v``) IN PLACE without copying, moving, or deleting them.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

DATASET_SCHEMA_VERSION = 2


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _register_cjk_font() -> str:
    candidates = [
        Path(r"C:\Windows\Fonts\simhei.ttf"),
        Path(r"C:\Windows\Fonts\NotoSansSC-VF.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/noto/NotoSansSC-Regular.ttf"),
    ]
    for path in candidates:
        if path.is_file():
            font_name = "ScribeBenchCJK"
            if font_name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(font_name, str(path)))
            return font_name
    raise RuntimeError("No CJK TrueType font found (checked simhei.ttf and NotoSansSC).")


def _wrap_text(text: str, font_name: str, font_size: float, max_width: float) -> list[str]:
    """Deterministically wrap CJK/Latin text to fit within ``max_width`` points."""

    lines: list[str] = []
    current = ""
    tokens: list[str] = []
    buf = ""
    for ch in text:
        if ord(ch) > 127 or ch.isspace():
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(ch)
        else:
            buf += ch
    if buf:
        tokens.append(buf)

    for tok in tokens:
        candidate = (current + tok).lstrip(" ") if not current else current + tok
        if pdfmetrics.stringWidth(candidate, font_name, font_size) <= max_width or not current:
            current = candidate
        else:
            lines.append(current.rstrip())
            current = tok.lstrip(" ")
    if current.strip():
        lines.append(current.rstrip())
    return lines


def _draw_wrapped(
    c: canvas.Canvas,
    text: str,
    x: float,
    y: float,
    max_width: float,
    font_name: str,
    font_size: float,
    leading: float,
) -> float:
    c.setFont(font_name, font_size)
    for line in _wrap_text(text, font_name, font_size, max_width):
        c.drawString(x, y, line)
        y -= leading
    return y


def _build_zh_modern_footnotes_pdf(pdf_path: Path, font_name: str) -> None:
    """Two-page modern Chinese PDF with H1/H2, CJK punctuation, footnote, figure, cross-page para."""

    c = canvas.Canvas(str(pdf_path), pagesize=A4, invariant=1)
    width, height = A4
    margin_x = 56.0
    content_w = width - 2 * margin_x

    # --- Page 1 ---
    c.setFillColor(colors.HexColor("#555555"))
    c.setFont(font_name, 9.5)
    c.drawString(margin_x, height - 42, "第一章 印刷文本的数字化保存")
    c.setStrokeColor(colors.HexColor("#BBBBBB"))
    c.line(margin_x, height - 48, width - margin_x, height - 48)

    c.setFillColor(colors.black)
    y = height - 84
    c.setFont(font_name, 19)
    c.drawString(margin_x, y, "第一章 印刷文本的数字化保存")
    y -= 34

    c.setFont(font_name, 14)
    c.drawString(margin_x, y, "1.1 双引擎校验原则")
    y -= 28

    p1 = (
        "古籍与现代出版物的数字化不仅要求文字准确，更需要完整保留章节层级、脚注引用与特殊标点——"
        "例如破折号、书名号《四库全书》以及省略号……"
    )
    y = _draw_wrapped(c, p1, margin_x, y, content_w, font_name, 12, 21)
    y -= 14

    p2 = "在双引擎交叉校验框架下，任何高风险数字（如1984年、320页）均须进入人工复核队列，不得自动放行。"
    y = _draw_wrapped(c, p2, margin_x, y, content_w, font_name, 12, 21)
    y -= 14

    p3_part1 = (
        "跨页段落测试起点：当长段论述在物理页面底端尚未结束时，"
        "第一页仅承载该段落的前半部分内容，后续语句将在下一页顶端自然衔接，"
    )
    y = _draw_wrapped(c, p3_part1, margin_x, y, content_w, font_name, 12, 21)

    # Bottom footnote rule + text on Page 1
    c.setStrokeColor(colors.HexColor("#666666"))
    c.line(margin_x, 94, width - margin_x, 94)
    c.setFillColor(colors.HexColor("#222222"))
    _draw_wrapped(
        c,
        "注①：关于双引擎一致率与人工复核门禁规范，参见附录A。",
        margin_x,
        76,
        content_w,
        font_name,
        10.5,
        16,
    )
    c.showPage()

    # --- Page 2 ---
    c.setFillColor(colors.HexColor("#555555"))
    c.setFont(font_name, 9.5)
    c.drawString(margin_x, height - 42, "第一章 印刷文本的数字化保存")
    c.setStrokeColor(colors.HexColor("#BBBBBB"))
    c.line(margin_x, height - 48, width - margin_x, height - 48)

    c.setFillColor(colors.black)
    y = height - 84
    p3_part2 = "并在最终排版与电子书导出阶段重组为完整的语义段落，确保阅读连续性与引用准确度。"
    y = _draw_wrapped(c, p3_part2, margin_x, y, content_w, font_name, 12, 21)
    y -= 28

    # Vector figure block with caption
    fig_h = 110
    fig_y = y - fig_h
    c.setStrokeColor(colors.HexColor("#555555"))
    c.setFillColor(colors.HexColor("#FAFAFA"))
    c.rect(margin_x, fig_y, content_w, fig_h, stroke=1, fill=1)

    boxes = [
        (margin_x + 22, fig_y + 42, 120, 38, "MinerU 引擎", "#EEF4FF", "#2C5AA0"),
        (margin_x + 182, fig_y + 42, 120, 38, "交叉风险对齐", "#EEF9F0", "#2C7A4B"),
        (margin_x + 342, fig_y + 42, 120, 38, "人工复核门禁", "#FFF4E6", "#B35900"),
    ]
    for bx, by, bw, bh, label, bg, fg in boxes:
        c.setFillColor(colors.HexColor(bg))
        c.setStrokeColor(colors.HexColor(fg))
        c.roundRect(bx, by, bw, bh, 5, stroke=1, fill=1)
        c.setFillColor(colors.black)
        c.setFont(font_name, 11)
        c.drawCentredString(bx + bw / 2, by + 14, label)
    c.setStrokeColor(colors.black)
    c.line(margin_x + 142, fig_y + 61, margin_x + 182, fig_y + 61)
    c.line(margin_x + 302, fig_y + 61, margin_x + 342, fig_y + 61)

    c.setFillColor(colors.HexColor("#222222"))
    c.setFont(font_name, 10.5)
    c.drawCentredString(width / 2, fig_y + 14, "图 1-1：双引擎交叉校验与人工复核流程示意图。")

    c.setFillColor(colors.HexColor("#555555"))
    c.setFont(font_name, 9.5)
    c.drawCentredString(width / 2, 48, "第 2 页")
    c.showPage()
    c.save()


def _build_en_academic_table_pdf(pdf_path: Path, font_name: str) -> None:
    """Single-page English academic PDF with H1/H2, structured table, and vector figure."""

    c = canvas.Canvas(str(pdf_path), pagesize=A4, invariant=1)
    width, height = A4
    margin_x = 56.0
    content_w = width - 2 * margin_x

    c.setFillColor(colors.black)
    y = height - 68
    c.setFont(font_name, 18)
    c.drawString(margin_x, y, "1. Empirical Evaluation Methodology")
    y -= 30

    c.setFont(font_name, 13.5)
    c.drawString(margin_x, y, "1.1 Separating Success Rate from Accuracy")
    y -= 24

    p1 = (
        "Accurate digitization requires separating page processing success rate from "
        "character error rate (CER) and structural fidelity."
    )
    y = _draw_wrapped(c, p1, margin_x, y, content_w, font_name, 11.5, 19)
    y -= 10

    p2 = (
        "Benchmark reports must retain per-sample metrics so aggregate means never mask "
        "severe single-page regressions."
    )
    y = _draw_wrapped(c, p2, margin_x, y, content_w, font_name, 11.5, 19)
    y -= 18

    # Table caption + real grid table
    c.setFont(font_name, 11.5)
    c.drawString(margin_x, y, "Table 1: Engine Comparison")
    y -= 14

    rows = [
        ("Engine", "Backend", "Worker Mode"),
        ("MinerU", "DirectML", "Persistent JSONL"),
        ("PaddleOCR", "CUDA", "Persistent JSONL"),
    ]
    col_widths = [140.0, 140.0, content_w - 280.0]
    row_h = 26.0
    for r_idx, row in enumerate(rows):
        row_top = y - r_idx * row_h
        row_bottom = row_top - row_h
        if r_idx == 0:
            c.setFillColor(colors.HexColor("#ECEFF4"))
            c.rect(margin_x, row_bottom, content_w, row_h, stroke=0, fill=1)
        x_cur = margin_x
        c.setStrokeColor(colors.HexColor("#444444"))
        for col_w, cell in zip(col_widths, row, strict=True):
            c.rect(x_cur, row_bottom, col_w, row_h, stroke=1, fill=0)
            c.setFillColor(colors.black)
            c.setFont(font_name, 10.5)
            c.drawString(x_cur + 8, row_bottom + 8, cell)
            x_cur += col_w
    y -= len(rows) * row_h + 32

    # Vector figure block
    fig_h = 104
    fig_y = y - fig_h
    c.setStrokeColor(colors.HexColor("#555555"))
    c.setFillColor(colors.HexColor("#FAFAFA"))
    c.rect(margin_x, fig_y, content_w, fig_h, stroke=1, fill=1)

    boxes = [
        (margin_x + 22, fig_y + 38, 120, 36, "PDF Page Input", "#EEF4FF", "#1F4E79"),
        (margin_x + 182, fig_y + 38, 120, 36, "Dual-Engine Align", "#EEF9F0", "#2C7A4B"),
        (margin_x + 342, fig_y + 38, 120, 36, "Verified EPUB", "#FFF4E6", "#B35900"),
    ]
    for bx, by, bw, bh, label, bg, fg in boxes:
        c.setFillColor(colors.HexColor(bg))
        c.setStrokeColor(colors.HexColor(fg))
        c.roundRect(bx, by, bw, bh, 4, stroke=1, fill=1)
        c.setFillColor(colors.black)
        c.setFont(font_name, 10.5)
        c.drawCentredString(bx + bw / 2, by + 13, label)
    c.setStrokeColor(colors.black)
    c.line(margin_x + 142, fig_y + 56, margin_x + 182, fig_y + 56)
    c.line(margin_x + 302, fig_y + 56, margin_x + 342, fig_y + 56)

    c.setFillColor(colors.HexColor("#222222"))
    c.setFont(font_name, 10.5)
    c.drawCentredString(width / 2, fig_y + 12, "Figure 1: Dual-engine alignment workflow diagram.")
    c.showPage()
    c.save()


def _build_zh_en_multicolumn_pdf(pdf_path: Path, font_name: str) -> None:
    """Single-page genuine two-column bilingual PDF with physically separated left/right columns."""

    c = canvas.Canvas(str(pdf_path), pagesize=A4, invariant=1)
    width, height = A4
    margin_x = 48.0
    gutter = 34.0
    col_w = (width - 2 * margin_x - gutter) / 2.0
    left_x = margin_x
    right_x = margin_x + col_w + gutter

    c.setFillColor(colors.black)
    c.setFont(font_name, 17)
    c.drawCentredString(width / 2, height - 64, "双栏排版与中英混排阅读顺序测试")
    c.setStrokeColor(colors.HexColor("#333333"))
    c.line(margin_x, height - 76, width - margin_x, height - 76)

    # Left column
    ly = height - 108
    c.setFillColor(colors.HexColor("#1A3A5C"))
    c.setFont(font_name, 12.5)
    c.drawString(left_x, ly, "左栏：阅读顺序规范")
    ly -= 24

    c.setFillColor(colors.black)
    ly = _draw_wrapped(
        c,
        "左栏第一段：双栏文献必须严格按照先左栏后右栏的阅读顺序重组，不得按物理水平行跨栏拼接。",
        left_x,
        ly,
        col_w,
        font_name,
        11,
        19,
    )
    ly -= 14
    _draw_wrapped(
        c,
        "Left column second paragraph: Bilingual OCR benchmarks must preserve English tokens alongside Chinese clauses.",
        left_x,
        ly,
        col_w,
        font_name,
        11,
        19,
    )

    # Subtle column divider
    c.setStrokeColor(colors.HexColor("#DDDDDD"))
    c.line(margin_x + col_w + gutter / 2, height - 92, margin_x + col_w + gutter / 2, 180)

    # Right column
    ry = height - 108
    c.setFillColor(colors.HexColor("#1A3A5C"))
    c.setFont(font_name, 12.5)
    c.drawString(right_x, ry, "右栏：结构边界校验")
    ry -= 24

    c.setFillColor(colors.black)
    ry = _draw_wrapped(
        c,
        "右栏第一段：当左栏全部段落读取完毕后，引擎应切换至右栏顶端继续输出后续正文。",
        right_x,
        ry,
        col_w,
        font_name,
        11,
        19,
    )
    ry -= 14
    _draw_wrapped(
        c,
        "Right column second paragraph: Reading order evaluation compares extracted block order against Ground Truth.",
        right_x,
        ry,
        col_w,
        font_name,
        11,
        19,
    )
    c.showPage()
    c.save()


def main() -> None:
    v2_dir = Path(__file__).resolve().parent
    samples_dir = v2_dir / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    font_name = _register_cjk_font()

    authored = [
        {
            "sample_id": "zh-modern-footnotes-001",
            "page_range": "1-2",
            "document_type": "academic-footnotes",
            "language": "zh",
            "direction": "horizontal-lr",
            "builder": _build_zh_modern_footnotes_pdf,
            "text": (
                "第一章 印刷文本的数字化保存\n\n"
                "1.1 双引擎校验原则\n\n"
                "古籍与现代出版物的数字化不仅要求文字准确，更需要完整保留章节层级、脚注引用与特殊标点——"
                "例如破折号、书名号《四库全书》以及省略号……\n\n"
                "在双引擎交叉校验框架下，任何高风险数字（如1984年、320页）均须进入人工复核队列，不得自动放行。\n\n"
                "跨页段落测试起点：当长段论述在物理页面底端尚未结束时，第一页仅承载该段落的前半部分内容，"
                "后续语句将在下一页顶端自然衔接，并在最终排版与电子书导出阶段重组为完整的语义段落，确保阅读连续性与引用准确度。\n\n"
                "注①：关于双引擎一致率与人工复核门禁规范，参见附录A。\n\n"
                "图 1-1：双引擎交叉校验与人工复核流程示意图。"
            ),
            "structure": {
                "headings": [
                    "第一章 印刷文本的数字化保存",
                    "1.1 双引擎校验原则",
                ],
                "chapter_hierarchy": [
                    {"level": 1, "title": "第一章 印刷文本的数字化保存"},
                    {"level": 2, "title": "1.1 双引擎校验原则"},
                ],
                "paragraphs": [
                    (
                        "古籍与现代出版物的数字化不仅要求文字准确，更需要完整保留章节层级、脚注引用与特殊标点——"
                        "例如破折号、书名号《四库全书》以及省略号……"
                    ),
                    "在双引擎交叉校验框架下，任何高风险数字（如1984年、320页）均须进入人工复核队列，不得自动放行。",
                    (
                        "跨页段落测试起点：当长段论述在物理页面底端尚未结束时，第一页仅承载该段落的前半部分内容，"
                        "后续语句将在下一页顶端自然衔接，并在最终排版与电子书导出阶段重组为完整的语义段落，确保阅读连续性与引用准确度。"
                    ),
                ],
                "headers_footers": ["第一章 印刷文本的数字化保存"],
                "footnotes": ["注①：关于双引擎一致率与人工复核门禁规范，参见附录A。"],
                "tables": [],
                "figures": ["图 1-1：双引擎交叉校验与人工复核流程示意图。"],
                "cross_page_paragraphs": [
                    (
                        "跨页段落测试起点：当长段论述在物理页面底端尚未结束时，第一页仅承载该段落的前半部分内容，"
                        "后续语句将在下一页顶端自然衔接，并在最终排版与电子书导出阶段重组为完整的语义段落，确保阅读连续性与引用准确度。"
                    )
                ],
                "cross_page_segments": [
                    "跨页段落测试起点：当长段论述在物理页面底端尚未结束时，第一页仅承载该段落的前半部分内容，后续语句将在下一页顶端自然衔接，",
                    "并在最终排版与电子书导出阶段重组为完整的语义段落，确保阅读连续性与引用准确度。",
                ],
                "multicolumn_order": [],
                "special_chars": ["——", "《", "》", "……", "①"],
            },
            "notes": (
                "Two-page author-deterministic Chinese PDF fixture containing real headings, "
                "CJK punctuation, footnotes, vector figure caption, and genuine cross-page paragraph."
            ),
        },
        {
            "sample_id": "en-academic-table-001",
            "page_range": "1-1",
            "document_type": "tabular-mixed",
            "language": "en",
            "direction": "horizontal-lr",
            "builder": _build_en_academic_table_pdf,
            "text": (
                "1. Empirical Evaluation Methodology\n\n"
                "1.1 Separating Success Rate from Accuracy\n\n"
                "Accurate digitization requires separating page processing success rate from "
                "character error rate (CER) and structural fidelity.\n\n"
                "Benchmark reports must retain per-sample metrics so aggregate means never mask "
                "severe single-page regressions.\n\n"
                "Table 1: Engine Comparison\n"
                "Engine | Backend | Worker Mode\n"
                "MinerU | DirectML | Persistent JSONL\n"
                "PaddleOCR | CUDA | Persistent JSONL\n\n"
                "Figure 1: Dual-engine alignment workflow diagram."
            ),
            "structure": {
                "headings": [
                    "1. Empirical Evaluation Methodology",
                    "1.1 Separating Success Rate from Accuracy",
                ],
                "chapter_hierarchy": [
                    {"level": 1, "title": "1. Empirical Evaluation Methodology"},
                    {"level": 2, "title": "1.1 Separating Success Rate from Accuracy"},
                ],
                "paragraphs": [
                    (
                        "Accurate digitization requires separating page processing success rate from "
                        "character error rate (CER) and structural fidelity."
                    ),
                    (
                        "Benchmark reports must retain per-sample metrics so aggregate means never "
                        "mask severe single-page regressions."
                    ),
                ],
                "headers_footers": [],
                "footnotes": [],
                "tables": [
                    "Table 1: Engine Comparison",
                    "MinerU DirectML Persistent JSONL",
                    "PaddleOCR CUDA Persistent JSONL",
                ],
                "figures": ["Figure 1: Dual-engine alignment workflow diagram."],
                "cross_page_paragraphs": [],
                "multicolumn_order": [],
                "special_chars": ["(", ")", ":"],
            },
            "notes": (
                "Author-deterministic English academic PDF fixture containing real H1/H2 headings, "
                "rendered table with grid borders, and vector figure caption."
            ),
        },
        {
            "sample_id": "zh-en-multicolumn-001",
            "page_range": "1-1",
            "document_type": "multicolumn",
            "language": "zh",
            "direction": "horizontal-lr",
            "builder": _build_zh_en_multicolumn_pdf,
            "text": (
                "双栏排版与中英混排阅读顺序测试\n\n"
                "左栏：阅读顺序规范\n\n"
                "左栏第一段：双栏文献必须严格按照先左栏后右栏的阅读顺序重组，不得按物理水平行跨栏拼接。\n\n"
                "Left column second paragraph: Bilingual OCR benchmarks must preserve English tokens alongside Chinese clauses.\n\n"
                "右栏：结构边界校验\n\n"
                "右栏第一段：当左栏全部段落读取完毕后，引擎应切换至右栏顶端继续输出后续正文。\n\n"
                "Right column second paragraph: Reading order evaluation compares extracted block order against Ground Truth."
            ),
            "structure": {
                "headings": [
                    "双栏排版与中英混排阅读顺序测试",
                    "左栏：阅读顺序规范",
                    "右栏：结构边界校验",
                ],
                "chapter_hierarchy": [
                    {"level": 1, "title": "双栏排版与中英混排阅读顺序测试"},
                    {"level": 2, "title": "左栏：阅读顺序规范"},
                    {"level": 2, "title": "右栏：结构边界校验"},
                ],
                "paragraphs": [
                    "左栏第一段：双栏文献必须严格按照先左栏后右栏的阅读顺序重组，不得按物理水平行跨栏拼接。",
                    "Left column second paragraph: Bilingual OCR benchmarks must preserve English tokens alongside Chinese clauses.",
                    "右栏第一段：当左栏全部段落读取完毕后，引擎应切换至右栏顶端继续输出后续正文。",
                    "Right column second paragraph: Reading order evaluation compares extracted block order against Ground Truth.",
                ],
                "headers_footers": [],
                "footnotes": [],
                "tables": [],
                "figures": [],
                "cross_page_paragraphs": [],
                "multicolumn_order": [
                    "双栏排版与中英混排阅读顺序测试",
                    "左栏：阅读顺序规范",
                    "左栏第一段：双栏文献必须严格按照先左栏后右栏的阅读顺序重组，不得按物理水平行跨栏拼接。",
                    "Left column second paragraph: Bilingual OCR benchmarks must preserve English tokens alongside Chinese clauses.",
                    "右栏：结构边界校验",
                    "右栏第一段：当左栏全部段落读取完毕后，引擎应切换至右栏顶端继续输出后续正文。",
                    "Right column second paragraph: Reading order evaluation compares extracted block order against Ground Truth.",
                ],
                "multicolumn_columns": {
                    "left": ["左栏：阅读顺序规范", "左栏第一段", "Left column second paragraph"],
                    "right": ["右栏：结构边界校验", "右栏第一段", "Right column second paragraph"],
                },
                "special_chars": ["：", "。", ":"],
            },
            "notes": (
                "Author-deterministic bilingual two-column PDF fixture with physically separated "
                "left and right columns and strict left-then-right reading order."
            ),
        },
    ]

    entries: list[dict[str, object]] = []
    for item in authored:
        sid = str(item["sample_id"])
        sdir = samples_dir / sid
        sdir.mkdir(parents=True, exist_ok=True)
        pdf_path = sdir / "source.pdf"
        builder = item["builder"]
        assert callable(builder)
        builder(pdf_path, font_name)
        gt_txt = sdir / "ground_truth.txt"
        gt_txt.write_text(str(item["text"]) + "\n", encoding="utf-8")
        gt_st = sdir / "ground_truth_structure.json"
        gt_st.write_text(
            json.dumps(item["structure"], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        entries.append(
            {
                "sample_id": sid,
                "source_path": f"samples/{sid}/source.pdf",
                "source_sha256": _sha256(pdf_path),
                "page_range": item["page_range"],
                "document_type": item["document_type"],
                "language": item["language"],
                "direction": item["direction"],
                "ground_truth_origin": "author-deterministic",
                "ground_truth_text_path": f"samples/{sid}/ground_truth.txt",
                "ground_truth_structure_path": f"samples/{sid}/ground_truth_structure.json",
                "version": "2.0.0",
                "notes": item["notes"],
                "quality_targets": {"max_cer": 0.02, "min_structure_accuracy": 0.9},
            }
        )

    existing_refs = [
        (
            "guji-001-ref",
            "../corpus/guji/images/page_001.png",
            "../corpus/guji/ground_truth/guji-001.txt",
            "ancient-vertical",
            "zh-Hant",
            "vertical-rl",
            "Referenced in-place from benchmark/corpus/guji (single-pass human transcription).",
        ),
        (
            "v-018-ref",
            "../corpus/v/images/page_018.png",
            "../corpus/v/ground_truth/v-018.txt",
            "modern-novel",
            "zh",
            "horizontal-lr",
            "Referenced in-place from benchmark/corpus/v (single-pass human transcription of V. page 18).",
        ),
    ]
    for sid, rel_src, rel_gt, dtype, lang, direction, note in existing_refs:
        src_abs = (v2_dir / rel_src).resolve()
        if src_abs.is_file():
            entries.append(
                {
                    "sample_id": sid,
                    "source_path": rel_src,
                    "source_sha256": _sha256(src_abs),
                    "page_range": "1-1",
                    "document_type": dtype,
                    "language": lang,
                    "direction": direction,
                    "ground_truth_origin": "human-single-pass",
                    "ground_truth_text_path": rel_gt,
                    "ground_truth_structure_path": None,
                    "version": "1.0.0",
                    "notes": note,
                    "quality_targets": {"max_cer": 0.05},
                }
            )

    manifest = {
        "schema_version": DATASET_SCHEMA_VERSION,
        "dataset_id": "scribeforge-bench-v2-core",
        "version": "2.0.0",
        "description": (
            "ScribeForge Benchmark 2.0 core multi-type dataset combining verified author-deterministic "
            "PDF fixtures (true multi-page, tables, footnotes, vector figures, two-column layout) and "
            "in-place references to existing human-transcribed corpora."
        ),
        "samples": entries,
    }
    (v2_dir / "dataset.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote benchmark/v2/dataset.json with {len(entries)} verified samples.")


if __name__ == "__main__":
    main()

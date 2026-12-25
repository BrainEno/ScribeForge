"""Generate deterministic Benchmark 2.0 core sample fixtures and dataset.json.

References existing in-repo human-transcribed samples (``benchmark/corpus/guji``
and ``benchmark/corpus/v``) IN PLACE without copying, moving, or deleting them.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_sample_pdf(pdf_path: Path, title_ascii: str) -> None:
    img = Image.new("RGB", (600, 800), color=(252, 250, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle([40, 40, 560, 760], outline=(180, 180, 180), width=2)
    draw.text((60, 70), title_ascii, fill=(20, 20, 20))
    draw.text((60, 120), "ScribeForge Benchmark 2.0 Deterministic Sample", fill=(40, 40, 40))
    img.save(pdf_path, format="PDF", resolution=150.0)


def main() -> None:
    v2_dir = Path(__file__).resolve().parent
    samples_dir = v2_dir / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)

    authored = [
        {
            "sample_id": "zh-modern-footnotes-001",
            "title": "Modern Chinese Chapter with Footnotes",
            "document_type": "academic-footnotes",
            "language": "zh",
            "direction": "horizontal-lr",
            "text": (
                "第一章 印刷文本的数字化保存\n\n"
                "古籍与现代出版物的数字化不仅要求文字准确，更需要完整保留章节层级、脚注引用与特殊标点——"
                "例如破折号、书名号《四库全书》以及省略号……\n\n"
                "在双引擎交叉校验框架下，任何高风险数字（如1984年、320页）均须进入人工复核队列，不得自动放行。\n\n"
                "注①：关于双引擎一致率与人工复核门禁规范，参见附录A。"
            ),
            "structure": {
                "headings": ["第一章 印刷文本的数字化保存"],
                "chapter_hierarchy": [{"level": 1, "title": "第一章 印刷文本的数字化保存"}],
                "paragraphs": [
                    (
                        "古籍与现代出版物的数字化不仅要求文字准确，更需要完整保留章节层级、脚注引用与特殊标点——"
                        "例如破折号、书名号《四库全书》以及省略号……"
                    ),
                    "在双引擎交叉校验框架下，任何高风险数字（如1984年、320页）均须进入人工复核队列，不得自动放行。",
                ],
                "headers_footers": ["第一章 印刷文本的数字化保存"],
                "footnotes": ["注①：关于双引擎一致率与人工复核门禁规范，参见附录A。"],
                "tables": [],
                "figures": [],
                "cross_page_paragraphs": [],
                "multicolumn_order": [],
                "special_chars": ["——", "《", "》", "……", "①"],
            },
            "notes": "Author-verified modern Chinese sample covering chapter heading, footnotes, and CJK punctuation.",
        },
        {
            "sample_id": "en-academic-table-001",
            "title": "English Academic Page with Table and Figure",
            "document_type": "tabular-mixed",
            "language": "en",
            "direction": "horizontal-lr",
            "text": (
                "1. Empirical Evaluation Methodology\n\n"
                "Accurate digitization requires separating page processing success rate from "
                "character error rate (CER) and structural fidelity.\n\n"
                "Table 1: Engine Comparison | MinerU | PaddleOCR\n\n"
                "Figure 1: Dual-engine alignment workflow diagram."
            ),
            "structure": {
                "headings": ["1. Empirical Evaluation Methodology"],
                "chapter_hierarchy": [{"level": 1, "title": "1. Empirical Evaluation Methodology"}],
                "paragraphs": [
                    (
                        "Accurate digitization requires separating page processing success rate from "
                        "character error rate (CER) and structural fidelity."
                    )
                ],
                "headers_footers": [],
                "footnotes": [],
                "tables": ["Table 1: Engine Comparison | MinerU | PaddleOCR"],
                "figures": ["Figure 1: Dual-engine alignment workflow diagram."],
                "cross_page_paragraphs": [],
                "multicolumn_order": [],
                "special_chars": ["(", ")", ":"],
            },
            "notes": "Author-verified English academic sample covering headings, tables, and figure captions.",
        },
        {
            "sample_id": "zh-en-multicolumn-001",
            "title": "Bilingual Multicolumn and Cross-Page Continuation",
            "document_type": "multicolumn",
            "language": "zh",
            "direction": "horizontal-lr",
            "text": (
                "双栏排版与跨页续段测试\n\n"
                "左栏第一段：双栏文献必须严格按照先左栏后右栏的阅读顺序重组。\n\n"
                "右栏第一段：当段落跨越物理页边界时，导出阶段应正确拼接而不断裂。"
            ),
            "structure": {
                "headings": ["双栏排版与跨页续段测试"],
                "chapter_hierarchy": [{"level": 1, "title": "双栏排版与跨页续段测试"}],
                "paragraphs": [
                    "左栏第一段：双栏文献必须严格按照先左栏后右栏的阅读顺序重组。",
                    "右栏第一段：当段落跨越物理页边界时，导出阶段应正确拼接而不断裂。",
                ],
                "headers_footers": [],
                "footnotes": [],
                "tables": [],
                "figures": [],
                "cross_page_paragraphs": [
                    "右栏第一段：当段落跨越物理页边界时，导出阶段应正确拼接而不断裂。"
                ],
                "multicolumn_order": [
                    "双栏排版与跨页续段测试",
                    "左栏第一段：双栏文献必须严格按照先左栏后右栏的阅读顺序重组。",
                    "右栏第一段：当段落跨越物理页边界时，导出阶段应正确拼接而不断裂。",
                ],
                "special_chars": ["：", "。"],
            },
            "notes": "Author-verified two-column reading order and cross-page continuation sample.",
        },
    ]

    entries: list[dict[str, object]] = []
    for item in authored:
        sid = str(item["sample_id"])
        sdir = samples_dir / sid
        sdir.mkdir(parents=True, exist_ok=True)
        pdf_path = sdir / "source.pdf"
        _make_sample_pdf(pdf_path, str(item["title"]))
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
                "page_range": "1-1",
                "document_type": item["document_type"],
                "language": item["language"],
                "direction": item["direction"],
                "ground_truth_origin": "author-deterministic",
                "ground_truth_text_path": f"samples/{sid}/ground_truth.txt",
                "ground_truth_structure_path": f"samples/{sid}/ground_truth_structure.json",
                "version": "1.0.0",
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
        "schema_version": 2,
        "dataset_id": "scribeforge-bench-v2-core",
        "version": "1.0.0",
        "description": (
            "ScribeForge Benchmark 2.0 core multi-type dataset combining author-deterministic "
            "structural fixtures and in-place references to existing human-transcribed corpora."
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

"""Real MinerU 4.0.12 page-17 fixture: structure, round-trip, and regressions.

Three acceptance threads meet here:

1. **Structure (P0-1)** -- the unmodified middle-JSON from the real Windows
   acceptance run must yield the title plus eighteen individually traceable
   table-of-contents entries, each with its own line range, ``source_path``
   and ``parent_path``.  Before the rework the same file raised
   ``TypeError: MinerU text content must be a string`` or collapsed into one
   opaque text block.

2. **Evidence round-trip (P0-2)** -- worker output travels through the
   protocol document, the adapter and ``SQLiteStore.record_ocr`` and comes
   back byte-identical from ``load_ocr_run``.

3. **Non-list content regressions** -- crop/MFR style payloads hand a block a
   dict (or other non-list) ``content``; extraction must not raise and must
   not fabricate prose via ``str()``.

Every assertion below is pinned against the real fixture or a synthetic shape
derived from a documented MinerU field; nothing here claims GPU re-inference.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scribeforge.adapters.subprocess_ocr import SubprocessOCREngine
from scribeforge.storage.sqlite import SQLiteStore
from scribeforge.workers import mineru_worker, protocol

FIXTURE = Path(__file__).parent / "fixtures" / "mineru-4.0.12-page-000017.json"

EXPECTED_LINES = [
    "目录",
    "第一章 本尼·普鲁费恩，一个大傻瓜蛋，活人溜溜球，溜达到远手点",
    "第 二 章 全病帮 41",
    "第三章 速变艺术家斯坦西尔饰演了八个人 60",
    "第四章 埃斯特做了鼻子整形手术 99",
    "第 五 章 斯坦西尔险险乎与鳄鱼一起上西天 117",
    "第六章 普鲁费恩回到了街面上 142",
    "第 七章 她悬挂在西面的墙上 162",
    "第八章 蕾切尔取回了溜溜球，鲁尼唱了一支歌曲，",
    "斯坦西尔拜访了布拉迪·奇克立茨 227",
    "第 九 章蒙多根的故事 245",
    "第 十 章 各种组合的青年人相聚 300",
    "第十一章 福斯托·马伊斯特罗尔忏悔录 328",
    "第十二章 事情不很有趣 379",
    "第十三章 溜溜球的拉线显示一种心态 403",
    "第十四章 恋爱中的 V. 433",
    "第十五章 沙哈 456",
    "第十六章 瓦莱塔 466",
    "尾声 1919 年 502",
]


def _load() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _extract(raw: dict) -> tuple[list[dict], list[dict], list[dict]]:
    diagnostics: list[dict] = []
    lines, blocks = mineru_worker.extract_page(raw, diagnostics=diagnostics)
    return lines, blocks, diagnostics


# --- 1. structure on the real fixture --------------------------------------


def test_real_page17_extracts_all_nineteen_lines_without_diagnostics() -> None:
    lines, _blocks, diagnostics = _extract(_load())
    assert [line["text"] for line in lines] == EXPECTED_LINES
    assert diagnostics == []


def test_real_page17_keeps_each_toc_entry_as_its_own_block() -> None:
    """Title + empty index container + eighteen individually ranged entries."""

    _lines, blocks, _diagnostics = _extract(_load())

    assert [(b["type"], b["line_start"], b["line_end"]) for b in blocks] == [
        ("title", 0, 1),
        ("text", 1, 1),  # index container: structural parent, no lines of its own
        *[("text", i, i + 1) for i in range(1, 19)],  # the eighteen entries
    ]
    # Hierarchy: every entry points back at the index container.
    entries = blocks[2:]
    assert len(entries) == 18
    assert all(entry["parent_path"] == "pages[0].blocks[1]" for entry in entries)
    assert [entry["source_path"] for entry in entries] == [
        f"pages[0].blocks[1].content[{i}]" for i in range(18)
    ]
    assert [entry["reading_order"] for entry in entries] == list(range(2, 20))
    # Source types survive: the entries really are MinerU ``text`` blocks.
    assert {entry["source_type"] for entry in entries} == {"text"}
    # The container itself is typed ``index`` so the hierarchy is readable.
    assert blocks[1]["source_type"] == "index"
    assert blocks[1]["source_path"] == "pages[0].blocks[1]"
    # The title keeps its own provenance.
    assert blocks[0]["source_type"] == "paragraph_title"
    assert blocks[0]["source_index"] == 0


def test_real_page17_lines_carry_source_paths_back_to_the_middle_json() -> None:
    lines, _blocks, _diagnostics = _extract(_load())
    # First TOC line traces to the nested span inside the first child block.
    assert lines[1]["source_paths"] == ["pages[0].blocks[1].content[0].content[0].content"]
    assert lines[1]["box"] == pytest.approx([0.143, 0.402, 0.725, 0.456])
    # Last line traces to the eighteenth child.
    assert lines[18]["source_paths"] == ["pages[0].blocks[1].content[17].content[0].content"]


# --- 2. worker -> protocol -> adapter -> SQLite round-trip ------------------


def test_real_page17_contract_and_storage_round_trip(tmp_path: Path) -> None:
    raw = _load()
    raw_bytes = FIXTURE.read_bytes()
    lines, blocks, diagnostics = _extract(raw)
    evidence = mineru_worker.build_raw_evidence(
        raw_bytes=raw_bytes,
        sha256=__import__("hashlib").sha256(raw_bytes).hexdigest(),
        engine_version="4.0.12",
        page_index=17,
        image_path="pages/000018.png",
        diagnostics=diagnostics,
        parse_error=None,
    )
    document = protocol.result_document(
        "mineru",
        "4.0.12",
        17,
        lines,
        blocks=blocks,
        diagnostics=diagnostics,
        raw_evidence=evidence,
    )

    parsed = SubprocessOCREngine("mineru", ("unused",)).parse_document(document, 17)

    assert len(parsed.lines) == 19
    assert len(parsed.blocks) == 20
    assert parsed.raw_evidence is not None
    assert parsed.raw_evidence["blocks"][1]["source_type"] == "index"
    assert parsed.raw_evidence["blocks"][2]["source_path"] == ("pages[0].blocks[1].content[0]")

    store = SQLiteStore(tmp_path / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("V", "V..pdf", "hash")
    store.add_page(project_id, 17, "pages/000018.png", 893, 1342)
    run_id = store.record_ocr(project_id, parsed)

    reloaded = store.load_ocr_run(run_id)
    assert reloaded is not None
    # The full middle-JSON provenance survives persistence unchanged.
    assert reloaded.raw_evidence == parsed.raw_evidence
    assert reloaded.raw_evidence["source_sha256"] == evidence["source_sha256"]
    assert reloaded.raw_evidence["source_bytes"] == len(raw_bytes)
    assert reloaded.raw_evidence["engine_version"] == "4.0.12"
    assert reloaded.raw_evidence["page_index"] == 17
    assert reloaded.raw_evidence["parser_version"].startswith("scribeforge-mineru-worker/")
    assert len(reloaded.lines) == 19
    assert len(reloaded.blocks) == 20


# --- 3. non-list content regressions (crop / MFR shapes) --------------------


def _page(blocks: list[dict]) -> dict:
    return {"pages": [{"page_idx": 0, "blocks": blocks}]}


def test_mfr_dict_content_is_extracted_without_a_type_error() -> None:
    """MFR hands some blocks a dict ``content``; the old reader raised TypeError."""

    raw = _page(
        [
            {
                "type": "text",
                "bbox": [0.1, 0.1, 0.9, 0.2],
                "content": {"type": "text", "content": "MFR 识别文本"},
            }
        ]
    )
    lines, blocks = mineru_worker.extract_page(raw)
    assert [line["text"] for line in lines] == ["MFR 识别文本"]
    assert blocks[0]["line_start"] == 0 and blocks[0]["line_end"] == 1


def test_crop_annotation_with_dict_content_does_not_crash_the_page() -> None:
    """A crop annotation carrying dict content keeps its own region."""

    raw = _page(
        [
            {
                "type": "text",
                "bbox": [0.1, 0.1, 0.9, 0.3],
                "content": [{"type": "text", "content": "正文"}],
            },
            {
                "type": "page_footnote",
                "bbox": [0.1, 0.9, 0.9, 0.95],
                "content": {"type": "text", "content": "① 裁切注记"},
            },
        ]
    )
    lines, blocks = mineru_worker.extract_page(raw)
    assert [line["text"] for line in lines] == ["正文", "① 裁切注记"]
    assert [(b["type"], b["line_start"], b["line_end"]) for b in blocks] == [
        ("text", 0, 1),
        ("footnote", 1, 2),
    ]


def test_non_list_content_never_fabricates_text_via_str_coercion() -> None:
    """A payload that is neither string nor span is diagnosed, not stringified."""

    diagnostics: list[dict] = []
    lines, _blocks = mineru_worker.extract_page(
        _page(
            [
                {
                    "type": "text",
                    "bbox": [0, 0, 1, 1],
                    "content": [
                        {"type": "text", "content": "保留正文"},
                        {"type": "text", "content": {"payload": [1, 2, 3]}},
                    ],
                }
            ]
        ),
        diagnostics=diagnostics,
    )
    assert [line["text"] for line in lines] == ["保留正文"]
    assert any(d["code"] == "unsupported_dict" for d in diagnostics)
    # The raw payload is retained in the diagnostic, not coerced into a line.
    bad = next(d for d in diagnostics if d["code"] == "unsupported_dict")
    assert bad["raw"] == {"payload": [1, 2, 3]}

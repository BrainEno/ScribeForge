"""MinerU Middle JSON 2.0 ``content`` parsing regressions.

These tests exercise every branch of the ``content`` union: bare string, list
of inline spans, nested child blocks under ``list``/``index`` containers,
hyperlink spans with nested content, null content, unknown structures, and
blank/image-only pages.  Malformed and missing bboxes are also verified to be
diagnosed rather than faked as zero coordinates.

The same scenarios are also exercised in ``tests/test_worker_payloads.py`` as
part of the broader worker payload test suite; this file provides dedicated,
focused coverage of the MinerU content parsing behaviour.
"""

from __future__ import annotations

import json

import pytest

from scribeforge.workers import mineru_worker


def _page(blocks: list[dict]) -> dict:
    return {"pages": [{"page_idx": 0, "blocks": blocks}]}


def _texts(raw: dict) -> list[str]:
    lines, _blocks = mineru_worker.extract_page(raw)
    return [line["text"] for line in lines]


# --- 1. plain string -------------------------------------------------------


def test_content_string_is_extracted_as_one_line() -> None:
    """A leaf span whose ``content`` is a bare string is the happy path."""

    raw = _page(
        [
            {
                "type": "text",
                "bbox": [0.1, 0.1, 0.9, 0.2],
                "content": [{"type": "text", "content": "第一段"}],
            }
        ]
    )
    assert _texts(raw) == ["第一段"]


# --- 2. list ---------------------------------------------------------------


def test_content_list_is_walked_item_by_item() -> None:
    """A list of InlineSpans yields one line per span, in reading order."""

    raw = _page(
        [
            {
                "type": "text",
                "bbox": [0.1, 0.1, 0.9, 0.3],
                "content": [
                    {"type": "text", "content": "甲", "bbox": [0.1, 0.1, 0.9, 0.15]},
                    {"type": "text", "content": "乙", "bbox": [0.1, 0.15, 0.9, 0.2]},
                    {"type": "text", "content": "丙"},
                ],
            }
        ]
    )
    lines, _blocks = mineru_worker.extract_page(raw)
    assert [line["text"] for line in lines] == ["甲", "乙", "丙"]
    # Per-item geometry survives; the span without a box falls back to the block.
    assert lines[0]["box"] == pytest.approx([0.1, 0.1, 0.8, 0.05])
    assert lines[2]["box"] == pytest.approx([0.1, 0.1, 0.8, 0.2])


# --- 3. nested dict --------------------------------------------------------


def test_hyperlink_span_recurses_into_its_nested_spans() -> None:
    """``hyperlink.content`` is a list of spans, not a string."""

    raw = _page(
        [
            {
                "type": "text",
                "bbox": [0.1, 0.1, 0.9, 0.2],
                "content": [
                    {"type": "text", "content": "见"},
                    {
                        "type": "hyperlink",
                        "url": "https://example.org/a",
                        "content": [{"type": "text", "content": "附录"}],
                    },
                    {"type": "text", "content": "。"},
                ],
            }
        ]
    )
    assert _texts(raw) == ["见", "附录", "。"]


def test_index_container_walks_child_blocks_recursively() -> None:
    """The page-18 shape: an ``index`` block whose content is child blocks."""

    def toc_line(label: str, page: str) -> dict:
        return {
            "type": "text",
            "bbox": [0.1, 0.2, 0.9, 0.25],
            "content": [{"type": "text", "content": f"{label} .... {page}"}],
        }

    raw = _page(
        [
            {
                "type": "index",
                "bbox": [0.1, 0.1, 0.9, 0.6],
                "content": [
                    toc_line("第一回", "1"),
                    {
                        "type": "list",
                        "bbox": [0.1, 0.3, 0.9, 0.5],
                        "content": [toc_line("第二回", "17")],
                    },
                    toc_line("第三回", "42"),
                ],
            }
        ]
    )

    lines, blocks = mineru_worker.extract_page(raw)

    assert [line["text"] for line in lines] == [
        "第一回 .... 1",
        "第二回 .... 17",
        "第三回 .... 42",
    ]
    assert [(b["type"], b["line_start"], b["line_end"]) for b in blocks] == [
        ("text", 0, 0),  # index container: structural parent, no lines
        ("text", 0, 1),  # 第一回
        ("text", 1, 1),  # list container: structural parent, no lines
        ("text", 1, 2),  # 第二回
        ("text", 2, 3),  # 第三回
    ]


def test_nested_container_keeps_geometry_from_the_nearest_ancestor() -> None:
    """A span with no box inherits the box of the ancestor that reported one."""

    raw = _page(
        [
            {
                "type": "text",
                "bbox": [0.2, 0.3, 0.8, 0.5],
                "content": [
                    {
                        "type": "text",
                        "bbox": [0.2, 0.3, 0.8, 0.4],
                        "content": [{"type": "text", "content": "内层"}],
                    }
                ],
            }
        ]
    )
    lines, _blocks = mineru_worker.extract_page(raw)
    assert lines[0]["text"] == "内层"
    assert lines[0]["box"] == pytest.approx([0.2, 0.3, 0.6, 0.1])


# --- 4. null ---------------------------------------------------------------


def test_null_content_on_a_figure_keeps_the_region_without_text() -> None:
    """A figure with no caption is normal: keep the region, invent no text."""

    lines, blocks = mineru_worker.extract_page(
        _page([{"type": "image", "bbox": [0.1, 0.2, 0.9, 0.7], "content": None}])
    )
    assert lines == []
    assert [(b["type"], b["line_start"], b["line_end"]) for b in blocks] == [("figure", 0, 0)]


def test_null_content_on_a_text_block_produces_no_line() -> None:
    """A text block with nothing in it contributes no line, and no crash."""

    assert _texts(_page([{"type": "text", "bbox": [0, 0, 1, 1], "content": None}])) == []


# --- 5. unknown structure --------------------------------------------------


def test_unknown_content_structure_is_diagnosed_with_path_and_raw_value() -> None:
    """An unrecognised node is reported with its JSON path and raw value."""

    raw = _page(
        [
            {
                "type": "text",
                "bbox": [0.1, 0.1, 0.9, 0.2],
                "content": [
                    {"type": "text", "content": "有效正文"},
                    {"type": "text", "content": {"unexpected": "payload"}},
                ],
            }
        ]
    )
    diagnostics: list[dict] = []
    lines, _blocks = mineru_worker.extract_page(raw, diagnostics=diagnostics)

    assert [line["text"] for line in lines] == ["有效正文"]
    codes = [d["code"] for d in diagnostics]
    assert "unsupported_dict" in codes
    bad = next(d for d in diagnostics if d["code"] == "unsupported_dict")
    assert bad["path"] == "pages[0].blocks[0].content[1].content"
    assert bad["value_type"] == "object"
    assert bad["raw"] == {"unexpected": "payload"}  # the original value survives
    assert bad["severity"] == "error"


def test_unrecognised_span_type_is_reported_not_dropped() -> None:
    """The unknown span type is diagnosed, not coerced into the text layer."""

    raw = _page(
        [
            {
                "type": "text",
                "bbox": [0, 0, 1, 1],
                "content": [
                    {"type": "text", "content": "已知正文"},
                    {"type": "quantum_flux", "content": "正文"},
                ],
            }
        ]
    )
    diagnostics: list[dict] = []
    lines, _blocks = mineru_worker.extract_page(raw, diagnostics=diagnostics)

    assert [line["text"] for line in lines] == ["已知正文"]
    bad = next(d for d in diagnostics if d["code"] == "unknown_item_type")
    assert bad["path"] == "pages[0].blocks[0].content[1]"
    assert bad["raw"]["type"] == "quantum_flux"  # the original value survives


def test_block_content_string_is_extracted_not_coerced_from_other_types() -> None:
    """A bare string content is MinerU 4's leaf shape: extracted as one line."""

    lines, blocks = mineru_worker.extract_page(
        _page([{"type": "text", "bbox": [0, 0, 1, 1], "content": "bad"}])
    )
    assert [line["text"] for line in lines] == ["bad"]
    assert [(b["type"], b["line_start"], b["line_end"]) for b in blocks] == [("text", 0, 1)]


# --- 6. blank page ---------------------------------------------------------


def test_blank_page_yields_no_lines_and_no_error() -> None:
    lines, blocks = mineru_worker.extract_page(_page([]))
    assert lines == []
    assert blocks == []


def test_page_of_empty_text_blocks_yields_no_lines() -> None:
    raw = _page(
        [
            {"type": "text", "bbox": [0.1, 0.1, 0.9, 0.2], "content": []},
            {
                "type": "text",
                "bbox": [0.1, 0.3, 0.9, 0.4],
                "content": [{"type": "text", "content": ""}],
            },
        ]
    )
    assert _texts(raw) == []


# --- 7. image-only page ----------------------------------------------------


def test_image_only_page_keeps_regions_and_prints_no_text() -> None:
    """A page of plates has no text layer, but the regions remain evidence."""

    raw = _page(
        [
            {"type": "image", "bbox": [0.1, 0.1, 0.9, 0.45]},
            {"type": "image", "bbox": [0.1, 0.5, 0.9, 0.9]},
        ]
    )
    lines, blocks = mineru_worker.extract_page(raw)
    assert lines == []
    assert [b["type"] for b in blocks] == ["figure", "figure"]


def test_visual_payload_is_recognised_but_never_read_as_text() -> None:
    """Table HTML / image payloads are recognised shapes, not reader text."""

    raw = _page(
        [
            {
                "type": "table",
                "bbox": [0.1, 0.1, 0.9, 0.5],
                "content": [],
                "table_body": "<table><tr><td>不进文本层</td></tr></table>",
            },
            {
                "type": "image",
                "bbox": [0.1, 0.5, 0.9, 0.9],
                "content": [{"type": "image", "content": "not text"}],
            },
        ]
    )
    lines, blocks = mineru_worker.extract_page(raw)
    assert lines == []
    assert [b["type"] for b in blocks] == ["table", "figure"]


# --- 8. cover and table of contents ----------------------------------------


def test_cover_page_with_only_a_title_keeps_title_and_direction() -> None:
    raw = {
        "metadata": {"producer": {"name": "mineru", "version": "4.0.12"}},
        "pages": [
            {
                "page_idx": 0,
                "blocks": [
                    {
                        "type": "doc_title",
                        "bbox": [0.2, 0.3, 0.8, 0.4],
                        "content": [{"type": "text", "content": "西遊記", "styles": ["bold"]}],
                    }
                ],
            }
        ],
    }
    lines, blocks = mineru_worker.extract_page(raw)
    assert [line["text"] for line in lines] == ["西遊記"]
    assert blocks[0]["type"] == "title"
    assert lines[0]["tokens"] is None  # never fabricate token geometry


def test_table_of_contents_page_parses_without_type_error() -> None:
    """Regression for the exact page-18 failure: TOC as a recursive index."""

    raw = {
        "metadata": {"producer": {"name": "mineru", "version": "4.0.12"}},
        "pages": [
            {
                "page_idx": 17,
                "blocks": [
                    {
                        "type": "doc_title",
                        "bbox": [0.3, 0.05, 0.7, 0.1],
                        "content": [{"type": "text", "content": "目錄"}],
                    },
                    {
                        "type": "index",
                        "bbox": [0.1, 0.15, 0.9, 0.9],
                        "content": [
                            {
                                "type": "text",
                                "bbox": [0.1, 0.15 + i * 0.05, 0.9, 0.19 + i * 0.05],
                                "content": [
                                    {"type": "text", "content": f"第 {i + 1} 回 .... {i * 7 + 1}"}
                                ],
                            }
                            for i in range(12)
                        ],
                    },
                ],
            }
        ],
    }

    lines, blocks = mineru_worker.extract_page(raw)  # must not raise

    assert len(lines) == 13
    assert lines[0]["text"] == "目錄"
    assert lines[1]["text"] == "第 1 回 .... 1"
    assert lines[-1]["text"] == "第 12 回 .... 78"
    assert [(b["type"], b["line_start"], b["line_end"]) for b in blocks] == [
        ("title", 0, 1),
        ("text", 1, 1),  # index container
        *[("text", i, i + 1) for i in range(1, 13)],  # 12 entries
    ]


# --- 9. headings mixed with body -------------------------------------------


def test_heading_and_body_blocks_keep_their_own_labels_and_ranges() -> None:
    raw = _page(
        [
            {
                "type": "paragraph_title",
                "bbox": [0.1, 0.1, 0.9, 0.15],
                "content": [{"type": "text", "content": "第一回"}],
            },
            {
                "type": "text",
                "bbox": [0.1, 0.2, 0.9, 0.5],
                "content": [
                    {"type": "text", "content": "灵根育孕源流出"},
                    {"type": "text", "content": "心性修持大道生"},
                ],
            },
            {
                "type": "page_footnote",
                "bbox": [0.1, 0.9, 0.9, 0.95],
                "content": [{"type": "text", "content": "① 旧本作「源流」"}],
            },
        ]
    )
    lines, blocks = mineru_worker.extract_page(raw)
    assert [line["text"] for line in lines] == [
        "第一回",
        "灵根育孕源流出",
        "心性修持大道生",
        "① 旧本作「源流」",
    ]
    assert [(b["type"], b["line_start"], b["line_end"]) for b in blocks] == [
        ("title", 0, 1),
        ("text", 1, 3),
        ("footnote", 3, 4),
    ]


# --- 10. tables and multi-column layout ------------------------------------


def test_table_caption_is_text_while_table_body_is_not() -> None:
    raw = _page(
        [
            {
                "type": "table",
                "bbox": [0.05, 0.1, 0.45, 0.6],
                "content": [
                    {
                        "type": "table_caption",
                        "content": [{"type": "text", "content": "表一 戰績"}],
                    },
                    {"type": "table_body", "content": "<table><tr><td>甲</td></tr></table>"},
                ],
            }
        ]
    )
    lines, blocks = mineru_worker.extract_page(raw)
    assert [line["text"] for line in lines] == ["表一 戰績"]
    assert [(b["type"], b["line_start"], b["line_end"]) for b in blocks] == [
        ("table", 0, 0),
        ("text", 0, 1),
    ]


def test_two_columns_keep_reading_order_and_independent_ranges() -> None:
    """Column blocks stay separate so downstream column pairing still works."""

    raw = _page(
        [
            {
                "type": "text",
                "bbox": [0.55, 0.1, 0.95, 0.5],
                "content": [
                    {"type": "text", "content": "右欄甲"},
                    {"type": "text", "content": "右欄乙"},
                ],
            },
            {
                "type": "text",
                "bbox": [0.05, 0.1, 0.45, 0.5],
                "content": [{"type": "text", "content": "左欄甲"}],
            },
        ]
    )
    lines, blocks = mineru_worker.extract_page(raw)
    assert [line["text"] for line in lines] == ["右欄甲", "右欄乙", "左欄甲"]
    assert [(b["line_start"], b["line_end"]) for b in blocks] == [(0, 2), (2, 3)]
    assert lines[0]["box"][0] == pytest.approx(0.55)
    assert lines[2]["box"][0] == pytest.approx(0.05)


# --- 11. missing / malformed bbox -----------------------------------------


def test_missing_bbox_is_not_faked_as_zero_coordinates() -> None:
    """A block without a bbox is diagnosed; geometry is marked missing."""

    diagnostics: list[dict] = []
    lines, blocks = mineru_worker.extract_page(
        _page([{"type": "text", "content": [{"type": "text", "content": "无bbox"}]}]),
        diagnostics=diagnostics,
    )
    assert [line["text"] for line in lines] == ["无bbox"]
    assert len(blocks) == 1
    # The placeholder box is present but flagged as missing.
    assert blocks[0]["box"] == [0.0, 0.0, 0.0, 0.0]
    assert blocks[0]["bbox_missing"] is True
    # A diagnostic was emitted.
    assert any(d["code"] == "missing_bbox" for d in diagnostics)


def test_malformed_bbox_is_diagnosed_not_coerced() -> None:
    """A bbox with wrong length is diagnosed; geometry is marked missing."""

    diagnostics: list[dict] = []
    lines, blocks = mineru_worker.extract_page(
        _page(
            [
                {
                    "type": "text",
                    "bbox": [0.1, 0.2],  # wrong length: only 2 elements
                    "content": [{"type": "text", "content": "坏bbox"}],
                }
            ]
        ),
        diagnostics=diagnostics,
    )
    assert [line["text"] for line in lines] == ["坏bbox"]
    assert len(blocks) == 1
    assert blocks[0]["bbox_missing"] is True
    assert any(d["code"] == "malformed_bbox" for d in diagnostics)


def test_non_list_bbox_is_diagnosed() -> None:
    """A bbox that is not a list (e.g. a string) is diagnosed as malformed."""

    diagnostics: list[dict] = []
    lines, blocks = mineru_worker.extract_page(
        _page(
            [
                {
                    "type": "text",
                    "bbox": "not-a-list",
                    "content": [{"type": "text", "content": "非列表bbox"}],
                }
            ]
        ),
        diagnostics=diagnostics,
    )
    assert [line["text"] for line in lines] == ["非列表bbox"]
    assert len(blocks) == 1
    assert blocks[0]["bbox_missing"] is True
    assert any(d["code"] == "malformed_bbox" for d in diagnostics)


# --- 12. error diagnostics survive JSON serialisation ----------------------


def test_error_message_round_trips_through_json_serialisation() -> None:
    """The structured diagnostic must survive being logged as JSON text."""

    raw = _page(
        [
            {
                "type": "text",
                "bbox": [0, 0, 1, 1],
                "content": [{"type": "text", "content": {"k": "中"}}],
            }
        ]
    )
    diagnostics: list[dict] = []
    mineru_worker.extract_page(raw, diagnostics=diagnostics)
    assert diagnostics
    blob = json.dumps({"diagnostics": diagnostics}, ensure_ascii=False)
    assert "中" in blob
    assert "pages[0].blocks[0].content[0].content" in blob

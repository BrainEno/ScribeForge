import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scribeforge.workers import mineru_worker, paddle_vl_worker, paddle_worker, protocol


def test_mineru_extract_lines_reads_middle_json_blocks() -> None:
    raw = {
        "metadata": {"producer": {"name": "mineru", "version": "4.0.12"}},
        "pages": [
            {
                "page_idx": 0,
                "blocks": [
                    {
                        "type": "text",
                        "bbox": [0.1, 0.2, 0.4, 0.25],
                        "content": [{"type": "text", "content": "第一行"}],
                    },
                    {
                        "type": "page_footnote",
                        "bbox": [0.2, 0.8, 0.5, 0.85],
                        "content": [
                            {"type": "text", "content": "① 脚注"},
                            {"type": "text", "content": "续行"},
                        ],
                    },
                ],
            }
        ],
    }

    lines = mineru_worker.extract_lines(raw)

    assert [line["text"] for line in lines] == ["第一行", "① 脚注", "续行"]
    assert lines[0]["box"][:2] == [0.1, 0.2]
    assert lines[0]["box"][2] == pytest.approx(0.3)
    assert lines[0]["box"][3] == pytest.approx(0.05)
    assert lines[1]["box"][:2] == [0.2, 0.8]
    assert lines[1]["box"][2] == pytest.approx(0.3)


def test_mineru_extract_lines_rejects_bad_payloads() -> None:
    with pytest.raises(TypeError):
        mineru_worker.extract_lines([])
    with pytest.raises(ValueError, match="pages"):
        mineru_worker.extract_lines({"pages": []})
    # MinerU 4 can emit a plain string for a leaf block: valid evidence, not a
    # schema violation. It extracts as one line instead of failing the page.
    assert mineru_worker.extract_lines(
        {"pages": [{"blocks": [{"bbox": [0, 0, 1, 1], "content": "bad"}]}]}
    ) == [
        {
            "text": "bad",
            "box": [0.0, 0.0, 1.0, 1.0],
            "tokens": None,
            "reading_order": 0,
            "source_path": "pages[0].blocks[0].content",
            "source_paths": ["pages[0].blocks[0].content"],
        }
    ]
    assert (
        mineru_worker.extract_lines(
            {"pages": [{"blocks": [{"bbox": [0, 0, 1, 1], "content": []}]}]}
        )
        == []
    )
    with pytest.raises(ValueError, match="bbox"):
        mineru_worker.extract_lines(
            {
                "pages": [
                    {
                        "blocks": [
                            {
                                "bbox": [0, 0, 1],
                                "content": [{"type": "text", "content": "x"}],
                            }
                        ]
                    }
                ]
            }
        )


def test_mineru_main_emits_worker_contract(monkeypatch, capsys, tmp_path: Path) -> None:
    raw = {
        "metadata": {"producer": {"name": "mineru", "version": "4.0.12"}},
        "pages": [
            {
                "page_idx": 0,
                "blocks": [
                    {
                        "type": "text",
                        "bbox": [0.1, 0.2, 0.4, 0.25],
                        "content": [{"type": "text", "content": "乌鸦"}],
                    }
                ],
            }
        ],
    }

    run_kwargs = {}

    def fake_run(argv, **kwargs):
        run_kwargs.update(kwargs)
        output = Path(argv[argv.index("-o") + 1])
        (output / "page.json").write_text(json.dumps(raw), encoding="utf-8")
        return SimpleNamespace(returncode=0)

    image = tmp_path / "page.png"
    image.write_bytes(b"x")
    monkeypatch.setattr(protocol.subprocess, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["mineru-worker", "--image", str(image), "--page-index", "3"])

    mineru_worker.main()

    emitted = json.loads(capsys.readouterr().out)
    assert emitted["engine"] == "mineru"
    assert emitted["engine_version"] == "4.0.12"
    assert emitted["page_index"] == 3
    assert emitted["lines"][0]["text"] == "乌鸦"
    assert run_kwargs["stdout"] is sys.stderr
    assert run_kwargs["stderr"] is sys.stderr
    assert "capture_output" not in run_kwargs


def test_paddle_extract_lines_maps_confidence_and_geometry() -> None:
    raw = [
        {
            "width": 1000,
            "height": 2000,
            "rec_texts": ["乌鸦"],
            "rec_scores": [0.97],
            "rec_polys": [[[100, 200], [300, 200], [300, 260], [100, 260]]],
            "text_word": [["乌", "鸦"]],
            "text_word_boxes": [[[100, 200, 200, 260], [200, 200, 300, 260]]],
        }
    ]

    lines = paddle_worker.extract_lines(raw)

    assert lines[0]["text"] == "乌鸦"
    assert lines[0]["confidence"] == 0.97
    assert lines[0]["box"] == [0.1, 0.1, 0.2, 0.03]
    assert lines[0]["tokens"] == [
        {"text": "乌", "box": [0.1, 0.1, 0.1, 0.03]},
        {"text": "鸦", "box": [0.2, 0.1, 0.1, 0.03]},
    ]


def test_paddle_vl_reports_region_confidence_without_fabricating_tokens() -> None:
    lines, _blocks, _direction = paddle_vl_worker.extract_page(
        {"blocks": [{"type": "text", "bbox": [10, 20, 50, 40], "text": "乌鸦", "score": 0.42}]},
        width=100,
        height=100,
    )

    assert lines[0]["box"] == pytest.approx([0.1, 0.2, 0.4, 0.2])
    assert lines[0]["confidence"] == pytest.approx(0.42)
    assert lines[0]["tokens"] is None


def test_paddle_extract_lines_rejects_invalid_arrays() -> None:
    with pytest.raises(TypeError):
        paddle_worker.extract_lines("bad")
    with pytest.raises(TypeError, match="must be lists"):
        paddle_worker.extract_lines({"rec_texts": None, "rec_scores": [], "rec_polys": []})
    with pytest.raises(ValueError, match="inconsistent lengths"):
        paddle_worker.extract_lines({"rec_texts": ["x"], "rec_scores": [], "rec_polys": []})
    with pytest.raises(TypeError, match="polygon"):
        paddle_worker.extract_lines({"rec_texts": ["x"], "rec_scores": [0.9], "rec_polys": ["bad"]})


def test_paddle_extract_lines_uses_image_size_when_result_omits_it() -> None:
    raw = {
        "rec_texts": ["问"],
        "rec_scores": [0.91],
        "rec_polys": [[[10, 20], [20, 20], [20, 30], [10, 30]]],
    }

    lines = paddle_worker.extract_lines(raw, image_size=(100, 200))

    assert lines[0]["box"] == [0.1, 0.1, 0.1, 0.05]
    assert lines[0]["tokens"] is None


def test_paddle_extract_lines_rejects_unknown_page_size() -> None:
    with pytest.raises(ValueError, match="dimensions"):
        paddle_worker.extract_lines(
            {
                "rec_texts": ["问"],
                "rec_scores": [0.9],
                "rec_polys": [[[0, 0], [1, 0], [1, 1], [0, 1]]],
            }
        )


def test_paddle_main_writes_contract_from_saved_result(monkeypatch, capsys, tmp_path: Path) -> None:
    raw = {
        "version": "3.5.0",
        "rec_texts": ["问字"],
        "rec_scores": [0.91],
        "rec_polys": [[[10, 20], [30, 20], [30, 30], [10, 30]]],
        "text_word": [["问", "字"]],
        "text_word_boxes": [[[10, 20, 20, 30], [20, 20, 30, 30]]],
    }

    def fake_run(argv, **kwargs):
        output = Path(argv[argv.index("--save_path") + 1])
        (output / "page_res.json").write_text(json.dumps(raw), encoding="utf-8")
        return SimpleNamespace(returncode=0)

    image = tmp_path / "page.png"
    image.write_bytes(b"x")
    monkeypatch.setattr(protocol.subprocess, "run", fake_run)
    monkeypatch.setattr(paddle_worker, "_image_size", lambda path: (100, 200))
    monkeypatch.setattr(sys, "argv", ["paddle-worker", "--image", str(image), "--page-index", "5"])

    paddle_worker.main()

    emitted = json.loads(capsys.readouterr().out)
    assert emitted["engine"] == "paddleocr"
    assert emitted["engine_version"] == "3.5.0"
    assert emitted["page_index"] == 5
    assert emitted["lines"][0]["text"] == "问字"
    assert emitted["lines"][0]["box"] == [0.1, 0.1, 0.2, 0.05]
    assert emitted["lines"][0]["confidence"] == 0.91
    assert emitted["lines"][0]["tokens"] == [
        {"text": "问", "box": [0.1, 0.1, 0.1, 0.05]},
        {"text": "字", "box": [0.2, 0.1, 0.1, 0.05]},
    ]


def test_mineru_extract_lines_clamps_block_boxes_to_the_page() -> None:
    """MinerU block bboxes can touch or spill past the page edge.

    Normalized middle-JSON geometry that exceeds 0..1 or uses a box taller than
    the remaining page must clamp into a constructible normalized box rather
    than failing the page.
    """

    from scribeforge.domain.ocr import BoundingBox

    raw = {
        "pages": [
            {
                "blocks": [
                    {
                        "type": "text",
                        "bbox": [0.9, 0.95, 1.02, 1.01],
                        "content": [{"type": "text", "content": "边界"}],
                    },
                    {
                        "type": "text",
                        "bbox": [-0.01, -0.02, 0.5, 0.1],
                        "content": [{"type": "text", "content": "左上"}],
                    },
                ]
            }
        ]
    }

    lines = mineru_worker.extract_lines(raw)

    assert [line["text"] for line in lines] == ["边界", "左上"]
    for line in lines:
        BoundingBox(*line["box"])  # must not raise
        x, y, width, height = line["box"]
        assert x >= 0.0 and y >= 0.0
        assert x + width <= 1.0
        assert y + height <= 1.0


def test_mineru_extract_page_reports_block_labels_and_ranges() -> None:
    """Block labels and line ranges must survive into contract v2.

    This is the evidence the furniture filter, chapter detection and review-crop
    sizing depend on; flattening blocks away loses all of it.
    """

    raw = {
        "pages": [
            {
                "blocks": [
                    {
                        "type": "page_header",
                        "bbox": [0.8, 0.02, 0.9, 0.05],
                        "content": [{"type": "text", "content": "V."}],
                    },
                    {
                        "type": "title",
                        "bbox": [0.1, 0.1, 0.5, 0.16],
                        "content": [{"type": "text", "content": "第 一 章"}],
                    },
                    {
                        "type": "text",
                        "bbox": [0.1, 0.2, 0.9, 0.4],
                        "content": [
                            {"type": "text", "content": "正文一"},
                            {"type": "text", "content": "正文二"},
                        ],
                    },
                    {
                        "type": "page_footnote",
                        "bbox": [0.1, 0.9, 0.9, 0.95],
                        "content": [{"type": "text", "content": "① 脚注"}],
                    },
                    {"type": "image", "bbox": [0.1, 0.5, 0.9, 0.8], "content": []},
                ]
            }
        ]
    }

    lines, blocks = mineru_worker.extract_page(raw)

    assert [line["text"] for line in lines] == ["V.", "第 一 章", "正文一", "正文二", "① 脚注"]
    assert [(b["type"], b["line_start"], b["line_end"]) for b in blocks] == [
        ("header", 0, 1),
        ("title", 1, 2),
        ("text", 2, 4),
        ("footnote", 4, 5),
        ("figure", 5, 5),
    ]
    # The image region survives without claiming to cover any text line.
    assert blocks[-1]["line_start"] == blocks[-1]["line_end"]


def test_mineru_extract_page_uses_item_bbox_and_score() -> None:
    """Per-item bbox and score give real line geometry and confidence."""

    raw = {
        "pages": [
            {
                "blocks": [
                    {
                        "type": "text",
                        "bbox": [0.1, 0.2, 0.9, 0.4],
                        "content": [
                            {
                                "type": "text",
                                "content": "甲",
                                "bbox": [0.1, 0.2, 0.9, 0.25],
                                "score": 0.42,
                            },
                            {"type": "text", "content": "乙"},
                        ],
                    }
                ]
            }
        ]
    }

    lines, _ = mineru_worker.extract_page(raw)

    assert lines[0]["box"] == pytest.approx([0.1, 0.2, 0.8, 0.05])
    assert lines[0]["confidence"] == pytest.approx(0.42)
    assert lines[0]["tokens"] is None
    assert lines[1]["tokens"] is None
    # No score reported: absence stays absent rather than becoming a fake value.
    assert "confidence" not in lines[1]
    # Falling back to the block box is explicit, not invented geometry.
    assert lines[1]["box"] == pytest.approx([0.1, 0.2, 0.8, 0.2])


def test_mineru_main_emits_contract_v2(monkeypatch, capsys, tmp_path: Path) -> None:
    raw = {
        "metadata": {"producer": {"name": "mineru", "version": "4.1.0"}},
        "pages": [
            {
                "blocks": [
                    {
                        "type": "title",
                        "bbox": [0.1, 0.1, 0.5, 0.2],
                        "content": [{"type": "text", "content": "第 一 章"}],
                    }
                ]
            }
        ],
    }
    image = tmp_path / "page.png"
    image.write_bytes(b"fixture")

    def fake_run(*args, **kwargs):
        output_dir = Path(args[0][4])
        (output_dir / "page.json").write_text(json.dumps(raw), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(protocol.subprocess, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["mineru-worker", "--image", str(image), "--page-index", "3"])

    mineru_worker.main()

    emitted = json.loads(capsys.readouterr().out)
    assert emitted["schema_version"] == 2
    assert emitted["blocks"][0]["type"] == "title"
    assert emitted["lines"][0]["tokens"] is None


def test_paddle_worker_reports_no_blocks_without_layout_output() -> None:
    """The plain PP-OCR path must not claim layout evidence it does not have."""

    raw = {
        "rec_texts": ["正文"],
        "rec_scores": [0.99],
        "rec_polys": [[[0, 0], [10, 0], [10, 10], [0, 10]]],
        "width": 100,
        "height": 100,
    }

    assert paddle_worker._layout_blocks(raw) == []


def test_paddle_worker_maps_ppstructure_layout_labels() -> None:
    raw = {
        "layout_det_res": [
            {"label": "title", "bbox": [0.1, 0.1, 0.5, 0.2]},
            {"label": "figure", "bbox": [0.1, 0.3, 0.9, 0.6]},
        ]
    }

    lines = [
        {"box": [0.15, 0.12, 0.10, 0.03]},
        {"box": [0.20, 0.35, 0.20, 0.05]},
    ]
    blocks = paddle_worker._layout_blocks(raw, lines)

    assert [block["type"] for block in blocks] == ["title", "figure"]
    assert [(block["line_start"], block["line_end"]) for block in blocks] == [(0, 1), (1, 2)]
    assert blocks[0]["box"] == pytest.approx([0.1, 0.1, 0.4, 0.1])


def test_mineru_preserves_textless_figures_and_tables_without_fabricating_text() -> None:
    raw = {
        "pages": [
            {
                "blocks": [
                    {"type": "image", "bbox": [0.1, 0.2, 0.5, 0.6]},
                    {"type": "table", "bbox": [0.2, 0.3, 0.6, 0.7], "content": []},
                    {
                        "type": "paragraph",
                        "bbox": [0, 0, 1, 1],
                        "content": [{"type": "text", "content": "caption"}],
                    },
                    {
                        "type": "image",
                        "bbox": [0.3, 0.3, 0.4, 0.4],
                        "content": [{"type": "image", "content": "not text"}],
                    },
                ]
            }
        ]
    }
    lines, blocks = mineru_worker.extract_page(raw)
    assert [line["text"] for line in lines] == ["caption"]
    assert [(block["type"], block["line_start"], block["line_end"]) for block in blocks] == [
        ("figure", 0, 0),
        ("table", 0, 0),
        ("text", 0, 1),
        ("figure", 1, 1),
    ]


def test_mineru_textless_figure_without_box_fails_loudly() -> None:
    with pytest.raises(ValueError, match="bbox"):
        mineru_worker.extract_page({"pages": [{"blocks": [{"type": "image"}]}]})

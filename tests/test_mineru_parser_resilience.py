"""Synthetic schema regressions, not a substitute for real MinerU output."""

import json
import sys
from pathlib import Path

import pytest

from scribeforge.workers import mineru_worker


def page(content, kind="text"):
    return {
        "pages": [{"blocks": [{"type": kind, "bbox": [0.1, 0.1, 0.9, 0.3], "content": content}]}]
    }


def test_nested_index_text_block_joins_spans_without_losing_order():
    raw = page(
        [
            {
                "type": "text",
                "bbox": [0.1, 0.1, 0.9, 0.2],
                "content": [
                    {"type": "text", "content": "目录"},
                    {"type": "hyperlink", "content": [{"type": "text", "content": "第一章"}]},
                ],
            }
        ],
        "index",
    )
    lines, blocks = mineru_worker.extract_page(raw)
    assert [line["text"] for line in lines] == ["目录第一章"]
    assert blocks[0]["type"] == "text"


@pytest.mark.parametrize(
    "content", [None, 42, {"unexpected": "value"}, [{"type": "unknown", "content": "x"}]]
)
def test_unknown_nested_content_fails_closed(content):
    with pytest.raises(mineru_worker.MinerUStructureError, match="content"):
        mineru_worker.extract_page(page([{"type": "text", "content": content}]))


def test_visual_payload_is_not_silently_lost():
    with pytest.raises(mineru_worker.MinerUStructureError, match="table_body"):
        mineru_worker.extract_page(
            page([{"type": "table_body", "content": "<table>data</table>"}], "table")
        )
    lines, blocks = mineru_worker.extract_page(page(None, "image"))
    assert not lines and blocks[0]["type"] == "figure"


def test_failure_retains_original_json_bytes(monkeypatch, tmp_path: Path):
    raw = json.dumps(page([{"type": "text", "content": 17}]), ensure_ascii=False).encode()

    def fake_run(command):
        (Path(command[command.index("-o") + 1]) / "page.json").write_bytes(raw)

    evidence = tmp_path / "evidence"
    evidence.mkdir()
    monkeypatch.setattr(mineru_worker, "run_engine_command", fake_run)
    monkeypatch.setattr(mineru_worker, "mkdtemp", lambda **kwargs: str(evidence))
    monkeypatch.setattr(sys, "argv", ["worker", "--image", "page.png", "--page-index", "17"])
    with pytest.raises(RuntimeError, match="page_index=17.*sha256="):
        mineru_worker.main()
    assert (evidence / "middle.json").read_bytes() == raw


def test_null_text_block_fails_but_blank_page_is_valid():
    with pytest.raises(mineru_worker.MinerUStructureError, match="missing text"):
        mineru_worker.extract_page(page(None))
    assert mineru_worker.extract_page({"pages": [{"blocks": []}]}) == ([], [])


def test_empty_text_does_not_create_a_false_alignment():
    from scribeforge.domain.alignment import AlignmentStatus, align_pages
    from scribeforge.domain.ocr import BoundingBox, OCRLine, PageOCRResult

    box = BoundingBox(0.1, 0.1, 0.8, 0.05)
    left = PageOCRResult(0, "mineru", "test", (OCRLine("", box),))
    right = PageOCRResult(0, "paddleocr", "test", (OCRLine("", box),))
    aligned = align_pages(left, right)
    assert len(aligned.pairs) == 2
    assert all(pair.status is AlignmentStatus.UNMATCHED for pair in aligned.pairs)

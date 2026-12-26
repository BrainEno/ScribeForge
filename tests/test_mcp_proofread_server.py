from __future__ import annotations

import base64
import io
import json
from pathlib import Path

from PIL import Image

from scribeforge.cli import run as cli_run
from scribeforge.domain.alignment import (
    AlignmentConflict,
    ConflictKind,
    LineAlignment,
    PageAlignment,
)
from scribeforge.domain.ocr import BoundingBox, OCRLine, OCRToken, PageOCRResult
from scribeforge.domain.risk import PairRisk, ReviewCandidate, RiskReason
from scribeforge.mcp_server import (
    MCP_PROTOCOL_VERSION,
    SERVER_NAME,
    ScribeForgeProofreadMCPServer,
    opencode_mcp_config,
)
from scribeforge.pipeline.adjudication import adjudicate_verification, review_queue
from scribeforge.storage.sqlite import SQLiteStore


def _line(text: str, y: float) -> OCRLine:
    box = BoundingBox(0.1, y, 0.7, 0.06)
    return OCRLine(text, box, (OCRToken(text, 0.9, box),))


def _build_demo_store(tmp_path: Path) -> tuple[Path, SQLiteStore, int]:
    """Create a 3-page project with repeated punctuation patterns and a unique OCR conflict."""

    store_dir = tmp_path / "demo.scribeforge"
    pages_dir = store_dir / "pages"
    pages_dir.mkdir(parents=True)

    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("V-Demo", "v-demo.pdf", "deadbeef")

    # Pages 0 and 1 share an identical single-conflict pattern ("入" vs "人") plus clean context.
    for page_index in (0, 1):
        img_rel = f"pages/{page_index}.png"
        img = Image.new("RGB", (600, 800), color=(248, 246, 240))
        img.save(store_dir / img_rel)
        store.add_page(project_id, page_index, img_rel, 600, 800)

        primary_lines = (
            _line("前文段落第一行。", 0.10),
            _line("这群入站在码头边。", 0.25),
            _line("后文段落第三行。", 0.40),
        )
        secondary_lines = (
            _line("前文段落第一行。", 0.10),
            _line("这群人站在码头边。", 0.25),
            _line("后文段落第三行。", 0.40),
        )
        primary_id = store.record_ocr(
            project_id, PageOCRResult(page_index, "mineru", "1.0", primary_lines)
        )
        secondary_id = store.record_ocr(
            project_id, PageOCRResult(page_index, "paddleocr", "1.0", secondary_lines)
        )
        alignment = PageAlignment(
            page_index,
            "mineru",
            "paddleocr",
            (
                LineAlignment(0, 0, 1.0, 0.0, ()),
                LineAlignment(
                    1,
                    1,
                    0.88,
                    0.0,
                    (AlignmentConflict(ConflictKind.SUBSTITUTION, "入", "人", 2, 3, 2, 3),),
                ),
                LineAlignment(2, 2, 1.0, 0.0, ()),
            ),
        )
        risks = (
            PairRisk(0, 0.0, ()),
            PairRisk(1, 0.45, (RiskReason.TEXT_DISAGREEMENT,)),
            PairRisk(2, 0.0, ()),
        )
        candidates = (
            ReviewCandidate(
                page_index,
                1,
                0.45,
                (RiskReason.TEXT_DISAGREEMENT,),
                BoundingBox(0.1, 0.25, 0.7, 0.06),
            ),
        )
        ver_id = store.record_verification(primary_id, secondary_id, alignment, risks, candidates)
        adjudicate_verification(store, project_id, ver_id)

    # Page 2 has a unique literary OCR conflict ("乌鸦" vs "乌雅") for single/batch & guardrail tests.
    img2_rel = "pages/2.png"
    Image.new("RGB", (600, 800), color=(240, 240, 240)).save(store_dir / img2_rel)
    store.add_page(project_id, 2, img2_rel, 600, 800)
    p2 = store.record_ocr(
        project_id,
        PageOCRResult(
            2,
            "mineru",
            "1.0",
            (_line("夜色降临在港口。", 0.15), _line("一只黑色的乌鸦飞过屋顶。", 0.30)),
        ),
    )
    s2 = store.record_ocr(
        project_id,
        PageOCRResult(
            2,
            "paddleocr",
            "1.0",
            (_line("夜色降临在港口。", 0.15), _line("一只黑色的乌雅飞过屋顶。", 0.30)),
        ),
    )
    align2 = PageAlignment(
        2,
        "mineru",
        "paddleocr",
        (
            LineAlignment(0, 0, 1.0, 0.0, ()),
            LineAlignment(
                1,
                1,
                0.91,
                0.0,
                (AlignmentConflict(ConflictKind.SUBSTITUTION, "鸦", "雅", 6, 7, 6, 7),),
            ),
        ),
    )
    risks2 = (
        PairRisk(0, 0.0, ()),
        PairRisk(1, 0.55, (RiskReason.TEXT_DISAGREEMENT,)),
    )
    cand2 = (
        ReviewCandidate(
            2,
            1,
            0.55,
            (RiskReason.TEXT_DISAGREEMENT,),
            BoundingBox(0.1, 0.30, 0.7, 0.06),
        ),
    )
    ver2 = store.record_verification(p2, s2, align2, risks2, cand2)
    adjudicate_verification(store, project_id, ver2)

    return store_dir, store, project_id


def test_mcp_stdio_handshake_and_error_handling(tmp_path: Path) -> None:
    store_dir, _, _ = _build_demo_store(tmp_path)
    server = ScribeForgeProofreadMCPServer(store_dir)

    requests = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "nonexistent/method"}),
            "{invalid-json",
        ]
    )
    stdout = io.StringIO()
    exit_code = server.serve_stdio(stdin=io.StringIO(requests + "\n"), stdout=stdout)
    assert exit_code == 0

    responses = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
    assert len(responses) == 5

    init_resp = responses[0]
    assert init_resp["id"] == 1
    assert init_resp["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert init_resp["result"]["serverInfo"]["name"] == SERVER_NAME

    assert responses[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}

    tool_names = [t["name"] for t in responses[2]["result"]["tools"]]
    assert len(tool_names) == 7
    assert "scribeforge_project_summary" in tool_names
    assert "scribeforge_get_review_crop_image" in tool_names
    assert "scribeforge_apply_pattern_decision" in tool_names

    assert responses[3]["id"] == 4
    assert responses[3]["error"]["code"] == -32601

    assert responses[4]["error"]["code"] == -32700


def test_summary_and_repeated_pattern_batch_resolve(tmp_path: Path) -> None:
    store_dir, store, project_id = _build_demo_store(tmp_path)
    server = ScribeForgeProofreadMCPServer(store_dir)

    summary_res = server.call_tool("scribeforge_project_summary", {})
    summary = json.loads(summary_res["content"][0]["text"])
    assert summary["unresolved_review_items"] == 3
    assert summary["top_repeated_patterns"][0]["primary_text"] == "入"
    assert summary["top_repeated_patterns"][0]["secondary_text"] == "人"
    assert summary["top_repeated_patterns"][0]["occurrences"] == 2

    patterns_res = server.call_tool("scribeforge_list_repeated_patterns", {"min_occurrences": 2})
    patterns = json.loads(patterns_res["content"][0]["text"])
    assert len(patterns["patterns"]) == 1
    assert patterns["patterns"][0]["occurrences"] == 2

    # Dry-run must not write any decisions.
    dry_res = server.call_tool(
        "scribeforge_apply_pattern_decision",
        {
            "kind": "substitution",
            "primary_text": "入",
            "secondary_text": "人",
            "choice": "secondary",
            "dry_run": True,
            "agent_name": "opencode-qwen",
        },
    )
    dry_payload = json.loads(dry_res["content"][0]["text"])
    assert dry_payload["dry_run"] is True
    assert dry_payload["matched_count"] == 2
    assert len(review_queue(store, project_id)) == 3

    # Actual apply resolves both pages 0 and 1 and tags actor='vlm' + mcp_agent provenance.
    apply_res = server.call_tool(
        "scribeforge_apply_pattern_decision",
        {
            "kind": "substitution",
            "primary_text": "入",
            "secondary_text": "人",
            "choice": "secondary",
            "dry_run": False,
            "agent_name": "opencode-qwen",
            "rationale": "contextually '人' (people), not '入'",
        },
    )
    apply_payload = json.loads(apply_res["content"][0]["text"])
    assert apply_payload["applied_count"] == 2
    assert len(review_queue(store, project_id)) == 1

    dec0 = store.latest_decision(project_id, 0, 1)
    assert dec0 is not None
    assert dec0.selected_text == "这群人站在码头边。"
    assert dec0.actor == "vlm"
    assert "mcp_agent:opencode-qwen" in dec0.evidence_refs


def test_next_batch_context_and_crop_image_block(tmp_path: Path) -> None:
    store_dir, _, _ = _build_demo_store(tmp_path)
    server = ScribeForgeProofreadMCPServer(store_dir)

    batch_res = server.call_tool(
        "scribeforge_next_review_batch",
        {"limit": 5, "include_context": True},
    )
    batch = json.loads(batch_res["content"][0]["text"])
    assert batch["returned"] == 3
    by_page = {item["page_index"]: item for item in batch["items"]}
    assert set(by_page) == {0, 1, 2}
    item0 = by_page[0]
    assert item0["pair_index"] == 1
    assert item0["review_token"]
    assert "context" in item0
    assert item0["context"]["before"] == ["前文段落第一行。"]

    crop_res = server.call_tool(
        "scribeforge_get_review_crop_image",
        {"page_index": 2, "pair_index": 1, "scale": 2},
    )
    content = crop_res["content"]
    assert len(content) == 2
    assert content[0]["type"] == "image"
    assert content[0]["mimeType"] == "image/png"
    raw_png = base64.b64decode(content[0]["data"])
    with Image.open(io.BytesIO(raw_png)) as cropped:
        assert cropped.format == "PNG"
        assert cropped.width > 100
        assert cropped.height > 20
    meta = json.loads(content[1]["text"])
    assert meta["page_index"] == 2
    assert meta["pair_index"] == 1


def test_anti_hallucination_guardrails_and_batch_submit(tmp_path: Path) -> None:
    store_dir, store, project_id = _build_demo_store(tmp_path)
    server = ScribeForgeProofreadMCPServer(store_dir)

    # 1. Reject blank custom text.
    resp_blank = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "scribeforge_submit_review_decision",
                "arguments": {
                    "page_index": 2,
                    "pair_index": 1,
                    "choice": "custom",
                    "custom_text": "   ",
                    "agent_name": "opencode",
                },
            },
        }
    )
    assert resp_blank is not None
    assert resp_blank["result"]["isError"] is True
    assert "blank" in resp_blank["result"]["content"][0]["text"]

    # 2. Reject U+FFFD unrepresentable character.
    resp_fffd = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "scribeforge_submit_review_decision",
                "arguments": {
                    "page_index": 2,
                    "pair_index": 1,
                    "choice": "custom",
                    "custom_text": "一只黑色的乌\ufffd飞过屋顶。",
                    "agent_name": "opencode",
                },
            },
        }
    )
    assert resp_fffd is not None
    assert resp_fffd["result"]["isError"] is True
    assert "unrepresentable" in resp_fffd["result"]["content"][0]["text"]

    # 3. Reject hallucinated low-similarity rewrite unless allow_large_rewrite=True.
    resp_halluc = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {
                "name": "scribeforge_submit_review_decision",
                "arguments": {
                    "page_index": 2,
                    "pair_index": 1,
                    "choice": "custom",
                    "custom_text": "Completely unrelated English hallucination sentence.",
                    "agent_name": "opencode",
                },
            },
        }
    )
    assert resp_halluc is not None
    assert resp_halluc["result"]["isError"] is True
    assert "allow_large_rewrite" in resp_halluc["result"]["content"][0]["text"]

    # 4. Batch submit: one valid primary choice + one rejected stale token.
    batch_submit = server.call_tool(
        "scribeforge_submit_batch_decisions",
        {
            "agent_name": "opencode",
            "decisions": [
                {
                    "page_index": 2,
                    "pair_index": 1,
                    "choice": "primary",
                    "rationale": "crop clearly shows 乌鸦",
                },
                {
                    "page_index": 0,
                    "pair_index": 1,
                    "choice": "secondary",
                    "review_token": "stale-token-xyz",
                },
            ],
        },
    )
    payload = json.loads(batch_submit["content"][0]["text"])
    assert payload["accepted_count"] == 1
    assert payload["rejected_count"] == 1
    assert (
        "stale" in payload["rejected"][0]["error"] or "changed" in payload["rejected"][0]["error"]
    )

    dec2 = store.latest_decision(project_id, 2, 1)
    assert dec2 is not None
    assert dec2.selected_text == "一只黑色的乌鸦飞过屋顶。"
    assert dec2.actor == "vlm"
    assert "mcp_agent:opencode" in dec2.evidence_refs


def test_cli_print_opencode_config(tmp_path: Path) -> None:
    store_dir = tmp_path / "book.scribeforge"
    store_dir.mkdir()
    out = io.StringIO()
    code = cli_run(
        ["mcp-server", "--store", str(store_dir), "--print-opencode-config"],
        stdout=out,
    )
    assert code == 0
    parsed = json.loads(out.getvalue())
    expected = opencode_mcp_config(store_dir.resolve())
    assert parsed == expected
    assert parsed["mcp"][SERVER_NAME]["type"] == "local"
    assert parsed["mcp"][SERVER_NAME]["command"][1] == "mcp-server"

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
    resolve_mcp_server_command,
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
    assert len(tool_names) == 17
    assert "scribeforge_project_summary" in tool_names
    assert "scribeforge_get_review_crop_image" in tool_names
    assert "scribeforge_get_visual_evidence" in tool_names
    assert "scribeforge_verify_pattern_samples" in tool_names
    assert "scribeforge_apply_pattern_decision" in tool_names
    assert "scribeforge_rollback_agent_batch" in tool_names
    assert "scribeforge_list_escalations" in tool_names
    assert "scribeforge_manage_leases" in tool_names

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

    # Blind bulk apply without visual sample verification MUST be blocked.
    blocked_res = server.call_tool(
        "scribeforge_apply_pattern_decision",
        {
            "kind": "substitution",
            "primary_text": "入",
            "secondary_text": "人",
            "choice": "secondary",
            "dry_run": False,
            "agent_name": "opencode-qwen",
        },
    )
    blocked_payload = json.loads(blocked_res["content"][0]["text"])
    assert blocked_payload["blocked"] is True
    assert blocked_payload["applied_count"] == 0
    assert len(review_queue(store, project_id)) == 3

    # Sample-verified apply resolves both pages 0 and 1 and tags actor='vlm' + mcp_agent provenance.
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
            "sample_verifications": [
                {"page_index": 0, "pair_index": 1, "choice": "secondary", "confidence": 0.96},
                {"page_index": 1, "pair_index": 1, "choice": "secondary", "confidence": 0.95},
            ],
        },
    )
    apply_payload = json.loads(apply_res["content"][0]["text"])
    assert apply_payload["blocked"] is False
    assert apply_payload["applied_count"] == 2
    assert apply_payload["batch_id"]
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

    # 4. Batch submit: one valid primary choice (with valid review_token) + one rejected stale token.
    batch_items = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 5})["content"][0]["text"]
    )["items"]
    token_p2 = next(it["review_token"] for it in batch_items if it["page_index"] == 2)
    batch_submit = server.call_tool(
        "scribeforge_submit_batch_decisions",
        {
            "agent_name": "opencode",
            "decisions": [
                {
                    "page_index": 2,
                    "pair_index": 1,
                    "choice": "primary",
                    "review_token": token_p2,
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
    cmd = parsed["mcp"][SERVER_NAME]["command"]
    assert Path(cmd[0]).is_absolute()
    assert cmd[-3:] == ["mcp-server", "--store", str(store_dir.resolve())]


def test_cli_print_opencode_config_command_override_and_project_id(tmp_path: Path) -> None:
    store_dir = tmp_path / "book.scribeforge"
    store_dir.mkdir()
    out = io.StringIO()
    code = cli_run(
        [
            "mcp-server",
            "--store",
            str(store_dir),
            "--project-id",
            "7",
            "--command",
            "scribeforge",
            "--print-opencode-config",
        ],
        stdout=out,
    )
    assert code == 0
    parsed = json.loads(out.getvalue())
    assert parsed["mcp"][SERVER_NAME]["command"] == [
        "scribeforge",
        "mcp-server",
        "--store",
        str(store_dir.resolve()),
        "--project-id",
        "7",
    ]


def test_resolve_mcp_server_command_cross_platform(tmp_path: Path) -> None:
    # Windows .venv with sibling scribeforge.exe installed
    win_py = r"D:\develop\ScribeForge\.venv\Scripts\python.exe"
    win_cli = r"D:\develop\ScribeForge\.venv\Scripts\scribeforge.exe"
    assert resolve_mcp_server_command(
        executable=win_py,
        frozen=False,
        is_windows=True,
        path_exists=lambda p: p == win_cli,
    ) == [win_cli]

    # Windows .venv without sibling scribeforge.exe -> fall back to python -m scribeforge
    assert resolve_mcp_server_command(
        executable=win_py,
        frozen=False,
        is_windows=True,
        path_exists=lambda _p: False,
    ) == [win_py, "-m", "scribeforge"]

    # Windows packaged / PyInstaller frozen executable
    win_frozen = r"C:\Program Files\ScribeForge\scribeforge.exe"
    assert resolve_mcp_server_command(
        executable=win_frozen,
        frozen=True,
        is_windows=True,
        path_exists=lambda _p: False,
    ) == [win_frozen]

    # POSIX .venv with sibling executable scribeforge
    posix_py = "/opt/scribeforge/.venv/bin/python"
    posix_cli = "/opt/scribeforge/.venv/bin/scribeforge"
    assert resolve_mcp_server_command(
        executable=posix_py,
        frozen=False,
        is_windows=False,
        path_exists=lambda p: p == posix_cli,
    ) == [posix_cli]

    # POSIX .venv without sibling script -> fall back to python -m scribeforge
    assert resolve_mcp_server_command(
        executable=posix_py,
        frozen=False,
        is_windows=False,
        path_exists=lambda _p: False,
    ) == [posix_py, "-m", "scribeforge"]

    # POSIX packaged / frozen app binary
    mac_frozen = "/Applications/ScribeForge.app/Contents/MacOS/scribeforge"
    assert resolve_mcp_server_command(
        executable=mac_frozen,
        frozen=True,
        is_windows=False,
        path_exists=lambda _p: False,
    ) == [mac_frozen]

    # Empty executable falls back to bare command name
    assert resolve_mcp_server_command(executable="", frozen=False, is_windows=False) == [
        "scribeforge"
    ]

    # Sequence and whitespace command overrides in opencode_mcp_config
    store_dir = tmp_path / "book.scribeforge"
    cfg_seq = opencode_mcp_config(
        store_dir,
        command=[win_py, "-m", "scribeforge"],
        project_id=3,
    )
    assert cfg_seq["mcp"][SERVER_NAME]["command"] == [
        win_py,
        "-m",
        "scribeforge",
        "mcp-server",
        "--store",
        str(store_dir),
        "--project-id",
        "3",
    ]
    cfg_blank = opencode_mcp_config(store_dir, command="   ")
    assert Path(cfg_blank["mcp"][SERVER_NAME]["command"][0]).is_absolute()


def test_print_opencode_config_generated_command_launches_mcp_server(tmp_path: Path) -> None:
    import os
    import subprocess

    store_dir, _store, _project_id = _build_demo_store(tmp_path)
    out = io.StringIO()
    assert (
        cli_run(["mcp-server", "--store", str(store_dir), "--print-opencode-config"], stdout=out)
        == 0
    )
    cmd = json.loads(out.getvalue())["mcp"][SERVER_NAME]["command"]
    env = os.environ.copy()
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        cmd,
        input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n",
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=30,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    resp = json.loads(proc.stdout.strip())
    assert resp["id"] == 1
    assert resp["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION


def test_stdio_subprocess_real_handshake_and_clean_stdout(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    store_dir, _store, _project_id = _build_demo_store(tmp_path)
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "scribeforge_project_summary", "arguments": {}},
        },
    ]
    payload = "\n".join(json.dumps(req) for req in requests) + "\n"
    env = os.environ.copy()
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        [sys.executable, "-m", "scribeforge", "mcp-server", "--store", str(store_dir)],
        input=payload,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=30,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 3
    parsed = [json.loads(line) for line in lines]
    assert parsed[0]["id"] == 1
    assert parsed[0]["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert parsed[1]["id"] == 2
    assert len(parsed[1]["result"]["tools"]) == 17
    assert parsed[2]["id"] == 3
    summary = json.loads(parsed[2]["result"]["content"][0]["text"])
    assert summary["unresolved_review_items"] == 3


def test_malformed_jsonrpc_and_bad_argument_types_do_not_crash_server(tmp_path: Path) -> None:
    store_dir, _store, _project_id = _build_demo_store(tmp_path)
    server = ScribeForgeProofreadMCPServer(store_dir)
    stream_in = io.StringIO(
        "\n".join(
            [
                "[]",
                '"not-an-object"',
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": []}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "scribeforge_submit_review_decision", "arguments": []},
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "scribeforge_submit_batch_decisions",
                            "arguments": {"decisions": ["bad-entry", {"page_index": None}]},
                        },
                    }
                ),
                json.dumps({"jsonrpc": "2.0", "id": 4, "method": "ping"}),
            ]
        )
        + "\n"
    )
    stream_out = io.StringIO()
    assert server.serve_stdio(stdin=stream_in, stdout=stream_out) == 0
    responses = [json.loads(line) for line in stream_out.getvalue().splitlines() if line.strip()]
    assert responses[0]["error"]["code"] == -32600
    assert responses[1]["error"]["code"] == -32600
    assert responses[2]["error"]["code"] == -32602
    assert responses[3]["error"]["code"] == -32602
    batch_payload = json.loads(responses[4]["result"]["content"][0]["text"])
    assert batch_payload["accepted_count"] == 0
    assert batch_payload["rejected_count"] == 2
    assert responses[5] == {"jsonrpc": "2.0", "id": 4, "result": {}}


def test_multiline_agent_name_normalized_to_single_line_provenance(tmp_path: Path) -> None:
    store_dir, store, project_id = _build_demo_store(tmp_path)
    server = ScribeForgeProofreadMCPServer(store_dir)
    batch_items = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 5})["content"][0]["text"]
    )["items"]
    token_p0 = next(it["review_token"] for it in batch_items if it["page_index"] == 0)
    res = server.call_tool(
        "scribeforge_submit_review_decision",
        {
            "page_index": 0,
            "pair_index": 1,
            "choice": "secondary",
            "review_token": token_p0,
            "agent_name": "opencode\nv2\tlocal",
        },
    )
    assert res["isError"] is False
    decision = store.latest_decision(project_id, 0, 1)
    assert decision is not None
    assert "mcp_agent:opencode_v2_local" in decision.evidence_refs


def test_crop_scaling_preserves_aspect_ratio_when_clamped_to_max_edge(tmp_path: Path) -> None:
    store_dir = tmp_path / "wide.scribeforge"
    pages_dir = store_dir / "pages"
    pages_dir.mkdir(parents=True)
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Wide", "wide.pdf", "cafebabe")
    img_rel = "pages/0.png"
    Image.new("RGB", (2000, 400), color=(250, 250, 250)).save(store_dir / img_rel)
    store.add_page(project_id, 0, img_rel, 2000, 400)
    box = BoundingBox(0.1, 0.4, 0.7, 0.15)
    p_line = OCRLine("宽行原始文本", box, (OCRToken("宽行原始文本", 0.9, box),))
    s_line = OCRLine("宽行对照文本", box, (OCRToken("宽行对照文本", 0.9, box),))
    p_id = store.record_ocr(project_id, PageOCRResult(0, "mineru", "1.0", (p_line,)))
    s_id = store.record_ocr(project_id, PageOCRResult(0, "paddleocr", "1.0", (s_line,)))
    al = PageAlignment(
        0,
        "mineru",
        "paddleocr",
        (
            LineAlignment(
                0,
                0,
                0.7,
                0.0,
                (AlignmentConflict(ConflictKind.SUBSTITUTION, "原始", "对照", 2, 4, 2, 4),),
            ),
        ),
    )
    ver_id = store.record_verification(
        p_id,
        s_id,
        al,
        (PairRisk(0, 0.5, (RiskReason.TEXT_DISAGREEMENT,)),),
        (ReviewCandidate(0, 0, 0.5, (RiskReason.TEXT_DISAGREEMENT,), box),),
    )
    adjudicate_verification(store, project_id, ver_id)
    server = ScribeForgeProofreadMCPServer(store_dir)
    crop = server.call_tool(
        "scribeforge_get_review_crop_image",
        {"page_index": 0, "pair_index": 0, "scale": 3},
    )
    meta = json.loads(crop["content"][1]["text"])
    assert meta["width"] == 1600
    # Unscaled crop is ~1460 x 72 (ratio ~20.3); proportional clamp to 1600 must keep height ~79, not 216.
    assert meta["height"] < 120


def test_unverified_pages_do_not_crash_mcp_and_audit(tmp_path: Path) -> None:
    """Regression test for issue #343: unverified/failed pages must not break MCP or audit."""

    store_dir = tmp_path / "partial.scribeforge"
    pages_dir = store_dir / "pages"
    pages_dir.mkdir(parents=True)

    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("PartialBook", "partial.pdf", "abcd1234")

    # Page 0 is verified with one OCR divergence; pages 1 and 2 have no verification run.
    for page_index in (0, 1, 2):
        img_rel = f"pages/{page_index}.png"
        Image.new("RGB", (600, 800), color=(248, 246, 240)).save(store_dir / img_rel)
        store.add_page(project_id, page_index, img_rel, 600, 800)

    box = BoundingBox(0.1, 0.25, 0.7, 0.06)
    p_line = OCRLine("譬如马耳他姑娘", box, (OCRToken("譬如马耳他姑娘", 0.92, box),))
    s_line = OCRLine("臂如马耳他姑娘", box, (OCRToken("臂如马耳他姑娘", 0.85, box),))
    p_id = store.record_ocr(project_id, PageOCRResult(0, "mineru", "1.0", (p_line,)))
    s_id = store.record_ocr(project_id, PageOCRResult(0, "paddleocr", "1.0", (s_line,)))
    al = PageAlignment(
        0,
        "mineru",
        "paddleocr",
        (
            LineAlignment(
                0,
                0,
                0.85,
                0.0,
                (AlignmentConflict(ConflictKind.SUBSTITUTION, "譬", "臂", 0, 1, 0, 1),),
            ),
        ),
    )
    ver_id = store.record_verification(
        p_id,
        s_id,
        al,
        (PairRisk(0, 0.45, (RiskReason.TEXT_DISAGREEMENT,)),),
        (ReviewCandidate(0, 0, 0.45, (RiskReason.TEXT_DISAGREEMENT,), box),),
    )
    adjudicate_verification(store, project_id, ver_id)

    server = ScribeForgeProofreadMCPServer(store_dir)

    # 1. project_summary & scorecard work despite unverified pages 1 and 2.
    summary_res = server.call_tool("scribeforge_project_summary", {})
    assert not summary_res.get("isError")
    summary = json.loads(summary_res["content"][0]["text"])
    assert summary["pages_total"] == 3
    assert summary["verified_pages"] == 1
    assert summary["unverified_pages"] == 2
    assert summary["unresolved_review_items"] == 1
    assert summary["recommended_next_action"] == "scribeforge_next_review_batch"

    # 2. get_visual_evidence & get_review_crop_image succeed even when adjacent page 1 is unverified.
    ev_res = server.call_tool("scribeforge_get_visual_evidence", {"page_index": 0, "pair_index": 0})
    assert not ev_res.get("isError")
    ev_meta = json.loads(ev_res["content"][1]["text"])
    assert ev_meta["adjacent_pages"]["next_page_head"] == []

    crop_res = server.call_tool(
        "scribeforge_get_review_crop_image", {"page_index": 0, "pair_index": 0}
    )
    assert not crop_res.get("isError")

    # 3. Submit agent decision on page 0 -> summary now recommends processing unverified pages.
    batch_res = server.call_tool("scribeforge_next_review_batch", {"limit": 5})
    token = json.loads(batch_res["content"][0]["text"])["items"][0]["review_token"]
    sub_res = server.call_tool(
        "scribeforge_submit_review_decision",
        {
            "page_index": 0,
            "pair_index": 0,
            "review_token": token,
            "choice": "primary",
            "confidence": 0.98,
            "agent_name": "test-agent",
            "rationale": "Visual crop clearly shows 譬.",
        },
    )
    assert not sub_res.get("isError")
    decision_id = json.loads(sub_res["content"][0]["text"])["decision_id"]

    summary_after = json.loads(
        server.call_tool("scribeforge_project_summary", {})["content"][0]["text"]
    )
    assert summary_after["unresolved_review_items"] == 0
    assert summary_after["recommended_next_action"] == "process_unverified_pages"

    # 4. Scorecard & spot-check feedback (corrected) both tolerate unverified pages.
    sc_res = server.call_tool("scribeforge_adjudication_scorecard", {})
    assert not sc_res.get("isError")
    sc = json.loads(sc_res["content"][0]["text"])
    assert sc["verified_pages"] == 1
    assert sc["unverified_pages"] == 2
    assert sc["auto_adjudicated_count"] == 1

    fb_res = server.call_tool(
        "scribeforge_record_spot_check_feedback",
        {
            "decision_id": decision_id,
            "human_verdict": "corrected",
            "corrected_text": "譬如马耳他姑娘。",
            "notes": "Add trailing punctuation.",
        },
    )
    assert not fb_res.get("isError")

    # 5. CLI adjudication-audit succeeds and reports verified/unverified page counts.
    buf = io.StringIO()
    exit_code = cli_run(["adjudication-audit", "--store", str(store_dir)], stdout=buf)
    assert exit_code == 0
    cli_payload = json.loads(buf.getvalue())
    assert cli_payload["verified_pages"] == 1
    assert cli_payload["unverified_pages"] == 2

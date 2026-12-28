"""Real-workflow tests and reproducible Ground-Truth benchmark for the
Autonomous Visual Adjudication Engine.

Covers:
1. Sample-verified repeated-pattern adjudication, blind-apply blocking, dry_run,
   chunked execution, and outlier exclusion
2. Context-dependent homoglyph/confusable conflicts ('入' vs '人') degrading to
   item-by-item review on sample divergence
3. Multi-view real visual evidence (tight_crop, expanded_context, full_page),
   image quality metrics (good vs blurry vs blank), and explicit missing/corrupt
   image errors
4. Four-tier confidence classification and dynamic threshold calibration from
   human spot-check outcomes
5. Dual-agent cross-verification (agreement, disagreement, single-agent fallback)
6. Strict review_token validation, idempotency keys, human-decision protection,
   concurrent agent leases, and batch partial failure/resume
7. Append-only batch/rule rollback preserving raw OCR & historical decision rows
8. Stratified spot-check sampling, quality scorecard, CLI audit commands,
   200-page performance test, and reproducible Ground-Truth benchmark
"""

from __future__ import annotations

import base64
import io
import json
import sqlite3
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFilter

from scribeforge.cli import run as cli_run
from scribeforge.domain.alignment import (
    AlignmentConflict,
    ConflictKind,
    LineAlignment,
    PageAlignment,
)
from scribeforge.domain.decisions import DecisionActor
from scribeforge.domain.ocr import BoundingBox, OCRLine, OCRToken, PageOCRResult
from scribeforge.domain.risk import PairRisk, ReviewCandidate, RiskReason
from scribeforge.mcp_server import ScribeForgeProofreadMCPServer
from scribeforge.pipeline.adjudication import adjudicate_verification, review_queue
from scribeforge.pipeline.visual_adjudication import (
    ConfidenceTier,
    compute_calibrated_thresholds,
    run_visual_adjudication_benchmark,
)
from scribeforge.storage.sqlite import SQLiteStore


def _make_text_scan(path: Path, *, sharp: bool = True, blank: bool = False) -> None:
    """Create a realistic high-contrast synthetic page scan raster on disk."""

    img = Image.new("RGB", (1000, 1400), color=(248, 246, 240))
    if not blank:
        draw = ImageDraw.Draw(img)
        for row in range(6):
            y = 140 + row * 120
            for x in range(110, 860, 26):
                draw.rectangle((x, y, x + 14, y + 32), fill=(25, 25, 25))
                draw.line((x, y + 16, x + 14, y + 16), fill=(25, 25, 25), width=2)
        if not sharp:
            img = img.filter(ImageFilter.GaussianBlur(radius=9))
    img.save(path, format="PNG")


def _build_multi_page_store(
    tmp_path: Path,
    page_specs: list[dict[str, object]],
) -> tuple[Path, SQLiteStore, int]:
    """Build a real SQLite store with page rasters, dual OCR runs, alignments, and queue."""

    store_dir = tmp_path / "book.scribeforge"
    pages_dir = store_dir / "pages"
    pages_dir.mkdir(parents=True)
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Literary Scan Novel", "novel.pdf", "deadbeef01")

    for idx, spec in enumerate(page_specs):
        img_rel = f"pages/p{idx}.png"
        img_path = store_dir / img_rel
        mode = str(spec.get("image_mode", "sharp"))
        if mode == "sharp":
            _make_text_scan(img_path, sharp=True)
        elif mode == "blurry":
            _make_text_scan(img_path, sharp=False)
        elif mode == "blank":
            _make_text_scan(img_path, blank=True)
        elif mode == "corrupt":
            img_path.write_bytes(b"not-a-valid-png-file")
        elif mode == "missing":
            pass
        store.add_page(project_id, idx, img_rel, 1000, 1400)

        p_text = str(spec["primary"])
        s_text = str(spec["secondary"])
        c_kind = spec.get("conflict_kind", ConflictKind.SUBSTITUTION)
        assert isinstance(c_kind, ConflictKind)
        c_p = str(spec["conflict_p"])
        c_s = str(spec["conflict_s"])
        risk_score = float(spec.get("risk_score", 0.52))
        reasons = tuple(spec.get("reasons", (RiskReason.TEXT_DISAGREEMENT,)))

        b_before = BoundingBox(0.1, 0.10, 0.75, 0.05)
        b_main = BoundingBox(0.1, 0.18, 0.75, 0.05)
        b_after = BoundingBox(0.1, 0.26, 0.75, 0.05)

        p_lines = (
            OCRLine(f"第{idx}页上文。", b_before, (OCRToken("上文", 0.96, b_before),)),
            OCRLine(p_text, b_main, (OCRToken(p_text, 0.91, b_main),)),
            OCRLine(f"第{idx}页下文。", b_after, (OCRToken("下文", 0.95, b_after),)),
        )
        s_lines = (
            OCRLine(f"第{idx}页上文。", b_before, (OCRToken("上文", 0.97, b_before),)),
            OCRLine(s_text, b_main, (OCRToken(s_text, 0.88, b_main),)),
            OCRLine(f"第{idx}页下文。", b_after, (OCRToken("下文", 0.96, b_after),)),
        )
        p_id = store.record_ocr(project_id, PageOCRResult(idx, "mineru", "1.0", p_lines))
        s_id = store.record_ocr(project_id, PageOCRResult(idx, "paddleocr", "1.0", s_lines))

        alignment = PageAlignment(
            idx,
            "mineru",
            "paddleocr",
            (
                LineAlignment(0, 0, 1.0, 0.0, ()),
                LineAlignment(
                    1,
                    1,
                    0.85,
                    0.0,
                    (AlignmentConflict(c_kind, c_p, c_s, 0, len(c_p), 0, len(c_s)),),
                ),
                LineAlignment(2, 2, 1.0, 0.0, ()),
            ),
        )
        risks = (
            PairRisk(0, 0.0, ()),
            PairRisk(1, risk_score, reasons),
            PairRisk(2, 0.0, ()),
        )
        candidates = (ReviewCandidate(idx, 1, risk_score, reasons, b_main),)
        ver_id = store.record_verification(p_id, s_id, alignment, risks, candidates)
        adjudicate_verification(store, project_id, ver_id)

    return store_dir, store, project_id


def test_context_dependent_pattern_blocked_on_divergence_and_chunked_apply(
    tmp_path: Path,
) -> None:
    """Scenario 1 & 2: Context-dependent '入' vs '人' must block blind apply and diverge cleanly;
    consistent punctuation pattern applies in chunks with outlier exclusion."""

    specs = [
        # Page 0: '入' is TRUE ("他步入房间。")
        {
            "primary": "他步入房间。",
            "secondary": "他步人房间。",
            "conflict_p": "入",
            "conflict_s": "人",
        },
        # Page 1: '人' is TRUE ("这群人站在门口。")
        {
            "primary": "这群入站在门口。",
            "secondary": "这群人站在门口。",
            "conflict_p": "入",
            "conflict_s": "人",
        },
        # Page 2: '人' is TRUE ("人间烟火。")
        {
            "primary": "入间烟火。",
            "secondary": "人间烟火。",
            "conflict_p": "入",
            "conflict_s": "人",
        },
        # Pages 3..6: consistent punctuation ':' -> '：'
        {
            "primary": "他说:天快亮了。",
            "secondary": "他说：天快亮了。",
            "conflict_kind": ConflictKind.PUNCTUATION,
            "conflict_p": ":",
            "conflict_s": "：",
            "risk_score": 0.78,
            "reasons": (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
        },
        {
            "primary": "她问:你去哪儿？",
            "secondary": "她问：你去哪儿？",
            "conflict_kind": ConflictKind.PUNCTUATION,
            "conflict_p": ":",
            "conflict_s": "：",
            "risk_score": 0.78,
            "reasons": (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
        },
        {
            "primary": "时间:十点整。",
            "secondary": "时间：十点整。",
            "conflict_kind": ConflictKind.PUNCTUATION,
            "conflict_p": ":",
            "conflict_s": "：",
            "risk_score": 0.78,
            "reasons": (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
        },
        {
            "primary": "比值 3:1 正确。",
            "secondary": "比值 3：1 正确。",
            "conflict_kind": ConflictKind.PUNCTUATION,
            "conflict_p": ":",
            "conflict_s": "：",
            "risk_score": 0.78,
            "reasons": (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
        },
    ]
    store_dir, store, pid = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)

    patterns = json.loads(
        server.call_tool("scribeforge_list_repeated_patterns", {"min_occurrences": 2})["content"][
            0
        ]["text"]
    )
    by_key = {p["rule_key"]: p for p in patterns["patterns"]}
    assert by_key["substitution:入->人"]["context_sensitive"] is True
    assert by_key["punctuation::->："]["context_sensitive"] is False
    assert by_key["punctuation::->："]["page_spread"] == 4

    # Divergent sample verdicts on '入' vs '人' MUST block bulk apply and degrade to item-by-item.
    verify_div = json.loads(
        server.call_tool(
            "scribeforge_verify_pattern_samples",
            {
                "kind": "substitution",
                "primary_text": "入",
                "secondary_text": "人",
                "target_choice": "secondary",
                "sample_verifications": [
                    {"page_index": 0, "pair_index": 1, "choice": "primary", "confidence": 0.97},
                    {"page_index": 1, "pair_index": 1, "choice": "secondary", "confidence": 0.96},
                    {"page_index": 2, "pair_index": 1, "choice": "secondary", "confidence": 0.96},
                ],
            },
        )["content"][0]["text"]
    )
    assert verify_div["bulk_allowed"] is False
    assert verify_div["degrade_to"] == "item_by_item"
    assert verify_div["divergent_count"] == 1
    assert verify_div["verification_receipt"] is None

    # Consistent punctuation samples with explicit outlier exclusion (page 6 is ratio 3:1).
    verify_punct = json.loads(
        server.call_tool(
            "scribeforge_verify_pattern_samples",
            {
                "kind": "punctuation",
                "primary_text": ":",
                "secondary_text": "：",
                "target_choice": "secondary",
                "sample_verifications": [
                    {"page_index": 3, "pair_index": 1, "choice": "secondary", "confidence": 0.95},
                    {"page_index": 4, "pair_index": 1, "choice": "secondary", "confidence": 0.95},
                    {"page_index": 5, "pair_index": 1, "choice": "secondary", "confidence": 0.95},
                ],
            },
        )["content"][0]["text"]
    )
    assert verify_punct["bulk_allowed"] is True
    receipt = verify_punct["verification_receipt"]
    assert receipt

    # Apply in chunk_size=2 with page 6 excluded -> chunk 1 writes 2 items, has_more=True.
    chunk1 = json.loads(
        server.call_tool(
            "scribeforge_apply_pattern_decision",
            {
                "kind": "punctuation",
                "primary_text": ":",
                "secondary_text": "：",
                "choice": "secondary",
                "verification_receipt": receipt,
                "verified_coords": [
                    {"page_index": 3, "pair_index": 1},
                    {"page_index": 4, "pair_index": 1},
                    {"page_index": 5, "pair_index": 1},
                ],
                "exclude_items": [{"page_index": 6, "pair_index": 1}],
                "chunk_size": 2,
                "cursor_offset": 0,
                "agent_name": "opencode-vision",
                "model_name": "qwen2.5-vl-7b",
            },
        )["content"][0]["text"]
    )
    assert chunk1["blocked"] is False
    assert chunk1["applied_count"] == 2
    assert chunk1["has_more"] is True
    assert chunk1["next_cursor_offset"] == 2
    batch_id = chunk1["batch_id"]

    # Resume chunk 2 (remaining 1 eligible item; page 6 stays excluded in review_queue).
    chunk2 = json.loads(
        server.call_tool(
            "scribeforge_apply_pattern_decision",
            {
                "kind": "punctuation",
                "primary_text": ":",
                "secondary_text": "：",
                "choice": "secondary",
                "verification_receipt": receipt,
                "verified_coords": [
                    {"page_index": 3, "pair_index": 1},
                    {"page_index": 4, "pair_index": 1},
                    {"page_index": 5, "pair_index": 1},
                ],
                "exclude_items": [{"page_index": 6, "pair_index": 1}],
                "chunk_size": 2,
                "cursor_offset": 0,  # Remaining eligible queue now has 1 item
                "batch_id": batch_id,
                "agent_name": "opencode-vision",
                "model_name": "qwen2.5-vl-7b",
            },
        )["content"][0]["text"]
    )
    assert chunk2["applied_count"] == 1
    assert chunk2["has_more"] is False
    # Page 6 excluded outlier remains undecided in queue alongside pages 0, 1, 2.
    remaining_pages = {it.page_index for it in review_queue(store, pid)}
    assert remaining_pages == {0, 1, 2, 6}


def test_real_visual_evidence_views_quality_and_missing_corrupt_errors(tmp_path: Path) -> None:
    """Scenario 3, 4 & 5: Tight crop, expanded context, full page, quality metrics,
    blurry/blank detection, and explicit missing/corrupt scan errors."""

    specs = [
        {
            "primary": "清晰的铅印正文字行。",
            "secondary": "清晰的铅印正文宇行。",
            "conflict_p": "字",
            "conflict_s": "宇",
            "image_mode": "sharp",
        },
        {
            "primary": "模糊的扫描行。",
            "secondary": "模糊的扫瞄行。",
            "conflict_p": "描",
            "conflict_s": "瞄",
            "image_mode": "blurry",
        },
        {
            "primary": "空白误识行。",
            "secondary": "空白误识行！",
            "conflict_p": "。",
            "conflict_s": "！",
            "image_mode": "blank",
        },
        {
            "primary": "缺图行。",
            "secondary": "缺图行！",
            "conflict_p": "。",
            "conflict_s": "！",
            "image_mode": "missing",
        },
        {
            "primary": "坏图行。",
            "secondary": "坏图行！",
            "conflict_p": "。",
            "conflict_s": "！",
            "image_mode": "corrupt",
        },
    ]
    store_dir, _, _ = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)

    # Tight crop on sharp page 0.
    tight = server.call_tool(
        "scribeforge_get_visual_evidence",
        {
            "page_index": 0,
            "pair_index": 1,
            "view_mode": "tight_crop",
            "include_adjacent_pages": True,
        },
    )
    assert tight["isError"] is False
    tight_meta = json.loads(tight["content"][1]["text"])
    assert tight_meta["view_mode"] == "tight_crop"
    assert tight_meta["image_quality"]["status"] == "good"
    assert tight_meta["pixel_box"]["width"] > 0
    assert tight_meta["primary_ocr_confidence"] == 0.91
    assert tight_meta["adjacent_pages"]["next_page_head"]

    # Expanded context crop has larger pixel height than tight crop.
    expanded = server.call_tool(
        "scribeforge_get_visual_evidence",
        {"page_index": 0, "pair_index": 1, "view_mode": "expanded_context"},
    )
    assert expanded["isError"] is False
    exp_meta = json.loads(expanded["content"][1]["text"])
    assert exp_meta["height"] > tight_meta["height"] // 2

    # Full page preview respects size budget.
    full = server.call_tool(
        "scribeforge_get_visual_evidence",
        {"page_index": 0, "pair_index": 1, "view_mode": "full_page", "max_bytes": 500_000},
    )
    assert full["isError"] is False
    full_meta = json.loads(full["content"][1]["text"])
    assert full_meta["image_bytes"] <= 500_000
    assert base64.b64decode(full["content"][0]["data"])

    # Blurry image flagged objectively.
    blurry = server.call_tool(
        "scribeforge_get_visual_evidence",
        {"page_index": 1, "pair_index": 1, "view_mode": "tight_crop"},
    )
    blurry_meta = json.loads(blurry["content"][1]["text"])
    assert blurry_meta["image_quality"]["status"] in ("blurry", "low_contrast")

    # Blank image flagged as blank_or_corrupt.
    blank = server.call_tool(
        "scribeforge_get_visual_evidence",
        {"page_index": 2, "pair_index": 1, "view_mode": "tight_crop"},
    )
    blank_meta = json.loads(blank["content"][1]["text"])
    assert blank_meta["image_quality"]["status"] == "blank_or_corrupt"

    # Missing image returns explicit structured error recommending UNRESOLVABLE.
    missing = server.call_tool(
        "scribeforge_get_visual_evidence",
        {"page_index": 3, "pair_index": 1, "view_mode": "tight_crop"},
    )
    assert missing["isError"] is True
    missing_payload = json.loads(missing["content"][0]["text"])
    assert missing_payload["error_code"] == "image_missing"
    assert missing_payload["recommended_tier"] == ConfidenceTier.UNRESOLVABLE.value

    # Corrupt image returns explicit structured error.
    corrupt = server.call_tool(
        "scribeforge_get_visual_evidence",
        {"page_index": 4, "pair_index": 1, "view_mode": "tight_crop"},
    )
    assert corrupt["isError"] is True
    corrupt_payload = json.loads(corrupt["content"][0]["text"])
    assert corrupt_payload["error_code"] == "image_corrupt"


def test_cross_verification_agreement_disagreement_and_single_agent_fallback(
    tmp_path: Path,
) -> None:
    """Scenario 6: Dual-agent agreement writes with provenance; disagreement defers to human;
    missing second agent degrades explicitly."""

    specs = [
        {
            "primary": "甲行原文。",
            "secondary": "甲行错文。",
            "conflict_p": "原",
            "conflict_s": "错",
        },
        {
            "primary": "乙行原文。",
            "secondary": "乙行错文。",
            "conflict_p": "原",
            "conflict_s": "错",
        },
        {
            "primary": "丙行原文。",
            "secondary": "丙行错文。",
            "conflict_p": "原",
            "conflict_s": "错",
        },
    ]
    store_dir, store, pid = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)
    items = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 5})["content"][0]["text"]
    )["items"]
    tok = {it["page_index"]: it["review_token"] for it in items}

    # 1. Both agents agree -> accepted & persisted.
    agree = json.loads(
        server.call_tool(
            "scribeforge_submit_cross_verification",
            {
                "page_index": 0,
                "pair_index": 1,
                "review_token": tok[0],
                "primary_agent": "agent-a",
                "primary_model": "qwen2.5-vl",
                "primary_choice": "primary",
                "primary_confidence": 0.84,
                "verifier_agent": "agent-b",
                "verifier_model": "glm-4v",
                "verifier_choice": "primary",
                "verifier_confidence": 0.91,
            },
        )["content"][0]["text"]
    )
    assert agree["agreed"] is True
    assert agree["written"] is True
    dec0 = store.latest_decision(pid, 0, 1)
    assert dec0 is not None
    assert "mcp_verifier:agent-b" in dec0.evidence_refs

    # 2. Disagreement -> NEVER auto-write; remains in human queue.
    disagree = json.loads(
        server.call_tool(
            "scribeforge_submit_cross_verification",
            {
                "page_index": 1,
                "pair_index": 1,
                "review_token": tok[1],
                "primary_agent": "agent-a",
                "primary_model": "qwen2.5-vl",
                "primary_choice": "primary",
                "verifier_agent": "agent-b",
                "verifier_model": "glm-4v",
                "verifier_choice": "secondary",
            },
        )["content"][0]["text"]
    )
    assert disagree["agreed"] is False
    assert disagree["written"] is False
    assert disagree["final_status"] == "deferred_to_human"
    assert store.latest_decision(pid, 1, 1) is None

    # 3. No second agent available -> graceful single-agent degradation (deferred by default).
    degraded = json.loads(
        server.call_tool(
            "scribeforge_submit_cross_verification",
            {
                "page_index": 2,
                "pair_index": 1,
                "review_token": tok[2],
                "primary_agent": "agent-a",
                "primary_model": "qwen2.5-vl",
                "primary_choice": "primary",
                "verifier_available": False,
            },
        )["content"][0]["text"]
    )
    assert degraded["degraded_single_agent"] is True
    assert degraded["written"] is False
    assert degraded["final_status"] == "degraded_deferred"


def test_leases_idempotency_confidence_tiers_and_rollback(tmp_path: Path) -> None:
    """Scenarios 7, 8, 9, 10, 11: Concurrent leases, idempotency replay, confidence tier
    routing, partial batch failure, and append-only batch rollback preserving history."""

    specs = [
        {
            "primary": "页面零甲。",
            "secondary": "页面零乙。",
            "conflict_p": "甲",
            "conflict_s": "乙",
        },
        {
            "primary": "页面一甲。",
            "secondary": "页面一乙。",
            "conflict_p": "甲",
            "conflict_s": "乙",
        },
        {
            "primary": "页面二甲。",
            "secondary": "页面二乙。",
            "conflict_p": "甲",
            "conflict_s": "乙",
        },
    ]
    store_dir, store, pid = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)

    # Agent A claims pages 0 and 1.
    claim_a = json.loads(
        server.call_tool(
            "scribeforge_claim_review_batch",
            {"agent_name": "agent-a", "limit": 2, "ttl_seconds": 120},
        )["content"][0]["text"]
    )
    assert claim_a["claimed_count"] == 2
    item0, item1 = claim_a["items"][0], claim_a["items"][1]

    # Concurrent Agent B tries to claim the same slice -> conflicted!
    claim_b = json.loads(
        server.call_tool(
            "scribeforge_claim_review_batch",
            {"agent_name": "agent-b", "limit": 2, "ttl_seconds": 120},
        )["content"][0]["text"]
    )
    assert claim_b["claimed_count"] == 0
    assert claim_b["conflicted_count"] == 2

    # Agent B trying to submit page 0 is rejected as retryable lease_conflict.
    batch_b = json.loads(
        server.call_tool(
            "scribeforge_submit_batch_decisions",
            {
                "agent_name": "agent-b",
                "decisions": [
                    {
                        "page_index": 0,
                        "pair_index": 1,
                        "choice": "primary",
                        "review_token": item0["review_token"],
                    }
                ],
            },
        )["content"][0]["text"]
    )
    assert batch_b["rejected_count"] == 1
    assert batch_b["retryable_count"] == 1
    assert batch_b["rejected"][0]["code"] == "lease_conflict"

    # Agent A submits batch with:
    # - page 0: HIGH_CONFIDENCE (0.96) + idempotency_key -> accepted
    # - page 1: LOW_CONFIDENCE (0.45) with enforce_confidence_tier=True -> deferred (not written!)
    batch_a = json.loads(
        server.call_tool(
            "scribeforge_submit_batch_decisions",
            {
                "agent_name": "agent-a",
                "model_name": "qwen2.5-vl",
                "enforce_confidence_tier": True,
                "decisions": [
                    {
                        "page_index": 0,
                        "pair_index": 1,
                        "choice": "primary",
                        "review_token": item0["review_token"],
                        "lease_token": item0["lease_token"],
                        "confidence": 0.96,
                        "idempotency_key": "idem-p0-1",
                    },
                    {
                        "page_index": 1,
                        "pair_index": 1,
                        "choice": "primary",
                        "review_token": item1["review_token"],
                        "lease_token": item1["lease_token"],
                        "confidence": 0.45,
                    },
                ],
            },
        )["content"][0]["text"]
    )
    assert batch_a["accepted_count"] == 1
    assert batch_a["deferred_count"] == 1
    assert batch_a["deferred"][0]["tier"] == ConfidenceTier.LOW_CONFIDENCE.value
    batch_id = batch_a["batch_id"]
    dec0_id = batch_a["accepted"][0]["decision_id"]

    # Idempotency replay returns cached result without creating a second decision row.
    replay = json.loads(
        server.call_tool(
            "scribeforge_submit_review_decision",
            {
                "page_index": 0,
                "pair_index": 1,
                "choice": "primary",
                "review_token": item0["review_token"],
                "agent_name": "agent-a",
                "idempotency_key": "idem-p0-1",
            },
        )["content"][0]["text"]
    )
    assert replay["idempotent_replay"] is True
    assert replay["decision_id"] == dec0_id
    assert len(store.list_decisions(pid, 0, 1)) == 1

    # Dry-run rollback previews without changing active state.
    rb_dry = json.loads(
        server.call_tool(
            "scribeforge_rollback_agent_batch",
            {"batch_id": batch_id, "reason": "spot check failed", "dry_run": True},
        )["content"][0]["text"]
    )
    assert rb_dry["rolled_back_count"] == 1
    assert store.latest_decision(pid, 0, 1) is not None

    # Real append-only rollback returns page 0 to review_queue WITHOUT deleting decision history!
    rb_real = json.loads(
        server.call_tool(
            "scribeforge_rollback_agent_batch",
            {"batch_id": batch_id, "reason": "spot check failed", "dry_run": False},
        )["content"][0]["text"]
    )
    assert rb_real["rolled_back_count"] == 1
    assert rb_real["historical_rows_preserved"] is True
    assert store.latest_decision(pid, 0, 1) is None
    assert len(store.list_decisions(pid, 0, 1)) == 1  # Historical row NEVER deleted!
    assert 0 in {it.page_index for it in review_queue(store, pid)}


def test_spot_check_calibration_scorecard_and_cli_audit(tmp_path: Path) -> None:
    """Scenario 12: Stratified spot-check sampling and human feedback dynamically tightening
    thresholds and suspending auto-adjudication for error-prone conflict kinds."""

    specs = [
        {
            "primary": f"第{i}页入山。",
            "secondary": f"第{i}页人山。",
            "conflict_p": "入",
            "conflict_s": "人",
        }
        for i in range(4)
    ]
    store_dir, store, pid = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)
    items = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 10})["content"][0]["text"]
    )["items"]

    submitted = json.loads(
        server.call_tool(
            "scribeforge_submit_batch_decisions",
            {
                "agent_name": "opencode-vl",
                "model_name": "qwen2.5-vl-7b",
                "decisions": [
                    {
                        "page_index": it["page_index"],
                        "pair_index": it["pair_index"],
                        "choice": "secondary",
                        "review_token": it["review_token"],
                        "confidence": 0.94,
                    }
                    for it in items
                ],
            },
        )["content"][0]["text"]
    )
    assert submitted["accepted_count"] == 4
    decision_ids = [a["decision_id"] for a in submitted["accepted"]]

    # Stratified spot-check sampling works across strategies.
    sample = json.loads(
        server.call_tool(
            "scribeforge_spot_check_sample",
            {"strategy": "stratified_all", "sample_size": 3, "seed": 7},
        )["content"][0]["text"]
    )
    assert sample["sample_count"] == 3

    # Record 3 spot-check feedbacks where 2 are WRONG ('corrected') -> accuracy 33.3% < 70%.
    server.call_tool(
        "scribeforge_record_spot_check_feedback",
        {"decision_id": decision_ids[0], "human_verdict": "confirmed"},
    )
    server.call_tool(
        "scribeforge_record_spot_check_feedback",
        {
            "decision_id": decision_ids[1],
            "human_verdict": "corrected",
            "corrected_text": "第1页入山。",
        },
    )
    fb3 = json.loads(
        server.call_tool(
            "scribeforge_record_spot_check_feedback",
            {
                "decision_id": decision_ids[2],
                "human_verdict": "corrected",
                "corrected_text": "第2页入山。",
            },
        )["content"][0]["text"]
    )
    assert fb3["override_decision_id"] is not None
    # Calibration MUST now disable auto-adjudication and bulk pattern apply for 'substitution'!
    calibrated = compute_calibrated_thresholds(store, pid)
    assert calibrated["substitution"].auto_adjudicate_allowed is False
    assert calibrated["substitution"].pattern_bulk_allowed is False
    assert calibrated["substitution"].calibrated_threshold >= 0.99

    # Human decision on page 1 is protected from agent overwrite.
    dec1 = store.latest_decision(pid, 1, 1)
    assert dec1 is not None
    assert dec1.actor == DecisionActor.HUMAN.value

    # Scorecard reflects exact metrics.
    scorecard = json.loads(
        server.call_tool("scribeforge_adjudication_scorecard", {})["content"][0]["text"]
    )
    assert scorecard["spot_check_count"] == 3
    assert scorecard["spot_check_confirmed"] == 1
    assert scorecard["human_override_count"] == 2
    assert scorecard["accuracy_by_conflict_type"]["substitution"]["accuracy"] == round(1 / 3, 4)

    # CLI adjudication-audit works cleanly.
    out = io.StringIO()
    code = cli_run(
        ["adjudication-audit", "--store", str(store_dir), "--action", "scorecard"],
        stdout=out,
    )
    assert code == 0
    cli_scorecard = json.loads(out.getvalue())
    assert cli_scorecard["spot_check_count"] == 3


def test_reproducible_ground_truth_benchmark_and_200_page_scale(tmp_path: Path) -> None:
    """Scenario 13: Reproducible Ground-Truth visual adjudication benchmark + 200-page
    performance benchmark."""

    # 1. Ground-Truth benchmark on 10 pages with mixed sharp/blurry/missing evidence.
    gt_specs = [
        {
            "primary": f"第{i}页真文。",
            "secondary": f"第{i}页假文。",
            "conflict_p": "真",
            "conflict_s": "假",
        }
        for i in range(8)
    ] + [
        {
            "primary": "第8页模糊。",
            "secondary": "第8页模湖。",
            "conflict_p": "糊",
            "conflict_s": "湖",
            "image_mode": "blurry",
        },
        {
            "primary": "第9页缺图。",
            "secondary": "第9页缺圈。",
            "conflict_p": "图",
            "conflict_s": "圈",
            "image_mode": "missing",
        },
    ]
    gt_dir, gt_store, gt_pid = _build_multi_page_store(tmp_path / "gt", gt_specs)
    ground_truth = {(i, 1): gt_specs[i]["primary"] for i in range(10)}

    def _primary_agent(meta: dict[str, object]) -> dict[str, object]:
        pg = int(meta["page_index"])  # type: ignore[arg-type]
        if pg < 5:
            return {"choice": "primary", "confidence": 0.95}
        if pg in (5, 6):
            # Medium confidence -> routed to verifier
            return {"choice": "primary" if pg == 5 else "secondary", "confidence": 0.78}
        return {"choice": "primary", "confidence": 0.50}

    def _verifier_agent(_meta: dict[str, object]) -> dict[str, object]:
        return {"choice": "primary", "confidence": 0.92}

    bench = run_visual_adjudication_benchmark(
        gt_store,
        gt_pid,
        ground_truth=ground_truth,
        primary_agent_fn=_primary_agent,
        verifier_agent_fn=_verifier_agent,
        store_root=gt_dir,
    )
    assert bench["total_evaluated"] == 10
    assert bench["high_confidence_accepted"] == 5
    assert bench["cross_verified_accepted"] == 1
    assert bench["cross_verified_caught_disagreements"] == 1
    assert bench["autonomous_accuracy"] == 1.0
    assert bench["false_auto_adjudication_rate"] == 0.0
    assert bench["evidence_errors"] == 1

    # 2. Large-scale 200-page project read/pattern discovery performance check.
    big_dir = tmp_path / "big200.scribeforge"
    (big_dir / "pages").mkdir(parents=True)
    big_store = SQLiteStore(big_dir / "project.sqlite3")
    big_store.initialize()
    big_pid = big_store.create_project("200 Page Volume", "vol.pdf", "feedface")
    box = BoundingBox(0.1, 0.2, 0.7, 0.05)
    for pg in range(200):
        big_store.add_page(big_pid, pg, f"pages/{pg}.png", 1000, 1400)
        p_line = OCRLine(f"第{pg}页他说:好的。", box, (OCRToken("好的", 0.92, box),))
        s_line = OCRLine(f"第{pg}页他说：好的。", box, (OCRToken("好的", 0.94, box),))
        p_id = big_store.record_ocr(big_pid, PageOCRResult(pg, "mineru", "1.0", (p_line,)))
        s_id = big_store.record_ocr(big_pid, PageOCRResult(pg, "paddleocr", "1.0", (s_line,)))
        al = PageAlignment(
            pg,
            "mineru",
            "paddleocr",
            (
                LineAlignment(
                    0,
                    0,
                    0.9,
                    0.0,
                    (AlignmentConflict(ConflictKind.PUNCTUATION, ":", "：", 4, 5, 4, 5),),
                ),
            ),
        )
        ver_id = big_store.record_verification(
            p_id,
            s_id,
            al,
            (
                PairRisk(
                    0, 0.78, (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH)
                ),
            ),
            (
                ReviewCandidate(
                    pg,
                    0,
                    0.78,
                    (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
                    box,
                ),
            ),
        )
        adjudicate_verification(big_store, big_pid, ver_id)

    t0 = time.perf_counter()
    big_server = ScribeForgeProofreadMCPServer(big_dir)
    summary = json.loads(
        big_server.call_tool("scribeforge_project_summary", {})["content"][0]["text"]
    )
    batch = json.loads(
        big_server.call_tool("scribeforge_next_review_batch", {"limit": 20})["content"][0]["text"]
    )
    elapsed_s = time.perf_counter() - t0
    assert summary["pages_total"] == 200
    assert summary["unresolved_review_items"] == 200
    assert summary["top_repeated_patterns"][0]["occurrences"] == 200
    assert summary["top_repeated_patterns"][0]["page_spread"] == 200
    assert batch["returned"] == 20
    assert elapsed_s < 20.0, f"200-page summary+batch took too long: {elapsed_s:.2f}s"


def test_edge_cases_calibration_rule_rollback_and_cli_audit_actions(tmp_path: Path) -> None:
    """Covers dry_run preview, rule_key rollback, spot-check strategies, calibration
    tiers, expired lease takeover, and CLI spot-check/rollback subcommands."""

    specs = [
        {
            "primary": f"第{i}页她说:好的。",
            "secondary": f"第{i}页她说：好的。",
            "conflict_kind": ConflictKind.PUNCTUATION,
            "conflict_p": ":",
            "conflict_s": "：",
            "risk_score": 0.78,
            "reasons": (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
        }
        for i in range(5)
    ]
    store_dir, store, pid = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)

    # 1. Dry-run preview on pattern apply writes 0 rows and returns meaningful preview.
    dry = json.loads(
        server.call_tool(
            "scribeforge_apply_pattern_decision",
            {
                "kind": "punctuation",
                "primary_text": ":",
                "secondary_text": "：",
                "choice": "secondary",
                "dry_run": True,
                "chunk_size": 2,
            },
        )["content"][0]["text"]
    )
    assert dry["dry_run"] is True
    assert dry["applied_count"] == 0
    assert dry["matched_count"] == 5

    # 2. Blind apply without verification_receipt is blocked cleanly.
    blind = json.loads(
        server.call_tool(
            "scribeforge_apply_pattern_decision",
            {
                "kind": "punctuation",
                "primary_text": ":",
                "secondary_text": "：",
                "choice": "secondary",
                "dry_run": False,
            },
        )["content"][0]["text"]
    )
    assert blind["blocked"] is True

    # 3. Verify samples and apply via receipt, then test CLI spot-check + rule_key rollback.
    ver = json.loads(
        server.call_tool(
            "scribeforge_verify_pattern_samples",
            {
                "kind": "punctuation",
                "primary_text": ":",
                "secondary_text": "：",
                "target_choice": "secondary",
                "sample_verifications": [
                    {"page_index": 0, "pair_index": 1, "choice": "secondary", "confidence": 0.96},
                    {"page_index": 2, "pair_index": 1, "choice": "secondary", "confidence": 0.96},
                    {"page_index": 4, "pair_index": 1, "choice": "secondary", "confidence": 0.96},
                ],
            },
        )["content"][0]["text"]
    )
    assert ver["bulk_allowed"] is True
    applied = json.loads(
        server.call_tool(
            "scribeforge_apply_pattern_decision",
            {
                "kind": "punctuation",
                "primary_text": ":",
                "secondary_text": "：",
                "choice": "secondary",
                "verification_receipt": ver["verification_receipt"],
                "verified_coords": [
                    {"page_index": 0, "pair_index": 1},
                    {"page_index": 2, "pair_index": 1},
                    {"page_index": 4, "pair_index": 1},
                ],
                "chunk_size": 10,
                "agent_name": "opencode-vision",
                "model_name": "qwen2.5-vl-7b",
            },
        )["content"][0]["text"]
    )
    assert applied["applied_count"] == 5
    rule_key = applied["rule_key"]

    # 4. Spot-check strategies via MCP and CLI.
    for strat in (
        "stratified_all",
        "random",
        "conflict_type",
        "agent_model",
        "confidence_tier",
        "batch_rule",
        "high_risk_pages",
    ):
        sc = json.loads(
            server.call_tool(
                "scribeforge_spot_check_sample",
                {"strategy": strat, "sample_size": 3},
            )["content"][0]["text"]
        )
        assert sc["strategy"] == strat
        assert len(sc["samples"]) == 3

    out_sc = io.StringIO()
    assert (
        cli_run(
            [
                "adjudication-audit",
                "--store",
                str(store_dir),
                "--action",
                "spot-check",
                "--strategy",
                "high_risk_pages",
                "--sample-size",
                "2",
            ],
            stdout=out_sc,
        )
        == 0
    )
    assert len(json.loads(out_sc.getvalue())["samples"]) == 2
    sampled_decision_id = int(json.loads(out_sc.getvalue())["samples"][0]["decision_id"])

    # 4b. CLI record-spot-check validation and confirmed feedback.
    out_missing = io.StringIO()
    assert (
        cli_run(
            [
                "adjudication-audit",
                "--store",
                str(store_dir),
                "--action",
                "record-spot-check",
            ],
            stdout=out_missing,
        )
        != 0
    )
    assert "error" in json.loads(out_missing.getvalue())

    out_fb = io.StringIO()
    assert (
        cli_run(
            [
                "adjudication-audit",
                "--store",
                str(store_dir),
                "--action",
                "record-spot-check",
                "--decision-id",
                str(sampled_decision_id),
                "--verdict",
                "confirmed",
                "--notes",
                "verified via desktop console",
            ],
            stdout=out_fb,
        )
        == 0
    )
    fb_payload = json.loads(out_fb.getvalue())
    assert fb_payload["human_verdict"] == "confirmed"
    assert fb_payload["updated_calibrated_policy"]["samples"] >= 1

    # 5. CLI dry-run rollback and real rule_key rollback restore all 5 items to queue.
    out_rb_dry = io.StringIO()
    assert (
        cli_run(
            [
                "adjudication-audit",
                "--store",
                str(store_dir),
                "--action",
                "rollback",
                "--rule-key",
                rule_key,
                "--reason",
                "test dry rollback",
                "--dry-run",
            ],
            stdout=out_rb_dry,
        )
        == 0
    )
    assert json.loads(out_rb_dry.getvalue())["dry_run"] is True

    out_rb = io.StringIO()
    assert (
        cli_run(
            [
                "adjudication-audit",
                "--store",
                str(store_dir),
                "--action",
                "rollback",
                "--rule-key",
                rule_key,
                "--reason",
                "rollback punctuation rule",
            ],
            stdout=out_rb,
        )
        == 0
    )
    rb_payload = json.loads(out_rb.getvalue())
    assert rb_payload["rolled_back_count"] == 5
    assert len(review_queue(store, pid)) == 5

    # 6. Lease claim, renewal by same agent, conflict check, and consumption work cleanly.
    claimed1, conflicted1 = store.claim_review_leases(
        pid, [(0, 1)], owner_agent="a1", ttl_seconds=60
    )
    assert len(claimed1) == 1
    assert conflicted1 == []
    claimed2, conflicted2 = store.claim_review_leases(
        pid, [(0, 1)], owner_agent="a1", ttl_seconds=60
    )
    assert len(claimed2) == 1
    assert conflicted2 == []
    ok_other, err_other = store.check_or_consume_lease(
        pid, 0, 1, agent_name="a2", release_on_match=False
    )
    assert ok_other is False and err_other is not None
    ok_bad_tok, err_bad_tok = store.check_or_consume_lease(
        pid, 0, 1, agent_name="a1", lease_token="wrong-token", release_on_match=True
    )
    assert ok_bad_tok is False and err_bad_tok is not None
    ok_consume, err_consume = store.check_or_consume_lease(
        pid,
        0,
        1,
        agent_name="a1",
        lease_token=claimed2[0]["lease_token"],
        release_on_match=True,
    )
    assert ok_consume is True and err_consume is None

    # 7. Dynamic calibration suspension & pattern sample validation edge cases.
    from scribeforge.pipeline.visual_adjudication import (
        CalibratedThreshold,
        classify_confidence_tier,
        evaluate_pattern_samples,
    )

    suspended = {
        "default": CalibratedThreshold(
            conflict_kind="default",
            base_threshold=0.90,
            calibrated_threshold=0.98,
            medium_floor=0.70,
            auto_adjudicate_allowed=False,
            pattern_bulk_allowed=False,
            samples=10,
            confirmed=6,
            corrected=4,
            unresolvable=0,
            accuracy=0.60,
        )
    }
    res_unreadable = classify_confidence_tier(
        conflict_kind="punctuation",
        reported_confidence=0.99,
        image_quality_status="ok",
        unreadable=True,
        calibrated=suspended,
    )
    assert res_unreadable["tier"] == "UNRESOLVABLE"
    res_med = classify_confidence_tier(
        conflict_kind="punctuation",
        reported_confidence=0.85,
        image_quality_status="ok",
        calibrated=suspended,
    )
    assert res_med["tier"] == "MEDIUM_CONFIDENCE"
    assert res_med["routing"] == "cross_verify"
    res_low = classify_confidence_tier(
        conflict_kind="punctuation",
        reported_confidence=0.50,
        image_quality_status="blurry",
        calibrated=suspended,
    )
    assert res_low["tier"] == "LOW_CONFIDENCE"
    assert res_low["routing"] == "defer_to_human"

    items = review_queue(store, pid)
    eval_invalid = evaluate_pattern_samples(
        store,
        pid,
        kind="punctuation",
        primary_text=":",
        secondary_text="：",
        target_choice="secondary",
        matching_items=items,
        sample_verifications=[
            "not-a-dict",  # type: ignore[list-item]
            {"page_index": 0},
            {"page_index": 999, "pair_index": 1, "choice": "secondary"},
            {
                "page_index": 0,
                "pair_index": 1,
                "choice": "secondary",
                "context_dependent": True,
                "image_quality_ok": False,
            },
            {"page_index": 0, "pair_index": 1, "choice": "secondary"},
        ],
    )
    assert eval_invalid["bulk_allowed"] is False
    assert len(eval_invalid["invalid_samples"]) == 3
    assert eval_invalid["context_dependent_count"] == 1
    assert eval_invalid["poor_quality_count"] == 1


def test_spot_check_visual_evidence_reuse_and_missing_image_error(tmp_path: Path) -> None:
    """A1: sample-evidence CLI & MCP reuse build_visual_evidence() and surface scan errors."""

    specs = [
        {
            "primary": "第一章 入山记",
            "secondary": "第一章 人山记",
            "conflict_p": "入",
            "conflict_s": "人",
        }
    ]
    store_dir, store, pid = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)
    items = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 5})["content"][0]["text"]
    )["items"]
    submitted = json.loads(
        server.call_tool(
            "scribeforge_submit_batch_decisions",
            {
                "agent_name": "opencode-vl",
                "model_name": "qwen2.5-vl-7b",
                "decisions": [
                    {
                        "page_index": items[0]["page_index"],
                        "pair_index": items[0]["pair_index"],
                        "choice": "primary",
                        "review_token": items[0]["review_token"],
                        "confidence": 0.95,
                    }
                ],
            },
        )["content"][0]["text"]
    )
    dec_id = submitted["accepted"][0]["decision_id"]

    # Spot-check sample includes OCR primary/secondary texts and persisted feedback (None initially).
    sample = json.loads(
        server.call_tool("scribeforge_spot_check_sample", {"sample_size": 5})["content"][0]["text"]
    )
    assert sample["sample_count"] == 1
    row = sample["samples"][0]
    assert row["primary_text"] == "第一章 入山记"
    assert row["secondary_text"] == "第一章 人山记"
    assert row["selected_text"] == "第一章 入山记"
    assert row["existing_feedback"] is None

    # CLI sample-evidence returns real base64 images for tight_crop, expanded_context, full_page.
    for mode in ("tight_crop", "expanded_context", "full_page"):
        out = io.StringIO()
        assert (
            cli_run(
                [
                    "adjudication-audit",
                    "--store",
                    str(store_dir),
                    "--action",
                    "sample-evidence",
                    "--decision-id",
                    str(dec_id),
                    "--view-mode",
                    mode,
                ],
                stdout=out,
            )
            == 0
        )
        ev = json.loads(out.getvalue())
        assert ev["decision_id"] == dec_id
        assert ev["view_mode"] == mode
        assert ev["image_base64"] is not None and len(ev["image_base64"]) > 20
        assert ev["image_error_code"] is None
        assert ev["primary_text"] == "第一章 入山记"
        assert ev["secondary_text"] == "第一章 人山记"
        assert ev["is_stale"] is False
        assert ev["source_image_unmodified"] is True

    # Missing/corrupt image is surfaced explicitly instead of silently falling back.
    page = store.list_pages(pid)[0]
    asset = Path(page.source_image)
    if not asset.is_absolute():
        asset = store_dir / asset
    asset.unlink()
    ev_missing = json.loads(
        server.call_tool(
            "scribeforge_spot_check_evidence",
            {"decision_id": dec_id, "view_mode": "tight_crop"},
        )["content"][0]["text"]
    )
    assert ev_missing["image_base64"] is None
    assert ev_missing["image_error_code"] is not None
    assert ev_missing["image_error_message"] is not None

    # CLI missing --decision-id returns fatal exit code with JSON error.
    out_err = io.StringIO()
    assert (
        cli_run(
            ["adjudication-audit", "--store", str(store_dir), "--action", "sample-evidence"],
            stdout=out_err,
        )
        != 0
    )
    assert "error" in json.loads(out_err.getvalue())


def test_spot_check_idempotency_concurrency_atomic_tx_and_rejections(tmp_path: Path) -> None:
    """A2/A4: duplicate protection, concurrency, atomic corrected write, and guard rejections."""

    from concurrent.futures import ThreadPoolExecutor

    specs = [
        {
            "primary": f"第{i}页入山。",
            "secondary": f"第{i}页人山。",
            "conflict_p": "入",
            "conflict_s": "人",
        }
        for i in range(4)
    ]
    store_dir, store, pid = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)
    items = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 10})["content"][0]["text"]
    )["items"]

    # Record one human decision (non-Agent) on page 0 to test non-Agent rejection.
    p0 = items[0]
    human_dec_id = store.append_decision(
        project_id=pid,
        page_index=p0["page_index"],
        pair_index=p0["pair_index"],
        selected_text="第0页入山。",
        actor="human",
        evidence_refs=(f"verification_run:{store.latest_verification_id(pid, p0['page_index'])}",),
    )

    # Submit 3 MCP Agent decisions on pages 1..3.
    submitted = json.loads(
        server.call_tool(
            "scribeforge_submit_batch_decisions",
            {
                "agent_name": "opencode-vl",
                "model_name": "qwen2.5-vl-7b",
                "decisions": [
                    {
                        "page_index": it["page_index"],
                        "pair_index": it["pair_index"],
                        "choice": "secondary",
                        "review_token": it["review_token"],
                        "confidence": 0.94,
                    }
                    for it in items[1:]
                ],
            },
        )["content"][0]["text"]
    )
    d1, d2, d3 = [a["decision_id"] for a in submitted["accepted"]]

    # 1. Reject non-Agent decision, non-existent / cross-project decision, and unchanged corrected_text.
    with pytest.raises(ValueError, match="not an MCP Agent decision"):
        store.record_spot_check_feedback_atomic(
            project_id=pid, decision_id=human_dec_id, human_verdict="confirmed"
        )
    with pytest.raises(ValueError, match="not found"):
        store.record_spot_check_feedback_atomic(
            project_id=pid, decision_id=999999, human_verdict="confirmed"
        )
    with pytest.raises(ValueError, match="must differ"):
        server.call_tool(
            "scribeforge_record_spot_check_feedback",
            {"decision_id": d1, "human_verdict": "corrected", "corrected_text": "第1页人山。"},
        )

    # 2. Concurrent duplicate submissions for d1 write strictly ONE active feedback row.
    def _submit_d1(_: int) -> dict[str, object]:
        return json.loads(
            server.call_tool(
                "scribeforge_record_spot_check_feedback",
                {"decision_id": d1, "human_verdict": "confirmed", "notes": "concurrent"},
            )["content"][0]["text"]
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_submit_d1, range(4)))
    assert len(store.list_calibration_feedback(pid, active_only=True)) == 1
    assert sum(1 for r in results if not r["duplicate"]) == 1
    assert sum(1 for r in results if r["duplicate"]) == 3
    assert len({r["feedback_id"] for r in results}) == 1

    # Persisted feedback shows up in spot-check sample after reload.
    sample = json.loads(
        server.call_tool("scribeforge_spot_check_sample", {"sample_size": 10})["content"][0]["text"]
    )
    d1_row = next(s for s in sample["samples"] if s["decision_id"] == d1)
    assert d1_row["existing_feedback"] is not None
    assert d1_row["existing_feedback"]["human_verdict"] == "confirmed"

    # 3. Atomic corrected write: if feedback INSERT fails, override decision is rolled back too.
    with store._connection() as conn:
        conn.execute(
            """
            CREATE TRIGGER fail_feedback_once
            BEFORE INSERT ON agent_calibration_feedback
            WHEN NEW.notes = 'trigger_abort'
            BEGIN
                SELECT RAISE(ABORT, 'simulated feedback insert failure');
            END;
            """
        )
    before_decisions = store.list_decisions(pid, items[2]["page_index"], items[2]["pair_index"])
    with pytest.raises(sqlite3.IntegrityError, match="simulated feedback insert failure"):
        server.call_tool(
            "scribeforge_record_spot_check_feedback",
            {
                "decision_id": d2,
                "human_verdict": "corrected",
                "corrected_text": "第2页入山。",
                "notes": "trigger_abort",
            },
        )
    after_decisions = store.list_decisions(pid, items[2]["page_index"], items[2]["pair_index"])
    assert len(after_decisions) == len(before_decisions)
    with store._connection() as conn:
        conn.execute("DROP TRIGGER fail_feedback_once")

    # 4. Normal corrected write succeeds atomically and duplicate corrected returns idempotently.
    corr1 = json.loads(
        server.call_tool(
            "scribeforge_record_spot_check_feedback",
            {
                "decision_id": d2,
                "human_verdict": "corrected",
                "corrected_text": "第2页入山。",
                "notes": "real fix",
            },
        )["content"][0]["text"]
    )
    assert corr1["duplicate"] is False
    assert corr1["override_decision_id"] is not None
    corr2 = json.loads(
        server.call_tool(
            "scribeforge_record_spot_check_feedback",
            {
                "decision_id": d2,
                "human_verdict": "corrected",
                "corrected_text": "第2页入山。",
            },
        )["content"][0]["text"]
    )
    assert corr2["duplicate"] is True
    assert corr2["override_decision_id"] is None

    # 5. Rolled-back decision is rejected for spot-check feedback.
    store.rollback_agent_decisions(project_id=pid, decision_ids=[d3], reason="rollback d3")
    with pytest.raises(ValueError, match="already been rolled back"):
        store.record_spot_check_feedback_atomic(
            project_id=pid, decision_id=d3, human_verdict="confirmed"
        )


def test_v22_to_v23_migration_preserves_history_and_deduplicates_feedback(tmp_path: Path) -> None:
    """A2: upgrading a v22 DB with duplicate calibration feedback keeps all rows and enforces v23."""

    specs = [
        {
            "primary": "第0页入山。",
            "secondary": "第0页人山。",
            "conflict_p": "入",
            "conflict_s": "人",
        }
    ]
    store_dir, store, pid = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)
    items = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 5})["content"][0]["text"]
    )["items"]
    submitted = json.loads(
        server.call_tool(
            "scribeforge_submit_batch_decisions",
            {
                "agent_name": "opencode-vl",
                "model_name": "qwen2.5-vl-7b",
                "decisions": [
                    {
                        "page_index": items[0]["page_index"],
                        "pair_index": items[0]["pair_index"],
                        "choice": "primary",
                        "review_token": items[0]["review_token"],
                        "confidence": 0.95,
                    }
                ],
            },
        )["content"][0]["text"]
    )
    dec_id = submitted["accepted"][0]["decision_id"]

    # Downgrade table back to v22 shape with two duplicate rows for the same decision_id.
    db_path = store._path
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP INDEX IF EXISTS idx_agent_calibration_active_unique")
        conn.execute("DROP INDEX IF EXISTS idx_agent_calibration_project_decision_active")
        conn.execute("DROP TABLE agent_calibration_feedback")
        conn.execute(
            """
            CREATE TABLE agent_calibration_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
                decision_id INTEGER NOT NULL REFERENCES decisions(id) ON DELETE RESTRICT,
                conflict_kind TEXT NOT NULL DEFAULT '',
                agent_name TEXT NOT NULL DEFAULT '',
                model_name TEXT NOT NULL DEFAULT '',
                reported_tier TEXT NOT NULL DEFAULT '',
                reported_confidence REAL,
                human_verdict TEXT NOT NULL CHECK(
                    human_verdict IN ('confirmed', 'corrected', 'unresolvable')
                ),
                corrected_text TEXT,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            INSERT INTO agent_calibration_feedback(
                project_id, decision_id, conflict_kind, agent_name, model_name,
                reported_tier, reported_confidence, human_verdict, notes
            ) VALUES (?, ?, 'substitution', 'opencode-vl', 'qwen', 'HIGH', 0.95, 'confirmed', 'old')
            """,
            (pid, dec_id),
        )
        conn.execute(
            """
            INSERT INTO agent_calibration_feedback(
                project_id, decision_id, conflict_kind, agent_name, model_name,
                reported_tier, reported_confidence, human_verdict, notes
            ) VALUES (?, ?, 'substitution', 'opencode-vl', 'qwen', 'HIGH', 0.95, 'corrected', 'new')
            """,
            (pid, dec_id),
        )
        conn.execute("PRAGMA user_version = 22")
        conn.commit()

    # Re-initialize triggers v22 -> v23 migration.
    reopened = SQLiteStore(db_path)
    reopened.initialize()

    all_rows = reopened.list_calibration_feedback(pid, active_only=False)
    active_rows = reopened.list_calibration_feedback(pid, active_only=True)
    assert len(all_rows) == 2  # Zero deletion!
    assert len(active_rows) == 1
    assert active_rows[0]["human_verdict"] == "corrected"
    assert active_rows[0]["notes"] == "new"
    older = next(r for r in all_rows if r["id"] != active_rows[0]["id"])
    assert older["is_active"] == 0
    assert older["superseded_by_id"] == active_rows[0]["id"]

    # Partial unique index blocks raw duplicate active INSERT.
    with pytest.raises(sqlite3.IntegrityError):
        reopened.record_calibration_feedback(
            project_id=pid,
            decision_id=dec_id,
            conflict_kind="substitution",
            agent_name="opencode-vl",
            model_name="qwen",
            reported_tier="HIGH",
            reported_confidence=0.95,
            human_verdict="confirmed",
        )


def test_calibration_accuracy_excludes_unresolvable_across_all_cases(tmp_path: Path) -> None:
    """A3: unresolvable is excluded from accuracy denominator and effective_samples."""

    from scribeforge.pipeline.visual_adjudication import (
        compute_adjudication_scorecard,
        compute_calibrated_thresholds,
    )

    specs = [
        {
            "primary": f"第{i}页入山。",
            "secondary": f"第{i}页人山。",
            "conflict_p": "入",
            "conflict_s": "人",
        }
        for i in range(10)
    ]
    store_dir, store, pid = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)
    items = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 10})["content"][0]["text"]
    )["items"]
    submitted = json.loads(
        server.call_tool(
            "scribeforge_submit_batch_decisions",
            {
                "agent_name": "opencode-vl",
                "model_name": "qwen2.5-vl-7b",
                "decisions": [
                    {
                        "page_index": it["page_index"],
                        "pair_index": it["pair_index"],
                        "choice": "secondary",
                        "review_token": it["review_token"],
                        "confidence": 0.94,
                    }
                    for it in items
                ],
            },
        )["content"][0]["text"]
    )
    dids = [a["decision_id"] for a in submitted["accepted"]]

    # Case 1: 3 unresolvable only -> accuracy=None, effective=0, sufficient_data=False, still allowed.
    for did in dids[:3]:
        store.record_calibration_feedback(
            project_id=pid,
            decision_id=did,
            conflict_kind="substitution",
            agent_name="opencode-vl",
            model_name="qwen2.5-vl-7b",
            reported_tier="HIGH",
            reported_confidence=0.94,
            human_verdict="unresolvable",
        )
    cal = compute_calibrated_thresholds(store, pid)["substitution"]
    assert cal.samples == 3
    assert cal.effective_samples == 0
    assert cal.unresolvable == 3
    assert cal.accuracy is None
    assert cal.sufficient_data is False
    assert cal.auto_adjudicate_allowed is True
    assert cal.pattern_bulk_allowed is True

    sc = compute_adjudication_scorecard(store, pid)
    assert sc["spot_check_count"] == 3
    assert sc["spot_check_effective_count"] == 0
    assert sc["spot_check_unresolvable"] == 3
    assert sc["spot_check_accuracy"] is None
    assert sc["spot_check_sufficient_data"] is False
    assert sc["accuracy_by_conflict_type"]["substitution"]["accuracy"] is None
    assert sc["accuracy_by_conflict_type"]["substitution"]["unresolvable"] == 3

    # Case 2: add 2 confirmed -> effective=2 (<3), accuracy=1.0, sufficient_data=False.
    for did in dids[3:5]:
        store.record_calibration_feedback(
            project_id=pid,
            decision_id=did,
            conflict_kind="substitution",
            agent_name="opencode-vl",
            model_name="qwen2.5-vl-7b",
            reported_tier="HIGH",
            reported_confidence=0.94,
            human_verdict="confirmed",
        )
    cal2 = compute_calibrated_thresholds(store, pid)["substitution"]
    assert cal2.samples == 5
    assert cal2.effective_samples == 2
    assert cal2.accuracy == 1.0
    assert cal2.sufficient_data is False
    assert cal2.calibrated_threshold == cal2.base_threshold

    # Case 3: add 1 confirmed (total 3 confirmed, 0 corrected, 3 unresolvable) -> accuracy=1.0, NOT 0.5!
    store.record_calibration_feedback(
        project_id=pid,
        decision_id=dids[5],
        conflict_kind="substitution",
        agent_name="opencode-vl",
        model_name="qwen2.5-vl-7b",
        reported_tier="HIGH",
        reported_confidence=0.94,
        human_verdict="confirmed",
    )
    cal3 = compute_calibrated_thresholds(store, pid)["substitution"]
    assert cal3.effective_samples == 3
    assert cal3.accuracy == 1.0
    assert cal3.sufficient_data is True
    assert cal3.auto_adjudicate_allowed is True
    assert cal3.pattern_bulk_allowed is True

    # Case 4: add 1 corrected (3 confirmed, 1 corrected, 3 unresolvable) -> accuracy=0.75 -> bulk disabled!
    store.record_calibration_feedback(
        project_id=pid,
        decision_id=dids[6],
        conflict_kind="substitution",
        agent_name="opencode-vl",
        model_name="qwen2.5-vl-7b",
        reported_tier="HIGH",
        reported_confidence=0.94,
        human_verdict="corrected",
        corrected_text="第6页入山。",
    )
    cal4 = compute_calibrated_thresholds(store, pid)["substitution"]
    assert cal4.effective_samples == 4
    assert cal4.accuracy == 0.75
    assert cal4.auto_adjudicate_allowed is True
    assert cal4.pattern_bulk_allowed is False
    assert cal4.calibrated_threshold > cal4.base_threshold

    # Case 5: add 2 more corrected (3 confirmed, 3 corrected) -> accuracy=0.50 -> auto suspended!
    for did in dids[7:9]:
        store.record_calibration_feedback(
            project_id=pid,
            decision_id=did,
            conflict_kind="substitution",
            agent_name="opencode-vl",
            model_name="qwen2.5-vl-7b",
            reported_tier="HIGH",
            reported_confidence=0.94,
            human_verdict="corrected",
            corrected_text="修正",
        )
    cal5 = compute_calibrated_thresholds(store, pid)["substitution"]
    assert cal5.effective_samples == 6
    assert cal5.accuracy == 0.5
    assert cal5.auto_adjudicate_allowed is False
    assert cal5.pattern_bulk_allowed is False


def test_rollback_snapshot_consistency_locks_to_previewed_decision_ids(tmp_path: Path) -> None:
    """A5: confirming rollback with previewed matched_decision_ids prevents scope expansion."""

    specs = [
        {
            "primary": f"第{i}页她说:好。",
            "secondary": f"第{i}页她说：好。",
            "conflict_kind": ConflictKind.PUNCTUATION,
            "conflict_p": ":",
            "conflict_s": "：",
            "risk_score": 0.78,
            "reasons": (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
        }
        for i in range(4)
    ]
    store_dir, store, pid = _build_multi_page_store(tmp_path, specs)
    server = ScribeForgeProofreadMCPServer(store_dir)
    items = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 10})["content"][0]["text"]
    )["items"]

    # First batch of 2 items under rule_key.
    batch1 = json.loads(
        server.call_tool(
            "scribeforge_submit_batch_decisions",
            {
                "agent_name": "opencode-vl",
                "model_name": "qwen2.5-vl-7b",
                "decisions": [
                    {
                        "page_index": it["page_index"],
                        "pair_index": it["pair_index"],
                        "choice": "secondary",
                        "review_token": it["review_token"],
                        "confidence": 0.95,
                    }
                    for it in items[:2]
                ],
            },
        )["content"][0]["text"]
    )
    batch_id = batch1["batch_id"]

    # Dry-run preview returns exact matched_decision_ids (2 items).
    preview = store.rollback_agent_decisions(
        project_id=pid, batch_id=batch_id, reason="preview", dry_run=True
    )
    assert preview["rolled_back_count"] == 2
    previewed_ids = preview["matched_decision_ids"]
    assert len(previewed_ids) == 2

    # Simulate a 3rd decision concurrently linked to the same batch after preview.
    batch2 = json.loads(
        server.call_tool(
            "scribeforge_submit_batch_decisions",
            {
                "agent_name": "opencode-vl",
                "model_name": "qwen2.5-vl-7b",
                "decisions": [
                    {
                        "page_index": items[2]["page_index"],
                        "pair_index": items[2]["pair_index"],
                        "choice": "secondary",
                        "review_token": items[2]["review_token"],
                        "confidence": 0.95,
                    }
                ],
            },
        )["content"][0]["text"]
    )
    extra_dec_id = batch2["accepted"][0]["decision_id"]
    with store._connection() as conn:
        conn.execute(
            "UPDATE agent_batch_decisions SET batch_id = ? WHERE decision_id = ?",
            (batch_id, extra_dec_id),
        )

    # Execute rollback via CLI locked to previewed_ids -> rolls back ONLY the 2 previewed IDs.
    out = io.StringIO()
    assert (
        cli_run(
            [
                "adjudication-audit",
                "--store",
                str(store_dir),
                "--action",
                "rollback",
                "--batch-id",
                batch_id,
                "--decision-ids",
                ",".join(str(i) for i in previewed_ids),
                "--reason",
                "locked rollback",
            ],
            stdout=out,
        )
        == 0
    )
    rb = json.loads(out.getvalue())
    assert rb["rolled_back_count"] == 2
    assert rb["matched_decision_ids"] == previewed_ids
    # Extra decision remains active (not rolled back!).
    active_ids = {
        d["decision_id"]
        for d in json.loads(
            server.call_tool("scribeforge_spot_check_sample", {"sample_size": 10})["content"][0][
                "text"
            ]
        )["samples"]
    }
    assert extra_dec_id in active_ids
    assert all(did not in active_ids for did in previewed_ids)

    # Re-running on already-rolled-back IDs reports already_rolled_back_count cleanly.
    rb_again = store.rollback_agent_decisions(
        project_id=pid, decision_ids=previewed_ids, reason="repeat"
    )
    assert rb_again["rolled_back_count"] == 0
    assert rb_again["already_rolled_back_count"] == 2
    assert rb_again["already_rolled_back_ids"] == previewed_ids


def _default_escalation_specs(count: int = 4) -> list[dict[str, object]]:
    return [
        {
            "primary": f"第{i + 1}页正文：旧版印刷。",
            "secondary": f"第{i + 1}页正文:旧版印刷。",
            "conflict_kind": ConflictKind.PUNCTUATION,
            "conflict_p": "：",
            "conflict_s": ":",
            "risk_score": 0.78,
            "reasons": (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
        }
        for i in range(count)
    ]


def test_escalations_prevent_infinite_loop_and_auto_resolve_on_decision(tmp_path: Path) -> None:
    """Deferred AI items persist as active escalations, are skipped on subsequent
    queue polls by default (preventing infinite loops), and auto-clear once resolved.
    """
    store_dir, _store, _pid = _build_multi_page_store(tmp_path, _default_escalation_specs())
    server = ScribeForgeProofreadMCPServer(store_dir)

    initial_batch = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 10})["content"][0]["text"]
    )
    assert len(initial_batch["items"]) >= 3
    first = initial_batch["items"][0]
    second = initial_batch["items"][1]

    # 1. Agent marks first item unresolvable -> persisted escalation, written=False.
    unres = json.loads(
        server.call_tool(
            "scribeforge_submit_review_decision",
            {
                "page_index": first["page_index"],
                "pair_index": first["pair_index"],
                "choice": "unresolvable",
                "review_token": first["review_token"],
                "agent_name": "opencode",
                "model_name": "qwen2.5-vl-7b",
                "rationale": "ink smudge obscures the character",
            },
        )["content"][0]["text"]
    )
    assert unres["written"] is False
    assert unres["routing"] == "human_unresolvable"
    assert isinstance(unres["escalation_id"], int) and unres["escalation_id"] > 0

    # 2. Agent submits low confidence with enforce_confidence_tier=True -> persisted escalation.
    low_conf = json.loads(
        server.call_tool(
            "scribeforge_submit_batch_decisions",
            {
                "agent_name": "opencode",
                "model_name": "qwen2.5-vl-7b",
                "enforce_confidence_tier": True,
                "decisions": [
                    {
                        "page_index": second["page_index"],
                        "pair_index": second["pair_index"],
                        "choice": "primary",
                        "review_token": second["review_token"],
                        "confidence": 0.42,
                        "rationale": "ambiguous stroke",
                    }
                ],
            },
        )["content"][0]["text"]
    )
    assert low_conf["deferred_count"] == 1
    assert low_conf["deferred"][0]["escalation_id"] > 0

    # 3. Default next_review_batch & claim_review_batch skip both escalated items.
    after_batch = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 10})["content"][0]["text"]
    )
    assert after_batch["skipped_escalated_count"] == 2
    returned_coords = {(it["page_index"], it["pair_index"]) for it in after_batch["items"]}
    assert (first["page_index"], first["pair_index"]) not in returned_coords
    assert (second["page_index"], second["pair_index"]) not in returned_coords

    # Stronger model can opt in via include_escalated=True.
    retry_batch = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 10, "include_escalated": True})[
            "content"
        ][0]["text"]
    )
    assert retry_batch["skipped_escalated_count"] == 0
    retry_coords = {(it["page_index"], it["pair_index"]) for it in retry_batch["items"]}
    assert (first["page_index"], first["pair_index"]) in retry_coords

    # 4. Scorecard & list_escalations expose the 2 active escalations with OCR text.
    scorecard = json.loads(
        server.call_tool("scribeforge_adjudication_scorecard", {})["content"][0]["text"]
    )
    assert scorecard["active_escalations_count"] == 2
    assert scorecard["escalations_by_routing"]["human_unresolvable"] == 1

    esc_list = json.loads(
        server.call_tool("scribeforge_list_escalations", {})["content"][0]["text"]
    )
    assert esc_list["total_active"] == 2
    assert len(esc_list["items"]) == 2
    assert esc_list["items"][0]["primary_text"] is not None

    # 5. CLI adjudication-audit --action escalations returns the same JSON cleanly.
    out = io.StringIO()
    assert (
        cli_run(
            ["adjudication-audit", "--store", str(store_dir), "--action", "escalations"],
            stdout=out,
        )
        == 0
    )
    cli_esc = json.loads(out.getvalue())
    assert cli_esc["total_active"] == 2

    # 6. Resolving the first item automatically clears its active escalation.
    resolved = json.loads(
        server.call_tool(
            "scribeforge_submit_review_decision",
            {
                "page_index": first["page_index"],
                "pair_index": first["pair_index"],
                "choice": "secondary",
                "review_token": first["review_token"],
                "agent_name": "strong-verifier",
                "model_name": "qwen2.5-vl-72b",
                "confidence": 0.99,
            },
        )["content"][0]["text"]
    )
    assert resolved["written"] is True
    after_resolve = json.loads(
        server.call_tool("scribeforge_list_escalations", {})["content"][0]["text"]
    )
    assert after_resolve["total_active"] == 1
    assert all(
        (it["page_index"], it["pair_index"]) != (first["page_index"], first["pair_index"])
        for it in after_resolve["items"]
    )


def test_cross_verification_disagreement_persists_escalation(tmp_path: Path) -> None:
    """Disagreed dual-agent cross-verification persists a human_cross_verify_disagreement escalation."""
    store_dir, _store, _pid = _build_multi_page_store(tmp_path, _default_escalation_specs(2))
    server = ScribeForgeProofreadMCPServer(store_dir)
    item = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 1})["content"][0]["text"]
    )["items"][0]

    xver = json.loads(
        server.call_tool(
            "scribeforge_submit_cross_verification",
            {
                "page_index": item["page_index"],
                "pair_index": item["pair_index"],
                "review_token": item["review_token"],
                "primary_agent": "agent-a",
                "primary_model": "model-a",
                "primary_choice": "primary",
                "primary_confidence": 0.78,
                "verifier_agent": "agent-b",
                "verifier_model": "model-b",
                "verifier_choice": "secondary",
                "verifier_confidence": 0.81,
            },
        )["content"][0]["text"]
    )
    assert xver["written"] is False
    assert xver["agreed"] is False
    assert xver["escalation_id"] > 0

    filtered = json.loads(
        server.call_tool(
            "scribeforge_list_escalations", {"routing": "human_cross_verify_disagreement"}
        )["content"][0]["text"]
    )
    assert filtered["returned"] == 1
    assert filtered["items"][0]["routing"] == "human_cross_verify_disagreement"


def test_lease_visibility_and_forced_release_via_mcp_and_cli(tmp_path: Path) -> None:
    """Active multi-agent leases are visible in scorecard/MCP/CLI and can be safely released."""
    store_dir, _store, _pid = _build_multi_page_store(tmp_path, _default_escalation_specs(3))
    server = ScribeForgeProofreadMCPServer(store_dir)

    claimed = json.loads(
        server.call_tool(
            "scribeforge_claim_review_batch",
            {"agent_name": "crashed-opencode", "limit": 2, "ttl_seconds": 600},
        )["content"][0]["text"]
    )
    assert claimed["claimed_count"] == 2

    scorecard = json.loads(
        server.call_tool("scribeforge_adjudication_scorecard", {})["content"][0]["text"]
    )
    assert scorecard["active_leases_count"] == 2

    out_list = io.StringIO()
    assert (
        cli_run(
            ["adjudication-audit", "--store", str(store_dir), "--action", "leases"],
            stdout=out_list,
        )
        == 0
    )
    leases_payload = json.loads(out_list.getvalue())
    assert leases_payload["active_count"] == 2
    assert leases_payload["by_owner"]["crashed-opencode"] == 2

    # Release via CLI --action release-leases --owner-agent crashed-opencode
    out_rel = io.StringIO()
    assert (
        cli_run(
            [
                "adjudication-audit",
                "--store",
                str(store_dir),
                "--action",
                "release-leases",
                "--owner-agent",
                "crashed-opencode",
            ],
            stdout=out_rel,
        )
        == 0
    )
    rel_payload = json.loads(out_rel.getvalue())
    assert rel_payload["released_count"] == 2
    assert rel_payload["active_count"] == 0

    # Another agent can now immediately claim those items without waiting for TTL expiry.
    reclaimed = json.loads(
        server.call_tool(
            "scribeforge_claim_review_batch",
            {"agent_name": "fresh-opencode", "limit": 2, "ttl_seconds": 300},
        )["content"][0]["text"]
    )
    assert reclaimed["claimed_count"] == 2
    assert reclaimed["conflicted_count"] == 0


def test_unresolvable_and_low_confidence_enforce_token_lease_and_human_protection(
    tmp_path: Path,
) -> None:
    """unresolvable & low-confidence deferrals MUST NOT bypass review_token, lease, or human guards."""
    store_dir, store, pid = _build_multi_page_store(tmp_path, _default_escalation_specs(3))
    server = ScribeForgeProofreadMCPServer(store_dir)

    batch = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 5})["content"][0]["text"]
    )
    item0, item1 = batch["items"][0], batch["items"][1]

    # 1. Stale review_token on unresolvable MUST be rejected and create zero escalations.
    with pytest.raises(Exception, match="stale review_token"):
        server.call_tool(
            "scribeforge_submit_review_decision",
            {
                "page_index": item0["page_index"],
                "pair_index": item0["pair_index"],
                "choice": "unresolvable",
                "review_token": "bogus-stale-token",
                "agent_name": "agent-a",
            },
        )
    assert store.list_active_escalations(pid) == []

    # 2. Item leased by agent-a CANNOT be escalated by agent-b.
    claimed = json.loads(
        server.call_tool(
            "scribeforge_claim_review_batch",
            {"agent_name": "agent-a", "limit": 1, "ttl_seconds": 300},
        )["content"][0]["text"]
    )
    assert claimed["claimed_count"] == 1
    c0 = claimed["items"][0]
    with pytest.raises(Exception, match="leased by another agent"):
        server.call_tool(
            "scribeforge_submit_review_decision",
            {
                "page_index": c0["page_index"],
                "pair_index": c0["pair_index"],
                "choice": "unresolvable",
                "review_token": c0["review_token"],
                "agent_name": "agent-b",
            },
        )
    assert store.list_active_escalations(pid) == []
    assert len(store.list_active_leases(pid)) == 1

    # 3. Once a human adjudicates item1, neither unresolvable nor low-confidence may escalate it.
    store.append_decision(
        project_id=pid,
        page_index=item1["page_index"],
        pair_index=item1["pair_index"],
        selected_text=item1["primary_text"],
        actor=DecisionActor.HUMAN.value,
        evidence_refs=("human:audit",),
    )
    with pytest.raises(Exception, match="already adjudicated by a human"):
        server.call_tool(
            "scribeforge_submit_review_decision",
            {
                "page_index": item1["page_index"],
                "pair_index": item1["pair_index"],
                "choice": "unresolvable",
                "review_token": item1["review_token"],
                "agent_name": "agent-a",
            },
        )
    with pytest.raises(Exception, match="already adjudicated by a human"):
        server.call_tool(
            "scribeforge_submit_review_decision",
            {
                "page_index": item1["page_index"],
                "pair_index": item1["pair_index"],
                "choice": "primary",
                "review_token": item1["review_token"],
                "agent_name": "agent-a",
                "confidence": 0.35,
                "enforce_confidence_tier": True,
            },
        )
    assert store.list_active_escalations(pid) == []


def test_cross_verification_releases_lease_on_escalation_and_blocks_other_agent(
    tmp_path: Path,
) -> None:
    """Cross-verification disagreement and degraded deferral MUST check and release leases."""
    store_dir, store, pid = _build_multi_page_store(tmp_path, _default_escalation_specs(2))
    server = ScribeForgeProofreadMCPServer(store_dir)

    claimed = json.loads(
        server.call_tool(
            "scribeforge_claim_review_batch",
            {"agent_name": "agent-a", "limit": 2, "ttl_seconds": 300},
        )["content"][0]["text"]
    )
    assert claimed["claimed_count"] == 2
    it0, it1 = claimed["items"][0], claimed["items"][1]

    # Another agent cannot submit cross-verification on agent-a's leased item.
    with pytest.raises(Exception, match="leased by another agent"):
        server.call_tool(
            "scribeforge_submit_cross_verification",
            {
                "page_index": it0["page_index"],
                "pair_index": it0["pair_index"],
                "review_token": it0["review_token"],
                "primary_agent": "agent-intruder",
                "primary_choice": "primary",
                "verifier_agent": "agent-v",
                "verifier_choice": "secondary",
            },
        )

    # Disagreement by owning agent persists escalation AND releases its lease.
    dis = json.loads(
        server.call_tool(
            "scribeforge_submit_cross_verification",
            {
                "page_index": it0["page_index"],
                "pair_index": it0["pair_index"],
                "review_token": it0["review_token"],
                "lease_token": it0["lease_token"],
                "primary_agent": "agent-a",
                "primary_choice": "primary",
                "verifier_agent": "agent-v",
                "verifier_choice": "secondary",
            },
        )["content"][0]["text"]
    )
    assert dis["escalation_id"] > 0
    assert len(store.list_active_leases(pid)) == 1

    # Degraded single-agent deferral by owning agent also releases its lease.
    deg = json.loads(
        server.call_tool(
            "scribeforge_submit_cross_verification",
            {
                "page_index": it1["page_index"],
                "pair_index": it1["pair_index"],
                "review_token": it1["review_token"],
                "lease_token": it1["lease_token"],
                "primary_agent": "agent-a",
                "primary_choice": "primary",
                "verifier_available": False,
                "allow_degraded_single_agent_write": False,
            },
        )["content"][0]["text"]
    )
    assert deg["escalation_id"] > 0
    assert len(store.list_active_leases(pid)) == 0


def test_release_leases_conjunction_and_strict_bool_parsing(tmp_path: Path) -> None:
    """Passing both owner_agent and lease_token requires BOTH to match; string 'false' is rejected."""
    store_dir, store, pid = _build_multi_page_store(tmp_path, _default_escalation_specs(2))
    server = ScribeForgeProofreadMCPServer(store_dir)

    c_a = json.loads(
        server.call_tool(
            "scribeforge_claim_review_batch",
            {"agent_name": "agent-a", "limit": 1, "ttl_seconds": 300},
        )["content"][0]["text"]
    )
    c_b = json.loads(
        server.call_tool(
            "scribeforge_claim_review_batch",
            {"agent_name": "agent-b", "offset": 1, "limit": 1, "ttl_seconds": 300},
        )["content"][0]["text"]
    )
    token_b = c_b["items"][0]["lease_token"]
    assert c_a["claimed_count"] == 1 and c_b["claimed_count"] == 1

    # Mismatched owner_agent + lease_token must NOT release agent-b's lease.
    mismatch = json.loads(
        server.call_tool(
            "scribeforge_manage_leases",
            {"action": "release", "owner_agent": "agent-a", "lease_token": token_b},
        )["content"][0]["text"]
    )
    assert mismatch["released_count"] == 0
    assert mismatch["active_count"] == 2

    # String "false" for force_all MUST be rejected rather than coerced to True.
    with pytest.raises(ValueError, match="force_all must be a boolean"):
        server.call_tool(
            "scribeforge_manage_leases",
            {"action": "release", "force_all": "false"},
        )
    assert len(store.list_active_leases(pid)) == 2

    # CLI release-leases with no target flags MUST return clean JSON error + non-zero exit code.
    out_err = io.StringIO()
    exit_code = cli_run(
        ["adjudication-audit", "--store", str(store_dir), "--action", "release-leases"],
        stdout=out_err,
    )
    assert exit_code != 0
    err_payload = json.loads(out_err.getvalue())
    assert "error" in err_payload
    assert len(store.list_active_leases(pid)) == 2


def test_stale_escalations_excluded_after_newer_verification_run(tmp_path: Path) -> None:
    """Re-verifying a page supersedes prior escalations so stale counts never leak to scorecard."""
    store_dir = tmp_path / "reverify.scribeforge"
    pages_dir = store_dir / "pages"
    pages_dir.mkdir(parents=True)
    _make_text_scan(pages_dir / "p0.png", sharp=True)
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    pid = store.create_project("Reverify Test", "reverify.pdf", "deadbeef02")
    store.add_page(pid, 0, "pages/p0.png", 1000, 1400)
    b0 = BoundingBox(0.1, 0.18, 0.75, 0.05)
    p1 = store.record_ocr(
        pid,
        PageOCRResult(
            0, "mineru", "1.0", (OCRLine("旧版正文：", b0, (OCRToken("旧版正文：", 0.91, b0),)),)
        ),
    )
    s1 = store.record_ocr(
        pid,
        PageOCRResult(
            0, "paddleocr", "1.0", (OCRLine("旧版正文:", b0, (OCRToken("旧版正文:", 0.88, b0),)),)
        ),
    )
    align1 = PageAlignment(
        0,
        "mineru",
        "paddleocr",
        (
            LineAlignment(
                0,
                0,
                0.85,
                0.0,
                (AlignmentConflict(ConflictKind.PUNCTUATION, "：", ":", 4, 5, 4, 5),),
            ),
        ),
    )
    store.record_verification(
        p1,
        s1,
        align1,
        (PairRisk(0, 0.78, (RiskReason.PUNCTUATION_DISAGREEMENT,)),),
        (ReviewCandidate(0, 0, 0.78, (RiskReason.PUNCTUATION_DISAGREEMENT,), b0),),
    )
    server = ScribeForgeProofreadMCPServer(store_dir)

    item = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 5})["content"][0]["text"]
    )["items"][0]
    server.call_tool(
        "scribeforge_submit_review_decision",
        {
            "page_index": item["page_index"],
            "pair_index": item["pair_index"],
            "choice": "unresolvable",
            "review_token": item["review_token"],
            "agent_name": "agent-a",
        },
    )
    assert store.count_active_escalations_by_routing(pid) == {"human_unresolvable": 1}

    # Record a newer OCR + verification run on page 0 -> old escalation is now stale.
    b_main = BoundingBox(0.1, 0.18, 0.75, 0.05)
    p2 = store.record_ocr(
        pid,
        PageOCRResult(
            0,
            "mineru",
            "2.0",
            (OCRLine("新版正文：", b_main, (OCRToken("新版正文：", 0.99, b_main),)),),
        ),
    )
    s2 = store.record_ocr(
        pid,
        PageOCRResult(
            0,
            "paddleocr",
            "2.0",
            (OCRLine("新版正文:", b_main, (OCRToken("新版正文:", 0.95, b_main),)),),
        ),
    )
    align2 = PageAlignment(
        0,
        "mineru",
        "paddleocr",
        (
            LineAlignment(
                0,
                0,
                0.85,
                0.0,
                (AlignmentConflict(ConflictKind.PUNCTUATION, "：", ":", 4, 5, 4, 5),),
            ),
        ),
    )
    risks2 = (PairRisk(0, 0.72, (RiskReason.PUNCTUATION_DISAGREEMENT,)),)
    cands2 = (ReviewCandidate(0, 0, 0.72, (RiskReason.PUNCTUATION_DISAGREEMENT,), b_main),)
    ver2 = store.record_verification(p2, s2, align2, risks2, cands2)
    adjudicate_verification(store, pid, ver2)

    assert store.count_active_escalations_by_routing(pid) == {}
    assert store.list_active_escalations(pid) == []
    scorecard = json.loads(
        server.call_tool("scribeforge_adjudication_scorecard", {})["content"][0]["text"]
    )
    assert scorecard["active_escalations_count"] == 0


def test_list_escalations_caches_verification_and_marks_stale_vlm_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_tool_list_escalations caches per verification_id and preserves OCR text on stale VLM token."""
    from scribeforge.domain.vlm import VLMReading

    store_dir, store, pid = _build_multi_page_store(
        tmp_path,
        [
            {
                "primary": "甲行正文：",
                "secondary": "甲行正文:",
                "conflict_kind": ConflictKind.PUNCTUATION,
                "conflict_p": "：",
                "conflict_s": ":",
                "risk_score": 0.78,
                "reasons": (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
            },
            {
                "primary": "乙行正文：",
                "secondary": "乙行正文:",
                "conflict_kind": ConflictKind.PUNCTUATION,
                "conflict_p": "：",
                "conflict_s": ":",
                "risk_score": 0.78,
                "reasons": (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
            },
        ],
    )
    server = ScribeForgeProofreadMCPServer(store_dir)

    batch = json.loads(
        server.call_tool("scribeforge_next_review_batch", {"limit": 5})["content"][0]["text"]
    )["items"]
    assert len(batch) >= 2
    first = batch[0]
    second = batch[1]

    for item in (first, second):
        server.call_tool(
            "scribeforge_submit_review_decision",
            {
                "page_index": item["page_index"],
                "pair_index": item["pair_index"],
                "choice": "unresolvable",
                "review_token": item["review_token"],
                "agent_name": "agent-cache",
            },
        )

    # Record a newer VLM review on the first item's page -> its review_token becomes stale.
    ver_id = store.latest_verification_id(pid, int(first["page_index"]))
    record = store.load_verification(ver_id)
    cand = next(c for c in record.candidates if c.pair_index == int(first["pair_index"]))
    store.record_vlm_review(
        ver_id,
        VLMReading(
            page_index=int(first["page_index"]),
            pair_index=cand.pair_index,
            model="qwen2.5-vl-7b",
            model_version="1.0",
            text=first["primary_text"],
            uncertain=False,
        ),
        crop_path="crops/p0_0.png",
        crop_sha256="a" * 64,
    )

    # Count load_verification calls to verify per-verification_id caching.
    load_calls: list[int] = []
    orig_load = SQLiteStore.load_verification

    def _counting_load(self: SQLiteStore, vid: int) -> object:
        load_calls.append(vid)
        return orig_load(self, vid)

    monkeypatch.setattr(SQLiteStore, "load_verification", _counting_load)

    esc = json.loads(server.call_tool("scribeforge_list_escalations", {})["content"][0]["text"])
    assert esc["returned"] == 2
    distinct_vids = {int(it["verification_id"]) for it in esc["items"]}
    assert len(load_calls) == len(distinct_vids)

    by_coord = {(it["page_index"], it["pair_index"]): it for it in esc["items"]}
    stale_item = by_coord[(first["page_index"], first["pair_index"])]
    assert stale_item["is_stale_token"] is True
    assert stale_item["primary_text"] == first["primary_text"]
    assert stale_item["secondary_text"] == first["secondary_text"]
    assert stale_item["score"] is not None


def test_cross_verification_guard_failure_marks_batch_failed(tmp_path: Path) -> None:
    """Guard errors during cross-verification write must transition the batch to failed, not stuck running."""
    from scribeforge.mcp_server import AgentDecisionGuardError

    store_dir, store, pid = _build_multi_page_store(
        tmp_path,
        [
            {
                "primary": "正文：",
                "secondary": "正文:",
                "conflict_kind": ConflictKind.PUNCTUATION,
                "conflict_p": "：",
                "conflict_s": ":",
                "risk_score": 0.78,
                "reasons": (RiskReason.PUNCTUATION_DISAGREEMENT, RiskReason.SPATIAL_MISMATCH),
            }
        ],
    )
    server = ScribeForgeProofreadMCPServer(store_dir)

    claimed = json.loads(
        server.call_tool(
            "scribeforge_claim_review_batch",
            {"agent_name": "owner-agent", "limit": 1, "ttl_seconds": 300},
        )["content"][0]["text"]
    )
    item = claimed["items"][0]

    # Another agent tries an agreed cross-verification without owning the lease -> lease_conflict.
    batch_id = "xver-guard-fail-01"
    with pytest.raises(AgentDecisionGuardError) as exc_info:
        server.call_tool(
            "scribeforge_submit_cross_verification",
            {
                "page_index": item["page_index"],
                "pair_index": item["pair_index"],
                "review_token": item["review_token"],
                "primary_agent": "other-agent",
                "primary_choice": "primary",
                "primary_confidence": 0.95,
                "verifier_agent": "verifier-b",
                "verifier_choice": "primary",
                "verifier_confidence": 0.94,
                "batch_id": batch_id,
            },
        )
    assert exc_info.value.code == "lease_conflict"

    batches = {b["batch_id"]: b for b in store.list_agent_batches(pid)}
    assert batch_id in batches
    assert batches[batch_id]["status"] == "failed"
    assert batches[batch_id]["rejected_count"] == 1

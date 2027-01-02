"""Standard MCP (Model Context Protocol) stdio server for the ScribeForge
Autonomous Visual Adjudication Engine.

Exposes ScribeForge's append-only review queue, sample-verified repeated-pattern
adjudicator, multi-view real visual evidence renderer, confidence-tiered &
calibrated decision writer, lease-based multi-agent work claiming, lightweight
dual-agent cross-verification, stratified spot-check sampling, quality scorecard,
and append-only batch/rule rollback over JSON-RPC 2.0 stdio.
"""

from __future__ import annotations

import json
import ntpath
import os
import posixpath
import sys
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from scribeforge.domain.acceptance import has_unrepresentable_characters
from scribeforge.domain.decisions import DecisionActor
from scribeforge.domain.normalize import similarity_for_comparison
from scribeforge.domain.risk import RiskReason
from scribeforge.pipeline.adjudication import (
    _evidence_refs,
    _latest_readings,
    _line_text,
    _pair_context,
    _review_token,
    review_detail,
    review_queue,
)
from scribeforge.pipeline.visual_adjudication import (
    ConfidenceTier,
    VisualEvidenceError,
    build_decision_visual_evidence,
    build_visual_evidence,
    classify_confidence_tier,
    compute_adjudication_scorecard,
    compute_calibrated_thresholds,
    compute_pattern_verification_receipt,
    evaluate_pattern_samples,
    is_context_sensitive_pattern,
    latest_verification_id_or_none,
    pattern_rule_key,
    select_diverse_pattern_samples,
    stratified_spot_check_sample,
)
from scribeforge.storage.sqlite import DecisionAlreadyExists, SQLiteStore

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "scribeforge-proofreader"
SERVER_VERSION = "0.2.0"


@dataclass(frozen=True, slots=True)
class AgentDecisionGuardError(ValueError):
    """Raised when an agent decision fails anti-hallucination or protocol safety checks."""

    reason: str
    code: str = "guard_error"
    retryable: bool = False


def _resolve_store_path(store_path: Path) -> Path:
    if store_path.is_dir():
        return store_path / "project.sqlite3"
    return store_path


def _resolve_project_id(store: SQLiteStore, project_id: int | None) -> int:
    projects = store.list_projects()
    if not projects:
        raise ValueError("no projects found in store")
    if project_id is None:
        return projects[0].id
    for proj in projects:
        if proj.id == project_id:
            return proj.id
    raise ValueError(f"project_id {project_id} not found in store")


def _clean_tag(value: str, fallback: str = "") -> str:
    return "_".join(value.split()) or fallback


def _parse_bool(value: Any, *, default: bool = False, field_name: str = "flag") -> bool:
    """Parse a JSON boolean strictly so strings like ``"false"`` never coerce to ``True``."""

    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise ValueError(f"{field_name} must be a boolean, got {type(value).__name__}")


def _validate_agent_text(
    text: str,
    *,
    primary_text: str | None,
    secondary_text: str | None,
    choice: str,
    allow_large_rewrite: bool = False,
) -> None:
    """Guardrail preventing weak/confused agents from corrupting book text."""

    if not text or not text.strip():
        raise AgentDecisionGuardError("selected text must not be blank", code="blank_text")
    if has_unrepresentable_characters(text):
        raise AgentDecisionGuardError(
            "selected text contains unrepresentable control/U+FFFD chars",
            code="unrepresentable_chars",
        )
    if choice != "custom" or allow_large_rewrite:
        return
    refs = [ref for ref in (primary_text, secondary_text) if ref and ref.strip()]
    if not refs:
        return
    best_sim = max(similarity_for_comparison(text, ref) for ref in refs)
    ref_len = max(len(ref.strip()) for ref in refs)
    if ref_len >= 8:
        ratio = len(text.strip()) / ref_len
        if ratio < 0.5 or ratio > 1.5:
            raise AgentDecisionGuardError(
                f"custom text length ratio {ratio:.2f} outside [0.50, 1.50]; "
                "set allow_large_rewrite=true if this edit is intentional",
                code="length_ratio_guard",
            )
    if best_sim < 0.55:
        raise AgentDecisionGuardError(
            f"custom text similarity {best_sim:.2f} < 0.55 against OCR readings; "
            "set allow_large_rewrite=true if this edit is intentional",
            code="low_similarity_guard",
        )


def _record_agent_decision(
    store: SQLiteStore,
    project_id: int,
    page_index: int,
    pair_index: int,
    *,
    choice: str,
    custom_text: str | None = None,
    review_token: str | None = None,
    agent_name: str = "mcp-agent",
    model_name: str = "",
    rationale: str = "",
    allow_large_rewrite: bool = False,
    extra_refs: tuple[str, ...] = (),
    require_review_token: bool = True,
    require_undecided: bool = True,
    idempotency_key: str | None = None,
    lease_token: str | None = None,
    confidence: float | None = None,
    image_quality_status: str = "good",
    evidence_used: list[str] | None = None,
    batch_id: str | None = None,
    rule_key: str | None = None,
    enforce_confidence_tier: bool = False,
) -> dict[str, Any]:
    """Validate and append one agent-adjudicated decision with full provenance."""

    if idempotency_key:
        cached = store.get_idempotency_result(project_id, idempotency_key)
        if cached is not None:
            return cached

    context = _pair_context(store, project_id, page_index, pair_index)
    expected_token = _review_token(
        context.verification_id, None if context.reading is None else context.reading.id
    )

    if choice == "primary":
        if context.primary_text is None:
            raise AgentDecisionGuardError(
                "primary OCR text is absent for this pair", code="missing_candidate"
            )
        selected = context.primary_text
    elif choice == "secondary":
        if context.secondary_text is None:
            raise AgentDecisionGuardError(
                "secondary OCR text is absent for this pair", code="missing_candidate"
            )
        selected = context.secondary_text
    elif choice == "custom":
        if custom_text is None:
            raise AgentDecisionGuardError(
                "custom_text is required when choice='custom'", code="missing_custom_text"
            )
        selected = custom_text
    elif choice == "unresolvable":
        selected = None
    else:
        raise ValueError(
            f"unsupported choice: {choice!r} (expected primary, secondary, custom, or unresolvable)"
        )

    if selected is not None:
        _validate_agent_text(
            selected,
            primary_text=context.primary_text,
            secondary_text=context.secondary_text,
            choice=choice,
            allow_large_rewrite=allow_large_rewrite,
        )

    if require_review_token and not review_token:
        raise AgentDecisionGuardError(
            "review_token is required for safe decision writeback; "
            "fetch it from scribeforge_next_review_batch or scribeforge_get_visual_evidence",
            code="missing_review_token",
            retryable=True,
        )
    if review_token is not None and review_token != expected_token:
        raise AgentDecisionGuardError(
            "review evidence changed (stale review_token); reload the review queue",
            code="stale_review_token",
            retryable=True,
        )

    # Protect existing human decisions (and require_undecided) BEFORE consuming leases or escalating.
    existing = store.latest_decision_for_verification(
        project_id, page_index, pair_index, verification_id=context.record.id
    )
    if existing is not None:
        if existing.actor == DecisionActor.HUMAN.value:
            raise AgentDecisionGuardError(
                "item was already adjudicated by a human reviewer; agent cannot overwrite",
                code="human_decision_protected",
                retryable=False,
            )
        if require_undecided:
            raise AgentDecisionGuardError(
                "a decision already exists for this page and pair",
                code="already_decided",
                retryable=False,
            )

    clean_agent = _clean_tag(agent_name, "mcp-agent")
    clean_model = _clean_tag(model_name, "")

    lease_ok, lease_err = store.check_or_consume_lease(
        project_id,
        page_index,
        pair_index,
        agent_name=clean_agent,
        lease_token=lease_token,
        release_on_match=True,
    )
    if not lease_ok:
        raise AgentDecisionGuardError(
            lease_err or "item is leased by another agent",
            code="lease_conflict",
            retryable=True,
        )

    pair = context.record.alignment.pairs[pair_index]
    conflict_kind = (
        pair.conflicts[0].kind.value
        if pair.conflicts
        else (context.risk.reasons[0].value if context.risk.reasons else "default")
    )

    if choice == "unresolvable":
        esc_reason = rationale.strip() or "marked unresolvable by agent; retained in human queue"
        escalation_id = store.record_agent_escalation(
            project_id=project_id,
            page_index=page_index,
            pair_index=pair_index,
            verification_id=context.record.id,
            review_token=expected_token,
            conflict_kind=conflict_kind,
            routing="human_unresolvable",
            tier=ConfidenceTier.UNRESOLVABLE.value,
            agent_name=clean_agent,
            model_name=clean_model,
            suggested_choice="unresolvable",
            suggested_text=None,
            reported_confidence=confidence,
            rationale=esc_reason,
        )
        return {
            "status": "deferred",
            "written": False,
            "escalation_id": escalation_id,
            "tier": ConfidenceTier.UNRESOLVABLE.value,
            "routing": "human_unresolvable",
            "page_index": page_index,
            "pair_index": pair_index,
            "reason": esc_reason,
        }

    assert selected is not None
    calibrated = compute_calibrated_thresholds(store, project_id)
    tier_info = classify_confidence_tier(
        reported_confidence=confidence,
        conflict_kind=conflict_kind,
        calibrated=calibrated,
        image_quality_status=image_quality_status,
        unreadable=False,
        risk_score=context.risk.score,
    )
    if enforce_confidence_tier and not tier_info["auto_write_allowed"]:
        esc_rationale = rationale.strip() or str(tier_info["reason"])
        escalation_id = store.record_agent_escalation(
            project_id=project_id,
            page_index=page_index,
            pair_index=pair_index,
            verification_id=context.record.id,
            review_token=expected_token,
            conflict_kind=conflict_kind,
            routing=str(tier_info["routing"]),
            tier=str(tier_info["tier"]),
            agent_name=clean_agent,
            model_name=clean_model,
            suggested_choice=choice,
            suggested_text=selected,
            reported_confidence=confidence,
            rationale=esc_rationale,
        )
        return {
            "status": "deferred",
            "written": False,
            "escalation_id": escalation_id,
            "page_index": page_index,
            "pair_index": pair_index,
            "tier": tier_info["tier"],
            "routing": tier_info["routing"],
            "reason": tier_info["reason"],
            "threshold_used": tier_info["threshold_used"],
            "reported_confidence": confidence,
            "agent": clean_agent,
            "model": clean_model,
        }

    expected_page = store.verification_page_record(project_id, context.record.id)
    if expected_page.page_index != page_index:
        raise ValueError("verification does not match decision page")

    refs = list(_evidence_refs(context.record, context.reading))
    refs.append(f"mcp_agent:{clean_agent}")
    if clean_model:
        refs.append(f"mcp_model:{clean_model}")
    refs.append(f"mcp_choice:{choice}")
    refs.append(f"mcp_conflict:{conflict_kind}")
    if confidence is not None:
        refs.append(f"mcp_conf:{float(confidence):.3f}")
        refs.append(f"mcp_tier:{tier_info['tier']}")
    if batch_id:
        refs.append(f"mcp_batch:{_clean_tag(batch_id)}")
    if rule_key:
        refs.append(f"mcp_pattern:{rule_key[:80]}")
    if evidence_used:
        refs.append(f"mcp_evidence:{','.join(str(e)[:24] for e in evidence_used[:4])}")
    if rationale.strip():
        refs.append(f"mcp_rationale:{rationale.strip()[:120]}")
    refs.extend(extra_refs)

    try:
        decision_id = store.append_decision(
            project_id=project_id,
            page_index=page_index,
            pair_index=pair_index,
            selected_text=selected,
            actor=DecisionActor.VLM.value,
            evidence_refs=tuple(refs),
            expected_page=expected_page,
            expected_verification_id=context.record.id,
            risk_score=context.risk.score,
            risk_reasons=tuple(reason.value for reason in context.risk.reasons),
            require_current_reading=review_token is not None,
            require_undecided=require_undecided,
        )
    except DecisionAlreadyExists as exc:
        raise AgentDecisionGuardError(str(exc), code="already_decided", retryable=False) from exc

    if batch_id:
        store.link_batch_decision(
            project_id=project_id,
            batch_id=batch_id,
            decision_id=decision_id,
            page_index=page_index,
            pair_index=pair_index,
            rule_key=rule_key,
            conflict_kind=conflict_kind,
            agent_name=clean_agent,
            model_name=clean_model,
            confidence_tier=tier_info["tier"] if confidence is not None else "LEGACY",
            reported_confidence=confidence,
        )

    result = {
        "status": "accepted",
        "written": True,
        "decision_id": decision_id,
        "page_index": page_index,
        "pair_index": pair_index,
        "choice": choice,
        "selected_text": selected,
        "actor": DecisionActor.VLM.value,
        "agent": clean_agent,
        "model": clean_model,
        "conflict_kind": conflict_kind,
        "tier": tier_info["tier"] if confidence is not None else None,
        "batch_id": batch_id,
    }
    if idempotency_key:
        store.record_idempotency_result(
            project_id, idempotency_key, result, decision_id=decision_id
        )
    return result


def _neighbor_context(
    store: SQLiteStore,
    project_id: int,
    page_index: int,
    pair_index: int,
    *,
    radius: int = 2,
    ver_cache: dict[int, Any] | None = None,
    run_cache: dict[int, Any] | None = None,
) -> dict[str, list[str]]:
    """Return up to ``radius`` neighboring primary lines before and after the pair."""

    if ver_cache is not None and run_cache is not None:
        ver_id = latest_verification_id_or_none(store, project_id, page_index)
        if ver_id is None:
            return {"before": [], "after": []}
        ver = ver_cache.get(ver_id)
        if ver is None:
            ver = store.load_verification(ver_id)
            ver_cache[ver_id] = ver
        primary_run = run_cache.get(ver.primary_run_id)
        if primary_run is None:
            primary_run = store.load_ocr_run(ver.primary_run_id)
            run_cache[ver.primary_run_id] = primary_run
        pair = ver.alignment.pairs[pair_index]
    else:
        context = _pair_context(store, project_id, page_index, pair_index)
        primary_run = store.load_ocr_run(context.record.primary_run_id)
        pair = context.record.alignment.pairs[pair_index]

    if not pair.primary_line_indexes:
        return {"before": [], "after": []}
    first_idx = min(pair.primary_line_indexes)
    last_idx = max(pair.primary_line_indexes)
    before = [
        primary_run.lines[i].text
        for i in range(max(0, first_idx - radius), first_idx)
        if primary_run.lines[i].text.strip()
    ]
    after = [
        primary_run.lines[i].text
        for i in range(last_idx + 1, min(len(primary_run.lines), last_idx + 1 + radius))
        if primary_run.lines[i].text.strip()
    ]
    return {"before": before, "after": after}


class ScribeForgeProofreadMCPServer:
    """MCP JSON-RPC 2.0 server for the ScribeForge Autonomous Visual Adjudication Engine."""

    def __init__(self, store_path: Path, *, project_id: int | None = None) -> None:
        self._store_path = _resolve_store_path(store_path)
        self._project_id = project_id

    def _open_store(self) -> tuple[SQLiteStore, int]:
        if not self._store_path.is_file():
            raise FileNotFoundError(f"ScribeForge store not found: {self._store_path}")
        store = SQLiteStore(self._store_path)
        store.initialize()
        pid = _resolve_project_id(store, self._project_id)
        return store, pid

    def tool_definitions(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "scribeforge_project_summary",
                "description": (
                    "Inspect the ScribeForge project status, remaining unresolved review queue "
                    "size, risk breakdown, repeated patterns with risk profiles, calibrated "
                    "thresholds, and quality scorecard summary."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "include_page_furniture": {
                            "type": "boolean",
                            "default": False,
                            "description": "Include running headers/footers/page numbers in queue counts.",
                        }
                    },
                },
            },
            {
                "name": "scribeforge_list_repeated_patterns",
                "description": (
                    "Discover repeated OCR disagreements with frequency, page spread, context-sensitivity "
                    "risk profile, and diverse multi-page visual samples to inspect before any bulk apply."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "min_occurrences": {"type": "integer", "default": 2, "minimum": 2},
                        "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 50},
                        "sample_size": {
                            "type": "integer",
                            "default": 5,
                            "minimum": 2,
                            "maximum": 10,
                        },
                        "include_page_furniture": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_verify_pattern_samples",
                "description": (
                    "Evaluate per-sample visual verification verdicts for a repeated pattern across "
                    "multiple pages. Blocks global bulk apply and degrades to item-by-item review "
                    "whenever verdicts diverge, items are context-dependent, scan quality is poor, "
                    "or calibrated accuracy prohibits bulk rules. Issues a verification_receipt when safe."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": [
                        "kind",
                        "primary_text",
                        "secondary_text",
                        "target_choice",
                        "sample_verifications",
                    ],
                    "properties": {
                        "kind": {"type": "string"},
                        "primary_text": {"type": "string"},
                        "secondary_text": {"type": "string"},
                        "target_choice": {"type": "string", "enum": ["primary", "secondary"]},
                        "allow_outliers": {"type": "boolean", "default": False},
                        "include_page_furniture": {"type": "boolean", "default": False},
                        "sample_verifications": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "required": ["page_index", "pair_index", "choice"],
                                "properties": {
                                    "page_index": {"type": "integer", "minimum": 0},
                                    "pair_index": {"type": "integer", "minimum": 0},
                                    "choice": {
                                        "type": "string",
                                        "enum": ["primary", "secondary", "custom", "unresolvable"],
                                    },
                                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                                    "image_quality_ok": {"type": "boolean", "default": True},
                                    "context_dependent": {"type": "boolean", "default": False},
                                    "rationale": {"type": "string", "default": ""},
                                },
                            },
                        },
                    },
                },
            },
            {
                "name": "scribeforge_apply_pattern_decision",
                "description": (
                    "Apply a sample-verified repeated-pattern decision in bounded chunks with "
                    "dry_run preview, outlier exclusion, failure recovery cursor, and batch_id "
                    "provenance for rollback. Refuses blind global bulk apply without visual "
                    "sample verification."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["kind", "primary_text", "secondary_text", "choice"],
                    "properties": {
                        "kind": {"type": "string"},
                        "primary_text": {"type": "string"},
                        "secondary_text": {"type": "string"},
                        "choice": {"type": "string", "enum": ["primary", "secondary"]},
                        "dry_run": {"type": "boolean", "default": False},
                        "agent_name": {"type": "string", "default": "opencode"},
                        "model_name": {"type": "string", "default": ""},
                        "rationale": {"type": "string", "default": ""},
                        "include_page_furniture": {"type": "boolean", "default": False},
                        "sample_verifications": {"type": "array", "items": {"type": "object"}},
                        "verification_receipt": {"type": "string"},
                        "verified_coords": {"type": "array", "items": {"type": "object"}},
                        "exclude_items": {"type": "array", "items": {"type": "object"}},
                        "chunk_size": {
                            "type": "integer",
                            "default": 100,
                            "minimum": 1,
                            "maximum": 500,
                        },
                        "cursor_offset": {"type": "integer", "default": 0, "minimum": 0},
                        "batch_id": {"type": "string"},
                        "allow_outliers": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_next_review_batch",
                "description": (
                    "Fetch the next batch of unresolved OCR review items with primary/secondary "
                    "texts, conflict spans, risk reasons, review_token, calibrated threshold, "
                    "and surrounding page context."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 50},
                        "offset": {"type": "integer", "default": 0, "minimum": 0},
                        "risk_filter": {
                            "type": "string",
                            "enum": [
                                "all",
                                "punctuation_only",
                                "text_disagreement",
                                "missing_or_extra_line",
                                "high_risk",
                            ],
                            "default": "all",
                        },
                        "page_start": {"type": "integer", "minimum": 0},
                        "page_end": {"type": "integer", "minimum": 0},
                        "include_page_furniture": {"type": "boolean", "default": False},
                        "include_escalated": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_claim_review_batch",
                "description": (
                    "Atomically claim a lease on a batch of unresolved review items so concurrent "
                    "agents never process or submit the same item simultaneously. Supports TTL-based "
                    "expiry and clean resume."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["agent_name"],
                    "properties": {
                        "agent_name": {"type": "string"},
                        "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
                        "offset": {"type": "integer", "default": 0, "minimum": 0},
                        "ttl_seconds": {
                            "type": "number",
                            "default": 300,
                            "minimum": 10,
                            "maximum": 3600,
                        },
                        "risk_filter": {"type": "string", "default": "all"},
                        "page_start": {"type": "integer", "minimum": 0},
                        "page_end": {"type": "integer", "minimum": 0},
                        "include_page_furniture": {"type": "boolean", "default": False},
                        "include_escalated": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_get_review_crop_image",
                "description": (
                    "Render the exact scanned crop PNG for one (page_index, pair_index) review "
                    "item as a native MCP image block for visual inspection (supports view_mode "
                    "'tight_crop', 'expanded_context', or 'full_page')."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["page_index", "pair_index"],
                    "properties": {
                        "page_index": {"type": "integer", "minimum": 0},
                        "pair_index": {"type": "integer", "minimum": 0},
                        "scale": {"type": "integer", "default": 2, "minimum": 1, "maximum": 4},
                        "view_mode": {
                            "type": "string",
                            "enum": ["tight_crop", "expanded_context", "full_page"],
                            "default": "tight_crop",
                        },
                        "include_adjacent_pages": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_get_visual_evidence",
                "description": (
                    "Fetch full real visual evidence for a review item: on-demand tight HD crop, "
                    "expanded-context crop, or size-bounded full-page preview, exact original-page "
                    "coordinates, both OCR readings & confidences, paragraph & adjacent-page context, "
                    "risk reasons, and objective image quality metrics."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["page_index", "pair_index"],
                    "properties": {
                        "page_index": {"type": "integer", "minimum": 0},
                        "pair_index": {"type": "integer", "minimum": 0},
                        "view_mode": {
                            "type": "string",
                            "enum": ["tight_crop", "expanded_context", "full_page"],
                            "default": "tight_crop",
                        },
                        "scale": {"type": "integer", "default": 2, "minimum": 1, "maximum": 4},
                        "include_adjacent_pages": {"type": "boolean", "default": True},
                        "max_bytes": {"type": "integer", "default": 1500000, "minimum": 50000},
                    },
                },
            },
            {
                "name": "scribeforge_submit_review_decision",
                "description": (
                    "Submit a verified proofreading decision for one (page_index, pair_index) "
                    "item with strict review_token verification, idempotency_key, confidence tier "
                    "routing, lease checks, and anti-hallucination guardrails."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["page_index", "pair_index", "choice"],
                    "properties": {
                        "page_index": {"type": "integer", "minimum": 0},
                        "pair_index": {"type": "integer", "minimum": 0},
                        "choice": {
                            "type": "string",
                            "enum": ["primary", "secondary", "custom", "unresolvable"],
                        },
                        "custom_text": {"type": "string"},
                        "review_token": {"type": "string"},
                        "agent_name": {"type": "string", "default": "opencode"},
                        "model_name": {"type": "string", "default": ""},
                        "rationale": {"type": "string", "default": ""},
                        "allow_large_rewrite": {"type": "boolean", "default": False},
                        "idempotency_key": {"type": "string"},
                        "lease_token": {"type": "string"},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                        "image_quality_status": {"type": "string", "default": "good"},
                        "evidence_used": {"type": "array", "items": {"type": "string"}},
                        "enforce_confidence_tier": {"type": "boolean", "default": False},
                        "require_undecided": {"type": "boolean", "default": True},
                        "allow_legacy_missing_token": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_submit_batch_decisions",
                "description": (
                    "Submit up to 50 proofreading decisions in one round-trip with per-item "
                    "review_token checks, idempotency, confidence tier routing, batch_id tracking, "
                    "and structured accepted/rejected/retryable/deferred results."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["decisions"],
                    "properties": {
                        "agent_name": {"type": "string", "default": "opencode"},
                        "model_name": {"type": "string", "default": ""},
                        "batch_id": {"type": "string"},
                        "enforce_confidence_tier": {"type": "boolean", "default": False},
                        "require_undecided": {"type": "boolean", "default": True},
                        "allow_legacy_missing_token": {"type": "boolean", "default": False},
                        "decisions": {
                            "type": "array",
                            "maxItems": 50,
                            "items": {
                                "type": "object",
                                "required": ["page_index", "pair_index", "choice"],
                                "properties": {
                                    "page_index": {"type": "integer", "minimum": 0},
                                    "pair_index": {"type": "integer", "minimum": 0},
                                    "choice": {
                                        "type": "string",
                                        "enum": ["primary", "secondary", "custom", "unresolvable"],
                                    },
                                    "custom_text": {"type": "string"},
                                    "review_token": {"type": "string"},
                                    "rationale": {"type": "string", "default": ""},
                                    "allow_large_rewrite": {"type": "boolean", "default": False},
                                    "idempotency_key": {"type": "string"},
                                    "lease_token": {"type": "string"},
                                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                                    "image_quality_status": {"type": "string", "default": "good"},
                                    "evidence_used": {"type": "array", "items": {"type": "string"}},
                                },
                            },
                        },
                    },
                },
            },
            {
                "name": "scribeforge_submit_cross_verification",
                "description": (
                    "Record and adjudicate a lightweight dual-agent cross-verification for "
                    "MEDIUM_CONFIDENCE, high-risk, or spot-check items. Writes a decision only "
                    "when primary and independent verifier agree; defers to human on disagreement "
                    "or records explicit degraded single-agent provenance when no verifier is available."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": [
                        "page_index",
                        "pair_index",
                        "review_token",
                        "primary_agent",
                        "primary_choice",
                    ],
                    "properties": {
                        "page_index": {"type": "integer", "minimum": 0},
                        "pair_index": {"type": "integer", "minimum": 0},
                        "review_token": {"type": "string"},
                        "primary_agent": {"type": "string"},
                        "primary_model": {"type": "string", "default": ""},
                        "primary_choice": {
                            "type": "string",
                            "enum": ["primary", "secondary", "custom"],
                        },
                        "primary_custom_text": {"type": "string"},
                        "primary_confidence": {"type": "number", "minimum": 0, "maximum": 1},
                        "primary_rationale": {"type": "string", "default": ""},
                        "verifier_available": {"type": "boolean", "default": True},
                        "verifier_agent": {"type": "string"},
                        "verifier_model": {"type": "string", "default": ""},
                        "verifier_choice": {
                            "type": "string",
                            "enum": ["primary", "secondary", "custom"],
                        },
                        "verifier_custom_text": {"type": "string"},
                        "verifier_confidence": {"type": "number", "minimum": 0, "maximum": 1},
                        "verifier_rationale": {"type": "string", "default": ""},
                        "allow_degraded_single_agent_write": {"type": "boolean", "default": False},
                        "lease_token": {"type": "string"},
                        "batch_id": {"type": "string"},
                    },
                },
            },
            {
                "name": "scribeforge_spot_check_sample",
                "description": (
                    "Draw a deterministic random or stratified spot-check sample of agent decisions "
                    "by conflict_type, agent_model, confidence_tier, batch_rule, high_risk_pages, "
                    "or stratified_all."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "strategy": {
                            "type": "string",
                            "enum": [
                                "stratified_all",
                                "random",
                                "conflict_type",
                                "agent_model",
                                "confidence_tier",
                                "batch_rule",
                                "high_risk_pages",
                            ],
                            "default": "stratified_all",
                        },
                        "sample_size": {
                            "type": "integer",
                            "default": 15,
                            "minimum": 1,
                            "maximum": 100,
                        },
                        "seed": {"type": "integer", "default": 42},
                        "filter_agent": {"type": "string"},
                        "filter_model": {"type": "string"},
                        "filter_batch_id": {"type": "string"},
                        "filter_conflict_kind": {"type": "string"},
                    },
                },
            },
            {
                "name": "scribeforge_record_spot_check_feedback",
                "description": (
                    "Record a human spot-check verdict (confirmed, corrected, or unresolvable) on "
                    "an agent decision, optionally appending the human correction, and immediately "
                    "recalibrating per-conflict-type auto-adjudication thresholds."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["decision_id", "human_verdict"],
                    "properties": {
                        "decision_id": {"type": "integer", "minimum": 1},
                        "human_verdict": {
                            "type": "string",
                            "enum": ["confirmed", "corrected", "unresolvable"],
                        },
                        "corrected_text": {"type": "string"},
                        "notes": {"type": "string", "default": ""},
                    },
                },
            },
            {
                "name": "scribeforge_adjudication_scorecard",
                "description": (
                    "Return autonomous adjudication quality metrics: auto-adjudicated count, "
                    "coverage, spot-check accuracy, accuracy by conflict type/model/batch rule, "
                    "inter-agent disagreement rate, human override rate, remaining queue, and "
                    "calibrated thresholds."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "include_page_furniture": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_rollback_agent_batch",
                "description": (
                    "Inspect or roll back agent decisions by batch_id, rule_key, or decision_ids "
                    "using append-only rollback records. Never deletes raw OCR evidence or historical "
                    "decision rows; restores prior valid state or returns undecided items to queue."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["reason"],
                    "properties": {
                        "batch_id": {"type": "string"},
                        "rule_key": {"type": "string"},
                        "decision_ids": {
                            "type": "array",
                            "items": {"type": "integer", "minimum": 1},
                        },
                        "reason": {"type": "string"},
                        "actor": {"type": "string", "default": "human"},
                        "dry_run": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_list_escalations",
                "description": (
                    "List active AI-escalated review items awaiting human adjudication, enriched "
                    "with OCR candidates, AI rationale, confidence, model name, and routing counts."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "routing": {"type": "string"},
                        "limit": {"type": "integer", "default": 100, "minimum": 1, "maximum": 500},
                    },
                },
            },
            {
                "name": "scribeforge_manage_leases",
                "description": (
                    "Inspect active multi-agent claim leases or safely release stuck leases after "
                    "a crashed agent session (action='list' or action='release')."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["list", "release"],
                            "default": "list",
                        },
                        "owner_agent": {"type": "string"},
                        "lease_token": {"type": "string"},
                        "force_all": {"type": "boolean", "default": False},
                    },
                },
            },
        ]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments or {}
        if name == "scribeforge_project_summary":
            return self._json_content(self._tool_project_summary(args))
        if name == "scribeforge_list_repeated_patterns":
            return self._json_content(self._tool_list_repeated_patterns(args))
        if name == "scribeforge_verify_pattern_samples":
            return self._json_content(self._tool_verify_pattern_samples(args))
        if name == "scribeforge_apply_pattern_decision":
            return self._json_content(self._tool_apply_pattern_decision(args))
        if name == "scribeforge_next_review_batch":
            return self._json_content(self._tool_next_review_batch(args))
        if name == "scribeforge_claim_review_batch":
            return self._json_content(self._tool_claim_review_batch(args))
        if name == "scribeforge_get_review_crop_image":
            return self._tool_get_visual_evidence(args, default_adjacent=False)
        if name == "scribeforge_get_visual_evidence":
            return self._tool_get_visual_evidence(args, default_adjacent=True)
        if name == "scribeforge_submit_review_decision":
            return self._json_content(self._tool_submit_review_decision(args))
        if name == "scribeforge_submit_batch_decisions":
            return self._json_content(self._tool_submit_batch_decisions(args))
        if name == "scribeforge_submit_cross_verification":
            return self._json_content(self._tool_submit_cross_verification(args))
        if name == "scribeforge_spot_check_sample":
            return self._json_content(self._tool_spot_check_sample(args))
        if name == "scribeforge_spot_check_evidence":
            return self._json_content(self._tool_spot_check_evidence(args))
        if name == "scribeforge_record_spot_check_feedback":
            return self._json_content(self._tool_record_spot_check_feedback(args))
        if name == "scribeforge_adjudication_scorecard":
            return self._json_content(self._tool_adjudication_scorecard(args))
        if name == "scribeforge_rollback_agent_batch":
            return self._json_content(self._tool_rollback_agent_batch(args))
        if name == "scribeforge_list_escalations":
            return self._json_content(self._tool_list_escalations(args))
        if name == "scribeforge_manage_leases":
            return self._json_content(self._tool_manage_leases(args))
        raise ValueError(f"unknown tool: {name}")

    @staticmethod
    def _json_content(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
        return {
            "content": [
                {"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}
            ],
            "isError": is_error,
        }

    def _tool_project_summary(self, args: dict[str, Any]) -> dict[str, Any]:
        include_furniture = bool(args.get("include_page_furniture", False))
        store, pid = self._open_store()
        project = next(p for p in store.list_projects() if p.id == pid)
        pages = store.list_pages(pid)
        queued = review_queue(store, pid, include_page_furniture=include_furniture)
        reason_counts: Counter[str] = Counter()
        for item in queued:
            for r in item.reasons:
                reason_counts[r.value] += 1
        patterns = self._collect_repeated_patterns(
            store,
            pid,
            include_furniture=include_furniture,
            min_occurrences=2,
            limit=5,
            sample_size=3,
        )
        scorecard = compute_adjudication_scorecard(
            store, pid, include_page_furniture=include_furniture
        )
        batches = store.list_agent_batches(pid, limit=10)
        return {
            "project_id": pid,
            "title": project.title,
            "source_uri": project.source_uri,
            "pages_total": len(pages),
            "verified_pages": scorecard["verified_pages"],
            "unverified_pages": scorecard["unverified_pages"],
            "unresolved_review_items": len(queued),
            "unresolved_per_100_pages": round((len(queued) / len(pages) * 100.0), 1)
            if pages
            else 0.0,
            "by_reason": dict(reason_counts.most_common()),
            "top_repeated_patterns": patterns,
            "scorecard_summary": {
                "auto_adjudicated_count": scorecard["auto_adjudicated_count"],
                "auto_adjudication_coverage": scorecard["auto_adjudication_coverage"],
                "active_escalations_count": scorecard["active_escalations_count"],
                "escalations_by_routing": scorecard["escalations_by_routing"],
                "active_leases_count": scorecard["active_leases_count"],
                "spot_check_count": scorecard["spot_check_count"],
                "spot_check_accuracy": scorecard["spot_check_accuracy"],
                "inter_agent_disagreement_rate": scorecard["inter_agent_disagreement_rate"],
                "human_override_rate": scorecard["human_override_rate"],
                "recent_batches_count": len(batches),
            },
            "recommended_next_action": (
                "scribeforge_list_repeated_patterns"
                if patterns
                else (
                    "scribeforge_next_review_batch"
                    if queued
                    else (
                        "process_unverified_pages"
                        if scorecard["unverified_pages"] > 0
                        else "ready_to_export"
                    )
                )
            ),
        }

    def _find_matching_pattern_items(
        self,
        store: SQLiteStore,
        pid: int,
        *,
        kind: str,
        primary_text: str,
        secondary_text: str,
        include_furniture: bool,
    ) -> list[Any]:
        queued = review_queue(store, pid, include_page_furniture=include_furniture)
        by_page: dict[int, list[Any]] = {}
        for item in queued:
            by_page.setdefault(item.page_index, []).append(item)

        matching: list[Any] = []
        for page_index, page_items in by_page.items():
            ver_id = latest_verification_id_or_none(store, pid, page_index)
            if ver_id is None:
                continue
            ver = store.load_verification(ver_id)
            pairs = ver.alignment.pairs
            for item in page_items:
                if item.pair_index < 0 or item.pair_index >= len(pairs):
                    continue
                pair = pairs[item.pair_index]
                if len(pair.conflicts) != 1:
                    continue
                c = pair.conflicts[0]
                if (c.kind.value, c.primary_text, c.secondary_text) == (
                    kind,
                    primary_text,
                    secondary_text,
                ):
                    matching.append(item)
        matching.sort(key=lambda it: (it.page_index, it.pair_index))
        return matching

    def _collect_repeated_patterns(
        self,
        store: SQLiteStore,
        pid: int,
        *,
        include_furniture: bool,
        min_occurrences: int,
        limit: int,
        sample_size: int = 5,
    ) -> list[dict[str, Any]]:
        queued = review_queue(store, pid, include_page_furniture=include_furniture)
        by_page: dict[int, list[Any]] = {}
        for item in queued:
            by_page.setdefault(item.page_index, []).append(item)

        grouped: dict[tuple[str, str, str], list[Any]] = {}
        for page_index, page_items in by_page.items():
            ver_id = latest_verification_id_or_none(store, pid, page_index)
            if ver_id is None:
                continue
            ver = store.load_verification(ver_id)
            pairs = ver.alignment.pairs
            for item in page_items:
                if item.pair_index < 0 or item.pair_index >= len(pairs):
                    continue
                pair = pairs[item.pair_index]
                if len(pair.conflicts) != 1:
                    continue
                c = pair.conflicts[0]
                key = (c.kind.value, c.primary_text, c.secondary_text)
                grouped.setdefault(key, []).append(item)

        calibrated = compute_calibrated_thresholds(store, pid)
        ranked = sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0]))

        results: list[dict[str, Any]] = []
        for (kind, p_txt, s_txt), items in ranked:
            if len(items) < min_occurrences:
                break
            if len(results) >= limit:
                break
            diverse = select_diverse_pattern_samples(items, sample_size=sample_size)
            samples: list[dict[str, Any]] = []
            for it in diverse:
                detail = review_detail(
                    store, pid, it.page_index, it.pair_index, furniture_reason=it.furniture_reason
                )
                samples.append(
                    {
                        "page_index": it.page_index,
                        "pair_index": it.pair_index,
                        "review_token": detail.review_token,
                        "risk_score": detail.score,
                        "primary_line": detail.primary_text,
                        "secondary_line": detail.secondary_text,
                    }
                )
            scores = [it.score for it in items]
            distinct_pages = len({it.page_index for it in items})
            policy = calibrated.get(kind) or calibrated["default"]
            ctx_sensitive = is_context_sensitive_pattern(kind, p_txt, s_txt)
            results.append(
                {
                    "rule_key": pattern_rule_key(kind, p_txt, s_txt),
                    "kind": kind,
                    "primary_text": p_txt,
                    "secondary_text": s_txt,
                    "occurrences": len(items),
                    "page_spread": distinct_pages,
                    "context_sensitive": ctx_sensitive,
                    "min_required_samples": min(3, len(items)),
                    "calibrated_bulk_allowed": policy.pattern_bulk_allowed,
                    "risk_profile": {
                        "avg_risk_score": round(sum(scores) / len(scores), 4),
                        "max_risk_score": round(max(scores), 4),
                        "high_risk_count": sum(1 for s in scores if s >= 0.55),
                    },
                    "samples": samples,
                }
            )
        return results

    def _tool_list_repeated_patterns(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        patterns = self._collect_repeated_patterns(
            store,
            pid,
            include_furniture=bool(args.get("include_page_furniture", False)),
            min_occurrences=max(2, int(args.get("min_occurrences", 2))),
            limit=min(50, max(1, int(args.get("limit", 20)))),
            sample_size=min(10, max(2, int(args.get("sample_size", 5)))),
        )
        return {"project_id": pid, "pattern_count": len(patterns), "patterns": patterns}

    def _tool_verify_pattern_samples(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        kind = str(args["kind"])
        p_txt = str(args["primary_text"])
        s_txt = str(args["secondary_text"])
        target_choice = str(args["target_choice"])
        if target_choice not in ("primary", "secondary"):
            raise ValueError("target_choice must be 'primary' or 'secondary'")
        include_furniture = bool(args.get("include_page_furniture", False))
        allow_outliers = bool(args.get("allow_outliers", False))
        raw_samples = args.get("sample_verifications", [])
        if not isinstance(raw_samples, list):
            raise TypeError("sample_verifications must be a list")

        matching = self._find_matching_pattern_items(
            store,
            pid,
            kind=kind,
            primary_text=p_txt,
            secondary_text=s_txt,
            include_furniture=include_furniture,
        )
        return evaluate_pattern_samples(
            store,
            pid,
            kind=kind,
            primary_text=p_txt,
            secondary_text=s_txt,
            target_choice=target_choice,
            matching_items=matching,
            sample_verifications=list(raw_samples),
            allow_outliers=allow_outliers,
        )

    def _tool_apply_pattern_decision(self, args: dict[str, Any]) -> dict[str, Any]:
        kind = str(args["kind"])
        p_txt = str(args["primary_text"])
        s_txt = str(args["secondary_text"])
        choice = str(args["choice"])
        if choice not in ("primary", "secondary"):
            raise ValueError("pattern choice must be 'primary' or 'secondary'")
        dry_run = bool(args.get("dry_run", False))
        agent_name = str(args.get("agent_name", "opencode"))
        model_name = str(args.get("model_name", ""))
        rationale = str(args.get("rationale", ""))
        include_furniture = bool(args.get("include_page_furniture", False))
        chunk_size = min(500, max(1, int(args.get("chunk_size", 100))))
        cursor_offset = max(0, int(args.get("cursor_offset", 0)))
        allow_outliers = bool(args.get("allow_outliers", False))
        rule_key = pattern_rule_key(kind, p_txt, s_txt)

        store, pid = self._open_store()
        matching_items = self._find_matching_pattern_items(
            store,
            pid,
            kind=kind,
            primary_text=p_txt,
            secondary_text=s_txt,
            include_furniture=include_furniture,
        )

        exclude_set: set[tuple[int, int]] = set()
        raw_excludes = args.get("exclude_items") or []
        if isinstance(raw_excludes, list):
            for ex in raw_excludes:
                if isinstance(ex, dict) and "page_index" in ex and "pair_index" in ex:
                    exclude_set.add((int(ex["page_index"]), int(ex["pair_index"])))

        diverse_preview = select_diverse_pattern_samples(matching_items, sample_size=5)
        preview_samples: list[dict[str, Any]] = []
        for it in diverse_preview:
            detail = review_detail(
                store, pid, it.page_index, it.pair_index, furniture_reason=it.furniture_reason
            )
            preview_samples.append(
                {
                    "page_index": it.page_index,
                    "pair_index": it.pair_index,
                    "review_token": detail.review_token,
                    "risk_score": detail.score,
                    "primary_text": detail.primary_text,
                    "secondary_text": detail.secondary_text,
                }
            )

        risk_dist = {
            "low_lt_0_35": sum(1 for it in matching_items if it.score < 0.35),
            "medium_0_35_to_0_55": sum(1 for it in matching_items if 0.35 <= it.score < 0.55),
            "high_ge_0_55": sum(1 for it in matching_items if it.score >= 0.55),
        }
        distinct_pages = sorted({it.page_index for it in matching_items})
        ctx_sensitive = is_context_sensitive_pattern(kind, p_txt, s_txt)

        if dry_run:
            return {
                "dry_run": True,
                "rule_key": rule_key,
                "pattern": {"kind": kind, "primary_text": p_txt, "secondary_text": s_txt},
                "choice": choice,
                "context_sensitive": ctx_sensitive,
                "matched_count": len(matching_items),
                "excluded_count": len(exclude_set),
                "page_spread": len(distinct_pages),
                "impacted_pages_sample": distinct_pages[:20],
                "risk_distribution": risk_dist,
                "applied_count": 0,
                "skipped_count": 0,
                "bulk_requires_sample_verification": True,
                "min_required_samples": min(3, len(matching_items)),
                "preview_samples": preview_samples,
            }

        # P0 Safety Gate: require genuine visual sample verification before bulk write!
        sample_verifications = args.get("sample_verifications")
        verification_receipt = args.get("verification_receipt")
        verified_coords_raw = args.get("verified_coords")
        evaluation: dict[str, Any] | None = None

        if isinstance(sample_verifications, list) and sample_verifications:
            evaluation = evaluate_pattern_samples(
                store,
                pid,
                kind=kind,
                primary_text=p_txt,
                secondary_text=s_txt,
                target_choice=choice,
                matching_items=matching_items,
                sample_verifications=sample_verifications,
                allow_outliers=allow_outliers,
            )
            if not evaluation["bulk_allowed"]:
                return {
                    "dry_run": False,
                    "blocked": True,
                    "degrade_to": "item_by_item",
                    "rule_key": rule_key,
                    "pattern": {"kind": kind, "primary_text": p_txt, "secondary_text": s_txt},
                    "choice": choice,
                    "matched_count": len(matching_items),
                    "applied_count": 0,
                    "skipped_count": 0,
                    "block_reasons": evaluation["block_reasons"],
                    "evaluation": evaluation,
                    "preview_samples": preview_samples,
                }
            for outlier in evaluation["excluded_outliers"]:
                exclude_set.add((int(outlier["page_index"]), int(outlier["pair_index"])))
        elif verification_receipt and isinstance(verified_coords_raw, list) and verified_coords_raw:
            coords = [
                (int(c["page_index"]), int(c["pair_index"]))
                for c in verified_coords_raw
                if isinstance(c, dict) and "page_index" in c and "pair_index" in c
            ]
            expected_receipt = compute_pattern_verification_receipt(pid, rule_key, choice, coords)
            min_req = min(3, len(matching_items))
            calibrated = compute_calibrated_thresholds(store, pid)
            policy = calibrated.get(kind) or calibrated["default"]
            if (
                str(verification_receipt) != expected_receipt
                or len(set(coords)) < min_req
                or not policy.pattern_bulk_allowed
            ):
                return {
                    "dry_run": False,
                    "blocked": True,
                    "degrade_to": "item_by_item",
                    "rule_key": rule_key,
                    "pattern": {"kind": kind, "primary_text": p_txt, "secondary_text": s_txt},
                    "choice": choice,
                    "matched_count": len(matching_items),
                    "applied_count": 0,
                    "skipped_count": 0,
                    "block_reasons": [
                        (
                            "invalid or expired verification_receipt, insufficient samples, "
                            "or calibrated accuracy prohibits bulk pattern apply"
                        )
                    ],
                    "preview_samples": preview_samples,
                }
        else:
            return {
                "dry_run": False,
                "blocked": True,
                "degrade_to": "scribeforge_verify_pattern_samples",
                "rule_key": rule_key,
                "pattern": {"kind": kind, "primary_text": p_txt, "secondary_text": s_txt},
                "choice": choice,
                "context_sensitive": ctx_sensitive,
                "matched_count": len(matching_items),
                "applied_count": 0,
                "skipped_count": 0,
                "block_reasons": [
                    (
                        "blind bulk pattern apply is disabled; inspect multi-page visual samples "
                        "and submit sample_verifications (or a verification_receipt from "
                        "scribeforge_verify_pattern_samples) first"
                    )
                ],
                "min_required_samples": min(3, len(matching_items)),
                "preview_samples": preview_samples,
            }

        eligible_items = [
            it for it in matching_items if (it.page_index, it.pair_index) not in exclude_set
        ]
        chunk_items = eligible_items[cursor_offset : cursor_offset + chunk_size]
        batch_id = str(args.get("batch_id") or f"pat-{uuid.uuid4().hex[:12]}")

        store.upsert_agent_batch(
            batch_id=batch_id,
            project_id=pid,
            batch_kind="pattern",
            rule_key=rule_key,
            agent_name=_clean_tag(agent_name, "opencode"),
            model_name=_clean_tag(model_name, ""),
            status="running",
            cursor_offset=cursor_offset,
            total_targeted=len(eligible_items),
            metadata={
                "kind": kind,
                "primary_text": p_txt,
                "secondary_text": s_txt,
                "choice": choice,
                "excluded_count": len(exclude_set),
            },
        )

        applied: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for item in chunk_items:
            detail = review_detail(
                store, pid, item.page_index, item.pair_index, furniture_reason=item.furniture_reason
            )
            try:
                res = _record_agent_decision(
                    store,
                    pid,
                    item.page_index,
                    item.pair_index,
                    choice=choice,
                    review_token=detail.review_token,
                    agent_name=agent_name,
                    model_name=model_name,
                    rationale=rationale or f"sample-verified pattern:{rule_key}",
                    extra_refs=(f"mcp_pattern:{rule_key[:80]}",),
                    require_review_token=True,
                    require_undecided=True,
                    batch_id=batch_id,
                    rule_key=rule_key,
                    confidence=0.95,
                    evidence_used=["pattern_sample_verified"],
                )
                applied.append(res)
            except (AgentDecisionGuardError, ValueError) as exc:
                skipped.append(
                    {
                        "page_index": item.page_index,
                        "pair_index": item.pair_index,
                        "error": str(exc),
                        "code": getattr(exc, "code", "error"),
                        "retryable": bool(getattr(exc, "retryable", False)),
                    }
                )

        next_offset = cursor_offset + len(chunk_items)
        has_more = next_offset < len(eligible_items)
        final_status = "partial" if (has_more or skipped) else "completed"
        store.upsert_agent_batch(
            batch_id=batch_id,
            project_id=pid,
            batch_kind="pattern",
            rule_key=rule_key,
            agent_name=_clean_tag(agent_name, "opencode"),
            model_name=_clean_tag(model_name, ""),
            status=final_status,
            cursor_offset=next_offset,
            total_targeted=len(eligible_items),
            accepted_count=len(applied),
            rejected_count=0,
            skipped_count=len(skipped),
            metadata={
                "kind": kind,
                "primary_text": p_txt,
                "secondary_text": s_txt,
                "choice": choice,
                "excluded_count": len(exclude_set),
                "has_more": has_more,
            },
        )

        return {
            "dry_run": False,
            "blocked": False,
            "batch_id": batch_id,
            "status": final_status,
            "rule_key": rule_key,
            "pattern": {"kind": kind, "primary_text": p_txt, "secondary_text": s_txt},
            "choice": choice,
            "matched_count": len(matching_items),
            "eligible_count": len(eligible_items),
            "excluded_count": len(exclude_set),
            "chunk_offset": cursor_offset,
            "next_cursor_offset": next_offset if has_more else None,
            "has_more": has_more,
            "applied_count": len(applied),
            "skipped_count": len(skipped),
            "preview_samples": preview_samples,
            "skipped": skipped[:10],
        }

    def _filter_queue_items(
        self,
        queued: Sequence[Any],
        *,
        risk_filter: str,
        page_start: int | None,
        page_end: int | None,
    ) -> list[Any]:
        filtered: list[Any] = []
        for item in queued:
            if page_start is not None and item.page_index < int(page_start):
                continue
            if page_end is not None and item.page_index > int(page_end):
                continue
            reasons = set(item.reasons)
            if risk_filter == "punctuation_only" and reasons != {
                RiskReason.PUNCTUATION_DISAGREEMENT
            }:
                continue
            if risk_filter == "text_disagreement" and RiskReason.TEXT_DISAGREEMENT not in reasons:
                continue
            if (
                risk_filter == "missing_or_extra_line"
                and RiskReason.MISSING_OR_EXTRA_LINE not in reasons
            ):
                continue
            if risk_filter == "high_risk" and item.score < 0.55:
                continue
            filtered.append(item)
        return filtered

    @staticmethod
    def _filter_out_escalated(
        store: SQLiteStore,
        pid: int,
        items: list[Any],
        *,
        include_escalated: bool,
    ) -> tuple[list[Any], int]:
        if include_escalated:
            return items, 0
        escalated_tokens = store.active_escalated_tokens(pid)
        if not escalated_tokens:
            return items, 0
        kept = [
            item for item in items if (item.page_index, item.pair_index) not in escalated_tokens
        ]
        return kept, len(items) - len(kept)

    def _tool_next_review_batch(self, args: dict[str, Any]) -> dict[str, Any]:
        limit = min(50, max(1, int(args.get("limit", 5))))
        offset = max(0, int(args.get("offset", 0)))
        risk_filter = str(args.get("risk_filter", "all"))
        page_start = args.get("page_start")
        page_end = args.get("page_end")
        include_furniture = _parse_bool(
            args.get("include_page_furniture"), default=False, field_name="include_page_furniture"
        )
        include_escalated = _parse_bool(
            args.get("include_escalated"), default=False, field_name="include_escalated"
        )

        store, pid = self._open_store()
        queued = review_queue(store, pid, include_page_furniture=include_furniture)
        filtered = self._filter_queue_items(
            queued, risk_filter=risk_filter, page_start=page_start, page_end=page_end
        )
        filtered, skipped_escalated = self._filter_out_escalated(
            store, pid, filtered, include_escalated=include_escalated
        )
        calibrated = compute_calibrated_thresholds(store, pid)
        ver_cache: dict[int, Any] = {}
        run_cache: dict[int, Any] = {}

        page_slice = filtered[offset : offset + limit]
        items_out: list[dict[str, Any]] = []
        for item in page_slice:
            detail = review_detail(
                store,
                pid,
                item.page_index,
                item.pair_index,
                furniture_reason=item.furniture_reason,
            )
            conflict_kind = (
                detail.conflicts[0].kind.value
                if detail.conflicts
                else (detail.reasons[0].value if detail.reasons else "default")
            )
            policy = calibrated.get(conflict_kind) or calibrated["default"]
            items_out.append(
                {
                    "page_index": detail.page_index,
                    "pair_index": detail.pair_index,
                    "review_token": detail.review_token,
                    "score": detail.score,
                    "reasons": [r.value for r in detail.reasons],
                    "primary_text": detail.primary_text,
                    "secondary_text": detail.secondary_text,
                    "vlm_text": detail.vlm_text,
                    "calibrated_threshold": policy.calibrated_threshold,
                    "auto_adjudicate_allowed": policy.auto_adjudicate_allowed,
                    "context": _neighbor_context(
                        store,
                        pid,
                        item.page_index,
                        item.pair_index,
                        ver_cache=ver_cache,
                        run_cache=run_cache,
                    ),
                    "conflicts": [
                        {
                            "kind": c.kind.value,
                            "primary_text": c.primary_text,
                            "secondary_text": c.secondary_text,
                        }
                        for c in detail.conflicts
                    ],
                }
            )
        return {
            "project_id": pid,
            "total_matching": len(filtered),
            "skipped_escalated_count": skipped_escalated,
            "offset": offset,
            "returned": len(items_out),
            "items": items_out,
        }

    def _tool_claim_review_batch(self, args: dict[str, Any]) -> dict[str, Any]:
        agent_name = str(args["agent_name"])
        limit = min(50, max(1, int(args.get("limit", 10))))
        offset = max(0, int(args.get("offset", 0)))
        ttl_seconds = float(args.get("ttl_seconds", 300.0))
        risk_filter = str(args.get("risk_filter", "all"))
        page_start = args.get("page_start")
        page_end = args.get("page_end")
        include_furniture = _parse_bool(
            args.get("include_page_furniture"), default=False, field_name="include_page_furniture"
        )
        include_escalated = _parse_bool(
            args.get("include_escalated"), default=False, field_name="include_escalated"
        )

        store, pid = self._open_store()
        queued = review_queue(store, pid, include_page_furniture=include_furniture)
        filtered = self._filter_queue_items(
            queued, risk_filter=risk_filter, page_start=page_start, page_end=page_end
        )
        filtered, skipped_escalated = self._filter_out_escalated(
            store, pid, filtered, include_escalated=include_escalated
        )
        candidates = filtered[offset : offset + limit]
        coords = [(it.page_index, it.pair_index) for it in candidates]
        claimed, conflicted = store.claim_review_leases(
            pid, coords, owner_agent=agent_name, ttl_seconds=ttl_seconds
        )
        lease_by_coord = {(c["page_index"], c["pair_index"]): c for c in claimed}
        ver_cache: dict[int, Any] = {}
        run_cache: dict[int, Any] = {}

        claimed_items: list[dict[str, Any]] = []
        for it in candidates:
            lease = lease_by_coord.get((it.page_index, it.pair_index))
            if lease is None:
                continue
            detail = review_detail(
                store, pid, it.page_index, it.pair_index, furniture_reason=it.furniture_reason
            )
            claimed_items.append(
                {
                    "page_index": detail.page_index,
                    "pair_index": detail.pair_index,
                    "review_token": detail.review_token,
                    "lease_token": lease["lease_token"],
                    "lease_expires_at": lease["expires_at"],
                    "score": detail.score,
                    "reasons": [r.value for r in detail.reasons],
                    "primary_text": detail.primary_text,
                    "secondary_text": detail.secondary_text,
                    "context": _neighbor_context(
                        store,
                        pid,
                        it.page_index,
                        it.pair_index,
                        ver_cache=ver_cache,
                        run_cache=run_cache,
                    ),
                }
            )
        return {
            "project_id": pid,
            "owner_agent": _clean_tag(agent_name, "mcp-agent"),
            "claimed_count": len(claimed_items),
            "conflicted_count": len(conflicted),
            "skipped_escalated_count": skipped_escalated,
            "items": claimed_items,
            "conflicted": conflicted,
        }

    def _tool_get_visual_evidence(
        self, args: dict[str, Any], *, default_adjacent: bool
    ) -> dict[str, Any]:
        store, pid = self._open_store()
        page_index = int(args["page_index"])
        pair_index = int(args["pair_index"])
        view_mode = str(args.get("view_mode", "tight_crop"))
        scale = min(4, max(1, int(args.get("scale", 2))))
        include_adjacent = bool(args.get("include_adjacent_pages", default_adjacent))
        max_bytes = int(args.get("max_bytes", 1_500_000))
        try:
            b64_img, mime_type, meta = build_visual_evidence(
                store,
                pid,
                page_index,
                pair_index,
                view_mode=view_mode,
                store_root=self._store_path.parent,
                scale=scale,
                include_adjacent_pages=include_adjacent,
                max_bytes=max_bytes,
            )
        except VisualEvidenceError as exc:
            return self._json_content(
                {
                    "error_code": exc.code,
                    "error": exc.message,
                    "page_index": page_index,
                    "pair_index": pair_index,
                    "recommended_tier": ConfidenceTier.UNRESOLVABLE.value,
                    "recommended_action": "defer_to_human_queue",
                },
                is_error=True,
            )
        return {
            "content": [
                {"type": "image", "data": b64_img, "mimeType": mime_type},
                {"type": "text", "text": json.dumps(meta, ensure_ascii=False, indent=2)},
            ],
            "isError": False,
        }

    def _tool_submit_review_decision(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        allow_missing = bool(args.get("allow_legacy_missing_token", False))
        return _record_agent_decision(
            store,
            pid,
            int(args["page_index"]),
            int(args["pair_index"]),
            choice=str(args["choice"]),
            custom_text=None if args.get("custom_text") is None else str(args["custom_text"]),
            review_token=None if args.get("review_token") is None else str(args["review_token"]),
            agent_name=str(args.get("agent_name", "opencode")),
            model_name=str(args.get("model_name", "")),
            rationale=str(args.get("rationale", "")),
            allow_large_rewrite=bool(args.get("allow_large_rewrite", False)),
            require_review_token=not allow_missing,
            require_undecided=bool(args.get("require_undecided", True)),
            idempotency_key=(
                None if args.get("idempotency_key") is None else str(args["idempotency_key"])
            ),
            lease_token=None if args.get("lease_token") is None else str(args["lease_token"]),
            confidence=None if args.get("confidence") is None else float(args["confidence"]),
            image_quality_status=str(args.get("image_quality_status", "good")),
            evidence_used=(
                list(args["evidence_used"]) if isinstance(args.get("evidence_used"), list) else None
            ),
            enforce_confidence_tier=bool(args.get("enforce_confidence_tier", False)),
        )

    def _tool_submit_batch_decisions(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        default_agent = str(args.get("agent_name", "opencode"))
        default_model = str(args.get("model_name", ""))
        enforce_tier = bool(args.get("enforce_confidence_tier", False))
        require_undecided = bool(args.get("require_undecided", True))
        allow_missing = bool(args.get("allow_legacy_missing_token", False))
        raw_decisions = args.get("decisions", [])
        if not isinstance(raw_decisions, list):
            raise TypeError("decisions must be a list of decision objects")
        decisions = list(raw_decisions)
        if len(decisions) > 50:
            raise ValueError("at most 50 decisions may be submitted per batch")

        batch_id = str(args.get("batch_id") or f"batch-{uuid.uuid4().hex[:12]}")
        store.upsert_agent_batch(
            batch_id=batch_id,
            project_id=pid,
            batch_kind="batch",
            agent_name=_clean_tag(default_agent, "opencode"),
            model_name=_clean_tag(default_model, ""),
            status="running",
            total_targeted=len(decisions),
        )

        accepted: list[dict[str, Any]] = []
        deferred: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        retryable: list[dict[str, Any]] = []

        for entry in decisions:
            if not isinstance(entry, dict):
                rejected.append(
                    {
                        "page_index": None,
                        "pair_index": None,
                        "code": "invalid_entry",
                        "retryable": False,
                        "error": "each decision entry must be a JSON object",
                    }
                )
                continue
            try:
                res = _record_agent_decision(
                    store,
                    pid,
                    int(entry["page_index"]),
                    int(entry["pair_index"]),
                    choice=str(entry["choice"]),
                    custom_text=(
                        None if entry.get("custom_text") is None else str(entry["custom_text"])
                    ),
                    review_token=(
                        None if entry.get("review_token") is None else str(entry["review_token"])
                    ),
                    agent_name=str(entry.get("agent_name", default_agent)),
                    model_name=str(entry.get("model_name", default_model)),
                    rationale=str(entry.get("rationale", "")),
                    allow_large_rewrite=bool(entry.get("allow_large_rewrite", False)),
                    require_review_token=not allow_missing,
                    require_undecided=require_undecided,
                    idempotency_key=(
                        None
                        if entry.get("idempotency_key") is None
                        else str(entry["idempotency_key"])
                    ),
                    lease_token=(
                        None if entry.get("lease_token") is None else str(entry["lease_token"])
                    ),
                    confidence=(
                        None if entry.get("confidence") is None else float(entry["confidence"])
                    ),
                    image_quality_status=str(entry.get("image_quality_status", "good")),
                    evidence_used=(
                        list(entry["evidence_used"])
                        if isinstance(entry.get("evidence_used"), list)
                        else None
                    ),
                    batch_id=batch_id,
                    enforce_confidence_tier=enforce_tier,
                )
                if res.get("written"):
                    accepted.append(res)
                else:
                    deferred.append(res)
            except AgentDecisionGuardError as exc:
                item_err = {
                    "page_index": entry.get("page_index"),
                    "pair_index": entry.get("pair_index"),
                    "code": exc.code,
                    "retryable": exc.retryable,
                    "error": exc.reason,
                }
                rejected.append(item_err)
                if exc.retryable:
                    retryable.append(item_err)
            except (ValueError, KeyError, TypeError) as exc:
                rejected.append(
                    {
                        "page_index": entry.get("page_index"),
                        "pair_index": entry.get("pair_index"),
                        "code": "validation_error",
                        "retryable": False,
                        "error": str(exc),
                    }
                )

        batch_status = "completed" if not rejected else ("partial" if accepted else "failed")
        store.upsert_agent_batch(
            batch_id=batch_id,
            project_id=pid,
            batch_kind="batch",
            agent_name=_clean_tag(default_agent, "opencode"),
            model_name=_clean_tag(default_model, ""),
            status=batch_status,
            total_targeted=len(decisions),
            accepted_count=len(accepted),
            rejected_count=len(rejected),
            skipped_count=len(deferred),
        )
        return {
            "batch_id": batch_id,
            "status": batch_status,
            "accepted_count": len(accepted),
            "deferred_count": len(deferred),
            "rejected_count": len(rejected),
            "retryable_count": len(retryable),
            "accepted": accepted,
            "deferred": deferred,
            "rejected": rejected,
            "retryable": retryable,
        }

    def _tool_submit_cross_verification(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        page_index = int(args["page_index"])
        pair_index = int(args["pair_index"])
        review_token = str(args["review_token"])
        primary_agent = _clean_tag(str(args["primary_agent"]), "primary-agent")
        primary_model = _clean_tag(str(args.get("primary_model", "")), "")
        primary_choice = str(args["primary_choice"])
        primary_custom = (
            None if args.get("primary_custom_text") is None else str(args["primary_custom_text"])
        )
        primary_conf = (
            None if args.get("primary_confidence") is None else float(args["primary_confidence"])
        )
        primary_rationale = str(args.get("primary_rationale", ""))
        verifier_available = _parse_bool(
            args.get("verifier_available"), default=True, field_name="verifier_available"
        )
        allow_degraded_write = _parse_bool(
            args.get("allow_degraded_single_agent_write"),
            default=False,
            field_name="allow_degraded_single_agent_write",
        )
        lease_token = None if args.get("lease_token") is None else str(args["lease_token"])
        batch_id = str(args.get("batch_id") or f"xver-{uuid.uuid4().hex[:12]}")

        context = _pair_context(store, pid, page_index, pair_index)
        expected_token = _review_token(
            context.verification_id, None if context.reading is None else context.reading.id
        )
        if review_token != expected_token:
            raise AgentDecisionGuardError(
                "review evidence changed (stale review_token); reload the review queue",
                code="stale_review_token",
                retryable=True,
            )

        def _resolve_choice_text(choice_val: str, custom_val: str | None) -> str:
            if choice_val == "primary":
                if context.primary_text is None:
                    raise AgentDecisionGuardError("primary OCR text is absent")
                return context.primary_text
            if choice_val == "secondary":
                if context.secondary_text is None:
                    raise AgentDecisionGuardError("secondary OCR text is absent")
                return context.secondary_text
            if choice_val == "custom":
                if not custom_val:
                    raise AgentDecisionGuardError("custom_text is required for custom choice")
                return custom_val
            raise ValueError(f"unsupported choice: {choice_val!r}")

        primary_text = _resolve_choice_text(primary_choice, primary_custom)
        _validate_agent_text(
            primary_text,
            primary_text=context.primary_text,
            secondary_text=context.secondary_text,
            choice=primary_choice,
        )

        # Graceful degradation when no independent second agent is available.
        if (
            not verifier_available
            or not args.get("verifier_agent")
            or not args.get("verifier_choice")
        ):
            decision_id: int | None = None
            final_status = "degraded_deferred"
            if allow_degraded_write:
                store.upsert_agent_batch(
                    batch_id=batch_id,
                    project_id=pid,
                    batch_kind="cross_verify",
                    agent_name=primary_agent,
                    model_name=primary_model,
                    status="running",
                    total_targeted=1,
                )
                try:
                    res = _record_agent_decision(
                        store,
                        pid,
                        page_index,
                        pair_index,
                        choice=primary_choice,
                        custom_text=primary_custom,
                        review_token=review_token,
                        agent_name=primary_agent,
                        model_name=primary_model,
                        rationale=primary_rationale or "degraded single-agent cross-verification",
                        extra_refs=("mcp_xver:degraded_single_agent",),
                        confidence=primary_conf,
                        batch_id=batch_id,
                        lease_token=lease_token,
                    )
                except Exception:
                    store.upsert_agent_batch(
                        batch_id=batch_id,
                        project_id=pid,
                        batch_kind="cross_verify",
                        agent_name=primary_agent,
                        model_name=primary_model,
                        status="failed",
                        total_targeted=1,
                        rejected_count=1,
                    )
                    raise
                decision_id = int(res["decision_id"])
                final_status = "degraded_accepted"
                store.upsert_agent_batch(
                    batch_id=batch_id,
                    project_id=pid,
                    batch_kind="cross_verify",
                    agent_name=primary_agent,
                    model_name=primary_model,
                    status="completed",
                    total_targeted=1,
                    accepted_count=1,
                )

            escalation_id: int | None = None
            if decision_id is None:
                existing_x = store.latest_decision_for_verification(
                    pid, page_index, pair_index, verification_id=context.record.id
                )
                if existing_x is not None:
                    if existing_x.actor == DecisionActor.HUMAN.value:
                        raise AgentDecisionGuardError(
                            "item was already adjudicated by a human reviewer; agent cannot overwrite",
                            code="human_decision_protected",
                            retryable=False,
                        )
                    raise AgentDecisionGuardError(
                        "a decision already exists for this page and pair",
                        code="already_decided",
                        retryable=False,
                    )
                lease_ok_x, lease_err_x = store.check_or_consume_lease(
                    pid,
                    page_index,
                    pair_index,
                    agent_name=primary_agent,
                    lease_token=lease_token,
                    release_on_match=True,
                )
                if not lease_ok_x:
                    raise AgentDecisionGuardError(
                        lease_err_x or "item is leased by another agent",
                        code="lease_conflict",
                        retryable=True,
                    )
                pair_x = context.record.alignment.pairs[pair_index]
                conflict_kind_x = (
                    pair_x.conflicts[0].kind.value
                    if pair_x.conflicts
                    else (context.risk.reasons[0].value if context.risk.reasons else "default")
                )
                escalation_id = store.record_agent_escalation(
                    project_id=pid,
                    page_index=page_index,
                    pair_index=pair_index,
                    verification_id=context.record.id,
                    review_token=expected_token,
                    conflict_kind=conflict_kind_x,
                    routing="human_cross_verify_required",
                    tier=ConfidenceTier.MEDIUM_CONFIDENCE.value,
                    agent_name=primary_agent,
                    model_name=primary_model,
                    suggested_choice=primary_choice,
                    suggested_text=primary_text,
                    reported_confidence=primary_conf,
                    rationale=primary_rationale
                    or "verifier agent unavailable; degraded to human review",
                )
            xver_id = store.record_cross_verification(
                project_id=pid,
                page_index=page_index,
                pair_index=pair_index,
                decision_id=decision_id,
                primary_agent=primary_agent,
                primary_model=primary_model,
                primary_choice=primary_choice,
                primary_text=primary_text,
                primary_confidence=primary_conf,
                verifier_agent=None,
                verifier_model=None,
                verifier_choice=None,
                verifier_text=None,
                verifier_confidence=None,
                agreed=None,
                degraded_single_agent=True,
                disagreement_reason="verifier agent unavailable; degraded to single-agent mode",
                final_status=final_status,
            )
            return {
                "cross_verification_id": xver_id,
                "escalation_id": escalation_id,
                "degraded_single_agent": True,
                "agreed": None,
                "final_status": final_status,
                "written": decision_id is not None,
                "decision_id": decision_id,
                "batch_id": batch_id if decision_id is not None else None,
            }

        verifier_agent = _clean_tag(str(args["verifier_agent"]), "verifier-agent")
        verifier_model = _clean_tag(str(args.get("verifier_model", "")), "")
        verifier_choice = str(args["verifier_choice"])
        verifier_custom = (
            None if args.get("verifier_custom_text") is None else str(args["verifier_custom_text"])
        )
        verifier_conf = (
            None if args.get("verifier_confidence") is None else float(args["verifier_confidence"])
        )
        verifier_rationale = str(args.get("verifier_rationale", ""))
        verifier_text = _resolve_choice_text(verifier_choice, verifier_custom)

        agreed = primary_text == verifier_text
        if agreed:
            store.upsert_agent_batch(
                batch_id=batch_id,
                project_id=pid,
                batch_kind="cross_verify",
                agent_name=primary_agent,
                model_name=primary_model,
                status="running",
                total_targeted=1,
            )
            try:
                res = _record_agent_decision(
                    store,
                    pid,
                    page_index,
                    pair_index,
                    choice=primary_choice,
                    custom_text=primary_custom,
                    review_token=review_token,
                    agent_name=primary_agent,
                    model_name=primary_model,
                    rationale=primary_rationale or f"cross-verified by {verifier_agent}",
                    extra_refs=(
                        f"mcp_verifier:{verifier_agent}",
                        f"mcp_verifier_model:{verifier_model}"
                        if verifier_model
                        else "mcp_xver:agreed",
                    ),
                    confidence=primary_conf,
                    batch_id=batch_id,
                    lease_token=lease_token,
                )
            except Exception:
                store.upsert_agent_batch(
                    batch_id=batch_id,
                    project_id=pid,
                    batch_kind="cross_verify",
                    agent_name=primary_agent,
                    model_name=primary_model,
                    status="failed",
                    total_targeted=1,
                    rejected_count=1,
                )
                raise
            decision_id = int(res["decision_id"])
            store.upsert_agent_batch(
                batch_id=batch_id,
                project_id=pid,
                batch_kind="cross_verify",
                agent_name=primary_agent,
                model_name=primary_model,
                status="completed",
                total_targeted=1,
                accepted_count=1,
            )
            xver_id = store.record_cross_verification(
                project_id=pid,
                page_index=page_index,
                pair_index=pair_index,
                decision_id=decision_id,
                primary_agent=primary_agent,
                primary_model=primary_model,
                primary_choice=primary_choice,
                primary_text=primary_text,
                primary_confidence=primary_conf,
                verifier_agent=verifier_agent,
                verifier_model=verifier_model,
                verifier_choice=verifier_choice,
                verifier_text=verifier_text,
                verifier_confidence=verifier_conf,
                agreed=True,
                degraded_single_agent=False,
                disagreement_reason="",
                final_status="accepted",
            )
            return {
                "cross_verification_id": xver_id,
                "degraded_single_agent": False,
                "agreed": True,
                "final_status": "accepted",
                "written": True,
                "decision_id": decision_id,
                "batch_id": batch_id,
                "selected_text": primary_text,
            }

        # Disagreement -> NEVER auto-write; defer cleanly to human queue.
        existing_d = store.latest_decision_for_verification(
            pid, page_index, pair_index, verification_id=context.record.id
        )
        if existing_d is not None:
            if existing_d.actor == DecisionActor.HUMAN.value:
                raise AgentDecisionGuardError(
                    "item was already adjudicated by a human reviewer; agent cannot overwrite",
                    code="human_decision_protected",
                    retryable=False,
                )
            raise AgentDecisionGuardError(
                "a decision already exists for this page and pair",
                code="already_decided",
                retryable=False,
            )
        lease_ok_d, lease_err_d = store.check_or_consume_lease(
            pid,
            page_index,
            pair_index,
            agent_name=primary_agent,
            lease_token=lease_token,
            release_on_match=True,
        )
        if not lease_ok_d:
            raise AgentDecisionGuardError(
                lease_err_d or "item is leased by another agent",
                code="lease_conflict",
                retryable=True,
            )
        reason = (
            f"{primary_agent} chose {primary_choice!r} ({primary_rationale or primary_text[:30]}) "
            f"vs {verifier_agent} chose {verifier_choice!r} ({verifier_rationale or verifier_text[:30]})"
        )
        pair_d = context.record.alignment.pairs[pair_index]
        conflict_kind_d = (
            pair_d.conflicts[0].kind.value
            if pair_d.conflicts
            else (context.risk.reasons[0].value if context.risk.reasons else "default")
        )
        escalation_id = store.record_agent_escalation(
            project_id=pid,
            page_index=page_index,
            pair_index=pair_index,
            verification_id=context.record.id,
            review_token=expected_token,
            conflict_kind=conflict_kind_d,
            routing="human_cross_verify_disagreement",
            tier=ConfidenceTier.MEDIUM_CONFIDENCE.value,
            agent_name=primary_agent,
            model_name=primary_model,
            suggested_choice=primary_choice,
            suggested_text=primary_text,
            reported_confidence=primary_conf,
            rationale=reason,
        )
        xver_id = store.record_cross_verification(
            project_id=pid,
            page_index=page_index,
            pair_index=pair_index,
            decision_id=None,
            primary_agent=primary_agent,
            primary_model=primary_model,
            primary_choice=primary_choice,
            primary_text=primary_text,
            primary_confidence=primary_conf,
            verifier_agent=verifier_agent,
            verifier_model=verifier_model,
            verifier_choice=verifier_choice,
            verifier_text=verifier_text,
            verifier_confidence=verifier_conf,
            agreed=False,
            degraded_single_agent=False,
            disagreement_reason=reason,
            final_status="deferred_to_human",
        )
        return {
            "cross_verification_id": xver_id,
            "escalation_id": escalation_id,
            "degraded_single_agent": False,
            "agreed": False,
            "final_status": "deferred_to_human",
            "written": False,
            "decision_id": None,
            "disagreement_reason": reason,
        }

    def _tool_spot_check_sample(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        return stratified_spot_check_sample(
            store,
            pid,
            strategy=str(args.get("strategy", "stratified_all")),
            sample_size=int(args.get("sample_size", 15)),
            seed=int(args.get("seed", 42)),
            filter_agent=None if args.get("filter_agent") is None else str(args["filter_agent"]),
            filter_model=None if args.get("filter_model") is None else str(args["filter_model"]),
            filter_batch_id=(
                None if args.get("filter_batch_id") is None else str(args["filter_batch_id"])
            ),
            filter_conflict_kind=(
                None
                if args.get("filter_conflict_kind") is None
                else str(args["filter_conflict_kind"])
            ),
        )

    def _tool_spot_check_evidence(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        decision_id = int(args["decision_id"])
        view_mode = str(args.get("view_mode", "tight_crop"))
        return build_decision_visual_evidence(
            store,
            pid,
            decision_id,
            view_mode=view_mode,
            store_root=self._store_path.parent,
        )

    def _tool_record_spot_check_feedback(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        decision_id = int(args["decision_id"])
        human_verdict = str(args["human_verdict"])
        if human_verdict not in ("confirmed", "corrected", "unresolvable"):
            raise ValueError("human_verdict must be 'confirmed', 'corrected', or 'unresolvable'")
        corrected_text = None if args.get("corrected_text") is None else str(args["corrected_text"])
        notes = str(args.get("notes", ""))

        expected_page = None
        expected_verification_id: int | None = None
        override_evidence_refs: tuple[str, ...] = ()
        override_risk_score: float | None = None
        override_risk_reasons: tuple[str, ...] = ()

        if human_verdict == "corrected":
            # Resolve pair context for override provenance before entering the single atomic tx.
            target_page_idx: int | None = None
            target_pair_idx: int | None = None
            for page in store.list_pages(pid):
                ver_id = latest_verification_id_or_none(store, pid, page.page_index)
                if ver_id is None:
                    continue
                ver = store.load_verification(ver_id)
                for pair_idx in range(len(ver.alignment.pairs)):
                    for dec in store.list_decisions(pid, page.page_index, pair_idx):
                        if dec.id == decision_id:
                            target_page_idx = page.page_index
                            target_pair_idx = pair_idx
                            break
                    if target_page_idx is not None:
                        break
                if target_page_idx is not None:
                    break
            if target_page_idx is not None and target_pair_idx is not None:
                context = _pair_context(store, pid, target_page_idx, target_pair_idx)
                expected_page = store.verification_page_record(pid, context.record.id)
                expected_verification_id = context.record.id
                override_evidence_refs = (
                    *_evidence_refs(context.record, context.reading),
                    f"spot_check_override:{decision_id}",
                )
                override_risk_score = context.risk.score
                override_risk_reasons = tuple(r.value for r in context.risk.reasons)

        outcome = store.record_spot_check_feedback_atomic(
            project_id=pid,
            decision_id=decision_id,
            human_verdict=human_verdict,
            corrected_text=corrected_text,
            notes=notes,
            expected_page=expected_page,
            expected_verification_id=expected_verification_id,
            override_evidence_refs=override_evidence_refs,
            override_risk_score=override_risk_score,
            override_risk_reasons=override_risk_reasons,
            override_actor=DecisionActor.HUMAN.value,
        )
        calibrated = compute_calibrated_thresholds(store, pid)
        conflict_kind = str(outcome["conflict_kind"])
        updated_policy = calibrated.get(conflict_kind) or calibrated["default"]
        return {
            **outcome,
            "updated_calibrated_policy": updated_policy.to_dict(),
        }

    def _tool_adjudication_scorecard(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        include_furniture = bool(args.get("include_page_furniture", False))
        scorecard = compute_adjudication_scorecard(
            store, pid, include_page_furniture=include_furniture
        )
        scorecard["recent_batches"] = store.list_agent_batches(pid, limit=20)
        return scorecard

    def _tool_rollback_agent_batch(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        raw_ids = args.get("decision_ids")
        decision_ids = [int(i) for i in raw_ids] if isinstance(raw_ids, list) else None
        return store.rollback_agent_decisions(
            project_id=pid,
            reason=str(args["reason"]),
            batch_id=None if args.get("batch_id") is None else str(args["batch_id"]),
            rule_key=None if args.get("rule_key") is None else str(args["rule_key"]),
            decision_ids=decision_ids,
            actor=str(args.get("actor", "human")),
            dry_run=bool(args.get("dry_run", False)),
        )

    def _tool_list_escalations(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        routing = None if args.get("routing") is None else (str(args["routing"]).strip() or None)
        limit = min(500, max(1, int(args.get("limit", 100))))
        rows = store.list_active_escalations(pid, routing=routing, limit=limit)
        by_routing = store.count_active_escalations_by_routing(pid)
        ver_cache: dict[int, tuple[Any, Any, Any, dict[int, Any]] | None] = {}
        enriched: list[dict[str, Any]] = []
        for row in rows:
            primary_text: str | None = None
            secondary_text: str | None = None
            score: float | None = None
            is_stale_token = False
            ver_id = int(row["verification_id"])
            pair_index = int(row["pair_index"])
            if ver_id not in ver_cache:
                try:
                    record = store.load_verification(ver_id)
                    primary = store.load_ocr_run(record.primary_run_id)
                    secondary = store.load_ocr_run(record.secondary_run_id)
                    readings = _latest_readings(store.list_vlm_reviews(ver_id))
                    ver_cache[ver_id] = (record, primary, secondary, readings)
                except (ValueError, KeyError, IndexError):
                    ver_cache[ver_id] = None
            cached = ver_cache[ver_id]
            if cached is not None:
                record, primary, secondary, readings = cached
                if 0 <= pair_index < len(record.alignment.pairs):
                    pair = record.alignment.pairs[pair_index]
                    primary_text = _line_text(primary, pair.primary_line_indexes)
                    secondary_text = _line_text(secondary, pair.secondary_line_indexes)
                    score = record.risks[pair_index].score
                    reading = readings.get(pair_index)
                    live_token = _review_token(ver_id, None if reading is None else reading.id)
                    if row["review_token"] and live_token != str(row["review_token"]):
                        is_stale_token = True
            enriched.append(
                {
                    **row,
                    "primary_text": primary_text,
                    "secondary_text": secondary_text,
                    "score": score,
                    "is_stale_token": is_stale_token,
                }
            )
        return {
            "project_id": pid,
            "total_active": sum(by_routing.values()),
            "returned": len(enriched),
            "by_routing": by_routing,
            "items": enriched,
        }

    def _tool_manage_leases(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        action = str(args.get("action", "list")).strip() or "list"
        if action == "list":
            leases = store.list_active_leases(pid)
            by_owner: Counter[str] = Counter(str(lease["owner_agent"]) for lease in leases)
            return {
                "project_id": pid,
                "action": "list",
                "active_count": len(leases),
                "by_owner": dict(by_owner.most_common()),
                "leases": leases,
            }
        if action == "release":
            outcome = store.release_agent_leases(
                pid,
                owner_agent=(None if args.get("owner_agent") is None else str(args["owner_agent"])),
                lease_token=(None if args.get("lease_token") is None else str(args["lease_token"])),
                force_all=_parse_bool(args.get("force_all"), default=False, field_name="force_all"),
            )
            leases = store.list_active_leases(pid)
            by_owner = Counter(str(lease["owner_agent"]) for lease in leases)
            return {
                "project_id": pid,
                "action": "release",
                "released_count": outcome["released_count"],
                "active_count": outcome["remaining_active_count"],
                "by_owner": dict(by_owner.most_common()),
                "leases": leases,
            }
        raise ValueError(f"unsupported lease action: {action!r} (expected 'list' or 'release')")

    def handle_request(self, request: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 request and return a response dict (or None for notifications)."""

        if not isinstance(request, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request: expected JSON object"},
            }
        req_id = request.get("id")
        method = request.get("method", "")
        raw_params = request.get("params")
        if raw_params is None:
            params: dict[str, Any] = {}
        elif isinstance(raw_params, dict):
            params = raw_params
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Invalid params: expected JSON object"},
            }

        if method == "notifications/initialized":
            return None
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }
        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self.tool_definitions()},
            }
        if method == "tools/call":
            tool_name = str(params.get("name", ""))
            raw_args = params.get("arguments")
            if raw_args is None:
                tool_args: dict[str, Any] = {}
            elif isinstance(raw_args, dict):
                tool_args = raw_args
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32602,
                        "message": "Invalid params: tool arguments must be a JSON object",
                    },
                }
            try:
                result = self.call_tool(tool_name, tool_args)
                return {"jsonrpc": "2.0", "id": req_id, "result": result}
            except Exception as exc:  # noqa: BLE001 - JSON-RPC tool boundary must not crash stdio server
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(
        self,
        *,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> int:
        """Run the blocking JSON-RPC 2.0 newline-delimited stdio loop."""

        if stdin is None or stdout is None:
            from scribeforge.utf8_stdio import configure_utf8_stdio

            configure_utf8_stdio()
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                out_stream.write(json.dumps(err, ensure_ascii=False) + "\n")
                out_stream.flush()
                continue
            resp = self.handle_request(req)
            if resp is not None:
                out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out_stream.flush()
        return 0


def resolve_mcp_server_command(
    *,
    executable: str | None = None,
    frozen: bool | None = None,
    is_windows: bool | None = None,
    path_exists: Callable[[str], bool] | None = None,
) -> list[str]:
    """Resolve an absolute launch command prefix for the current ScribeForge runtime.

    Avoids relying on a bare ``scribeforge`` binary on ``PATH`` (which fails in
    unactivated ``.venv`` or packaged installations) while preserving virtualenv
    symlinks via ``abspath`` rather than ``Path.resolve()``.
    """

    win = (sys.platform == "win32") if is_windows is None else bool(is_windows)
    pathmod = ntpath if win else posixpath
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    exe = (sys.executable if executable is None else executable).strip()
    if not exe:
        return ["scribeforge"]

    abs_exe = exe if pathmod.isabs(exe) else pathmod.abspath(exe)
    if is_frozen:
        return [abs_exe]

    script_name = "scribeforge.exe" if win else "scribeforge"
    sibling = pathmod.join(pathmod.dirname(abs_exe), script_name)

    def _default_exists(candidate: str) -> bool:
        path = Path(candidate)
        return path.is_file() and (win or os.access(path, os.X_OK))

    exists_check = _default_exists if path_exists is None else path_exists
    if exists_check(sibling):
        return [sibling]
    return [abs_exe, "-m", "scribeforge"]


def opencode_mcp_config(
    store_path: Path,
    *,
    command: str | Sequence[str] | None = None,
    project_id: int | None = None,
) -> dict[str, Any]:
    """Generate a ready-to-paste OpenCode ``opencode.json`` MCP block."""

    prefix: list[str]
    if command is None:
        prefix = resolve_mcp_server_command()
    elif isinstance(command, str):
        cleaned = command.strip()
        prefix = [cleaned] if cleaned else resolve_mcp_server_command()
    else:
        prefix = [str(part).strip() for part in command if str(part).strip()]
        if not prefix:
            prefix = resolve_mcp_server_command()

    cmd = [*prefix, "mcp-server", "--store", str(store_path)]
    if project_id is not None:
        cmd.extend(["--project-id", str(project_id)])
    return {
        "mcp": {
            SERVER_NAME: {
                "type": "local",
                "command": cmd,
                "enabled": True,
            }
        }
    }

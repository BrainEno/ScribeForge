"""Standard MCP (Model Context Protocol) stdio server for agent-assisted visual proofreading.

Exposes ScribeForge's append-only review queue, repeated-pattern batch resolver,
and on-demand scanned crop renderer over JSON-RPC 2.0 stdio so local coding or
vision agents (OpenCode, Claude Code, Cursor, local VLM agents) can safely
proofread OCR disagreements without ever touching raw OCR evidence or risking
silent hallucinated rewrites.
"""

from __future__ import annotations

import base64
import io
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from PIL import Image

from scribeforge.domain.acceptance import has_unrepresentable_characters
from scribeforge.domain.crops import _pixel_box
from scribeforge.domain.decisions import DecisionActor
from scribeforge.domain.normalize import similarity_for_comparison
from scribeforge.domain.ocr import BoundingBox
from scribeforge.domain.risk import RiskReason
from scribeforge.pipeline.adjudication import (
    _evidence_refs,
    _pair_context,
    _review_token,
    review_detail,
    review_queue,
)
from scribeforge.pipeline.ocr_frame import verification_frame
from scribeforge.storage.sqlite import SQLiteStore

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "scribeforge-proofreader"
SERVER_VERSION = "0.1.0"

_DEFAULT_CROP_PADDING = 0.015
_MAX_CROP_EDGE_PX = 1600


@dataclass(frozen=True, slots=True)
class AgentDecisionGuardError(ValueError):
    """Raised when an agent decision fails anti-hallucination safety checks."""

    reason: str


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
        raise AgentDecisionGuardError("selected text must not be blank")
    if has_unrepresentable_characters(text):
        raise AgentDecisionGuardError("selected text contains unrepresentable control/U+FFFD chars")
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
                "set allow_large_rewrite=true if this edit is intentional"
            )
    if best_sim < 0.55:
        raise AgentDecisionGuardError(
            f"custom text similarity {best_sim:.2f} < 0.55 against OCR readings; "
            "set allow_large_rewrite=true if this edit is intentional"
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
    rationale: str = "",
    allow_large_rewrite: bool = False,
    extra_refs: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Validate and append one agent-adjudicated decision with full provenance."""

    context = _pair_context(store, project_id, page_index, pair_index)
    expected_token = _review_token(
        context.verification_id, None if context.reading is None else context.reading.id
    )
    if review_token is not None and review_token != expected_token:
        raise ValueError("review evidence changed; reload the review queue")

    if choice == "primary":
        if context.primary_text is None:
            raise AgentDecisionGuardError("primary OCR text is absent for this pair")
        selected = context.primary_text
    elif choice == "secondary":
        if context.secondary_text is None:
            raise AgentDecisionGuardError("secondary OCR text is absent for this pair")
        selected = context.secondary_text
    elif choice == "custom":
        if custom_text is None:
            raise AgentDecisionGuardError("custom_text is required when choice='custom'")
        selected = custom_text
    else:
        raise ValueError(f"unsupported choice: {choice!r} (expected primary, secondary, or custom)")

    _validate_agent_text(
        selected,
        primary_text=context.primary_text,
        secondary_text=context.secondary_text,
        choice=choice,
        allow_large_rewrite=allow_large_rewrite,
    )

    expected_page = store.verification_page_record(project_id, context.record.id)
    if expected_page.page_index != page_index:
        raise ValueError("verification does not match decision page")

    clean_agent = "_".join(agent_name.split()) or "mcp-agent"
    refs = list(_evidence_refs(context.record, context.reading))
    refs.append(f"mcp_agent:{clean_agent}")
    refs.append(f"mcp_choice:{choice}")
    if rationale.strip():
        refs.append(f"mcp_rationale:{rationale.strip()[:120]}")
    refs.extend(extra_refs)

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
        require_undecided=False,
    )
    return {
        "decision_id": decision_id,
        "page_index": page_index,
        "pair_index": pair_index,
        "choice": choice,
        "selected_text": selected,
        "actor": DecisionActor.VLM.value,
        "agent": clean_agent,
    }


def _neighbor_context(
    store: SQLiteStore,
    project_id: int,
    page_index: int,
    pair_index: int,
    *,
    radius: int = 2,
) -> dict[str, list[str]]:
    """Return up to ``radius`` neighboring primary lines before and after the pair."""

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


def _render_crop_png_base64(
    store: SQLiteStore,
    project_id: int,
    page_index: int,
    pair_index: int,
    *,
    store_root: Path | None = None,
    padding_fraction: float = _DEFAULT_CROP_PADDING,
    scale: int = 2,
) -> tuple[str, dict[str, Any]]:
    """Crop the exact review bounding box from the page raster and encode PNG base64."""

    detail = review_detail(store, project_id, page_index, pair_index)
    box: BoundingBox | None = detail.source_box or detail.primary_box or detail.secondary_box
    if box is None:
        raise ValueError(
            f"no bounding box geometry available for page {page_index} pair {pair_index}"
        )

    pages = {page.page_index: page for page in store.list_pages(project_id)}
    page = pages.get(page_index)
    if page is None:
        raise ValueError(f"page {page_index} not found in project {project_id}")

    image_path: Path | None = None
    if detail.verification_id is not None:
        try:
            _frame, frame_path = verification_frame(store, project_id, page, detail.verification_id)
            if frame_path.is_file():
                image_path = frame_path
        except (ValueError, OSError, KeyError):
            pass
    if image_path is None:
        candidate_path = Path(page.source_image)
        if candidate_path.is_file():
            image_path = candidate_path
        elif store_root is not None and (store_root / candidate_path).is_file():
            image_path = store_root / candidate_path
    if image_path is None:
        raise FileNotFoundError(
            f"page image not found on disk for page {page_index}: {page.source_image}"
        )

    with Image.open(image_path) as img:
        rgb = img.convert("RGB")
        try:
            px = _pixel_box(box, rgb.width, rgb.height, padding_fraction)
            if px.width <= 0 or px.height <= 0:
                raise ValueError(
                    f"degenerate crop geometry for page {page_index} pair {pair_index}"
                )
            cropped = rgb.crop((px.x, px.y, px.x + px.width, px.y + px.height))
            try:
                if scale > 1 and max(cropped.width, cropped.height) > 0:
                    max_edge = max(cropped.width, cropped.height)
                    effective_scale = min(float(scale), _MAX_CROP_EDGE_PX / max_edge)
                    if effective_scale > 1.0:
                        target_w = max(1, round(cropped.width * effective_scale))
                        target_h = max(1, round(cropped.height * effective_scale))
                        resized = cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)
                        cropped.close()
                        cropped = resized
                buf = io.BytesIO()
                cropped.save(buf, format="PNG")
                encoded = base64.b64encode(buf.getvalue()).decode("ascii")
                meta = {
                    "page_index": page_index,
                    "pair_index": pair_index,
                    "width": cropped.width,
                    "height": cropped.height,
                    "primary_text": detail.primary_text,
                    "secondary_text": detail.secondary_text,
                    "reasons": [r.value for r in detail.reasons],
                }
                return encoded, meta
            finally:
                cropped.close()
        finally:
            rgb.close()


class ScribeForgeProofreadMCPServer:
    """Stateless-friendly MCP JSON-RPC 2.0 handler for ScribeForge proofreading."""

    def __init__(self, store_path: Path, *, project_id: int | None = None) -> None:
        self._store_path = _resolve_store_path(store_path)
        self._project_id = project_id

    def _open_store(self) -> tuple[SQLiteStore, int]:
        if not self._store_path.is_file():
            raise FileNotFoundError(f"ScribeForge store not found: {self._store_path}")
        store = SQLiteStore(self._store_path)
        pid = _resolve_project_id(store, self._project_id)
        return store, pid

    def tool_definitions(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "scribeforge_project_summary",
                "description": (
                    "Inspect the ScribeForge project status, remaining unresolved review queue "
                    "size, risk breakdown, repeated pattern count, and recommended next proofreading step."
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
                    "List systematic repeated OCR disagreements (e.g. ':' vs '：', '入' vs '人') "
                    "in the unresolved review queue so an agent can resolve dozens of identical "
                    "items in one batch call."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "min_occurrences": {"type": "integer", "default": 2, "minimum": 2},
                        "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 50},
                        "include_page_furniture": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_apply_pattern_decision",
                "description": (
                    "Resolve all unresolved single-conflict review items matching an exact "
                    "(kind, primary_text, secondary_text) pattern by picking 'primary' or 'secondary'. "
                    "Supports dry_run=true to preview before writing."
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
                        "rationale": {"type": "string", "default": ""},
                        "include_page_furniture": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_next_review_batch",
                "description": (
                    "Fetch the next batch of unresolved OCR review items with primary/secondary "
                    "texts, conflict spans, risk reasons, review_token, and surrounding page context."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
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
                    },
                },
            },
            {
                "name": "scribeforge_get_review_crop_image",
                "description": (
                    "Render the exact scanned crop PNG for one (page_index, pair_index) review "
                    "item as a native MCP image block for visual inspection."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["page_index", "pair_index"],
                    "properties": {
                        "page_index": {"type": "integer", "minimum": 0},
                        "pair_index": {"type": "integer", "minimum": 0},
                        "scale": {"type": "integer", "default": 2, "minimum": 1, "maximum": 4},
                    },
                },
            },
            {
                "name": "scribeforge_submit_review_decision",
                "description": (
                    "Submit a verified proofreading decision for one (page_index, pair_index) "
                    "item. Built-in anti-hallucination guardrails reject blank text or wild rewrites "
                    "unless allow_large_rewrite=true."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["page_index", "pair_index", "choice"],
                    "properties": {
                        "page_index": {"type": "integer", "minimum": 0},
                        "pair_index": {"type": "integer", "minimum": 0},
                        "choice": {"type": "string", "enum": ["primary", "secondary", "custom"]},
                        "custom_text": {"type": "string"},
                        "review_token": {"type": "string"},
                        "agent_name": {"type": "string", "default": "opencode"},
                        "rationale": {"type": "string", "default": ""},
                        "allow_large_rewrite": {"type": "boolean", "default": False},
                    },
                },
            },
            {
                "name": "scribeforge_submit_batch_decisions",
                "description": (
                    "Submit up to 50 proofreading decisions in one round-trip with per-item "
                    "anti-hallucination validation."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["decisions"],
                    "properties": {
                        "agent_name": {"type": "string", "default": "opencode"},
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
                                        "enum": ["primary", "secondary", "custom"],
                                    },
                                    "custom_text": {"type": "string"},
                                    "review_token": {"type": "string"},
                                    "rationale": {"type": "string", "default": ""},
                                    "allow_large_rewrite": {"type": "boolean", "default": False},
                                },
                            },
                        },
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
        if name == "scribeforge_apply_pattern_decision":
            return self._json_content(self._tool_apply_pattern_decision(args))
        if name == "scribeforge_next_review_batch":
            return self._json_content(self._tool_next_review_batch(args))
        if name == "scribeforge_get_review_crop_image":
            return self._tool_get_review_crop_image(args)
        if name == "scribeforge_submit_review_decision":
            return self._json_content(self._tool_submit_review_decision(args))
        if name == "scribeforge_submit_batch_decisions":
            return self._json_content(self._tool_submit_batch_decisions(args))
        raise ValueError(f"unknown tool: {name}")

    @staticmethod
    def _json_content(payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "content": [
                {"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}
            ],
            "isError": False,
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
            store, pid, include_furniture=include_furniture, min_occurrences=2, limit=5
        )
        return {
            "project_id": pid,
            "title": project.title,
            "source_uri": project.source_uri,
            "pages_total": len(pages),
            "unresolved_review_items": len(queued),
            "unresolved_per_100_pages": round((len(queued) / len(pages) * 100.0), 1)
            if pages
            else 0.0,
            "by_reason": dict(reason_counts.most_common()),
            "top_repeated_patterns": patterns,
            "recommended_next_action": (
                "scribeforge_list_repeated_patterns"
                if patterns
                else ("scribeforge_next_review_batch" if queued else "ready_to_export")
            ),
        }

    def _collect_repeated_patterns(
        self,
        store: SQLiteStore,
        pid: int,
        *,
        include_furniture: bool,
        min_occurrences: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        queued = review_queue(store, pid, include_page_furniture=include_furniture)
        by_page: dict[int, list[Any]] = {}
        for item in queued:
            by_page.setdefault(item.page_index, []).append(item)

        counts: Counter[tuple[str, str, str]] = Counter()
        sample_coords: dict[tuple[str, str, str], list[tuple[int, int, str | None]]] = {}
        for page_index, page_items in by_page.items():
            ver_id = store.latest_verification_id(pid, page_index)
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
                counts[key] += 1
                coords = sample_coords.setdefault(key, [])
                if len(coords) < 2:
                    coords.append((item.page_index, item.pair_index, item.furniture_reason))

        results: list[dict[str, Any]] = []
        for (kind, p_txt, s_txt), count in counts.most_common(limit):
            if count < min_occurrences:
                break
            samples: list[dict[str, Any]] = []
            for p_idx, pair_idx, furn_reason in sample_coords[(kind, p_txt, s_txt)]:
                detail = review_detail(store, pid, p_idx, pair_idx, furniture_reason=furn_reason)
                samples.append(
                    {
                        "page_index": p_idx,
                        "pair_index": pair_idx,
                        "primary_line": detail.primary_text,
                        "secondary_line": detail.secondary_text,
                    }
                )
            results.append(
                {
                    "kind": kind,
                    "primary_text": p_txt,
                    "secondary_text": s_txt,
                    "occurrences": count,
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
        )
        return {"project_id": pid, "pattern_count": len(patterns), "patterns": patterns}

    def _tool_apply_pattern_decision(self, args: dict[str, Any]) -> dict[str, Any]:
        kind = str(args["kind"])
        p_txt = str(args["primary_text"])
        s_txt = str(args["secondary_text"])
        choice = str(args["choice"])
        if choice not in ("primary", "secondary"):
            raise ValueError("pattern choice must be 'primary' or 'secondary'")
        dry_run = bool(args.get("dry_run", False))
        agent_name = str(args.get("agent_name", "opencode"))
        rationale = str(args.get("rationale", ""))
        include_furniture = bool(args.get("include_page_furniture", False))

        store, pid = self._open_store()
        queued = review_queue(store, pid, include_page_furniture=include_furniture)
        matched: list[dict[str, Any]] = []
        applied: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []

        by_page: dict[int, list[Any]] = {}
        for item in queued:
            by_page.setdefault(item.page_index, []).append(item)

        matching_items: list[Any] = []
        for page_index, page_items in by_page.items():
            ver_id = store.latest_verification_id(pid, page_index)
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
                if (c.kind.value, c.primary_text, c.secondary_text) == (kind, p_txt, s_txt):
                    matching_items.append(item)

        for item in matching_items:
            detail = review_detail(
                store,
                pid,
                item.page_index,
                item.pair_index,
                furniture_reason=item.furniture_reason,
            )
            matched.append(
                {
                    "page_index": item.page_index,
                    "pair_index": item.pair_index,
                    "primary_text": detail.primary_text,
                    "secondary_text": detail.secondary_text,
                }
            )
            if dry_run:
                continue
            try:
                res = _record_agent_decision(
                    store,
                    pid,
                    item.page_index,
                    item.pair_index,
                    choice=choice,
                    agent_name=agent_name,
                    rationale=rationale or f"pattern:{kind}",
                    extra_refs=(f"mcp_pattern:{kind}",),
                )
                applied.append(res)
            except (AgentDecisionGuardError, ValueError) as exc:
                skipped.append(
                    {
                        "page_index": item.page_index,
                        "pair_index": item.pair_index,
                        "error": str(exc),
                    }
                )

        return {
            "dry_run": dry_run,
            "pattern": {"kind": kind, "primary_text": p_txt, "secondary_text": s_txt},
            "choice": choice,
            "matched_count": len(matched),
            "applied_count": len(applied),
            "skipped_count": len(skipped),
            "preview_samples": matched[:5],
            "skipped": skipped[:10],
        }

    def _tool_next_review_batch(self, args: dict[str, Any]) -> dict[str, Any]:
        limit = min(20, max(1, int(args.get("limit", 5))))
        offset = max(0, int(args.get("offset", 0)))
        risk_filter = str(args.get("risk_filter", "all"))
        page_start = args.get("page_start")
        page_end = args.get("page_end")
        include_furniture = bool(args.get("include_page_furniture", False))

        store, pid = self._open_store()
        queued = review_queue(store, pid, include_page_furniture=include_furniture)
        filtered = []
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
                    "context": _neighbor_context(store, pid, item.page_index, item.pair_index),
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
            "offset": offset,
            "returned": len(items_out),
            "items": items_out,
        }

    def _tool_get_review_crop_image(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        page_index = int(args["page_index"])
        pair_index = int(args["pair_index"])
        scale = min(4, max(1, int(args.get("scale", 2))))
        b64_png, meta = _render_crop_png_base64(
            store, pid, page_index, pair_index, store_root=self._store_path.parent, scale=scale
        )
        return {
            "content": [
                {"type": "image", "data": b64_png, "mimeType": "image/png"},
                {"type": "text", "text": json.dumps(meta, ensure_ascii=False, indent=2)},
            ],
            "isError": False,
        }

    def _tool_submit_review_decision(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        return _record_agent_decision(
            store,
            pid,
            int(args["page_index"]),
            int(args["pair_index"]),
            choice=str(args["choice"]),
            custom_text=None if args.get("custom_text") is None else str(args["custom_text"]),
            review_token=None if args.get("review_token") is None else str(args["review_token"]),
            agent_name=str(args.get("agent_name", "opencode")),
            rationale=str(args.get("rationale", "")),
            allow_large_rewrite=bool(args.get("allow_large_rewrite", False)),
        )

    def _tool_submit_batch_decisions(self, args: dict[str, Any]) -> dict[str, Any]:
        store, pid = self._open_store()
        default_agent = str(args.get("agent_name", "opencode"))
        raw_decisions = args.get("decisions", [])
        if not isinstance(raw_decisions, list):
            raise TypeError("decisions must be a list of decision objects")
        decisions = list(raw_decisions)
        if len(decisions) > 50:
            raise ValueError("at most 50 decisions may be submitted per batch")
        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        for entry in decisions:
            if not isinstance(entry, dict):
                rejected.append(
                    {
                        "page_index": None,
                        "pair_index": None,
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
                    rationale=str(entry.get("rationale", "")),
                    allow_large_rewrite=bool(entry.get("allow_large_rewrite", False)),
                )
                accepted.append(res)
            except (AgentDecisionGuardError, ValueError, KeyError, TypeError) as exc:
                rejected.append(
                    {
                        "page_index": entry.get("page_index"),
                        "pair_index": entry.get("pair_index"),
                        "error": str(exc),
                    }
                )
        return {
            "accepted_count": len(accepted),
            "rejected_count": len(rejected),
            "accepted": accepted,
            "rejected": rejected,
        }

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
                        "message": "Invalid params: arguments must be a JSON object",
                    },
                }
            try:
                result = self.call_tool(tool_name, tool_args)
                return {"jsonrpc": "2.0", "id": req_id, "result": result}
            except (
                AgentDecisionGuardError,
                ValueError,
                FileNotFoundError,
                KeyError,
                TypeError,
            ) as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"error: {exc}"}],
                        "isError": True,
                    },
                }

        if req_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> int:
        """Serve newline-delimited JSON-RPC 2.0 requests over stdio."""

        inp = stdin if stdin is not None else sys.stdin
        out = stdout if stdout is not None else sys.stdout
        for raw_line in inp:
            line = raw_line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                out.write(json.dumps(err, ensure_ascii=False) + "\n")
                out.flush()
                continue
            response = self.handle_request(request)
            if response is not None:
                out.write(json.dumps(response, ensure_ascii=False) + "\n")
                out.flush()
        return 0


def opencode_mcp_config(store_path: Path, *, command: str = "scribeforge") -> dict[str, Any]:
    """Generate a ready-to-paste OpenCode ``opencode.json`` MCP server configuration."""

    return {
        "mcp": {
            SERVER_NAME: {
                "type": "local",
                "command": [command, "mcp-server", "--store", str(store_path)],
                "enabled": True,
            }
        }
    }

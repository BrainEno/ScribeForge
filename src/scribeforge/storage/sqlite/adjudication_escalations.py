"""Schema v24 migration and repository methods for AI agent escalations.

Persists items that an autonomous visual adjudication agent could not safely
auto-adjudicate (e.g. ``unresolvable``, ``low_confidence``, ``cross_verify_required``,
``cross_verify_disagreement``, or ``policy_suspended``) so that:

1. Local agents do not loop infinitely re-claiming the exact same unresolvable
   items for the same ``review_token``.
2. Human reviewers immediately see why the AI deferred each item, what text it
   leaned toward, and which model/confidence produced the escalation.
3. Recording any human or stronger-model decision atomically clears the active
   escalation while preserving full append-only audit history.
"""

from __future__ import annotations

import math
import sqlite3
from typing import Any

from ._base import _SQLiteStoreBase

_LATEST_VERIFICATION_SQL = (
    "ae.verification_id = ("
    "SELECT MAX(vr.id) FROM verification_runs vr "
    "JOIN pages p ON p.id = vr.page_id "
    "WHERE p.project_id = ae.project_id AND p.page_index = ae.page_index)"
)

V24_ESCALATION_DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS agent_escalations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        page_index INTEGER NOT NULL CHECK(page_index >= 0),
        pair_index INTEGER NOT NULL CHECK(pair_index >= 0),
        verification_id INTEGER NOT NULL REFERENCES verification_runs(id) ON DELETE RESTRICT,
        review_token TEXT NOT NULL DEFAULT '',
        conflict_kind TEXT NOT NULL DEFAULT '',
        routing TEXT NOT NULL CHECK(length(trim(routing)) > 0),
        tier TEXT NOT NULL DEFAULT '',
        agent_name TEXT NOT NULL DEFAULT '',
        model_name TEXT NOT NULL DEFAULT '',
        suggested_choice TEXT NOT NULL DEFAULT '',
        suggested_text TEXT,
        reported_confidence REAL,
        rationale TEXT NOT NULL DEFAULT '',
        is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
        resolved_by_decision_id INTEGER REFERENCES decisions(id) ON DELETE RESTRICT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        resolved_at TEXT
    )
    """,
    (
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_escalations_active_unique "
        "ON agent_escalations(project_id, page_index, pair_index) "
        "WHERE is_active = 1"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_agent_escalations_project_routing "
        "ON agent_escalations(project_id, is_active, routing, page_index, pair_index)"
    ),
)


def migrate_adjudication_v24(connection: sqlite3.Connection) -> None:
    """Apply the non-destructive v24 escalation queue migration."""

    for ddl in V24_ESCALATION_DDL:
        connection.execute(ddl)


class _AdjudicationEscalationMixin(_SQLiteStoreBase):
    """Repository mixin for persisted AI agent escalations (v24+)."""

    def record_agent_escalation(
        self,
        *,
        project_id: int,
        page_index: int,
        pair_index: int,
        verification_id: int,
        review_token: str,
        conflict_kind: str,
        routing: str,
        tier: str = "",
        agent_name: str = "",
        model_name: str = "",
        suggested_choice: str = "",
        suggested_text: str | None = None,
        reported_confidence: float | None = None,
        rationale: str = "",
    ) -> int:
        """Persist an active AI escalation without deleting prior escalation history."""

        clean_routing = routing.strip()
        if not clean_routing:
            raise ValueError("routing must not be empty")
        clean_conf: float | None = None
        if reported_confidence is not None:
            clean_conf = float(reported_confidence)
            if not math.isfinite(clean_conf) or not (0.0 <= clean_conf <= 1.0):
                raise ValueError("reported_confidence must be a finite float in [0.0, 1.0]")
        with self._connection() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version < 24:
                raise RuntimeError(
                    f"database schema version {version} does not support agent_escalations; "
                    "run SQLiteStore.initialize() to upgrade to v24"
                )
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE agent_escalations
                SET is_active = 0
                WHERE project_id = ? AND page_index = ? AND pair_index = ? AND is_active = 1
                """,
                (project_id, page_index, pair_index),
            )
            cursor = connection.execute(
                """
                INSERT INTO agent_escalations(
                    project_id, page_index, pair_index, verification_id,
                    review_token, conflict_kind, routing, tier,
                    agent_name, model_name, suggested_choice, suggested_text,
                    reported_confidence, rationale, is_active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    project_id,
                    page_index,
                    pair_index,
                    verification_id,
                    review_token.strip(),
                    conflict_kind.strip(),
                    clean_routing,
                    tier.strip(),
                    agent_name.strip(),
                    model_name.strip(),
                    suggested_choice.strip(),
                    suggested_text,
                    clean_conf,
                    rationale.strip()[:500],
                ),
            )
            return self._last_id(cursor)

    def active_escalated_tokens(self, project_id: int) -> dict[tuple[int, int], str]:
        """Map ``(page_index, pair_index)`` to current ``review_token`` for active, non-stale escalations.

        Validates both latest ``verification_id`` and latest ``vlm_reviews.id`` in a single indexed
        query so callers avoid N+1 ``review_detail()`` lookups when filtering the review queue.
        """

        with self._connection() as connection:
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 24:
                return {}
            rows = connection.execute(
                f"""
                SELECT ae.page_index, ae.pair_index, ae.verification_id, ae.review_token,
                       COALESCE((
                           SELECT MAX(vrw.id)
                           FROM vlm_reviews vrw
                           JOIN review_candidates rc ON rc.id = vrw.review_candidate_id
                           JOIN alignments a ON a.id = rc.alignment_id
                           WHERE a.verification_run_id = ae.verification_id
                             AND a.pair_index = ae.pair_index
                       ), 0) AS latest_vlm_review_id
                FROM agent_escalations ae
                WHERE ae.project_id = ? AND ae.is_active = 1 AND {_LATEST_VERIFICATION_SQL}
                """,
                (project_id,),
            ).fetchall()
            active: dict[tuple[int, int], str] = {}
            for r in rows:
                esc_token = str(r["review_token"])
                live_token = f"v{int(r['verification_id'])}:r{int(r['latest_vlm_review_id'])}"
                if not esc_token or esc_token == live_token:
                    active[(int(r["page_index"]), int(r["pair_index"]))] = esc_token or live_token
            return active

    def list_active_escalations(
        self,
        project_id: int,
        *,
        routing: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List active AI-escalated items awaiting human review."""

        with self._connection() as connection:
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 24:
                return []
            clauses = ["ae.project_id = ?", "ae.is_active = 1", _LATEST_VERIFICATION_SQL]
            params: list[Any] = [project_id]
            if routing is not None and routing.strip():
                clauses.append("ae.routing = ?")
                params.append(routing.strip())
            params.append(max(1, int(limit)))
            rows = connection.execute(
                f"""
                SELECT ae.id, ae.project_id, ae.page_index, ae.pair_index, ae.verification_id,
                       ae.review_token, ae.conflict_kind, ae.routing, ae.tier,
                       ae.agent_name, ae.model_name, ae.suggested_choice, ae.suggested_text,
                       ae.reported_confidence, ae.rationale, ae.created_at
                FROM agent_escalations ae
                WHERE {" AND ".join(clauses)}
                ORDER BY ae.page_index ASC, ae.pair_index ASC, ae.id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [
                {
                    "escalation_id": int(r["id"]),
                    "project_id": int(r["project_id"]),
                    "page_index": int(r["page_index"]),
                    "pair_index": int(r["pair_index"]),
                    "verification_id": int(r["verification_id"]),
                    "review_token": str(r["review_token"]),
                    "conflict_kind": str(r["conflict_kind"]),
                    "routing": str(r["routing"]),
                    "tier": str(r["tier"]),
                    "agent_name": str(r["agent_name"]),
                    "model_name": str(r["model_name"]),
                    "suggested_choice": str(r["suggested_choice"]),
                    "suggested_text": (
                        None if r["suggested_text"] is None else str(r["suggested_text"])
                    ),
                    "reported_confidence": (
                        None
                        if r["reported_confidence"] is None
                        else float(r["reported_confidence"])
                    ),
                    "rationale": str(r["rationale"]),
                    "created_at": str(r["created_at"]),
                }
                for r in rows
            ]

    def count_active_escalations_by_routing(self, project_id: int) -> dict[str, int]:
        """Return active escalation counts grouped by routing reason."""

        with self._connection() as connection:
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 24:
                return {}
            rows = connection.execute(
                f"""
                SELECT ae.routing, COUNT(*) AS cnt
                FROM agent_escalations ae
                WHERE ae.project_id = ? AND ae.is_active = 1 AND {_LATEST_VERIFICATION_SQL}
                GROUP BY ae.routing
                ORDER BY cnt DESC, ae.routing ASC
                """,
                (project_id,),
            ).fetchall()
            return {str(r["routing"]): int(r["cnt"]) for r in rows}

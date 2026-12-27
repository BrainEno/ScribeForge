"""Append-only persistence for the Autonomous Visual Adjudication Engine.

Provides repository methods for:
- Batch/rule tracking and decision provenance links (``agent_adjudication_batches``,
  ``agent_batch_decisions``)
- Append-only decision rollbacks (``decision_rollbacks``) without ever deleting
  raw OCR evidence or historical decision rows
- Idempotency keys (``agent_idempotency_keys``)
- Multi-agent claim leases (``agent_leases``)
- Dual-agent cross-verification logs (``agent_cross_verifications``)
- Human spot-check calibration feedback (``agent_calibration_feedback``)
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Any

from ._base import _SQLiteStoreBase

V22_ADJUDICATION_DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS decision_rollbacks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        decision_id INTEGER NOT NULL UNIQUE REFERENCES decisions(id) ON DELETE RESTRICT,
        batch_id TEXT,
        rule_key TEXT,
        reason TEXT NOT NULL CHECK(length(trim(reason)) > 0),
        actor TEXT NOT NULL DEFAULT 'human',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_decision_rollbacks_project_batch "
        "ON decision_rollbacks(project_id, batch_id, id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_decision_rollbacks_project_rule "
        "ON decision_rollbacks(project_id, rule_key, id)"
    ),
    """
    CREATE TABLE IF NOT EXISTS agent_adjudication_batches (
        batch_id TEXT PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        batch_kind TEXT NOT NULL CHECK(
            batch_kind IN ('pattern', 'batch', 'cross_verify', 'claim')
        ),
        rule_key TEXT,
        agent_name TEXT NOT NULL,
        model_name TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL CHECK(
            status IN ('running', 'completed', 'partial', 'rolled_back', 'failed')
        ),
        cursor_offset INTEGER NOT NULL DEFAULT 0 CHECK(cursor_offset >= 0),
        total_targeted INTEGER NOT NULL DEFAULT 0 CHECK(total_targeted >= 0),
        accepted_count INTEGER NOT NULL DEFAULT 0 CHECK(accepted_count >= 0),
        rejected_count INTEGER NOT NULL DEFAULT 0 CHECK(rejected_count >= 0),
        skipped_count INTEGER NOT NULL DEFAULT 0 CHECK(skipped_count >= 0),
        metadata_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_agent_batches_project "
        "ON agent_adjudication_batches(project_id, created_at)"
    ),
    """
    CREATE TABLE IF NOT EXISTS agent_batch_decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        batch_id TEXT NOT NULL REFERENCES agent_adjudication_batches(batch_id)
            ON DELETE RESTRICT,
        decision_id INTEGER NOT NULL REFERENCES decisions(id) ON DELETE RESTRICT,
        page_index INTEGER NOT NULL CHECK(page_index >= 0),
        pair_index INTEGER NOT NULL CHECK(pair_index >= 0),
        rule_key TEXT,
        conflict_kind TEXT NOT NULL DEFAULT '',
        agent_name TEXT NOT NULL DEFAULT '',
        model_name TEXT NOT NULL DEFAULT '',
        confidence_tier TEXT NOT NULL DEFAULT '',
        reported_confidence REAL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(batch_id, decision_id)
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_agent_batch_decisions_batch "
        "ON agent_batch_decisions(project_id, batch_id, id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_agent_batch_decisions_rule "
        "ON agent_batch_decisions(project_id, rule_key, id)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS idx_agent_batch_decisions_decision "
        "ON agent_batch_decisions(decision_id)"
    ),
    """
    CREATE TABLE IF NOT EXISTS agent_idempotency_keys (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        idempotency_key TEXT NOT NULL CHECK(length(trim(idempotency_key)) > 0),
        decision_id INTEGER REFERENCES decisions(id) ON DELETE RESTRICT,
        result_json TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (project_id, idempotency_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_leases (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        page_index INTEGER NOT NULL CHECK(page_index >= 0),
        pair_index INTEGER NOT NULL CHECK(pair_index >= 0),
        owner_agent TEXT NOT NULL CHECK(length(trim(owner_agent)) > 0),
        lease_token TEXT NOT NULL CHECK(length(trim(lease_token)) > 0),
        claimed_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        PRIMARY KEY (project_id, page_index, pair_index)
    )
    """,
    ("CREATE INDEX IF NOT EXISTS idx_agent_leases_expires ON agent_leases(project_id, expires_at)"),
    """
    CREATE TABLE IF NOT EXISTS agent_cross_verifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        page_index INTEGER NOT NULL CHECK(page_index >= 0),
        pair_index INTEGER NOT NULL CHECK(pair_index >= 0),
        decision_id INTEGER REFERENCES decisions(id) ON DELETE RESTRICT,
        primary_agent TEXT NOT NULL,
        primary_model TEXT NOT NULL DEFAULT '',
        primary_choice TEXT NOT NULL,
        primary_text TEXT NOT NULL,
        primary_confidence REAL,
        verifier_agent TEXT,
        verifier_model TEXT,
        verifier_choice TEXT,
        verifier_text TEXT,
        verifier_confidence REAL,
        agreed INTEGER,
        degraded_single_agent INTEGER NOT NULL DEFAULT 0,
        disagreement_reason TEXT NOT NULL DEFAULT '',
        final_status TEXT NOT NULL CHECK(
            final_status IN (
                'accepted',
                'deferred_to_human',
                'degraded_accepted',
                'degraded_deferred'
            )
        ),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_agent_cross_verifications_project "
        "ON agent_cross_verifications(project_id, page_index, pair_index, id)"
    ),
    """
    CREATE TABLE IF NOT EXISTS agent_calibration_feedback (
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
    """,
    (
        "CREATE INDEX IF NOT EXISTS idx_agent_calibration_project_kind "
        "ON agent_calibration_feedback(project_id, conflict_kind, id)"
    ),
)


class _AdjudicationEngineRepositoryMixin(_SQLiteStoreBase):
    """Repository mixin for autonomous visual adjudication persistence (v22+)."""

    @staticmethod
    def _ensure_v22_tables(connection: sqlite3.Connection) -> None:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version < 22:
            raise RuntimeError(
                f"database schema version {version} does not support autonomous adjudication "
                "tables; run SQLiteStore.initialize() to upgrade to v22"
            )

    # ------------------------------------------------------------------
    # Idempotency keys
    # ------------------------------------------------------------------

    def get_idempotency_result(
        self, project_id: int, idempotency_key: str
    ) -> dict[str, Any] | None:
        key = idempotency_key.strip()
        if not key:
            return None
        with self._connection() as connection:
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 22:
                return None
            row = connection.execute(
                """
                SELECT result_json, decision_id, created_at
                FROM agent_idempotency_keys
                WHERE project_id = ? AND idempotency_key = ?
                """,
                (project_id, key),
            ).fetchone()
            if row is None:
                return None
            parsed = json.loads(str(row["result_json"]))
            if isinstance(parsed, dict):
                parsed["idempotent_replay"] = True
                return parsed
            return None

    def record_idempotency_result(
        self,
        project_id: int,
        idempotency_key: str,
        result: dict[str, Any],
        *,
        decision_id: int | None = None,
    ) -> None:
        key = idempotency_key.strip()
        if not key:
            return
        with self._connection() as connection:
            self._ensure_v22_tables(connection)
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT OR IGNORE INTO agent_idempotency_keys(
                    project_id, idempotency_key, decision_id, result_json
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    project_id,
                    key,
                    decision_id,
                    json.dumps(result, ensure_ascii=False),
                ),
            )

    # ------------------------------------------------------------------
    # Multi-agent leases
    # ------------------------------------------------------------------

    def claim_review_leases(
        self,
        project_id: int,
        items: list[tuple[int, int]],
        *,
        owner_agent: str,
        ttl_seconds: float = 300.0,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Atomically claim leases for (page_index, pair_index) items.

        Returns ``(claimed, conflicted)``. Expired leases are automatically
        reclaimed so crashed agents never block progress permanently.
        """

        now = time.time()
        expires_at = now + max(10.0, float(ttl_seconds))
        clean_owner = "_".join(owner_agent.split()) or "mcp-agent"
        claimed: list[dict[str, Any]] = []
        conflicted: list[dict[str, Any]] = []

        with self._connection() as connection:
            self._ensure_v22_tables(connection)
            connection.execute("BEGIN IMMEDIATE")
            # Prune expired leases for this project first.
            connection.execute(
                "DELETE FROM agent_leases WHERE project_id = ? AND expires_at <= ?",
                (project_id, now),
            )
            for page_index, pair_index in items:
                existing = connection.execute(
                    """
                    SELECT owner_agent, lease_token, expires_at
                    FROM agent_leases
                    WHERE project_id = ? AND page_index = ? AND pair_index = ?
                    """,
                    (project_id, page_index, pair_index),
                ).fetchone()
                if existing is not None and str(existing["owner_agent"]) != clean_owner:
                    conflicted.append(
                        {
                            "page_index": page_index,
                            "pair_index": pair_index,
                            "held_by": str(existing["owner_agent"]),
                            "expires_at": float(existing["expires_at"]),
                        }
                    )
                    continue
                token = uuid.uuid4().hex[:16]
                connection.execute(
                    """
                    INSERT INTO agent_leases(
                        project_id, page_index, pair_index, owner_agent,
                        lease_token, claimed_at, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_id, page_index, pair_index) DO UPDATE SET
                        owner_agent = excluded.owner_agent,
                        lease_token = excluded.lease_token,
                        claimed_at = excluded.claimed_at,
                        expires_at = excluded.expires_at
                    """,
                    (project_id, page_index, pair_index, clean_owner, token, now, expires_at),
                )
                claimed.append(
                    {
                        "page_index": page_index,
                        "pair_index": pair_index,
                        "owner_agent": clean_owner,
                        "lease_token": token,
                        "expires_at": expires_at,
                    }
                )
        return claimed, conflicted

    def check_or_consume_lease(
        self,
        project_id: int,
        page_index: int,
        pair_index: int,
        *,
        agent_name: str,
        lease_token: str | None = None,
        release_on_match: bool = True,
    ) -> tuple[bool, str | None]:
        """Verify no other agent holds an active lease on this item.

        Returns ``(ok, error_message)``.
        """

        now = time.time()
        clean_agent = "_".join(agent_name.split()) or "mcp-agent"
        with self._connection() as connection:
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 22:
                return True, None
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT owner_agent, lease_token, expires_at
                FROM agent_leases
                WHERE project_id = ? AND page_index = ? AND pair_index = ?
                """,
                (project_id, page_index, pair_index),
            ).fetchone()
            if row is None:
                return True, None
            if float(row["expires_at"]) <= now:
                connection.execute(
                    "DELETE FROM agent_leases WHERE project_id = ? AND page_index = ? AND pair_index = ?",
                    (project_id, page_index, pair_index),
                )
                return True, None
            held_owner = str(row["owner_agent"])
            held_token = str(row["lease_token"])
            if held_owner != clean_agent:
                return (
                    False,
                    f"item is currently leased by another agent ({held_owner}); retry after lease expiry",
                )
            if lease_token is not None and lease_token != held_token:
                return False, "lease_token mismatch for claimed item"
            if release_on_match:
                connection.execute(
                    "DELETE FROM agent_leases WHERE project_id = ? AND page_index = ? AND pair_index = ?",
                    (project_id, page_index, pair_index),
                )
            return True, None

    def list_active_leases(self, project_id: int) -> list[dict[str, Any]]:
        """List non-expired multi-agent claim leases for a project."""

        now = time.time()
        with self._connection() as connection:
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 22:
                return []
            rows = connection.execute(
                """
                SELECT page_index, pair_index, owner_agent, lease_token, claimed_at, expires_at
                FROM agent_leases
                WHERE project_id = ? AND expires_at > ?
                ORDER BY expires_at ASC, page_index ASC, pair_index ASC
                """,
                (project_id, now),
            ).fetchall()
            return [
                {
                    "page_index": int(r["page_index"]),
                    "pair_index": int(r["pair_index"]),
                    "owner_agent": str(r["owner_agent"]),
                    "lease_token": str(r["lease_token"]),
                    "claimed_at": float(r["claimed_at"]),
                    "expires_at": float(r["expires_at"]),
                    "remaining_seconds": max(0.0, round(float(r["expires_at"]) - now, 1)),
                }
                for r in rows
            ]

    def release_agent_leases(
        self,
        project_id: int,
        *,
        owner_agent: str | None = None,
        lease_token: str | None = None,
        force_all: bool = False,
    ) -> dict[str, Any]:
        """Release stuck or completed agent leases atomically."""

        now = time.time()
        clean_owner = None if owner_agent is None else ("_".join(owner_agent.split()) or None)
        clean_token = None if lease_token is None else (lease_token.strip() or None)
        if not force_all and clean_owner is None and clean_token is None:
            raise ValueError(
                "specify owner_agent, lease_token, or force_all=True to release leases"
            )

        with self._connection() as connection:
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 22:
                return {"released_count": 0, "remaining_active_count": 0}
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM agent_leases WHERE project_id = ? AND expires_at <= ?",
                (project_id, now),
            )
            if force_all:
                cur = connection.execute(
                    "DELETE FROM agent_leases WHERE project_id = ?",
                    (project_id,),
                )
            elif clean_token is not None and clean_owner is not None:
                cur = connection.execute(
                    "DELETE FROM agent_leases WHERE project_id = ? AND owner_agent = ? AND lease_token = ?",
                    (project_id, clean_owner, clean_token),
                )
            elif clean_token is not None:
                cur = connection.execute(
                    "DELETE FROM agent_leases WHERE project_id = ? AND lease_token = ?",
                    (project_id, clean_token),
                )
            else:
                cur = connection.execute(
                    "DELETE FROM agent_leases WHERE project_id = ? AND owner_agent = ?",
                    (project_id, clean_owner),
                )
            released = max(0, int(cur.rowcount))
            remaining = int(
                connection.execute(
                    "SELECT COUNT(*) FROM agent_leases WHERE project_id = ? AND expires_at > ?",
                    (project_id, now),
                ).fetchone()[0]
            )
            return {
                "released_count": released,
                "remaining_active_count": remaining,
            }

    # ------------------------------------------------------------------
    # Batches & decision links
    # ------------------------------------------------------------------

    def upsert_agent_batch(
        self,
        *,
        batch_id: str,
        project_id: int,
        batch_kind: str,
        agent_name: str,
        model_name: str = "",
        rule_key: str | None = None,
        status: str = "running",
        cursor_offset: int = 0,
        total_targeted: int = 0,
        accepted_count: int = 0,
        rejected_count: int = 0,
        skipped_count: int = 0,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self._connection() as connection:
            self._ensure_v22_tables(connection)
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO agent_adjudication_batches(
                    batch_id, project_id, batch_kind, rule_key, agent_name, model_name,
                    status, cursor_offset, total_targeted, accepted_count, rejected_count,
                    skipped_count, metadata_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(batch_id) DO UPDATE SET
                    status = excluded.status,
                    cursor_offset = excluded.cursor_offset,
                    total_targeted = excluded.total_targeted,
                    accepted_count = excluded.accepted_count,
                    rejected_count = excluded.rejected_count,
                    skipped_count = excluded.skipped_count,
                    metadata_json = excluded.metadata_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    batch_id,
                    project_id,
                    batch_kind,
                    rule_key,
                    agent_name,
                    model_name,
                    status,
                    cursor_offset,
                    total_targeted,
                    accepted_count,
                    rejected_count,
                    skipped_count,
                    json.dumps(metadata or {}, ensure_ascii=False),
                ),
            )

    def link_batch_decision(
        self,
        *,
        project_id: int,
        batch_id: str,
        decision_id: int,
        page_index: int,
        pair_index: int,
        rule_key: str | None = None,
        conflict_kind: str = "",
        agent_name: str = "",
        model_name: str = "",
        confidence_tier: str = "",
        reported_confidence: float | None = None,
    ) -> None:
        with self._connection() as connection:
            self._ensure_v22_tables(connection)
            connection.execute(
                """
                INSERT OR IGNORE INTO agent_batch_decisions(
                    project_id, batch_id, decision_id, page_index, pair_index,
                    rule_key, conflict_kind, agent_name, model_name,
                    confidence_tier, reported_confidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    batch_id,
                    decision_id,
                    page_index,
                    pair_index,
                    rule_key,
                    conflict_kind,
                    agent_name,
                    model_name,
                    confidence_tier,
                    reported_confidence,
                ),
            )

    def list_agent_batches(self, project_id: int, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._connection() as connection:
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 22:
                return []
            rows = connection.execute(
                """
                SELECT batch_id, batch_kind, rule_key, agent_name, model_name,
                       status, cursor_offset, total_targeted, accepted_count,
                       rejected_count, skipped_count, metadata_json, created_at, updated_at
                FROM agent_adjudication_batches
                WHERE project_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (project_id, limit),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                out.append(
                    {
                        "batch_id": str(row["batch_id"]),
                        "batch_kind": str(row["batch_kind"]),
                        "rule_key": row["rule_key"],
                        "agent_name": str(row["agent_name"]),
                        "model_name": str(row["model_name"]),
                        "status": str(row["status"]),
                        "cursor_offset": int(row["cursor_offset"]),
                        "total_targeted": int(row["total_targeted"]),
                        "accepted_count": int(row["accepted_count"]),
                        "rejected_count": int(row["rejected_count"]),
                        "skipped_count": int(row["skipped_count"]),
                        "metadata": json.loads(str(row["metadata_json"])),
                        "created_at": str(row["created_at"]),
                        "updated_at": str(row["updated_at"]),
                    }
                )
            return out

    def list_batch_decisions(
        self,
        project_id: int,
        *,
        batch_id: str | None = None,
        rule_key: str | None = None,
        include_rolled_back: bool = True,
    ) -> list[dict[str, Any]]:
        with self._connection() as connection:
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 22:
                return []
            clauses = ["abd.project_id = ?"]
            params: list[Any] = [project_id]
            if batch_id is not None:
                clauses.append("abd.batch_id = ?")
                params.append(batch_id)
            if rule_key is not None:
                clauses.append("abd.rule_key = ?")
                params.append(rule_key)
            if not include_rolled_back:
                clauses.append(
                    "NOT EXISTS (SELECT 1 FROM decision_rollbacks rb WHERE rb.decision_id = abd.decision_id)"
                )
            where = " AND ".join(clauses)
            rows = connection.execute(
                f"""
                SELECT abd.batch_id, abd.decision_id, abd.page_index, abd.pair_index,
                       abd.rule_key, abd.conflict_kind, abd.agent_name, abd.model_name,
                       abd.confidence_tier, abd.reported_confidence,
                       d.selected_text, d.actor, d.risk_score, d.created_at,
                       EXISTS (
                           SELECT 1 FROM decision_rollbacks rb
                           WHERE rb.decision_id = abd.decision_id
                       ) AS is_rolled_back
                FROM agent_batch_decisions abd
                JOIN decisions d ON d.id = abd.decision_id
                WHERE {where}
                ORDER BY abd.decision_id
                """,
                tuple(params),
            ).fetchall()
            return [
                {
                    "batch_id": str(row["batch_id"]),
                    "decision_id": int(row["decision_id"]),
                    "page_index": int(row["page_index"]),
                    "pair_index": int(row["pair_index"]),
                    "rule_key": row["rule_key"],
                    "conflict_kind": str(row["conflict_kind"]),
                    "agent_name": str(row["agent_name"]),
                    "model_name": str(row["model_name"]),
                    "confidence_tier": str(row["confidence_tier"]),
                    "reported_confidence": (
                        None
                        if row["reported_confidence"] is None
                        else float(row["reported_confidence"])
                    ),
                    "selected_text": str(row["selected_text"]),
                    "actor": str(row["actor"]),
                    "risk_score": (None if row["risk_score"] is None else float(row["risk_score"])),
                    "created_at": str(row["created_at"]),
                    "is_rolled_back": bool(row["is_rolled_back"]),
                }
                for row in rows
            ]

    # ------------------------------------------------------------------
    # Append-only rollback (NEVER deletes OCR or decision rows)
    # ------------------------------------------------------------------

    def rollback_agent_decisions(
        self,
        *,
        project_id: int,
        reason: str,
        batch_id: str | None = None,
        rule_key: str | None = None,
        decision_ids: list[int] | None = None,
        actor: str = "human",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Append rollback records for matching agent decisions without deleting any rows."""

        clean_reason = reason.strip()
        if not clean_reason:
            raise ValueError("rollback reason must not be empty")
        if batch_id is None and rule_key is None and not decision_ids:
            raise ValueError("specify at least one of batch_id, rule_key, or decision_ids")

        with self._connection() as connection:
            self._ensure_v22_tables(connection)
            connection.execute("BEGIN IMMEDIATE")
            target_rows: list[sqlite3.Row] = []
            requested_ids: list[int] | None = None
            if decision_ids:
                requested_ids = sorted({int(i) for i in decision_ids})
                placeholders = ",".join("?" for _ in requested_ids)
                target_rows = connection.execute(
                    f"""
                    SELECT d.id AS decision_id, p.page_index, d.pair_index,
                           abd.batch_id, abd.rule_key, d.selected_text, d.actor
                    FROM decisions d
                    JOIN pages p ON p.id = d.page_id
                    LEFT JOIN agent_batch_decisions abd ON abd.decision_id = d.id
                    WHERE p.project_id = ? AND d.id IN ({placeholders})
                    ORDER BY d.id
                    """,
                    (project_id, *requested_ids),
                ).fetchall()
            else:
                clauses = ["abd.project_id = ?"]
                params: list[Any] = [project_id]
                if batch_id is not None:
                    clauses.append("abd.batch_id = ?")
                    params.append(batch_id)
                if rule_key is not None:
                    clauses.append("abd.rule_key = ?")
                    params.append(rule_key)
                where = " AND ".join(clauses)
                target_rows = connection.execute(
                    f"""
                    SELECT abd.decision_id, abd.page_index, abd.pair_index,
                           abd.batch_id, abd.rule_key, d.selected_text, d.actor
                    FROM agent_batch_decisions abd
                    JOIN decisions d ON d.id = abd.decision_id
                    WHERE {where}
                    ORDER BY abd.decision_id
                    """,
                    tuple(params),
                ).fetchall()

            found_ids = {int(row["decision_id"]) for row in target_rows}
            missing_ids = (
                [did for did in requested_ids if did not in found_ids]
                if requested_ids is not None
                else []
            )

            already_rolled_back = {
                int(r[0])
                for r in connection.execute(
                    "SELECT decision_id FROM decision_rollbacks WHERE project_id = ?",
                    (project_id,),
                ).fetchall()
            }

            to_rollback: list[dict[str, Any]] = []
            skipped_already: list[int] = []
            for row in target_rows:
                did = int(row["decision_id"])
                if did in already_rolled_back:
                    skipped_already.append(did)
                    continue
                to_rollback.append(
                    {
                        "decision_id": did,
                        "page_index": int(row["page_index"]),
                        "pair_index": int(row["pair_index"]),
                        "batch_id": row["batch_id"] or batch_id,
                        "rule_key": row["rule_key"] or rule_key,
                        "selected_text": str(row["selected_text"]),
                        "actor": str(row["actor"]),
                    }
                )

            if not dry_run:
                for item in to_rollback:
                    connection.execute(
                        """
                        INSERT INTO decision_rollbacks(
                            project_id, decision_id, batch_id, rule_key, reason, actor
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            project_id,
                            item["decision_id"],
                            item["batch_id"],
                            item["rule_key"],
                            clean_reason,
                            actor,
                        ),
                    )
                if batch_id is not None and to_rollback:
                    remaining_in_batch = int(
                        connection.execute(
                            """
                            SELECT COUNT(*)
                            FROM agent_batch_decisions abd
                            WHERE abd.project_id = ? AND abd.batch_id = ?
                              AND NOT EXISTS (
                                  SELECT 1 FROM decision_rollbacks dr
                                  WHERE dr.project_id = abd.project_id
                                    AND dr.decision_id = abd.decision_id
                              )
                            """,
                            (project_id, batch_id),
                        ).fetchone()[0]
                    )
                    if remaining_in_batch == 0:
                        connection.execute(
                            """
                            UPDATE agent_adjudication_batches
                            SET status = 'rolled_back', updated_at = CURRENT_TIMESTAMP
                            WHERE project_id = ? AND batch_id = ?
                            """,
                            (project_id, batch_id),
                        )

            return {
                "dry_run": dry_run,
                "project_id": project_id,
                "batch_id": batch_id,
                "rule_key": rule_key,
                "reason": clean_reason,
                "rolled_back_count": len(to_rollback),
                "already_rolled_back_count": len(skipped_already),
                "matched_decision_ids": [item["decision_id"] for item in to_rollback],
                "already_rolled_back_ids": skipped_already,
                "missing_decision_ids": missing_ids,
                "rolled_back_decisions": to_rollback[:50],
                "historical_rows_preserved": True,
            }

    # ------------------------------------------------------------------
    # Cross-verification & calibration feedback
    # ------------------------------------------------------------------

    def record_cross_verification(
        self,
        *,
        project_id: int,
        page_index: int,
        pair_index: int,
        decision_id: int | None,
        primary_agent: str,
        primary_model: str,
        primary_choice: str,
        primary_text: str,
        primary_confidence: float | None,
        verifier_agent: str | None,
        verifier_model: str | None,
        verifier_choice: str | None,
        verifier_text: str | None,
        verifier_confidence: float | None,
        agreed: bool | None,
        degraded_single_agent: bool,
        disagreement_reason: str,
        final_status: str,
    ) -> int:
        with self._connection() as connection:
            self._ensure_v22_tables(connection)
            cursor = connection.execute(
                """
                INSERT INTO agent_cross_verifications(
                    project_id, page_index, pair_index, decision_id,
                    primary_agent, primary_model, primary_choice, primary_text, primary_confidence,
                    verifier_agent, verifier_model, verifier_choice, verifier_text,
                    verifier_confidence, agreed, degraded_single_agent,
                    disagreement_reason, final_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    page_index,
                    pair_index,
                    decision_id,
                    primary_agent,
                    primary_model,
                    primary_choice,
                    primary_text,
                    primary_confidence,
                    verifier_agent,
                    verifier_model,
                    verifier_choice,
                    verifier_text,
                    verifier_confidence,
                    None if agreed is None else (1 if agreed else 0),
                    1 if degraded_single_agent else 0,
                    disagreement_reason,
                    final_status,
                ),
            )
            return self._last_id(cursor)

    def list_cross_verifications(self, project_id: int) -> list[dict[str, Any]]:
        with self._connection() as connection:
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 22:
                return []
            rows = connection.execute(
                """
                SELECT * FROM agent_cross_verifications
                WHERE project_id = ?
                ORDER BY id
                """,
                (project_id,),
            ).fetchall()
            return [dict(row) for row in rows]

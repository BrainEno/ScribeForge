"""Spot-check calibration feedback persistence and v23 schema migration.

Separates calibration feedback deduplication, atomic spot-check feedback +
human-override writes, and active feedback queries from ``adjudication_engine.py``
to keep every SQLite repository module cohesive and bounded in size.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from ._base import _SQLiteStoreBase
from .models import PageRecord


def migrate_adjudication_v23(connection: sqlite3.Connection) -> None:
    """Upgrade ``agent_calibration_feedback`` with single-active-row enforcement.

    Preserves every historical feedback row (zero deletion): if a v22 database
    accumulated duplicate rows for the same ``(project_id, decision_id)``, older
    rows are marked ``is_active = 0`` with ``superseded_by_id`` pointing at the
    newest row before creating the partial unique index.
    """

    cols = {
        str(row["name"])
        for row in connection.execute("PRAGMA table_info(agent_calibration_feedback)").fetchall()
    }
    if "is_active" not in cols:
        connection.execute(
            "ALTER TABLE agent_calibration_feedback "
            "ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1))"
        )
    if "superseded_by_id" not in cols:
        connection.execute(
            "ALTER TABLE agent_calibration_feedback "
            "ADD COLUMN superseded_by_id INTEGER REFERENCES agent_calibration_feedback(id)"
        )
    connection.execute(
        """
        UPDATE agent_calibration_feedback
        SET is_active = 0,
            superseded_by_id = (
                SELECT MAX(f2.id)
                FROM agent_calibration_feedback f2
                WHERE f2.project_id = agent_calibration_feedback.project_id
                  AND f2.decision_id = agent_calibration_feedback.decision_id
                  AND f2.is_active = 1
            )
        WHERE is_active = 1
          AND id < (
              SELECT MAX(f2.id)
              FROM agent_calibration_feedback f2
              WHERE f2.project_id = agent_calibration_feedback.project_id
                AND f2.decision_id = agent_calibration_feedback.decision_id
                AND f2.is_active = 1
          )
        """
    )
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_calibration_active_unique
        ON agent_calibration_feedback(project_id, decision_id)
        WHERE is_active = 1
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_agent_calibration_project_decision_active
        ON agent_calibration_feedback(project_id, decision_id, is_active, id)
        """
    )


class _AdjudicationCalibrationMixin(_SQLiteStoreBase):
    """Repository mixin for spot-check calibration feedback persistence (v22/v23+)."""

    @staticmethod
    def _ensure_calibration_tables(connection: sqlite3.Connection) -> None:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version < 22:
            raise RuntimeError(
                f"database schema version {version} does not support autonomous adjudication "
                "tables; run SQLiteStore.initialize() to upgrade"
            )

    def record_calibration_feedback(
        self,
        *,
        project_id: int,
        decision_id: int,
        conflict_kind: str,
        agent_name: str,
        model_name: str,
        reported_tier: str,
        reported_confidence: float | None,
        human_verdict: str,
        corrected_text: str | None = None,
        notes: str = "",
    ) -> int:
        with self._connection() as connection:
            self._ensure_calibration_tables(connection)
            cursor = connection.execute(
                """
                INSERT INTO agent_calibration_feedback(
                    project_id, decision_id, conflict_kind, agent_name, model_name,
                    reported_tier, reported_confidence, human_verdict,
                    corrected_text, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    decision_id,
                    conflict_kind,
                    agent_name,
                    model_name,
                    reported_tier,
                    reported_confidence,
                    human_verdict,
                    corrected_text,
                    notes,
                ),
            )
            return self._last_id(cursor)

    def list_calibration_feedback(
        self, project_id: int, *, active_only: bool = True
    ) -> list[dict[str, Any]]:
        with self._connection() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version < 22:
                return []
            if version >= 23 and active_only:
                rows = connection.execute(
                    """
                    SELECT * FROM agent_calibration_feedback
                    WHERE project_id = ? AND is_active = 1
                    ORDER BY id
                    """,
                    (project_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM agent_calibration_feedback
                    WHERE project_id = ?
                    ORDER BY id
                    """,
                    (project_id,),
                ).fetchall()
            return [dict(row) for row in rows]

    def get_active_calibration_feedback_map(self, project_id: int) -> dict[int, dict[str, Any]]:
        """Return active calibration feedback indexed by ``decision_id``."""

        out: dict[int, dict[str, Any]] = {}
        for row in self.list_calibration_feedback(project_id, active_only=True):
            out[int(row["decision_id"])] = row
        return out

    def record_spot_check_feedback_atomic(
        self,
        *,
        project_id: int,
        decision_id: int,
        human_verdict: str,
        corrected_text: str | None = None,
        notes: str = "",
        expected_page: PageRecord | None = None,
        expected_verification_id: int | None = None,
        override_evidence_refs: tuple[str, ...] = (),
        override_risk_score: float | None = None,
        override_risk_reasons: tuple[str, ...] = (),
        override_actor: str = "human",
    ) -> dict[str, Any]:
        """Atomically validate and record spot-check feedback (and optional human override).

        Enforces in a single ``BEGIN IMMEDIATE`` transaction:
        - ``decision_id`` exists in ``project_id`` and belongs to an MCP Agent decision
        - ``decision_id`` has not been rolled back and matches the page's latest verification
        - Duplicate submissions for the same ``(project_id, decision_id)`` are handled
          idempotently by returning the existing active feedback without inserting a second row
        - ``human_verdict == 'corrected'`` rejects empty or unchanged text and writes the
          human override decision + calibration feedback atomically in one transaction.
        """

        if human_verdict not in ("confirmed", "corrected", "unresolvable"):
            raise ValueError("human_verdict must be 'confirmed', 'corrected', or 'unresolvable'")

        with self._connection() as connection:
            self._ensure_calibration_tables(connection)
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            connection.execute("BEGIN IMMEDIATE")

            dec_row = connection.execute(
                """
                SELECT d.id, d.page_id, p.page_index, d.pair_index, d.selected_text,
                       d.actor, d.evidence_refs_json, d.risk_reasons_json
                FROM decisions d
                JOIN pages p ON p.id = d.page_id
                WHERE d.id = ? AND p.project_id = ?
                """,
                (decision_id, project_id),
            ).fetchone()
            if dec_row is None:
                raise ValueError(f"decision_id {decision_id} not found in project {project_id}")

            refs = tuple(str(r) for r in json.loads(str(dec_row["evidence_refs_json"] or "[]")))
            risk_reasons = tuple(
                str(r) for r in json.loads(str(dec_row["risk_reasons_json"] or "[]"))
            )
            agent_name = next(
                (r[len("mcp_agent:") :].strip() for r in refs if r.startswith("mcp_agent:")),
                "",
            )
            if str(dec_row["actor"]) != "vlm" or not agent_name:
                raise ValueError(
                    f"decision_id {decision_id} is not an MCP Agent decision and cannot receive "
                    "spot-check calibration feedback"
                )

            rolled_back = connection.execute(
                "SELECT 1 FROM decision_rollbacks WHERE project_id = ? AND decision_id = ? LIMIT 1",
                (project_id, decision_id),
            ).fetchone()
            if rolled_back is not None:
                raise ValueError(f"decision_id {decision_id} has already been rolled back")

            page_id = int(dec_row["page_id"])
            page_index = int(dec_row["page_index"])
            pair_index = int(dec_row["pair_index"])
            selected_text = str(dec_row["selected_text"])

            latest_ver_row = connection.execute(
                "SELECT MAX(id) FROM verification_runs WHERE page_id = ?", (page_id,)
            ).fetchone()
            latest_ver_id = None if latest_ver_row is None else latest_ver_row[0]
            dec_ver_ref = next(
                (r[len("verification_run:") :] for r in refs if r.startswith("verification_run:")),
                None,
            )
            if dec_ver_ref is not None and latest_ver_id is not None:
                try:
                    if int(dec_ver_ref) != int(latest_ver_id):
                        raise ValueError(
                            "verification changed; target decision belongs to a stale verification run"
                        )
                except ValueError as exc:
                    if "stale verification" in str(exc):
                        raise

            active_filter = "AND is_active = 1" if version >= 23 else ""
            existing = connection.execute(
                f"""
                SELECT * FROM agent_calibration_feedback
                WHERE project_id = ? AND decision_id = ? {active_filter}
                ORDER BY id DESC LIMIT 1
                """,
                (project_id, decision_id),
            ).fetchone()
            if existing is not None:
                return {
                    "feedback_id": int(existing["id"]),
                    "decision_id": decision_id,
                    "human_verdict": str(existing["human_verdict"]),
                    "corrected_text": existing["corrected_text"],
                    "notes": str(existing["notes"] or ""),
                    "override_decision_id": None,
                    "conflict_kind": str(existing["conflict_kind"] or "default"),
                    "duplicate": True,
                    "already_recorded": True,
                }

            model_name = next(
                (r[len("mcp_model:") :].strip() for r in refs if r.startswith("mcp_model:")),
                "",
            )
            conflict_kind = next(
                (r[len("mcp_conflict:") :].strip() for r in refs if r.startswith("mcp_conflict:")),
                risk_reasons[0] if risk_reasons else "default",
            )
            tier = next(
                (r[len("mcp_tier:") :].strip() for r in refs if r.startswith("mcp_tier:")),
                "",
            )
            conf_str = next(
                (r[len("mcp_conf:") :].strip() for r in refs if r.startswith("mcp_conf:")),
                None,
            )
            reported_conf = float(conf_str) if conf_str else None

            clean_corrected: str | None = None
            override_decision_id: int | None = None
            if human_verdict == "corrected":
                if corrected_text is None or not corrected_text.strip():
                    raise ValueError("corrected_text is required when human_verdict='corrected'")
                clean_corrected = corrected_text.strip()
                if clean_corrected == selected_text.strip():
                    raise ValueError(
                        "corrected_text must differ from the AI decision's selected_text"
                    )
                if expected_page is not None:
                    self._require_current_page(connection, project_id, expected_page)
                    if expected_page.page_index != page_index:
                        raise ValueError("page record does not match decision page index")
                if expected_verification_id is not None:
                    if latest_ver_id != expected_verification_id:
                        raise ValueError(
                            "verification changed; reload the latest page verification"
                        )
                    ver_refs = [
                        r for r in override_evidence_refs if r.startswith("verification_run:")
                    ]
                    if ver_refs != [f"verification_run:{expected_verification_id}"]:
                        raise ValueError(
                            "verification citation does not match the expected verification"
                        )
                override_cursor = connection.execute(
                    """
                    INSERT INTO decisions(
                        page_id, pair_index, selected_text, actor, evidence_refs_json,
                        risk_score, risk_reasons_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        page_id,
                        pair_index,
                        clean_corrected,
                        override_actor,
                        json.dumps(list(override_evidence_refs), ensure_ascii=False),
                        override_risk_score,
                        json.dumps(list(override_risk_reasons), ensure_ascii=False),
                    ),
                )
                override_decision_id = self._last_id(override_cursor)

            fb_cursor = connection.execute(
                """
                INSERT INTO agent_calibration_feedback(
                    project_id, decision_id, conflict_kind, agent_name, model_name,
                    reported_tier, reported_confidence, human_verdict,
                    corrected_text, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    decision_id,
                    conflict_kind,
                    agent_name,
                    model_name,
                    tier,
                    reported_conf,
                    human_verdict,
                    clean_corrected,
                    notes,
                ),
            )
            feedback_id = self._last_id(fb_cursor)
            return {
                "feedback_id": feedback_id,
                "decision_id": decision_id,
                "human_verdict": human_verdict,
                "corrected_text": clean_corrected,
                "notes": notes,
                "override_decision_id": override_decision_id,
                "conflict_kind": conflict_kind,
                "duplicate": False,
                "already_recorded": False,
            }

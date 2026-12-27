"""Human decision log, page confirmations, and inline figure confirmations."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Collection

from ._base import _SQLiteStoreBase
from .models import (
    DecisionAlreadyExists,
    DecisionRecord,
    FigureConfirmation,
    PageConfirmation,
    PageRecord,
)


class _DecisionRepositoryMixin(_SQLiteStoreBase):
    def record_page_confirmation(
        self,
        *,
        project_id: int,
        page_index: int,
        kind: str,
        actor: str,
        reason: str,
        ink_ratio: float | None = None,
        expected_page: PageRecord | None = None,
        expected_verification_id: int | None = None,
    ) -> int:
        """Record that a page has no text, and on what authority.

        Append-only: a second confirmation of the same page adds a row instead of
        rewriting the first, so the history of "somebody said this was blank" stays
        intact even if a later reader disagrees.
        """

        guarded = expected_page is not None or expected_verification_id is not None
        if guarded and (expected_page is None or expected_verification_id is None):
            raise ValueError("guarded confirmation requires page and verification evidence")
        with self._connection() as connection:
            if guarded:
                connection.execute("BEGIN IMMEDIATE")
            page_id = self._page_id(connection, project_id, page_index)
            if expected_page is not None:
                self._require_current_page(connection, project_id, expected_page)
                evidence = expected_page.asset_evidence()
                if expected_page.id != page_id or evidence is None:
                    raise ValueError("page has no matching recorded raster evidence")
                current = connection.execute(
                    "SELECT MAX(id) FROM verification_runs WHERE page_id=?", (page_id,)
                ).fetchone()[0]
                if current != expected_verification_id:
                    raise ValueError("verification changed; reload the original page")
                text = connection.execute(
                    "SELECT 1 FROM alignments WHERE verification_run_id=? LIMIT 1", (current,)
                ).fetchone()
                raw_text = connection.execute(
                    """
                    SELECT 1 FROM verification_runs v JOIN ocr_lines l
                       ON l.run_id IN (v.primary_run_id, v.secondary_run_id)
                    WHERE v.id=? LIMIT 1
                    """,
                    (current,),
                ).fetchone()
                if text is not None or raw_text is not None:
                    raise ValueError(
                        "verification contains OCR lines or alignments; do not mark this page textless"
                    )
                duplicate = connection.execute(
                    """
                    SELECT c.id, e.verification_id FROM page_confirmations c
                    LEFT JOIN page_confirmation_evidence e ON e.confirmation_id=c.id
                    WHERE c.page_id=? ORDER BY c.id DESC LIMIT 1
                    """,
                    (page_id,),
                ).fetchone()
                if duplicate is not None and duplicate["verification_id"] in (None, current):
                    raise ValueError(
                        "this page already has a confirmation; reload the original page"
                    )
            cursor = connection.execute(
                """
                INSERT INTO page_confirmations(page_id, kind, actor, reason, ink_ratio)
                VALUES (?, ?, ?, ?, ?)
                """,
                (page_id, kind, actor, reason, ink_ratio),
            )
            confirmation_id = self._last_id(cursor)
            if expected_page is not None:
                connection.execute(
                    "INSERT INTO page_confirmation_evidence VALUES (?, ?, ?)",
                    (confirmation_id, expected_verification_id, expected_page.page_asset_sha256),
                )
            return confirmation_id

    def list_page_confirmations(
        self, project_id: int, page_index: int
    ) -> tuple[PageConfirmation, ...]:
        with self._connection() as connection:
            page_id = self._page_id(connection, project_id, page_index)
            columns, join = self._confirmation_evidence_sql(connection, "c")
            rows = connection.execute(
                f"""
                SELECT c.id, c.kind, c.actor, c.reason, c.ink_ratio, c.created_at, {columns}
                FROM page_confirmations c {join}
                WHERE c.page_id = ?
                ORDER BY c.id
                """,
                (page_id,),
            ).fetchall()
            return tuple(
                PageConfirmation(
                    id=int(row["id"]),
                    page_index=page_index,
                    kind=str(row["kind"]),
                    actor=str(row["actor"]),
                    reason=str(row["reason"]),
                    ink_ratio=(None if row["ink_ratio"] is None else float(row["ink_ratio"])),
                    created_at=str(row["created_at"]),
                    verification_id=row["verification_id"],
                    raster_sha256=row["raster_sha256"],
                )
                for row in rows
            )

    def record_figure_confirmation(
        self,
        *,
        project_id: int,
        page_index: int,
        verification_id: int,
        run_id: int,
        block_index: int,
        box: tuple[float, float, float, float],
        source_sha256: str,
        crop_png: bytes,
        anchor_pair_index: int,
        caption: str,
        reason: str,
        expected_page: PageRecord | None = None,
    ) -> int:
        """Persist one human-approved inline illustration under a write lock.

        The caller has already inspected the crop against the original page. This
        method re-checks that the verification is still current, that the OCR run
        and block still belong to it, and that the anchor is a real aligned pair
        before committing. A stale preview can never become exportable evidence.
        """
        if not crop_png or len(crop_png) > 33_554_432:
            raise ValueError("figure confirmation crop must be 1–32 MiB")
        crop_digest = hashlib.sha256(crop_png).hexdigest()
        if source_sha256 != (expected_page.page_asset_sha256 if expected_page else None):
            raise ValueError("figure confirmation source digest does not match the page")
        caption, reason = caption.strip(), reason.strip()
        if not reason or len(reason) > 1000 or len(caption) > 1000:
            raise ValueError("figure confirmation caption/reason length is invalid")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            page_id = self._page_id(connection, project_id, page_index)
            if expected_page is not None:
                self._require_current_page(connection, project_id, expected_page)
                if expected_page.id != page_id:
                    raise ValueError("page changed; reload before confirming the figure")
            current = connection.execute(
                "SELECT MAX(id) FROM verification_runs WHERE page_id=?", (page_id,)
            ).fetchone()[0]
            if current != verification_id:
                raise ValueError("verification changed; reload the original page")
            run = connection.execute(
                """
                SELECT v.primary_run_id, v.secondary_run_id
                FROM verification_runs v WHERE v.id=?
                """,
                (verification_id,),
            ).fetchone()
            if run is None or run_id not in (run["primary_run_id"], run["secondary_run_id"]):
                raise ValueError("run is not part of the page's latest verification")
            block = connection.execute(
                "SELECT block_type FROM ocr_blocks WHERE run_id=? AND block_index=?",
                (run_id, block_index),
            ).fetchone()
            if block is None or block["block_type"] not in ("figure", "table"):
                raise ValueError("only figure/table observations can be confirmed")
            frame = connection.execute(
                "SELECT kind, sha256, width, height FROM ocr_input_frames WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if frame is None or frame["kind"] != "original" or frame["sha256"] != source_sha256:
                raise ValueError("OCR frame is not the confirmed original page")
            pairs = connection.execute(
                "SELECT COUNT(*) FROM alignments WHERE verification_run_id=?",
                (verification_id,),
            ).fetchone()[0]
            if anchor_pair_index > int(pairs):
                raise ValueError("reading anchor is past the page's aligned pairs")
            cursor = connection.execute(
                """
                INSERT INTO figure_confirmations(
                    page_id, verification_id, run_id, block_index,
                    box_x, box_y, box_width, box_height,
                    source_sha256, crop_sha256, crop_png,
                    anchor_pair_index, caption, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    page_id,
                    verification_id,
                    run_id,
                    block_index,
                    *box,
                    source_sha256,
                    crop_digest,
                    crop_png,
                    anchor_pair_index,
                    caption,
                    reason,
                ),
            )
            return self._last_id(cursor)

    def list_figure_confirmations(
        self, project_id: int, page_index: int | None = None
    ) -> tuple[FigureConfirmation, ...]:
        """List recorded inline-figure confirmations, oldest first."""
        with self._connection() as connection:
            self._require_project(connection, project_id)
            where = "pages.project_id = ?"
            params: tuple[object, ...] = (project_id,)
            if page_index is not None:
                where += " AND pages.page_index = ?"
                params = (*params, page_index)
            rows = connection.execute(
                f"""
                SELECT fc.*, pages.page_index
                FROM figure_confirmations fc
                JOIN pages ON pages.id = fc.page_id
                WHERE {where}
                ORDER BY fc.id
                """,
                params,
            ).fetchall()
            return tuple(
                FigureConfirmation(
                    id=int(row["id"]),
                    page_index=int(row["page_index"]),
                    verification_id=int(row["verification_id"]),
                    run_id=int(row["run_id"]),
                    block_index=int(row["block_index"]),
                    box_x=float(row["box_x"]),
                    box_y=float(row["box_y"]),
                    box_width=float(row["box_width"]),
                    box_height=float(row["box_height"]),
                    source_sha256=str(row["source_sha256"]),
                    crop_sha256=str(row["crop_sha256"]),
                    crop_png=bytes(row["crop_png"]),
                    anchor_pair_index=int(row["anchor_pair_index"]),
                    caption=str(row["caption"]),
                    reason=str(row["reason"]),
                    created_at=str(row["created_at"]),
                )
                for row in rows
            )

    @staticmethod
    def _confirmation_evidence_sql(connection: sqlite3.Connection, alias: str) -> tuple[str, str]:
        if connection.execute("PRAGMA user_version").fetchone()[0] < 16:
            return "NULL AS verification_id, NULL AS raster_sha256", ""
        return (
            "e.verification_id, e.raster_sha256",
            f"LEFT JOIN page_confirmation_evidence e ON e.confirmation_id={alias}.id",
        )

    def latest_page_confirmations(self, project_id: int) -> dict[int, PageConfirmation]:
        """Newest confirmation per confirmed page of a project."""

        with self._connection() as connection:
            self._require_project(connection, project_id)
            columns, join = self._confirmation_evidence_sql(connection, "confirmations")
            rows = connection.execute(
                f"""
                SELECT pages.page_index, confirmations.id, confirmations.kind,
                       confirmations.actor, confirmations.reason,
                       confirmations.ink_ratio, confirmations.created_at, {columns}
                FROM page_confirmations AS confirmations {join}
                JOIN pages ON pages.id = confirmations.page_id
                WHERE pages.project_id = ?
                ORDER BY confirmations.id
                """,
                (project_id,),
            ).fetchall()
            latest: dict[int, PageConfirmation] = {}
            for row in rows:
                page_index = int(row["page_index"])
                latest[page_index] = PageConfirmation(
                    id=int(row["id"]),
                    page_index=page_index,
                    kind=str(row["kind"]),
                    actor=str(row["actor"]),
                    reason=str(row["reason"]),
                    ink_ratio=(None if row["ink_ratio"] is None else float(row["ink_ratio"])),
                    created_at=str(row["created_at"]),
                    verification_id=row["verification_id"],
                    raster_sha256=row["raster_sha256"],
                )
            return latest

    def append_decision(
        self,
        *,
        project_id: int,
        page_index: int,
        pair_index: int,
        selected_text: str,
        actor: str,
        evidence_refs: tuple[str, ...],
        risk_score: float | None = None,
        risk_reasons: tuple[str, ...] = (),
        expected_page: PageRecord | None = None,
        expected_verification_id: int | None = None,
        require_undecided: bool = False,
        require_current_reading: bool = False,
    ) -> int:
        """Append an accepted decision, with the risk it was accepted under.

        ``risk_score`` is stored on the row rather than recomputed at read time: an
        audit must see what the decision was made on, not what today's heuristics
        would say about the same evidence. ``require_undecided`` atomically refuses
        to append if any decision already exists for this page and pair; explicit
        human corrections can omit it to preserve the append-only revision history.
        """

        if require_current_reading and expected_verification_id is None:
            raise ValueError("a guarded reading requires an expected verification")
        if risk_score is not None and not 0.0 <= risk_score <= 1.0:
            raise ValueError("risk score must be between 0 and 1")
        with self._connection() as connection:
            if (
                expected_page is not None
                or expected_verification_id is not None
                or require_undecided
            ):
                connection.execute("BEGIN IMMEDIATE")
            if expected_page is not None:
                self._require_current_page(connection, project_id, expected_page)
                if expected_page.page_index != page_index:
                    raise ValueError("page record does not match decision page index")
            page_id = self._page_id(connection, project_id, page_index)
            if expected_verification_id is not None:
                verification = connection.execute(
                    """SELECT v.page_id FROM verification_runs v
                       JOIN alignments a ON a.verification_run_id=v.id
                       WHERE v.id=? AND a.pair_index=?""",
                    (expected_verification_id, pair_index),
                ).fetchone()
                if verification is None or verification["page_id"] != page_id:
                    raise ValueError("verification does not match decision page or pair")
                latest = connection.execute(
                    "SELECT MAX(id) FROM verification_runs WHERE page_id = ?", (page_id,)
                ).fetchone()[0]
                if latest != expected_verification_id:
                    raise ValueError("verification changed; reload the latest page verification")
                refs = [ref for ref in evidence_refs if ref.startswith("verification_run:")]
                if refs != [f"verification_run:{expected_verification_id}"]:
                    raise ValueError(
                        "verification citation does not match the expected verification"
                    )
            if require_current_reading:
                latest_reading = connection.execute(
                    """
                    SELECT MAX(r.id) FROM vlm_reviews r
                    JOIN review_candidates c ON c.id = r.review_candidate_id
                    JOIN alignments a ON a.id = c.alignment_id
                    WHERE a.verification_run_id = ? AND a.pair_index = ?
                    """,
                    (expected_verification_id, pair_index),
                ).fetchone()[0]
                required_refs = [] if latest_reading is None else [f"vlm_review:{latest_reading}"]
                if [ref for ref in evidence_refs if ref.startswith("vlm_review:")] != required_refs:
                    raise ValueError("VLM evidence changed; reload the review queue")
            if require_undecided:
                not_rolled_back = self._active_decision_filter_sql(connection, "decisions")
                if (
                    connection.execute(
                        f"SELECT 1 FROM decisions WHERE page_id = ? AND pair_index = ? "
                        f"{not_rolled_back} LIMIT 1",
                        (page_id, pair_index),
                    ).fetchone()
                    is not None
                ):
                    raise DecisionAlreadyExists("a decision already exists for this page and pair")
            cursor = connection.execute(
                """
                INSERT INTO decisions(
                    page_id, pair_index, selected_text, actor, evidence_refs_json,
                    risk_score, risk_reasons_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    page_id,
                    pair_index,
                    selected_text,
                    actor,
                    json.dumps(evidence_refs, ensure_ascii=False),
                    risk_score,
                    json.dumps(list(risk_reasons), ensure_ascii=False),
                ),
            )
            decision_id = self._last_id(cursor)
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) >= 24:
                connection.execute(
                    """
                    UPDATE agent_escalations
                    SET is_active = 0,
                        resolved_by_decision_id = ?,
                        resolved_at = CURRENT_TIMESTAMP
                    WHERE project_id = ? AND page_index = ? AND pair_index = ? AND is_active = 1
                    """,
                    (decision_id, project_id, page_index, pair_index),
                )
            return decision_id

    def list_decisions(
        self, project_id: int, page_index: int, pair_index: int
    ) -> tuple[DecisionRecord, ...]:
        with self._connection() as connection:
            page_id = self._page_id(connection, project_id, page_index)
            rows = connection.execute(
                """
                SELECT id, selected_text, actor, evidence_refs_json, created_at,
                       risk_score, risk_reasons_json
                FROM decisions
                WHERE page_id = ? AND pair_index = ?
                ORDER BY id
                """,
                (page_id, pair_index),
            ).fetchall()
            return tuple(
                DecisionRecord(
                    id=int(row["id"]),
                    project_id=project_id,
                    page_index=page_index,
                    pair_index=pair_index,
                    selected_text=str(row["selected_text"]),
                    actor=str(row["actor"]),
                    evidence_refs=self._json_strings(row["evidence_refs_json"]),
                    created_at=str(row["created_at"]),
                    risk_score=(None if row["risk_score"] is None else float(row["risk_score"])),
                    risk_reasons=self._json_strings(row["risk_reasons_json"]),
                )
                for row in rows
            )

    @staticmethod
    def _active_decision_filter_sql(connection: sqlite3.Connection, alias: str) -> str:
        """Exclude append-only rolled-back decisions when schema v22+ is present."""

        if int(connection.execute("PRAGMA user_version").fetchone()[0]) < 22:
            return ""
        return (
            f"AND NOT EXISTS ("
            f"SELECT 1 FROM decision_rollbacks rb WHERE rb.decision_id = {alias}.id"
            f")"
        )

    def latest_decision(
        self, project_id: int, page_index: int, pair_index: int
    ) -> DecisionRecord | None:
        """Return the newest accepted decision for a page pair, if any."""

        with self._connection() as connection:
            page_id = self._page_id(connection, project_id, page_index)
            not_rolled_back = self._active_decision_filter_sql(connection, "decisions")
            row = connection.execute(
                f"""
                SELECT id, selected_text, actor, evidence_refs_json, created_at,
                       risk_score, risk_reasons_json
                FROM decisions
                WHERE page_id = ? AND pair_index = ? {not_rolled_back}
                ORDER BY id DESC
                LIMIT 1
                """,
                (page_id, pair_index),
            ).fetchone()
            if row is None:
                return None
            return DecisionRecord(
                id=int(row["id"]),
                project_id=project_id,
                page_index=page_index,
                pair_index=pair_index,
                selected_text=str(row["selected_text"]),
                actor=str(row["actor"]),
                evidence_refs=self._json_strings(row["evidence_refs_json"]),
                created_at=str(row["created_at"]),
                risk_score=(None if row["risk_score"] is None else float(row["risk_score"])),
                risk_reasons=self._json_strings(row["risk_reasons_json"]),
            )

    def latest_decision_for_verification(
        self, project_id: int, page_index: int, pair_index: int, *, verification_id: int
    ) -> DecisionRecord | None:
        """Newest decision for a page pair, but only if safely bound to one run.

        Fail closed (#150): the run and the decision are examined in the same
        read snapshot. Raises when ``verification_id`` is not the page's latest
        run, or when the newest decision cannot be attributed to it (no
        alignment row for the pair in this run, malformed or conflicting
        citations). A legacy decision with no citation is returned only when the
        page has exactly one verification run, where pair semantics cannot have
        changed; in a multi-run page it is ambiguous and rejected. Raw history
        stays readable through :meth:`list_decisions` and is never rewritten.
        """

        with self._connection() as connection:
            connection.execute("BEGIN")
            self._require_project(connection, project_id)
            page_id = self._page_id(connection, project_id, page_index)
            run = connection.execute(
                "SELECT page_id FROM verification_runs WHERE id = ?", (verification_id,)
            ).fetchone()
            if run is None or int(run["page_id"]) != page_id:
                raise ValueError(
                    f"verification {verification_id} does not belong to "
                    f"project {project_id} page {page_index}"
                )
            latest = connection.execute(
                "SELECT MAX(id) FROM verification_runs WHERE page_id = ?", (page_id,)
            ).fetchone()[0]
            if latest != verification_id:
                raise ValueError("verification changed; reload the latest page verification")
            run_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM verification_runs WHERE page_id = ?", (page_id,)
                ).fetchone()[0]
            )
            not_rolled_back = self._active_decision_filter_sql(connection, "decisions")
            row = connection.execute(
                f"""
                SELECT id, selected_text, actor, evidence_refs_json, created_at,
                       risk_score, risk_reasons_json
                FROM decisions
                WHERE page_id = ? AND pair_index = ? {not_rolled_back}
                ORDER BY id DESC LIMIT 1
                """,
                (page_id, pair_index),
            ).fetchone()
            if row is None:
                return None
            alignment = connection.execute(
                "SELECT 1 FROM alignments WHERE verification_run_id = ? AND pair_index = ?",
                (verification_id, pair_index),
            ).fetchone()
            try:
                decoded = json.loads(str(row["evidence_refs_json"]))
                if not isinstance(decoded, list):
                    raise TypeError("stored JSON list is invalid")
                refs = [str(ref) for ref in decoded if str(ref).startswith("verification_run:")]
            except (ValueError, TypeError):
                refs = None
            bound = refs is not None and refs == [f"verification_run:{verification_id}"]
            legacy_single_run = refs == [] and run_count == 1
            if alignment is None or not (bound or legacy_single_run):
                raise ValueError(
                    f"ambiguous verification batch for decision on project {project_id}, "
                    f"page {page_index}, pair {pair_index}; "
                    "preserve the history and create a new project for reprocessing"
                )
            return DecisionRecord(
                id=int(row["id"]),
                project_id=project_id,
                page_index=page_index,
                pair_index=pair_index,
                selected_text=str(row["selected_text"]),
                actor=str(row["actor"]),
                evidence_refs=self._json_strings(row["evidence_refs_json"]),
                created_at=str(row["created_at"]),
                risk_score=(None if row["risk_score"] is None else float(row["risk_score"])),
                risk_reasons=self._json_strings(row["risk_reasons_json"]),
            )

    def latest_decisions_for_verification(
        self,
        project_id: int,
        page_index: int,
        *,
        verification_id: int,
        pair_indexes: Collection[int] | None = None,
    ) -> dict[int, DecisionRecord]:
        """Newest decisions for a page in one snapshot, preserving fail-closed checks.

        Mirrors :meth:`latest_decision_for_verification` without opening one
        connection per aligned pair. When ``pair_indexes`` is supplied, only
        decisions for those pair indexes are validated and returned so callers
        that intentionally skip excluded pairs (such as page furniture) keep
        identical validation scope.
        """

        allowed_pairs = None if pair_indexes is None else frozenset(pair_indexes)
        with self._connection() as connection:
            connection.execute("BEGIN")
            self._require_project(connection, project_id)
            page_id = self._page_id(connection, project_id, page_index)
            run = connection.execute(
                "SELECT page_id FROM verification_runs WHERE id = ?", (verification_id,)
            ).fetchone()
            if run is None or int(run["page_id"]) != page_id:
                raise ValueError(
                    f"verification {verification_id} does not belong to "
                    f"project {project_id} page {page_index}"
                )
            latest = connection.execute(
                "SELECT MAX(id) FROM verification_runs WHERE page_id = ?", (page_id,)
            ).fetchone()[0]
            if latest != verification_id:
                raise ValueError("verification changed; reload the latest page verification")
            run_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM verification_runs WHERE page_id = ?", (page_id,)
                ).fetchone()[0]
            )
            valid_pairs = {
                int(item["pair_index"])
                for item in connection.execute(
                    "SELECT pair_index FROM alignments WHERE verification_run_id = ?",
                    (verification_id,),
                ).fetchall()
            }
            not_rolled_back = self._active_decision_filter_sql(connection, "d_inner")
            rows = connection.execute(
                f"""
                SELECT d.id, d.pair_index, d.selected_text, d.actor, d.evidence_refs_json,
                       d.created_at, d.risk_score, d.risk_reasons_json
                FROM decisions d
                JOIN (
                    SELECT d_inner.pair_index, MAX(d_inner.id) AS max_id
                    FROM decisions d_inner
                    WHERE d_inner.page_id = ? {not_rolled_back}
                    GROUP BY d_inner.pair_index
                ) latest ON d.id = latest.max_id
                ORDER BY d.pair_index
                """,
                (page_id,),
            ).fetchall()
            decisions: dict[int, DecisionRecord] = {}
            expected_ref = f"verification_run:{verification_id}"
            for row in rows:
                pair_index = int(row["pair_index"])
                if allowed_pairs is not None and pair_index not in allowed_pairs:
                    continue
                try:
                    decoded = json.loads(str(row["evidence_refs_json"]))
                    if not isinstance(decoded, list):
                        raise TypeError("stored JSON list is invalid")
                    refs = [str(ref) for ref in decoded if str(ref).startswith("verification_run:")]
                except (ValueError, TypeError):
                    refs = None
                bound = refs is not None and refs == [expected_ref]
                legacy_single_run = refs == [] and run_count == 1
                if pair_index not in valid_pairs or not (bound or legacy_single_run):
                    raise ValueError(
                        f"ambiguous verification batch for decision on project {project_id}, "
                        f"page {page_index}, pair {pair_index}; "
                        "preserve the history and create a new project for reprocessing"
                    )
                decisions[pair_index] = DecisionRecord(
                    id=int(row["id"]),
                    project_id=project_id,
                    page_index=page_index,
                    pair_index=pair_index,
                    selected_text=str(row["selected_text"]),
                    actor=str(row["actor"]),
                    evidence_refs=self._json_strings(row["evidence_refs_json"]),
                    created_at=str(row["created_at"]),
                    risk_score=(None if row["risk_score"] is None else float(row["risk_score"])),
                    risk_reasons=self._json_strings(row["risk_reasons_json"]),
                )
            return decisions

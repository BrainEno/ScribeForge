"""Alignment verification, risk persistence, and VLM review evidence storage."""

from __future__ import annotations

import json
import sqlite3
from typing import cast

from scribeforge.domain.alignment import (
    AlignmentAlternative,
    AlignmentAmbiguity,
    AlignmentConflict,
    AlignmentStatus,
    AmbiguityReason,
    ConflictKind,
    LineAlignment,
    PageAlignment,
)
from scribeforge.domain.ocr import BoundingBox, PageDirection
from scribeforge.domain.risk import PairRisk, ReviewCandidate, RiskReason
from scribeforge.domain.vlm import VLMReading

from ._base import _SQLiteStoreBase
from .models import (
    CropInputEvidence,
    PageRecord,
    VerificationRecord,
    VLMReviewRecord,
    _page_record,
)


class _VerificationRepositoryMixin(_SQLiteStoreBase):
    @staticmethod
    def _validate_verification(
        connection: sqlite3.Connection,
        primary: sqlite3.Row,
        secondary: sqlite3.Row,
        alignment: PageAlignment,
        risks: tuple[PairRisk, ...],
        candidates: tuple[ReviewCandidate, ...],
    ) -> None:
        if primary["page_id"] != secondary["page_id"]:
            raise ValueError("verification engine runs must describe the same page")
        if int(primary["page_index"]) != alignment.page_index:
            raise ValueError("alignment must describe the same page as OCR evidence")
        if str(primary["engine"]) != alignment.primary_engine:
            raise ValueError("primary engine identity does not match alignment")
        if str(secondary["engine"]) != alignment.secondary_engine:
            raise ValueError("secondary engine identity does not match alignment")
        if len(risks) != len(alignment.pairs):
            raise ValueError("risk assessments must match alignment pairs")
        if any(risk.pair_index != index for index, risk in enumerate(risks)):
            raise ValueError("risk pair indexes must match alignment order")
        for candidate in candidates:
            if candidate.page_index != alignment.page_index:
                raise ValueError("review candidate page does not match alignment")
            if not 0 <= candidate.pair_index < len(alignment.pairs):
                raise ValueError("review candidate pair index is out of range")
        line_counts = {
            side: int(
                connection.execute(
                    "SELECT COUNT(*) FROM ocr_lines WHERE run_id = ?",
                    (int(run["id"]),),
                ).fetchone()[0]
            )
            for side, run in (("primary", primary), ("secondary", secondary))
        }
        used: dict[str, set[int]] = {"primary": set(), "secondary": set()}
        for pair in alignment.pairs:
            for side, indexes in (
                ("primary", pair.primary_line_indexes),
                ("secondary", pair.secondary_line_indexes),
            ):
                if any(index >= line_counts[side] for index in indexes):
                    raise ValueError(f"{side} alignment line index is outside its OCR run")
                if used[side] & set(indexes):
                    raise ValueError(f"{side} OCR line occurs in more than one alignment pair")
                used[side].update(indexes)
            if pair.ambiguity is not None:
                for alternative in pair.ambiguity.alternatives:
                    if not set(alternative.primary_line_indexes) <= set(
                        pair.primary_line_indexes
                    ) or not set(alternative.secondary_line_indexes) <= set(
                        pair.secondary_line_indexes
                    ):
                        raise ValueError("ambiguity alternative escapes its alignment region")

    def record_verification(
        self,
        primary_run_id: int,
        secondary_run_id: int,
        alignment: PageAlignment,
        risks: tuple[PairRisk, ...],
        candidates: tuple[ReviewCandidate, ...],
    ) -> int:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            primary = self._engine_evidence(connection, primary_run_id)
            secondary = self._engine_evidence(connection, secondary_run_id)
            self._validate_verification(
                connection, primary, secondary, alignment, risks, candidates
            )
            if (
                connection.execute(
                    "SELECT 1 FROM decisions WHERE page_id = ? LIMIT 1", (primary["page_id"],)
                ).fetchone()
                is not None
            ):
                raise ValueError(
                    "verification cannot be replaced after decisions exist; create a new project"
                )
            cursor = connection.execute(
                """
                INSERT INTO verification_runs(
                    page_id, primary_run_id, secondary_run_id, direction
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    int(primary["page_id"]),
                    primary_run_id,
                    secondary_run_id,
                    alignment.direction.value,
                ),
            )
            verification_id = self._last_id(cursor)
            alignment_ids: list[int] = []
            for pair_index, pair in enumerate(alignment.pairs):
                pair_cursor = connection.execute(
                    """
                    INSERT INTO alignments(
                        verification_run_id, pair_index, primary_line_index,
                        secondary_line_index, text_similarity, vertical_distance
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        verification_id,
                        pair_index,
                        pair.primary_line_index,
                        pair.secondary_line_index,
                        pair.text_similarity,
                        pair.cross_axis_distance,
                    ),
                )
                alignment_id = self._last_id(pair_cursor)
                alignment_ids.append(alignment_id)
                for side, indexes in (
                    ("primary", pair.primary_line_indexes),
                    ("secondary", pair.secondary_line_indexes),
                ):
                    for member_index, line_index in enumerate(indexes):
                        connection.execute(
                            """
                            INSERT INTO alignment_line_members(
                                alignment_id, side, member_index, line_index
                            ) VALUES (?, ?, ?, ?)
                            """,
                            (alignment_id, side, member_index, line_index),
                        )
                if pair.ambiguity is not None:
                    connection.execute(
                        """
                        INSERT INTO alignment_ambiguities(
                            alignment_id, reason, score_margin
                        ) VALUES (?, ?, ?)
                        """,
                        (
                            alignment_id,
                            pair.ambiguity.reason.value,
                            pair.ambiguity.score_margin,
                        ),
                    )
                    for alternative_index, alternative in enumerate(pair.ambiguity.alternatives):
                        alternative_cursor = connection.execute(
                            """
                            INSERT INTO alignment_alternatives(
                                alignment_id, alternative_index, score,
                                text_similarity, cross_axis_distance
                            ) VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                alignment_id,
                                alternative_index,
                                alternative.score,
                                alternative.text_similarity,
                                alternative.cross_axis_distance,
                            ),
                        )
                        alternative_id = self._last_id(alternative_cursor)
                        for side, indexes in (
                            ("primary", alternative.primary_line_indexes),
                            ("secondary", alternative.secondary_line_indexes),
                        ):
                            for member_index, line_index in enumerate(indexes):
                                connection.execute(
                                    """
                                    INSERT INTO alignment_alternative_members(
                                        alternative_id, side, member_index, line_index
                                    ) VALUES (?, ?, ?, ?)
                                    """,
                                    (alternative_id, side, member_index, line_index),
                                )
                for conflict_index, conflict in enumerate(pair.conflicts):
                    connection.execute(
                        """
                        INSERT INTO alignment_conflicts(
                            alignment_id, conflict_index, kind, primary_text,
                            secondary_text, primary_start, primary_end,
                            secondary_start, secondary_end
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            alignment_id,
                            conflict_index,
                            conflict.kind.value,
                            conflict.primary_text,
                            conflict.secondary_text,
                            conflict.primary_start,
                            conflict.primary_end,
                            conflict.secondary_start,
                            conflict.secondary_end,
                        ),
                    )
                risk = risks[pair_index]
                connection.execute(
                    """
                    INSERT INTO risks(
                        alignment_id, score, reasons_json, min_confidence, content_score
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        alignment_id,
                        risk.score,
                        json.dumps([reason.value for reason in risk.reasons]),
                        risk.min_confidence,
                        risk.content_score,
                    ),
                )

            for candidate in candidates:
                connection.execute(
                    """
                    INSERT INTO review_candidates(
                        alignment_id, score, reasons_json, crop_x, crop_y,
                        crop_width, crop_height
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        alignment_ids[candidate.pair_index],
                        candidate.score,
                        json.dumps([reason.value for reason in candidate.reasons]),
                        candidate.crop.x,
                        candidate.crop.y,
                        candidate.crop.width,
                        candidate.crop.height,
                    ),
                )
            return verification_id

    @staticmethod
    def _stored_line_members(
        connection: sqlite3.Connection,
        alignment_id: int,
        scalar_index: int | None,
        side: str,
    ) -> tuple[int, ...]:
        rows = connection.execute(
            """
            SELECT line_index FROM alignment_line_members
            WHERE alignment_id = ? AND side = ?
            ORDER BY member_index
            """,
            (alignment_id, side),
        ).fetchall()
        if not rows:
            if scalar_index is None:
                return ()
            raise ValueError(
                f"stored alignment {alignment_id} is missing {side} membership evidence"
            )
        indexes = tuple(int(row["line_index"]) for row in rows)
        if scalar_index is None or indexes[0] != scalar_index:
            raise ValueError(
                f"stored alignment {alignment_id} has inconsistent {side} membership evidence"
            )
        return indexes

    @staticmethod
    def _stored_ambiguity(
        connection: sqlite3.Connection, alignment_id: int
    ) -> AlignmentAmbiguity | None:
        row = connection.execute(
            """
            SELECT reason, score_margin FROM alignment_ambiguities
            WHERE alignment_id = ?
            """,
            (alignment_id,),
        ).fetchone()
        if row is None:
            return None
        alternative_rows = connection.execute(
            """
            SELECT id, score, text_similarity, cross_axis_distance
            FROM alignment_alternatives
            WHERE alignment_id = ? ORDER BY alternative_index
            """,
            (alignment_id,),
        ).fetchall()
        alternatives: list[AlignmentAlternative] = []
        for alternative_row in alternative_rows:
            alternative_id = int(alternative_row["id"])
            member_rows = connection.execute(
                """
                SELECT side, member_index, line_index
                FROM alignment_alternative_members
                WHERE alternative_id = ? ORDER BY side, member_index
                """,
                (alternative_id,),
            ).fetchall()
            indexes: dict[str, tuple[int, ...]] = {"primary": (), "secondary": ()}
            for side in ("primary", "secondary"):
                indexes[side] = tuple(
                    int(member["line_index"]) for member in member_rows if member["side"] == side
                )
            alternatives.append(
                AlignmentAlternative(
                    primary_line_indexes=indexes["primary"],
                    secondary_line_indexes=indexes["secondary"],
                    score=float(alternative_row["score"]),
                    text_similarity=float(alternative_row["text_similarity"]),
                    cross_axis_distance=float(alternative_row["cross_axis_distance"]),
                )
            )
        return AlignmentAmbiguity(
            reason=AmbiguityReason(str(row["reason"])),
            score_margin=float(row["score_margin"]),
            alternatives=tuple(alternatives),
        )

    def load_verification(self, verification_id: int) -> VerificationRecord:
        with self._connection() as connection:
            run = connection.execute(
                """
                SELECT vr.primary_run_id, vr.secondary_run_id, pages.page_index,
                       vr.direction AS direction,
                       primary_run.engine AS primary_engine,
                       secondary_run.engine AS secondary_engine
                FROM verification_runs AS vr
                JOIN pages ON pages.id = vr.page_id
                JOIN engine_runs AS primary_run ON primary_run.id = vr.primary_run_id
                JOIN engine_runs AS secondary_run ON secondary_run.id = vr.secondary_run_id
                WHERE vr.id = ?
                """,
                (verification_id,),
            ).fetchone()
            if run is None:
                raise KeyError(f"unknown verification run: {verification_id}")

            rows = connection.execute(
                """
                SELECT id, pair_index, primary_line_index, secondary_line_index,
                       text_similarity, vertical_distance
                FROM alignments
                WHERE verification_run_id = ?
                ORDER BY pair_index
                """,
                (verification_id,),
            ).fetchall()
            conflicts_by_alignment: dict[int, list[AlignmentConflict]] = {}
            for conflict_row in connection.execute(
                """
                SELECT c.alignment_id, c.kind, c.primary_text, c.secondary_text,
                       c.primary_start, c.primary_end, c.secondary_start, c.secondary_end
                FROM alignment_conflicts AS c
                JOIN alignments AS al ON al.id = c.alignment_id
                WHERE al.verification_run_id = ?
                ORDER BY c.alignment_id, c.conflict_index
                """,
                (verification_id,),
            ).fetchall():
                conflicts_by_alignment.setdefault(int(conflict_row["alignment_id"]), []).append(
                    AlignmentConflict(
                        kind=ConflictKind(str(conflict_row["kind"])),
                        primary_text=str(conflict_row["primary_text"]),
                        secondary_text=str(conflict_row["secondary_text"]),
                        primary_start=int(conflict_row["primary_start"]),
                        primary_end=int(conflict_row["primary_end"]),
                        secondary_start=int(conflict_row["secondary_start"]),
                        secondary_end=int(conflict_row["secondary_end"]),
                    )
                )
            members_by_key: dict[tuple[int, str], list[int]] = {}
            for member_row in connection.execute(
                """
                SELECT m.alignment_id, m.side, m.line_index
                FROM alignment_line_members AS m
                JOIN alignments AS al ON al.id = m.alignment_id
                WHERE al.verification_run_id = ?
                ORDER BY m.alignment_id, m.side, m.member_index
                """,
                (verification_id,),
            ).fetchall():
                key = (int(member_row["alignment_id"]), str(member_row["side"]))
                members_by_key.setdefault(key, []).append(int(member_row["line_index"]))
            ambiguous_ids = {
                int(amb_row["alignment_id"])
                for amb_row in connection.execute(
                    """
                    SELECT a.alignment_id
                    FROM alignment_ambiguities AS a
                    JOIN alignments AS al ON al.id = a.alignment_id
                    WHERE al.verification_run_id = ?
                    """,
                    (verification_id,),
                ).fetchall()
            }
            risks_by_alignment: dict[int, sqlite3.Row] = {
                int(risk_row["alignment_id"]): risk_row
                for risk_row in connection.execute(
                    """
                    SELECT r.alignment_id, r.score, r.reasons_json,
                           r.min_confidence, r.content_score
                    FROM risks AS r
                    JOIN alignments AS al ON al.id = r.alignment_id
                    WHERE al.verification_run_id = ?
                    """,
                    (verification_id,),
                ).fetchall()
            }

            def _checked_members(
                alignment_id: int, scalar_index: int | None, side: str
            ) -> tuple[int, ...]:
                indexes = tuple(members_by_key.get((alignment_id, side), ()))
                if not indexes:
                    if scalar_index is None:
                        return ()
                    raise ValueError(
                        f"stored alignment {alignment_id} is missing {side} membership evidence"
                    )
                if scalar_index is None or indexes[0] != scalar_index:
                    raise ValueError(
                        f"stored alignment {alignment_id} has inconsistent {side} "
                        "membership evidence"
                    )
                return indexes

            pairs: list[LineAlignment] = []
            risks: list[PairRisk] = []
            alignment_ids: dict[int, int] = {}
            for row in rows:
                pair_index = int(row["pair_index"])
                alignment_id = int(row["id"])
                alignment_ids[alignment_id] = pair_index
                conflicts = tuple(conflicts_by_alignment.get(alignment_id, ()))
                primary_scalar = (
                    None if row["primary_line_index"] is None else int(row["primary_line_index"])
                )
                secondary_scalar = (
                    None
                    if row["secondary_line_index"] is None
                    else int(row["secondary_line_index"])
                )
                primary_indexes = _checked_members(alignment_id, primary_scalar, "primary")
                secondary_indexes = _checked_members(alignment_id, secondary_scalar, "secondary")
                ambiguity = (
                    self._stored_ambiguity(connection, alignment_id)
                    if alignment_id in ambiguous_ids
                    else None
                )
                pairs.append(
                    LineAlignment(
                        primary_line_index=primary_scalar,
                        secondary_line_index=secondary_scalar,
                        text_similarity=float(row["text_similarity"]),
                        cross_axis_distance=(
                            None
                            if row["vertical_distance"] is None
                            else float(row["vertical_distance"])
                        ),
                        conflicts=conflicts,
                        primary_line_indexes=primary_indexes,
                        secondary_line_indexes=secondary_indexes,
                        status=(
                            AlignmentStatus.AMBIGUOUS
                            if ambiguity is not None
                            else AlignmentStatus.MATCHED
                        ),
                        ambiguity=ambiguity,
                    )
                )
                risk_row = risks_by_alignment.get(alignment_id)
                if risk_row is None:
                    raise ValueError("stored alignment is missing its risk assessment")
                risks.append(
                    PairRisk(
                        pair_index=pair_index,
                        score=float(risk_row["score"]),
                        reasons=tuple(
                            RiskReason(value)
                            for value in self._json_strings(risk_row["reasons_json"])
                        ),
                        min_confidence=(
                            None
                            if risk_row["min_confidence"] is None
                            else float(risk_row["min_confidence"])
                        ),
                        content_score=float(risk_row["content_score"]),
                    )
                )

            candidate_rows = connection.execute(
                """
                SELECT alignment_id, score, reasons_json, crop_x, crop_y,
                       crop_width, crop_height
                FROM review_candidates
                WHERE alignment_id IN (
                    SELECT id FROM alignments WHERE verification_run_id = ?
                )
                ORDER BY id
                """,
                (verification_id,),
            ).fetchall()
            candidates = tuple(
                ReviewCandidate(
                    page_index=int(run["page_index"]),
                    pair_index=alignment_ids[int(row["alignment_id"])],
                    score=float(row["score"]),
                    reasons=tuple(
                        RiskReason(value) for value in self._json_strings(row["reasons_json"])
                    ),
                    crop=BoundingBox(
                        float(row["crop_x"]),
                        float(row["crop_y"]),
                        float(row["crop_width"]),
                        float(row["crop_height"]),
                    ),
                )
                for row in candidate_rows
            )
            stored_direction = run["direction"]
            alignment = PageAlignment(
                page_index=int(run["page_index"]),
                primary_engine=str(run["primary_engine"]),
                secondary_engine=str(run["secondary_engine"]),
                pairs=tuple(pairs),
                direction=(
                    PageDirection.HORIZONTAL_LR
                    if stored_direction is None
                    else PageDirection(str(stored_direction))
                ),
            )
            return VerificationRecord(
                id=verification_id,
                primary_run_id=int(run["primary_run_id"]),
                secondary_run_id=int(run["secondary_run_id"]),
                alignment=alignment,
                risks=tuple(risks),
                candidates=candidates,
            )

    def verification_page_record(self, project_id: int, verification_id: int) -> PageRecord:
        """Resolve a verification's page within the requested project."""
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT p.id, p.project_id, p.page_index, p.source_image, p.width, p.height,
                       p.page_asset_sha256, p.page_asset_byte_size,
                       p.page_asset_parameters_json, p.page_asset_version
                FROM verification_runs v JOIN pages p ON p.id = v.page_id
                WHERE v.id = ? AND p.project_id = ?
                """,
                (verification_id, project_id),
            ).fetchone()
        if row is None:
            raise ValueError("verification does not belong to the requested project")
        return _page_record(row)

    def verification_page_index(self, verification_id: int) -> int:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT pages.page_index
                FROM verification_runs
                JOIN pages ON pages.id = verification_runs.page_id
                WHERE verification_runs.id = ?
                """,
                (verification_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown verification run: {verification_id}")
            return int(row["page_index"])

    @staticmethod
    def _review_candidate_for_reading(
        connection: sqlite3.Connection,
        verification_id: int,
        reading: VLMReading,
    ) -> sqlite3.Row:
        rows = connection.execute(
            """
            SELECT review_candidates.id AS candidate_id, pages.page_index
            FROM review_candidates
            JOIN alignments ON alignments.id = review_candidates.alignment_id
            JOIN verification_runs ON verification_runs.id = alignments.verification_run_id
            JOIN pages ON pages.id = verification_runs.page_id
            WHERE verification_runs.id = ? AND alignments.pair_index = ?
            ORDER BY review_candidates.id
            """,
            (verification_id, reading.pair_index),
        ).fetchall()
        if not rows:
            raise ValueError("VLM review requires a matching persisted review candidate")
        if len(rows) != 1:
            raise RuntimeError("stored verification has duplicate review candidates for one pair")
        row = cast(sqlite3.Row, rows[0])
        if int(row["page_index"]) != reading.page_index:
            raise ValueError("VLM reading page does not match verification candidate page")
        return row

    def record_vlm_review(
        self,
        verification_id: int,
        reading: VLMReading,
        *,
        crop_path: str,
        crop_sha256: str,
        crop_input: CropInputEvidence | None = None,
        expected_page: PageRecord | None = None,
    ) -> int:
        if crop_input is not None and (
            crop_input.verification_id != verification_id
            or crop_input.pair_index != reading.pair_index
            or crop_input.crop_path != crop_path
            or crop_input.crop_sha256 != crop_sha256
        ):
            raise ValueError("VLM crop evidence does not match reading")
        if not crop_path.strip():
            raise ValueError("VLM review crop path is required")
        if not crop_sha256.strip():
            raise ValueError("VLM review crop SHA-256 is required")
        with self._connection() as connection:
            if expected_page is not None:
                connection.execute("BEGIN IMMEDIATE")
                self._require_current_page(connection, expected_page.project_id, expected_page)
                if expected_page.page_index != reading.page_index:
                    raise ValueError("page record does not match VLM reading page index")
                verification = connection.execute(
                    "SELECT page_id FROM verification_runs WHERE id = ?", (verification_id,)
                ).fetchone()
                if verification is None or verification["page_id"] != expected_page.id:
                    raise ValueError("page record does not match VLM verification page")
            candidate = self._review_candidate_for_reading(connection, verification_id, reading)
            cursor = connection.execute(
                """
                INSERT INTO vlm_reviews(
                    review_candidate_id, model, model_version, text, uncertain,
                    crop_path, crop_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(candidate["candidate_id"]),
                    reading.model,
                    reading.model_version,
                    reading.text,
                    int(reading.uncertain),
                    crop_path,
                    crop_sha256,
                ),
            )
            review_id = self._last_id(cursor)
            if crop_input is not None:
                self._insert_crop_input(connection, crop_input, vlm_review_id=review_id)
            return review_id

    def load_vlm_crop_input(self, review_id: int) -> CropInputEvidence | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM crop_input_evidence WHERE vlm_review_id = ?", (review_id,)
            ).fetchone()
            if row is None:
                return None
            return CropInputEvidence(
                int(row["verification_id"]),
                int(row["pair_index"]),
                str(row["frame_sha256"]),
                str(row["crop_sha256"]),
                str(row["crop_path"]),
                int(row["x"]),
                int(row["y"]),
                int(row["width"]),
                int(row["height"]),
                int(row["scale"]),
            )

    def list_vlm_reviews(self, verification_id: int) -> tuple[VLMReviewRecord, ...]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT vlm_reviews.id, alignments.pair_index, pages.page_index,
                       vlm_reviews.model, vlm_reviews.model_version, vlm_reviews.text,
                       vlm_reviews.uncertain, vlm_reviews.crop_path,
                       vlm_reviews.crop_sha256, vlm_reviews.created_at
                FROM vlm_reviews
                JOIN review_candidates
                    ON review_candidates.id = vlm_reviews.review_candidate_id
                JOIN alignments ON alignments.id = review_candidates.alignment_id
                JOIN verification_runs
                    ON verification_runs.id = alignments.verification_run_id
                JOIN pages ON pages.id = verification_runs.page_id
                WHERE verification_runs.id = ?
                ORDER BY vlm_reviews.id
                """,
                (verification_id,),
            ).fetchall()
            return tuple(
                VLMReviewRecord(
                    id=int(row["id"]),
                    verification_run_id=verification_id,
                    pair_index=int(row["pair_index"]),
                    crop_path=str(row["crop_path"]),
                    crop_sha256=str(row["crop_sha256"]),
                    reading=VLMReading(
                        page_index=int(row["page_index"]),
                        pair_index=int(row["pair_index"]),
                        model=str(row["model"]),
                        model_version=str(row["model_version"]),
                        text=str(row["text"]),
                        uncertain=bool(int(row["uncertain"])),
                    ),
                    created_at=str(row["created_at"]),
                )
                for row in rows
            )

    def reviewed_pair_indexes(self, verification_id: int) -> frozenset[int]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT alignments.pair_index
                FROM vlm_reviews
                JOIN review_candidates
                    ON review_candidates.id = vlm_reviews.review_candidate_id
                JOIN alignments ON alignments.id = review_candidates.alignment_id
                WHERE alignments.verification_run_id = ?
                """,
                (verification_id,),
            ).fetchall()
            return frozenset(int(row["pair_index"]) for row in rows)

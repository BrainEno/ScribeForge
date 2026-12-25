"""Transactional SQLite persistence for ScribeForge commercial editorial workflows.

Co-locates commercial editorial tables alongside the core evidence database
without mutating ``PRAGMA user_version`` on legacy migrations. Persists:

1. ``commercial_glossary_terms``: project-scoped canonical terminology,
   aliases, regex/exact matching rules, and editorial notes.
2. ``commercial_glossary_occurrences``: detected term variants across pages
   with review status (pending/applied/dismissed) and batch rollback tokens.
3. ``commercial_stage_runs``: durable per-stage execution logs, input/config
   fingerprints, timings, and artifact paths for the 12-stage pipeline.
4. ``commercial_calibration_profiles``: adaptive scan-restoration & dewarp
   calibration profiles with before/after quality metrics.
5. ``commercial_release_bundles``: verified multi-format release history with
   preflight scores, theme metadata, ONIX flags, and SHA-256 manifest digests.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

COMMERCIAL_STORE_SCHEMA_VERSION = 1


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _json_loads_list(raw: str) -> tuple[str, ...]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(str(item) for item in parsed)


def _json_loads_dict(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k): v for k, v in parsed.items()}


@dataclass(frozen=True, slots=True)
class GlossaryTermRecord:
    """Canonical project terminology rule stored in SQLite."""

    term_id: int
    project_id: int
    canonical_term: str
    aliases: tuple[str, ...]
    category: str
    match_mode: str  # "exact" | "regex" | "cjk_variant"
    case_sensitive: bool
    notes: str
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "term_id": self.term_id,
            "project_id": self.project_id,
            "canonical_term": self.canonical_term,
            "aliases": list(self.aliases),
            "category": self.category,
            "match_mode": self.match_mode,
            "case_sensitive": self.case_sensitive,
            "notes": self.notes,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class GlossaryOccurrenceRecord:
    """Detected variant occurrence for a glossary term on a specific page."""

    occurrence_id: int
    project_id: int
    term_id: int
    page_index: int
    block_id: str
    matched_text: str
    suggested_text: str
    context_snippet: str
    status: str  # "pending" | "applied" | "dismissed" | "rolled_back"
    batch_token: str | None
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "occurrence_id": self.occurrence_id,
            "project_id": self.project_id,
            "term_id": self.term_id,
            "page_index": self.page_index,
            "block_id": self.block_id,
            "matched_text": self.matched_text,
            "suggested_text": self.suggested_text,
            "context_snippet": self.context_snippet,
            "status": self.status,
            "batch_token": self.batch_token,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class StageRunRecord:
    """Persisted execution record for one stage of the commercial pipeline."""

    run_id: int
    project_id: int
    workflow_run_uid: str
    stage_name: str
    status: str
    input_fingerprint: str
    config_fingerprint: str
    duration_ms: float
    artifact_path: str | None
    message: str
    metrics: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "project_id": self.project_id,
            "workflow_run_uid": self.workflow_run_uid,
            "stage_name": self.stage_name,
            "status": self.status,
            "input_fingerprint": self.input_fingerprint,
            "config_fingerprint": self.config_fingerprint,
            "duration_ms": round(self.duration_ms, 2),
            "artifact_path": self.artifact_path,
            "message": self.message,
            "metrics": dict(self.metrics),
            "created_at": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class ScanCalibrationProfileRecord:
    """Adaptive scan preprocessing calibration profile persisted for a book."""

    profile_id: int
    project_id: int
    profile_name: str
    preset_id: str
    sample_pages: tuple[int, ...]
    parameters: dict[str, Any]
    before_metrics: dict[str, Any]
    after_metrics: dict[str, Any]
    readiness_before: float
    readiness_after: float
    is_active: bool
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "project_id": self.project_id,
            "profile_name": self.profile_name,
            "preset_id": self.preset_id,
            "sample_pages": list(self.sample_pages),
            "parameters": dict(self.parameters),
            "before_metrics": dict(self.before_metrics),
            "after_metrics": dict(self.after_metrics),
            "readiness_before": round(self.readiness_before, 2),
            "readiness_after": round(self.readiness_after, 2),
            "readiness_delta": round(self.readiness_after - self.readiness_before, 2),
            "is_active": self.is_active,
            "created_at": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class ReleaseBundleRecord:
    """Verified multi-format publishing release bundle stored in SQLite."""

    bundle_id: int
    project_id: int
    release_uid: str
    book_title: str
    theme_id: str
    formats: tuple[str, ...]
    output_dir: str
    manifest_path: str
    manifest_sha256: str
    preflight_score: float
    preflight_passed: bool
    onix_included: bool
    total_bytes: int
    artifact_summary: dict[str, Any]
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle_id": self.bundle_id,
            "project_id": self.project_id,
            "release_uid": self.release_uid,
            "book_title": self.book_title,
            "theme_id": self.theme_id,
            "formats": list(self.formats),
            "output_dir": self.output_dir,
            "manifest_path": self.manifest_path,
            "manifest_sha256": self.manifest_sha256,
            "preflight_score": round(self.preflight_score, 2),
            "preflight_passed": self.preflight_passed,
            "onix_included": self.onix_included,
            "total_bytes": self.total_bytes,
            "artifact_summary": dict(self.artifact_summary),
            "created_at": self.created_at,
        }


_VALID_MATCH_MODES = frozenset({"exact", "regex", "cjk_variant"})
_VALID_OCCURRENCE_STATUSES = frozenset({"pending", "applied", "dismissed", "rolled_back"})


class CommercialEditorialStore:
    """ACID SQLite store for ScribeForge commercial editorial and release state."""

    BUSY_TIMEOUT_SECONDS = 10.0

    def __init__(self, db_path: Path) -> None:
        self._path = Path(db_path)

    @property
    def db_path(self) -> Path:
        return self._path

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self._path),
            timeout=self.BUSY_TIMEOUT_SECONDS,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        """Create commercial editorial tables idempotently without changing user_version."""
        with self._connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS commercial_schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO commercial_schema_meta (key, value)
                VALUES ('commercial_schema_version', ?)
                """,
                (str(COMMERCIAL_STORE_SCHEMA_VERSION),),
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS commercial_glossary_terms (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL,
                    canonical_term TEXT NOT NULL,
                    aliases_json TEXT NOT NULL DEFAULT '[]',
                    category TEXT NOT NULL DEFAULT 'general',
                    match_mode TEXT NOT NULL DEFAULT 'exact'
                        CHECK (match_mode IN ('exact', 'regex', 'cjk_variant')),
                    case_sensitive INTEGER NOT NULL DEFAULT 1,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(project_id, canonical_term)
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_commercial_glossary_project
                ON commercial_glossary_terms (project_id, category, canonical_term)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS commercial_glossary_occurrences (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL,
                    term_id INTEGER NOT NULL
                        REFERENCES commercial_glossary_terms(id) ON DELETE CASCADE,
                    page_index INTEGER NOT NULL CHECK (page_index >= 0),
                    block_id TEXT NOT NULL,
                    matched_text TEXT NOT NULL,
                    suggested_text TEXT NOT NULL,
                    context_snippet TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'applied', 'dismissed', 'rolled_back')),
                    batch_token TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_commercial_occ_project_status
                ON commercial_glossary_occurrences (project_id, status, page_index)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS commercial_stage_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL,
                    workflow_run_uid TEXT NOT NULL,
                    stage_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    input_fingerprint TEXT NOT NULL DEFAULT '',
                    config_fingerprint TEXT NOT NULL DEFAULT '',
                    duration_ms REAL NOT NULL DEFAULT 0.0,
                    artifact_path TEXT,
                    message TEXT NOT NULL DEFAULT '',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_commercial_stage_project_run
                ON commercial_stage_runs (project_id, workflow_run_uid, id)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS commercial_calibration_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL,
                    profile_name TEXT NOT NULL,
                    preset_id TEXT NOT NULL,
                    sample_pages_json TEXT NOT NULL DEFAULT '[]',
                    parameters_json TEXT NOT NULL DEFAULT '{}',
                    before_metrics_json TEXT NOT NULL DEFAULT '{}',
                    after_metrics_json TEXT NOT NULL DEFAULT '{}',
                    readiness_before REAL NOT NULL DEFAULT 0.0,
                    readiness_after REAL NOT NULL DEFAULT 0.0,
                    is_active INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_commercial_calibration_project
                ON commercial_calibration_profiles (project_id, is_active, id DESC)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS commercial_release_bundles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id INTEGER NOT NULL,
                    release_uid TEXT NOT NULL UNIQUE,
                    book_title TEXT NOT NULL,
                    theme_id TEXT NOT NULL,
                    formats_json TEXT NOT NULL DEFAULT '[]',
                    output_dir TEXT NOT NULL,
                    manifest_path TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    preflight_score REAL NOT NULL DEFAULT 0.0,
                    preflight_passed INTEGER NOT NULL DEFAULT 0,
                    onix_included INTEGER NOT NULL DEFAULT 0,
                    total_bytes INTEGER NOT NULL DEFAULT 0,
                    artifact_summary_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_commercial_releases_project
                ON commercial_release_bundles (project_id, id DESC)
                """
            )

    # ------------------------------------------------------------------
    # Glossary Terms & Occurrences
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_term(row: sqlite3.Row) -> GlossaryTermRecord:
        return GlossaryTermRecord(
            term_id=int(row["id"]),
            project_id=int(row["project_id"]),
            canonical_term=str(row["canonical_term"]),
            aliases=_json_loads_list(str(row["aliases_json"])),
            category=str(row["category"]),
            match_mode=str(row["match_mode"]),
            case_sensitive=bool(row["case_sensitive"]),
            notes=str(row["notes"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _row_to_occurrence(row: sqlite3.Row) -> GlossaryOccurrenceRecord:
        return GlossaryOccurrenceRecord(
            occurrence_id=int(row["id"]),
            project_id=int(row["project_id"]),
            term_id=int(row["term_id"]),
            page_index=int(row["page_index"]),
            block_id=str(row["block_id"]),
            matched_text=str(row["matched_text"]),
            suggested_text=str(row["suggested_text"]),
            context_snippet=str(row["context_snippet"]),
            status=str(row["status"]),
            batch_token=str(row["batch_token"]) if row["batch_token"] is not None else None,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def upsert_glossary_term(
        self,
        project_id: int,
        *,
        canonical_term: str,
        aliases: Sequence[str] = (),
        category: str = "general",
        match_mode: str = "exact",
        case_sensitive: bool = True,
        notes: str = "",
    ) -> GlossaryTermRecord:
        """Insert or update a canonical glossary term for a project."""
        clean_term = canonical_term.strip()
        if not clean_term:
            raise ValueError("canonical_term must not be empty")
        if match_mode not in _VALID_MATCH_MODES:
            raise ValueError(f"unsupported match_mode: {match_mode!r}")
        dedup_aliases = list(
            dict.fromkeys(a.strip() for a in aliases if a.strip() and a.strip() != clean_term)
        )
        now = _utc_now_iso()
        with self._connection() as conn:
            existing = conn.execute(
                """
                SELECT id FROM commercial_glossary_terms
                WHERE project_id = ? AND canonical_term = ?
                """,
                (project_id, clean_term),
            ).fetchone()
            if existing is not None:
                term_id = int(existing["id"])
                conn.execute(
                    """
                    UPDATE commercial_glossary_terms
                    SET aliases_json = ?, category = ?, match_mode = ?,
                        case_sensitive = ?, notes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        _json_dumps(dedup_aliases),
                        category.strip() or "general",
                        match_mode,
                        1 if case_sensitive else 0,
                        notes.strip(),
                        now,
                        term_id,
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO commercial_glossary_terms (
                        project_id, canonical_term, aliases_json, category,
                        match_mode, case_sensitive, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        clean_term,
                        _json_dumps(dedup_aliases),
                        category.strip() or "general",
                        match_mode,
                        1 if case_sensitive else 0,
                        notes.strip(),
                        now,
                        now,
                    ),
                )
                term_id = int(cur.lastrowid or 0)
            row = conn.execute(
                "SELECT * FROM commercial_glossary_terms WHERE id = ?",
                (term_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_term(row)

    def list_glossary_terms(
        self,
        project_id: int,
        *,
        category: str | None = None,
        search: str | None = None,
    ) -> list[GlossaryTermRecord]:
        """List glossary terms for a project with optional category/text filtering."""
        query = "SELECT * FROM commercial_glossary_terms WHERE project_id = ?"
        params: list[Any] = [project_id]
        if category:
            query += " AND category = ?"
            params.append(category.strip())
        if search:
            needle = f"%{search.strip()}%"
            query += " AND (canonical_term LIKE ? OR aliases_json LIKE ? OR notes LIKE ?)"
            params.extend([needle, needle, needle])
        query += " ORDER BY category ASC, canonical_term ASC"
        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_term(r) for r in rows]

    def delete_glossary_term(self, project_id: int, term_id: int) -> bool:
        """Delete a glossary term and cascade-remove its occurrences."""
        with self._connection() as conn:
            cur = conn.execute(
                """
                DELETE FROM commercial_glossary_terms
                WHERE project_id = ? AND id = ?
                """,
                (project_id, term_id),
            )
            return cur.rowcount > 0

    def replace_pending_occurrences(
        self,
        project_id: int,
        occurrences: Sequence[Mapping[str, Any]],
    ) -> list[GlossaryOccurrenceRecord]:
        """Replace pending glossary occurrences for a project with fresh scan results."""
        now = _utc_now_iso()
        inserted_ids: list[int] = []
        with self._connection() as conn:
            conn.execute(
                """
                DELETE FROM commercial_glossary_occurrences
                WHERE project_id = ? AND status = 'pending'
                """,
                (project_id,),
            )
            for occ in occurrences:
                cur = conn.execute(
                    """
                    INSERT INTO commercial_glossary_occurrences (
                        project_id, term_id, page_index, block_id,
                        matched_text, suggested_text, context_snippet,
                        status, batch_token, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?, ?)
                    """,
                    (
                        project_id,
                        int(occ["term_id"]),
                        int(occ["page_index"]),
                        str(occ["block_id"]),
                        str(occ["matched_text"]),
                        str(occ["suggested_text"]),
                        str(occ.get("context_snippet", "")),
                        now,
                        now,
                    ),
                )
                inserted_ids.append(int(cur.lastrowid or 0))
            if not inserted_ids:
                return []
            placeholders = ",".join("?" for _ in inserted_ids)
            rows = conn.execute(
                f"SELECT * FROM commercial_glossary_occurrences WHERE id IN ({placeholders}) "
                "ORDER BY page_index ASC, id ASC",
                inserted_ids,
            ).fetchall()
            return [self._row_to_occurrence(r) for r in rows]

    def list_glossary_occurrences(
        self,
        project_id: int,
        *,
        status: str | None = None,
        page_index: int | None = None,
        limit: int = 500,
    ) -> list[GlossaryOccurrenceRecord]:
        """List detected glossary occurrences filtered by status or page."""
        if status is not None and status not in _VALID_OCCURRENCE_STATUSES:
            raise ValueError(f"unsupported status: {status!r}")
        query = "SELECT * FROM commercial_glossary_occurrences WHERE project_id = ?"
        params: list[Any] = [project_id]
        if status is not None:
            query += " AND status = ?"
            params.append(status)
        if page_index is not None:
            query += " AND page_index = ?"
            params.append(page_index)
        query += " ORDER BY page_index ASC, id ASC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_occurrence(r) for r in rows]

    def apply_occurrence_batch(
        self,
        project_id: int,
        occurrence_ids: Sequence[int],
        *,
        target_status: str = "applied",
        batch_token: str | None = None,
    ) -> tuple[str, int]:
        """Mark a batch of occurrences as applied/dismissed under a shared rollback token."""
        if target_status not in _VALID_OCCURRENCE_STATUSES:
            raise ValueError(f"unsupported target_status: {target_status!r}")
        unique_ids = list(dict.fromkeys(int(i) for i in occurrence_ids))
        token = batch_token or f"batch-{uuid.uuid4().hex[:12]}"
        if not unique_ids:
            return token, 0
        now = _utc_now_iso()
        placeholders = ",".join("?" for _ in unique_ids)
        with self._connection() as conn:
            cur = conn.execute(
                f"""
                UPDATE commercial_glossary_occurrences
                SET status = ?, batch_token = ?, updated_at = ?
                WHERE project_id = ? AND id IN ({placeholders})
                """,
                [target_status, token, now, project_id, *unique_ids],
            )
            return token, cur.rowcount

    def rollback_occurrence_batch(self, project_id: int, batch_token: str) -> int:
        """Roll back a previously applied batch of glossary fixes to 'rolled_back'."""
        now = _utc_now_iso()
        with self._connection() as conn:
            cur = conn.execute(
                """
                UPDATE commercial_glossary_occurrences
                SET status = 'rolled_back', updated_at = ?
                WHERE project_id = ? AND batch_token = ? AND status = 'applied'
                """,
                (now, project_id, batch_token),
            )
            return cur.rowcount

    # ------------------------------------------------------------------
    # Commercial Pipeline Stage Runs
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_stage_run(row: sqlite3.Row) -> StageRunRecord:
        return StageRunRecord(
            run_id=int(row["id"]),
            project_id=int(row["project_id"]),
            workflow_run_uid=str(row["workflow_run_uid"]),
            stage_name=str(row["stage_name"]),
            status=str(row["status"]),
            input_fingerprint=str(row["input_fingerprint"]),
            config_fingerprint=str(row["config_fingerprint"]),
            duration_ms=float(row["duration_ms"]),
            artifact_path=str(row["artifact_path"]) if row["artifact_path"] is not None else None,
            message=str(row["message"]),
            metrics=_json_loads_dict(str(row["metrics_json"])),
            created_at=str(row["created_at"]),
        )

    def record_stage_run(
        self,
        project_id: int,
        *,
        workflow_run_uid: str,
        stage_name: str,
        status: str,
        input_fingerprint: str = "",
        config_fingerprint: str = "",
        duration_ms: float = 0.0,
        artifact_path: str | None = None,
        message: str = "",
        metrics: Mapping[str, Any] | None = None,
    ) -> StageRunRecord:
        """Persist one stage execution record for a commercial workflow run."""
        now = _utc_now_iso()
        with self._connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO commercial_stage_runs (
                    project_id, workflow_run_uid, stage_name, status,
                    input_fingerprint, config_fingerprint, duration_ms,
                    artifact_path, message, metrics_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    workflow_run_uid,
                    stage_name,
                    status,
                    input_fingerprint,
                    config_fingerprint,
                    float(duration_ms),
                    artifact_path,
                    message,
                    _json_dumps(dict(metrics or {})),
                    now,
                ),
            )
            run_id = int(cur.lastrowid or 0)
            row = conn.execute(
                "SELECT * FROM commercial_stage_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_stage_run(row)

    def list_stage_runs(
        self,
        project_id: int,
        *,
        workflow_run_uid: str | None = None,
        limit: int = 100,
    ) -> list[StageRunRecord]:
        """List recent commercial pipeline stage runs for a project."""
        query = "SELECT * FROM commercial_stage_runs WHERE project_id = ?"
        params: list[Any] = [project_id]
        if workflow_run_uid:
            query += " AND workflow_run_uid = ?"
            params.append(workflow_run_uid)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_stage_run(r) for r in rows]

    # ------------------------------------------------------------------
    # Scan Calibration Profiles
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_calibration(row: sqlite3.Row) -> ScanCalibrationProfileRecord:
        raw_pages = json.loads(str(row["sample_pages_json"]))
        pages = tuple(int(p) for p in raw_pages) if isinstance(raw_pages, list) else ()
        return ScanCalibrationProfileRecord(
            profile_id=int(row["id"]),
            project_id=int(row["project_id"]),
            profile_name=str(row["profile_name"]),
            preset_id=str(row["preset_id"]),
            sample_pages=pages,
            parameters=_json_loads_dict(str(row["parameters_json"])),
            before_metrics=_json_loads_dict(str(row["before_metrics_json"])),
            after_metrics=_json_loads_dict(str(row["after_metrics_json"])),
            readiness_before=float(row["readiness_before"]),
            readiness_after=float(row["readiness_after"]),
            is_active=bool(row["is_active"]),
            created_at=str(row["created_at"]),
        )

    def save_calibration_profile(
        self,
        project_id: int,
        *,
        profile_name: str,
        preset_id: str,
        sample_pages: Sequence[int],
        parameters: Mapping[str, Any],
        before_metrics: Mapping[str, Any],
        after_metrics: Mapping[str, Any],
        readiness_before: float,
        readiness_after: float,
        activate: bool = True,
    ) -> ScanCalibrationProfileRecord:
        """Persist a scan calibration profile and optionally mark it active."""
        now = _utc_now_iso()
        with self._connection() as conn:
            if activate:
                conn.execute(
                    """
                    UPDATE commercial_calibration_profiles
                    SET is_active = 0
                    WHERE project_id = ?
                    """,
                    (project_id,),
                )
            cur = conn.execute(
                """
                INSERT INTO commercial_calibration_profiles (
                    project_id, profile_name, preset_id, sample_pages_json,
                    parameters_json, before_metrics_json, after_metrics_json,
                    readiness_before, readiness_after, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    profile_name.strip() or preset_id,
                    preset_id,
                    _json_dumps([int(p) for p in sample_pages]),
                    _json_dumps(dict(parameters)),
                    _json_dumps(dict(before_metrics)),
                    _json_dumps(dict(after_metrics)),
                    float(readiness_before),
                    float(readiness_after),
                    1 if activate else 0,
                    now,
                ),
            )
            profile_id = int(cur.lastrowid or 0)
            row = conn.execute(
                "SELECT * FROM commercial_calibration_profiles WHERE id = ?",
                (profile_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_calibration(row)

    def get_active_calibration_profile(
        self,
        project_id: int,
    ) -> ScanCalibrationProfileRecord | None:
        """Return the active scan calibration profile for a project, if any."""
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM commercial_calibration_profiles
                WHERE project_id = ? AND is_active = 1
                ORDER BY id DESC LIMIT 1
                """,
                (project_id,),
            ).fetchone()
            return self._row_to_calibration(row) if row is not None else None

    def list_calibration_profiles(
        self,
        project_id: int,
        *,
        limit: int = 20,
    ) -> list[ScanCalibrationProfileRecord]:
        """List saved scan calibration profiles for a project."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM commercial_calibration_profiles
                WHERE project_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (project_id, max(1, int(limit))),
            ).fetchall()
            return [self._row_to_calibration(r) for r in rows]

    # ------------------------------------------------------------------
    # Release Bundle History
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_release_bundle(row: sqlite3.Row) -> ReleaseBundleRecord:
        return ReleaseBundleRecord(
            bundle_id=int(row["id"]),
            project_id=int(row["project_id"]),
            release_uid=str(row["release_uid"]),
            book_title=str(row["book_title"]),
            theme_id=str(row["theme_id"]),
            formats=_json_loads_list(str(row["formats_json"])),
            output_dir=str(row["output_dir"]),
            manifest_path=str(row["manifest_path"]),
            manifest_sha256=str(row["manifest_sha256"]),
            preflight_score=float(row["preflight_score"]),
            preflight_passed=bool(row["preflight_passed"]),
            onix_included=bool(row["onix_included"]),
            total_bytes=int(row["total_bytes"]),
            artifact_summary=_json_loads_dict(str(row["artifact_summary_json"])),
            created_at=str(row["created_at"]),
        )

    def record_release_bundle(
        self,
        project_id: int,
        *,
        book_title: str,
        theme_id: str,
        formats: Sequence[str],
        output_dir: str,
        manifest_path: str,
        manifest_sha256: str,
        preflight_score: float,
        preflight_passed: bool,
        onix_included: bool,
        total_bytes: int,
        artifact_summary: Mapping[str, Any] | None = None,
        release_uid: str | None = None,
    ) -> ReleaseBundleRecord:
        """Persist a verified commercial release bundle record."""
        uid = release_uid or f"rel-{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        with self._connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO commercial_release_bundles (
                    project_id, release_uid, book_title, theme_id, formats_json,
                    output_dir, manifest_path, manifest_sha256, preflight_score,
                    preflight_passed, onix_included, total_bytes,
                    artifact_summary_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    uid,
                    book_title,
                    theme_id,
                    _json_dumps(list(formats)),
                    output_dir,
                    manifest_path,
                    manifest_sha256,
                    float(preflight_score),
                    1 if preflight_passed else 0,
                    1 if onix_included else 0,
                    int(total_bytes),
                    _json_dumps(dict(artifact_summary or {})),
                    now,
                ),
            )
            bundle_id = int(cur.lastrowid or 0)
            row = conn.execute(
                "SELECT * FROM commercial_release_bundles WHERE id = ?",
                (bundle_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_release_bundle(row)

    def list_release_bundles(
        self,
        project_id: int,
        *,
        limit: int = 25,
    ) -> list[ReleaseBundleRecord]:
        """List release bundles created for a project, newest first."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM commercial_release_bundles
                WHERE project_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (project_id, max(1, int(limit))),
            ).fetchall()
            return [self._row_to_release_bundle(r) for r in rows]

    def summarize_project_commercial_state(self, project_id: int) -> dict[str, Any]:
        """Aggregate durable commercial editorial stats for the desktop dashboard."""
        with self._connection() as conn:
            term_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM commercial_glossary_terms WHERE project_id = ?",
                    (project_id,),
                ).fetchone()[0]
            )
            occ_rows = conn.execute(
                """
                SELECT status, COUNT(*) AS cnt
                FROM commercial_glossary_occurrences
                WHERE project_id = ?
                GROUP BY status
                """,
                (project_id,),
            ).fetchall()
            occ_counts = {str(r["status"]): int(r["cnt"]) for r in occ_rows}
            stage_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM commercial_stage_runs WHERE project_id = ?",
                    (project_id,),
                ).fetchone()[0]
            )
            release_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM commercial_release_bundles WHERE project_id = ?",
                    (project_id,),
                ).fetchone()[0]
            )
        active_cal = self.get_active_calibration_profile(project_id)
        latest_releases = self.list_release_bundles(project_id, limit=5)
        latest_stages = self.list_stage_runs(project_id, limit=24)
        return {
            "project_id": project_id,
            "glossary_term_count": term_count,
            "glossary_occurrences": {
                "pending": occ_counts.get("pending", 0),
                "applied": occ_counts.get("applied", 0),
                "dismissed": occ_counts.get("dismissed", 0),
                "rolled_back": occ_counts.get("rolled_back", 0),
            },
            "stage_run_count": stage_count,
            "release_bundle_count": release_count,
            "active_calibration": active_cal.to_dict() if active_cal is not None else None,
            "recent_releases": [r.to_dict() for r in latest_releases],
            "recent_stage_runs": [s.to_dict() for s in latest_stages],
        }


__all__ = [
    "COMMERCIAL_STORE_SCHEMA_VERSION",
    "CommercialEditorialStore",
    "GlossaryOccurrenceRecord",
    "GlossaryTermRecord",
    "ReleaseBundleRecord",
    "ScanCalibrationProfileRecord",
    "StageRunRecord",
]

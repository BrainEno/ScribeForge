"""Core SQLite connection lifecycle, writer locking, and shared lookup helpers."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO, cast

from .models import CropInputEvidence, JobAlreadyRunningError, PageRecord, _page_record


class _SQLiteStoreBase:
    SCHEMA_VERSION = 21

    #: Seconds a connection waits for a competing writer before SQLite raises
    #: ``OperationalError: database is locked``.  CPython's default is 5s,
    #: which a loaded Windows CI runner can exhaust while several threads run
    #: ``ensure_job``/``start_job``/``complete_job`` back to back (issue #265).
    #: 10s is twice CPython's default -- long enough to ride out a loaded
    #: runner, short enough that a genuinely stuck writer still fails fast.
    BUSY_TIMEOUT_SECONDS = 10.0

    #: Maximum UTF-8 byte size for a stored raw-evidence JSON blob. Larger
    #: payloads keep their digest and byte count so the original file remains
    #: identifiable without letting one pathological page bloat SQLite.
    MAX_RAW_EVIDENCE_JSON_BYTES = 512 * 1024

    def __init__(self, path: Path, *, read_only: bool = False) -> None:
        self._path = path
        self._read_only = read_only
        self._ownership_guard = threading.RLock()
        # Writer locks are keyed by (project_id, page_index): page jobs run under
        # a page-granular lock (issue #70), while book-level stages (page_index
        # None) keep the project-wide lock. Both use the same OS lock file
        # namespace, so cross-process ownership still conflicts.
        self._writer_locks: dict[tuple[int, int | None], BinaryIO] = {}
        self._active_job_ids: dict[tuple[int, int | None], int] = {}

    def _writer_lock_path(self, project_id: int, page_index: int | None) -> Path:
        """Return a stable OS-lock path for one lock scope, outside the assets.

        The lock file is intentionally persistent. Unlinking a lock file while
        another process has it open can give a third process a different inode
        and accidentally create two simultaneous owners.
        """

        database_identity = os.fsencode(os.path.normcase(str(self._path.resolve())))
        database_key = hashlib.sha256(database_identity).hexdigest()
        if page_index is None:
            name = f"project-{project_id}.writer.lock"
        else:
            name = f"project-{project_id}-page-{page_index}.writer.lock"
        return Path(tempfile.gettempdir()) / "scribeforge" / "job-locks" / database_key / name

    def _acquire_project_writer_lock(
        self, project_id: int, page_index: int | None = None
    ) -> BinaryIO:
        lock_path = self._writer_lock_path(project_id, page_index)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                windows_locking = cast(Any, msvcrt)
                windows_locking.locking(handle.fileno(), windows_locking.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise JobAlreadyRunningError(
                    "another ScribeForge process owns the project writer lock"
                ) from exc
            raise
        return handle

    @contextmanager
    def project_writer_guard(self, project_id: int) -> Iterator[None]:
        """Exclude cooperating job writers while a maintenance operation runs."""
        handle = self._acquire_project_writer_lock(project_id)
        try:
            yield
        finally:
            # Closing the handle releases the platform's advisory lock.
            handle.close()

    def _release_project_writer_lock(self, project_id: int, page_index: int | None = None) -> None:
        key = (project_id, page_index)
        handle = self._writer_locks.pop(key, None)
        self._active_job_ids.pop(key, None)
        if handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                windows_locking = cast(Any, msvcrt)
                windows_locking.locking(handle.fileno(), windows_locking.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            # Closing the handle also releases an OS lock. Do not hide a job's
            # already-committed terminal state behind an unlock cleanup failure.
            pass
        finally:
            handle.close()

    def close(self) -> None:
        """Release this store's writer ownership without changing job evidence.

        A job left in ``running`` is recoverable after the handle closes: the
        next process to acquire the OS lock can safely record another attempt.
        """

        with self._ownership_guard:
            for project_id, page_index in tuple(self._writer_locks):
                self._release_project_writer_lock(project_id, page_index)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = (
            sqlite3.connect(
                f"{self._path.resolve().as_uri()}?mode=ro",
                uri=True,
                timeout=self.BUSY_TIMEOUT_SECONDS,
            )
            if self._read_only
            else sqlite3.connect(self._path, timeout=self.BUSY_TIMEOUT_SECONDS)
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _last_id(cursor: sqlite3.Cursor) -> int:
        value = cursor.lastrowid
        if value is None:
            raise RuntimeError("SQLite did not return an inserted row id")
        return int(value)

    @staticmethod
    def _page_id(connection: sqlite3.Connection, project_id: int, page_index: int) -> int:
        row = connection.execute(
            "SELECT id FROM pages WHERE project_id = ? AND page_index = ?",
            (project_id, page_index),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown project/page: {project_id}/{page_index}")
        return int(row["id"])

    @staticmethod
    def _require_project(connection: sqlite3.Connection, project_id: int) -> None:
        row = connection.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise KeyError(f"unknown project: {project_id}")

    @staticmethod
    def _require_current_page(
        connection: sqlite3.Connection, project_id: int, page: PageRecord
    ) -> None:
        row = connection.execute(
            """
            SELECT id, project_id, page_index, source_image, width, height,
                   page_asset_sha256, page_asset_byte_size,
                   page_asset_parameters_json, page_asset_version
            FROM pages WHERE id = ? AND project_id = ?
            """,
            (page.id, project_id),
        ).fetchone()
        if row is None or _page_record(row) != page:
            raise ValueError(
                "page record does not match the current project evidence; "
                "reload the page before processing"
            )

    def require_current_page(self, project_id: int, page: PageRecord) -> None:
        """Reject a page from another project or a stale page-evidence snapshot."""
        with self._connection() as connection:
            self._require_current_page(connection, project_id, page)

    @staticmethod
    def _bounded_evidence_json(evidence: Mapping[str, Any]) -> str | None:
        """Bound a raw-evidence dict to a storable JSON string.

        Strips oversized ``source_json``, truncates tracebacks, and bounds
        diagnostics so a pathological payload cannot bloat SQLite. Returns
        None when there is nothing meaningful to store.
        """

        if not evidence:
            return None
        slim = dict(evidence)
        source_json = slim.get("source_json")
        if source_json is not None and not isinstance(source_json, str):
            raise TypeError("OCR evidence source_json must be a string")
        if source_json is not None and len(source_json.encode("utf-8")) > (
            _SQLiteStoreBase.MAX_RAW_EVIDENCE_JSON_BYTES
        ):
            source_json = None
            slim["source_json_omitted"] = "exceeds_storage_limit"
        if source_json is not None:
            slim["source_json"] = source_json
        minimal_keys = (
            "parser_version",
            "captured_at",
            "engine",
            "engine_version",
            "page_index",
            "source_sha256",
            "source_bytes",
            "diagnostics_error_count",
            "source_json_omitted",
        )
        minimal = {key: slim[key] for key in minimal_keys if key in slim}
        parse_error = slim.get("parse_error")
        if isinstance(parse_error, dict):
            bounded = dict(parse_error)
            traceback_text = bounded.get("traceback")
            if isinstance(traceback_text, str) and len(traceback_text) > 8192:
                bounded["traceback"] = traceback_text[:8192] + "...<truncated>"
            minimal["parse_error"] = bounded
        diagnostics = slim.get("diagnostics")
        if isinstance(diagnostics, list):
            minimal["diagnostics_error_count"] = sum(
                1
                for item in diagnostics
                if isinstance(item, dict) and item.get("severity") == "error"
            )
        return json.dumps(minimal, ensure_ascii=False)

    @staticmethod
    def _json_strings(value: Any) -> tuple[str, ...]:
        decoded = json.loads(str(value))
        if not isinstance(decoded, list):
            raise TypeError("stored JSON list is invalid")
        return tuple(str(item) for item in decoded)

    @staticmethod
    def _insert_crop_input(
        connection: sqlite3.Connection,
        evidence: CropInputEvidence,
        *,
        ocr_run_id: int | None = None,
        vlm_review_id: int | None = None,
    ) -> None:
        row = connection.execute(
            """SELECT v.page_id, f.sha256, f.width, f.height,
                    f.kind, f2.sha256 AS second_sha256, f2.width AS second_width,
                    f2.height AS second_height, f2.kind AS second_kind
            FROM verification_runs v
            JOIN ocr_input_frames f ON f.run_id = v.primary_run_id
            JOIN ocr_input_frames f2 ON f2.run_id = v.secondary_run_id
            JOIN alignments a ON a.verification_run_id = v.id AND a.pair_index = ?
            WHERE v.id = ?""",
            (evidence.pair_index, evidence.verification_id),
        ).fetchone()
        if (
            row is None
            or row["sha256"] != evidence.frame_sha256
            or (row["sha256"], row["width"], row["height"], row["kind"])
            != (row["second_sha256"], row["second_width"], row["second_height"], row["second_kind"])
        ):
            raise ValueError("crop frame does not match verification evidence")
        if evidence.x + evidence.width > int(row["width"]) or evidence.y + evidence.height > int(
            row["height"]
        ):
            raise ValueError("crop geometry exceeds frame")
        if ocr_run_id is not None:
            run = connection.execute(
                "SELECT page_id, scope FROM engine_runs WHERE id = ?", (ocr_run_id,)
            ).fetchone()
            if run is None or run["page_id"] != row["page_id"]:
                raise ValueError("crop OCR run page does not match verification page")
            if run["scope"] != f"pair:{evidence.pair_index}":
                raise ValueError("crop OCR scope does not match verification pair")
        connection.execute(
            """INSERT INTO crop_input_evidence
            (ocr_run_id, vlm_review_id, verification_id, pair_index, frame_sha256,
             crop_sha256, crop_path, x, y, width, height, scale)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                ocr_run_id,
                vlm_review_id,
                evidence.verification_id,
                evidence.pair_index,
                evidence.frame_sha256,
                evidence.crop_sha256,
                evidence.crop_path,
                evidence.x,
                evidence.y,
                evidence.width,
                evidence.height,
                evidence.scale,
            ),
        )

    @staticmethod
    def _engine_evidence(connection: sqlite3.Connection, run_id: int) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT engine_runs.id, engine_runs.page_id, engine_runs.engine,
                   pages.page_index
            FROM engine_runs
            JOIN pages ON pages.id = engine_runs.page_id
            WHERE engine_runs.id = ?
            """,
            (run_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown OCR run: {run_id}")
        return cast(sqlite3.Row, row)

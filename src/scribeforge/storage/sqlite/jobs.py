"""Page-granular and book-level job persistence and ownership locking."""

from __future__ import annotations

import sqlite3
from typing import BinaryIO, cast

from scribeforge.domain.jobs import JobRecord, JobStage, JobState

from ._base import _SQLiteStoreBase
from .models import JobAlreadyRunningError, JobOwnershipError


class _JobRepositoryMixin(_SQLiteStoreBase):
    @staticmethod
    def _job_record(row: sqlite3.Row) -> JobRecord:
        return JobRecord(
            id=int(row["id"]),
            project_id=int(row["project_id"]),
            page_index=None if row["page_index"] is None else int(row["page_index"]),
            stage=JobStage(str(row["stage"])),
            state=JobState(str(row["state"])),
            attempts=int(row["attempts"]),
            last_error=None if row["last_error"] is None else str(row["last_error"]),
            created_at=str(row["created_at"]),
            started_at=None if row["started_at"] is None else str(row["started_at"]),
            finished_at=None if row["finished_at"] is None else str(row["finished_at"]),
        )

    @staticmethod
    def _job_row(connection: sqlite3.Connection, job_id: int) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT jobs.id, jobs.project_id, pages.page_index, jobs.stage, jobs.state,
                   jobs.attempts, jobs.last_error, jobs.created_at,
                   jobs.started_at, jobs.finished_at
            FROM jobs
            LEFT JOIN pages ON pages.id = jobs.page_id
            WHERE jobs.id = ?
            """,
            (job_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown job: {job_id}")
        return cast(sqlite3.Row, row)

    def ensure_job(
        self,
        project_id: int,
        stage: JobStage,
        *,
        page_index: int | None = None,
    ) -> int:
        if stage.page_scoped and page_index is None:
            raise ValueError(f"{stage.value} is a page-scoped job stage")
        if not stage.page_scoped and page_index is not None:
            raise ValueError(f"{stage.value} is a project-scoped job stage")

        with self._connection() as connection:
            self._require_project(connection, project_id)
            page_id = (
                None if page_index is None else self._page_id(connection, project_id, page_index)
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO jobs(project_id, page_id, stage)
                VALUES (?, ?, ?)
                """,
                (project_id, page_id, stage.value),
            )
            row = connection.execute(
                """
                SELECT id FROM jobs
                WHERE project_id = ? AND stage = ? AND page_id IS ?
                """,
                (project_id, stage.value, page_id),
            ).fetchone()
            if row is None:
                raise RuntimeError("failed to create or resolve processing job")
            return int(row["id"])

    def load_job(self, job_id: int) -> JobRecord:
        with self._connection() as connection:
            return self._job_record(self._job_row(connection, job_id))

    def start_job(self, job_id: int) -> JobRecord:
        """Claim one job under a project-scoped, crash-released OS lock.

        If a process dies, the operating system drops its lock and a new process
        can reclaim the persisted ``running`` job; its attempt count is retained.
        """

        with self._ownership_guard:
            claimed = self.load_job(job_id)
            project_id = claimed.project_id
            page_index = claimed.page_index
            key = (project_id, page_index)
            if self._lock_key_conflicts(project_id, page_index):
                active_job_id = self._active_job_ids.get(key)
                if active_job_id is None:
                    active_job_id = next(
                        job_id_
                        for (locked_project, _), job_id_ in self._active_job_ids.items()
                        if locked_project == project_id
                    )
                raise JobAlreadyRunningError(f"this store already owns running job {active_job_id}")
            self._writer_locks[key] = self._acquire_project_writer_lock(project_id, page_index)
            try:
                with self._connection() as connection:
                    current = self._job_record(self._job_row(connection, job_id))
                    if current.state is JobState.SUCCEEDED:
                        raise ValueError("succeeded job cannot be started again")
                    if (
                        current.state is JobState.FAILED
                        and current.attempts > 0
                        and current.last_error
                    ):
                        # Migration captures existing failed jobs; this fallback
                        # also protects a legacy state restored outside migration.
                        connection.execute(
                            """INSERT OR IGNORE INTO job_attempt_history
                            (job_id, attempt, outcome, started_at, finished_at, error, origin)
                            VALUES (?, ?, 'failed', ?, ?, ?, 'legacy_snapshot')""",
                            (
                                job_id,
                                current.attempts,
                                current.started_at,
                                current.finished_at,
                                current.last_error,
                            ),
                        )
                    elif current.state is JobState.RUNNING and current.attempts > 0:
                        # Claiming the OS lock proves the previous owner no longer
                        # owns it; it does not establish why that attempt stopped.
                        connection.execute(
                            """INSERT INTO job_attempt_history
                            (job_id, attempt, outcome, started_at, error, origin)
                            VALUES (?, ?, 'interrupted', ?, NULL, 'observed')""",
                            (job_id, current.attempts, current.started_at),
                        )
                    connection.execute(
                        """
                        UPDATE jobs
                        SET state = 'running', attempts = attempts + 1, last_error = NULL,
                            started_at = CURRENT_TIMESTAMP, finished_at = NULL
                        WHERE id = ?
                        """,
                        (job_id,),
                    )
                    running = self._job_record(self._job_row(connection, job_id))
                self._active_job_ids[key] = job_id
                return running
            except BaseException:
                self._release_project_writer_lock(project_id, page_index)
                raise

    def _lock_key_conflicts(self, project_id: int, page_index: int | None) -> bool:
        """A book-level lock (page None) conflicts with every page of the project."""
        if page_index is None:
            return any(locked_project == project_id for locked_project, _ in self._writer_locks)
        return (project_id, None) in self._writer_locks or (
            project_id,
            page_index,
        ) in self._writer_locks

    def _require_job_owner(self, job_id: int, project_id: int, page_index: int | None) -> None:
        key = (project_id, page_index)
        if key not in self._writer_locks or self._active_job_ids.get(key) != job_id:
            raise JobOwnershipError(f"this store does not own running job {job_id}")

    def complete_job(self, job_id: int) -> JobRecord:
        with self._ownership_guard:
            with self._connection() as connection:
                current = self._job_record(self._job_row(connection, job_id))
                if current.state is not JobState.RUNNING:
                    raise ValueError("job must be running before it can succeed")
                self._require_job_owner(job_id, current.project_id, current.page_index)
                connection.execute(
                    """
                    UPDATE jobs
                    SET state = 'succeeded', finished_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (job_id,),
                )
                completed = self._job_record(self._job_row(connection, job_id))
            self._release_project_writer_lock(current.project_id, current.page_index)
            return completed

    def reopen_job(self, job_id: int, reason: str) -> JobRecord:
        """Return a succeeded job to pending so its stage can run again.

        Needed when the job's own record says a stage succeeded but the evidence
        it should have produced is missing or was overwritten — a restored
        backup, a deleted asset directory, or settings the operator deliberately
        changed. The reason is preserved so the re-run is explainable.
        """

        reason = reason.strip()
        if not reason:
            raise ValueError("reopen reason must not be blank")
        with self._connection() as connection:
            current = self._job_record(self._job_row(connection, job_id))
            if current.state is not JobState.SUCCEEDED:
                raise ValueError("only a succeeded job can be reopened")
            connection.execute(
                """
                UPDATE jobs
                SET state = 'pending', last_error = ?, finished_at = NULL
                WHERE id = ?
                """,
                (reason, job_id),
            )
            return self._job_record(self._job_row(connection, job_id))

    def fail_job(self, job_id: int, error: str) -> JobRecord:
        error = error.strip()
        if not error:
            raise ValueError("job failure error must not be blank")
        with self._ownership_guard:
            with self._connection() as connection:
                current = self._job_record(self._job_row(connection, job_id))
                if current.state is not JobState.RUNNING:
                    raise ValueError("job must be running before it can fail")
                self._require_job_owner(job_id, current.project_id, current.page_index)
                connection.execute(
                    """
                    UPDATE jobs
                    SET state = 'failed', last_error = ?, finished_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (error, job_id),
                )
                failed = self._job_record(self._job_row(connection, job_id))
                connection.execute(
                    """INSERT INTO job_attempt_history
                    (job_id, attempt, outcome, started_at, finished_at, error, origin)
                    VALUES (?, ?, 'failed', ?, ?, ?, 'observed')""",
                    (job_id, failed.attempts, failed.started_at, failed.finished_at, error),
                )
            self._release_project_writer_lock(current.project_id, current.page_index)
            return failed

    def list_resumable_jobs(self, project_id: int) -> tuple[JobRecord, ...]:
        with self._connection() as connection:
            self._require_project(connection, project_id)
            rows = connection.execute(
                """
                SELECT jobs.id, jobs.project_id, pages.page_index, jobs.stage, jobs.state,
                       jobs.attempts, jobs.last_error, jobs.created_at,
                       jobs.started_at, jobs.finished_at
                FROM jobs
                LEFT JOIN pages ON pages.id = jobs.page_id
                WHERE jobs.project_id = ?
                  AND jobs.state IN ('pending', 'running', 'failed')
                ORDER BY jobs.id
                """,
                (project_id,),
            ).fetchall()
            return tuple(self._job_record(row) for row in rows)

    def list_jobs(self, project_id: int) -> tuple[JobRecord, ...]:
        """Return every processing job for a project, in creation order."""

        with self._connection() as connection:
            self._require_project(connection, project_id)
            rows = connection.execute(
                """
                SELECT jobs.id, jobs.project_id, pages.page_index, jobs.stage, jobs.state,
                       jobs.attempts, jobs.last_error, jobs.created_at,
                       jobs.started_at, jobs.finished_at
                FROM jobs
                LEFT JOIN pages ON pages.id = jobs.page_id
                WHERE jobs.project_id = ?
                ORDER BY jobs.id
                """,
                (project_id,),
            ).fetchall()
            return tuple(self._job_record(row) for row in rows)

    def record_source_page_count(self, job_id: int, source_sha256: str, page_count: int) -> None:
        """Record immutable extent from a caller-verified source snapshot.

        Running imports must be owned by this store; completed historical
        imports can be backfilled only after validating their full page set.
        The supplied digest must be the project's recorded source identity.
        """
        if isinstance(page_count, bool) or not isinstance(page_count, int) or page_count < 1:
            raise ValueError("source page count must be a positive integer")
        if not source_sha256:
            raise ValueError("source digest is required")
        with self._ownership_guard:
            job = self.load_job(job_id)
            if job.stage is not JobStage.IMPORT:
                raise ValueError("source extent requires an import job")
            temporary_lock: BinaryIO | None = None
            if job.state is JobState.RUNNING:
                self._require_job_owner(job_id, job.project_id, None)
            elif job.state is JobState.SUCCEEDED:
                if self._lock_key_conflicts(job.project_id, None):
                    raise JobAlreadyRunningError("project is being processed")
                temporary_lock = self._acquire_project_writer_lock(job.project_id)
            else:
                raise ValueError("source extent requires a running or completed import")
            try:
                with self._connection() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    current = self._job_record(self._job_row(connection, job_id))
                    if current.state != job.state:
                        raise ValueError("import job changed while recording source extent")
                    project = connection.execute(
                        "SELECT source_sha256 FROM projects WHERE id = ?", (job.project_id,)
                    ).fetchone()
                    if project is None or project["source_sha256"] != source_sha256:
                        raise ValueError("source digest does not match project")
                    existing = connection.execute(
                        "SELECT source_sha256, page_count FROM source_extent WHERE project_id = ?",
                        (job.project_id,),
                    ).fetchone()
                    if existing is not None:
                        if (
                            existing["source_sha256"] != source_sha256
                            or existing["page_count"] != page_count
                        ):
                            raise ValueError(
                                "recorded source extent differs; restore a verified backup"
                            )
                        return
                    indexes = [
                        int(row[0])
                        for row in connection.execute(
                            "SELECT page_index FROM pages WHERE project_id = ? ORDER BY page_index",
                            (job.project_id,),
                        )
                    ]
                    if any(index >= page_count for index in indexes):
                        raise ValueError("imported pages exceed source extent")
                    if current.state is JobState.SUCCEEDED and (
                        len(indexes) != page_count
                        or any(index != position for position, index in enumerate(indexes))
                    ):
                        raise ValueError("completed import does not match the source page count")
                    connection.execute(
                        "INSERT INTO source_extent(project_id, source_sha256, page_count) VALUES (?, ?, ?)",
                        (job.project_id, source_sha256, page_count),
                    )
            finally:
                if temporary_lock is not None:
                    temporary_lock.close()

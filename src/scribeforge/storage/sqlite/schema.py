"""SQLite schema creation and incremental migrations (v1 through v24)."""

from __future__ import annotations

import sqlite3

from ._base import _SQLiteStoreBase


class _SchemaMixin(_SQLiteStoreBase):
    def initialize(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > self.SCHEMA_VERSION:
                raise RuntimeError(f"unsupported database schema version: {version}")
            self._create_v1(connection)
            if version < 1:
                connection.execute("PRAGMA user_version = 1")
            if version < 2:
                self._create_v2(connection)
                connection.execute("PRAGMA user_version = 2")
            if version < 3:
                self._create_v3(connection)
                connection.execute("PRAGMA user_version = 3")
            if version < 4:
                self._create_v4(connection)
                connection.execute("PRAGMA user_version = 4")
            if version < 5:
                self._create_v5(connection)
                connection.execute("PRAGMA user_version = 5")
            if version < 6:
                self._create_v6(connection)
                connection.execute("PRAGMA user_version = 6")
            if version < 7:
                self._create_v7(connection)
                connection.execute("PRAGMA user_version = 7")
            if version < 8:
                self._create_v8(connection)
                connection.execute("PRAGMA user_version = 8")
            if version < 9:
                self._create_v9(connection)
                connection.execute("PRAGMA user_version = 9")
            if version < 10:
                self._create_v10(connection)
                connection.execute("PRAGMA user_version = 10")
            if version < 11:
                self._create_v11(connection)
                connection.execute("PRAGMA user_version = 11")
            if version < 12:
                self._create_v12(connection)
                connection.execute("PRAGMA user_version = 12")
            if version < 13:
                connection.execute("""CREATE TABLE IF NOT EXISTS ocr_input_frames (
                    run_id INTEGER PRIMARY KEY REFERENCES engine_runs(id) ON DELETE RESTRICT,
                    kind TEXT NOT NULL CHECK(kind IN ('original', 'preprocessed')),
                    sha256 TEXT NOT NULL CHECK(length(sha256) = 64),
                    width INTEGER NOT NULL CHECK(width > 0),
                    height INTEGER NOT NULL CHECK(height > 0)
                )""")
                connection.execute("PRAGMA user_version = 13")
            if version < 14:
                connection.execute("""CREATE TABLE IF NOT EXISTS crop_input_evidence (
                    id INTEGER PRIMARY KEY,
                    ocr_run_id INTEGER UNIQUE REFERENCES engine_runs(id),
                    vlm_review_id INTEGER UNIQUE REFERENCES vlm_reviews(id),
                    verification_id INTEGER NOT NULL REFERENCES verification_runs(id),
                    pair_index INTEGER NOT NULL CHECK(pair_index >= 0),
                    frame_sha256 TEXT NOT NULL CHECK(length(frame_sha256) = 64),
                    crop_sha256 TEXT NOT NULL CHECK(length(crop_sha256) = 64),
                    crop_path TEXT NOT NULL,
                    x INTEGER NOT NULL CHECK(x >= 0), y INTEGER NOT NULL CHECK(y >= 0),
                    width INTEGER NOT NULL CHECK(width > 0), height INTEGER NOT NULL CHECK(height > 0),
                    scale INTEGER NOT NULL CHECK(scale > 0),
                    CHECK((ocr_run_id IS NULL) != (vlm_review_id IS NULL))
                )""")
                connection.execute("PRAGMA user_version = 14")
            if version < 15:
                self._create_v15(connection)
                connection.execute("PRAGMA user_version = 15")

            if version < 16:
                connection.execute("""
                    CREATE TABLE IF NOT EXISTS page_confirmation_evidence (
                        confirmation_id INTEGER PRIMARY KEY REFERENCES page_confirmations(id),
                        verification_id INTEGER NOT NULL REFERENCES verification_runs(id),
                        raster_sha256 TEXT NOT NULL CHECK(length(raster_sha256) = 64)
                    )
                    """)
                connection.execute("PRAGMA user_version = 16")

            if version < 17:
                self._migrate_v17(connection)
            if version < 18:
                self._migrate_v18(connection)
            if version < 19:
                self._migrate_v19(connection)
            if version < 20:
                self._migrate_v20(connection)
            if version < 21:
                self._migrate_v21(connection)
            if version < 22:
                self._migrate_v22(connection)
            if version < 23:
                self._migrate_v23(connection)
            if version < 24:
                self._migrate_v24(connection)
            if version < 25:
                self._migrate_v25(connection)

    @staticmethod
    def _migrate_v25(connection: sqlite3.Connection) -> None:
        """Add project_ignore_regions and ignore_region_audit_log tables (#321)."""

        from .ignore_regions import migrate_ignore_regions_v25

        connection.execute("SAVEPOINT ignore_regions_v25")
        try:
            migrate_ignore_regions_v25(connection)
            connection.execute("PRAGMA user_version = 25")
        except Exception:
            connection.execute("ROLLBACK TO ignore_regions_v25")
            connection.execute("RELEASE ignore_regions_v25")
            raise
        connection.execute("RELEASE ignore_regions_v25")

    @staticmethod
    def _migrate_v24(connection: sqlite3.Connection) -> None:
        """Add append-only agent_escalations table for AI-to-human handoff."""

        from .adjudication_escalations import migrate_adjudication_v24

        connection.execute("SAVEPOINT autonomous_adjudication_v24")
        try:
            migrate_adjudication_v24(connection)
            connection.execute("PRAGMA user_version = 24")
        except Exception:
            connection.execute("ROLLBACK TO autonomous_adjudication_v24")
            connection.execute("RELEASE autonomous_adjudication_v24")
            raise
        connection.execute("RELEASE autonomous_adjudication_v24")

    @staticmethod
    def _migrate_v23(connection: sqlite3.Connection) -> None:
        """Enforce single active spot-check feedback per decision without deleting history."""

        from .adjudication_calibration import migrate_adjudication_v23

        connection.execute("SAVEPOINT autonomous_adjudication_v23")
        try:
            migrate_adjudication_v23(connection)
            connection.execute("PRAGMA user_version = 23")
        except Exception:
            connection.execute("ROLLBACK TO autonomous_adjudication_v23")
            connection.execute("RELEASE autonomous_adjudication_v23")
            raise
        connection.execute("RELEASE autonomous_adjudication_v23")

    @staticmethod
    def _migrate_v22(connection: sqlite3.Connection) -> None:
        """Add append-only autonomous visual adjudication engine tables.

        All tables are strictly additive and leave historical OCR evidence and
        decision rows untouched. ``decision_rollbacks`` records append-only
        reversals so rolled-back agent decisions are excluded from active latest
        queries while preserving the full audit log.
        """

        from .adjudication_engine import V22_ADJUDICATION_DDL

        connection.execute("SAVEPOINT autonomous_adjudication_v22")
        try:
            for statement in V22_ADJUDICATION_DDL:
                connection.execute(statement)
            connection.execute("PRAGMA user_version = 22")
        except Exception:
            connection.execute("ROLLBACK TO autonomous_adjudication_v22")
            connection.execute("RELEASE autonomous_adjudication_v22")
            raise
        connection.execute("RELEASE autonomous_adjudication_v22")

    @staticmethod
    def _migrate_v21(connection: sqlite3.Connection) -> None:
        """Retain optional worker diagnostics and source-evidence metadata.

        Canonical OCR lines/blocks remain unchanged. The JSON column keeps
        original engine labels, bboxes, reading order, source paths, structured
        diagnostics, and raw unsupported content together with the run that
        produced them. Historical rows remain NULL rather than inventing evidence.
        """

        connection.execute("SAVEPOINT worker_evidence_v21")
        try:
            columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(engine_runs)")}
            if "raw_evidence_json" not in columns:
                connection.execute("ALTER TABLE engine_runs ADD COLUMN raw_evidence_json TEXT")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS ocr_parse_failures (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE RESTRICT,
                    engine TEXT NOT NULL,
                    job_id INTEGER,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    error_type TEXT NOT NULL,
                    error_message TEXT NOT NULL,
                    error_path TEXT,
                    traceback TEXT,
                    parser_version TEXT,
                    source_sha256 TEXT,
                    source_bytes INTEGER,
                    source_json TEXT,
                    diagnostics_json TEXT NOT NULL DEFAULT '[]',
                    evidence_json TEXT
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_ocr_parse_failures_page "
                "ON ocr_parse_failures(page_id, id)"
            )
            connection.execute("PRAGMA user_version = 21")
        except Exception:
            connection.execute("ROLLBACK TO worker_evidence_v21")
            connection.execute("RELEASE worker_evidence_v21")
            raise
        connection.execute("RELEASE worker_evidence_v21")

    @staticmethod
    def _migrate_v20(connection: sqlite3.Connection) -> None:
        """Record human-confirmed inline illustrations without copying rasters.

        The crop bytes are stored with the confirmation so export embeds exactly
        what the reviewer approved. The source digest, OCR observation and
        aligned-pair anchor are re-checked against the latest verification at
        assembly time; older releases cannot open schema v20 stores.
        """
        connection.execute("SAVEPOINT figure_confirmations_v20")
        try:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS figure_confirmations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE RESTRICT,
                    verification_id INTEGER NOT NULL REFERENCES verification_runs(id),
                    run_id INTEGER NOT NULL REFERENCES engine_runs(id),
                    block_index INTEGER NOT NULL CHECK(block_index >= 0),
                    box_x REAL NOT NULL,
                    box_y REAL NOT NULL,
                    box_width REAL NOT NULL,
                    box_height REAL NOT NULL,
                    source_sha256 TEXT NOT NULL CHECK(length(source_sha256) = 64),
                    crop_sha256 TEXT NOT NULL CHECK(length(crop_sha256) = 64),
                    crop_png BLOB NOT NULL,
                    anchor_pair_index INTEGER NOT NULL CHECK(anchor_pair_index >= 0),
                    caption TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    CHECK(box_x >= 0 AND box_y >= 0 AND box_width > 0 AND box_height > 0),
                    CHECK(box_x + box_width <= 1 AND box_y + box_height <= 1),
                    CHECK(length(reason) BETWEEN 1 AND 1000),
                    CHECK(length(caption) <= 1000),
                    CHECK(length(crop_png) > 0 AND length(crop_png) <= 33554432)
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_figure_confirmations_page
                    ON figure_confirmations(page_id, id)
                """
            )
            connection.execute("PRAGMA user_version = 20")
        except Exception:
            connection.execute("ROLLBACK TO figure_confirmations_v20")
            connection.execute("RELEASE figure_confirmations_v20")
            raise
        connection.execute("RELEASE figure_confirmations_v20")

    @staticmethod
    def _migrate_v19(connection: sqlite3.Connection) -> None:
        """Keep current legacy failures without inventing prior attempts."""
        connection.execute("SAVEPOINT job_history_v19")
        try:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS job_attempt_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
                    attempt INTEGER NOT NULL CHECK(attempt > 0),
                    outcome TEXT NOT NULL CHECK(outcome IN ('failed', 'interrupted')),
                    started_at TEXT,
                    finished_at TEXT,
                    error TEXT,
                    origin TEXT NOT NULL CHECK(origin IN ('observed', 'legacy_snapshot')),
                    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(job_id, attempt),
                    CHECK((outcome = 'failed' AND error IS NOT NULL AND length(error) > 0)
                       OR (outcome = 'interrupted' AND error IS NULL))
                )
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS idx_job_history_job_id
                    ON job_attempt_history(job_id, id DESC)
            """)
            connection.execute("""
                INSERT OR IGNORE INTO job_attempt_history
                    (job_id, attempt, outcome, started_at, finished_at, error, origin)
                SELECT id, attempts, 'failed', started_at, finished_at, last_error, 'legacy_snapshot'
                FROM jobs WHERE state = 'failed' AND attempts > 0
                    AND last_error IS NOT NULL AND length(last_error) > 0
            """)
            connection.execute("PRAGMA user_version = 19")
        except Exception:
            connection.execute("ROLLBACK TO job_history_v19")
            connection.execute("RELEASE job_history_v19")
            raise
        connection.execute("RELEASE job_history_v19")

    @staticmethod
    def _migrate_v18(connection: sqlite3.Connection) -> None:
        """Add source extent without guessing counts for existing projects."""
        connection.execute("SAVEPOINT source_extent_v18")
        try:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS source_extent (
                    project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE RESTRICT,
                    source_sha256 TEXT NOT NULL,
                    page_count INTEGER NOT NULL CHECK(page_count > 0),
                    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
            connection.execute("PRAGMA user_version = 18")
        except Exception:
            connection.execute("ROLLBACK TO source_extent_v18")
            connection.execute("RELEASE source_extent_v18")
            raise
        connection.execute("RELEASE source_extent_v18")

    @staticmethod
    def _migrate_v17(connection: sqlite3.Connection) -> None:
        """Allow structural regions with no associated OCR text lines.

        Existing block IDs and their ordering survive unchanged. Use a savepoint
        (not executescript, which commits implicitly) so a failed copy or rename
        never leaves a half-migrated table or advances the schema version.
        """
        connection.execute("SAVEPOINT migrate_ocr_blocks_v17")
        try:
            previous_sequence = connection.execute(
                "SELECT seq FROM sqlite_sequence WHERE name = 'ocr_blocks'"
            ).fetchone()
            connection.execute("""
                CREATE TABLE ocr_blocks_v17 (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL REFERENCES engine_runs(id) ON DELETE RESTRICT,
                    block_index INTEGER NOT NULL CHECK(block_index >= 0),
                    block_type TEXT NOT NULL,
                    x REAL NOT NULL, y REAL NOT NULL,
                    width REAL NOT NULL, height REAL NOT NULL,
                    line_start INTEGER NOT NULL CHECK(line_start >= 0),
                    line_end INTEGER NOT NULL CHECK(line_end >= line_start),
                    UNIQUE(run_id, block_index)
                )
            """)
            connection.execute("""
                INSERT INTO ocr_blocks_v17
                    (id, run_id, block_index, block_type, x, y, width, height,
                     line_start, line_end)
                SELECT id, run_id, block_index, block_type, x, y, width, height,
                       line_start, line_end FROM ocr_blocks
            """)
            connection.execute("DROP TABLE ocr_blocks")
            connection.execute("ALTER TABLE ocr_blocks_v17 RENAME TO ocr_blocks")
            if previous_sequence is not None:
                current = connection.execute(
                    "SELECT seq FROM sqlite_sequence WHERE name = 'ocr_blocks'"
                ).fetchone()
                if current is None:
                    connection.execute(
                        "INSERT INTO sqlite_sequence(name, seq) VALUES ('ocr_blocks', ?)",
                        (previous_sequence[0],),
                    )
                elif current[0] < previous_sequence[0]:
                    connection.execute(
                        "UPDATE sqlite_sequence SET seq = ? WHERE name = 'ocr_blocks'",
                        (previous_sequence[0],),
                    )
            connection.execute("CREATE INDEX idx_ocr_blocks_run ON ocr_blocks(run_id, block_index)")
            connection.execute("PRAGMA user_version = 17")
        except Exception:
            connection.execute("ROLLBACK TO migrate_ocr_blocks_v17")
            connection.execute("RELEASE migrate_ocr_blocks_v17")
            raise
        connection.execute("RELEASE migrate_ocr_blocks_v17")

    @staticmethod
    def _create_v15(connection: sqlite3.Connection) -> None:
        """Add multi-line and ambiguous alignment evidence without rebinding v14.

        The old scalar columns and pair indexes stay untouched.  Migration only
        backfills one member row for each known non-NULL scalar, so an old 1:1
        pair and every decision that cites it retain exactly their old identity.
        Ambiguity alternatives are new evidence and are never inferred for old
        records during upgrade.
        """

        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS alignment_line_members (
                alignment_id INTEGER NOT NULL
                    REFERENCES alignments(id) ON DELETE RESTRICT,
                side TEXT NOT NULL CHECK(side IN ('primary', 'secondary')),
                member_index INTEGER NOT NULL CHECK(member_index >= 0),
                line_index INTEGER NOT NULL CHECK(line_index >= 0),
                UNIQUE(alignment_id, side, member_index),
                UNIQUE(alignment_id, side, line_index)
            );

            CREATE TABLE IF NOT EXISTS alignment_ambiguities (
                alignment_id INTEGER PRIMARY KEY
                    REFERENCES alignments(id) ON DELETE RESTRICT,
                reason TEXT NOT NULL,
                score_margin REAL NOT NULL CHECK(score_margin >= 0)
            );

            CREATE TABLE IF NOT EXISTS alignment_alternatives (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alignment_id INTEGER NOT NULL
                    REFERENCES alignment_ambiguities(alignment_id) ON DELETE RESTRICT,
                alternative_index INTEGER NOT NULL CHECK(alternative_index >= 0),
                score REAL NOT NULL,
                text_similarity REAL NOT NULL,
                cross_axis_distance REAL NOT NULL,
                UNIQUE(alignment_id, alternative_index)
            );

            CREATE TABLE IF NOT EXISTS alignment_alternative_members (
                alternative_id INTEGER NOT NULL
                    REFERENCES alignment_alternatives(id) ON DELETE RESTRICT,
                side TEXT NOT NULL CHECK(side IN ('primary', 'secondary')),
                member_index INTEGER NOT NULL CHECK(member_index >= 0),
                line_index INTEGER NOT NULL CHECK(line_index >= 0),
                UNIQUE(alternative_id, side, member_index),
                UNIQUE(alternative_id, side, line_index)
            );

            CREATE INDEX IF NOT EXISTS idx_alignment_members_alignment
                ON alignment_line_members(alignment_id, side, member_index);
            CREATE INDEX IF NOT EXISTS idx_alignment_alternatives_alignment
                ON alignment_alternatives(alignment_id, alternative_index);

            INSERT OR IGNORE INTO alignment_line_members(
                alignment_id, side, member_index, line_index
            )
            SELECT id, 'primary', 0, primary_line_index
            FROM alignments WHERE primary_line_index IS NOT NULL;
            INSERT OR IGNORE INTO alignment_line_members(
                alignment_id, side, member_index, line_index
            )
            SELECT id, 'secondary', 0, secondary_line_index
            FROM alignments WHERE secondary_line_index IS NOT NULL;
            """
        )

    @staticmethod
    def _create_v11(connection: sqlite3.Connection) -> None:
        """Record the digest of each rendered page image.

        Until v11 the store only knew where a page's raster lived and how big it
        was. It never recorded *what was in it*, so a replaced or re-rendered page
        could pass every check while no longer being the image anyone verified.
        v11 adds per-page SHA-256, byte size, render parameters and an evidence
        version, all written at import time and never overwritten by repair.

        Columns are nullable so projects imported before v11 keep opening: a NULL
        digest means "evidence from before v11", reported by the audit, not an
        error. ``scribeforge rehash-pages`` fills the gap.
        """

        connection.executescript(
            """
            ALTER TABLE pages ADD COLUMN page_asset_sha256 TEXT;
            ALTER TABLE pages ADD COLUMN page_asset_byte_size INTEGER CHECK(
                page_asset_byte_size IS NULL OR page_asset_byte_size > 0
            );
            ALTER TABLE pages ADD COLUMN page_asset_parameters_json TEXT;
            ALTER TABLE pages ADD COLUMN page_asset_version INTEGER CHECK(
                page_asset_version IS NULL OR page_asset_version > 0
            );
            """
        )

    @staticmethod
    def _create_v12(connection: sqlite3.Connection) -> None:
        """Persist whether each OCR line's worker reported token data.

        Existing v11 rows with token records are known to contain token evidence.
        A line with no token rows remains unknown: older schemas collapsed a
        missing token field and an explicit empty list, so migration must not
        invent certainty for those rows.
        """

        connection.executescript(
            """
            ALTER TABLE ocr_lines ADD COLUMN tokens_reported INTEGER NOT NULL
                DEFAULT 0 CHECK(tokens_reported IN (0, 1));
            UPDATE ocr_lines
            SET tokens_reported = 1
            WHERE EXISTS (
                SELECT 1 FROM ocr_tokens WHERE ocr_tokens.line_id = ocr_lines.id
            );
            """
        )

    @staticmethod
    def _create_v1(connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                source_uri TEXT NOT NULL,
                source_sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS pages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
                page_index INTEGER NOT NULL CHECK(page_index >= 0),
                source_image TEXT NOT NULL,
                width INTEGER NOT NULL CHECK(width > 0),
                height INTEGER NOT NULL CHECK(height > 0),
                UNIQUE(project_id, page_index)
            );

            CREATE TABLE IF NOT EXISTS engine_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE RESTRICT,
                engine TEXT NOT NULL,
                engine_version TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS ocr_lines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL REFERENCES engine_runs(id) ON DELETE RESTRICT,
                line_index INTEGER NOT NULL CHECK(line_index >= 0),
                text TEXT NOT NULL,
                x REAL NOT NULL,
                y REAL NOT NULL,
                width REAL NOT NULL,
                height REAL NOT NULL,
                UNIQUE(run_id, line_index)
            );

            CREATE TABLE IF NOT EXISTS ocr_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                line_id INTEGER NOT NULL REFERENCES ocr_lines(id) ON DELETE RESTRICT,
                token_index INTEGER NOT NULL CHECK(token_index >= 0),
                text TEXT NOT NULL,
                confidence REAL,
                x REAL NOT NULL,
                y REAL NOT NULL,
                width REAL NOT NULL,
                height REAL NOT NULL,
                UNIQUE(line_id, token_index)
            );

            CREATE TABLE IF NOT EXISTS decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE RESTRICT,
                pair_index INTEGER NOT NULL CHECK(pair_index >= 0),
                selected_text TEXT NOT NULL,
                actor TEXT NOT NULL CHECK(actor IN ('automatic', 'vlm', 'human')),
                evidence_refs_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_engine_runs_page ON engine_runs(page_id);
            CREATE INDEX IF NOT EXISTS idx_decisions_page_pair
                ON decisions(page_id, pair_index, id);
            """
        )

    @staticmethod
    def _create_v2(connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS verification_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE RESTRICT,
                primary_run_id INTEGER NOT NULL
                    REFERENCES engine_runs(id) ON DELETE RESTRICT,
                secondary_run_id INTEGER NOT NULL
                    REFERENCES engine_runs(id) ON DELETE RESTRICT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS alignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                verification_run_id INTEGER NOT NULL
                    REFERENCES verification_runs(id) ON DELETE RESTRICT,
                pair_index INTEGER NOT NULL CHECK(pair_index >= 0),
                primary_line_index INTEGER,
                secondary_line_index INTEGER,
                text_similarity REAL NOT NULL,
                vertical_distance REAL,
                UNIQUE(verification_run_id, pair_index)
            );

            CREATE TABLE IF NOT EXISTS alignment_conflicts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alignment_id INTEGER NOT NULL REFERENCES alignments(id) ON DELETE RESTRICT,
                conflict_index INTEGER NOT NULL CHECK(conflict_index >= 0),
                kind TEXT NOT NULL,
                primary_text TEXT NOT NULL,
                secondary_text TEXT NOT NULL,
                primary_start INTEGER NOT NULL,
                primary_end INTEGER NOT NULL,
                secondary_start INTEGER NOT NULL,
                secondary_end INTEGER NOT NULL,
                UNIQUE(alignment_id, conflict_index)
            );

            CREATE TABLE IF NOT EXISTS risks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alignment_id INTEGER NOT NULL UNIQUE
                    REFERENCES alignments(id) ON DELETE RESTRICT,
                score REAL NOT NULL CHECK(score >= 0 AND score <= 1),
                reasons_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS review_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alignment_id INTEGER NOT NULL REFERENCES alignments(id) ON DELETE RESTRICT,
                score REAL NOT NULL CHECK(score >= 0 AND score <= 1),
                reasons_json TEXT NOT NULL,
                crop_x REAL NOT NULL,
                crop_y REAL NOT NULL,
                crop_width REAL NOT NULL,
                crop_height REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_verification_runs_page
                ON verification_runs(page_id, id);
            CREATE INDEX IF NOT EXISTS idx_review_candidates_alignment
                ON review_candidates(alignment_id, id);
            """
        )

    @staticmethod
    def _create_v3(connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS vlm_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_candidate_id INTEGER NOT NULL
                    REFERENCES review_candidates(id) ON DELETE RESTRICT,
                model TEXT NOT NULL,
                model_version TEXT NOT NULL,
                text TEXT NOT NULL,
                uncertain INTEGER NOT NULL CHECK(uncertain IN (0, 1)),
                crop_path TEXT NOT NULL,
                crop_sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_vlm_reviews_candidate
                ON vlm_reviews(review_candidate_id, id);
            """
        )

    @staticmethod
    def _create_v4(connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
                page_id INTEGER REFERENCES pages(id) ON DELETE RESTRICT,
                stage TEXT NOT NULL CHECK(
                    stage IN ('import', 'primary_ocr', 'secondary_ocr', 'verify', 'vlm_review')
                ),
                state TEXT NOT NULL DEFAULT 'pending' CHECK(
                    state IN ('pending', 'running', 'succeeded', 'failed')
                ),
                attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
                last_error TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                started_at TEXT,
                finished_at TEXT,
                CHECK(
                    (stage = 'import' AND page_id IS NULL)
                    OR
                    (stage != 'import' AND page_id IS NOT NULL)
                )
            );

            CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_scope_stage
                ON jobs(project_id, stage, COALESCE(page_id, -1));
            CREATE INDEX IF NOT EXISTS idx_jobs_resumable
                ON jobs(project_id, state, id);
            """
        )

    @staticmethod
    def _create_v5(connection: sqlite3.Connection) -> None:
        """Add the preprocessing stage and its per-page evidence.

        SQLite cannot alter a CHECK constraint, and the v4 ``jobs.stage`` check
        lists every allowed stage literally. Adding ``preprocess`` therefore
        requires rebuilding the table: create the new shape, copy the rows,
        drop the old table, rename, and recreate the indexes.
        """

        connection.executescript(
            """
            CREATE TABLE jobs_v5 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
                page_id INTEGER REFERENCES pages(id) ON DELETE RESTRICT,
                stage TEXT NOT NULL CHECK(
                    stage IN (
                        'import', 'preprocess', 'primary_ocr',
                        'secondary_ocr', 'verify', 'vlm_review'
                    )
                ),
                state TEXT NOT NULL DEFAULT 'pending' CHECK(
                    state IN ('pending', 'running', 'succeeded', 'failed')
                ),
                attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
                last_error TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                started_at TEXT,
                finished_at TEXT,
                CHECK(
                    (stage = 'import' AND page_id IS NULL)
                    OR
                    (stage != 'import' AND page_id IS NOT NULL)
                )
            );

            INSERT INTO jobs_v5 (
                id, project_id, page_id, stage, state, attempts, last_error,
                created_at, started_at, finished_at
            )
            SELECT
                id, project_id, page_id, stage, state, attempts, last_error,
                created_at, started_at, finished_at
            FROM jobs;

            DROP TABLE jobs;
            ALTER TABLE jobs_v5 RENAME TO jobs;

            CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_scope_stage
                ON jobs(project_id, stage, COALESCE(page_id, -1));
            CREATE INDEX IF NOT EXISTS idx_jobs_resumable
                ON jobs(project_id, state, id);

            CREATE TABLE IF NOT EXISTS page_preprocess (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                page_id INTEGER NOT NULL UNIQUE
                    REFERENCES pages(id) ON DELETE RESTRICT,
                settings_json TEXT NOT NULL,
                applied_json TEXT NOT NULL,
                measured_skew_degrees REAL NOT NULL,
                output_image TEXT NOT NULL,
                output_sha256 TEXT NOT NULL,
                output_width INTEGER NOT NULL CHECK(output_width > 0),
                output_height INTEGER NOT NULL CHECK(output_height > 0),
                notes_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

    @staticmethod
    def _create_v6(connection: sqlite3.Connection) -> None:
        """Add page roles, printed page labels and the chapter tree.

        Printed page numbers are stored beside the physical ``page_index`` rather
        than replacing it: the physical index is what every OCR, risk and decision
        row references, while the printed label is what a reader or a citation
        uses. This book restarts its numbering per section, so a label needs the
        numbering run it belongs to in order to stay unambiguous.
        """

        connection.executescript(
            """
            ALTER TABLE engine_runs ADD COLUMN direction TEXT;
            ALTER TABLE ocr_lines ADD COLUMN confidence REAL;

            CREATE TABLE IF NOT EXISTS ocr_blocks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL REFERENCES engine_runs(id) ON DELETE RESTRICT,
                block_index INTEGER NOT NULL CHECK(block_index >= 0),
                block_type TEXT NOT NULL,
                x REAL NOT NULL,
                y REAL NOT NULL,
                width REAL NOT NULL,
                height REAL NOT NULL,
                line_start INTEGER NOT NULL CHECK(line_start >= 0),
                line_end INTEGER NOT NULL CHECK(line_end > line_start),
                UNIQUE(run_id, block_index)
            );

            CREATE INDEX IF NOT EXISTS idx_ocr_blocks_run
                ON ocr_blocks(run_id, block_index);

            CREATE TABLE IF NOT EXISTS page_structure (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                page_id INTEGER NOT NULL UNIQUE
                    REFERENCES pages(id) ON DELETE RESTRICT,
                role TEXT NOT NULL CHECK(
                    role IN (
                        'cover', 'front_matter', 'copyright', 'table_of_contents',
                        'body', 'plate', 'blank', 'back_matter', 'unknown'
                    )
                ),
                printed_label TEXT NOT NULL DEFAULT '',
                numbering_scheme TEXT NOT NULL DEFAULT 'none' CHECK(
                    numbering_scheme IN (
                        'none', 'arabic', 'roman_lower', 'roman_upper', 'cjk', 'unknown'
                    )
                ),
                sequence_number INTEGER CHECK(
                    sequence_number IS NULL OR sequence_number > 0
                ),
                sequence_ordinal INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                CHECK(
                    (numbering_scheme = 'none' AND printed_label = '')
                    OR (numbering_scheme != 'none' AND printed_label != '')
                )
            );

            CREATE TABLE IF NOT EXISTS chapters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
                ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
                level INTEGER NOT NULL CHECK(level >= 1),
                title TEXT NOT NULL CHECK(length(trim(title)) > 0),
                start_page_index INTEGER NOT NULL CHECK(start_page_index >= 0),
                printed_page TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(project_id, ordinal)
            );

            CREATE INDEX IF NOT EXISTS idx_chapters_project_start
                ON chapters(project_id, start_page_index, ordinal);
            """
        )

    @staticmethod
    def _create_v7(connection: sqlite3.Connection) -> None:
        """Record the reading direction an alignment was computed in.

        Direction changes the meaning of every stored pair: the same geometry
        aligned horizontally versus vertically pairs different lines. Without the
        direction on the verification run, a stored alignment cannot be
        interpreted (let alone reproduced) once a page's declared direction or a
        detection heuristic changes.
        """

        connection.executescript(
            """
            ALTER TABLE verification_runs ADD COLUMN direction TEXT;
            """
        )

    @staticmethod
    def _create_v8(connection: sqlite3.Connection) -> None:
        """Record what an OCR run actually read: a page, or one region of it.

        A repair round re-reads a single disputed line from an enlarged crop. That
        reading is evidence in its own right and must be storable without
        pretending it came from a whole page: a NULL scope means "the whole page",
        ``pair:<n>`` means the line of that aligned pair. Without it, re-reads are
        either thrown away (so consensus cannot cite them) or appended as fake
        page runs (so "the newest run for engine X" silently becomes a crop).
        """

        connection.executescript(
            """
            ALTER TABLE engine_runs ADD COLUMN scope TEXT;
            """
        )

    @staticmethod
    def _create_v10(connection: sqlite3.Connection) -> None:
        """Store the evidence behind a page role, and where a chapter title came from.

        ``page_structure.ink_ratio`` is the measurement that separates a blank leaf
        from a plate: textless pages carry no text either way, and only the raster
        says which one it is (issues #87 and #74).

        ``chapters.source`` records whether a title came from the book's own
        contents page (the author's list, anchored to a physical page) or from a
        heading found on one page. They are not equally strong evidence, and an
        export that mixes them should say which is which.
        """

        connection.executescript(
            """
            ALTER TABLE page_structure ADD COLUMN ink_ratio REAL CHECK(
                ink_ratio IS NULL OR (ink_ratio >= 0.0 AND ink_ratio <= 1.0)
            );
            ALTER TABLE chapters ADD COLUMN source TEXT NOT NULL DEFAULT 'heading' CHECK(
                source IN ('toc', 'heading', 'manual')
            );
            """
        )

    @staticmethod
    def _create_v9(connection: sqlite3.Connection) -> None:
        """Record the risk a decision was made under, and explicit blank pages.

        ``decisions.risk_score`` keeps the audit trail #75 asks for: two years later
        the question "why was this line accepted without a person?" is answered from
        the row itself, not from re-running heuristics that have since changed.

        ``page_confirmations`` exists because zero alignment pairs is ambiguous
        (#74): a blank leaf, an illustration, a crashed worker and a page the engines
        both failed to read all look identical in the OCR tables. The only way to
        tell them apart is to record that somebody (or a measurement) said so.
        """

        connection.executescript(
            """
            ALTER TABLE decisions ADD COLUMN risk_score REAL;
            ALTER TABLE decisions ADD COLUMN risk_reasons_json TEXT NOT NULL DEFAULT '[]';

            -- The two signals the acceptance gate reads. They are part of the risk
            -- assessment, so they belong with it rather than being recomputed from
            -- evidence a later heuristic change may interpret differently.
            ALTER TABLE risks ADD COLUMN min_confidence REAL;
            ALTER TABLE risks ADD COLUMN content_score REAL NOT NULL DEFAULT 0.0;

            CREATE TABLE IF NOT EXISTS page_confirmations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE RESTRICT,
                kind TEXT NOT NULL CHECK(kind IN ('blank', 'non_text')),
                actor TEXT NOT NULL CHECK(actor IN ('human', 'evidence')),
                reason TEXT NOT NULL CHECK(length(trim(reason)) > 0),
                ink_ratio REAL CHECK(ink_ratio IS NULL OR (ink_ratio >= 0 AND ink_ratio <= 1)),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_page_confirmations_page
                ON page_confirmations(page_id, id);
            """
        )

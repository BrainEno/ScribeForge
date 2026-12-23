"""Project and page asset repository operations for SQLiteStore."""

from __future__ import annotations

import json
from pathlib import Path

import scribeforge.storage.sqlite as _sqlite
from scribeforge.decision_bindings import inspect_latest_decisions
from scribeforge.domain.page_asset import (
    PAGE_ASSET_VERSION,
    PageAssetError,
    PageAssetEvidence,
    parse_page_asset_evidence,
)

from ._base import _SQLiteStoreBase
from .models import (
    PageRecord,
    ProjectRecord,
    _page_record,
)


class _ProjectRepositoryMixin(_SQLiteStoreBase):
    def create_project(self, title: str, source_uri: str, source_sha256: str) -> int:
        with self._connection() as connection:
            cursor = connection.execute(
                "INSERT INTO projects(title, source_uri, source_sha256) VALUES (?, ?, ?)",
                (title, source_uri, source_sha256),
            )
            return self._last_id(cursor)

    def list_projects(self) -> tuple[ProjectRecord, ...]:
        """Return every persisted project in creation order."""

        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT id, title, source_uri, source_sha256, created_at
                FROM projects
                ORDER BY id
                """
            ).fetchall()
            return tuple(
                ProjectRecord(
                    id=int(row["id"]),
                    title=str(row["title"]),
                    source_uri=str(row["source_uri"]),
                    source_sha256=str(row["source_sha256"]),
                    created_at=str(row["created_at"]),
                )
                for row in rows
            )

    def relink_project_source(
        self, project_id: int, source_uri: str, *, expected_sha256: str
    ) -> None:
        """Change only the source path when the stored content identity still matches."""
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE projects
                SET source_uri = ?
                WHERE id = ? AND source_sha256 = ?
                """,
                (source_uri, project_id, expected_sha256),
            )
            if cursor.rowcount != 1:
                raise ValueError(
                    "cannot relink source: project is missing or recorded SHA-256 changed"
                )

    def add_page(
        self,
        project_id: int,
        page_index: int,
        source_image: str,
        width: int,
        height: int,
        *,
        page_asset: PageAssetEvidence | None = None,
    ) -> int:
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO pages(
                    project_id, page_index, source_image, width, height,
                    page_asset_sha256, page_asset_byte_size,
                    page_asset_parameters_json, page_asset_version
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    page_index,
                    source_image,
                    width,
                    height,
                    page_asset.sha256 if page_asset is not None else None,
                    page_asset.byte_size if page_asset is not None else None,
                    (
                        json.dumps(page_asset.as_render_parameters(), sort_keys=True)
                        if page_asset is not None
                        else None
                    ),
                    page_asset.version if page_asset is not None else None,
                ),
            )
            return self._last_id(cursor)

    def rehash_page_asset(
        self, page_id: int, *, require_missing: bool = False
    ) -> PageAssetEvidence | None:
        """Re-measure one persisted page's raster and store its digest.

        Returns the newly recorded evidence, or None when the raster is missing
        (the caller decides whether that is an error). Never overwrites evidence
        that already exists: a changed page must not launder itself through here.
        ``require_missing`` rejects a digest another writer added since enumeration.
        """

        with self._connection() as connection:
            found = connection.execute(
                """
                SELECT source_image, page_asset_sha256, page_asset_byte_size,
                       page_asset_parameters_json, page_asset_version
                FROM pages
                WHERE id = ?
                """,
                (page_id,),
            ).fetchone()
        if found is None:
            return None
        if require_missing and found["page_asset_sha256"] is not None:
            raise PageAssetError(
                f"page {page_id} evidence changed during rehash; retry after audit"
            )
        existing = parse_page_asset_evidence(
            found["page_asset_sha256"],
            found["page_asset_byte_size"],
            found["page_asset_parameters_json"],
            found["page_asset_version"],
        )
        path = Path(str(found["source_image"])).expanduser()
        if not path.is_file():
            return None
        actual, byte_size = _sqlite._measure_page_asset(path)
        if byte_size == 0:
            raise PageAssetError(f"page {page_id} is empty; cannot record a page asset digest")
        measured = PageAssetEvidence(
            sha256=actual,
            byte_size=byte_size,
            render_parameters={},
            version=PAGE_ASSET_VERSION,
        )
        if existing is not None:
            if existing.sha256 != actual:
                raise PageAssetError(
                    f"page {page_id} does not match its recorded digest; "
                    "restore it from a verified backup instead of rehashing"
                )
            if existing.byte_size != byte_size:
                raise PageAssetError(
                    f"page {page_id} recorded evidence is incomplete or inconsistent"
                )
            return existing
        if _sqlite._measure_page_asset(path) != (actual, byte_size):
            raise PageAssetError(f"page {page_id} raster changed during rehash; retry after audit")
        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE pages
                SET page_asset_sha256 = ?, page_asset_byte_size = ?,
                    page_asset_parameters_json = ?, page_asset_version = ?
                WHERE id = ? AND page_asset_sha256 IS NULL
                  AND page_asset_byte_size IS NULL AND page_asset_parameters_json IS NULL
                  AND page_asset_version IS NULL AND source_image = ?
                """,
                (
                    actual,
                    byte_size,
                    json.dumps({}, sort_keys=True),
                    PAGE_ASSET_VERSION,
                    page_id,
                    found["source_image"],
                ),
            )
            if cursor.rowcount != 1:
                raise PageAssetError(
                    f"page {page_id} evidence or source path changed during rehash; retry after audit"
                )
        return measured

    def rehash_missing_page_assets(self) -> tuple[int, int]:
        """Re-measure every page whose raster digest was never recorded.

        Returns ``(rehashed, missing)``: the number of pages that got a digest
        back, and the number whose raster file is no longer on disk. Existing
        digests are never overwritten.
        """

        rehashed = 0
        missing = 0
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT id, source_image FROM pages
                WHERE page_asset_sha256 IS NULL
                ORDER BY id
                """
            ).fetchall()
        for row in rows:
            page_id = int(row["id"])
            evidence = self.rehash_page_asset(page_id, require_missing=True)
            if evidence is None:
                missing += 1
            else:
                rehashed += 1
        return rehashed, missing

    def imported_page_indexes(self, project_id: int) -> frozenset[int]:
        """Return the page indexes already materialized for a project."""

        with self._connection() as connection:
            self._require_project(connection, project_id)
            rows = connection.execute(
                "SELECT page_index FROM pages WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            return frozenset(int(row["page_index"]) for row in rows)

    def source_page_count(self, project_id: int) -> int | None:
        """Return verified source extent, or None for a legacy/unknown project.

        Read-only callers may inspect pre-v18 stores without migrating them.
        An extent bound to a different project digest is an integrity error.
        """
        with self._connection() as connection:
            self._require_project(connection, project_id)
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > self.SCHEMA_VERSION:
                raise RuntimeError(f"unsupported database schema version: {version}")
            if version < 18:
                return None
            row = connection.execute(
                """SELECT e.page_count, e.source_sha256, p.source_sha256 AS current_sha256
                   FROM source_extent e JOIN projects p ON p.id = e.project_id
                   WHERE e.project_id = ?""",
                (project_id,),
            ).fetchone()
            if row is None:
                return None
            if row["source_sha256"] != row["current_sha256"]:
                raise ValueError("source extent digest does not match project source")
            count = int(row["page_count"])
            if count < 1:
                raise ValueError("invalid stored source page count")
            return count

    def list_pages(self, project_id: int) -> tuple[PageRecord, ...]:
        """Return persisted page evidence ordered by page index."""

        with self._connection() as connection:
            self._require_project(connection, project_id)
            rows = connection.execute(
                """
                SELECT id, project_id, page_index, source_image, width, height,
                       page_asset_sha256, page_asset_byte_size,
                       page_asset_parameters_json, page_asset_version
                FROM pages
                WHERE project_id = ?
                ORDER BY page_index
                """,
                (project_id,),
            ).fetchall()
            return tuple(_page_record(row) for row in rows)

    def latest_engine_run(self, project_id: int, page_index: int, engine: str) -> int:
        """Resolve the newest whole-page OCR run for one engine on one page.

        Region re-reads (repair rounds) are deliberately excluded. They are stored
        as runs of the same page, but their boxes are crop-local and their text is
        one line: if one of them could win here, "the newest reading of this page"
        would silently become a single line of a single crop, and every consumer —
        alignment, furniture detection, assembly — would read a fragment as a page.
        """

        with self._connection() as connection:
            self._require_project(connection, project_id)
            row = connection.execute(
                """
                SELECT engine_runs.id
                FROM engine_runs
                JOIN pages ON pages.id = engine_runs.page_id
                WHERE pages.project_id = ?
                  AND pages.page_index = ?
                  AND engine_runs.engine = ?
                  AND engine_runs.scope IS NULL
                ORDER BY engine_runs.id DESC
                LIMIT 1
                """,
                (project_id, page_index, engine),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown OCR run for engine {engine} on page {page_index}")
            return int(row["id"])

    def list_scoped_run_ids(self, project_id: int, page_index: int, scope: str) -> tuple[int, ...]:
        """Return the runs of one region of a page, oldest first.

        Region scopes are how a repair round's re-reads stay distinguishable from
        whole-page runs: the length of this list is also how many times the pair
        has already been re-read, which is what escalates the next attempt.
        """

        if not scope.strip():
            raise ValueError("a run scope must be non-empty")
        with self._connection() as connection:
            self._require_project(connection, project_id)
            rows = connection.execute(
                """
                SELECT engine_runs.id
                FROM engine_runs
                JOIN pages ON pages.id = engine_runs.page_id
                WHERE pages.project_id = ?
                  AND pages.page_index = ?
                  AND engine_runs.scope = ?
                ORDER BY engine_runs.id
                """,
                (project_id, page_index, scope),
            ).fetchall()
            return tuple(int(row["id"]) for row in rows)

    def latest_decision_actors(self, project_id: int) -> dict[tuple[int, int], str]:
        """Return the newest decision actor for every decided page pair.

        Used to report how much of a book was accepted without a human: the
        operator needs that number to decide whether to run another repair round
        or merely spot-check the result.
        """

        with self._connection() as connection:
            self._require_project(connection, project_id)
            rows = connection.execute(
                """
                SELECT pages.page_index, decisions.pair_index, decisions.actor
                FROM decisions
                JOIN pages ON pages.id = decisions.page_id
                WHERE pages.project_id = ?
                  AND decisions.id = (
                      SELECT MAX(newer.id)
                      FROM decisions AS newer
                      WHERE newer.page_id = decisions.page_id
                        AND newer.pair_index = decisions.pair_index
                  )
                """,
                (project_id,),
            ).fetchall()
            return {
                (int(row["page_index"]), int(row["pair_index"])): str(row["actor"]) for row in rows
            }

    def latest_verification_id(self, project_id: int, page_index: int) -> int:
        """Resolve the latest run, refusing ambiguous historical decisions.

        Raw verification and decision history remain available through their
        dedicated methods; this guard applies when selecting the active context.
        """
        with self._connection() as connection:
            # The run and decisions must be examined in the same read snapshot.
            connection.execute("BEGIN")
            self._require_project(connection, project_id)
            row = connection.execute(
                """
                SELECT v.id, v.page_id,
                       (SELECT COUNT(*) FROM verification_runs AS all_runs
                        WHERE all_runs.page_id = v.page_id) AS run_count
                FROM verification_runs AS v
                JOIN pages ON pages.id = v.page_id
                WHERE pages.project_id = ? AND pages.page_index = ?
                ORDER BY v.id DESC LIMIT 1
                """,
                (project_id, page_index),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown verification run for page {page_index}")
            verification_id = int(row["id"])
            findings = inspect_latest_decisions(
                connection,
                int(row["page_id"]),
                verification_id,
                multiple_runs=int(row["run_count"]) > 1,
            )
            for decision, status in findings:
                if status == "ambiguous":
                    raise ValueError(
                        f"ambiguous verification batch for decision on project {project_id}, "
                        f"page {page_index}, pair {decision['pair_index']}; "
                        "preserve the history and create a new project for reprocessing"
                    )
            return verification_id

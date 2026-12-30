"""SQLite persistence mixin and v25 schema migration for Visual Ignore Regions (#321)."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from scribeforge.domain.ignore_regions import (
    IgnoredLineMatch,
    IgnoreRegion,
    IgnoreRegionCategory,
    MaskFillMode,
    MatchStrategy,
    NormalizedRect,
    PageScope,
    PageScopeKind,
    parse_page_ranges,
)

from ._base import _SQLiteStoreBase


def migrate_ignore_regions_v25(connection: sqlite3.Connection) -> None:
    """Create ``project_ignore_regions`` and ``ignore_region_audit_log`` tables."""
    connection.execute("SAVEPOINT ignore_regions_v25")
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS project_ignore_regions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                region_id TEXT NOT NULL,
                name TEXT NOT NULL,
                x0 REAL NOT NULL CHECK(x0 >= 0.0 AND x0 < 1.0),
                y0 REAL NOT NULL CHECK(y0 >= 0.0 AND y0 < 1.0),
                x1 REAL NOT NULL CHECK(x1 > x0 AND x1 <= 1.0),
                y1 REAL NOT NULL CHECK(y1 > y0 AND y1 <= 1.0),
                scope_kind TEXT NOT NULL CHECK(scope_kind IN ('all', 'odd', 'even', 'first', 'last', 'ranges')),
                scope_ranges TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'custom',
                enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
                match_strategy TEXT NOT NULL DEFAULT 'line_coverage',
                min_coverage REAL NOT NULL DEFAULT 0.5 CHECK(min_coverage > 0.0 AND min_coverage <= 1.0),
                margin_tolerance REAL NOT NULL DEFAULT 0.005 CHECK(margin_tolerance >= 0.0 AND margin_tolerance <= 0.25),
                fill_mode TEXT NOT NULL DEFAULT 'paper_tone',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(project_id, region_id)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_project_ignore_regions_project
            ON project_ignore_regions(project_id, enabled)
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ignore_region_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                page_index INTEGER NOT NULL CHECK(page_index >= 0),
                line_index INTEGER NOT NULL CHECK(line_index >= 0),
                region_id TEXT NOT NULL,
                region_name TEXT NOT NULL,
                category TEXT NOT NULL,
                coverage_ratio REAL NOT NULL CHECK(coverage_ratio >= 0.0 AND coverage_ratio <= 1.0),
                line_text TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ignore_region_audit_project_page
            ON ignore_region_audit_log(project_id, page_index)
            """
        )
        connection.execute("PRAGMA user_version = 25")
    except Exception:
        connection.execute("ROLLBACK TO ignore_regions_v25")
        connection.execute("RELEASE ignore_regions_v25")
        raise
    connection.execute("RELEASE ignore_regions_v25")


def _row_to_ignore_region(row: sqlite3.Row) -> IgnoreRegion:
    kind = PageScopeKind(str(row["scope_kind"]))
    if kind == PageScopeKind.RANGES:
        scope = PageScope(kind=kind, ranges=parse_page_ranges(str(row["scope_ranges"])))
    else:
        scope = PageScope(kind=kind)
    return IgnoreRegion(
        region_id=str(row["region_id"]),
        name=str(row["name"]),
        rect=NormalizedRect(
            x0=float(row["x0"]),
            y0=float(row["y0"]),
            x1=float(row["x1"]),
            y1=float(row["y1"]),
        ),
        scope=scope,
        category=IgnoreRegionCategory(str(row["category"])),
        enabled=bool(int(row["enabled"])),
        match_strategy=MatchStrategy(str(row["match_strategy"])),
        min_coverage=float(row["min_coverage"]),
        margin_tolerance=float(row["margin_tolerance"]),
        fill_mode=MaskFillMode(str(row["fill_mode"])),
        notes=str(row["notes"]),
    )


class _IgnoreRegionRepositoryMixin(_SQLiteStoreBase):
    """CRUD and audit log repository for project-scoped visual ignore regions."""

    def upsert_ignore_region(self, project_id: int, region: IgnoreRegion) -> IgnoreRegion:
        """Insert or update an ignore region for ``project_id``."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            self._require_project(connection, project_id)
            connection.execute(
                """
                INSERT INTO project_ignore_regions (
                    project_id, region_id, name, x0, y0, x1, y1,
                    scope_kind, scope_ranges, category, enabled,
                    match_strategy, min_coverage, margin_tolerance,
                    fill_mode, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, region_id) DO UPDATE SET
                    name = excluded.name,
                    x0 = excluded.x0,
                    y0 = excluded.y0,
                    x1 = excluded.x1,
                    y1 = excluded.y1,
                    scope_kind = excluded.scope_kind,
                    scope_ranges = excluded.scope_ranges,
                    category = excluded.category,
                    enabled = excluded.enabled,
                    match_strategy = excluded.match_strategy,
                    min_coverage = excluded.min_coverage,
                    margin_tolerance = excluded.margin_tolerance,
                    fill_mode = excluded.fill_mode,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    region.region_id,
                    region.name,
                    region.rect.x0,
                    region.rect.y0,
                    region.rect.x1,
                    region.rect.y1,
                    region.scope.kind.value,
                    region.scope.format_ranges(),
                    region.category.value,
                    1 if region.enabled else 0,
                    region.match_strategy.value,
                    region.min_coverage,
                    region.margin_tolerance,
                    region.fill_mode.value,
                    region.notes,
                    now,
                    now,
                ),
            )
        return region

    def list_ignore_regions(
        self,
        project_id: int,
        *,
        enabled_only: bool = False,
    ) -> tuple[IgnoreRegion, ...]:
        """List ignore regions configured for ``project_id`` in creation order."""
        with self._connection() as connection:
            self._require_project(connection, project_id)
            query = "SELECT * FROM project_ignore_regions WHERE project_id = ?"
            params: list[Any] = [project_id]
            if enabled_only:
                query += " AND enabled = 1"
            query += " ORDER BY id ASC"
            rows = connection.execute(query, params).fetchall()
        return tuple(_row_to_ignore_region(row) for row in rows)

    def get_ignore_region(self, project_id: int, region_id: str) -> IgnoreRegion | None:
        """Fetch a single ignore region by ``region_id``."""
        with self._connection() as connection:
            self._require_project(connection, project_id)
            row = connection.execute(
                """
                SELECT * FROM project_ignore_regions
                WHERE project_id = ? AND region_id = ?
                """,
                (project_id, region_id),
            ).fetchone()
        return _row_to_ignore_region(row) if row is not None else None

    def set_ignore_region_enabled(
        self, project_id: int, region_id: str, *, enabled: bool
    ) -> IgnoreRegion:
        """Enable or disable a stored ignore region without deleting it."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            self._require_project(connection, project_id)
            cur = connection.execute(
                """
                UPDATE project_ignore_regions
                SET enabled = ?, updated_at = ?
                WHERE project_id = ? AND region_id = ?
                """,
                (1 if enabled else 0, now, project_id, region_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"ignore region not found: {region_id!r}")
            row = connection.execute(
                """
                SELECT * FROM project_ignore_regions
                WHERE project_id = ? AND region_id = ?
                """,
                (project_id, region_id),
            ).fetchone()
        assert row is not None
        return _row_to_ignore_region(row)

    def delete_ignore_region(self, project_id: int, region_id: str) -> bool:
        """Delete an ignore region by ``region_id``; returns True if deleted."""
        with self._connection() as connection:
            self._require_project(connection, project_id)
            cur = connection.execute(
                """
                DELETE FROM project_ignore_regions
                WHERE project_id = ? AND region_id = ?
                """,
                (project_id, region_id),
            )
        return cur.rowcount > 0

    def replace_project_ignore_regions(
        self, project_id: int, regions: Sequence[IgnoreRegion]
    ) -> tuple[IgnoreRegion, ...]:
        """Atomically replace all ignore regions for ``project_id``."""
        seen_ids: set[str] = set()
        normalized: list[IgnoreRegion] = []
        for region in regions:
            if not isinstance(region, IgnoreRegion):
                raise TypeError(f"expected IgnoreRegion, got {type(region).__name__}")
            if region.region_id in seen_ids:
                raise ValueError(f"duplicate region_id in ignore regions: {region.region_id!r}")
            seen_ids.add(region.region_id)
            normalized.append(region)

        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            self._require_project(connection, project_id)
            connection.execute(
                "DELETE FROM project_ignore_regions WHERE project_id = ?",
                (project_id,),
            )
            for region in normalized:
                connection.execute(
                    """
                    INSERT INTO project_ignore_regions (
                        project_id, region_id, name, x0, y0, x1, y1,
                        scope_kind, scope_ranges, category, enabled,
                        match_strategy, min_coverage, margin_tolerance,
                        fill_mode, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        region.region_id,
                        region.name,
                        region.rect.x0,
                        region.rect.y0,
                        region.rect.x1,
                        region.rect.y1,
                        region.scope.kind.value,
                        region.scope.format_ranges(),
                        region.category.value,
                        1 if region.enabled else 0,
                        region.match_strategy.value,
                        region.min_coverage,
                        region.margin_tolerance,
                        region.fill_mode.value,
                        region.notes,
                        now,
                        now,
                    ),
                )
        return tuple(normalized)

    def record_ignore_region_audit(
        self,
        project_id: int,
        matches: Sequence[IgnoredLineMatch],
    ) -> int:
        """Append traceable audit records for lines excluded by ignore regions."""
        if not matches:
            return 0
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            self._require_project(connection, project_id)
            connection.executemany(
                """
                INSERT INTO ignore_region_audit_log (
                    project_id, page_index, line_index, region_id, region_name,
                    category, coverage_ratio, line_text, applied_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        project_id,
                        m.page_index,
                        m.line_index,
                        m.region_id,
                        m.region_name,
                        m.category,
                        m.coverage_ratio,
                        m.text,
                        now,
                    )
                    for m in matches
                ],
            )
        return len(matches)

    def list_ignore_region_audit(
        self,
        project_id: int,
        *,
        page_index: int | None = None,
        limit: int = 200,
    ) -> tuple[dict[str, Any], ...]:
        """Read recorded ignore-region exclusion audit entries."""
        with self._connection() as connection:
            self._require_project(connection, project_id)
            query = "SELECT * FROM ignore_region_audit_log WHERE project_id = ?"
            params: list[Any] = [project_id]
            if page_index is not None:
                query += " AND page_index = ?"
                params.append(page_index)
            query += " ORDER BY id DESC LIMIT ?"
            params.append(max(1, limit))
            rows = connection.execute(query, params).fetchall()
        return tuple(
            {
                "id": int(r["id"]),
                "page_index": int(r["page_index"]),
                "page_number": int(r["page_index"]) + 1,
                "line_index": int(r["line_index"]),
                "region_id": str(r["region_id"]),
                "region_name": str(r["region_name"]),
                "category": str(r["category"]),
                "coverage_ratio": float(r["coverage_ratio"]),
                "line_text": str(r["line_text"]),
                "applied_at": str(r["applied_at"]),
            }
            for r in rows
        )

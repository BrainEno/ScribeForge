"""Preprocess, book structure, and OCR evidence persistence."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from scribeforge.domain.ocr import (
    BlockType,
    BoundingBox,
    OCRBlock,
    OCRLine,
    OCRToken,
    PageDirection,
    PageOCRResult,
)
from scribeforge.domain.structure import (
    BookStructure,
    Chapter,
    NumberingScheme,
    PageLabel,
    PageRole,
    PageStructure,
)

from ._base import _SQLiteStoreBase
from .models import CropInputEvidence, OCRInputFrame, PageRecord, PreprocessRecord


class _OcrRepositoryMixin(_SQLiteStoreBase):
    def record_preprocess(
        self,
        project_id: int,
        page_index: int,
        *,
        settings: Mapping[str, object],
        applied: tuple[str, ...],
        measured_skew_degrees: float,
        output_image: str,
        output_sha256: str,
        output_width: int,
        output_height: int,
        notes: Mapping[str, object],
        expected_page: PageRecord | None = None,
    ) -> int:
        """Persist the preprocessing evidence for one page, replacing any prior run.

        Re-running with different settings must overwrite rather than accumulate:
        only the raster the OCR engines actually consumed is meaningful, and two
        conflicting rows would leave no way to tell which one that was.
        """

        if output_width <= 0 or output_height <= 0:
            raise ValueError("preprocessed page dimensions must be positive")
        with self._connection() as connection:
            if expected_page is not None:
                connection.execute("BEGIN IMMEDIATE")
                self._require_current_page(connection, project_id, expected_page)
                if expected_page.page_index != page_index:
                    raise ValueError("page record does not match preprocessing page index")
            page_id = self._page_id(connection, project_id, page_index)
            connection.execute(
                """
                INSERT INTO page_preprocess(
                    page_id, settings_json, applied_json, measured_skew_degrees,
                    output_image, output_sha256, output_width, output_height,
                    notes_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(page_id) DO UPDATE SET
                    settings_json = excluded.settings_json,
                    applied_json = excluded.applied_json,
                    measured_skew_degrees = excluded.measured_skew_degrees,
                    output_image = excluded.output_image,
                    output_sha256 = excluded.output_sha256,
                    output_width = excluded.output_width,
                    output_height = excluded.output_height,
                    notes_json = excluded.notes_json,
                    created_at = CURRENT_TIMESTAMP
                """,
                (
                    page_id,
                    json.dumps(dict(settings), sort_keys=True),
                    json.dumps(list(applied)),
                    float(measured_skew_degrees),
                    output_image,
                    output_sha256,
                    int(output_width),
                    int(output_height),
                    json.dumps(dict(notes), sort_keys=True),
                ),
            )
            return page_id

    def load_preprocess(self, project_id: int, page_index: int) -> PreprocessRecord | None:
        """Return the stored preprocessing evidence, or ``None`` if absent."""

        with self._connection() as connection:
            page_id = self._page_id(connection, project_id, page_index)
            row = connection.execute(
                """
                SELECT settings_json, applied_json, measured_skew_degrees,
                       output_image, output_sha256, output_width, output_height,
                       notes_json, created_at
                FROM page_preprocess
                WHERE page_id = ?
                """,
                (page_id,),
            ).fetchone()
            if row is None:
                return None
            return PreprocessRecord(
                page_index=page_index,
                settings=json.loads(str(row["settings_json"])),
                applied=tuple(json.loads(str(row["applied_json"]))),
                measured_skew_degrees=float(row["measured_skew_degrees"]),
                output_image=str(row["output_image"]),
                output_sha256=str(row["output_sha256"]),
                output_width=int(row["output_width"]),
                output_height=int(row["output_height"]),
                notes=json.loads(str(row["notes_json"])),
                created_at=str(row["created_at"]),
            )

    def record_page_structure(
        self,
        project_id: int,
        structures: tuple[PageStructure, ...],
    ) -> None:
        """Replace the stored page roles and printed labels for a project.

        A structure pass is a whole-book decision (numbering sequences only make
        sense across pages), so it replaces rather than accumulates: partial rows
        from an earlier heuristic would contradict the new ones with no way to
        tell which is authoritative.
        """

        with self._connection() as connection:
            self._require_project(connection, project_id)
            page_ids = {
                int(row["page_index"]): int(row["id"])
                for row in connection.execute(
                    "SELECT id, page_index FROM pages WHERE project_id = ?",
                    (project_id,),
                )
            }
            for structure in structures:
                page_id = page_ids.get(structure.page_index)
                if page_id is None:
                    raise KeyError(f"unknown page index: {structure.page_index}")
                connection.execute(
                    """
                    INSERT INTO page_structure(
                        page_id, role, printed_label, numbering_scheme,
                        sequence_number, sequence_ordinal, ink_ratio
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(page_id) DO UPDATE SET
                        role = excluded.role,
                        printed_label = excluded.printed_label,
                        numbering_scheme = excluded.numbering_scheme,
                        sequence_number = excluded.sequence_number,
                        sequence_ordinal = excluded.sequence_ordinal,
                        ink_ratio = excluded.ink_ratio,
                        created_at = CURRENT_TIMESTAMP
                    """,
                    (
                        page_id,
                        structure.role.value,
                        structure.label.printed_label,
                        structure.label.scheme.value,
                        structure.label.sequence,
                        structure.label.sequence_ordinal,
                        structure.ink_ratio,
                    ),
                )

    def record_chapters(self, project_id: int, chapters: tuple[Chapter, ...]) -> None:
        """Replace the chapter tree for a project."""

        with self._connection() as connection:
            self._require_project(connection, project_id)
            connection.execute("DELETE FROM chapters WHERE project_id = ?", (project_id,))
            for chapter in chapters:
                connection.execute(
                    """
                    INSERT INTO chapters(
                        project_id, ordinal, level, title, start_page_index,
                        printed_page, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        chapter.ordinal,
                        chapter.level,
                        chapter.title,
                        chapter.start_page_index,
                        chapter.printed_page,
                        chapter.source,
                    ),
                )

    def load_book_structure(self, project_id: int) -> BookStructure:
        """Return the stored structure, with defaults for pages never classified."""

        with self._connection() as connection:
            self._require_project(connection, project_id)
            page_rows = connection.execute(
                """
                SELECT pages.page_index AS page_index,
                       page_structure.role AS role,
                       page_structure.printed_label AS printed_label,
                       page_structure.numbering_scheme AS numbering_scheme,
                       page_structure.sequence_number AS sequence_number,
                       page_structure.sequence_ordinal AS sequence_ordinal,
                       page_structure.ink_ratio AS ink_ratio
                FROM pages
                LEFT JOIN page_structure ON page_structure.page_id = pages.id
                WHERE pages.project_id = ?
                ORDER BY pages.page_index
                """,
                (project_id,),
            ).fetchall()
            chapter_rows = connection.execute(
                """
                SELECT ordinal, level, title, start_page_index, printed_page, source
                FROM chapters
                WHERE project_id = ?
                ORDER BY start_page_index, ordinal
                """,
                (project_id,),
            ).fetchall()

        pages: list[PageStructure] = []
        for row in page_rows:
            scheme = (
                NumberingScheme.NONE
                if row["numbering_scheme"] is None
                else NumberingScheme(str(row["numbering_scheme"]))
            )
            label = PageLabel(
                printed_label=str(row["printed_label"] or ""),
                scheme=scheme,
                sequence=(None if row["sequence_number"] is None else int(row["sequence_number"])),
                sequence_ordinal=(
                    None if row["sequence_ordinal"] is None else int(row["sequence_ordinal"])
                ),
            )
            pages.append(
                PageStructure(
                    page_index=int(row["page_index"]),
                    role=(PageRole.UNKNOWN if row["role"] is None else PageRole(str(row["role"]))),
                    label=label,
                    ink_ratio=(None if row["ink_ratio"] is None else float(row["ink_ratio"])),
                )
            )

        chapters = tuple(
            Chapter(
                ordinal=int(row["ordinal"]),
                level=int(row["level"]),
                title=str(row["title"]),
                start_page_index=int(row["start_page_index"]),
                printed_page=str(row["printed_page"]),
                source=str(row["source"]),
            )
            for row in chapter_rows
        )
        return BookStructure(tuple(pages), chapters)

    def record_ocr(
        self,
        project_id: int,
        result: PageOCRResult,
        *,
        scope: str | None = None,
        frame: OCRInputFrame | None = None,
        crop_input: CropInputEvidence | None = None,
        expected_page: PageRecord | None = None,
    ) -> int:
        if scope is not None and not scope.strip():
            raise ValueError("an OCR run scope must be non-empty when given")
        with self._connection() as connection:
            if expected_page is not None:
                connection.execute("BEGIN IMMEDIATE")
                self._require_current_page(connection, project_id, expected_page)
                if expected_page.page_index != result.page_index:
                    raise ValueError("page record does not match OCR result page index")
            page_id = self._page_id(connection, project_id, result.page_index)
            cursor = connection.execute(
                """
                INSERT INTO engine_runs(
                    page_id, engine, engine_version, direction, scope, raw_evidence_json
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    page_id,
                    result.engine,
                    result.engine_version,
                    result.direction.value if result.direction_declared else None,
                    scope,
                    (
                        None
                        if result.raw_evidence is None
                        else json.dumps(result.raw_evidence, ensure_ascii=False, sort_keys=True)
                    ),
                ),
            )
            run_id = self._last_id(cursor)
            if crop_input is not None:
                self._insert_crop_input(connection, crop_input, ocr_run_id=run_id)
            if frame is not None:
                connection.execute(
                    "INSERT INTO ocr_input_frames(run_id, kind, sha256, width, height) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (run_id, frame.kind, frame.sha256, frame.width, frame.height),
                )
            for line_index, line in enumerate(result.lines):
                line_cursor = connection.execute(
                    """
                    INSERT INTO ocr_lines(
                        run_id, line_index, text, x, y, width, height, confidence,
                        tokens_reported
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        line_index,
                        line.text,
                        line.box.x,
                        line.box.y,
                        line.box.width,
                        line.box.height,
                        line.confidence,
                        int(line.tokens is not None),
                    ),
                )
                line_id = self._last_id(line_cursor)
                for token_index, token in enumerate(line.tokens or ()):
                    connection.execute(
                        """
                        INSERT INTO ocr_tokens(
                            line_id, token_index, text, confidence, x, y, width, height
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            line_id,
                            token_index,
                            token.text,
                            token.confidence,
                            token.box.x,
                            token.box.y,
                            token.box.width,
                            token.box.height,
                        ),
                    )
            for block_index, block in enumerate(result.blocks):
                connection.execute(
                    """
                    INSERT INTO ocr_blocks(
                        run_id, block_index, block_type, x, y, width, height,
                        line_start, line_end
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        block_index,
                        block.block_type.value,
                        block.box.x,
                        block.box.y,
                        block.box.width,
                        block.box.height,
                        block.line_start,
                        block.line_end,
                    ),
                )
            return run_id

    def load_ocr_frame(self, run_id: int) -> OCRInputFrame | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT kind, sha256, width, height FROM ocr_input_frames WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            return OCRInputFrame(
                str(row["kind"]), str(row["sha256"]), int(row["width"]), int(row["height"])
            )

    def record_ocr_parse_failure(
        self,
        *,
        project_id: int,
        page_index: int,
        engine: str,
        parse_error: Mapping[str, Any],
        raw_evidence: Mapping[str, Any] | None = None,
        diagnostics: Sequence[Mapping[str, Any]] = (),
        job_id: int | None = None,
    ) -> int:
        """Append one structured parse failure for a page.

        Append-only by design: a rerun that fails the same way again adds a row
        instead of overwriting the first, so the history of a stubborn page
        stays complete. ``source_json`` (the original middle-JSON, when the
        worker inlined it) is bounded the same way as run evidence -- the digest
        always survives, the payload may not. Saving evidence must never mask
        the original failure, so this method only raises for its own storage
        problems; callers keep their original exception.
        """

        error_type = str(parse_error.get("type") or "unknown")
        error_message = str(parse_error.get("message") or "")
        error_path = parse_error.get("path")
        traceback_text = parse_error.get("traceback")
        evidence = dict(raw_evidence) if raw_evidence else {}
        source_json = evidence.pop("source_json", None)
        if source_json is not None and not isinstance(source_json, str):
            raise TypeError("OCR parse failure source_json must be a string")
        if source_json is not None and len(source_json.encode("utf-8")) > (
            self.MAX_RAW_EVIDENCE_JSON_BYTES
        ):
            source_json = None
            evidence["source_json_omitted"] = "exceeds_storage_limit"
        bounded = self._bounded_evidence_json(evidence) if evidence else None
        with self._connection() as connection:
            page_id = self._page_id(connection, project_id, page_index)
            cursor = connection.execute(
                """
                INSERT INTO ocr_parse_failures(
                    page_id, engine, job_id, error_type, error_message, error_path,
                    traceback, parser_version, source_sha256, source_bytes,
                    source_json, diagnostics_json, evidence_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    page_id,
                    engine,
                    job_id,
                    error_type,
                    error_message[:4000],
                    None if error_path is None else str(error_path),
                    None if not isinstance(traceback_text, str) else traceback_text[: 64 * 1024],
                    None
                    if not isinstance(evidence.get("parser_version"), str)
                    else str(evidence["parser_version"]),
                    None
                    if not isinstance(evidence.get("source_sha256"), str)
                    else str(evidence["source_sha256"]),
                    None
                    if not isinstance(evidence.get("source_bytes"), int)
                    else int(evidence["source_bytes"]),
                    source_json,
                    json.dumps(list(diagnostics), ensure_ascii=False),
                    bounded,
                ),
            )
            return self._last_id(cursor)

    def list_ocr_parse_failures(
        self, project_id: int, page_index: int | None = None
    ) -> tuple[dict[str, Any], ...]:
        """Return recorded parse failures, newest first, as plain dictionaries."""

        with self._connection() as connection:
            if page_index is None:
                rows = connection.execute(
                    """
                    SELECT f.id, p.page_index, f.engine, f.job_id, f.created_at,
                           f.error_type, f.error_message, f.error_path,
                           f.parser_version, f.source_sha256, f.source_bytes,
                           f.diagnostics_json, f.evidence_json,
                           f.source_json IS NOT NULL AS has_source_json
                    FROM ocr_parse_failures f
                    JOIN pages p ON p.id = f.page_id
                    JOIN projects pr ON pr.id = p.project_id
                    WHERE pr.id = ?
                    ORDER BY f.id DESC
                    """,
                    (project_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT f.id, p.page_index, f.engine, f.job_id, f.created_at,
                           f.error_type, f.error_message, f.error_path,
                           f.parser_version, f.source_sha256, f.source_bytes,
                           f.diagnostics_json, f.evidence_json,
                           f.source_json IS NOT NULL AS has_source_json
                    FROM ocr_parse_failures f
                    JOIN pages p ON p.id = f.page_id
                    JOIN projects pr ON pr.id = p.project_id
                    WHERE pr.id = ? AND p.page_index = ?
                    ORDER BY f.id DESC
                    """,
                    (project_id, page_index),
                ).fetchall()
            failures: list[dict[str, Any]] = []
            for row in rows:
                diagnostics = json.loads(row["diagnostics_json"] or "[]")
                evidence = (
                    None if row["evidence_json"] is None else json.loads(row["evidence_json"])
                )
                failures.append(
                    {
                        "id": int(row["id"]),
                        "page_index": int(row["page_index"]),
                        "engine": str(row["engine"]),
                        "job_id": None if row["job_id"] is None else int(row["job_id"]),
                        "created_at": str(row["created_at"]),
                        "error_type": str(row["error_type"]),
                        "error_message": str(row["error_message"]),
                        "error_path": row["error_path"],
                        "parser_version": row["parser_version"],
                        "source_sha256": row["source_sha256"],
                        "source_bytes": row["source_bytes"],
                        "has_source_json": bool(row["has_source_json"]),
                        "diagnostics": diagnostics,
                        "evidence": evidence,
                    }
                )
            return tuple(failures)

    def load_ocr_run(self, run_id: int) -> PageOCRResult:
        with self._connection() as connection:
            run = connection.execute(
                """
                SELECT engine_runs.engine, engine_runs.engine_version,
                       engine_runs.direction, engine_runs.raw_evidence_json,
                       pages.page_index
                FROM engine_runs
                JOIN pages ON pages.id = engine_runs.page_id
                WHERE engine_runs.id = ?
                """,
                (run_id,),
            ).fetchone()
            if run is None:
                raise KeyError(f"unknown OCR run: {run_id}")
            raw_evidence_json = run["raw_evidence_json"]
            raw_evidence: dict[str, Any] | None = None
            if raw_evidence_json is not None:
                decoded = json.loads(raw_evidence_json)
                if not isinstance(decoded, dict):
                    raise ValueError("stored OCR worker evidence is not an object")
                raw_evidence = decoded

            line_rows = connection.execute(
                """
                SELECT id, line_index, text, x, y, width, height, confidence,
                       tokens_reported
                FROM ocr_lines
                WHERE run_id = ?
                ORDER BY line_index
                """,
                (run_id,),
            ).fetchall()
            tokens_by_line: dict[int, list[OCRToken]] = {}
            token_rows = connection.execute(
                """
                SELECT t.line_id, t.text, t.confidence, t.x, t.y, t.width, t.height
                FROM ocr_tokens AS t
                JOIN ocr_lines AS l ON l.id = t.line_id
                WHERE l.run_id = ?
                ORDER BY t.line_id, t.token_index
                """,
                (run_id,),
            ).fetchall()
            for token_row in token_rows:
                tokens_by_line.setdefault(int(token_row["line_id"]), []).append(
                    OCRToken(
                        text=str(token_row["text"]),
                        confidence=(
                            None
                            if token_row["confidence"] is None
                            else float(token_row["confidence"])
                        ),
                        box=BoundingBox(
                            float(token_row["x"]),
                            float(token_row["y"]),
                            float(token_row["width"]),
                            float(token_row["height"]),
                        ),
                    )
                )
            lines: list[OCRLine] = []
            for line_row in line_rows:
                token_evidence: tuple[OCRToken, ...] | None = tuple(
                    tokens_by_line.get(int(line_row["id"]), ())
                )
                if not bool(line_row["tokens_reported"]) and not token_evidence:
                    token_evidence = None
                lines.append(
                    OCRLine(
                        text=str(line_row["text"]),
                        box=BoundingBox(
                            float(line_row["x"]),
                            float(line_row["y"]),
                            float(line_row["width"]),
                            float(line_row["height"]),
                        ),
                        tokens=token_evidence,
                        confidence=(
                            None
                            if line_row["confidence"] is None
                            else float(line_row["confidence"])
                        ),
                    )
                )

            block_rows = connection.execute(
                """
                SELECT block_type, x, y, width, height, line_start, line_end
                FROM ocr_blocks
                WHERE run_id = ?
                ORDER BY block_index
                """,
                (run_id,),
            ).fetchall()
            blocks = tuple(
                OCRBlock(
                    block_type=BlockType(str(block_row["block_type"])),
                    box=BoundingBox(
                        float(block_row["x"]),
                        float(block_row["y"]),
                        float(block_row["width"]),
                        float(block_row["height"]),
                    ),
                    line_start=int(block_row["line_start"]),
                    line_end=int(block_row["line_end"]),
                )
                for block_row in block_rows
            )

            direction = run["direction"]
            return PageOCRResult(
                page_index=int(run["page_index"]),
                engine=str(run["engine"]),
                engine_version=str(run["engine_version"]),
                lines=tuple(lines),
                blocks=blocks,
                direction=(
                    PageDirection.HORIZONTAL_LR
                    if direction is None
                    else PageDirection(str(direction))
                ),
                direction_declared=direction is not None,
                raw_evidence=raw_evidence,
            )

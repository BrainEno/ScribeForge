import sqlite3
from pathlib import Path

import pytest

from scribeforge.domain.ocr import (
    BlockType,
    BoundingBox,
    OCRBlock,
    OCRLine,
    OCRToken,
    PageOCRResult,
)
from scribeforge.storage.sqlite import SQLiteStore


def _result(text: str, confidence: float | None = 0.93) -> PageOCRResult:
    box = BoundingBox(0.1, 0.2, 0.5, 0.05)
    token = OCRToken(text=text, confidence=confidence, box=box)
    line = OCRLine(text=text, box=box, tokens=(token,))
    return PageOCRResult(
        page_index=0,
        engine="fixture",
        engine_version="1.2.3",
        lines=(line,),
    )


def _prepared_store(tmp_path: Path) -> tuple[SQLiteStore, int]:
    store = SQLiteStore(tmp_path / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Book", "source.pdf", "abc123")
    store.add_page(project_id, 0, "pages/0001.png", 1000, 2000)
    return store, project_id


def test_initialize_creates_versioned_core_schema(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "project.sqlite3"
    store = SQLiteStore(path)

    store.initialize()

    with sqlite3.connect(path) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert version == 21
    assert {
        "projects",
        "pages",
        "engine_runs",
        "ocr_lines",
        "ocr_tokens",
        "decisions",
    }.issubset(tables)


def test_ocr_evidence_round_trips_with_geometry_and_confidence(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)

    run_id = store.record_ocr(project_id, _result("乌鸦"))
    restored = store.load_ocr_run(run_id)

    assert restored == _result("乌鸦")


def test_unknown_and_reported_empty_tokens_round_trip_distinctly(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)
    box = BoundingBox(0.1, 0.2, 0.4, 0.05)
    result = PageOCRResult(
        0,
        "fixture",
        "1.2.3",
        (
            OCRLine("tokens unavailable", box, tokens=None),
            OCRLine("reported empty", box, tokens=()),
        ),
    )

    run_id = store.record_ocr(project_id, result)
    restored = store.load_ocr_run(run_id)

    assert restored.lines[0].tokens is None
    assert restored.lines[1].tokens == ()
    assert restored == result


def test_v11_migration_preserves_known_tokens_and_unknown_state(tmp_path: Path) -> None:
    path = tmp_path / "legacy-v11.sqlite3"
    legacy = SQLiteStore(path)
    with sqlite3.connect(path) as connection:
        for migration in (
            legacy._create_v1,
            legacy._create_v2,
            legacy._create_v3,
            legacy._create_v4,
            legacy._create_v5,
            legacy._create_v6,
            legacy._create_v7,
            legacy._create_v8,
            legacy._create_v9,
            legacy._create_v10,
            legacy._create_v11,
        ):
            migration(connection)
        connection.execute(
            "INSERT INTO projects(title, source_uri, source_sha256) VALUES ('Legacy', 'old.pdf', 'hash')"
        )
        connection.execute(
            "INSERT INTO pages(project_id, page_index, source_image, width, height) "
            "VALUES (1, 0, 'page.png', 100, 100)"
        )
        connection.execute(
            "INSERT INTO engine_runs(page_id, engine, engine_version) VALUES (1, 'legacy', '1')"
        )
        connection.execute(
            "INSERT INTO ocr_lines(run_id, line_index, text, x, y, width, height) "
            "VALUES (1, 0, 'known token', 0.1, 0.1, 0.4, 0.05)"
        )
        connection.execute(
            "INSERT INTO ocr_tokens(line_id, token_index, text, confidence, x, y, width, height) "
            "VALUES (1, 0, 'known', 0.9, 0.1, 0.1, 0.2, 0.05)"
        )
        connection.execute(
            "INSERT INTO ocr_lines(run_id, line_index, text, x, y, width, height) "
            "VALUES (1, 1, 'availability unknown', 0.1, 0.2, 0.5, 0.05)"
        )
        connection.execute("PRAGMA user_version = 11")

    store = SQLiteStore(path)
    store.initialize()
    restored = store.load_ocr_run(1)

    assert restored.lines[0].tokens is not None
    assert restored.lines[0].tokens[0].text == "known"
    assert restored.lines[1].tokens is None


def test_none_token_confidence_round_trips(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)

    run_id = store.record_ocr(project_id, _result("模糊", confidence=None))

    assert store.load_ocr_run(run_id) == _result("模糊", confidence=None)


def test_empty_ocr_result_round_trips(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)
    result = PageOCRResult(0, "fixture", "1.2.3", ())

    run_id = store.record_ocr(project_id, result)

    assert store.load_ocr_run(run_id) == result


def test_new_engine_run_never_overwrites_previous_ocr_evidence(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)

    first_run = store.record_ocr(project_id, _result("乌鸦"))
    second_run = store.record_ocr(project_id, _result("鸟鸦"))

    assert first_run != second_run
    assert store.load_ocr_run(first_run).lines[0].text == "乌鸦"
    assert store.load_ocr_run(second_run).lines[0].text == "鸟鸦"


def test_decisions_are_append_only_and_keep_evidence_references(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)
    run_id = store.record_ocr(project_id, _result("乌鸦"))

    first_id = store.append_decision(
        project_id=project_id,
        page_index=0,
        pair_index=0,
        selected_text="乌鸦",
        actor="human",
        evidence_refs=(f"run:{run_id}:line:0",),
    )
    second_id = store.append_decision(
        project_id=project_id,
        page_index=0,
        pair_index=0,
        selected_text="鸟鸦",
        actor="human",
        evidence_refs=(f"run:{run_id}:line:0", "note:manual-correction"),
    )

    history = store.list_decisions(project_id, 0, 0)

    assert first_id != second_id
    assert [decision.selected_text for decision in history] == ["乌鸦", "鸟鸦"]
    assert history[0].evidence_refs == (f"run:{run_id}:line:0",)
    assert store.load_ocr_run(run_id).lines[0].text == "乌鸦"


def test_list_decisions_is_empty_before_any_decision(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)

    assert store.list_decisions(project_id, 0, 0) == ()


def test_page_index_is_unique_within_project(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)

    with pytest.raises(sqlite3.IntegrityError):
        store.add_page(project_id, 0, "other.png", 1000, 2000)


def test_invalid_decision_actor_is_rejected(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)

    with pytest.raises(sqlite3.IntegrityError):
        store.append_decision(
            project_id=project_id,
            page_index=0,
            pair_index=0,
            selected_text="x",
            actor="unknown",
            evidence_refs=(),
        )


def test_unknown_page_and_run_raise_key_error(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)

    with pytest.raises(KeyError, match="unknown project/page"):
        store.record_ocr(project_id, PageOCRResult(1, "fixture", "1", ()))
    with pytest.raises(KeyError, match="unknown OCR run"):
        store.load_ocr_run(999)


def test_relink_project_source_updates_path_only_when_recorded_hash_matches(
    tmp_path: Path,
) -> None:
    store, project_id = _prepared_store(tmp_path)

    store.relink_project_source(
        project_id,
        "/archive/source.pdf",
        expected_sha256="abc123",
    )

    project = store.list_projects()[0]
    assert project.source_uri == "/archive/source.pdf"
    assert project.source_sha256 == "abc123"

    with pytest.raises(ValueError, match="SHA-256 changed"):
        store.relink_project_source(
            project_id,
            "/archive/other.pdf",
            expected_sha256="wrong-hash",
        )

    unchanged = store.list_projects()[0]
    assert unchanged.source_uri == "/archive/source.pdf"
    assert unchanged.source_sha256 == "abc123"


def test_ocr_evidence_preserves_raw_evidence_through_sqlite_round_trip(
    tmp_path: Path,
) -> None:
    """Raw evidence survives the full SQLite write/reload cycle unchanged.

    The raw_evidence dict (including blocks with bbox_missing, source paths,
    diagnostics, and parse_error) is stored as JSON and must come back
    byte-identical on reload.
    """

    store, project_id = _prepared_store(tmp_path)
    store.add_page(project_id, 17, "pages/00018.png", 893, 1342)

    raw_evidence = {
        "parser_version": "scribeforge-mineru-worker/3",
        "engine": "mineru",
        "engine_version": "4.0.12",
        "page_index": 17,
        "diagnostics_error_count": 0,
        "blocks": [
            {
                "type": "title",
                "box": [0.145, 0.097, 0.104, 0.025],
                "line_start": 0,
                "line_end": 1,
                "source_type": "paragraph_title",
                "source_index": 0,
                "bbox_missing": False,
            },
            {
                "type": "text",
                "box": [0.0, 0.0, 0.0, 0.0],
                "line_start": 1,
                "line_end": 2,
                "source_type": "text",
                "bbox_missing": True,
            },
        ],
        "diagnostics": [
            {
                "code": "missing_bbox",
                "severity": "warning",
                "path": "pages[0].blocks[1].bbox",
                "block_index": 1,
                "block_type": "text",
                "value": None,
                "message": "MinerU block is missing a normalized bbox; geometry treated as missing",
            }
        ],
    }

    lines = (
        OCRLine(
            text="目录",
            box=BoundingBox(0.145, 0.097, 0.104, 0.025),
            bbox_missing=False,
        ),
        OCRLine(
            text="第一章 示例",
            box=BoundingBox(0.0, 0.0, 0.0, 0.0),
            bbox_missing=True,
        ),
    )
    blocks = (
        OCRBlock(
            block_type=BlockType.TITLE,
            box=BoundingBox(0.145, 0.097, 0.104, 0.025),
            line_start=0,
            line_end=1,
            bbox_missing=False,
        ),
        OCRBlock(
            block_type=BlockType.TEXT,
            box=BoundingBox(0.0, 0.0, 0.0, 0.0),
            line_start=1,
            line_end=2,
            bbox_missing=True,
        ),
    )
    result = PageOCRResult(
        page_index=17,
        engine="mineru",
        engine_version="4.0.12",
        lines=lines,
        blocks=blocks,
        raw_evidence=raw_evidence,
    )

    run_id = store.record_ocr(project_id, result)
    restored = store.load_ocr_run(run_id)

    # Raw evidence comes back unchanged.
    assert restored.raw_evidence == raw_evidence
    assert restored.raw_evidence["blocks"][0]["bbox_missing"] is False
    assert restored.raw_evidence["blocks"][1]["bbox_missing"] is True
    assert len(restored.raw_evidence["diagnostics"]) == 1
    assert restored.raw_evidence["diagnostics"][0]["code"] == "missing_bbox"


def test_sqlite_v20_to_v21_migration_adds_raw_evidence_and_parse_failures(
    tmp_path: Path,
) -> None:
    """A database at schema v20 migrates to v21 with new columns and tables."""

    path = tmp_path / "project.sqlite3"

    # Create a minimal v20 database manually (no raw_evidence_json, no ocr_parse_failures).
    with sqlite3.connect(path) as connection:
        connection.execute("""
            CREATE TABLE projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                source_uri TEXT NOT NULL,
                source_sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("PRAGMA user_version = 20")

    # Re-initializing should migrate to v21.
    store = SQLiteStore(path)
    store.initialize()

    with sqlite3.connect(path) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        assert version == 21
        columns = {
            str(row[1])
            for row in connection.execute("PRAGMA table_info(engine_runs)")
        }
        assert "raw_evidence_json" in columns
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "ocr_parse_failures" in tables


def test_duplicate_initialization_is_idempotent(tmp_path: Path) -> None:
    """Calling initialize() twice does not duplicate tables or data."""

    store, project_id = _prepared_store(tmp_path)
    run_id = store.record_ocr(project_id, _result("测试"))

    # Re-initialize on the same database.
    store.initialize()
    store.initialize()

    restored = store.load_ocr_run(run_id)
    assert restored == _result("测试")
    assert store.load_ocr_run(run_id).raw_evidence is None


def test_ocr_parse_failure_persists_in_sqlite(tmp_path: Path) -> None:
    """A failed OCR parse is recorded in ocr_parse_failures, not as success."""

    store, project_id = _prepared_store(tmp_path)

    # Record a parse failure directly (simulating what the worker does on failure).
    with store._connection() as connection:
        page_id = store._page_id(connection, project_id, 0)
        connection.execute(
            """
            INSERT INTO ocr_parse_failures(
                page_id, engine, error_type, error_message,
                error_path, traceback, parser_version,
                source_sha256, source_bytes, diagnostics_json, evidence_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                page_id,
                "mineru",
                "TypeError",
                "MinerU text content must be a string",
                "pages[0].blocks[0].content",
                "Traceback (most recent call last): ...",
                "scribeforge-mineru-worker/3",
                "abc123def456",
                5629,
                '[]',
                None,
            ),
        )

    # Verify the failure is stored.
    with store._connection() as connection:
        rows = connection.execute(
            "SELECT * FROM ocr_parse_failures WHERE page_id = ?",
            (page_id,),
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["error_type"] == "TypeError"
        assert rows[0]["error_message"] == "MinerU text content must be a string"
        assert rows[0]["parser_version"] == "scribeforge-mineru-worker/3"

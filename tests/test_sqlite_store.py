import sqlite3
from pathlib import Path

import pytest

from scribeforge.domain.ocr import BoundingBox, OCRLine, OCRToken, PageOCRResult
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


def test_worker_raw_evidence_round_trips_with_the_ocr_run(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)
    result = _result("乌鸦")
    result = PageOCRResult(
        page_index=result.page_index,
        engine=result.engine,
        engine_version=result.engine_version,
        lines=result.lines,
        raw_evidence={
            "diagnostics": [{"code": "unknown_item_type", "raw": {"type": "future"}}],
            "blocks": [{"block_index": 0, "source_type": "index", "reading_order": 1}],
        },
    )

    run_id = store.record_ocr(project_id, result)
    restored = store.load_ocr_run(run_id)

    assert restored.raw_evidence == result.raw_evidence
    from scribeforge.storage.ocr_evidence import EvidenceQuery, read_ocr_evidence

    overview = read_ocr_evidence(
        tmp_path / "project.sqlite3", EvidenceQuery(project_id, "page", page=0)
    )
    assert overview["ocr_runs"][0]["raw_evidence_available"] is True
    assert overview["ocr_runs"][0]["diagnostics"] == result.raw_evidence["diagnostics"]


def test_v21_migration_adds_worker_evidence_without_inventing_history(tmp_path: Path) -> None:
    store, project_id = _prepared_store(tmp_path)
    run_id = store.record_ocr(project_id, _result("历史"))
    database = tmp_path / "project.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE engine_runs DROP COLUMN raw_evidence_json")
        connection.execute("PRAGMA user_version = 20")

    store.initialize()

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 21
        columns = {row[1] for row in connection.execute("PRAGMA table_info(engine_runs)")}
    assert "raw_evidence_json" in columns
    assert store.load_ocr_run(run_id).raw_evidence is None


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

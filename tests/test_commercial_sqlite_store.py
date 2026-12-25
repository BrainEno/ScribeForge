"""Unit and transactional persistence tests for CommercialEditorialStore."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from scribeforge.storage.commercial_store import (
    COMMERCIAL_STORE_SCHEMA_VERSION,
    CommercialEditorialStore,
)
from scribeforge.storage.sqlite import SQLiteStore


def test_initialize_preserves_core_sqlite_user_version(tmp_path: Path) -> None:
    db_path = tmp_path / "project.db"
    core = SQLiteStore(db_path)
    core.initialize()

    commercial = CommercialEditorialStore(db_path)
    commercial.initialize()

    with sqlite3.connect(str(db_path)) as conn:
        user_ver = conn.execute("PRAGMA user_version").fetchone()[0]
        meta_ver = conn.execute(
            "SELECT value FROM commercial_schema_meta WHERE key = 'commercial_schema_version'"
        ).fetchone()[0]

    assert user_ver == SQLiteStore.SCHEMA_VERSION
    assert int(meta_ver) == COMMERCIAL_STORE_SCHEMA_VERSION


def test_glossary_term_crud_and_filtering(tmp_path: Path) -> None:
    store = CommercialEditorialStore(tmp_path / "glossary.db")
    store.initialize()

    t1 = store.upsert_glossary_term(
        1,
        canonical_term="康熙皇帝",
        aliases=["康煕皇帝", "康熙皇常", "康熙皇帝"],
        category="person",
        match_mode="cjk_variant",
        notes="清代帝王规范称谓",
    )
    assert t1.canonical_term == "康熙皇帝"
    assert t1.aliases == ("康煕皇帝", "康熙皇常")
    assert t1.category == "person"
    assert t1.to_dict()["match_mode"] == "cjk_variant"

    # Update existing term idempotently
    t1_updated = store.upsert_glossary_term(
        1,
        canonical_term="康熙皇帝",
        aliases=["康煕皇帝"],
        category="person",
        match_mode="exact",
        case_sensitive=False,
        notes="更新后备注",
    )
    assert t1_updated.term_id == t1.term_id
    assert t1_updated.match_mode == "exact"
    assert t1_updated.case_sensitive is False
    assert t1_updated.notes == "更新后备注"

    store.upsert_glossary_term(
        1,
        canonical_term="江南制造局",
        aliases=["江南製造局"],
        category="place",
    )

    assert len(store.list_glossary_terms(1)) == 2
    assert len(store.list_glossary_terms(1, category="place")) == 1
    assert len(store.list_glossary_terms(1, search="制造")) == 1
    assert store.delete_glossary_term(1, t1.term_id) is True
    assert store.delete_glossary_term(1, t1.term_id) is False
    assert len(store.list_glossary_terms(1)) == 1


def test_glossary_term_validation_errors(tmp_path: Path) -> None:
    store = CommercialEditorialStore(tmp_path / "err.db")
    store.initialize()

    with pytest.raises(ValueError, match="canonical_term"):
        store.upsert_glossary_term(1, canonical_term="   ")

    with pytest.raises(ValueError, match="match_mode"):
        store.upsert_glossary_term(1, canonical_term="测试", match_mode="fuzzy_unknown")

    with pytest.raises(ValueError, match="status"):
        store.list_glossary_occurrences(1, status="invalid_status")

    with pytest.raises(ValueError, match="target_status"):
        store.apply_occurrence_batch(1, [1], target_status="bad")


def test_glossary_occurrences_batch_apply_and_rollback(tmp_path: Path) -> None:
    store = CommercialEditorialStore(tmp_path / "occ.db")
    store.initialize()
    term = store.upsert_glossary_term(1, canonical_term="辩证法", aliases=["辨证法"])

    inserted = store.replace_pending_occurrences(
        1,
        [
            {
                "term_id": term.term_id,
                "page_index": 0,
                "block_id": "p0-b1",
                "matched_text": "辨证法",
                "suggested_text": "辩证法",
                "context_snippet": "黑格尔的辨证法思想",
            },
            {
                "term_id": term.term_id,
                "page_index": 2,
                "block_id": "p2-b3",
                "matched_text": "辨证法",
                "suggested_text": "辩证法",
                "context_snippet": "唯物辨证法基础",
            },
        ],
    )
    assert len(inserted) == 2
    assert inserted[0].to_dict()["status"] == "pending"
    assert len(store.list_glossary_occurrences(1, page_index=2)) == 1

    # Empty batch returns 0 cleanly
    _, zero_count = store.apply_occurrence_batch(1, [])
    assert zero_count == 0

    token, updated = store.apply_occurrence_batch(
        1,
        [occ.occurrence_id for occ in inserted],
        target_status="applied",
    )
    assert updated == 2
    assert len(store.list_glossary_occurrences(1, status="applied")) == 2

    reverted = store.rollback_occurrence_batch(1, token)
    assert reverted == 2
    assert len(store.list_glossary_occurrences(1, status="rolled_back")) == 2


def test_stage_runs_calibration_and_release_bundle_dashboard(tmp_path: Path) -> None:
    store = CommercialEditorialStore(tmp_path / "full.db")
    store.initialize()

    stage = store.record_stage_run(
        1,
        workflow_run_uid="run-001",
        stage_name="scan_restore",
        status="completed",
        input_fingerprint="abc123",
        config_fingerprint="cfg999",
        duration_ms=145.67,
        artifact_path="/tmp/out.png",
        message="ok",
        metrics={"pages": 12},
    )
    assert stage.stage_name == "scan_restore"
    assert stage.to_dict()["duration_ms"] == 145.67
    assert len(store.list_stage_runs(1, workflow_run_uid="run-001")) == 1

    cal1 = store.save_calibration_profile(
        1,
        profile_name="Aged Paper Pass 1",
        preset_id="aged_yellowed",
        sample_pages=[0, 5, 10],
        parameters={"bleed_strength": 0.65},
        before_metrics={"overall_score": 61.0},
        after_metrics={"overall_score": 84.5},
        readiness_before=61.0,
        readiness_after=84.5,
        activate=True,
    )
    cal2 = store.save_calibration_profile(
        1,
        profile_name="Woodblock Pass 2",
        preset_id="ancient_woodblock",
        sample_pages=[0, 2],
        parameters={"bleed_strength": 0.8},
        before_metrics={"overall_score": 58.0},
        after_metrics={"overall_score": 88.2},
        readiness_before=58.0,
        readiness_after=88.2,
        activate=True,
    )
    active = store.get_active_calibration_profile(1)
    assert active is not None
    assert active.profile_id == cal2.profile_id
    assert active.to_dict()["readiness_delta"] == 30.2
    assert len(store.list_calibration_profiles(1)) == 2
    assert cal1.profile_id != cal2.profile_id

    rel = store.record_release_bundle(
        1,
        book_title="江南旧事",
        theme_id="modern-cjk-literary",
        formats=["epub3", "pdf_print", "html5"],
        output_dir=str(tmp_path / "release"),
        manifest_path=str(tmp_path / "release" / "release_manifest.json"),
        manifest_sha256="a" * 64,
        preflight_score=96.5,
        preflight_passed=True,
        onix_included=True,
        total_bytes=48200,
        artifact_summary={"count": 3},
    )
    assert rel.book_title == "江南旧事"
    assert rel.to_dict()["onix_included"] is True
    assert len(store.list_release_bundles(1)) == 1

    summary = store.summarize_project_commercial_state(1)
    assert summary["stage_run_count"] == 1
    assert summary["release_bundle_count"] == 1
    assert summary["active_calibration"]["preset_id"] == "ancient_woodblock"
    assert len(summary["recent_releases"]) == 1

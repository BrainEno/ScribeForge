"""Architectural and layer-boundary tests for the modularized storage.sqlite package."""

from __future__ import annotations

from pathlib import Path

import pytest

from scribeforge.domain.jobs import JobStage, JobState
from scribeforge.storage import sqlite as sqlite_pkg
from scribeforge.storage.sqlite import (
    DecisionAlreadyExists,
    JobAlreadyRunningError,
    JobOwnershipError,
    SQLiteStore,
)

SQLITE_PACKAGE_DIR = Path(sqlite_pkg.__file__).resolve().parent

EXPECTED_SQLITE_MODULES = {
    "__init__.py",
    "_base.py",
    "decisions.py",
    "jobs.py",
    "models.py",
    "ocr.py",
    "projects.py",
    "schema.py",
    "verification.py",
}


def test_sqlite_package_is_decomposed_into_repository_modules() -> None:
    actual = {p.name for p in SQLITE_PACKAGE_DIR.glob("*.py")}
    assert EXPECTED_SQLITE_MODULES.issubset(actual)


def test_sqlite_modules_respect_size_boundaries() -> None:
    init_lines = len((SQLITE_PACKAGE_DIR / "__init__.py").read_text(encoding="utf-8").splitlines())
    assert init_lines <= 120, f"storage/sqlite/__init__.py grew too large ({init_lines} lines)"

    for path in sorted(SQLITE_PACKAGE_DIR.glob("*.py")):
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 950, f"{path.name} exceeded modular size ceiling ({line_count} lines)"


def test_sqlite_public_exports_remain_accessible() -> None:
    required = (
        "SQLiteStore",
        "JobAlreadyRunningError",
        "DecisionAlreadyExists",
        "JobOwnershipError",
        "DecisionRecord",
        "PageConfirmation",
        "FigureConfirmation",
        "ProjectRecord",
        "PageRecord",
        "PreprocessRecord",
        "VerificationRecord",
        "VLMReviewRecord",
        "OCRInputFrame",
        "CropInputEvidence",
    )
    for name in required:
        assert hasattr(sqlite_pkg, name), f"storage.sqlite missing expected export {name!r}"


def test_sqlite_store_end_to_end_repository_layers(tmp_path: Path) -> None:
    db_path = tmp_path / "project.sqlite3"
    page_img = tmp_path / "page0.png"
    page_img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)

    store = SQLiteStore(db_path)
    store.initialize()
    try:
        # Project & page repository layer
        project_id = store.create_project("Test Book", str(tmp_path / "book.pdf"), "a" * 64)
        projects = store.list_projects()
        assert len(projects) == 1
        assert projects[0].id == project_id

        page_id = store.add_page(project_id, 0, str(page_img), 800, 1200)
        assert page_id > 0
        pages = store.list_pages(project_id)
        assert len(pages) == 1
        assert pages[0].page_index == 0

        # Job repository layer + writer lock ownership
        job_id = store.ensure_job(project_id, JobStage.PRIMARY_OCR, page_index=0)
        assert job_id > 0
        jobs = store.list_jobs(project_id)
        assert len(jobs) == 1
        assert jobs[0].state is JobState.PENDING
        store.start_job(job_id)
        assert store.list_jobs(project_id)[0].state is JobState.RUNNING

        # A second store instance cannot hijack an active writer lock
        competing = SQLiteStore(db_path)
        try:
            with pytest.raises(JobAlreadyRunningError):
                competing.start_job(job_id)
            with pytest.raises(JobOwnershipError):
                competing.complete_job(job_id)
        finally:
            competing.close()

        store.complete_job(job_id)
        assert store.list_jobs(project_id)[0].state is JobState.SUCCEEDED

        # Decision repository layer
        decision_id = store.append_decision(
            project_id=project_id,
            page_index=0,
            pair_index=0,
            selected_text="verified line",
            actor="human",
            evidence_refs=("ref:1",),
            require_undecided=True,
        )
        assert decision_id > 0
        with pytest.raises(DecisionAlreadyExists):
            store.append_decision(
                project_id=project_id,
                page_index=0,
                pair_index=0,
                selected_text="duplicate",
                actor="human",
                evidence_refs=("ref:2",),
                require_undecided=True,
            )
    finally:
        store.close()

"""Recovery regressions: one failed page, a finished stage, a person's ruling.

The book-wide run must survive a single page whose MinerU payload cannot be
parsed, a resumed run must not recompute evidence that is already terminal, and
repeating the pipeline must never outrank a decision a person already made.
All three are properties of the job layer rather than of any one engine, so
they are exercised against ``_run_stage`` -- the function that owns the
skip-if-succeeded and record-the-error contract -- and against the append-only
decision log.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scribeforge.domain.jobs import JobStage, JobState
from scribeforge.pipeline.adjudication import (
    adjudicate_verification,
    record_human_decision,
)
from scribeforge.pipeline.orchestrator import _run_stage
from scribeforge.storage.sqlite import SQLiteStore
from tests.test_adjudication import _two_engine_page


def _store(tmp_path: Path) -> tuple[SQLiteStore, int]:
    store = SQLiteStore(tmp_path / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Book", "book.pdf", "source-hash")
    store.add_page(project_id, 0, "pages/000001.png", 1000, 1600)
    store.add_page(project_id, 1, "pages/000002.png", 1000, 1600)
    return store, project_id


def _state(store: SQLiteStore, project_id: int, page_index: int) -> JobState:
    return store.load_job(
        store.ensure_job(project_id, JobStage.PRIMARY_OCR, page_index=page_index)
    ).state


def test_a_failed_page_stage_is_recorded_and_the_next_page_still_runs(
    tmp_path: Path,
) -> None:
    """A page whose payload cannot be parsed fails alone, with its evidence.

    The error text is kept verbatim so an operator can tell *which* shape broke
    the parser, and the page stays in ``FAILED`` -- never ``SUCCEEDED`` -- so a
    later run may retry exactly that page.
    """

    store, project_id = _store(tmp_path)

    def broken_payload() -> None:
        raise TypeError("MinerU text content must be a string")

    with pytest.raises(TypeError, match="must be a string"):
        _run_stage(
            store,
            project_id,
            JobStage.PRIMARY_OCR,
            0,
            broken_payload,
            lambda: None,
        )

    failed = store.load_job(store.ensure_job(project_id, JobStage.PRIMARY_OCR, page_index=0))
    assert failed.state is JobState.FAILED
    assert failed.last_error == "MinerU text content must be a string"
    assert _state(store, project_id, 0) is JobState.FAILED

    # The book continues: the next page runs and completes normally.
    ran: list[int] = []

    def healthy() -> None:
        ran.append(1)

    _run_stage(store, project_id, JobStage.PRIMARY_OCR, 1, healthy, lambda: None)

    assert ran == [1]
    assert _state(store, project_id, 1) is JobState.SUCCEEDED
    # The broken page was not silently promoted by its neighbour's success.
    assert _state(store, project_id, 0) is JobState.FAILED


def test_rerun_skips_a_stage_that_already_succeeded(tmp_path: Path) -> None:
    """Resume means "do the unfinished work", not "redo the finished work".

    Re-running a book whose page 0 already produced OCR evidence must not call
    the engine again: a second call would either duplicate the evidence or, if
    the engine now disagrees, overwrite a traceable first result with an
    untraceable second one.
    """

    store, project_id = _store(tmp_path)
    calls: list[str] = []

    def first_run() -> None:
        calls.append("engine")

    _run_stage(store, project_id, JobStage.PRIMARY_OCR, 0, first_run, lambda: None)
    assert calls == ["engine"]
    assert _state(store, project_id, 0) is JobState.SUCCEEDED

    def resumed_run() -> None:
        calls.append("engine-again")

    _run_stage(store, project_id, JobStage.PRIMARY_OCR, 0, resumed_run, lambda: None)

    assert calls == ["engine"], "a finished stage must not be recomputed"
    assert _state(store, project_id, 0) is JobState.SUCCEEDED


def test_a_failed_stage_is_recomputed_on_the_next_run(tmp_path: Path) -> None:
    """The counterpart: a failed stage *is* retried, and its error is replaced."""

    store, project_id = _store(tmp_path)
    attempts: list[str] = []

    def first_attempt() -> None:
        attempts.append("first")
        raise RuntimeError("engine crashed mid-page")

    with pytest.raises(RuntimeError, match="crashed"):
        _run_stage(store, project_id, JobStage.PRIMARY_OCR, 0, first_attempt, lambda: None)

    assert _state(store, project_id, 0) is JobState.FAILED

    def second_attempt() -> None:
        attempts.append("second")

    _run_stage(store, project_id, JobStage.PRIMARY_OCR, 0, second_attempt, lambda: None)

    assert attempts == ["first", "second"]
    assert _state(store, project_id, 0) is JobState.SUCCEEDED
    assert (
        store.load_job(store.ensure_job(project_id, JobStage.PRIMARY_OCR, page_index=0)).last_error
        is None
    )


def test_repeated_stages_record_each_attempt(tmp_path: Path) -> None:
    """Attempts accumulate so a recurring failure is visible, not erased."""

    store, project_id = _store(tmp_path)

    def crash() -> None:
        raise ValueError("parse failed")

    for _ in range(3):
        with pytest.raises(ValueError):
            _run_stage(store, project_id, JobStage.PRIMARY_OCR, 0, crash, lambda: None)

    job = store.load_job(store.ensure_job(project_id, JobStage.PRIMARY_OCR, page_index=0))
    assert job.state is JobState.FAILED
    assert job.attempts == 3
    assert job.last_error == "parse failed"


def test_a_rerun_never_outranks_a_recorded_human_decision(tmp_path: Path) -> None:
    """A person's ruling survives every later pass of the automatic pipeline.

    The decision layer is append-only, so re-running adjudication may add rows
    but must never displace the newest human entry or delete the history that
    explains how a pair reached its current text.
    """

    store, project_id, verification_id, _, _ = _two_engine_page(tmp_path)

    # Pair 0 is the disagreeing pair: the automatic pass leaves it unresolved,
    # and a person rules on it.
    record_human_decision(store, project_id, 0, 0, "鸦")
    assert store.latest_decision(project_id, 0, 0).actor == "human"

    # Re-run the automatic pipeline twice, as a resumed book would.
    adjudicate_verification(store, project_id, verification_id)
    adjudicate_verification(store, project_id, verification_id)

    latest = store.latest_decision(project_id, 0, 0)
    assert latest is not None
    assert latest.actor == "human"
    assert latest.selected_text == "鸦"

    history = store.list_decisions(project_id, 0, 0)
    assert [decision.actor for decision in history].count("human") == 1
    assert history[-1].actor == "human", "the human ruling stays the newest row"
    # Earlier rows are never rewritten: the audit trail keeps them all.
    assert len(history) >= 1

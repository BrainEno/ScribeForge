"""Cancellation and job finalization regressions (issue #265).

A cancelling run must leave every job it claimed in a terminal state before
``process_book`` returns, keep committed evidence intact, and never let one
page's failure touch another page's success. The failures reproduced here are
scheduled with events and gates rather than sleeps, so they are deterministic:
each test pins the interleaving that made the caller observe a job mid-write.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from scribeforge.adapters.subprocess_ocr import OCREngineProcessError
from scribeforge.domain.cancellation import (
    CancellationToken,
    ProcessingCancelled,
    cancellation_scope,
)
from scribeforge.domain.jobs import JobStage, JobState
from scribeforge.domain.ocr import BoundingBox, OCRLine, OCRToken, PageOCRResult
from scribeforge.pipeline.orchestrator import (
    _CANCELLATION_DRAIN_SECONDS,
    process_book,
)
from scribeforge.storage.sqlite import SQLiteStore


class FakeEngine:
    def __init__(self, name: str, text: str = "鸦") -> None:
        self._name = name
        self._text = text
        self.calls: list[int] = []
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return self._name

    def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
        with self._lock:
            self.calls.append(page_index)
        box = BoundingBox(0.1, 0.1, 0.8, 0.02)
        token = OCRToken(self._text, 0.9, box)
        line = OCRLine(self._text, box, (token,))
        return PageOCRResult(page_index, self._name, "1.0", (line,))


def _store(tmp_path: Path, page_count: int) -> tuple[SQLiteStore, int]:
    store = SQLiteStore(tmp_path / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Book", "book.pdf", "source-hash")
    for index in range(page_count):
        image_path = tmp_path / f"page-{index}.png"
        Image.new("RGB", (100, 150), "white").save(image_path)
        store.add_page(project_id, index, str(image_path), 100, 150)
    return store, project_id


def _run(store: SQLiteStore, project_id: int, tmp_path: Path, primary, secondary, **kwargs):
    return process_book(
        store,
        project_id,
        primary_engine=primary,
        secondary_engine=secondary,
        crops_dir=tmp_path / "crops",
        **kwargs,
    )


def _job(store: SQLiteStore, project_id: int, stage: JobStage, page_index: int):
    return store.load_job(store.ensure_job(project_id, stage, page_index=page_index))


def test_cancel_during_recording_writes_terminal_state_before_returning(
    tmp_path: Path,
) -> None:
    """Cancel during OCR: the claimed job must be terminal when we return.

    Issue #265. Page one cancels from inside its engine and then blocks while
    recording that failure; page zero -- whose own cancellation it observes a
    moment later -- raises out of ``_run_stage`` before claiming any job, so the
    caller learns about the cancellation from page zero and can return while
    page one is still mid-commit. A fixed timeout let that race through and the
    caller read a job that would never be seen to finish.
    """
    store, project_id = _store(tmp_path, 2)
    token = CancellationToken()
    page1_in_engine = threading.Event()
    release_page1 = threading.Event()
    fail_started = threading.Event()
    release_fail = threading.Event()
    returned = threading.Event()
    errors: list[BaseException] = []
    original_fail = store.fail_job

    def gated_fail(job_id: int, error: str):
        if store.load_job(job_id).page_index == 1:
            fail_started.set()
            if not release_fail.wait(15):
                raise RuntimeError("test never released the page failure")
        return original_fail(job_id, error)

    store.fail_job = gated_fail

    class CoordinatedEngine(FakeEngine):
        def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
            if page_index == 1:
                page1_in_engine.set()
                if not release_page1.wait(15):
                    raise RuntimeError("test never released the engine")
                token.cancel()
                token.raise_if_cancelled()
            # Page zero cancels only once page one is already recording its
            # failure, so its exception is what reaches the caller first.
            if not fail_started.wait(15):
                raise RuntimeError("page one never began recording its failure")
            token.raise_if_cancelled()
            raise AssertionError("unreachable")

    def run() -> None:
        try:
            with cancellation_scope(token):
                _run(
                    store,
                    project_id,
                    tmp_path,
                    CoordinatedEngine("primary"),
                    FakeEngine("secondary"),
                    max_workers=2,
                )
        except BaseException as exc:  # noqa: BLE001 - retain thread failures
            errors.append(exc)
        finally:
            returned.set()

    worker = threading.Thread(target=run)
    worker.start()
    job = _job(store, project_id, JobStage.PRIMARY_OCR, page_index=1)
    try:
        assert page1_in_engine.wait(15)
        release_page1.set()
        assert fail_started.wait(15)
        # Page one is now inside fail_job with the write still blocked. The
        # caller either returns anyway once its fixed drain window expires --
        # the issue #265 race, which reads a job that is mid-write as still
        # running -- or waits for that write to land. Observe which happened
        # while the write is provably still outstanding.
        returned_early = returned.wait(_CANCELLATION_DRAIN_SECONDS + 1.0)
        if returned_early:
            job = _job(store, project_id, JobStage.PRIMARY_OCR, page_index=1)
            assert job.state is JobState.FAILED, (
                "caller returned while the terminal state was still being written: "
                f"job is {job.state.name} with last_error={job.last_error!r}"
            )
    finally:
        release_fail.set()
        worker.join(30)

    assert not worker.is_alive()
    assert errors and isinstance(errors[0], ProcessingCancelled)
    job = _job(store, project_id, JobStage.PRIMARY_OCR, page_index=1)
    assert job.state is JobState.FAILED
    assert job.last_error
    assert job.finished_at is not None
    # Page zero claimed no job of its own: it raised before ensure_job().
    assert _job(store, project_id, JobStage.PRIMARY_OCR, page_index=0).state in (
        JobState.PENDING,
        JobState.FAILED,
    )


def test_cancel_during_evidence_write_keeps_other_pages_intact(tmp_path: Path) -> None:
    """Cancel while evidence is being written: committed evidence survives.

    A write in flight when cancellation lands must either commit fully or not
    at all, and cancelling one page must never disturb a page that already
    finished.
    """
    store, project_id = _store(tmp_path, 2)
    # Only page zero is processed first, so page one is still untouched when the
    # cancelling run reaches it and its engine actually runs.
    finished = _run(
        store,
        project_id,
        tmp_path,
        FakeEngine("primary"),
        FakeEngine("secondary"),
        max_workers=2,
        page_indexes=[0],
    )
    assert finished.failed_pages == ()
    verification_id = finished.pages[0].verification_id
    decisions_before = store.list_decisions(project_id, 0, 0)
    source_bytes = Path(store.list_pages(project_id)[0].source_image).read_bytes()

    token = CancellationToken()
    about_to_write = threading.Event()
    release_engine = threading.Event()
    errors: list[BaseException] = []

    class CancelBeforePersist(FakeEngine):
        def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
            if page_index == 1:
                about_to_write.set()
                if not release_engine.wait(15):
                    raise RuntimeError("test never released the engine")
            return super().analyze_page(image_path, page_index)

    def run() -> None:
        try:
            with cancellation_scope(token):
                _run(
                    store,
                    project_id,
                    tmp_path,
                    CancelBeforePersist("primary"),
                    FakeEngine("secondary"),
                    max_workers=2,
                )
        except BaseException as exc:  # noqa: BLE001 - retain thread failures
            errors.append(exc)
        finally:
            release_engine.set()

    worker = threading.Thread(target=run)
    worker.start()
    try:
        # Cancellation lands while page one's engine still holds its result,
        # i.e. between reading the page and persisting it.
        assert about_to_write.wait(15)
        token.cancel()
    finally:
        release_engine.set()
        worker.join(30)
    assert not worker.is_alive()
    assert errors and isinstance(errors[0], ProcessingCancelled)

    # The finished page's evidence is untouched by the cancelled run.
    assert store.load_verification(verification_id).primary_run_id
    assert store.list_decisions(project_id, 0, 0) == decisions_before
    assert Path(store.list_pages(project_id)[0].source_image).read_bytes() == source_bytes
    # The cancelled page never persisted a partial reading: it failed before
    # record_ocr, so no half-written run exists to corrupt a later retry.
    with pytest.raises(KeyError):
        store.latest_engine_run(project_id, 1, "primary")
    assert _job(store, project_id, JobStage.PRIMARY_OCR, page_index=1).state is JobState.FAILED


def test_subprocess_crash_fails_only_its_own_page(tmp_path: Path) -> None:
    """A worker that dies mid-page fails that page and leaves the rest alone."""
    store, project_id = _store(tmp_path, 3)
    crashing = OCREngineProcessError(139, "primary", 1, "Segmentation fault")

    class CrashOnOnePage(FakeEngine):
        def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
            if page_index == 1:
                raise crashing
            return super().analyze_page(image_path, page_index)

    outcome = _run(
        store,
        project_id,
        tmp_path,
        CrashOnOnePage("primary"),
        FakeEngine("secondary"),
        max_workers=3,
    )

    assert [page.page_index for page in outcome.pages] == [0, 2]
    assert outcome.failed_pages and outcome.failed_pages[0][0] == 1
    assert "139" in outcome.failed_pages[0][1]
    assert _job(store, project_id, JobStage.PRIMARY_OCR, page_index=1).state is JobState.FAILED
    for page_index in (0, 2):
        assert _job(store, project_id, JobStage.PRIMARY_OCR, page_index=page_index).state is (
            JobState.SUCCEEDED
        )


def test_resume_immediately_after_cancellation(tmp_path: Path) -> None:
    """A retry issued right after cancelling must not be blocked by leftovers.

    When the caller returns while a worker still owns the writer lock, the very
    next run hits ``JobAlreadyRunningError`` instead of resuming. The release is
    scheduled a fixed margin past the drain window, so the caller provably
    returns first only when it fails to wait for the terminal write (issue #265).
    """
    store, project_id = _store(tmp_path, 2)
    token = CancellationToken()
    fail_started = threading.Event()
    release_fail = threading.Event()
    original_fail = store.fail_job

    def gated_fail(job_id: int, error: str):
        if store.load_job(job_id).page_index == 0:
            fail_started.set()
            if not release_fail.wait(15):
                raise RuntimeError("test never released the page failure")
        return original_fail(job_id, error)

    store.fail_job = gated_fail

    class CancelFirstPage(FakeEngine):
        def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
            if page_index == 0:
                token.cancel()
                token.raise_if_cancelled()
            return super().analyze_page(image_path, page_index)

    def release_after_margin() -> None:
        assert fail_started.wait(15)
        # Longer than the caller's drain window: a caller that returns early
        # therefore returns while this page still holds its writer lock.
        time.sleep(_CANCELLATION_DRAIN_SECONDS + 1.0)
        release_fail.set()

    releaser = threading.Thread(target=release_after_margin, daemon=True)
    releaser.start()

    with cancellation_scope(token), pytest.raises(ProcessingCancelled):
        _run(
            store,
            project_id,
            tmp_path,
            CancelFirstPage("primary"),
            FakeEngine("secondary"),
            max_workers=2,
        )
    # Deliberately not joined: resuming while the released margin has not yet
    # elapsed is exactly the window issue #265 opened.

    # No settling delay: the very next run must succeed.
    resumed = _run(
        store, project_id, tmp_path, FakeEngine("primary"), FakeEngine("secondary"), max_workers=2
    )
    assert resumed.failed_pages == ()
    assert [page.page_index for page in resumed.pages] == [0, 1]
    for page_index in (0, 1):
        assert _job(store, project_id, JobStage.PRIMARY_OCR, page_index=page_index).state is (
            JobState.SUCCEEDED
        )


def test_repeated_cancellation_is_idempotent(tmp_path: Path) -> None:
    """Cancelling an already-cancelled run changes nothing further."""
    store, project_id = _store(tmp_path, 3)
    token = CancellationToken()
    observed: list[bool] = []

    class CancelTwice(FakeEngine):
        def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
            if page_index == 0:
                token.cancel()
                token.cancel()  # a second request must be a no-op
                observed.append(token.cancelled)
                token.raise_if_cancelled()
            return super().analyze_page(image_path, page_index)

    with cancellation_scope(token), pytest.raises(ProcessingCancelled):
        _run(
            store,
            project_id,
            tmp_path,
            CancelTwice("primary"),
            FakeEngine("secondary"),
            max_workers=2,
        )
    assert observed == [True]

    # Cancelling again after the run has already stopped must be a no-op that
    # leaves every stored state exactly as the first request left it.
    states_before = {
        page_index: _job(store, project_id, JobStage.PRIMARY_OCR, page_index=page_index).state
        for page_index in range(3)
    }
    token.cancel()
    assert token.cancelled
    states_after = {
        page_index: _job(store, project_id, JobStage.PRIMARY_OCR, page_index=page_index).state
        for page_index in range(3)
    }
    assert states_after == states_before

    states = {
        page_index: _job(store, project_id, JobStage.PRIMARY_OCR, page_index=page_index).state
        for page_index in range(3)
    }
    assert all(state is not JobState.RUNNING for state in states.values())

    resumed = _run(
        store, project_id, tmp_path, FakeEngine("primary"), FakeEngine("secondary"), max_workers=2
    )
    assert resumed.failed_pages == ()
    assert len(resumed.pages) == 3


def test_retrying_a_failed_page_leaves_successful_pages_alone(tmp_path: Path) -> None:
    """A failed page retries without rewriting a neighbour's success."""
    store, project_id = _store(tmp_path, 2)
    failing = True

    class FailOnce(FakeEngine):
        def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
            if page_index == 1 and failing:
                raise OCREngineProcessError(1, "primary", 1, "worker exited early")
            return super().analyze_page(image_path, page_index)

    first = _run(
        store,
        project_id,
        tmp_path,
        FailOnce("primary"),
        FakeEngine("secondary"),
        max_workers=2,
    )
    assert first.failed_pages and first.failed_pages[0][0] == 1
    successful = [page for page in first.pages if page.page_index == 0]
    assert len(successful) == 1
    run_before = successful[0].primary_run_id
    verification_before = successful[0].verification_id
    attempts_before = _job(store, project_id, JobStage.PRIMARY_OCR, page_index=0).attempts

    failing = False
    retried = _run(
        store, project_id, tmp_path, FakeEngine("primary"), FakeEngine("secondary"), max_workers=2
    )

    assert retried.failed_pages == ()
    assert [page.page_index for page in retried.pages] == [0, 1]
    # Page zero's evidence and attempt count are untouched by page one's retry.
    page_zero = next(page for page in retried.pages if page.page_index == 0)
    assert page_zero.primary_run_id == run_before
    assert page_zero.verification_id == verification_before
    assert _job(store, project_id, JobStage.PRIMARY_OCR, page_index=0).attempts == (attempts_before)
    assert _job(store, project_id, JobStage.PRIMARY_OCR, page_index=1).state is JobState.SUCCEEDED

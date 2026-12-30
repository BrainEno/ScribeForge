from __future__ import annotations

import hashlib
import io
import json
import platform
import sys
import time
import zipfile
from collections.abc import Sequence
from pathlib import Path
from queue import Queue
from threading import Thread

import pytest
from PIL import Image

from scribeforge import cli as cli_module
from scribeforge.cli import (
    Engines,
    build_parser,
    default_benchmark_engine_factory,
    default_engine_factory,
    main,
    run,
)
from scribeforge.domain.cancellation import CancellationToken
from scribeforge.domain.jobs import JobStage
from scribeforge.domain.ocr import BoundingBox, OCRLine, OCRToken, PageOCRResult
from scribeforge.domain.vlm import VLMReading
from scribeforge.pipeline.orchestrator import process_book
from scribeforge.runtime import probe as runtime_probe
from scribeforge.runtime.models import RuntimeLayout
from scribeforge.storage.sqlite import SQLiteStore


class FakeEngine:
    """Deterministic OCR engine standing in for a managed worker."""

    def __init__(self, name: str, text: str) -> None:
        self._name = name
        self._text = text

    @property
    def name(self) -> str:
        return self._name

    def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
        box = BoundingBox(0.1, 0.1, 0.8, 0.02)
        token = OCRToken(self._text, 0.9, box)
        line = OCRLine(self._text, box, (token,))
        return PageOCRResult(page_index, self._name, "1.0", (line,))


class ExplodingEngine:
    def __init__(self, name: str) -> None:
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
        raise RuntimeError("engine crashed")


class FakeReviewer:
    """A reviewer that corroborates the primary engine's reading.

    A vision model's answer is only accepted when it agrees with one of the
    engines (issue #76), so a fake that invented a third text would leave every
    pair unresolved and test the wrong path.
    """

    def transcribe_crop(self, image_path: str, page_index: int, pair_index: int) -> VLMReading:
        return VLMReading(page_index, pair_index, "fake-vlm", "1.0", "鸦", False)


class UncertainReviewer:
    def transcribe_crop(self, image_path: str, page_index: int, pair_index: int) -> VLMReading:
        return VLMReading(page_index, pair_index, "fake-vlm", "1.0", "maybe", True)


def _book(tmp_path: Path) -> Path:
    book = tmp_path / "book.png"
    Image.new("RGB", (80, 120), "white").save(book)
    return book


_DEFAULT_REVIEWER = object()


def _factory(
    *, secondary: bool = True, reviewer: object = _DEFAULT_REVIEWER, text: str | None = None
):
    chosen_reviewer = FakeReviewer() if reviewer is _DEFAULT_REVIEWER else reviewer

    def factory(runtime_root: Path) -> Engines:
        secondary_engine = (
            FakeEngine("secondary", text if text is not None else "雅")
            if secondary
            else ExplodingEngine("secondary")
        )
        return Engines(
            primary=FakeEngine("primary", text if text is not None else "鸦"),
            secondary=secondary_engine,
            reviewer=chosen_reviewer,
        )

    return factory


def test_parser_requires_a_command() -> None:
    with pytest.raises(SystemExit):
        run([])


def test_process_command_imports_and_orchestrates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"

    code = run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())

    captured = capsys.readouterr()
    assert code == 0
    assert "imported 1 new page" in captured.out
    assert "0 failed" in captured.out
    assert "recorded 1 decision(s)" in captured.out
    assert "0 pair(s) need review" in captured.out

    store = SQLiteStore(store_dir / "project.sqlite3")
    projects = store.list_projects()
    assert len(projects) == 1
    assert projects[0].title == "book"
    assert [page.page_index for page in store.list_pages(projects[0].id)] == [0]
    stages = {job.stage for job in store.list_jobs(projects[0].id)}
    assert JobStage.PRIMARY_OCR in stages
    assert JobStage.VLM_REVIEW in stages


def test_process_command_defaults_store_next_to_book(tmp_path: Path) -> None:
    book = _book(tmp_path)

    code = run(["process", str(book)], engine_factory=_factory())

    assert code == 0
    assert (tmp_path / "book.scribeforge" / "project.sqlite3").exists()


def test_process_command_reports_partial_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)

    code = run(
        ["process", str(book), "--store", str(tmp_path / "store")],
        engine_factory=_factory(secondary=False),
    )

    captured = capsys.readouterr()
    assert code == 1
    assert "1 failed" in captured.out
    assert "page 0: engine crashed" in captured.out


def test_process_command_reports_pairs_needing_review(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)

    code = run(
        ["process", str(book), "--store", str(tmp_path / "store")],
        engine_factory=_factory(reviewer=UncertainReviewer()),
    )

    captured = capsys.readouterr()
    assert code == 0
    assert "recorded 0 decision(s)" in captured.out
    assert "1 pair(s) need review" in captured.out


def test_process_command_rejects_missing_book(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = run(
        ["process", str(tmp_path / "nope.pdf"), "--store", str(tmp_path / "store")],
        engine_factory=_factory(),
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "not found" in captured.err.lower()


def test_process_command_rejects_unsupported_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = tmp_path / "scan.tiff"
    book.write_bytes(b"not really an image")

    code = run(
        ["process", str(book), "--store", str(tmp_path / "store")],
        engine_factory=_factory(),
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "unsupported" in captured.err.lower()


def test_process_command_is_resumable_across_runs(tmp_path: Path) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"

    assert run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory()) == 0
    assert run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory()) == 0

    store = SQLiteStore(store_dir / "project.sqlite3")
    projects = store.list_projects()
    assert len(projects) == 1
    assert [page.page_index for page in store.list_pages(projects[0].id)] == [0]


def test_process_rejects_a_different_pdf_for_an_existing_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _book(tmp_path)
    second = tmp_path / "second.png"
    Image.new("RGB", (80, 120), "white").save(second)
    store_dir = tmp_path / "shared-store"

    assert run(["process", str(first), "--store", str(store_dir)], engine_factory=_factory()) == 0
    capsys.readouterr()

    code = run(["process", str(second), "--store", str(store_dir)], engine_factory=_factory())

    captured = capsys.readouterr()
    assert code == 2
    assert "source mismatch" in captured.err.lower()
    assert "source path differs" in captured.err.lower()
    store = SQLiteStore(store_dir / "project.sqlite3")
    projects = store.list_projects()
    assert len(projects) == 1
    assert projects[0].source_uri == str(first.resolve())


def test_process_rejects_source_content_changed_after_import(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"

    assert run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory()) == 0
    capsys.readouterr()
    Image.new("RGB", (81, 120), "white").save(book)

    code = run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())

    captured = capsys.readouterr()
    assert code == 2
    assert "source sha-256 differs" in captured.err.lower()
    assert "evidence was not modified" in captured.err.lower()


def test_process_resolves_relative_source_paths_before_persisting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = _book(tmp_path)
    monkeypatch.chdir(tmp_path)
    store_dir = tmp_path / "store"

    code = run(["process", "book.png", "--store", str(store_dir)], engine_factory=_factory())

    assert code == 0
    project = SQLiteStore(store_dir / "project.sqlite3").list_projects()[0]
    assert project.source_uri == str(book.resolve())


def test_process_command_fails_when_runtime_not_installed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)

    code = run(
        [
            "process",
            str(book),
            "--store",
            str(tmp_path / "store"),
            "--runtime-root",
            str(tmp_path / "runtime"),
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "not ready" in captured.err.lower()


def test_status_reports_jobs_after_processing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(["status", "--store", str(store_dir)])

    captured = capsys.readouterr()
    assert code == 0
    assert "project 1: book" in captured.out
    assert "pages: 1" in captured.out
    assert "primary_ocr [page 0] succeeded" in captured.out
    assert "review queued: 0" in captured.out


def test_status_json_reports_page_progress_and_review_counts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    assert (
        run(
            ["process", str(book), "--store", str(store_dir)],
            engine_factory=_factory(),
        )
        == 0
    )
    capsys.readouterr()

    code = run(["status", "--store", str(store_dir), "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["schema_version"] == 1
    assert payload["store"] == str(store_dir)
    assert len(payload["projects"]) == 1
    project = payload["projects"][0]
    assert project["title"] == "book"
    assert project["pages_total"] == 1
    assert project["pages_with_both_ocr_success"] == 1
    assert project["review_queued"] == 0
    assert project["job_counts"]["failed"] == 0
    assert project["failed_jobs"] == []


def test_status_json_includes_failed_job_details(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    assert (
        run(
            ["process", str(book), "--store", str(store_dir)],
            engine_factory=_factory(secondary=False),
        )
        == 1
    )
    capsys.readouterr()

    code = run(["status", "--store", str(store_dir), "--json"])

    captured = capsys.readouterr()
    assert code == 0
    project = json.loads(captured.out)["projects"][0]
    assert project["pages_total"] == 1
    assert project["pages_with_both_ocr_success"] == 0
    assert project["job_counts"]["failed"] == 1
    assert project["failed_jobs"][0]["stage"] == "secondary_ocr"
    assert project["failed_jobs"][0]["page_index"] == 0
    assert project["failed_jobs"][0]["last_error"] == "engine crashed"


def test_status_json_emits_empty_project_collection(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_dir = tmp_path / "store"
    SQLiteStore(store_dir / "project.sqlite3").initialize()

    code = run(["status", "--store", str(store_dir), "--json"])

    captured = capsys.readouterr()
    assert code == 0
    assert json.loads(captured.out)["projects"] == []


def test_status_json_exposes_the_running_page_and_stage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    assert (
        run(
            ["process", str(book), "--store", str(store_dir)],
            engine_factory=_factory(),
        )
        == 0
    )
    store = SQLiteStore(store_dir / "project.sqlite3")
    project = store.list_projects()[0]
    store.add_page(project.id, 1, str(book.resolve()), 80, 120)
    job_id = store.ensure_job(project.id, JobStage.PRIMARY_OCR, page_index=1)
    store.start_job(job_id)
    capsys.readouterr()

    code = run(["status", "--store", str(store_dir), "--json"])

    captured = capsys.readouterr()
    assert code == 0
    project_json = json.loads(captured.out)["projects"][0]
    assert project_json["active_jobs"] == [{"stage": "primary_ocr", "page_index": 1, "attempts": 1}]


def test_status_handles_store_without_projects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_dir = tmp_path / "store"
    SQLiteStore(store_dir / "project.sqlite3").initialize()

    code = run(["status", "--store", str(store_dir)])

    captured = capsys.readouterr()
    assert code == 0
    assert "no projects" in captured.out.lower()


def test_status_rejects_missing_store(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = run(["status", "--store", str(tmp_path / "missing")])

    captured = capsys.readouterr()
    assert code == 2
    assert "no store found" in captured.err.lower()


def test_main_entrypoint_returns_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sys, "argv", ["scribeforge", "status", "--store", str(tmp_path / "missing")]
    )

    assert main() == 2


def test_process_parser_exposes_worker_deadline_and_cancel_control() -> None:
    args = build_parser().parse_args(
        [
            "process",
            "book.pdf",
            "--worker-timeout",
            "12.5",
            "--cancelable",
        ]
    )

    assert args.worker_timeout == pytest.approx(12.5)
    assert args.cancelable is True

    with pytest.raises(SystemExit):
        build_parser().parse_args(["process", "book.pdf", "--worker-timeout", "0"])


def test_process_parser_exposes_workers_option() -> None:
    parser = build_parser()

    default = parser.parse_args(["process", "book.pdf"])
    assert default.workers == 0

    explicit = parser.parse_args(["process", "book.pdf", "--workers", "4"])
    assert explicit.workers == 4

    with pytest.raises(SystemExit):
        parser.parse_args(["process", "book.pdf", "--workers", "not-a-number"])


def test_process_parser_exposes_gpu_memory_budget() -> None:
    parser = build_parser()

    default = parser.parse_args(["process", "book.pdf"])
    assert default.gpu_memory_mib is None

    explicit = parser.parse_args(["process", "book.pdf", "--gpu-memory-mib", "12288"])
    assert explicit.gpu_memory_mib == 12288

    with pytest.raises(SystemExit):
        parser.parse_args(["process", "book.pdf", "--gpu-memory-mib", "lots"])


def test_process_command_forwards_gpu_memory_budget_to_process_book(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _book_with_ink(tmp_path)
    root = tmp_path / "store"
    captured: dict[str, int | None] = {}
    real_process_book = cli_module.process_book

    def spy(store, project_id, **kwargs):
        captured["gpu_memory_mib"] = kwargs["gpu_memory_mib"]
        return real_process_book(store, project_id, **kwargs)

    monkeypatch.setattr(cli_module, "process_book", spy)
    stdout = io.StringIO()
    exit_code = run(
        ["process", str(source), "--store", str(root), "--gpu-memory-mib", "8192"],
        engine_factory=_custom_factory(BlankEngine("primary"), BlankEngine("secondary")),
        stdout=stdout,
    )

    assert exit_code == 0
    assert captured["gpu_memory_mib"] == 8192
    assert "page workers:" in stdout.getvalue()
    assert "GPU memory budget" in stdout.getvalue()


def test_process_command_forwards_workers_to_process_book(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _book_with_ink(tmp_path)
    root = tmp_path / "store"
    captured: dict[str, int] = {}
    real_process_book = cli_module.process_book

    def spy(store, project_id, **kwargs):
        captured["max_workers"] = kwargs["max_workers"]
        return real_process_book(store, project_id, **kwargs)

    monkeypatch.setattr(cli_module, "process_book", spy)
    exit_code = run(
        ["process", str(source), "--store", str(root), "--workers", "3"],
        engine_factory=_custom_factory(BlankEngine("primary"), BlankEngine("secondary")),
    )

    assert exit_code == 0
    assert captured["max_workers"] == 3


def test_furniture_cli_commands_expose_include_switch() -> None:
    parser = build_parser()
    command_arguments = (
        ("review", ["--store", "store"]),
        ("repair", ["--store", "store"]),
        ("export", ["--store", "store", "--out", "book.epub"]),
    )

    for command, arguments in command_arguments:
        default = parser.parse_args([command, *arguments])
        included = parser.parse_args([command, *arguments, "--include-page-furniture"])
        assert default.include_page_furniture is False
        assert included.include_page_furniture is True


def test_export_cli_passes_page_furniture_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scribeforge.pipeline.assembly import UnresolvedContentError

    store_dir = tmp_path / "store"
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    store.create_project("Book", "book.pdf", "hash")
    captured: list[bool] = []

    def assemble(_store: SQLiteStore, _project_id: int, *, include_page_furniture: bool) -> None:
        captured.append(include_page_furniture)
        raise UnresolvedContentError(unverified_pages=(), unresolved_pairs=())

    monkeypatch.setattr(cli_module, "assemble_verified_content", assemble)
    output = io.StringIO()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(tmp_path / "book.epub"),
            "--include-page-furniture",
        ],
        stdout=output,
    )

    assert code != 0
    assert captured == [True]


def test_repair_cli_passes_page_furniture_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scribeforge.pipeline.rounds import ProgressReport

    store_dir = tmp_path / "store"
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    store.create_project("Book", "book.pdf", "hash")
    repair_scopes: list[bool] = []
    progress_scopes: list[bool] = []

    def repair(_store: SQLiteStore, _project_id: int, **kwargs: object) -> tuple[object, ...]:
        repair_scopes.append(bool(kwargs["include_page_furniture"]))
        return ()

    def progress_report(
        _store: SQLiteStore, _project_id: int, *, include_page_furniture: bool
    ) -> ProgressReport:
        progress_scopes.append(include_page_furniture)
        return ProgressReport(
            pages=0,
            pairs=0,
            accepted_automatic=0,
            accepted_vlm=0,
            accepted_human=0,
            open_pairs=0,
            open_high_risk=0,
        )

    monkeypatch.setattr(cli_module, "repair_book", repair)
    monkeypatch.setattr(cli_module, "progress", progress_report)

    code = run(
        ["repair", "--store", str(store_dir), "--include-page-furniture", "--json"],
        engine_factory=_factory(),
        stdout=io.StringIO(),
    )

    assert code == 0
    assert repair_scopes == [True]
    assert progress_scopes == [True]


def test_process_cli_passes_worker_timeout_to_managed_engines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    captured: list[float] = []

    def default_factory(runtime_root: Path, *, worker_timeout_seconds: float) -> Engines:
        captured.append(worker_timeout_seconds)
        return _factory()(runtime_root)

    monkeypatch.setattr(cli_module, "default_engine_factory", default_factory)

    code = run(
        [
            "process",
            str(book),
            "--store",
            str(store_dir),
            "--worker-timeout",
            "8.25",
        ],
        stdout=io.StringIO(),
    )

    assert code == 0
    assert captured == [pytest.approx(8.25)]


def test_cancel_control_reads_versioned_json_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    token = CancellationToken()
    monkeypatch.setattr(
        cli_module.sys,
        "stdin",
        io.StringIO(
            'not-json\n{"schema_version":2,"type":"cancel"}\n{"schema_version":1,"type":"cancel"}\n'
        ),
    )

    cli_module._start_cancel_control(token)
    deadline = time.monotonic() + 1
    while not token.cancelled and time.monotonic() < deadline:
        time.sleep(0.005)

    assert token.cancelled is True


def test_cancelled_import_is_visible_and_retryable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    output = io.StringIO()
    monkeypatch.setattr(
        cli_module,
        "_start_cancel_control",
        lambda token: token.cancel(),
    )

    cancelled_code = run(
        ["process", str(book), "--store", str(store_dir), "--cancelable"],
        engine_factory=_factory(),
        stdout=output,
    )

    store = SQLiteStore(store_dir / "project.sqlite3")
    project_id = store.list_projects()[0].id
    import_job_id = store.ensure_job(project_id, JobStage.IMPORT)
    failed_import = store.load_job(import_job_id)
    assert cancelled_code == 130
    assert "processing cancelled" in output.getvalue().lower()
    assert failed_import.state.value == "failed"
    assert "cancel" in (failed_import.last_error or "").lower()
    assert store.list_pages(project_id) == ()

    retry_code = run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_factory(),
        stdout=io.StringIO(),
    )

    assert retry_code == 0
    assert store.load_job(import_job_id).state.value == "succeeded"
    assert store.load_job(import_job_id).attempts == 2
    assert [page.page_index for page in store.list_pages(project_id)] == [0]


def test_stdin_cancellation_stops_worker_and_cli_retry_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scribeforge.adapters.subprocess_ocr import SubprocessOCREngine
    from scribeforge.domain.jobs import JobState

    book = _book(tmp_path)
    original_bytes = book.read_bytes()
    store_dir = tmp_path / "store"
    worker = tmp_path / "fake_worker.py"
    started = tmp_path / "worker-started"
    worker.write_text(
        "import argparse,json,pathlib,time\n"
        "p=argparse.ArgumentParser()\n"
        "p.add_argument('--engine',required=True)\n"
        "p.add_argument('--started',required=True)\n"
        "p.add_argument('--hold',action='store_true')\n"
        "p.add_argument('--image',required=True)\n"
        "p.add_argument('--page-index',required=True,type=int)\n"
        "a=p.parse_args()\n"
        "pathlib.Path(a.started).write_text('started')\n"
        "time.sleep(30) if a.hold else None\n"
        "print(json.dumps({'schema_version':1,'engine':a.engine,'engine_version':'test',"
        "'page_index':a.page_index,'lines':[{'text':a.engine,'box':[0.1,0.1,0.8,0.1],"
        "'tokens':[]}]}),flush=True)\n",
        encoding="utf-8",
    )

    class QueueInput:
        def __init__(self) -> None:
            self.lines: Queue[str] = Queue()

        def __iter__(self):
            return self

        def __next__(self) -> str:
            return self.lines.get()

    control_input = QueueInput()
    monkeypatch.setattr(sys, "stdin", control_input)

    def factory(*, hold: bool):
        def build(runtime_root: Path) -> Engines:
            def engine(name: str) -> SubprocessOCREngine:
                command = [
                    sys.executable,
                    str(worker),
                    "--engine",
                    name,
                    "--started",
                    str(started),
                    *(["--hold"] if hold else []),
                ]
                return SubprocessOCREngine(name, command, timeout_seconds=30)

            return Engines(primary=engine("primary"), secondary=engine("secondary"))

        return build

    results: list[int] = []
    failures: list[BaseException] = []
    stdout_buf = io.StringIO()

    def invoke() -> None:
        try:
            results.append(
                run(
                    ["process", str(book), "--store", str(store_dir), "--cancelable"],
                    engine_factory=factory(hold=True),
                    stdout=stdout_buf,
                )
            )
        except Exception as exc:  # noqa: BLE001 - capture background CLI failures for the test
            failures.append(exc)

    thread = Thread(target=invoke)
    thread.start()
    try:
        deadline = time.monotonic() + 25
        while not started.exists() and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert started.exists(), (
            "the fake OCR worker did not start "
            f"(thread_alive={thread.is_alive()}, results={results!r}, "
            f"failures={failures!r}, stdout={stdout_buf.getvalue()!r})"
        )
        control_input.lines.put('{"schema_version":1,"type":"cancel"}\n')
        thread.join(timeout=15)
    finally:
        if thread.is_alive():
            control_input.lines.put('{"schema_version":1,"type":"cancel"}\n')
            thread.join(timeout=10)

    assert not thread.is_alive(), "the CLI did not stop after the cancellation message"
    assert failures == []
    assert results == [130]
    assert book.read_bytes() == original_bytes

    store = SQLiteStore(store_dir / "project.sqlite3")
    project_id = store.list_projects()[0].id
    page = store.list_pages(project_id)[0]
    primary_job_id = store.ensure_job(project_id, JobStage.PRIMARY_OCR, page_index=0)
    assert store.load_job(primary_job_id).state is JobState.FAILED
    assert "cancel" in (store.load_job(primary_job_id).last_error or "").lower()

    retry = run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=factory(hold=False),
        stdout=io.StringIO(),
    )

    assert retry == 0
    assert Path(page.source_image).is_file()
    assert book.read_bytes() == original_bytes
    assert store.load_job(primary_job_id).state is JobState.SUCCEEDED
    assert store.load_job(primary_job_id).attempts == 2


def test_default_engine_factory_builds_ready_runtime_engines(tmp_path: Path) -> None:
    runtime_root = tmp_path / "runtime"
    layout = RuntimeLayout(root=runtime_root)
    os_name = platform.system().lower()
    for backend in ("mineru", "paddleocr"):
        python = layout.python_executable(backend, os_name)
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_bytes(b"")
    state = {
        "schema_version": 1,
        "backends": {
            "mineru": {"state": "ready"},
            "paddleocr": {"state": "ready"},
        },
    }
    (runtime_root / "runtime-state.json").write_text(json.dumps(state), encoding="utf-8")

    engines = default_engine_factory(runtime_root, worker_timeout_seconds=42.5)

    assert engines.primary.name == "mineru"
    assert engines.secondary.name == "paddleocr"
    assert engines.primary.timeout_seconds == pytest.approx(42.5)
    assert engines.secondary.timeout_seconds == pytest.approx(42.5)
    assert engines.reviewer is None


def test_review_lists_queued_pairs_with_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_factory(reviewer=UncertainReviewer()),
    )
    capsys.readouterr()

    code = run(["review", "--store", str(store_dir)])

    captured = capsys.readouterr()
    assert code == 0
    assert "review queued: 1" in captured.out
    assert "page 0 pair 0" in captured.out
    assert 'primary="鸦"' in captured.out
    assert 'secondary="雅"' in captured.out
    assert 'vlm="maybe" uncertain=true' in captured.out
    assert "page-000001-pair-0000.png" in captured.out


def test_review_json_returns_machine_readable_evidence_and_page_assets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    assert (
        run(
            ["process", str(book), "--store", str(store_dir)],
            engine_factory=_factory(reviewer=UncertainReviewer()),
        )
        == 0
    )
    capsys.readouterr()

    code = run(["review", "--store", str(store_dir), "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["schema_version"] == 1
    project = payload["projects"][0]
    assert project["id"] == 1
    assert project["title"] == "book"
    assert project["source_uri"] == str(book.resolve())
    item = project["items"][0]
    assert item["page_index"] == 0
    assert item["pair_index"] == 0
    assert item["score"] > 0
    assert item["reasons"]
    assert item["primary_text"] == "鸦"
    assert item["secondary_text"] == "雅"
    assert item["primary_line_indexes"] == [0]
    assert item["secondary_line_indexes"] == [0]
    assert item["alignment_status"] == "matched"
    assert item["ambiguity"] is None
    assert item["vlm_text"] == "maybe"
    assert item["vlm_uncertain"] is True
    assert Path(item["source_image_path"]).is_file()
    crop = Path(item["crop_path"])
    assert crop.is_file()

    store = SQLiteStore(store_dir / "project.sqlite3")
    verification_id = store.latest_verification_id(project["id"], 0)
    reviews = store.list_vlm_reviews(verification_id)
    assert len(reviews) == 1
    assert reviews[0].reading.text == "maybe"
    assert reviews[0].reading.uncertain is True
    assert reviews[0].crop_path == str(crop)
    assert reviews[0].crop_sha256 == hashlib.sha256(crop.read_bytes()).hexdigest()
    token = item["review_token"]
    assert token == f"v{verification_id}:r{reviews[0].id}"
    resolve = [
        "resolve",
        "--store",
        str(store_dir),
        "--page",
        "0",
        "--pair",
        "0",
        "--text=--literal",
    ]
    assert run([*resolve, "--review-token", f"v{verification_id}:r0"]) != 0
    assert "evidence changed" in capsys.readouterr().err
    assert run([*resolve, "--review-token", token]) == 0
    capsys.readouterr()
    history = ["review-history", "--store", str(store_dir), "--project-id", "1"]
    assert run([*history, "--actor", "human"]) == 0
    journal = json.loads(capsys.readouterr().out)
    (entry,) = journal["decisions"]
    assert entry["text"] == "--literal"
    assert entry["binding"] == "current"
    assert f"vlm_review:{reviews[0].id}" in entry["evidence_refs"]
    assert run([*history, "--pair", "0"]) != 0
    assert "pair filter requires a page" in capsys.readouterr().err


def test_review_json_emits_empty_items_for_a_project_without_reviews(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    assert run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory()) == 0
    capsys.readouterr()

    code = run(["review", "--store", str(store_dir), "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["schema_version"] == 1
    assert payload["projects"][0]["items"] == []


def test_review_shows_missing_vlm_and_crop_without_a_reviewer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_factory(reviewer=None),
    )
    capsys.readouterr()

    code = run(["review", "--store", str(store_dir)])

    captured = capsys.readouterr()
    assert code == 0
    assert "vlm=none" in captured.out
    assert "crop=none" in captured.out


def test_review_handles_an_empty_queue(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(["review", "--store", str(store_dir)])

    captured = capsys.readouterr()
    assert code == 0
    assert "review queued: 0" in captured.out


def test_review_handles_a_store_without_projects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_dir = tmp_path / "store"
    SQLiteStore(store_dir / "project.sqlite3").initialize()

    code = run(["review", "--store", str(store_dir)])

    captured = capsys.readouterr()
    assert code == 0
    assert "no projects" in captured.out.lower()


def test_review_json_emits_empty_projects_for_a_store_without_projects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_dir = tmp_path / "store"
    SQLiteStore(store_dir / "project.sqlite3").initialize()

    code = run(["review", "--store", str(store_dir), "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["schema_version"] == 1
    assert payload["store"] == str(store_dir)
    assert payload["projects"] == []


def test_review_rejects_missing_store(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = run(["review", "--store", str(tmp_path / "missing")])

    captured = capsys.readouterr()
    assert code == 2
    assert "no store found" in captured.err.lower()


def test_resolve_records_and_clears_a_human_decision(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_factory(reviewer=UncertainReviewer()),
    )
    capsys.readouterr()

    code = run(["resolve", "--store", str(store_dir), "--page", "0", "--pair", "0", "--text", "鸦"])

    captured = capsys.readouterr()
    assert code == 0
    assert "recorded human decision" in captured.out

    store = SQLiteStore(store_dir / "project.sqlite3")
    project_id = store.list_projects()[0].id
    latest = store.latest_decision(project_id, 0, 0)
    assert latest is not None
    assert latest.selected_text == "鸦"
    assert latest.actor == "human"

    assert run(["review", "--store", str(store_dir)]) == 0
    assert "review queued: 0" in capsys.readouterr().out


def test_resolve_targets_the_selected_project_in_a_multi_project_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first_book = _book(tmp_path)
    second_book = tmp_path / "second.png"
    Image.new("RGB", (80, 120), "white").save(second_book)
    store_dir = tmp_path / "store"
    assert (
        run(
            ["process", str(first_book), "--store", str(store_dir)],
            engine_factory=_factory(reviewer=UncertainReviewer()),
        )
        == 0
    )
    store = SQLiteStore(store_dir / "project.sqlite3")
    first_project_id = store.list_projects()[0].id
    second_project_id = store.create_project("second", str(second_book.resolve()), "f" * 64)
    store.add_page(second_project_id, 0, str(second_book.resolve()), 80, 120)
    outcome = process_book(
        store,
        second_project_id,
        primary_engine=FakeEngine("primary", "鸦"),
        secondary_engine=FakeEngine("secondary", "雅"),
        reviewer=UncertainReviewer(),
        crops_dir=store_dir / "crops",
    )
    assert not outcome.failed_pages
    capsys.readouterr()

    code = run(
        [
            "resolve",
            "--store",
            str(store_dir),
            "--project-id",
            str(second_project_id),
            "--page",
            "0",
            "--pair",
            "0",
            "--text",
            "选择第二项目",
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert f"project {second_project_id}" in captured.out
    second_decision = store.latest_decision(second_project_id, 0, 0)
    assert second_decision is not None
    assert second_decision.selected_text == "选择第二项目"
    assert store.latest_decision(first_project_id, 0, 0) is None


def test_resolve_rejects_unknown_pair(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(["resolve", "--store", str(store_dir), "--page", "0", "--pair", "9", "--text", "x"])

    captured = capsys.readouterr()
    assert code == 2
    assert "unknown pair" in captured.err.lower()


def test_resolve_rejects_missing_store(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = run(
        [
            "resolve",
            "--store",
            str(tmp_path / "missing"),
            "--page",
            "0",
            "--pair",
            "0",
            "--text",
            "x",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "no store found" in captured.err.lower()


def test_resolve_rejects_a_store_without_projects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_dir = tmp_path / "store"
    SQLiteStore(store_dir / "project.sqlite3").initialize()

    code = run(["resolve", "--store", str(store_dir), "--page", "0", "--pair", "0", "--text", "x"])

    captured = capsys.readouterr()
    assert code == 2
    assert "no projects" in captured.err.lower()


def test_export_writes_an_epub_from_decided_content(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(["export", "--store", str(store_dir), "--out", str(out_path), "--language", "zh"])

    captured = capsys.readouterr()
    assert code == 0
    assert "exported" in captured.out.lower()
    with zipfile.ZipFile(out_path) as archive:
        assert archive.read("mimetype") == b"application/epub+zip"
        opf = archive.read("OEBPS/content.opf").decode("utf-8")
    assert "<dc:language>zh</dc:language>" in opf
    assert "<dc:title>book</dc:title>" in opf


@pytest.mark.parametrize(
    ("policy", "accepted", "exported", "rule"),
    [
        ("canonical_variants", "𠮷髙峯", "吉高峰", "canonical_variants:v1"),
        ("simplified", "繁體漢字", "繁体汉字", "opencc:t2s"),
    ],
)
def test_export_normalization_is_auditable_and_never_rewrites_accepted_decisions(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    policy: str,
    accepted: str,
    exported: str,
    rule: str,
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    run(
        [
            "resolve",
            "--store",
            str(store_dir),
            "--page",
            "0",
            "--pair",
            "0",
            "--text",
            accepted,
        ]
    )
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--normalization",
            policy,
            "--json",
        ]
    )

    captured = capsys.readouterr()
    assert code == 0, captured.err
    cli_report = json.loads(captured.out)
    assert cli_report["normalization"]["policy"] == policy
    assert cli_report["normalization"]["change_count"] > 0
    assert Path(cli_report["receipt"]).is_file()
    assert run(["verify-export", "--file", str(out_path)]) == 0
    verification = json.loads(capsys.readouterr().out)
    assert verification["status"] == "consistent"
    assert verification["receipt"]["policy"] == policy
    report_path = Path(f"{out_path}.normalization.json")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["policy"] == policy
    assert all(change["rule"] == rule for change in report["changes"])
    assert report["output"] == {
        "file": out_path.name,
        "sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
    }
    with zipfile.ZipFile(out_path) as archive:
        page = archive.read("OEBPS/page-000001.xhtml").decode("utf-8")
        package = archive.read("OEBPS/content.opf").decode("utf-8")
    assert f"<p>{exported}</p>" in page
    assert f'<meta property="scribeforge:normalization">{policy}</meta>' in package

    store = SQLiteStore(store_dir / "project.sqlite3")
    project = store.list_projects()[0]
    decision = store.latest_decision(project.id, 0, 0)
    assert decision is not None
    assert decision.selected_text == accepted

    # Reusing the output path must replace both the derived book and its report;
    # default preserve still emits the literal accepted text and zero changes.
    assert run(["export", "--store", str(store_dir), "--out", str(out_path)]) == 0
    with zipfile.ZipFile(out_path) as archive:
        preserved_page = archive.read("OEBPS/page-000001.xhtml").decode("utf-8")
        preserved_package = archive.read("OEBPS/content.opf").decode("utf-8")
    preserved_report = json.loads(report_path.read_text(encoding="utf-8"))
    assert f"<p>{accepted}</p>" in preserved_page
    assert '<meta property="scribeforge:normalization">preserve</meta>' in preserved_package
    assert preserved_report["policy"] == "preserve"
    assert preserved_report["changes"] == []
    assert store.latest_decision(project.id, 0, 0).selected_text == accepted  # type: ignore[union-attr]


def test_export_simplified_docx_contains_the_derived_text_and_output_bound_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.docx"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    run(
        [
            "resolve",
            "--store",
            str(store_dir),
            "--page",
            "0",
            "--pair",
            "0",
            "--text",
            "繁體漢字",
        ]
    )
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--normalization",
            "simplified",
        ]
    )

    captured = capsys.readouterr()
    assert code == 0, captured.err
    with zipfile.ZipFile(out_path) as archive:
        document = archive.read("word/document.xml").decode("utf-8")
        core = archive.read("docProps/core.xml").decode("utf-8")
    assert "繁体汉字" in document
    assert "繁體漢字" not in document
    assert "ScribeForge normalization: simplified" in core
    report = json.loads(Path(f"{out_path}.normalization.json").read_text(encoding="utf-8"))
    assert report["output"]["sha256"] == hashlib.sha256(out_path.read_bytes()).hexdigest()


def test_export_candidates_keeps_raw_engine_outputs_separate_from_verified_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()
    out_dir = tmp_path / "candidates"

    code = run(
        [
            "export-candidates",
            "--store",
            str(store_dir),
            "--out-dir",
            str(out_dir),
            "--engine",
            "primary",
            "--engine",
            "secondary",
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert "unverified primary candidate" in captured.out
    manifest = json.loads((out_dir / "candidate-manifest.json").read_text(encoding="utf-8"))
    assert manifest["verification_status"] == "unverified"
    assert [item["engine"] for item in manifest["candidates"]] == ["primary", "secondary"]
    assert manifest["candidates"][0]["page_runs"][0]["run_id"] > 0
    with zipfile.ZipFile(out_dir / "candidate-primary.epub") as archive:
        package = archive.read("OEBPS/content.opf").decode("utf-8")
        page = archive.read("OEBPS/page-000001.xhtml").decode("utf-8")
    assert "UNVERIFIED OCR CANDIDATE" in package
    assert "<p>鸦</p>" in page
    with zipfile.ZipFile(out_dir / "candidate-secondary.epub") as archive:
        page = archive.read("OEBPS/page-000001.xhtml").decode("utf-8")
    assert "<p>雅</p>" in page

    verified_path = tmp_path / "verified.epub"
    assert run(["export", "--store", str(store_dir), "--out", str(verified_path)]) == 0
    with zipfile.ZipFile(verified_path) as archive:
        verified_page = archive.read("OEBPS/page-000001.xhtml").decode("utf-8")
    # The verified export carries the accepted decision (the primary engine's
    # reading, corroborated by the vision model), not both raw candidates.
    assert "<p>鸦</p>" in verified_page
    assert "<p>雅</p>" not in verified_page


def test_export_candidates_fails_without_all_requested_engine_pages(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()
    out_dir = tmp_path / "candidates"

    code = run(
        [
            "export-candidates",
            "--store",
            str(store_dir),
            "--out-dir",
            str(out_dir),
            "--engine",
            "mineru",
            "--engine",
            "secondary",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "could not build every OCR candidate" in captured.err
    assert not (out_dir / "candidate-secondary.epub").exists()
    assert not (out_dir / "candidate-manifest.json").exists()


def test_export_blocks_on_unresolved_pairs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_factory(reviewer=UncertainReviewer()),
    )
    capsys.readouterr()

    code = run(["export", "--store", str(store_dir), "--out", str(out_path)])

    captured = capsys.readouterr()
    assert code == 2
    assert "unresolved" in captured.err.lower()
    assert not out_path.exists()


def test_export_rejects_missing_store(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = run(["export", "--store", str(tmp_path / "missing"), "--out", str(tmp_path / "o.epub")])

    captured = capsys.readouterr()
    assert code == 2
    assert "no store found" in captured.err.lower()


def test_export_rejects_a_store_without_projects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_dir = tmp_path / "store"
    SQLiteStore(store_dir / "project.sqlite3").initialize()

    code = run(["export", "--store", str(store_dir), "--out", str(tmp_path / "o.epub")])

    captured = capsys.readouterr()
    assert code == 2
    assert "no projects" in captured.err.lower()


def test_export_rejects_a_project_without_pages(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_dir = tmp_path / "store"
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    store.create_project("Empty", "book.pdf", "sha256")

    code = run(["export", "--store", str(store_dir), "--out", str(tmp_path / "o.epub")])

    captured = capsys.readouterr()
    assert code == 2
    assert "no pages" in captured.err.lower()


def test_export_rejects_an_invalid_language(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(tmp_path / "o.epub"),
            "--language",
            "zh zh",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "language" in captured.err.lower()


def test_setup_json_streams_progress_and_final_backend_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    import types

    from scribeforge.runtime.manager import RuntimeEvent, RuntimeStatus
    from scribeforge.runtime.models import HardwareProfile

    runtime_root = tmp_path / "private-runtime"
    profile = HardwareProfile("windows", "AMD64", None, None, None, 16 * 1024)

    class FakeSetupWorkflow:
        def __init__(self, root: Path) -> None:
            assert root == runtime_root

        def install(self, *, on_event) -> None:
            on_event(RuntimeEvent("mineru", "models", "step_started", "download", 2, 5))
            on_event(RuntimeEvent("mineru", "models", "step_completed", "download", 3, 5))
            on_event(RuntimeEvent("mineru", "complete", "ready", None, 5, 5))

        def inspect(self):
            return types.SimpleNamespace(
                hardware=profile,
                uv_available=True,
                mineru=RuntimeStatus("ready"),
                paddleocr=RuntimeStatus("ready"),
            )

    module = types.ModuleType("scribeforge.runtime.workflow")
    module.RuntimeSetupWorkflow = FakeSetupWorkflow
    monkeypatch.setitem(sys.modules, "scribeforge.runtime.workflow", module)
    output = io.StringIO()

    code = run(
        ["setup", "--runtime-root", str(runtime_root), "--json"],
        stdout=output,
    )

    records = [json.loads(line) for line in output.getvalue().splitlines()]
    assert code == 0
    assert [record["type"] for record in records] == ["progress", "progress", "progress", "result"]
    assert records[0] == {
        "schema_version": 1,
        "type": "progress",
        "backend": "mineru",
        "phase": "models",
        "state": "step_started",
        "step": "download",
        "completed_steps": 2,
        "total_steps": 5,
        # Issue #214: progress records carry estimated byte counters.
        "downloaded_bytes": 0,
        "installed_bytes": 0,
    }
    assert records[-1]["action"] == "install"
    assert records[-1]["success"] is True
    assert records[-1]["backends"]["mineru"]["state"] == "ready"
    assert records[-1]["backends"]["paddleocr"]["state"] == "ready"
    # Issue #214: the final result states the keep/clean policy.
    assert "retention" in records[-1]
    assert "保留" in records[-1]["retention"]["policy"]


def test_setup_json_repairs_only_requested_backend_and_reports_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    import types

    from scribeforge.runtime.manager import RuntimeEvent, RuntimeInstallError, RuntimeStatus
    from scribeforge.runtime.models import HardwareProfile

    runtime_root = tmp_path / "private-runtime"
    profile = HardwareProfile("windows", "AMD64", None, None, None, 16 * 1024)
    calls: list[str] = []

    class FakeSetupWorkflow:
        def __init__(self, root: Path) -> None:
            assert root == runtime_root

        def repair(self, backend: str, *, on_event) -> None:
            calls.append(backend)
            on_event(RuntimeEvent("paddleocr", "models", "step_started", "download", 1, 4))
            on_event(RuntimeEvent("paddleocr", "models", "failed", "download", 1, 4))
            raise RuntimeInstallError("paddleocr:models:download: network unavailable")

        def inspect(self):
            return types.SimpleNamespace(
                hardware=profile,
                uv_available=True,
                mineru=RuntimeStatus("ready"),
                paddleocr=RuntimeStatus("failed", "models:download"),
            )

    module = types.ModuleType("scribeforge.runtime.workflow")
    module.RuntimeSetupWorkflow = FakeSetupWorkflow
    monkeypatch.setitem(sys.modules, "scribeforge.runtime.workflow", module)
    output = io.StringIO()

    code = run(
        [
            "setup",
            "--runtime-root",
            str(runtime_root),
            "--backend",
            "paddleocr",
            "--json",
        ],
        stdout=output,
    )

    records = [json.loads(line) for line in output.getvalue().splitlines()]
    assert code == 1
    assert calls == ["paddleocr"]
    assert records[-1]["action"] == "repair"
    assert records[-1]["success"] is False
    assert records[-1]["message"] == "paddleocr:models:download: network unavailable"
    assert records[-1]["backends"]["mineru"]["state"] == "ready"
    assert records[-1]["backends"]["paddleocr"]["failed_step"] == "models:download"


def test_export_rejects_text_xml_cannot_represent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_factory(text="bad \x0b text"),
    )
    capsys.readouterr()

    code = run(["export", "--store", str(store_dir), "--out", str(out_path)])

    captured = capsys.readouterr()
    assert code == 2
    assert "U+000B" in captured.err
    assert not out_path.exists()


def test_export_writes_docx_for_a_docx_destination(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.docx"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(
        ["export", "--store", str(store_dir), "--out", str(out_path), "--author", "Ada Lovelace"]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert "exported" in captured.out.lower()
    with zipfile.ZipFile(out_path) as archive:
        assert archive.namelist()[0] == "[Content_Types].xml"
        assert "word/document.xml" in archive.namelist()
        core = archive.read("docProps/core.xml").decode("utf-8")
    assert "<dc:creator>Ada Lovelace</dc:creator>" in core


def test_export_reports_the_layout_it_wrote(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    epub_path = tmp_path / "out.epub"
    docx_path = tmp_path / "out.docx"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(epub_path),
            "--json",
            "--modified",
            "2024-01-01T00:00:00Z",
        ]
    )

    report = json.loads(capsys.readouterr().out)
    assert code == 0
    assert report["layout"] == "page"
    assert report["documents"] == 1
    assert report["paragraphs"] == 1

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(docx_path),
            "--layout",
            "chapter",
            "--json",
            "--modified",
            "2024-01-01T00:00:00Z",
        ]
    )

    report = json.loads(capsys.readouterr().out)
    assert code == 0
    # DOCX is written page by page, so reporting a layout would describe a file
    # that was never re-flowed.
    assert "layout" not in report
    assert "documents" not in report


def test_export_overrides_title_and_author(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--title",
            "My Book",
            "--author",
            "Ada Lovelace",
        ]
    )

    assert code == 0
    with zipfile.ZipFile(out_path) as archive:
        opf = archive.read("OEBPS/content.opf").decode("utf-8")
    assert "<dc:title>My Book</dc:title>" in opf
    assert "<dc:creator>Ada Lovelace</dc:creator>" in opf


def test_export_accepts_an_explicit_modified_timestamp(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--modified",
            "2020-01-02T03:04:05Z",
        ]
    )

    assert code == 0
    with zipfile.ZipFile(out_path) as archive:
        opf = archive.read("OEBPS/content.opf").decode("utf-8")
    assert "2020-01-02T03:04:05Z" in opf


def test_export_treats_a_naive_modified_timestamp_as_utc(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--modified",
            "2020-01-02T03:04:05",
        ]
    )

    assert code == 0
    with zipfile.ZipFile(out_path) as archive:
        opf = archive.read("OEBPS/content.opf").decode("utf-8")
    assert "2020-01-02T03:04:05Z" in opf


def test_export_rejects_an_invalid_modified_timestamp(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--modified",
            "not-a-date",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "timestamp" in captured.err.lower()
    assert not out_path.exists()


def test_export_rejects_a_blank_title(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(["export", "--store", str(store_dir), "--out", str(out_path), "--title", "   "])

    captured = capsys.readouterr()
    assert code == 2
    assert "title" in captured.err.lower()
    assert not out_path.exists()


def test_export_rejects_an_unknown_extension(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.txt"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(["export", "--store", str(store_dir), "--out", str(out_path)])

    captured = capsys.readouterr()
    assert code == 2
    assert "unsupported" in captured.err.lower()
    assert not out_path.exists()


def _corpus(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "page.png").write_bytes(b"image")
    (root / "truth.txt").write_text("鸦\n", encoding="utf-8")
    manifest = root / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "cases": [
                    {
                        "id": "zh-1",
                        "image": "page.png",
                        "ground_truth": "truth.txt",
                        "language": "zh",
                        "tags": ["clear"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return root, manifest


def _benchmark_factory(
    texts: dict[str, str] | None = None,
) -> object:
    chosen = {"mineru": "鸦", "paddleocr": "雅"} if texts is None else texts

    def factory(runtime_root: Path, backends: Sequence[str]) -> tuple[FakeEngine, ...]:
        return tuple(FakeEngine(name, chosen[name]) for name in backends)

    return factory


def test_benchmark_requires_a_manifest(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out_path = tmp_path / "report.md"

    code = run(
        [
            "benchmark",
            "--manifest",
            str(tmp_path / "missing.json"),
            "--out",
            str(out_path),
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "manifest not found" in captured.err
    assert not out_path.exists()


def test_benchmark_rejects_an_invalid_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    out_path = tmp_path / "report.md"

    code = run(["benchmark", "--manifest", str(manifest), "--out", str(out_path)])

    captured = capsys.readouterr()
    assert code == 2
    assert "invalid manifest" in captured.err
    assert not out_path.exists()


def test_benchmark_reports_corpus_problems(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    manifest = root / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "cases": [
                    {
                        "id": "zh-1",
                        "image": "missing.png",
                        "ground_truth": "missing.txt",
                        "language": "zh",
                        "tags": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    out_path = tmp_path / "report.md"

    code = run(
        ["benchmark", "--manifest", str(manifest), "--out", str(out_path)],
        benchmark_engine_factory=_benchmark_factory(),
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "case zh-1" in captured.err
    assert "missing.png" in captured.err
    assert not out_path.exists()


def test_benchmark_writes_a_report_for_every_engine(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _root, manifest = _corpus(tmp_path)
    out_path = tmp_path / "report.md"

    code = run(
        ["benchmark", "--manifest", str(manifest), "--out", str(out_path)],
        benchmark_engine_factory=_benchmark_factory(),
    )

    captured = capsys.readouterr()
    assert code == 0
    assert "2 variant(s)" in captured.out
    text = out_path.read_text(encoding="utf-8")
    assert "- corpus:" in text
    assert "- manifest sha256: `" in text
    assert "- corpus content sha256: `" in text
    assert "| mineru |" in text
    assert "| paddleocr |" in text
    assert "| zh-1 | zh | clear |" in text


def test_benchmark_refuses_to_write_a_report_if_the_corpus_changes_during_scoring(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, manifest = _corpus(tmp_path)
    out_path = tmp_path / "report.md"

    class MutatingEngine(FakeEngine):
        def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
            result = super().analyze_page(image_path, page_index)
            (root / "truth.txt").write_text("changed while scoring", encoding="utf-8")
            return result

    def factory(runtime_root: Path, backends: Sequence[str]) -> tuple[FakeEngine, ...]:
        assert backends == ("mineru",)
        return (MutatingEngine("mineru", "鸦"),)

    code = run(
        [
            "benchmark",
            "--manifest",
            str(manifest),
            "--out",
            str(out_path),
            "--engine",
            "mineru",
        ],
        benchmark_engine_factory=factory,
    )

    assert code == 2
    assert "corpus changed while the benchmark was running" in capsys.readouterr().err
    assert not out_path.exists()


def test_benchmark_report_discloses_ground_truth_review_metadata(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _root, manifest = _corpus(tmp_path)
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["ground_truth_review_status"] = "single-pass"
    payload["ground_truth_note"] = "The transcription has not been independently proofread."
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    out_path = tmp_path / "report.md"

    code = run(
        ["benchmark", "--manifest", str(manifest), "--out", str(out_path)],
        benchmark_engine_factory=_benchmark_factory(),
    )

    assert code == 0
    capsys.readouterr()
    text = out_path.read_text(encoding="utf-8")
    assert "- ground-truth review: `single-pass`" in text
    assert "> Ground-truth note: The transcription has not been independently proofread." in text


def test_benchmark_selects_a_named_engine(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _root, manifest = _corpus(tmp_path)
    out_path = tmp_path / "report.md"

    code = run(
        [
            "benchmark",
            "--manifest",
            str(manifest),
            "--out",
            str(out_path),
            "--engine",
            "paddleocr",
        ],
        benchmark_engine_factory=_benchmark_factory(),
    )

    assert code == 0
    text = out_path.read_text(encoding="utf-8")
    assert "| paddleocr |" in text
    assert "| mineru |" not in text


def test_benchmark_rejects_an_unknown_engine(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _root, manifest = _corpus(tmp_path)
    out_path = tmp_path / "report.md"

    code = run(
        [
            "benchmark",
            "--manifest",
            str(manifest),
            "--out",
            str(out_path),
            "--engine",
            "tesseract",
        ],
        benchmark_engine_factory=_benchmark_factory(),
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "unknown benchmark engine: tesseract" in captured.err
    assert not out_path.exists()


def test_benchmark_reports_a_missing_backend(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _root, manifest = _corpus(tmp_path)
    out_path = tmp_path / "report.md"

    def factory(runtime_root: Path, backends: Sequence[str]) -> tuple[FakeEngine, ...]:
        raise RuntimeError("backend mineru is not ready (state=missing)")

    code = run(
        ["benchmark", "--manifest", str(manifest), "--out", str(out_path)],
        benchmark_engine_factory=factory,
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "not ready" in captured.err
    assert not out_path.exists()


def test_benchmark_reports_an_engine_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _root, manifest = _corpus(tmp_path)
    out_path = tmp_path / "report.md"

    def factory(runtime_root: Path, backends: Sequence[str]) -> tuple[FakeEngine, ...]:
        return (ExplodingEngine("mineru"),)

    code = run(
        ["benchmark", "--manifest", str(manifest), "--out", str(out_path)],
        benchmark_engine_factory=factory,
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "benchmark run failed" in captured.err
    assert not out_path.exists()


def test_benchmark_reports_an_unwritable_destination(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _root, manifest = _corpus(tmp_path)

    code = run(
        ["benchmark", "--manifest", str(manifest), "--out", str(tmp_path)],
        benchmark_engine_factory=_benchmark_factory(),
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "cannot write report" in captured.err


def test_default_benchmark_engine_factory_builds_only_requested_backends(
    tmp_path: Path,
) -> None:
    runtime_root = tmp_path / "runtime"
    layout = RuntimeLayout(root=runtime_root)
    os_name = platform.system().lower()
    for backend in ("mineru", "paddleocr"):
        python = layout.python_executable(backend, os_name)
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_bytes(b"")
    state = {
        "schema_version": 1,
        "backends": {
            "mineru": {"state": "ready"},
            "paddleocr": {"state": "ready"},
        },
    }
    (runtime_root / "runtime-state.json").write_text(json.dumps(state), encoding="utf-8")

    engines = default_benchmark_engine_factory(
        runtime_root,
        ("paddleocr",),
        worker_timeout_seconds=32.5,
    )

    assert [engine.name for engine in engines] == ["paddleocr"]
    assert engines[0].timeout_seconds == pytest.approx(32.5)


def test_default_benchmark_engine_factory_rejects_an_unknown_backend(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="unknown benchmark engine"):
        default_benchmark_engine_factory(tmp_path / "runtime", ("tesseract",))


def test_relink_source_accepts_identical_bytes_and_preserves_existing_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    original = _book(tmp_path)
    moved = tmp_path / "moved-book.png"
    moved.write_bytes(original.read_bytes())
    store_dir = tmp_path / "book-store"

    assert (
        run(["process", str(original), "--store", str(store_dir)], engine_factory=_factory()) == 0
    )
    store = SQLiteStore(store_dir / "project.sqlite3")
    before = store.list_projects()[0]
    before_pages = store.list_pages(before.id)
    before_run_id = store.latest_engine_run(before.id, 0, "primary")
    before_result = store.load_ocr_run(before_run_id)
    capsys.readouterr()

    code = run(
        ["relink-source", "--store", str(store_dir), "--source", str(moved)],
    )

    captured = capsys.readouterr()
    after = store.list_projects()[0]
    assert code == 0
    assert "SHA-256 unchanged" in captured.out
    assert after.source_uri == str(moved.resolve())
    assert after.source_sha256 == before.source_sha256
    assert after.title == before.title
    assert store.list_pages(after.id) == before_pages
    assert store.latest_engine_run(after.id, 0, "primary") == before_run_id
    assert store.load_ocr_run(before_run_id) == before_result


def test_relink_source_rejects_different_content_without_modifying_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    original = _book(tmp_path)
    changed = tmp_path / "changed-book.png"
    Image.new("RGB", (82, 121), "black").save(changed)
    store_dir = tmp_path / "book-store"

    assert (
        run(["process", str(original), "--store", str(store_dir)], engine_factory=_factory()) == 0
    )
    store = SQLiteStore(store_dir / "project.sqlite3")
    before = store.list_projects()[0]
    before_pages = store.list_pages(before.id)
    capsys.readouterr()

    code = run(
        ["relink-source", "--store", str(store_dir), "--source", str(changed)],
    )

    captured = capsys.readouterr()
    after = store.list_projects()[0]
    assert code == 2
    assert "sha-256 does not match" in captured.err.lower()
    assert "not modified" in captured.err.lower()
    assert after == before
    assert store.list_pages(after.id) == before_pages


def test_relink_source_rejects_missing_source_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_dir = tmp_path / "store"
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    store.create_project("Book", str(tmp_path / "old.pdf"), "expected-hash")

    code = run(
        [
            "relink-source",
            "--store",
            str(store_dir),
            "--source",
            str(tmp_path / "missing.pdf"),
        ],
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "source file not found" in captured.err.lower()
    assert store.list_projects()[0].source_uri == str(tmp_path / "old.pdf")


def test_relink_source_rejects_multi_project_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _book(tmp_path)
    store_dir = tmp_path / "multi-store"
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    store.create_project("One", str(source.resolve()), "hash-one")
    store.create_project("Two", str(source.resolve()), "hash-two")

    code = run(
        ["relink-source", "--store", str(store_dir), "--source", str(source)],
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "multiple projects" in captured.err.lower()
    assert [project.title for project in store.list_projects()] == ["One", "Two"]


def test_runtime_status_json_reports_managed_backend_state_read_only(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    state_path = runtime_root / "runtime-state.json"
    state = {
        "schema_version": 1,
        "backends": {
            "mineru": {"state": "ready", "failed_step": None},
            "paddleocr": {"state": "failed", "failed_step": "models:download"},
        },
    }
    state_path.write_text(json.dumps(state), encoding="utf-8")
    before = state_path.read_bytes()
    monkeypatch.setattr(runtime_probe, "_nvidia_profile", lambda *, timeout_seconds: None)
    monkeypatch.setattr(runtime_probe, "_ram_mb", lambda *, timeout_seconds: 16 * 1024)

    code = run(
        [
            "runtime-status",
            "--runtime-root",
            str(runtime_root),
            "--json",
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["schema_version"] == 1
    assert report["runtime_root"] == str(runtime_root)
    assert report["runtime_root_exists"] is True
    assert report["hardware"]["gpu_name"] is None
    assert report["hardware"]["ram_mb"] == 16 * 1024
    assert report["backends"]["mineru"]["state"] == "ready"
    assert report["backends"]["paddleocr"]["state"] == "failed"
    assert report["backends"]["paddleocr"]["failed_step"] == "models:download"
    assert report["paths"]["models"] == str(runtime_root / "models")
    assert state_path.read_bytes() == before


def test_runtime_status_json_includes_disk_preflight_and_estimates(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #214: runtime-status --json carries size estimates + disk preflight."""
    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    monkeypatch.setattr(runtime_probe, "_nvidia_profile", lambda *, timeout_seconds: None)
    monkeypatch.setattr(runtime_probe, "_ram_mb", lambda *, timeout_seconds: 16 * 1024)

    code = run(["runtime-status", "--runtime-root", str(runtime_root), "--json"])

    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    disk = report["disk"]
    assert disk["estimated"] is True
    # sufficient must agree with the raw numbers, whatever the runner's disk is.
    assert disk["sufficient"] == (disk["free_bytes"] >= disk["required_bytes"])
    assert disk["missing_bytes"] == max(0, disk["required_bytes"] - disk["free_bytes"])
    assert disk["required_bytes"] > 0
    assert disk["free_bytes"] > 0
    assert set(disk["backends"]) == {"mineru", "paddleocr"}
    # Every backend entry carries its own three-phase estimate.
    for backend in report["backends"].values():
        estimates = backend["estimates"]
        assert estimates["download_bytes"] > 0
        assert estimates["install_bytes"] > 0
        assert estimates["model_bytes"] > 0
        assert estimates["total_bytes"] == (
            estimates["download_bytes"] + estimates["install_bytes"] + estimates["model_bytes"]
        )
    assert report["backends"]["paddleocr-vl"]["optional"] is True
    assert report["backends"]["surya"]["optional"] is True


def test_runtime_status_json_reports_missing_backends(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_root = tmp_path / "runtime-missing"
    monkeypatch.setattr(runtime_probe, "_nvidia_profile", lambda *, timeout_seconds: None)
    monkeypatch.setattr(runtime_probe, "_ram_mb", lambda *, timeout_seconds: None)

    code = run(["runtime-status", "--runtime-root", str(runtime_root), "--json"])

    captured = capsys.readouterr()
    assert code == 0
    report = json.loads(captured.out)
    assert report["runtime_root_exists"] is False
    assert report["backends"]["mineru"]["state"] == "missing"
    assert report["backends"]["paddleocr"]["state"] == "missing"
    assert report["backends"]["mineru"]["environment_exists"] is False


def test_benchmark_include_pipeline_reports_conservative_unresolved_pairs(
    tmp_path: Path,
) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    Image.new("RGB", (80, 120), "white").save(root / "page.png")
    (root / "truth.txt").write_text("鸦", encoding="utf-8")
    manifest = root / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "cases": [
                    {
                        "id": "zh-1",
                        "image": "page.png",
                        "ground_truth": "truth.txt",
                        "language": "zh",
                        "tags": ["clear"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    out_path = tmp_path / "report.md"

    code = run(
        [
            "benchmark",
            "--manifest",
            str(manifest),
            "--out",
            str(out_path),
            "--include-pipeline",
        ],
        benchmark_engine_factory=_benchmark_factory(),
    )

    report = out_path.read_text(encoding="utf-8")
    assert code == 0
    assert "### dual-engine" in report
    assert "Accepted pairs" in report
    assert "Unresolved pairs" in report
    assert "| zh-1 | zh | clear | 1.0000 (1 / 1 chars) [0.2065, 1.0000] |" in report
    assert "| 1 | 0 |" in report


_ALIGNMENT_FIXTURES = Path(__file__).parent / "fixtures" / "alignment_groundtruth.json"


def test_alignment_eval_writes_markdown_report_for_labelled_fixtures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from scribeforge.cli import run

    out_path = tmp_path / "alignment_report.md"
    code = run(["alignment-eval", "--fixtures", str(_ALIGNMENT_FIXTURES), "--out", str(out_path)])

    assert code == 0
    report = out_path.read_text(encoding="utf-8")
    assert "# Alignment evaluation" in report
    assert "| rotated-text-is-not-force-matched |" in report
    assert "| aggregate |" in report
    captured = capsys.readouterr()
    assert "precision=" in captured.out


def test_alignment_eval_json_output_is_machine_readable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from scribeforge.cli import run

    code = run(
        ["alignment-eval", "--fixtures", str(_ALIGNMENT_FIXTURES), "--json"],
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["sample_count"] == 11
    totals = payload["totals"]
    assert totals["precision"] == 1.0
    assert totals["reading_order_errors"] == 0
    assert any(s["name"] == "close-score-alternatives-are-ambiguous" for s in payload["samples"])


def test_alignment_eval_rejects_a_malformed_fixture_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from scribeforge.cli import run

    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    code = run(["alignment-eval", "--fixtures", str(bad)])

    assert code == 2
    assert "cannot load alignment fixtures" in capsys.readouterr().err


def test_benchmark_pipeline_requires_both_backends(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _root, manifest = _corpus(tmp_path)
    out_path = tmp_path / "report.md"

    code = run(
        [
            "benchmark",
            "--manifest",
            str(manifest),
            "--out",
            str(out_path),
            "--engine",
            "mineru",
            "--include-pipeline",
        ],
        benchmark_engine_factory=_benchmark_factory(),
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "requires both mineru and paddleocr" in captured.err.lower()
    assert not out_path.exists()


def test_benchmark_include_vlm_requires_pipeline_and_explicit_endpoint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _root, manifest = _corpus(tmp_path)
    out_path = tmp_path / "report.md"

    code = run(
        [
            "benchmark",
            "--manifest",
            str(manifest),
            "--out",
            str(out_path),
            "--include-vlm",
        ],
        benchmark_engine_factory=_benchmark_factory(),
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "--include-vlm requires --include-pipeline" in captured.err
    assert not out_path.exists()


def test_benchmark_include_vlm_requires_endpoint_and_model(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, manifest = _corpus(tmp_path)
    Image.new("RGB", (80, 120), "white").save(root / "page.png")
    out_path = tmp_path / "report.md"

    code = run(
        [
            "benchmark",
            "--manifest",
            str(manifest),
            "--out",
            str(out_path),
            "--include-pipeline",
            "--include-vlm",
            "--vlm-endpoint",
            "http://127.0.0.1:1234/v1",
        ],
        benchmark_engine_factory=_benchmark_factory(),
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "--vlm-model is required" in captured.err
    assert not out_path.exists()


def test_process_requires_vlm_endpoint_and_model_together(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    code = run(
        [
            "process",
            str(book),
            "--store",
            str(tmp_path / "store"),
            "--vlm-endpoint",
            "http://127.0.0.1:1234/v1",
        ],
        engine_factory=_factory(),
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "--vlm-model is required" in captured.err
    assert not (tmp_path / "store" / "project.sqlite3").exists()


def test_process_uses_explicitly_configured_vlm_reviewer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "scribeforge.cli.OpenAICompatibleVLMReviewer",
        lambda **_kwargs: FakeReviewer(),
    )
    book = _book(tmp_path)
    store_dir = tmp_path / "store"

    code = run(
        [
            "process",
            str(book),
            "--store",
            str(store_dir),
            "--vlm-endpoint",
            "http://127.0.0.1:1234/v1",
            "--vlm-model",
            "fixture-vision",
        ],
        engine_factory=_factory(reviewer=UncertainReviewer()),
    )

    assert code == 0
    store = SQLiteStore(store_dir / "project.sqlite3")
    project = store.list_projects()[0]
    decision = store.latest_decision(project.id, 0, 0)
    assert decision is not None
    assert decision.actor == "vlm"
    assert decision.selected_text == "鸦"

    verification_id = store.latest_verification_id(project.id, 0)
    reviews = store.list_vlm_reviews(verification_id)
    assert len(reviews) == 1
    review = reviews[0]
    assert review.reading.text == "鸦"
    assert review.reading.uncertain is False
    assert review.crop_path is not None
    crop = Path(review.crop_path)
    assert crop.is_file()
    assert review.crop_sha256 == hashlib.sha256(crop.read_bytes()).hexdigest()
    assert f"vlm_review:{review.id}" in decision.evidence_refs
    assert f"verification_run:{verification_id}" in decision.evidence_refs


def test_benchmark_include_vlm_adds_variant_d(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "scribeforge.cli.OpenAICompatibleVLMReviewer",
        lambda **_kwargs: FakeReviewer(),
    )
    root, manifest = _corpus(tmp_path)
    Image.new("RGB", (80, 120), "white").save(root / "page.png")
    out_path = tmp_path / "report.md"

    code = run(
        [
            "benchmark",
            "--manifest",
            str(manifest),
            "--out",
            str(out_path),
            "--include-pipeline",
            "--include-vlm",
            "--vlm-endpoint",
            "http://127.0.0.1:1234/v1",
            "--vlm-model",
            "fixture-vision",
        ],
        benchmark_engine_factory=_benchmark_factory(),
    )

    report = out_path.read_text(encoding="utf-8")
    assert code == 0
    assert "### dual-engine\n" in report
    assert "### dual-engine+vlm" in report
    assert "| dual-engine+vlm |" in report


def test_process_requires_configured_api_key_environment_variable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MISSING_VLM_TOKEN", raising=False)
    book = _book(tmp_path)

    code = run(
        [
            "process",
            str(book),
            "--store",
            str(tmp_path / "store"),
            "--vlm-endpoint",
            "http://127.0.0.1:1234/v1",
            "--vlm-model",
            "fixture-vision",
            "--vlm-api-key-env",
            "MISSING_VLM_TOKEN",
        ],
        engine_factory=_factory(),
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "environment variable is not set" in captured.err
    assert not (tmp_path / "store" / "project.sqlite3").exists()


def test_vlm_check_runs_explicit_crop_diagnostic_and_emits_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    image = _book(tmp_path)
    calls: list[tuple[str, int, int]] = []

    class RecordingReviewer:
        def transcribe_crop(self, image_path: str, page_index: int, pair_index: int) -> VLMReading:
            calls.append((image_path, page_index, pair_index))
            return VLMReading(
                page_index, pair_index, "fixture-model", "fixture-v1", "sample", False
            )

    monkeypatch.setattr(
        "scribeforge.cli.OpenAICompatibleVLMReviewer",
        lambda **_kwargs: RecordingReviewer(),
    )

    code = run(
        [
            "vlm-check",
            "--image",
            str(image),
            "--vlm-endpoint",
            "http://127.0.0.1:1234/v1",
            "--vlm-model",
            "fixture-model",
            "--json",
        ]
    )

    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert code == 0
    assert report["schema_version"] == 1
    assert report["status"] == "transcribed"
    assert report["model"] == "fixture-model"
    assert report["model_version"] == "fixture-v1"
    assert report["text"] == "sample"
    assert report["uncertain"] is False
    assert calls == [(str(image.resolve()), 0, 0)]
    assert not (tmp_path / "project.sqlite3").exists()


def test_vlm_check_returns_partial_for_uncertain_or_blank_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    image = _book(tmp_path)
    monkeypatch.setattr(
        "scribeforge.cli.OpenAICompatibleVLMReviewer",
        lambda **_kwargs: UncertainReviewer(),
    )

    code = run(
        [
            "vlm-check",
            "--image",
            str(image),
            "--vlm-endpoint",
            "http://127.0.0.1:1234/v1",
            "--vlm-model",
            "fixture-model",
        ]
    )

    captured = capsys.readouterr()
    assert code == 1
    assert "uncertain" in captured.out
    assert "maybe" in captured.out


def test_vlm_check_rejects_missing_image_before_constructing_reviewer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unexpected_constructor(**_kwargs: object) -> FakeReviewer:
        pytest.fail("reviewer must not be configured or called when the image is missing")

    monkeypatch.setattr("scribeforge.cli.OpenAICompatibleVLMReviewer", unexpected_constructor)

    code = run(
        [
            "vlm-check",
            "--image",
            str(tmp_path / "missing.png"),
            "--vlm-endpoint",
            "http://127.0.0.1:1234/v1",
            "--vlm-model",
            "fixture-model",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "image not found" in captured.err.lower()


def test_vlm_check_requires_explicit_endpoint_and_model(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    image = _book(tmp_path)

    code = run(["vlm-check", "--image", str(image)])

    captured = capsys.readouterr()
    assert code == 2
    assert "vlm-endpoint and --vlm-model are required" in captured.err


def test_vlm_check_fails_closed_when_the_endpoint_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    image = _book(tmp_path)

    class BrokenReviewer:
        def transcribe_crop(self, image_path: str, page_index: int, pair_index: int) -> VLMReading:
            raise RuntimeError("synthetic endpoint timeout")

    monkeypatch.setattr(
        "scribeforge.cli.OpenAICompatibleVLMReviewer",
        lambda **_kwargs: BrokenReviewer(),
    )

    code = run(
        [
            "vlm-check",
            "--image",
            str(image),
            "--vlm-endpoint",
            "http://127.0.0.1:1234/v1",
            "--vlm-model",
            "fixture-model",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "VLM check failed" in captured.err
    assert "synthetic endpoint timeout" in captured.err


def test_vlm_check_reports_blank_text_as_partial_not_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    image = _book(tmp_path)

    class BlankReviewer:
        def transcribe_crop(self, image_path: str, page_index: int, pair_index: int) -> VLMReading:
            return VLMReading(page_index, pair_index, "fixture-model", "fixture-v1", "  ", False)

    monkeypatch.setattr(
        "scribeforge.cli.OpenAICompatibleVLMReviewer",
        lambda **_kwargs: BlankReviewer(),
    )

    code = run(
        [
            "vlm-check",
            "--image",
            str(image),
            "--vlm-endpoint",
            "http://127.0.0.1:1234/v1",
            "--vlm-model",
            "fixture-model",
            "--json",
        ]
    )

    report = json.loads(capsys.readouterr().out)
    assert code == 1
    assert report["status"] == "blank"
    assert report["text"] == "  "
    assert report["uncertain"] is False


def test_benchmark_rejects_manifest_paths_that_escape_corpus_root_before_starting_engines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _root, manifest = _corpus(tmp_path)
    (tmp_path / "outside.png").write_bytes(b"image")
    (tmp_path / "outside.txt").write_text("outside text", encoding="utf-8")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["cases"][0]["image"] = "../outside.png"
    data["cases"][0]["ground_truth"] = "../outside.txt"
    manifest.write_text(json.dumps(data), encoding="utf-8")
    out_path = tmp_path / "report.md"

    def should_not_start_engine(
        runtime_root: Path, backends: Sequence[str]
    ) -> tuple[FakeEngine, ...]:
        pytest.fail("unsafe corpus paths must be rejected before constructing OCR engines")

    code = run(
        ["benchmark", "--manifest", str(manifest), "--out", str(out_path)],
        benchmark_engine_factory=should_not_start_engine,
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "image path escapes corpus root" in captured.err
    assert "ground truth path escapes corpus root" in captured.err
    assert not out_path.exists()


class CropAwareEngine(FakeEngine):
    """A worker that reads an isolated line better than it read the whole page."""

    def __init__(self, name: str, page_text: str, crop_text: str) -> None:
        super().__init__(name, page_text)
        self._crop_text = crop_text
        self.crop_calls = 0

    def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
        # A region re-read is recognisable by the attempt number in its file name;
        # matching on a directory name would also match pytest's tmp_path.
        if "-read-" in Path(image_path).name:
            self.crop_calls += 1
            box = BoundingBox(0.1, 0.1, 0.8, 0.02)
            return PageOCRResult(page_index, self._name, "1.0", (OCRLine(self._crop_text, box),))
        return super().analyze_page(image_path, page_index)


def _crop_aware_factory(
    crop_text: str, secondary_crop_text: str | None = None
) -> tuple[object, list[CropAwareEngine]]:
    engines: list[CropAwareEngine] = []

    def factory(runtime_root: Path) -> Engines:
        primary = CropAwareEngine("primary", "鸦", crop_text)
        secondary = CropAwareEngine(
            "secondary", "雅", crop_text if secondary_crop_text is None else secondary_crop_text
        )
        engines.extend((primary, secondary))
        return Engines(primary=primary, secondary=secondary, reviewer=None)

    return factory, engines


def test_process_with_repair_rounds_settles_a_dispute_without_a_person(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    factory, engines = _crop_aware_factory("鸦")

    code = run(
        [
            "process",
            str(book),
            "--store",
            str(store_dir),
            "--repair-rounds",
            "2",
        ],
        engine_factory=factory,
    )

    captured = capsys.readouterr()
    assert code == 0
    assert "repair round 1" in captured.out
    assert "resolved 1" in captured.out
    assert "0 pair(s) need review" in captured.out
    assert "accepted without a person: 1 automatic" in captured.out
    assert all(engine.crop_calls == 1 for engine in engines)

    store = SQLiteStore(store_dir / "project.sqlite3")
    project_id = store.list_projects()[0].id
    decision = store.latest_decision(project_id, 0, 0)
    assert decision is not None and decision.selected_text == "鸦"


def test_repair_command_reports_remaining_pairs_as_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_factory(reviewer=UncertainReviewer()),
    )
    capsys.readouterr()
    # The two re-reads disagree with each other and with both engines: no
    # two readers support the same text, so the pair must stay open.
    factory, _ = _crop_aware_factory("鸡", "蛙")

    code = run(
        ["repair", "--store", str(store_dir), "--repair-rounds", "1", "--json"],
        engine_factory=factory,
    )

    captured = capsys.readouterr()
    assert code == 1
    report = json.loads(captured.out)
    assert report["rounds"][0]["examined"] == 1
    assert report["rounds"][0]["resolved"] == 0
    assert report["progress"]["open_pairs"] == 1
    assert report["progress"]["auto_acceptance"] == 0.0


def test_repair_command_settles_and_can_then_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_factory(reviewer=UncertainReviewer()),
    )
    capsys.readouterr()
    factory, _ = _crop_aware_factory("鸦")

    code = run(
        ["repair", "--store", str(store_dir), "--repair-rounds", "1"],
        engine_factory=factory,
    )

    captured = capsys.readouterr()
    assert code == 0
    assert "accepted without a person: 1 automatic" in captured.out

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(tmp_path / "book.epub"),
            "--title",
            "Book",
        ]
    )

    assert code == 0
    with zipfile.ZipFile(tmp_path / "book.epub") as archive:
        page = archive.read("OEBPS/page-000001.xhtml").decode()
    assert "鸦" in page


def test_repair_command_rejects_a_missing_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = run(["repair", "--store", str(tmp_path / "nope")])

    captured = capsys.readouterr()
    assert code == 2
    assert "no store found" in captured.err


class BlankEngine:
    """An engine that sees a page and reports no text at all."""

    def __init__(self, name: str) -> None:
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
        return PageOCRResult(page_index, self._name, "1.0", ())


class LowConfidenceEngine(FakeEngine):
    """An engine that agrees with its twin but reports middling confidence.

    0.5 is below the "worth a second look" line and above the acceptance floor, so
    the pair is exportable but flagged — the case the spot check exists for.
    """

    def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
        box = BoundingBox(0.1, 0.1, 0.8, 0.02)
        token = OCRToken(self._text, 0.5, box)
        return PageOCRResult(page_index, self.name, "1.0", (OCRLine(self._text, box, (token,)),))


def _custom_factory(primary, secondary, reviewer: object = None):
    def factory(runtime_root: Path) -> Engines:
        return Engines(primary=primary, secondary=secondary, reviewer=reviewer)

    return factory


def _book_with_ink(tmp_path: Path) -> Path:
    """A page image that genuinely has something on it (a plate, not a leaf)."""

    book = tmp_path / "plate.png"
    image = Image.new("RGB", (80, 120), "white")
    for x in range(10, 70):
        for y in range(20, 100):
            image.putpixel((x, y), (20, 20, 20))
    image.save(book)
    return book


def test_a_measured_blank_page_exports_without_a_person(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A page with no ink at all is settled by measurement, not by a click.

    This is the #74 case that *can* be automated: the engines read nothing and the
    raster has nothing to read. Requiring a human to confirm that would make a
    562-page book's blank leaves a manual chore for no added safety.
    """

    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_custom_factory(BlankEngine("primary"), BlankEngine("secondary")),
    )
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--json",
            "--modified",
            "2024-01-01T00:00:00Z",
        ]
    )

    report = json.loads(capsys.readouterr().out)
    assert code == 0
    assert report["confirmed_blank_pages"] == [0]
    store = SQLiteStore(store_dir / "project.sqlite3")
    project = store.list_projects()[0]
    confirmations = store.list_page_confirmations(project.id, 0)
    assert [(item.kind, item.actor) for item in confirmations] == [("blank", "evidence")]
    assert confirmations[0].ink_ratio == 0.0


def test_export_refuses_a_page_with_ink_but_no_text_until_it_is_confirmed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression for #74: a page nobody could read must not pass as a blank leaf.

    The page has ink on it, so "the engines read nothing" is a failure, not a blank
    leaf. Export refuses, and the operator has to say what the page is.
    """

    book = _book_with_ink(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_custom_factory(BlankEngine("primary"), BlankEngine("secondary")),
    )
    capsys.readouterr()

    code = run(["export", "--store", str(store_dir), "--out", str(out_path)])

    captured = capsys.readouterr()
    assert code == 2
    assert "not yet confirmed as textless" in captured.err
    assert "scribeforge confirm --page N" in captured.err
    assert not out_path.exists()

    confirm_code = run(
        [
            "confirm",
            "--store",
            str(store_dir),
            "--page",
            "0",
            "--kind",
            "non_text",
            "--reason",
            "frontispiece plate, no caption",
        ]
    )
    assert confirm_code == 0
    export_code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--modified",
            "2024-01-01T00:00:00Z",
        ]
    )
    assert export_code == 0
    assert out_path.exists()


def test_export_embeds_the_cover_and_reports_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A confirmed picture must reach the reader, and the report must say so.

    The fixture book is a single page of artwork, so it is the cover: the first
    page of a scan that carries no text is the one page a reading system should
    show in a library grid.
    """

    book = _book_with_ink(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_custom_factory(BlankEngine("primary"), BlankEngine("secondary")),
    )
    run(
        [
            "confirm",
            "--store",
            str(store_dir),
            "--page",
            "0",
            "--kind",
            "non_text",
            "--reason",
            "frontispiece plate, no caption",
        ]
    )
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--json",
            "--modified",
            "2024-01-01T00:00:00Z",
        ]
    )

    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert code == 0
    assert report["images"] == 1
    assert report["cover_image"]["page"] == 0
    assert report["cover_image"]["media_type"] == "image/png"
    with zipfile.ZipFile(out_path) as archive:
        images = [name for name in archive.namelist() if name.startswith("OEBPS/images/")]
        package = archive.read("OEBPS/content.opf").decode("utf-8")
    assert images == ["OEBPS/images/page-000001.png"]
    assert 'properties="cover-image"' in package
    assert '<meta name="cover" content="image-page-0"/>' in package


def test_export_warns_that_docx_does_not_carry_page_images(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book_with_ink(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.docx"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_custom_factory(BlankEngine("primary"), BlankEngine("secondary")),
    )
    run(
        [
            "confirm",
            "--store",
            str(store_dir),
            "--page",
            "0",
            "--kind",
            "non_text",
            "--reason",
            "frontispiece plate, no caption",
        ]
    )
    capsys.readouterr()

    code = run(["export", "--store", str(store_dir), "--out", str(out_path)])

    captured = capsys.readouterr()
    assert code == 0
    assert "page images: 1 embedded" not in captured.out
    assert "DOCX export omits whole-page images" in captured.err
    assert run(["export", "--store", str(store_dir), "--out", str(out_path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["images"] == 0
    assert report["cover_image"] is None
    assert report["docx_omitted_page_images"] == [0]


def test_confirm_makes_a_textless_page_exportable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_custom_factory(BlankEngine("primary"), BlankEngine("secondary")),
    )

    code = run(
        [
            "confirm",
            "--store",
            str(store_dir),
            "--page",
            "0",
            "--kind",
            "blank",
            "--reason",
            "empty leaf before the title page",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "confirmed page 0 as blank" in captured.out

    export_code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--json",
            "--modified",
            "2024-01-01T00:00:00Z",
        ]
    )
    report = json.loads(capsys.readouterr().out)
    assert export_code == 0
    assert out_path.exists()
    assert report["confirmed_blank_pages"] == [0]
    assert report["accepted_pairs"] == 0
    assert report["requires_human_review"] is False


def test_confirm_rejects_an_unknown_page(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(["confirm", "--store", str(store_dir), "--page", "7", "--reason", "blank"])

    assert code == 2
    assert "no page 7" in capsys.readouterr().err


def test_confirm_requires_a_reason(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    capsys.readouterr()

    code = run(["confirm", "--store", str(store_dir), "--page", "0", "--reason", "   "])

    assert code == 2
    assert "--reason must not be empty" in capsys.readouterr().err


def test_export_reports_the_machine_accepted_share(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_custom_factory(
            LowConfidenceEngine("primary", "鸦"),
            LowConfidenceEngine("secondary", "鸦"),
            FakeReviewer(),
        ),
    )
    capsys.readouterr()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--json",
            "--modified",
            "2024-01-01T00:00:00Z",
        ]
    )

    report = json.loads(capsys.readouterr().out)
    assert code == 0
    assert report["machine_accepted"] == 1
    assert report["human_accepted"] == 0
    assert report["requires_human_review"] is True
    assert report["spot_check"][0]["reasons"] == ["low_confidence"]
    assert report["spot_check"][0]["content_risk"] > 0


def test_strict_acceptance_refuses_an_unspot_checked_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_custom_factory(
            LowConfidenceEngine("primary", "鸦"),
            LowConfidenceEngine("secondary", "鸦"),
            FakeReviewer(),
        ),
    )
    capsys.readouterr()

    readiness = ["export-readiness", "--store", str(store_dir)]
    assert run(readiness) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ready"] and report["blocking_count"] == 0
    (check,) = report["issues"]
    assert check["kind"] == "spot_check" and not check["blocking"]
    assert report["summary"]["machine_accepted"] == 1
    assert run([*readiness, "--strict-acceptance"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert not report["ready"] and report["blocking_count"] == 1
    assert report["issues"][0]["blocking"]
    assert not out_path.exists()

    code = run(
        [
            "export",
            "--store",
            str(store_dir),
            "--out",
            str(out_path),
            "--strict-acceptance",
            "--modified",
            "2024-01-01T00:00:00Z",
        ]
    )

    captured = capsys.readouterr()
    assert code == 2
    assert "--strict-acceptance" in captured.err
    assert not out_path.exists()


class GuessingEngine(FakeEngine):
    """An engine that reports 0.1 confidence: it is telling us it cannot read."""

    def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
        box = BoundingBox(0.1, 0.1, 0.8, 0.02)
        token = OCRToken(self._text, 0.1, box)
        return PageOCRResult(page_index, self.name, "1.0", (OCRLine(self._text, box, (token,)),))


def test_export_names_the_reason_a_pair_is_blocked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refusal that only says "1 unresolved pair" is not actionable (issue #75)."""

    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_custom_factory(
            GuessingEngine("primary", "鸦"), GuessingEngine("secondary", "鸦")
        ),
    )
    capsys.readouterr()

    code = run(["export", "--store", str(store_dir), "--out", str(out_path)])

    captured = capsys.readouterr()
    assert code == 2
    assert "page 0 pair 0" in captured.err
    assert "low_confidence" in captured.err
    assert not out_path.exists()


def test_export_reports_unrepresentable_characters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    out_path = tmp_path / "out.epub"
    run(
        ["process", str(book), "--store", str(store_dir)],
        engine_factory=_custom_factory(
            GuessingEngine("primary", "\ufffd"), GuessingEngine("secondary", "\ufffd")
        ),
    )
    capsys.readouterr()

    code = run(["export", "--store", str(store_dir), "--out", str(out_path)])

    captured = capsys.readouterr()
    assert code == 2
    assert "unrepresentable_text" in captured.err
    assert "U+FFFD" in captured.err
    assert not out_path.exists()


def test_rehash_pages_records_digests_for_pages_without_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_dir = tmp_path / "Book.scribeforge"
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Book", "book.pdf", "source-hash")

    assets = store_dir / "assets"
    assets.mkdir(parents=True)
    page_image = assets / "page-000001.png"
    page_image.write_bytes(b"legacy page image bytes")
    # Imported before schema v11: no page asset digest recorded.
    store.add_page(project_id, 0, str(page_image.resolve()), 100, 200)

    code = run(["rehash-pages", "--store", str(store_dir), "--json"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["rehashed"] == 1
    assert payload["missing"] == 0

    pages = store.list_pages(project_id)
    assert pages[0].page_asset_sha256 is not None
    assert pages[0].page_asset_version == 1
    assert pages[0].page_asset_byte_size == len(b"legacy page image bytes")


def test_rehash_pages_reports_missing_raster(tmp_path: Path) -> None:
    store_dir = tmp_path / "Book.scribeforge"
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Book", "book.pdf", "source-hash")
    store.add_page(project_id, 0, "/gone/page-000001.png", 100, 200)

    code = run(["rehash-pages", "--store", str(store_dir)])
    assert code == 2

    pages = store.list_pages(project_id)
    assert pages[0].page_asset_sha256 is None


def test_process_and_repair_keep_unrepresentable_text_blocked_from_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"

    def factory(runtime_root: Path) -> Engines:
        return Engines(FakeEngine("primary", "\ufffd"), FakeEngine("secondary", "\ufffd"))

    run(
        ["process", str(book), "--store", str(store_dir), "--repair-rounds", "1"],
        engine_factory=factory,
    )
    capsys.readouterr()
    store = SQLiteStore(store_dir / "project.sqlite3")
    project_id = store.list_projects()[0].id
    assert store.latest_decision(project_id, 0, 0) is None
    assert (
        run(["repair", "--store", str(store_dir), "--repair-rounds", "1"], engine_factory=factory)
        == 1
    )
    assert (
        run(
            [
                "export",
                "--store",
                str(store_dir),
                "--out",
                str(tmp_path / "blocked.epub"),
                "--title",
                "Book",
            ]
        )
        != 0
    )
    assert not (tmp_path / "blocked.epub").exists()


def test_process_refuses_changed_source_after_project_identity_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    original = cli_module._ensure_project

    def change_after_identity_check(store, path):
        project_id = original(store, path)
        Image.new("RGB", (80, 120), "black").save(book)
        return project_id

    monkeypatch.setattr(cli_module, "_ensure_project", change_after_identity_check)
    code = run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory())
    assert code == 2
    assert "source" in capsys.readouterr().err.lower()
    store = SQLiteStore(store_dir / "project.sqlite3")
    project = store.list_projects()[0]
    assert store.list_pages(project.id) == ()
    assert not (store_dir / "assets").exists()


def test_process_image_uses_verified_snapshot_if_original_changes_during_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = _book(tmp_path)
    original_bytes = book.read_bytes()
    store_dir = tmp_path / "store"
    open_source = cli_module.open_page_source
    passed_paths: list[Path] = []

    def change_original_before_render(path):
        passed_paths.append(path)
        source = open_source(path)

        class ChangedSource:
            page_count = source.page_count

            def render_page(self, index):
                Image.new("RGB", (81, 121), "black").save(book)
                return source.render_page(index)

            def close(self) -> None:
                source.close()

        return ChangedSource()

    monkeypatch.setattr(cli_module, "open_page_source", change_original_before_render)
    assert (
        run(
            ["process", str(book), "--store", str(store_dir), "--no-preprocess"],
            engine_factory=_factory(),
        )
        == 0
    )
    store = SQLiteStore(store_dir / "project.sqlite3")
    project = store.list_projects()[0]
    page = store.list_pages(project.id)[0]
    assert (page.width, page.height) == (80, 120)
    assert Path(page.source_image).read_bytes() == original_bytes
    assert project.source_sha256 == hashlib.sha256(original_bytes).hexdigest()
    assert passed_paths and passed_paths[0] != book and not passed_paths[0].exists()


def test_process_pdf_keeps_every_page_bound_to_same_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scribeforge.adapters.pdf_pages import PdfPageSource

    book = tmp_path / "book.pdf"

    def write_pdf(color: str) -> None:
        first = Image.new("RGB", (40, 60), color)
        second = Image.new("RGB", (40, 60), color)
        try:
            first.save(book, format="PDF", save_all=True, append_images=[second])
        finally:
            first.close()
            second.close()

    write_pdf("white")
    original_bytes = book.read_bytes()
    render = PdfPageSource.render_page
    snapshot_paths: list[Path] = []

    def change_original_after_first(source, page_index):
        snapshot_paths.append(source._path)
        result = render(source, page_index)
        if page_index == 0:
            write_pdf("black")
        return result

    monkeypatch.setattr(PdfPageSource, "render_page", change_original_after_first)
    store_dir = tmp_path / "store"
    assert (
        run(
            ["process", str(book), "--store", str(store_dir), "--no-preprocess"],
            engine_factory=_factory(),
        )
        == 0
    )
    store = SQLiteStore(store_dir / "project.sqlite3")
    project = store.list_projects()[0]
    pages = store.list_pages(project.id)
    assert len(pages) == 2
    assert project.source_sha256 == hashlib.sha256(original_bytes).hexdigest()
    for page in pages:
        with Image.open(page.source_image) as image:
            assert image.convert("L").getextrema()[0] > 240
    assert len(snapshot_paths) == 2 and snapshot_paths[0] == snapshot_paths[1]
    assert snapshot_paths[0] != book and not snapshot_paths[0].exists()


def test_process_closes_the_page_source_before_removing_the_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows cannot delete a file that still has an open handle.

    ``PdfPageSource`` keeps its pdfium document open for the whole import, so
    the CLI has to close it before ``verified_source_snapshot`` removes the
    snapshot directory. Without that the snapshot survives on Windows and the
    source stays locked; on Linux the bug is invisible, so assert the close
    itself rather than the deletion.
    """
    book = tmp_path / "book.pdf"
    first = Image.new("RGB", (40, 60), "white")
    second = Image.new("RGB", (40, 60), "white")
    try:
        first.save(book, format="PDF", save_all=True, append_images=[second])
    finally:
        first.close()
        second.close()

    closed: list[bool] = []
    original_open = cli_module.open_page_source

    class TrackingSource:
        def __init__(self, source) -> None:
            self._source = source
            self.page_count = source.page_count

        def render_page(self, index):
            return self._source.render_page(index)

        def close(self) -> None:
            closed.append(True)
            self._source.close()

    monkeypatch.setattr(
        cli_module, "open_page_source", lambda path: TrackingSource(original_open(path))
    )
    store_dir = tmp_path / "store"
    assert (
        run(
            ["process", str(book), "--store", str(store_dir), "--no-preprocess"],
            engine_factory=_factory(),
        )
        == 0
    )
    assert closed == [True], "the CLI must close the page source exactly once"


def test_process_import_exception_cleans_source_snapshot_and_can_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = _book(tmp_path)
    original = cli_module.open_page_source
    snapshots: list[Path] = []

    def fail_during_render(path):
        snapshots.append(path)
        source = original(path)

        class FailingSource:
            page_count = source.page_count

            def render_page(self, index):
                raise RuntimeError("render failed")

            def close(self) -> None:
                source.close()

        return FailingSource()

    monkeypatch.setattr(cli_module, "open_page_source", fail_during_render)
    store_dir = tmp_path / "store"
    assert run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory()) == 2
    assert snapshots and snapshots[0] != book and not snapshots[0].exists()
    store = SQLiteStore(store_dir / "project.sqlite3")
    project = store.list_projects()[0]
    assert store.list_pages(project.id) == ()
    assert store.load_job(store.ensure_job(project.id, JobStage.IMPORT)).state.value == "failed"
    monkeypatch.undo()
    assert run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory()) == 0


def test_interrupted_pdf_import_rejects_changed_source_then_resumes_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scribeforge.adapters.pdf_pages import PdfPageSource

    book = tmp_path / "book.pdf"
    a = Image.new("RGB", (40, 60), "white")
    b = Image.new("RGB", (40, 60), "white")
    try:
        a.save(book, format="PDF", save_all=True, append_images=[b])
    finally:
        a.close()
        b.close()
    source_bytes = book.read_bytes()
    render = PdfPageSource.render_page
    snapshots: list[Path] = []

    def interrupt(source, page_index):
        snapshots.append(source._path)
        if page_index == 1:
            book.write_bytes(b"different source")
            raise RuntimeError("render interrupted")
        return render(source, page_index)

    store_dir = tmp_path / "store"
    monkeypatch.setattr(PdfPageSource, "render_page", interrupt)
    args = ["process", str(book), "--store", str(store_dir), "--no-preprocess"]
    assert run(args, engine_factory=_factory()) == 2
    assert snapshots and all(not path.exists() for path in snapshots)
    store = SQLiteStore(store_dir / "project.sqlite3")
    project = store.list_projects()[0]
    pages = store.list_pages(project.id)
    assert [page.page_index for page in pages] == [0]
    first = Path(pages[0].source_image)
    first_bytes = first.read_bytes()
    monkeypatch.undo()
    assert run(args, engine_factory=_factory()) == 2
    assert "source sha-256 differs" in capsys.readouterr().err.lower()
    assert [page.page_index for page in store.list_pages(project.id)] == [0]
    assert first.read_bytes() == first_bytes
    # The original bytes go back, and the file is re-read to prove the write
    # landed before the next import computes the source digest. On Windows a
    # write is not guaranteed visible to another open handle immediately, and
    # a stale digest here makes the resume look like a changed source.
    book.write_bytes(source_bytes)
    assert book.read_bytes() == source_bytes
    assert run(args, engine_factory=_factory()) == 0
    assert [page.page_index for page in store.list_pages(project.id)] == [0, 1]
    assert first.read_bytes() == first_bytes


def test_cancelled_snapshot_does_not_modify_an_owned_import_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    store_dir.mkdir()
    owner = SQLiteStore(store_dir / "project.sqlite3")
    owner.initialize()
    pid = owner.create_project(
        "book", str(book.resolve()), hashlib.sha256(book.read_bytes()).hexdigest()
    )
    job_id = owner.ensure_job(pid, JobStage.IMPORT)
    owner.start_job(job_id)
    monkeypatch.setattr(cli_module, "_start_cancel_control", lambda token: token.cancel())
    try:
        assert (
            run(
                ["process", str(book), "--store", str(store_dir), "--cancelable"],
                engine_factory=_factory(),
                stdout=io.StringIO(),
            )
            == 130
        )
        current = owner.load_job(job_id)
        assert current.state.value == "running"
        assert current.attempts == 1
        assert current.last_error is None
    finally:
        owner.fail_job(job_id, "test cleanup")


def test_rehash_pages_reports_concurrent_evidence_change_without_clobbering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import sqlite3
    from contextlib import closing

    from scribeforge.storage import sqlite as storage

    root = tmp_path / "store"
    store = SQLiteStore(root / "project.sqlite3")
    store.initialize()
    pid = store.create_project("Book", "book.pdf", "source-hash")
    image = tmp_path / "page.png"
    image.write_bytes(b"legacy")
    page_id = store.add_page(pid, 0, str(image), 10, 20)
    concurrent_hash = hashlib.sha256(b"other evidence").hexdigest()
    measure = storage._measure_page_asset

    def concurrent_record(path: Path) -> tuple[str, int]:
        digest = measure(path)
        with closing(sqlite3.connect(root / "project.sqlite3")) as db, db:
            db.execute(
                "UPDATE pages SET page_asset_sha256=?, page_asset_byte_size=14, "
                "page_asset_version=1 WHERE id=?",
                (concurrent_hash, page_id),
            )
        return digest

    monkeypatch.setattr(storage, "_measure_page_asset", concurrent_record)
    assert run(["rehash-pages", "--store", str(root), "--json"]) == 2
    output = capsys.readouterr()
    assert "rehash" in output.err.lower()
    assert output.out == ""
    assert store.list_pages(pid)[0].page_asset_sha256 == concurrent_hash


def test_rehash_pages_empty_raster_reports_error_without_recording_digest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "store"
    store = SQLiteStore(root / "project.sqlite3")
    store.initialize()
    pid = store.create_project("book", "book.pdf", "hash")
    path = tmp_path / "empty.png"
    path.write_bytes(b"")
    store.add_page(pid, 0, str(path), 10, 20)
    assert run(["rehash-pages", "--store", str(root), "--json"]) == 2
    captured = capsys.readouterr()
    assert "empty" in captured.err
    assert captured.out == ""
    assert store.list_pages(pid)[0].page_asset_sha256 is None


def test_export_refuses_replaced_recorded_cover_preserving_existing_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _book_with_ink(tmp_path)
    root = tmp_path / "store"
    output = tmp_path / "out.epub"
    assert (
        run(
            ["process", str(source), "--store", str(root)],
            engine_factory=_custom_factory(BlankEngine("primary"), BlankEngine("secondary")),
        )
        == 0
    )
    assert (
        run(
            [
                "confirm",
                "--store",
                str(root),
                "--page",
                "0",
                "--kind",
                "non_text",
                "--reason",
                "checked illustration",
            ]
        )
        == 0
    )
    store = SQLiteStore(root / "project.sqlite3")
    project = store.list_projects()[0]
    page = store.list_pages(project.id)[0]
    assert page.page_asset_sha256 is not None
    original = Path(page.source_image).read_bytes()
    Image.new("RGB", (200, 200), "red").save(page.source_image)
    replacement = Path(page.source_image).read_bytes()
    assert original != replacement
    output.write_bytes(b"existing publication")
    capsys.readouterr()
    code = run(["export", "--store", str(root), "--out", str(output)])
    captured = capsys.readouterr()
    assert code == 2
    assert "recorded" in captured.err.lower()
    assert output.read_bytes() == b"existing publication"
    assert Path(page.source_image).read_bytes() == replacement
    Path(page.source_image).write_bytes(original)
    assert run(["export", "--store", str(root), "--out", str(output)]) == 0
    with zipfile.ZipFile(output) as archive:
        assert archive.read("OEBPS/images/page-000001.png") == original


def test_rehash_pages_rejects_partial_evidence_without_digest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import sqlite3

    root = tmp_path / "store"
    store = SQLiteStore(root / "project.sqlite3")
    store.initialize()
    pid = store.create_project("book", "book.pdf", "hash")
    path = tmp_path / "page.png"
    path.write_bytes(b"legacy raster")
    store.add_page(pid, 0, str(path), 10, 20)
    with sqlite3.connect(root / "project.sqlite3") as db:
        db.execute("UPDATE pages SET page_asset_parameters_json=?", ('{"dpi": 300}',))
    before = store.list_pages(pid)[0]
    assert run(["rehash-pages", "--store", str(root), "--json"]) == 2
    captured = capsys.readouterr()
    assert "incomplete" in captured.err
    assert captured.out == ""
    assert store.list_pages(pid)[0] == before
    assert path.read_bytes() == b"legacy raster"


def test_audit_cli_reports_partial_page_evidence_as_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import sqlite3

    from scribeforge.domain.page_asset import PageAssetEvidence

    root = tmp_path / "store"
    store = SQLiteStore(root / "project.sqlite3")
    store.initialize()
    pid = store.create_project("book", "book.pdf", "hash")
    image = tmp_path / "page.png"
    image.write_bytes(b"page")
    store.add_page(pid, 0, str(image), 10, 20, page_asset=PageAssetEvidence.from_bytes(b"page"))
    with sqlite3.connect(root / "project.sqlite3") as db:
        db.execute("UPDATE pages SET page_asset_byte_size=NULL")
    assert run(["audit", "--store", str(root), "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert any(
        item["code"] == "page_asset_evidence_invalid" and item["severity"] == "error"
        for item in report["findings"]
    )


def test_export_fails_closed_with_a_clean_error_on_ambiguous_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # #150: a historical multi-batch store must fail the export with exit 2 and
    # a readable message, never a traceback and never a silently wrong EPUB.
    store_dir = tmp_path / "store"
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    store.create_project("Book", "book.pdf", "hash")
    out_path = tmp_path / "out.epub"

    def assemble(_store: SQLiteStore, _project_id: int, *, include_page_furniture: bool) -> None:
        raise ValueError(
            "ambiguous verification batch for decision on project 1, page 1, pair 2; "
            "preserve the history and create a new project for reprocessing"
        )

    monkeypatch.setattr(cli_module, "assemble_verified_content", assemble)
    code = run(["export", "--store", str(store_dir), "--out", str(out_path)], stdout=io.StringIO())

    captured = capsys.readouterr()
    assert code == 2
    assert "ambiguous" in captured.err.lower()
    assert "Traceback" not in captured.err
    assert not out_path.exists()


def test_review_text_labels_the_preprocessed_coordinate_frame(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # #124: the plain-text review display must say which frame the OCR boxes
    # belong to, so a reviewer never reads preprocessed-frame coordinates as
    # if they were original-scan coordinates.
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    assert (
        run(
            ["process", str(book), "--store", str(store_dir)],
            engine_factory=_factory(reviewer=UncertainReviewer()),
        )
        == 0
    )
    capsys.readouterr()

    code = run(["review", "--store", str(store_dir)])

    captured = capsys.readouterr()
    assert code == 0
    assert "frame=preprocessed" in captured.out
    assert "frame_image=" in captured.out
    assert "preprocessed" in captured.out.split("frame_image=", 1)[1].splitlines()[0]


def test_review_text_labels_the_original_frame_when_preprocessing_is_disabled(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    assert (
        run(
            ["process", str(book), "--store", str(store_dir), "--no-preprocess"],
            engine_factory=_factory(reviewer=UncertainReviewer()),
        )
        == 0
    )
    capsys.readouterr()

    code = run(["review", "--store", str(store_dir)])

    captured = capsys.readouterr()
    assert code == 0
    assert "frame=original" in captured.out
    store = SQLiteStore(store_dir / "project.sqlite3")
    page = store.list_pages(store.list_projects()[0].id)[0]
    assert page.source_image in captured.out.split("frame_image=", 1)[1].splitlines()[0]


def test_scoped_retry_only_runs_selected_failed_page(tmp_path: Path) -> None:
    book = tmp_path / "book.pdf"
    images = [Image.new("RGB", (80, 120), (i, i, i)) for i in (255, 254, 253)]
    images[0].save(book, save_all=True, append_images=images[1:])
    store_dir = tmp_path / "store"
    assert (
        run(
            ["process", str(book), "--store", str(store_dir)],
            engine_factory=_factory(secondary=False),
        )
        == 1
    )
    store = SQLiteStore(store_dir / "project.sqlite3")
    project_id = store.list_projects()[0].id
    before = store.list_jobs(project_id)
    assert (
        run(
            ["process", str(book), "--store", str(store_dir), "--page-index", "1"],
            engine_factory=_factory(),
        )
        == 0
    )
    after = store.list_jobs(project_id)
    before_by_id = {job.id: job for job in before}
    for job in after:
        if job.id in before_by_id and job.page_index != 1:
            assert job == before_by_id[job.id]
    primary_before = next(
        j for j in before if j.page_index == 1 and j.stage is JobStage.PRIMARY_OCR
    )
    assert store.load_job(primary_before.id) == primary_before
    secondary = next(j for j in after if j.page_index == 1 and j.stage is JobStage.SECONDARY_OCR)
    assert secondary.attempts == 2
    assert secondary.state.value == "succeeded"


def test_scoped_retry_rejects_invalid_pages_and_existing_log(tmp_path: Path) -> None:
    book = _book(tmp_path)
    store_dir = tmp_path / "store"
    assert run(["process", str(book), "--store", str(store_dir)], engine_factory=_factory()) == 0
    store = SQLiteStore(store_dir / "project.sqlite3")
    project_id = store.list_projects()[0].id
    before = store.list_jobs(project_id)
    log = tmp_path / "old.jsonl"
    log.write_text("keep original", encoding="utf-8")
    for extra in (
        ["--page-index", "5"],
        ["--page-index", "-1"],
        ["--page-index", "0", "--page-index", "0"],
        ["--page-index", "0", "--events-file", str(log)],
    ):
        assert (
            run(
                ["process", str(book), "--store", str(store_dir), *extra], engine_factory=_factory()
            )
            == 2
        )
        assert store.list_jobs(project_id) == before
    assert log.read_text(encoding="utf-8") == "keep original"

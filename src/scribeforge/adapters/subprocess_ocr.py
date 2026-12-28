from __future__ import annotations

import atexit
import json
import math
import os
import queue
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, BinaryIO

from scribeforge.domain.cancellation import (
    CancellationToken,
    ProcessingCancelled,
    current_cancellation_token,
)
from scribeforge.domain.ocr import (
    BlockType,
    BoundingBox,
    OCRBlock,
    OCRLine,
    OCRToken,
    PageDirection,
    PageOCRResult,
)
from scribeforge.observability import redact_text
from scribeforge.workers.protocol import SUPPORTED_SCHEMA_VERSIONS, canonical_block_label

DEFAULT_WORKER_TIMEOUT_SECONDS = 600.0
DEFAULT_VLM_TIMEOUT_SECONDS = 120.0
DEFAULT_MAX_WORKER_OUTPUT_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_WORKER_LOG_BYTES = 4 * 1024 * 1024
_MAX_ERROR_DETAIL_BYTES = 32 * 1024
_PROCESS_POLL_INTERVAL_SECONDS = 0.05


class OCREngineTimeoutError(TimeoutError):
    """A worker did not finish before its configured per-page deadline."""


class OCREngineOutputLimitError(RuntimeError):
    """A worker exceeded the bounded stdout or stderr allowance."""


class OCREngineProcessError(subprocess.CalledProcessError):
    """Worker exit with bounded, best-effort redacted diagnostics.

    Python's default CalledProcessError string omits stderr, so page jobs used to
    retain only the exit status and lost the actual engine traceback. The text
    can still contain book content or unfamiliar secrets; treat it as private.
    """

    def __init__(self, returncode: int, engine: str, page_index: int, stderr: str) -> None:
        self.engine = engine
        self.page_index = page_index
        self.diagnostic = redact_text(stderr).strip()
        super().__init__(returncode, ("OCR worker", engine), stderr=self.diagnostic)

    def __str__(self) -> str:
        summary = f"OCR worker {self.engine} failed on page {self.page_index + 1} (exit {self.returncode})"
        return f"{summary}; worker stderr: {self.diagnostic}" if self.diagnostic else summary


class OCREvidenceError(RuntimeError):
    """A worker reported a structured parse failure together with its evidence.

    The worker exits zero on a parse failure so stdout -- which carries the
    structured error, the diagnostics and (when small enough) the original
    middle-JSON -- survives; the adapter turns that document into this typed
    exception. Callers persist ``raw_evidence`` before re-raising: losing the
    evidence would leave the original failure unreproducible, and swallowing
    the exception would mark a partially parsed page as successful.
    """

    def __init__(
        self,
        *,
        engine: str,
        page_index: int,
        parse_error: dict[str, Any],
        raw_evidence: dict[str, Any] | None,
        diagnostics: list[dict[str, Any]],
    ) -> None:
        self.engine = engine
        self.page_index = page_index
        self.parse_error = parse_error
        self.raw_evidence = raw_evidence
        self.diagnostics = diagnostics
        error_type = parse_error.get("type", "unknown")
        message = parse_error.get("message") or "worker reported a parse failure"
        path = parse_error.get("path")
        location = f" at {path}" if path else ""
        super().__init__(
            f"{engine} parse failure on page {page_index}: {error_type}: {message}{location}"
        )


def _worker_evidence(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Retain optional worker evidence without changing canonical OCR fields.

    Three layers are kept apart on purpose: structured ``diagnostics`` (what
    the parser could not turn into text, with raw values and JSON paths),
    per-line and per-block provenance (source paths, original labels, reading
    order) so a canonical line or block can be traced back to the middle-JSON
    node that produced it, and the run-level ``raw_evidence`` blob the worker
    attached (parser version, source digest, capture time, inlined source JSON
    for failed pages).
    """

    evidence: dict[str, Any] = {}
    diagnostics = raw.get("diagnostics")
    if diagnostics is not None:
        if not isinstance(diagnostics, list) or any(
            not isinstance(item, dict) for item in diagnostics
        ):
            raise TypeError("OCR worker diagnostics must be a list of objects")
        evidence["diagnostics"] = diagnostics

    line_extras: list[dict[str, Any]] = []
    raw_lines = raw.get("lines", [])
    if isinstance(raw_lines, list):
        for index, item in enumerate(raw_lines):
            if not isinstance(item, dict):
                continue
            extra = {
                key: value
                for key, value in item.items()
                if key not in {"text", "box", "tokens", "confidence"}
            }
            if extra:
                line_extras.append({"line_index": index, **extra})
    if line_extras:
        evidence["lines"] = line_extras

    block_extras: list[dict[str, Any]] = []
    raw_blocks = raw.get("blocks", [])
    if isinstance(raw_blocks, list):
        for index, item in enumerate(raw_blocks):
            if not isinstance(item, dict):
                continue
            extra = {
                key: value
                for key, value in item.items()
                if key not in {"type", "box", "line_start", "line_end"}
            }
            if extra:
                block_extras.append({"block_index": index, **extra})
    if block_extras:
        evidence["blocks"] = block_extras

    run_evidence = raw.get("raw_evidence")
    if run_evidence is not None:
        if not isinstance(run_evidence, dict):
            raise TypeError("OCR worker raw_evidence must be an object")
        evidence.update(run_evidence)
    return evidence or None


def block_type_from_label(label: object) -> BlockType:
    """Map an engine label to a :class:`BlockType` without ever failing a page.

    An unrecognised label becomes ``UNKNOWN`` rather than raising: a new engine
    category must not make previously readable pages unprocessable. The label
    aliases live in the worker contract so workers and the adapter agree.
    """

    return BlockType(canonical_block_label(label))


def direction_from_value(value: object) -> PageDirection:
    """Map a worker direction string, defaulting to horizontal left-to-right."""

    if isinstance(value, str):
        for direction in PageDirection:
            if direction.value == value.strip().lower():
                return direction
    return PageDirection.HORIZONTAL_LR


class _PersistentWorkerSession:
    """Long-lived ``--serve`` OCR worker process speaking UTF-8 JSONL over stdio."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        environment: dict[str, str] | None,
        engine_name: str,
        startup_timeout_seconds: float,
    ) -> None:
        self._engine_name = engine_name
        self._stderr_chunks: list[bytes] = []
        self._stderr_lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._stdout_queue: queue.Queue[bytes | None] = queue.Queue()
        self._closed = False

        from scribeforge.utf8_stdio import utf8_subprocess_env

        process_options: dict[str, Any] = {}
        if os.name == "nt":
            process_options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            process_options["start_new_session"] = True

        self._process = subprocess.Popen(
            [*command, "--serve"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=utf8_subprocess_env(environment),
            **process_options,
        )
        self._stdout_thread = threading.Thread(
            target=self._pump_stdout, name=f"scribeforge-warm-out-{engine_name}", daemon=True
        )
        self._stderr_thread = threading.Thread(
            target=self._pump_stderr, name=f"scribeforge-warm-err-{engine_name}", daemon=True
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

        try:
            # Wait for the worker's {"ready": true} handshake.
            ready_msg = self._read_response(
                timeout_seconds=startup_timeout_seconds,
                page_index=-1,
                cancellation_token=current_cancellation_token(),
                expect_ready=True,
            )
            if not isinstance(ready_msg, dict) or not ready_msg.get("ready"):
                raise RuntimeError(f"persistent worker {engine_name} did not report ready")
        except BaseException:
            self.close()
            raise

    @property
    def pid(self) -> int:
        return self._process.pid

    def _pump_stdout(self) -> None:
        stdout = self._process.stdout
        assert stdout is not None
        try:
            for line in stdout:
                self._stdout_queue.put(line)
        except OSError:
            pass
        finally:
            try:
                stdout.close()
            except OSError:
                pass
            self._stdout_queue.put(None)

    def _pump_stderr(self) -> None:
        stderr = self._process.stderr
        assert stderr is not None
        total = 0
        try:
            for chunk in iter(lambda: stderr.read(4096), b""):
                if total < _MAX_ERROR_DETAIL_BYTES:
                    keep = chunk[: _MAX_ERROR_DETAIL_BYTES - total]
                    with self._stderr_lock:
                        self._stderr_chunks.append(keep)
                    total += len(keep)
        except OSError:
            pass
        finally:
            try:
                stderr.close()
            except OSError:
                pass

    def _captured_stderr(self) -> str:
        with self._stderr_lock:
            return b"".join(self._stderr_chunks).decode("utf-8", errors="replace")

    def _read_response(
        self,
        *,
        timeout_seconds: float,
        page_index: int,
        cancellation_token: CancellationToken | None,
        expect_ready: bool = False,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_seconds
        while True:
            if cancellation_token is not None and cancellation_token.cancelled:
                self.close()
                raise ProcessingCancelled("OCR cancelled while waiting for persistent worker")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.close()
                raise OCREngineTimeoutError(
                    f"OCR worker {self._engine_name} timed out on page {page_index} "
                    f"after {timeout_seconds:g}s"
                )
            try:
                raw_line = self._stdout_queue.get(
                    timeout=min(_PROCESS_POLL_INTERVAL_SECONDS, remaining)
                )
            except queue.Empty:
                continue
            if raw_line is None:
                try:
                    self._process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
                exit_code = self._process.poll()
                stderr = self._captured_stderr()
                self.close()
                raise OCREngineProcessError(
                    exit_code if exit_code not in (None, 0) else 1,
                    self._engine_name,
                    page_index,
                    stderr,
                )
            text = raw_line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                # Ignore stray non-JSON library log lines emitted to stdout.
                continue
            if not isinstance(parsed, dict):
                continue
            if expect_ready:
                if "ready" in parsed:
                    return parsed
                continue
            if "ok" in parsed:
                return parsed

    def is_alive(self) -> bool:
        return not self._closed and self._process.poll() is None

    def analyze(
        self,
        image_path: str,
        page_index: int,
        *,
        timeout_seconds: float,
        cancellation_token: CancellationToken | None,
    ) -> dict[str, Any]:
        if cancellation_token is not None:
            cancellation_token.raise_if_cancelled()
        if not self.is_alive() or self._process.stdin is None:
            raise BrokenPipeError(f"persistent worker {self._engine_name} is not running")
        payload = (
            json.dumps({"image": image_path, "page_index": page_index}, ensure_ascii=False) + "\n"
        ).encode("utf-8")
        self._process.stdin.write(payload)
        self._process.stdin.flush()
        response = self._read_response(
            timeout_seconds=timeout_seconds,
            page_index=page_index,
            cancellation_token=cancellation_token,
            expect_ready=False,
        )
        if not response.get("ok"):
            detail = str(response.get("error", "persistent worker page error"))
            raise OCREngineProcessError(1, self._engine_name, page_index, detail)
        document = response.get("document")
        if not isinstance(document, dict):
            raise TypeError("persistent worker response missing document object")
        return document

    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        try:
            stdin = self._process.stdin
            if stdin is not None and not stdin.closed:
                try:
                    stdin.write(b'{"shutdown": true}\n')
                    stdin.flush()
                except OSError:
                    pass
                try:
                    stdin.close()
                except OSError:
                    pass
            if self._process.poll() is None:
                try:
                    self._process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    try:
                        self._process.terminate()
                    except OSError:
                        pass
                    try:
                        self._process.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        _terminate_process_tree(self._process)
            if self._process.poll() is None:
                _terminate_process_tree(self._process)
            for stream in (self._process.stdout, self._process.stderr):
                if stream is not None and not stream.closed:
                    try:
                        stream.close()
                    except OSError:
                        pass
            for reader in (self._stdout_thread, self._stderr_thread):
                if reader.is_alive() and reader is not threading.current_thread():
                    reader.join(timeout=2.0)
        except Exception:  # noqa: BLE001, S110 - never let cleanup mask an OCR exception
            pass


class SubprocessOCREngine:
    """Adapter for isolated OCR workers using a versioned JSON stdout contract.

    An optional environment is merged over the process environment, and an
    optional preflight hook runs before each page so a backend that is no longer
    healthy fails loudly instead of silently producing wrong evidence.
    """

    def __init__(
        self,
        name: str,
        command: Sequence[str],
        *,
        environment: Mapping[str, str] | None = None,
        preflight: Callable[[], None] | None = None,
        timeout_seconds: float = DEFAULT_WORKER_TIMEOUT_SECONDS,
        max_output_bytes: int = DEFAULT_MAX_WORKER_OUTPUT_BYTES,
        max_log_bytes: int = DEFAULT_MAX_WORKER_LOG_BYTES,
        vram_mib: int | None = None,
        persistent: bool = False,
    ) -> None:
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("worker timeout must be finite and greater than zero")
        if max_output_bytes < 1 or max_log_bytes < 1:
            raise ValueError("worker output and log limits must be positive")
        if vram_mib is not None and vram_mib < 1:
            raise ValueError(f"vram_mib must be >= 1 when set, got {vram_mib}")
        self._name = name
        self._command = tuple(command)
        self._environment = None if environment is None else dict(environment)
        self._preflight = preflight
        self._timeout_seconds = timeout_seconds
        self._max_output_bytes = max_output_bytes
        self._max_log_bytes = max_log_bytes
        self._vram_mib = vram_mib
        self._persistent = persistent
        self._persistent_unsupported = False
        self._sessions_lock = threading.Lock()
        self._thread_local = threading.local()
        self._thread_limit_override: int | None = None
        self._all_sessions: list[_PersistentWorkerSession] = []
        if persistent:
            atexit.register(self.close)

    @property
    def name(self) -> str:
        return self._name

    @property
    def vram_mib(self) -> int | None:
        """Declared VRAM footprint per resident page (MiB), if known.

        Page-level scheduling (issue #70) sums this over the engines of a page
        to cap concurrency under a GPU memory budget.
        """
        return self._vram_mib

    @property
    def timeout_seconds(self) -> float:
        """Configured per-page worker deadline."""

        return self._timeout_seconds

    def set_thread_limit_override(self, threads: int | None) -> None:
        """Temporarily override BLAS/OpenMP thread caps for newly spawned workers."""

        if threads is not None and threads < 1:
            raise ValueError(f"threads must be >= 1 when set, got {threads}")
        self._thread_limit_override = threads

    def _build_process_env(self) -> dict[str, str]:
        from scribeforge.domain.scheduling import (
            BLAS_THREAD_ENV_VARS,
            detect_available_ram_mib,
            resolve_blas_thread_limits,
        )

        process_env = os.environ.copy()
        if self._environment:
            process_env.update(self._environment)
        if self._thread_limit_override is not None:
            override_val = str(self._thread_limit_override)
            for key in BLAS_THREAD_ENV_VARS:
                process_env[key] = override_val
        else:
            limits = resolve_blas_thread_limits(available_ram_mib=detect_available_ram_mib())
            for key, value in limits.items():
                process_env.setdefault(key, value)
        return process_env

    @property
    def persistent(self) -> bool:
        """Whether this engine reuses a warm ``--serve`` worker process."""

        return self._persistent

    def close(self) -> None:
        """Shut down all warm persistent worker sessions owned by this engine."""

        if self._persistent:
            atexit.unregister(self.close)
        with self._sessions_lock:
            sessions = list(self._all_sessions)
            self._all_sessions.clear()
        self._thread_local.session = None
        for session in sessions:
            try:
                session.close()
            except Exception:  # noqa: BLE001, S110 - best-effort cleanup across all threads
                pass

    def _discard_session(self, session: _PersistentWorkerSession) -> None:
        if getattr(self._thread_local, "session", None) is session:
            self._thread_local.session = None
        with self._sessions_lock:
            self._all_sessions = [item for item in self._all_sessions if item is not session]
        session.close()

    def _get_or_start_session(self, process_env: dict[str, str] | None) -> _PersistentWorkerSession:
        session: _PersistentWorkerSession | None = getattr(self._thread_local, "session", None)
        if session is not None and session.is_alive():
            return session
        if session is not None:
            self._discard_session(session)
        session = _PersistentWorkerSession(
            self._command,
            environment=process_env,
            engine_name=self._name,
            startup_timeout_seconds=min(self._timeout_seconds, 180.0),
        )
        self._thread_local.session = session
        with self._sessions_lock:
            self._all_sessions.append(session)
        return session

    def _analyze_page_oneshot(
        self,
        image_path: str,
        page_index: int,
        process_env: dict[str, str] | None,
    ) -> PageOCRResult:
        command = [*self._command, "--image", image_path, "--page-index", str(page_index)]
        return_code, stdout, stderr = _run_worker_process(
            command,
            environment=process_env,
            engine_name=self._name,
            page_index=page_index,
            timeout_seconds=self._timeout_seconds,
            max_output_bytes=self._max_output_bytes,
            max_log_bytes=self._max_log_bytes,
            cancellation_token=current_cancellation_token(),
        )
        if return_code != 0:
            raise OCREngineProcessError(return_code, self._name, page_index, stderr)
        return self.parse_document(json.loads(stdout), page_index)

    def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
        if self._preflight is not None:
            self._preflight()
        process_env = self._build_process_env()
        if self._persistent and not self._persistent_unsupported:
            try:
                session = self._get_or_start_session(process_env)
            except (ProcessingCancelled, OCREngineTimeoutError):
                raise
            except Exception:  # noqa: BLE001 - worker may not support --serve
                self._persistent_unsupported = True
                return self._analyze_page_oneshot(image_path, page_index, process_env)
            try:
                document = session.analyze(
                    image_path,
                    page_index,
                    timeout_seconds=self._timeout_seconds,
                    cancellation_token=current_cancellation_token(),
                )
            except (ProcessingCancelled, OCREngineTimeoutError):
                self._discard_session(session)
                raise
            except OCREngineProcessError:
                if not session.is_alive():
                    self._discard_session(session)
                raise
            except Exception:  # noqa: BLE001 - crash/pipe break falls back cleanly
                self._discard_session(session)
                return self._analyze_page_oneshot(image_path, page_index, process_env)
            return self.parse_document(document, page_index)
        return self._analyze_page_oneshot(image_path, page_index, process_env)

    def parse_document(self, raw: Any, page_index: int) -> PageOCRResult:
        """Parse a worker result document of any supported schema version."""

        if not isinstance(raw, dict):
            raise TypeError("OCR worker output must be a JSON object")
        schema_version = raw.get("schema_version")
        if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
            raise ValueError("unsupported OCR worker schema")
        if raw.get("engine") != self._name:
            raise ValueError("OCR worker engine identity mismatch")
        if raw.get("page_index") != page_index:
            raise ValueError("OCR worker page identity mismatch")

        diagnostics: list[dict[str, Any]] = []
        raw_diagnostics = raw.get("diagnostics")
        if raw_diagnostics is not None:
            if not isinstance(raw_diagnostics, list) or any(
                not isinstance(item, dict) for item in raw_diagnostics
            ):
                raise TypeError("OCR worker diagnostics must be a list of objects")
            diagnostics = raw_diagnostics

        worker_evidence = raw.get("raw_evidence")
        if worker_evidence is not None and not isinstance(worker_evidence, dict):
            raise TypeError("OCR worker raw_evidence must be an object")
        parse_error = (
            worker_evidence.get("parse_error") if isinstance(worker_evidence, dict) else None
        )
        if parse_error is not None:
            if not isinstance(parse_error, dict):
                raise TypeError("OCR worker parse_error must be an object")
            # A page whose payload failed to parse must never be recorded as a
            # successful run: raise with the evidence attached so the caller
            # can persist it before the job is marked failed.
            raise OCREvidenceError(
                engine=self._name,
                page_index=page_index,
                parse_error=parse_error,
                raw_evidence=_worker_evidence(raw),
                diagnostics=diagnostics,
            )

        engine_version = raw.get("engine_version")
        if not isinstance(engine_version, str):
            raise TypeError("OCR worker engine_version must be a string")
        lines = tuple(self._line(item) for item in raw.get("lines", []))
        result = PageOCRResult(
            page_index=page_index,
            engine=self._name,
            engine_version=engine_version,
            lines=lines,
            blocks=self._blocks(raw.get("blocks", []), line_count=len(lines)),
            direction=direction_from_value(raw.get("direction")),
            direction_declared=raw.get("direction") is not None,
            raw_evidence=_worker_evidence(raw),
        )
        return result

    @staticmethod
    def _box(values: Any) -> BoundingBox:
        if values is None:
            # Placeholder geometry for missing bbox; bbox_missing flag carries
            # the real signal.  Zero box is a safe placeholder that passes
            # BoundingBox validation.
            return BoundingBox(0.0, 0.0, 0.0, 0.0)
        if not isinstance(values, list) or len(values) != 4:
            raise ValueError("OCR worker box must contain x, y, width, height")
        return BoundingBox(*(float(value) for value in values))

    @staticmethod
    def _blocks(raw: Any, *, line_count: int) -> tuple[OCRBlock, ...]:
        if raw is None:
            return ()
        if not isinstance(raw, list):
            raise TypeError("OCR worker blocks must be a list")

        blocks: list[OCRBlock] = []
        for item in raw:
            if not isinstance(item, dict):
                raise TypeError("OCR worker block must be an object")
            raw_start = item.get("line_start", 0)
            raw_end = item.get("line_end", line_count)
            if not isinstance(raw_start, int) or not isinstance(raw_end, int):
                raise TypeError("OCR worker block line range must be integers")
            if raw_end < raw_start:
                raise TypeError("OCR worker block line range is inverted")
            blocks.append(
                OCRBlock(
                    block_type=block_type_from_label(item.get("type")),
                    box=SubprocessOCREngine._box(item.get("box")),
                    line_start=raw_start,
                    line_end=raw_end,
                    bbox_missing=bool(item.get("bbox_missing", False)),
                )
            )
        return tuple(blocks)

    @classmethod
    def _line(cls, raw: Any) -> OCRLine:
        if not isinstance(raw, dict):
            raise TypeError("OCR worker line must be an object")
        raw_tokens = raw.get("tokens")
        if raw_tokens is None:
            tokens = None
        else:
            if not isinstance(raw_tokens, list):
                raise TypeError("OCR worker line tokens must be a list or null")
            token_entries: list[OCRToken] = []
            for token in raw_tokens:
                if not isinstance(token, dict):
                    raise TypeError("OCR worker token must be an object")
                token_text = token.get("text")
                # str() coercion here would silently turn a broken worker
                # payload into plausible-looking evidence; a non-string token
                # text is a contract violation and must fail loudly.
                if not isinstance(token_text, str):
                    raise TypeError("OCR worker token text must be a string")
                token_entries.append(
                    OCRToken(
                        text=token_text,
                        confidence=(
                            None if token.get("confidence") is None else float(token["confidence"])
                        ),
                        box=cls._box(token["box"]),
                    )
                )
            tokens = tuple(token_entries)
        raw_confidence = raw.get("confidence")
        line_text = raw.get("text")
        if not isinstance(line_text, str):
            raise TypeError("OCR worker line text must be a string")
        return OCRLine(
            text=line_text,
            box=cls._box(raw.get("box")),
            tokens=tokens,
            confidence=None if raw_confidence is None else float(raw_confidence),
            bbox_missing=bool(raw.get("bbox_missing", False)),
        )


def _run_worker_process(
    command: Sequence[str],
    *,
    environment: Mapping[str, str] | None,
    engine_name: str,
    page_index: int,
    timeout_seconds: float,
    max_output_bytes: int,
    max_log_bytes: int,
    cancellation_token: CancellationToken | None,
) -> tuple[int, str, str]:
    """Run one worker with bounded disk-backed output and process-tree cleanup."""

    if cancellation_token is not None:
        cancellation_token.raise_if_cancelled()
    with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
        process_options: dict[str, Any] = {}
        if os.name == "nt":
            process_options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            process_options["start_new_session"] = True
        from scribeforge.utf8_stdio import utf8_subprocess_env

        process = subprocess.Popen(
            list(command),
            stdin=subprocess.DEVNULL,
            stdout=stdout_file,
            stderr=stderr_file,
            env=utf8_subprocess_env(environment),
            **process_options,
        )
        started_at = time.monotonic()
        try:
            while process.poll() is None:
                if cancellation_token is not None:
                    cancellation_token.raise_if_cancelled()
                stdout_size = os.fstat(stdout_file.fileno()).st_size
                stderr_size = os.fstat(stderr_file.fileno()).st_size
                if stdout_size > max_output_bytes:
                    raise OCREngineOutputLimitError(
                        f"OCR worker {engine_name} exceeded stdout output limit "
                        f"of {max_output_bytes} bytes on page {page_index + 1}"
                    )
                if stderr_size > max_log_bytes:
                    raise OCREngineOutputLimitError(
                        f"OCR worker {engine_name} exceeded stderr log limit "
                        f"of {max_log_bytes} bytes on page {page_index + 1}"
                    )
                remaining = timeout_seconds - (time.monotonic() - started_at)
                if remaining <= 0:
                    raise OCREngineTimeoutError(
                        f"OCR worker {engine_name} timed out on page {page_index + 1} "
                        f"after {timeout_seconds:g} seconds"
                    )
                time.sleep(min(_PROCESS_POLL_INTERVAL_SECONDS, remaining))

            if cancellation_token is not None:
                cancellation_token.raise_if_cancelled()
            stdout_size = os.fstat(stdout_file.fileno()).st_size
            stderr_size = os.fstat(stderr_file.fileno()).st_size
            if stdout_size > max_output_bytes:
                raise OCREngineOutputLimitError(
                    f"OCR worker {engine_name} exceeded stdout output limit "
                    f"of {max_output_bytes} bytes on page {page_index + 1}"
                )
            if stderr_size > max_log_bytes:
                raise OCREngineOutputLimitError(
                    f"OCR worker {engine_name} exceeded stderr log limit "
                    f"of {max_log_bytes} bytes on page {page_index + 1}"
                )
            stdout_file.seek(0)
            stdout = stdout_file.read(max_output_bytes + 1).decode("utf-8", errors="replace")
            stderr = _read_tail(stderr_file, min(max_log_bytes, _MAX_ERROR_DETAIL_BYTES))
            return_code = process.returncode
            if return_code is None:
                return_code = process.wait()
            return return_code, stdout, stderr
        except OCREngineTimeoutError as exc:
            _terminate_process_tree(process)
            detail = _read_tail(stderr_file, _MAX_ERROR_DETAIL_BYTES)
            if detail:
                raise OCREngineTimeoutError(
                    f"{exc}; worker stderr: {redact_text(detail)}"
                ) from None
            raise
        except KeyboardInterrupt:
            _terminate_process_tree(process)
            raise ProcessingCancelled("processing cancelled by user") from None
        except BaseException:
            _terminate_process_tree(process)
            raise


def _read_tail(stream: BinaryIO, max_bytes: int) -> str:
    size = os.fstat(stream.fileno()).st_size
    stream.seek(max(0, size - max_bytes))
    return stream.read(max_bytes).decode("utf-8", errors="replace").strip()


def _terminate_process_tree(process: subprocess.Popen[bytes]) -> None:
    """Terminate a worker and descendants, including engine CLIs it launched."""

    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        return

    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        if process.poll() is None:
            process.terminate()
    try:
        process.wait(timeout=0.35)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        if process.poll() is None:
            process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()

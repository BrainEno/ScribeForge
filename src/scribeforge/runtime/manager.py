from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from scribeforge.domain.cancellation import ProcessingCancelled, raise_if_cancelled
from scribeforge.runtime.models import (
    DEFAULT_INSTALL_STEP_TIMEOUT_SECONDS,
    InstallStep,
    RuntimeBackendPlan,
    RuntimePlan,
)
from scribeforge.runtime.process import (
    RuntimeCommandOutputLimitError,
    RuntimeCommandTimeoutError,
    run_runtime_process,
)
from scribeforge.runtime.sizes import estimate_backend

__all__ = [
    "RuntimeCommandOutputLimitError",
    "RuntimeCommandTimeoutError",
    "RuntimeEvent",
    "RuntimeInstallError",
    "RuntimeManager",
    "RuntimeStatus",
    "SubprocessExecutor",
]


class CommandExecutor(Protocol):
    def run(
        self,
        argv: tuple[str, ...],
        env: dict[str, str] | None = None,
        *,
        timeout_seconds: float = DEFAULT_INSTALL_STEP_TIMEOUT_SECONDS,
    ) -> None: ...


class SubprocessExecutor:
    def __init__(
        self,
        *,
        max_output_bytes: int = 4 * 1024 * 1024,
        max_log_bytes: int = 4 * 1024 * 1024,
    ) -> None:
        if max_output_bytes < 1 or max_log_bytes < 1:
            raise ValueError("runtime command output limits must be positive")
        self._max_output_bytes = max_output_bytes
        self._max_log_bytes = max_log_bytes

    def run(
        self,
        argv: tuple[str, ...],
        env: dict[str, str] | None = None,
        *,
        timeout_seconds: float = DEFAULT_INSTALL_STEP_TIMEOUT_SECONDS,
    ) -> None:
        process_env = None
        if env:
            # Caller shell/index settings must not redirect a reviewed lock to a
            # different package source. Managed UV_* values are added back below.
            process_env = {
                key: value for key, value in os.environ.items() if not key.startswith("UV_")
            }
            # httpx inside managed runtimes raises ImportError when ALL_PROXY is a
            # socks5* URL without socksio installed, even when HTTP(S)_PROXY works.
            has_http_proxy = bool(
                process_env.get("HTTPS_PROXY")
                or process_env.get("https_proxy")
                or process_env.get("HTTP_PROXY")
                or process_env.get("http_proxy")
            )
            if has_http_proxy:
                for socks_key in ("ALL_PROXY", "all_proxy"):
                    val = process_env.get(socks_key, "")
                    if val.lower().startswith("socks"):
                        process_env.pop(socks_key, None)
            process_env.update(env)
        return_code, stdout, stderr = run_runtime_process(
            argv,
            environment=process_env,
            timeout_seconds=timeout_seconds,
            max_output_bytes=self._max_output_bytes,
            max_log_bytes=self._max_log_bytes,
        )
        if return_code != 0:
            raise subprocess.CalledProcessError(return_code, argv, output=stdout, stderr=stderr)


@dataclass(frozen=True, slots=True)
class RuntimeStatus:
    state: str
    failed_step: str | None = None


@dataclass(frozen=True, slots=True)
class RuntimeEvent:
    backend: str
    phase: str
    state: str
    step: str | None
    completed_steps: int
    total_steps: int
    # Issue #214: cumulative byte counters so the UI can show real progress of
    # the *estimated* download/install footprint (estimates, not measurements).
    downloaded_bytes: int = 0
    installed_bytes: int = 0


class RuntimeInstallError(RuntimeError):
    pass


class RuntimeManager:
    def __init__(
        self,
        root: Path,
        executor: CommandExecutor | None = None,
        on_event: Callable[[RuntimeEvent], None] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        if timeout_seconds is not None and (
            not math.isfinite(timeout_seconds) or timeout_seconds <= 0
        ):
            raise ValueError("runtime step timeout must be finite and greater than zero")
        self._root = root
        self._executor = executor or SubprocessExecutor()
        self._on_event = on_event
        self._timeout_seconds = timeout_seconds
        self._state_path = root / "runtime-state.json"

    def install(self, plan: RuntimePlan) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        failures: list[str] = []
        for backend in plan.backends:
            if backend.optional:
                continue
            try:
                if self.status(backend.name).state == "ready" and backend.environment_dir.is_dir():
                    # Recheck existing environments without reinstalling. A failed check
                    # is actionable through explicit per-engine repair.
                    self._run_backend_steps(replace(backend, steps=(), model_steps=()))
                    self._mark_ready(backend)
                else:
                    self._run_backend(backend)
            except RuntimeInstallError as exc:
                # One broken backend should not prevent the other OCR engine
                # from being installed and usable.
                failures.append(str(exc))
        if failures:
            raise RuntimeInstallError("; ".join(failures))

    def repair(self, plan: RuntimePlan, backend: str) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        self._run_backend(plan.backend(backend))

    def status(self, backend: str) -> RuntimeStatus:
        state = self._read_state()
        backends = state.get("backends")
        if not isinstance(backends, dict):
            return RuntimeStatus("missing")
        raw = backends.get(backend)
        if not isinstance(raw, dict):
            return RuntimeStatus("missing")
        value = raw.get("state")
        failed_step = raw.get("failed_step")
        return RuntimeStatus(
            state=value if isinstance(value, str) else "missing",
            failed_step=failed_step if isinstance(failed_step, str) else None,
        )

    def _run_backend(self, backend: RuntimeBackendPlan) -> None:
        staging: Path | None = None
        active = backend
        if backend.transactional_environment:
            staging = backend.environment_dir.with_name(
                f".{backend.name}.staging-{uuid.uuid4().hex}"
            )
            active = self._relocate_backend(backend, staging)
        try:
            self._run_backend_steps(active)
            if staging is not None:
                self._publish_environment(staging, backend.environment_dir)
        except (RuntimeInstallError, ProcessingCancelled):
            raise
        except Exception as exc:
            self._set_status(backend.name, RuntimeStatus("failed", "publish"))
            total = len(backend.steps) + len(backend.model_steps) + len(backend.health_checks)
            self._emit(RuntimeEvent(backend.name, "install", "failed", "publish", total, total))
            detail = str(exc).strip()
            suffix = f": {detail}" if detail else ""
            raise RuntimeInstallError(f"{backend.name}:publish{suffix}") from exc
        finally:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)

        self._mark_ready(backend)

    def _mark_ready(self, backend: RuntimeBackendPlan) -> None:
        self._set_status(backend.name, RuntimeStatus("ready"))
        total = len(backend.steps) + len(backend.model_steps) + len(backend.health_checks)
        estimate = estimate_backend(backend.name)
        self._emit(
            RuntimeEvent(
                backend.name,
                "complete",
                "ready",
                None,
                total,
                total,
                estimate.download_bytes + estimate.model_bytes,
                estimate.install_bytes,
            )
        )

    @staticmethod
    def _relocate_backend(backend: RuntimeBackendPlan, staging: Path) -> RuntimeBackendPlan:
        final_text = str(backend.environment_dir)
        staging_text = str(staging)

        def relocate_steps(steps: tuple[InstallStep, ...]) -> tuple[InstallStep, ...]:
            relocated = []
            for step in steps:
                argv = []
                for argument in step.argv:
                    if argument == final_text:
                        argument = staging_text
                    elif argument.startswith((final_text + "/", final_text + "\\")):
                        argument = staging_text + argument[len(final_text) :]
                    argv.append(argument)
                relocated.append(replace(step, argv=tuple(argv)))
            return tuple(relocated)

        return replace(
            backend,
            environment_dir=staging,
            steps=relocate_steps(backend.steps),
            model_steps=relocate_steps(backend.model_steps),
            health_checks=relocate_steps(backend.health_checks),
        )

    @staticmethod
    def _publish_environment(staging: Path, final: Path) -> None:
        if not staging.exists():
            # Lightweight executor fakes do not create filesystem environments.
            return
        previous = final.with_name(f".{final.name}.previous-{uuid.uuid4().hex}")
        had_previous = final.exists()
        if had_previous:
            final.replace(previous)
        try:
            staging.replace(final)
        except Exception:
            if had_previous and previous.exists() and not final.exists():
                previous.replace(final)
            raise
        if had_previous:
            shutil.rmtree(previous, ignore_errors=True)

    def _run_backend_steps(self, backend: RuntimeBackendPlan) -> None:
        backend.environment_dir.parent.mkdir(parents=True, exist_ok=True)
        environment = dict(backend.environment)
        phases = (
            ("install", backend.steps),
            ("models", backend.model_steps),
            ("health", backend.health_checks),
        )
        total = sum(len(steps) for _, steps in phases)
        completed = 0
        # Issue #214: phase-completed byte counters derived from the curated
        # per-backend estimates; they describe expected progress, never exact
        # transferred bytes.
        estimate = estimate_backend(backend.name)
        downloaded = 0
        installed = 0
        self._set_status(backend.name, RuntimeStatus("installing"))

        def event(phase: str, state: str, step: str | None) -> RuntimeEvent:
            return RuntimeEvent(
                backend.name,
                phase,
                state,
                step,
                completed,
                total,
                downloaded,
                installed,
            )

        for phase, steps in phases:
            if not steps:
                continue
            phase_state = "installing" if phase == "install" else phase
            self._set_status(backend.name, RuntimeStatus(phase_state))
            self._emit(event(phase, "started", None))
            for step in steps:
                self._emit(event(phase, "step_started", step.name))
                try:
                    self._run_step(step, environment)
                except ProcessingCancelled:
                    failed_step = step.name if phase == "install" else f"{phase}:{step.name}"
                    self._set_status(backend.name, RuntimeStatus("cancelled", failed_step))
                    self._emit(event(phase, "cancelled", step.name))
                    raise
                except Exception as exc:
                    failed_step = step.name if phase == "install" else f"{phase}:{step.name}"
                    self._set_status(backend.name, RuntimeStatus("failed", failed_step))
                    self._emit(event(phase, "failed", step.name))
                    detail = ""
                    if isinstance(exc, subprocess.CalledProcessError):
                        detail = (exc.stderr or exc.stdout or "").strip()
                    if not detail:
                        detail = str(exc).strip()
                    if len(detail) > 1200:
                        detail = detail[-1200:]
                    suffix = f": {detail}" if detail else ""
                    raise RuntimeInstallError(f"{backend.name}:{failed_step}{suffix}") from exc
                completed += 1
                self._emit(event(phase, "step_completed", step.name))
            if phase == "install":
                installed = estimate.install_bytes
                downloaded += estimate.download_bytes
            elif phase == "models":
                downloaded += estimate.model_bytes
            self._emit(event(phase, "completed", None))

    def _run_step(self, step: InstallStep, environment: dict[str, str]) -> None:
        timeout_seconds = self._timeout_seconds or step.timeout_seconds
        deadline = time.monotonic() + timeout_seconds
        for attempt in range(1, step.attempts + 1):
            raise_if_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeCommandTimeoutError(
                    f"runtime step {step.name} exceeded its overall timeout "
                    f"of {timeout_seconds:g} seconds"
                )
            try:
                if environment:
                    self._executor.run(step.argv, environment, timeout_seconds=remaining)
                else:
                    self._executor.run(step.argv, timeout_seconds=remaining)
                if time.monotonic() >= deadline:
                    raise RuntimeCommandTimeoutError(
                        f"runtime step {step.name} exceeded its overall timeout "
                        f"of {timeout_seconds:g} seconds"
                    )
                return
            except ProcessingCancelled:
                raise
            except Exception as exc:
                if time.monotonic() >= deadline:
                    raise RuntimeCommandTimeoutError(
                        f"runtime step {step.name} exceeded its overall timeout "
                        f"of {timeout_seconds:g} seconds"
                    ) from exc
                if attempt == step.attempts:
                    raise

    def _emit(self, event: RuntimeEvent) -> None:
        if self._on_event is not None:
            self._on_event(event)

    def _set_status(self, backend: str, status: RuntimeStatus) -> None:
        state = self._read_state()
        backends = state.setdefault("backends", {})
        if not isinstance(backends, dict):
            backends = {}
            state["backends"] = backends
        backends[backend] = {
            "state": status.state,
            "failed_step": status.failed_step,
        }
        self._write_state(state)

    def _read_state(self) -> dict[str, object]:
        if not self._state_path.exists():
            return {"schema_version": 1, "backends": {}}
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"schema_version": 1, "backends": {}}
        if not isinstance(raw, dict) or raw.get("schema_version") != 1:
            return {"schema_version": 1, "backends": {}}
        return raw

    def _write_state(self, state: dict[str, object]) -> None:
        temporary = self._state_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        temporary.replace(self._state_path)

"""Runtime environment provisioning, health checks, model discovery, and VLM checks."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TextIO, cast

from scribeforge.domain.cancellation import ProcessingCancelled
from scribeforge.runtime.models import RuntimeLayout
from scribeforge.runtime.paths import default_runtime_root

from ._common import (
    EXIT_CANCELLED,
    EXIT_FATAL,
    EXIT_OK,
    EXIT_PARTIAL,
    _configured_vlm_reviewer,
)


def _vlm_check(args: argparse.Namespace, out: TextIO) -> int:
    """Run one explicit crop/image diagnostic without opening or changing a project."""
    image_path: Path = args.image
    if not image_path.is_file():
        print(f"error: VLM check image not found: {image_path}", file=sys.stderr)
        return EXIT_FATAL

    try:
        reviewer = _configured_vlm_reviewer(args)
    except ValueError as exc:
        print(f"error: VLM configuration: {exc}", file=sys.stderr)
        return EXIT_FATAL
    if reviewer is None:
        print(
            "error: VLM configuration: --vlm-endpoint and --vlm-model are required",
            file=sys.stderr,
        )
        return EXIT_FATAL

    try:
        reading = reviewer.transcribe_crop(str(image_path.resolve()), page_index=0, pair_index=0)
    except Exception as exc:  # noqa: BLE001 - diagnostics must surface adapter/server failures
        print(f"error: VLM check failed: {exc}", file=sys.stderr)
        return EXIT_FATAL

    status = (
        "uncertain"
        if reading.uncertain
        else ("blank" if not reading.text.strip() else "transcribed")
    )
    report: dict[str, object] = {
        "schema_version": 1,
        "status": status,
        "image": str(image_path.resolve()),
        "model": reading.model,
        "model_version": reading.model_version,
        "text": reading.text,
        "uncertain": reading.uncertain,
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True), file=out)
    else:
        print(f"VLM check: {status}", file=out)
        print(f"Model: {reading.model} ({reading.model_version})", file=out)
        print(f"Image: {image_path.resolve()}", file=out)
        print(f"Transcription: {reading.text!r}", file=out)
        if status != "transcribed":
            print(
                "This result is diagnostic only; it has not been accepted as project text.",
                file=out,
            )

    return EXIT_OK if status == "transcribed" else EXIT_PARTIAL


def _runtime_check(args: argparse.Namespace, out: TextIO) -> int:
    """Stream an explicit synthetic OCR check and a final bounded report."""
    from scribeforge.observability import redact_text
    from scribeforge.runtime.health import check_runtime

    root = args.runtime_root if args.runtime_root is not None else default_runtime_root()

    def emit(record: dict[str, object]) -> None:
        print(json.dumps({"schema_version": 1, **record}, ensure_ascii=True), file=out, flush=True)

    try:
        results = check_runtime(
            root, on_start=lambda name: emit({"type": "progress", "backend": name})
        )
    except ProcessingCancelled:
        emit({"type": "result", "cancelled": True, "success": False, "results": []})
        return EXIT_CANCELLED
    except Exception as exc:  # noqa: BLE001 - expose diagnostic without claiming success
        emit(
            {
                "type": "result",
                "cancelled": False,
                "success": False,
                "results": [],
                "error": redact_text(str(exc))[-4000:],
            }
        )
        return EXIT_FATAL
    success = all(result.state == "passed" for result in results)
    emit(
        {
            "type": "result",
            "cancelled": False,
            "success": success,
            "results": [result.as_dict() for result in results],
        }
    )
    return EXIT_OK if success else EXIT_PARTIAL


def _runtime_status(args: argparse.Namespace, out: TextIO) -> int:
    """Report private runtime state without installing, repairing, or changing it."""
    from scribeforge.runtime.workflow import RuntimeSetupWorkflow

    runtime_root: Path = (
        args.runtime_root if args.runtime_root is not None else default_runtime_root()
    )
    try:
        overview = RuntimeSetupWorkflow(runtime_root).inspect()
    except Exception as exc:  # noqa: BLE001 - diagnostics must remain actionable
        print(f"error: could not inspect runtime state: {exc}", file=sys.stderr)
        return EXIT_FATAL

    layout = RuntimeLayout(runtime_root)
    profile = overview.hardware
    from scribeforge.runtime.sizes import estimate_payload, preflight

    backends: dict[str, dict[str, object]] = {}
    optional_backends = getattr(overview, "optional_backends", {}) or {}
    named = [("mineru", overview.mineru, False), ("paddleocr", overview.paddleocr, False)]
    named += [(name, status, True) for name, status in sorted(optional_backends.items())]
    # Issue #214: per-backend size estimates travel with each backend entry so
    # the desktop UI can budget the first run before any download starts.
    estimates = estimate_payload(name for name, _, _ in named)
    for name, backend_status, optional in named:
        environment = layout.environment_dir(name)
        backends[name] = {
            "state": backend_status.state,
            "failed_step": backend_status.failed_step,
            "environment_path": str(environment),
            "environment_exists": environment.is_dir(),
            "optional": optional,
            "estimates": estimates.get(name, {}),
        }
    # Issue #214: disk preflight for the core first-run backends; the UI blocks
    # "初始化环境" when the runtime-root drive cannot fit the estimate.
    from scribeforge.runtime.location import external_model_location

    core_names = [name for name, _, optional in named if not optional]
    model_location = external_model_location()
    if args.location_profile or model_location is not None:
        core_names = [
            name
            for name in core_names
            if backends[name]["state"] != "ready"
            or not layout.python_executable(name, profile.os_name).is_file()
        ]
        for name in core_names:
            if backends[name]["state"] == "ready":
                backends[name]["state"] = "missing"
    disk = cast(
        dict[str, Any], preflight(runtime_root, core_names, reuse_models=model_location is not None)
    )
    models_path = model_location or layout.models_dir

    # Model reuse: report which locked models are already on disk so the client
    # can label a reinstall as "skip download" instead of blind waiting.
    from scribeforge.runtime.discovery import managed_model_status

    models_report = managed_model_status(models_path)

    paths = {
        "models": str(models_path),
        "models_exists": models_path.is_dir(),
        "cache": str(layout.cache_dir),
        "cache_exists": layout.cache_dir.is_dir(),
        "tools": str(layout.tools_dir),
        "tools_exists": layout.tools_dir.is_dir(),
    }
    hardware = {
        "os": profile.os_name,
        "architecture": profile.architecture,
        "gpu_name": profile.gpu_name,
        "nvidia_driver": profile.nvidia_driver,
        "vram_mb": profile.vram_mb,
        "ram_mb": profile.ram_mb,
    }
    report = {
        "schema_version": 1,
        "runtime_root": str(runtime_root),
        "runtime_root_exists": runtime_root.is_dir(),
        "uv_available": overview.uv_available,
        "hardware": hardware,
        "paths": paths,
        "backends": backends,
        "disk": disk,
        "models": models_report,
    }

    if args.json:
        # ASCII-safe: frozen Windows consoles are cp1252 and would crash on Chinese (#214)
        print(json.dumps(report, ensure_ascii=True, sort_keys=True), file=out)
    else:
        print(f"Runtime root: {runtime_root}", file=out)
        print(f"uv: {'available' if overview.uv_available else 'missing'}", file=out)
        gpu = profile.gpu_name or "not detected"
        print(f"GPU: {gpu}", file=out)
        print(
            f"VRAM: {profile.vram_mb} MiB" if profile.vram_mb is not None else "VRAM: unknown",
            file=out,
        )
        print(
            f"RAM: {profile.ram_mb} MiB" if profile.ram_mb is not None else "RAM: unknown",
            file=out,
        )
        for name, backend_report in backends.items():
            failed_step = backend_report["failed_step"]
            suffix = f" (failed step: {failed_step})" if failed_step else ""
            print(f"{name}: {backend_report['state']}{suffix}", file=out)
        from scribeforge.runtime.sizes import format_bytes

        print(f"Models: {paths['models']}", file=out)
        downloaded = models_report["downloaded_backends"]
        if isinstance(downloaded, list) and downloaded:
            print(
                "Downloaded models: "
                + ", ".join(str(name) for name in downloaded)
                + " (setup reuses these instead of downloading again)",
                file=out,
            )
        print(f"Cache: {paths['cache']}", file=out)
        print(
            f"Disk: free {format_bytes(int(disk['free_bytes']))} / "
            f"total {format_bytes(int(disk['total_bytes']))} on {disk['path']}",
            file=out,
        )
        print(
            f"First-run estimate: ~{format_bytes(int(disk['required_bytes']))} "
            f"({'sufficient' if disk['sufficient'] else 'INSUFFICIENT — see advice'})",
            file=out,
        )
        print(f"Advice: {disk['advice']}", file=out)
    return EXIT_OK


def _runtime_discover_models(args: argparse.Namespace, out: TextIO) -> int:
    """Report already-downloaded OCR models without changing anything on disk."""

    from scribeforge.runtime.discovery import candidate_lines, discover_models

    root = args.runtime_root if args.runtime_root is not None else default_runtime_root()
    try:
        report = discover_models(
            runtime_root=root,
            search_roots=tuple(args.search_root),
            include_default_roots=not args.no_default_roots,
            max_depth=args.max_depth,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
    payload = report.as_dict()
    if args.json:
        print(json.dumps(payload, ensure_ascii=True), file=out)
        return EXIT_OK
    candidates = report.candidates
    if not candidates:
        print("No downloaded OCR models were found in the scanned locations.", file=out)
        for path in report.searched_roots:
            print(f"  scanned: {path}", file=out)
        return EXIT_OK
    reusable = [c for c in candidates if c.reusable]
    if reusable:
        print(
            f"Found {len(reusable)} reusable model location(s); "
            "install setup can skip the model download:",
            file=out,
        )
    else:
        print("Found model files that cannot be reused yet:", file=out)
    for line in candidate_lines(candidates):
        print(line, file=out)
    return EXIT_OK


def _runtime_clean(args: argparse.Namespace, out: TextIO) -> int:
    """Remove disposable runtime artifacts and report freed bytes (issue #214)."""
    from scribeforge.runtime.cleanup import clean_runtime_artifacts

    runtime_root: Path = (
        args.runtime_root if args.runtime_root is not None else default_runtime_root()
    )
    try:
        report = cast(
            dict[str, Any],
            clean_runtime_artifacts(
                runtime_root,
                include_cache=bool(args.cache),
                include_models=bool(args.models),
            ),
        )
    except Exception as exc:  # noqa: BLE001 - cleanup must stay actionable
        print(f"error: could not clean runtime artifacts: {exc}", file=sys.stderr)
        return EXIT_FATAL
    from scribeforge.runtime.sizes import format_bytes

    if args.json:
        # ASCII-safe: frozen Windows consoles are cp1252 and would crash on Chinese (#214)
        print(json.dumps(report, ensure_ascii=True, sort_keys=True), file=out)
    else:
        print(f"Runtime root: {runtime_root}", file=out)
        print(f"Freed: {format_bytes(int(report['freed_bytes']))}", file=out)
        for removed in report["removed"]:
            print(f"removed: {removed}", file=out)
        print(f"Kept: {', '.join(str(item) for item in report['kept'])}", file=out)
    return EXIT_OK


def _setup(args: argparse.Namespace, out: TextIO) -> int:
    if args.json:
        return _setup_json(args, out)
    print(
        "error: the interactive setup wizard (Tkinter) has been removed; "
        "use `scribeforge setup --json` (machine-readable) or the Flutter Desktop client",
        file=sys.stderr,
    )
    return EXIT_FATAL


def _setup_json(args: argparse.Namespace, out: TextIO) -> int:
    """Stream step-level setup events and one machine-readable final report."""
    from scribeforge.runtime.manager import RuntimeEvent, RuntimeInstallError
    from scribeforge.runtime.workflow import RuntimeSetupWorkflow

    runtime_root: Path = (
        args.runtime_root if args.runtime_root is not None else default_runtime_root()
    )
    action = "repair" if args.backend is not None else "install"
    workflow = (
        RuntimeSetupWorkflow(runtime_root)
        if args.step_timeout is None
        else RuntimeSetupWorkflow(runtime_root, timeout_seconds=args.step_timeout)
    )
    result_code = EXIT_OK
    message: str | None = None

    def emit_progress(event: RuntimeEvent) -> None:
        record = {
            "schema_version": 1,
            "type": "progress",
            "backend": event.backend,
            "phase": event.phase,
            "state": event.state,
            "step": event.step,
            "completed_steps": event.completed_steps,
            "total_steps": event.total_steps,
            # Issue #214: cumulative estimated byte counters (not measured
            # transfers) so the UI can render download/install progress.
            "downloaded_bytes": event.downloaded_bytes,
            "installed_bytes": event.installed_bytes,
        }
        print(
            json.dumps(record, ensure_ascii=True, sort_keys=True), file=out, flush=True
        )  # ASCII-safe for frozen cp1252 consoles (#214)

    try:
        if args.backend is None:
            workflow.install(on_event=emit_progress)
        else:
            workflow.repair(args.backend, on_event=emit_progress)
    except ProcessingCancelled as exc:
        result_code = EXIT_CANCELLED
        message = str(exc).strip() or "OCR runtime setup was cancelled."
    except RuntimeInstallError as exc:
        result_code = EXIT_PARTIAL
        message = str(exc).strip() or "OCR runtime setup did not complete."
    except Exception as exc:  # noqa: BLE001 - return a useful final JSON record
        result_code = EXIT_FATAL
        message = str(exc).strip() or exc.__class__.__name__

    try:
        overview = workflow.inspect()
    except Exception as exc:  # noqa: BLE001 - preserve machine-readable failure details
        result_code = max(result_code, EXIT_FATAL)
        inspection_error = f"Could not inspect final runtime state: {exc}"
        message = f"{message}; {inspection_error}" if message else inspection_error
        backend_states: dict[str, dict[str, object]] = {
            name: {"state": "unknown", "failed_step": None}
            for name in ("mineru", "paddleocr", "paddleocr-vl", "surya")
        }
    else:
        backend_states = {}
        optional_backends = getattr(overview, "optional_backends", {}) or {}
        statuses = {
            "mineru": overview.mineru,
            "paddleocr": overview.paddleocr,
            **optional_backends,
        }
        for name, status in statuses.items():
            state = getattr(status, "state", "unknown")
            failed_step = getattr(status, "failed_step", None)
            backend_states[name] = {
                "state": state if isinstance(state, str) else "unknown",
                "failed_step": failed_step if isinstance(failed_step, str) else None,
            }
        target_backends = (
            (args.backend,)
            if args.backend is not None
            else (
                "mineru",
                "paddleocr",
            )
        )
        if message is None and any(
            backend_states[name]["state"] != "ready" for name in target_backends
        ):
            result_code = EXIT_PARTIAL
            message = "One or more requested OCR backends are not ready."

    # Issue #214: make the keep/clean policy explicit after success, failure
    # or cancellation, so users know exactly what remains on disk.
    report = {
        "schema_version": 1,
        "type": "result",
        "action": action,
        "backend": args.backend,
        "runtime_root": str(runtime_root),
        "success": message is None,
        "message": message,
        "backends": backend_states,
        "retention": {
            "kept": [
                "models",
                "cache",
                "tools",
                "ready backend environments",
                "runtime-state.json",
            ],
            "cleaned": [
                "staging environments (.name.staging-*)",
                "previous environments (.name.previous-*)",
            ],
            "policy": (
                "取消或失败后：已完成的后端环境、模型与缓存会保留以便断点续装；"
                "未完成的临时环境目录会被清理。重新运行会复用已有产物，不会重复下载。"
            ),
        },
    }
    print(
        json.dumps(report, ensure_ascii=True, sort_keys=True), file=out, flush=True
    )  # ASCII-safe for frozen cp1252 consoles (#214)
    return result_code


def _runtime_advisor(args: argparse.Namespace, out: TextIO) -> int:
    """Inspect local hardware and recommend GPU/CPU acceleration and concurrency."""
    from scribeforge.runtime.gpu_advisor import probe_local_hardware, recommend_acceleration

    runtime_root: Path = (
        args.runtime_root if args.runtime_root is not None else default_runtime_root()
    )
    snapshot = probe_local_hardware(str(runtime_root))
    advice = recommend_acceleration(snapshot)
    payload = {
        "schema_version": 1,
        "hardware": snapshot.to_dict(),
        "recommendation": advice.to_dict(),
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=True, sort_keys=True), file=out)
    else:
        print(f"Backend mode: {advice.backend_mode} ({advice.tier})", file=out)
        print(f"OS / Arch: {snapshot.os_name} / {snapshot.arch}", file=out)
        gpu_label = snapshot.gpus[0].name if snapshot.gpus else "None detected"
        print(f"GPU: {gpu_label}", file=out)
        print(
            f"Recommended workers: {advice.worker_concurrency} | Batch size: {advice.batch_size}",
            file=out,
        )
        print(f"Summary: {advice.summary_zh}", file=out)
        for warning in advice.warnings_zh:
            print(f"Warning: {warning}", file=out)
        for step in advice.install_hints_zh:
            print(f"Hint: {step}", file=out)
    return EXIT_OK


def _runtime_mirrors(args: argparse.Namespace, out: TextIO) -> int:
    """List, configure, or inspect mirror presets and offline model bundles."""
    from scribeforge.runtime.mirror_config import (
        BUILTIN_MIRROR_PRESETS,
        build_custom_mirror,
        get_mirror_preset,
        inspect_offline_model_bundle,
    )

    runtime_root: Path = (
        args.runtime_root if args.runtime_root is not None else default_runtime_root()
    )

    if args.inspect_bundle is not None:
        report = inspect_offline_model_bundle(args.inspect_bundle)
        payload = {"schema_version": 1, **report.to_dict()}
        if args.json:
            print(json.dumps(payload, ensure_ascii=True, sort_keys=True), file=out)
        else:
            print(f"Bundle: {report.bundle_path}", file=out)
            print(f"Valid: {report.valid}", file=out)
            print(f"Engines: {', '.join(report.detected_engines) or 'none'}", file=out)
        return EXIT_OK if report.valid else EXIT_PARTIAL

    config_file = runtime_root / "mirror-config.json"

    if args.preset is not None:
        preset_key = args.preset
        try:
            if preset_key == "custom":
                preset = build_custom_mirror(
                    pypi_index_url=args.pypi_url or "https://pypi.tuna.tsinghua.edu.cn/simple",
                    hf_endpoint=args.hf_endpoint or "https://hf-mirror.com",
                    modelscope_enabled=bool(args.modelscope_endpoint),
                )
            else:
                preset = get_mirror_preset(preset_key)
        except ValueError as exc:
            print(f"error: invalid mirror configuration: {exc}", file=sys.stderr)
            return EXIT_FATAL
        runtime_root.mkdir(parents=True, exist_ok=True)
        config_file.write_text(
            json.dumps(preset.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        payload = {
            "schema_version": 1,
            "action": "saved",
            "config_path": str(config_file),
            "active": preset.to_dict(),
            "env": preset.environment_overrides(),
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=True, sort_keys=True), file=out)
        else:
            print(f"Saved mirror preset '{preset.preset_id}' to {config_file}", file=out)
        return EXIT_OK

    active = get_mirror_preset("tsinghua")
    if config_file.is_file():
        try:
            saved = json.loads(config_file.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and isinstance(saved.get("preset_id"), str):
                saved_id = saved["preset_id"]
                if saved_id == "custom" and isinstance(saved.get("pypi_index_url"), str):
                    active = build_custom_mirror(
                        pypi_index_url=saved["pypi_index_url"],
                        hf_endpoint=str(saved.get("hf_endpoint") or "https://hf-mirror.com"),
                        modelscope_enabled=bool(saved.get("modelscope_enabled", False)),
                    )
                else:
                    active = get_mirror_preset(saved_id)
        except (OSError, ValueError):
            pass

    payload = {
        "schema_version": 1,
        "active": active.to_dict(),
        "env": active.environment_overrides(),
        "presets": [preset.to_dict() for preset in BUILTIN_MIRROR_PRESETS],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=True, sort_keys=True), file=out)
    else:
        print(f"Active mirror preset: {active.preset_id} ({active.display_name_zh})", file=out)
        print(f"  PyPI: {active.pypi_index_url}", file=out)
        print(f"  HuggingFace: {active.hf_endpoint}", file=out)
    return EXIT_OK


def register_runtime_advisor_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register the `runtime-advisor` and `runtime-mirrors` CLI subcommands."""
    advisor = subparsers.add_parser(
        "runtime-advisor",
        help="Inspect local GPU/CPU/RAM/disk hardware and recommend OCR acceleration settings.",
    )
    advisor.add_argument(
        "--runtime-root",
        type=Path,
        default=None,
        help="Runtime directory used for disk-space estimation.",
    )
    advisor.add_argument(
        "--json",
        action="store_true",
        help="Emit a machine-readable hardware and acceleration recommendation report.",
    )

    mirrors = subparsers.add_parser(
        "runtime-mirrors",
        help="List or configure China/global PyPI & model mirror presets, or inspect an offline bundle.",
    )
    mirrors.add_argument(
        "--runtime-root",
        type=Path,
        default=None,
        help="Runtime directory where mirror-config.json is stored.",
    )
    mirrors.add_argument(
        "--preset",
        choices=("tsinghua", "aliyun", "huawei", "official", "custom"),
        default=None,
        help="Select and persist a mirror preset.",
    )
    mirrors.add_argument("--pypi-url", default=None, help="Custom PyPI simple index URL.")
    mirrors.add_argument("--hf-endpoint", default=None, help="Custom HuggingFace endpoint URL.")
    mirrors.add_argument(
        "--modelscope-endpoint", default=None, help="Custom ModelScope endpoint URL."
    )
    mirrors.add_argument(
        "--inspect-bundle",
        type=Path,
        default=None,
        help="Inspect a local offline OCR model bundle directory without modifying it.",
    )
    mirrors.add_argument(
        "--json",
        action="store_true",
        help="Emit a machine-readable JSON report.",
    )

"""Unified Benchmark 2.0 data models, schema migration, provenance capture, and JSONL history.

All three benchmark execution tiers (Level 1 CI, Level 2 Hardware, Level 3 Quality)
emit the same unified ``BenchmarkV2Report`` structure (current ``SCHEMA_VERSION = 3``)
with explicit backward-compatible migration from ``schema_version = 2`` so historical
reports remain loadable without silently reinterpreting unmeasured fields.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import Any, Literal

SCHEMA_VERSION = 3
SUPPORTED_SCHEMA_VERSIONS: tuple[int, ...] = (2, 3)

BenchmarkLevel = Literal["level1_ci", "level2_hardware", "level3_quality"]
VALID_LEVELS: tuple[BenchmarkLevel, ...] = (
    "level1_ci",
    "level2_hardware",
    "level3_quality",
)

EvaluationMode = Literal[
    "real_predictions",
    "oracle_self_check",
    "simulated_predictions",
    "hardware_telemetry",
]
VALID_EVALUATION_MODES: tuple[EvaluationMode, ...] = (
    "real_predictions",
    "oracle_self_check",
    "simulated_predictions",
    "hardware_telemetry",
)

ResourceReleaseStatus = Literal["verified", "failed", "not_measured"]
VALID_RESOURCE_RELEASE_STATUSES: tuple[ResourceReleaseStatus, ...] = (
    "verified",
    "failed",
    "not_measured",
)


@dataclass(frozen=True)
class HardwareProfile:
    """Captured execution host characteristics for strict comparability gating."""

    os_platform: str
    cpu_model: str
    cpu_cores: int
    ram_total_gb: float | None
    gpu_name: str | None = None
    vram_total_mib: int | None = None
    os_version: str = ""
    gpu_driver_version: str | None = None
    runtime_versions: dict[str, str] = field(default_factory=dict)

    def fingerprint(self) -> str:
        """Deterministic hardware + driver + runtime fingerprint for comparability checks."""

        payload = {
            "os_platform": self.os_platform,
            "os_version": self.os_version,
            "cpu_model": self.cpu_model,
            "cpu_cores": self.cpu_cores,
            "ram_gb_bucket": round(self.ram_total_gb) if self.ram_total_gb is not None else None,
            "gpu_name": self.gpu_name or "cpu-only",
            "vram_total_mib": self.vram_total_mib,
            "gpu_driver_version": self.gpu_driver_version,
            "runtime_versions": dict(sorted(self.runtime_versions.items())),
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        short_hash = hashlib.sha256(canonical).hexdigest()[:12]
        gpu = self.gpu_name or "cpu-only"
        ram = f"{round(self.ram_total_gb)}GB" if self.ram_total_gb is not None else "unknown-ram"
        drv = self.gpu_driver_version or "no-driver"
        return f"{self.os_platform}|{gpu}|drv:{drv}|{ram}|{short_hash}"


@dataclass(frozen=True)
class ProvenanceMetadata:
    """Full run provenance required for reproducible cross-commit comparison."""

    run_id: str
    timestamp_utc: str
    git_commit_sha: str
    software_version: str
    python_version: str
    engine_versions: dict[str, str]
    model_hashes: dict[str, str]
    dataset_id: str
    dataset_sha256: str
    hardware: HardwareProfile
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OCRAccuracyMetrics:
    """Dimension A: OCR recognition accuracy, strictly separated from processing success rate."""

    processing_success_rate: float
    text_recognition_accuracy: float | None
    document_structure_accuracy: float | None
    cer: float | None
    wer: float | None
    char_omission_rate: float | None
    punctuation_error_rate: float | None
    paragraph_completeness: float | None
    reading_order_accuracy: float | None
    sample_count: int
    evaluated_sample_count: int = 0
    missing_sample_count: int = 0
    incomplete_predictions: bool = False
    worst_sample_cer: float | None = None
    prediction_mode: EvaluationMode = "real_predictions"
    is_real_model_accuracy: bool = False
    cer_definition: str = "levenshtein_char_edits / normalized_reference_chars"
    wer_tokenization_policy: str = "cjk_char_and_latin_word_tokens; latin_word_boundaries"
    per_sample: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class StructureMetrics:
    """Dimension B: Document structure understanding evaluated against GT."""

    heading_f1: float | None = None
    chapter_hierarchy_accuracy: float | None = None
    paragraph_segmentation_f1: float | None = None
    header_footer_f1: float | None = None
    footnote_f1: float | None = None
    table_f1: float | None = None
    figure_f1: float | None = None
    cross_page_paragraph_f1: float | None = None
    multicolumn_reading_order_accuracy: float | None = None
    overall_structure_accuracy: float | None = None
    evaluated_categories: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProofingRiskMetrics:
    """Dimension C: Proofing, risk control, and anti-gaming reliability metrics.

    Explicitly separates two False Acceptance Rate denominators:
    - ``false_acceptance_rate_of_auto_accepted`` = wrong_auto_accepted / total_auto_accepted
    - ``false_acceptance_rate_of_all_items`` = wrong_auto_accepted / total_evaluated_pairs
    """

    auto_accept_accuracy: float | None
    high_risk_error_recall: float | None
    false_acceptance_rate: float | None
    human_review_ratio: float | None
    human_review_per_1k_chars: float | None
    proofing_seconds: float | None
    forbid_machine_accept_reliability: float | None
    total_pairs: int
    auto_accepted_pairs: int
    human_review_pairs: int
    forbid_machine_accept_pairs: int
    false_acceptance_rate_of_auto_accepted: float | None = None
    false_acceptance_rate_of_all_items: float | None = None
    wrong_auto_accepted_pairs: int = 0
    risk_gaming_warning: str | None = None


@dataclass(frozen=True)
class EpubQualityMetrics:
    """Dimension D: EPUB 3 export structural, semantic, and repeatability quality."""

    epubcheck_status: str  # passed | failed | unavailable
    epubcheck_errors: int | None
    epubcheck_warnings: int | None
    structure_valid: bool
    auditor_score: float
    toc_chapter_accuracy: float | None
    image_integrity_rate: float | None
    special_char_retention_rate: float | None
    footnote_link_accuracy: float | None
    xhtml_css_valid: bool
    text_consistency_score: float | None
    repeatable_export_identical: bool | None
    content_quality_ok: bool = False
    visual_render_status: str = "not_configured"
    findings: tuple[str, ...] = ()


@dataclass(frozen=True)
class PerformanceResourceMetrics:
    """Dimension E: Latency distribution, dispersion, and verified resource telemetry."""

    run_mode: str  # single | repeated
    repeat_count: int
    cold_start_seconds: float | None
    warm_page_p50_seconds: float | None
    warm_page_p95_seconds: float | None
    warm_page_p99_seconds: float | None
    total_elapsed_seconds: float
    warm_page_stdev_seconds: float | None = None
    warm_page_iqr_seconds: float | None = None
    effective_runs: int = 1
    stage_timings_seconds: dict[str, float] = field(default_factory=dict)
    peak_ram_gb: float | None = None
    peak_vram_mib: int | None = None
    peak_cpu_pct: float | None = None
    peak_gpu_util_pct: int | None = None
    leftover_worker_processes: int | None = None
    resource_release_status: ResourceReleaseStatus = "not_measured"
    vram_release_status: ResourceReleaseStatus = "not_measured"
    resource_release_verified: bool = False
    process_audit: dict[str, Any] = field(default_factory=dict)
    pages_processed: int = 0
    pages_failed: int = 0
    workers: int = 1
    engine_profile: str = "dual"


@dataclass(frozen=True)
class StabilityRecoveryMetrics:
    """Dimension F: Fault tolerance, recovery, and idempotency verification."""

    checks: dict[str, dict[str, Any]]
    passed_count: int
    total_count: int
    pass_rate: float
    data_consistency_verified: bool
    idempotency_verified: bool
    crash_recovery_verified: bool


@dataclass(frozen=True)
class BenchmarkV2Report:
    """Unified Benchmark 2.0 report emitted by all three benchmark tiers (schema v3)."""

    schema_version: int
    level: BenchmarkLevel
    provenance: ProvenanceMetadata
    evaluation_mode: EvaluationMode = "oracle_self_check"
    is_real_model_accuracy: bool = False
    baseline_establishment: bool = False
    ocr_accuracy: OCRAccuracyMetrics | None = None
    structure: StructureMetrics | None = None
    proofing_risk: ProofingRiskMetrics | None = None
    epub_quality: EpubQualityMetrics | None = None
    performance: PerformanceResourceMetrics | None = None
    stability: StabilityRecoveryMetrics | None = None
    errors: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> BenchmarkV2Report:
        migrated = migrate_report_dict(payload)
        level = migrated.get("level")
        if level not in VALID_LEVELS:
            raise ValueError(f"unsupported benchmark level: {level!r}")

        eval_mode = migrated.get("evaluation_mode", "oracle_self_check")
        if eval_mode not in VALID_EVALUATION_MODES:
            raise ValueError(f"unsupported evaluation_mode: {eval_mode!r}")

        prov_raw = migrated["provenance"]
        hw_raw = prov_raw["hardware"]
        hardware = HardwareProfile(
            os_platform=str(hw_raw["os_platform"]),
            cpu_model=str(hw_raw["cpu_model"]),
            cpu_cores=int(hw_raw["cpu_cores"]),
            ram_total_gb=(
                float(hw_raw["ram_total_gb"]) if hw_raw.get("ram_total_gb") is not None else None
            ),
            gpu_name=str(hw_raw["gpu_name"]) if hw_raw.get("gpu_name") is not None else None,
            vram_total_mib=(
                int(hw_raw["vram_total_mib"]) if hw_raw.get("vram_total_mib") is not None else None
            ),
            os_version=str(hw_raw.get("os_version", "")),
            gpu_driver_version=(
                str(hw_raw["gpu_driver_version"])
                if hw_raw.get("gpu_driver_version") is not None
                else None
            ),
            runtime_versions={
                str(k): str(v) for k, v in dict(hw_raw.get("runtime_versions", {})).items()
            },
        )
        provenance = ProvenanceMetadata(
            run_id=str(prov_raw["run_id"]),
            timestamp_utc=str(prov_raw["timestamp_utc"]),
            git_commit_sha=str(prov_raw["git_commit_sha"]),
            software_version=str(prov_raw["software_version"]),
            python_version=str(prov_raw["python_version"]),
            engine_versions=dict(prov_raw.get("engine_versions", {})),
            model_hashes=dict(prov_raw.get("model_hashes", {})),
            dataset_id=str(prov_raw["dataset_id"]),
            dataset_sha256=str(prov_raw["dataset_sha256"]),
            hardware=hardware,
            parameters=dict(prov_raw.get("parameters", {})),
        )

        def _opt_ocr(raw: dict[str, Any] | None) -> OCRAccuracyMetrics | None:
            if raw is None:
                return None
            pmode = raw.get("prediction_mode", eval_mode)
            if pmode not in VALID_EVALUATION_MODES:
                pmode = "oracle_self_check"
            return OCRAccuracyMetrics(
                processing_success_rate=float(raw["processing_success_rate"]),
                text_recognition_accuracy=raw.get("text_recognition_accuracy"),
                document_structure_accuracy=raw.get("document_structure_accuracy"),
                cer=raw.get("cer"),
                wer=raw.get("wer"),
                char_omission_rate=raw.get("char_omission_rate"),
                punctuation_error_rate=raw.get("punctuation_error_rate"),
                paragraph_completeness=raw.get("paragraph_completeness"),
                reading_order_accuracy=raw.get("reading_order_accuracy"),
                sample_count=int(raw["sample_count"]),
                evaluated_sample_count=int(raw.get("evaluated_sample_count", raw["sample_count"])),
                missing_sample_count=int(raw.get("missing_sample_count", 0)),
                incomplete_predictions=bool(raw.get("incomplete_predictions", False)),
                worst_sample_cer=raw.get("worst_sample_cer"),
                prediction_mode=pmode,
                is_real_model_accuracy=bool(raw.get("is_real_model_accuracy", False)),
                cer_definition=str(
                    raw.get("cer_definition", "levenshtein_char_edits / normalized_reference_chars")
                ),
                wer_tokenization_policy=str(
                    raw.get(
                        "wer_tokenization_policy",
                        "cjk_char_and_latin_word_tokens; latin_word_boundaries",
                    )
                ),
                per_sample=tuple(raw.get("per_sample", ())),
            )

        def _opt_struct(raw: dict[str, Any] | None) -> StructureMetrics | None:
            if raw is None:
                return None
            return StructureMetrics(
                heading_f1=raw.get("heading_f1"),
                chapter_hierarchy_accuracy=raw.get("chapter_hierarchy_accuracy"),
                paragraph_segmentation_f1=raw.get("paragraph_segmentation_f1"),
                header_footer_f1=raw.get("header_footer_f1"),
                footnote_f1=raw.get("footnote_f1"),
                table_f1=raw.get("table_f1"),
                figure_f1=raw.get("figure_f1"),
                cross_page_paragraph_f1=raw.get("cross_page_paragraph_f1"),
                multicolumn_reading_order_accuracy=raw.get("multicolumn_reading_order_accuracy"),
                overall_structure_accuracy=raw.get("overall_structure_accuracy"),
                evaluated_categories=tuple(raw.get("evaluated_categories", ())),
            )

        def _opt_proof(raw: dict[str, Any] | None) -> ProofingRiskMetrics | None:
            if raw is None:
                return None
            far_all = raw.get(
                "false_acceptance_rate_of_all_items", raw.get("false_acceptance_rate")
            )
            return ProofingRiskMetrics(
                auto_accept_accuracy=raw.get("auto_accept_accuracy"),
                high_risk_error_recall=raw.get("high_risk_error_recall"),
                false_acceptance_rate=far_all,
                human_review_ratio=raw.get("human_review_ratio"),
                human_review_per_1k_chars=raw.get("human_review_per_1k_chars"),
                proofing_seconds=raw.get("proofing_seconds"),
                forbid_machine_accept_reliability=raw.get("forbid_machine_accept_reliability"),
                total_pairs=int(raw["total_pairs"]),
                auto_accepted_pairs=int(raw["auto_accepted_pairs"]),
                human_review_pairs=int(raw["human_review_pairs"]),
                forbid_machine_accept_pairs=int(raw["forbid_machine_accept_pairs"]),
                false_acceptance_rate_of_auto_accepted=raw.get(
                    "false_acceptance_rate_of_auto_accepted"
                ),
                false_acceptance_rate_of_all_items=far_all,
                wrong_auto_accepted_pairs=int(raw.get("wrong_auto_accepted_pairs", 0)),
                risk_gaming_warning=raw.get("risk_gaming_warning"),
            )

        def _opt_epub(raw: dict[str, Any] | None) -> EpubQualityMetrics | None:
            if raw is None:
                return None
            return EpubQualityMetrics(
                epubcheck_status=str(raw["epubcheck_status"]),
                epubcheck_errors=raw.get("epubcheck_errors"),
                epubcheck_warnings=raw.get("epubcheck_warnings"),
                structure_valid=bool(raw["structure_valid"]),
                auditor_score=float(raw["auditor_score"]),
                toc_chapter_accuracy=raw.get("toc_chapter_accuracy"),
                image_integrity_rate=raw.get("image_integrity_rate"),
                special_char_retention_rate=raw.get("special_char_retention_rate"),
                footnote_link_accuracy=raw.get("footnote_link_accuracy"),
                xhtml_css_valid=bool(raw["xhtml_css_valid"]),
                text_consistency_score=raw.get("text_consistency_score"),
                repeatable_export_identical=raw.get("repeatable_export_identical"),
                content_quality_ok=bool(raw.get("content_quality_ok", False)),
                visual_render_status=str(raw.get("visual_render_status", "not_configured")),
                findings=tuple(raw.get("findings", ())),
            )

        def _opt_perf(raw: dict[str, Any] | None) -> PerformanceResourceMetrics | None:
            if raw is None:
                return None
            rel_status = raw.get("resource_release_status", "not_measured")
            if rel_status not in VALID_RESOURCE_RELEASE_STATUSES:
                rel_status = "not_measured"
            vram_status = raw.get("vram_release_status", "not_measured")
            if vram_status not in VALID_RESOURCE_RELEASE_STATUSES:
                vram_status = "not_measured"
            leftover = raw.get("leftover_worker_processes")
            return PerformanceResourceMetrics(
                run_mode=str(raw["run_mode"]),
                repeat_count=int(raw["repeat_count"]),
                cold_start_seconds=raw.get("cold_start_seconds"),
                warm_page_p50_seconds=raw.get("warm_page_p50_seconds"),
                warm_page_p95_seconds=raw.get("warm_page_p95_seconds"),
                warm_page_p99_seconds=raw.get("warm_page_p99_seconds"),
                total_elapsed_seconds=float(raw["total_elapsed_seconds"]),
                warm_page_stdev_seconds=raw.get("warm_page_stdev_seconds"),
                warm_page_iqr_seconds=raw.get("warm_page_iqr_seconds"),
                effective_runs=int(raw.get("effective_runs", raw["repeat_count"])),
                stage_timings_seconds=dict(raw.get("stage_timings_seconds", {})),
                peak_ram_gb=raw.get("peak_ram_gb"),
                peak_vram_mib=raw.get("peak_vram_mib"),
                peak_cpu_pct=raw.get("peak_cpu_pct"),
                peak_gpu_util_pct=raw.get("peak_gpu_util_pct"),
                leftover_worker_processes=int(leftover) if leftover is not None else None,
                resource_release_status=rel_status,
                vram_release_status=vram_status,
                resource_release_verified=(rel_status == "verified"),
                process_audit=dict(raw.get("process_audit", {})),
                pages_processed=int(raw.get("pages_processed", 0)),
                pages_failed=int(raw.get("pages_failed", 0)),
                workers=int(raw.get("workers", 1)),
                engine_profile=str(raw.get("engine_profile", "dual")),
            )

        def _opt_stab(raw: dict[str, Any] | None) -> StabilityRecoveryMetrics | None:
            if raw is None:
                return None
            return StabilityRecoveryMetrics(
                checks=dict(raw["checks"]),
                passed_count=int(raw["passed_count"]),
                total_count=int(raw["total_count"]),
                pass_rate=float(raw["pass_rate"]),
                data_consistency_verified=bool(raw["data_consistency_verified"]),
                idempotency_verified=bool(raw["idempotency_verified"]),
                crash_recovery_verified=bool(raw["crash_recovery_verified"]),
            )

        return cls(
            schema_version=SCHEMA_VERSION,
            level=level,
            provenance=provenance,
            evaluation_mode=eval_mode,
            is_real_model_accuracy=bool(migrated.get("is_real_model_accuracy", False)),
            baseline_establishment=bool(migrated.get("baseline_establishment", False)),
            ocr_accuracy=_opt_ocr(migrated.get("ocr_accuracy")),
            structure=_opt_struct(migrated.get("structure")),
            proofing_risk=_opt_proof(migrated.get("proofing_risk")),
            epub_quality=_opt_epub(migrated.get("epub_quality")),
            performance=_opt_perf(migrated.get("performance")),
            stability=_opt_stab(migrated.get("stability")),
            errors=tuple(migrated.get("errors", ())),
            notes=tuple(migrated.get("notes", ())),
        )


def migrate_report_dict(payload: dict[str, Any]) -> dict[str, Any]:
    """Migrate a schema_version=2 report dict to schema_version=3 without fabricating evidence."""

    ver = payload.get("schema_version")
    if ver not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            f"expected benchmark v2 schema_version in {SUPPORTED_SCHEMA_VERSIONS}, got {ver!r}"
        )
    if ver == SCHEMA_VERSION:
        return payload

    # Explicit v2 -> v3 migration: never treat unmeasured legacy booleans as live proof
    data = json.loads(json.dumps(payload))
    data["schema_version"] = SCHEMA_VERSION
    level = data.get("level")
    if level == "level1_ci":
        data.setdefault("evaluation_mode", "oracle_self_check")
        data.setdefault("is_real_model_accuracy", False)
    elif level == "level2_hardware":
        data.setdefault("evaluation_mode", "hardware_telemetry")
        data.setdefault("is_real_model_accuracy", False)
    else:
        eng = data.get("provenance", {}).get("engine_versions", {})
        if eng.get("evaluation_mode") == "predictions":
            data.setdefault("evaluation_mode", "real_predictions")
            data.setdefault("is_real_model_accuracy", True)
        else:
            data.setdefault("evaluation_mode", "oracle_self_check")
            data.setdefault("is_real_model_accuracy", False)

    perf = data.get("performance")
    if isinstance(perf, dict):
        # Legacy schema v2 lacked live process/VRAM probe evidence -> mark not_measured
        perf.setdefault("resource_release_status", "not_measured")
        perf.setdefault("vram_release_status", "not_measured")
        perf["leftover_worker_processes"] = None
        perf["resource_release_verified"] = False
        perf.setdefault(
            "process_audit",
            {"measurement_source": "migrated_from_schema_v2_unverified"},
        )
        perf.setdefault("effective_runs", perf.get("repeat_count", 1))

    notes = list(data.get("notes", []))
    notes.append(
        "Migrated from schema_version=2 to schema_version=3: legacy resource_release_verified "
        "downgraded to not_measured because v2 did not capture live process/VRAM probe evidence."
    )
    data["notes"] = notes
    return dict(data)


def save_report_json(report: BenchmarkV2Report, path: Path) -> None:
    """Write a Benchmark 2.0 report as UTF-8 JSON."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.to_json(indent=2) + "\n", encoding="utf-8")


def load_report_json(path: Path) -> BenchmarkV2Report:
    """Load and validate a Benchmark 2.0 report from JSON (supports schema v2 & v3)."""

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError(f"benchmark v2 report must be a JSON object: {path}")
    return BenchmarkV2Report.from_dict(payload)


def append_history_jsonl(report: BenchmarkV2Report, history_path: Path) -> None:
    """Append one compact Benchmark 2.0 report line to a JSONL history log."""

    history_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(report.to_dict(), ensure_ascii=False, separators=(",", ":"))
    with history_path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def load_history_jsonl(history_path: Path) -> list[BenchmarkV2Report]:
    """Load all supported Benchmark 2.0 reports from a JSONL history file."""

    if not history_path.is_file():
        return []
    reports: list[BenchmarkV2Report] = []
    for raw_line in history_path.read_text(encoding="utf-8").splitlines():
        text = raw_line.strip()
        if not text:
            continue
        payload = json.loads(text)
        if isinstance(payload, dict) and payload.get("schema_version") in SUPPORTED_SCHEMA_VERSIONS:
            reports.append(BenchmarkV2Report.from_dict(payload))
    return reports


def detect_git_commit_sha(repo_root: Path | None = None) -> str:
    """Return current HEAD commit SHA or ``unknown`` if outside git."""

    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_root) if repo_root is not None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=True,
        )
        sha = completed.stdout.strip()
        return sha or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def detect_software_version() -> str:
    try:
        return pkg_version("scribeforge")
    except PackageNotFoundError:
        return "0.0.0-dev"


def _detect_runtime_versions() -> dict[str, str]:
    versions: dict[str, str] = {"python": platform.python_version()}
    for pkg in ("pillow", "pypdfium2", "numpy", "torch", "onnxruntime", "paddlepaddle", "mineru"):
        try:
            versions[pkg] = pkg_version(pkg)
        except PackageNotFoundError:
            continue
    return versions


def detect_hardware_profile(*, probe_gpu: bool = True) -> HardwareProfile:
    """Collect host OS, CPU, RAM, GPU driver, and runtime versions."""

    ram_total_gb: float | None = None
    try:
        import psutil  # type: ignore[import-untyped]

        ram_total_gb = round(psutil.virtual_memory().total / (1024**3), 2)
    except Exception:  # noqa: BLE001
        if sys.platform == "win32":
            try:
                import ctypes

                class _MemStatus(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                    ]

                status = _MemStatus()
                status.dwLength = ctypes.sizeof(_MemStatus)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                    ram_total_gb = round(status.ullTotalPhys / (1024**3), 2)
            except Exception:  # noqa: BLE001
                ram_total_gb = None
        elif hasattr(os, "sysconf"):
            try:
                pages = os.sysconf("SC_PHYS_PAGES")
                page_size = os.sysconf("SC_PAGE_SIZE")
                if isinstance(pages, int) and isinstance(page_size, int) and pages > 0:
                    ram_total_gb = round((pages * page_size) / (1024**3), 2)
            except (ValueError, OSError):
                ram_total_gb = None

    gpu_name: str | None = None
    vram_total_mib: int | None = None
    gpu_driver_version: str | None = None
    if probe_gpu:
        try:
            completed = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,driver_version",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=5,
                check=True,
            )
            first_line = completed.stdout.strip().splitlines()[0]
            parts = [part.strip() for part in first_line.split(",")]
            if len(parts) >= 2:
                gpu_name = parts[0]
                vram_total_mib = int(float(parts[1]))
            if len(parts) >= 3 and parts[2]:
                gpu_driver_version = parts[2]
        except Exception:  # noqa: BLE001
            gpu_name = None
            vram_total_mib = None
            gpu_driver_version = None

    return HardwareProfile(
        os_platform=f"{platform.system()}-{platform.machine()}",
        cpu_model=platform.processor() or platform.machine() or "unknown",
        cpu_cores=os.cpu_count() or 1,
        ram_total_gb=ram_total_gb,
        gpu_name=gpu_name,
        vram_total_mib=vram_total_mib,
        os_version=platform.release(),
        gpu_driver_version=gpu_driver_version,
        runtime_versions=_detect_runtime_versions(),
    )


def build_provenance(
    *,
    dataset_id: str,
    dataset_sha256: str,
    engine_versions: dict[str, str] | None = None,
    model_hashes: dict[str, str] | None = None,
    parameters: dict[str, Any] | None = None,
    repo_root: Path | None = None,
    probe_gpu: bool = True,
) -> ProvenanceMetadata:
    return ProvenanceMetadata(
        run_id=uuid.uuid4().hex[:12],
        timestamp_utc=datetime.now(timezone.utc).isoformat(),
        git_commit_sha=detect_git_commit_sha(repo_root),
        software_version=detect_software_version(),
        python_version=platform.python_version(),
        engine_versions=dict(engine_versions or {}),
        model_hashes=dict(model_hashes or {}),
        dataset_id=dataset_id,
        dataset_sha256=dataset_sha256,
        hardware=detect_hardware_profile(probe_gpu=probe_gpu),
        parameters=dict(parameters or {}),
    )

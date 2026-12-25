"""Unified Benchmark 2.0 data models, provenance capture, and JSONL history storage.

All three benchmark execution tiers (Level 1 CI, Level 2 Hardware, Level 3 Quality)
emit the same schema-v2 report structure so commits can be compared safely without
mixing incompatible datasets, models, or hardware environments.
"""

from __future__ import annotations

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

SCHEMA_VERSION = 2

BenchmarkLevel = Literal["level1_ci", "level2_hardware", "level3_quality"]
VALID_LEVELS: tuple[BenchmarkLevel, ...] = (
    "level1_ci",
    "level2_hardware",
    "level3_quality",
)


@dataclass(frozen=True)
class HardwareProfile:
    """Captured execution host characteristics for comparability gating."""

    os_platform: str
    cpu_model: str
    cpu_cores: int
    ram_total_gb: float | None
    gpu_name: str | None = None
    vram_total_mib: int | None = None

    def fingerprint(self) -> str:
        gpu = self.gpu_name or "cpu-only"
        ram = f"{round(self.ram_total_gb)}GB" if self.ram_total_gb is not None else "unknown-ram"
        return f"{self.os_platform}|{gpu}|{ram}"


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
    """Dimension A: OCR recognition accuracy, distinct from processing success rate."""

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
    """Dimension C: Proofing, risk control, and anti-gaming reliability metrics."""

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
    visual_render_status: str = "not_configured"
    findings: tuple[str, ...] = ()


@dataclass(frozen=True)
class PerformanceResourceMetrics:
    """Dimension E: Latency distribution, throughput, and system resource telemetry."""

    run_mode: str  # single | repeated
    repeat_count: int
    cold_start_seconds: float | None
    warm_page_p50_seconds: float | None
    warm_page_p95_seconds: float | None
    warm_page_p99_seconds: float | None
    total_elapsed_seconds: float
    stage_timings_seconds: dict[str, float] = field(default_factory=dict)
    peak_ram_gb: float | None = None
    peak_vram_mib: int | None = None
    peak_cpu_pct: float | None = None
    peak_gpu_util_pct: int | None = None
    leftover_worker_processes: int = 0
    resource_release_verified: bool = False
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
    """Unified schema-v2 report emitted by all three benchmark tiers."""

    schema_version: int
    level: BenchmarkLevel
    provenance: ProvenanceMetadata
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
        if payload.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(
                f"expected benchmark v2 schema_version={SCHEMA_VERSION}, "
                f"got {payload.get('schema_version')!r}"
            )
        level = payload.get("level")
        if level not in VALID_LEVELS:
            raise ValueError(f"unsupported benchmark level: {level!r}")

        prov_raw = payload["provenance"]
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
            return ProofingRiskMetrics(
                auto_accept_accuracy=raw.get("auto_accept_accuracy"),
                high_risk_error_recall=raw.get("high_risk_error_recall"),
                false_acceptance_rate=raw.get("false_acceptance_rate"),
                human_review_ratio=raw.get("human_review_ratio"),
                human_review_per_1k_chars=raw.get("human_review_per_1k_chars"),
                proofing_seconds=raw.get("proofing_seconds"),
                forbid_machine_accept_reliability=raw.get("forbid_machine_accept_reliability"),
                total_pairs=int(raw["total_pairs"]),
                auto_accepted_pairs=int(raw["auto_accepted_pairs"]),
                human_review_pairs=int(raw["human_review_pairs"]),
                forbid_machine_accept_pairs=int(raw["forbid_machine_accept_pairs"]),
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
                visual_render_status=str(raw.get("visual_render_status", "not_configured")),
                findings=tuple(raw.get("findings", ())),
            )

        def _opt_perf(raw: dict[str, Any] | None) -> PerformanceResourceMetrics | None:
            if raw is None:
                return None
            return PerformanceResourceMetrics(
                run_mode=str(raw["run_mode"]),
                repeat_count=int(raw["repeat_count"]),
                cold_start_seconds=raw.get("cold_start_seconds"),
                warm_page_p50_seconds=raw.get("warm_page_p50_seconds"),
                warm_page_p95_seconds=raw.get("warm_page_p95_seconds"),
                warm_page_p99_seconds=raw.get("warm_page_p99_seconds"),
                total_elapsed_seconds=float(raw["total_elapsed_seconds"]),
                stage_timings_seconds=dict(raw.get("stage_timings_seconds", {})),
                peak_ram_gb=raw.get("peak_ram_gb"),
                peak_vram_mib=raw.get("peak_vram_mib"),
                peak_cpu_pct=raw.get("peak_cpu_pct"),
                peak_gpu_util_pct=raw.get("peak_gpu_util_pct"),
                leftover_worker_processes=int(raw.get("leftover_worker_processes", 0)),
                resource_release_verified=bool(raw.get("resource_release_verified", False)),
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
            ocr_accuracy=_opt_ocr(payload.get("ocr_accuracy")),
            structure=_opt_struct(payload.get("structure")),
            proofing_risk=_opt_proof(payload.get("proofing_risk")),
            epub_quality=_opt_epub(payload.get("epub_quality")),
            performance=_opt_perf(payload.get("performance")),
            stability=_opt_stab(payload.get("stability")),
            errors=tuple(payload.get("errors", ())),
            notes=tuple(payload.get("notes", ())),
        )


def save_report_json(report: BenchmarkV2Report, path: Path) -> None:
    """Write a schema-v2 benchmark report as UTF-8 JSON."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.to_json(indent=2) + "\n", encoding="utf-8")


def load_report_json(path: Path) -> BenchmarkV2Report:
    """Load and validate a schema-v2 benchmark report from JSON."""

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError(f"benchmark v2 report must be a JSON object: {path}")
    return BenchmarkV2Report.from_dict(payload)


def append_history_jsonl(report: BenchmarkV2Report, history_path: Path) -> None:
    """Append one compact schema-v2 report line to a JSONL history log."""

    history_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(report.to_dict(), ensure_ascii=False, separators=(",", ":"))
    with history_path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def load_history_jsonl(history_path: Path) -> list[BenchmarkV2Report]:
    """Load all schema-v2 benchmark reports from a JSONL history file."""

    if not history_path.is_file():
        return []
    reports: list[BenchmarkV2Report] = []
    for raw_line in history_path.read_text(encoding="utf-8").splitlines():
        text = raw_line.strip()
        if not text:
            continue
        payload = json.loads(text)
        if isinstance(payload, dict) and payload.get("schema_version") == SCHEMA_VERSION:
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


def detect_hardware_profile(*, probe_gpu: bool = True) -> HardwareProfile:
    """Collect host OS, CPU, RAM, and optional NVIDIA GPU specifications."""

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
    if probe_gpu:
        try:
            completed = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total",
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
        except Exception:  # noqa: BLE001
            gpu_name = None
            vram_total_mib = None

    return HardwareProfile(
        os_platform=f"{platform.system()}-{platform.machine()}",
        cpu_model=platform.processor() or platform.machine() or "unknown",
        cpu_cores=os.cpu_count() or 1,
        ram_total_gb=ram_total_gb,
        gpu_name=gpu_name,
        vram_total_mib=vram_total_mib,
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

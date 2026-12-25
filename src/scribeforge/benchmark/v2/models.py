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
EVALUATOR_VERSION = "2.1.0"
BASELINE_MANIFEST_VERSION = 1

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

ReportStatus = Literal["passed", "failed", "incomplete", "not_measured"]
VALID_REPORT_STATUSES: tuple[ReportStatus, ...] = (
    "passed",
    "failed",
    "incomplete",
    "not_measured",
)

DimensionStatus = Literal["measured", "not_measured", "incomplete", "failed"]
VALID_DIMENSION_STATUSES: tuple[DimensionStatus, ...] = (
    "measured",
    "not_measured",
    "incomplete",
    "failed",
)

ALL_DIMENSION_KEYS: tuple[str, ...] = (
    "ocr_accuracy",
    "structure",
    "proofing_risk",
    "epub_quality",
    "performance",
    "stability",
)

ProofingDataSource = Literal["real_proofing_records", "synthetic_self_check", "missing"]
VALID_PROOFING_DATA_SOURCES: tuple[ProofingDataSource, ...] = (
    "real_proofing_records",
    "synthetic_self_check",
    "missing",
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
    evaluator_version: str = EVALUATOR_VERSION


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
    empty_prediction_count: int = 0
    invalid_prediction_count: int = 0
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
    status: DimensionStatus = "not_measured"
    evaluated_sample_count: int = 0
    missing_sample_count: int = 0
    empty_sample_count: int = 0
    invalid_sample_count: int = 0
    per_sample: tuple[dict[str, Any], ...] = ()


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
    data_source: ProofingDataSource = "missing"
    status: DimensionStatus = "not_measured"
    average_review_duration_seconds: float | None = None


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
class ResourceSnapshot:
    """Single point-in-time RAM, GPU VRAM, and ScribeForge process snapshot."""

    phase: Literal["before", "after", "single"]
    timestamp_utc: str
    system_ram_used_gb: float | None
    system_ram_total_gb: float | None
    probe_method_ram: str
    probe_method_process: str
    probe_method_gpu: str
    gpu_device_id: str | None = None
    gpu_name: str | None = None
    gpu_vram_used_mib: int | None = None
    gpu_vram_total_mib: int | None = None
    scribeforge_vram_mib: int | None = None
    other_processes_vram_mib: int | None = None
    gpu_compute_processes: tuple[dict[str, Any], ...] = ()
    main_processes: tuple[dict[str, Any], ...] = ()
    mineru_worker_processes: tuple[dict[str, Any], ...] = ()
    paddle_worker_processes: tuple[dict[str, Any], ...] = ()
    tracked_worker_pids: tuple[int, ...] = ()
    tracked_workers_alive: tuple[int, ...] = ()
    leftover_worker_processes: int | None = None
    probe_errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ResourceReleaseEvidence:
    """Paired before/after RAM, VRAM, and worker-process release verification chain."""

    before: ResourceSnapshot | None
    after: ResourceSnapshot | None
    same_device_verified: bool
    same_probe_method_verified: bool
    tracked_worker_pids: tuple[int, ...] = ()
    tracked_workers_all_exited: bool | None = None
    ram_delta_gb: float | None = None
    total_vram_delta_mib: int | None = None
    scribeforge_vram_before_mib: int | None = None
    scribeforge_vram_after_mib: int | None = None
    other_processes_vram_before_mib: int | None = None
    other_processes_vram_after_mib: int | None = None
    resource_release_status: ResourceReleaseStatus = "not_measured"
    vram_release_status: ResourceReleaseStatus = "not_measured"
    probe_failure_reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BenchmarkV2Report:
    """Unified Benchmark 2.0 report emitted by all three benchmark tiers (schema v3)."""

    schema_version: int
    level: BenchmarkLevel
    provenance: ProvenanceMetadata
    evaluation_mode: EvaluationMode = "oracle_self_check"
    is_real_model_accuracy: bool = False
    baseline_establishment: bool = False
    report_status: ReportStatus = "passed"
    dimension_statuses: dict[str, DimensionStatus] = field(default_factory=dict)
    dimension_sources: dict[str, str] = field(default_factory=dict)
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
            evaluator_version=str(prov_raw.get("evaluator_version", EVALUATOR_VERSION)),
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
                empty_prediction_count=int(raw.get("empty_prediction_count", 0)),
                invalid_prediction_count=int(raw.get("invalid_prediction_count", 0)),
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
            st_status = raw.get("status", "not_measured")
            if st_status not in VALID_DIMENSION_STATUSES:
                st_status = "not_measured"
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
                status=st_status,
                evaluated_sample_count=int(raw.get("evaluated_sample_count", 0)),
                missing_sample_count=int(raw.get("missing_sample_count", 0)),
                empty_sample_count=int(raw.get("empty_sample_count", 0)),
                invalid_sample_count=int(raw.get("invalid_sample_count", 0)),
                per_sample=tuple(raw.get("per_sample", ())),
            )

        def _opt_proof(raw: dict[str, Any] | None) -> ProofingRiskMetrics | None:
            if raw is None:
                return None
            far_all = raw.get(
                "false_acceptance_rate_of_all_items", raw.get("false_acceptance_rate")
            )
            p_src = raw.get("data_source", "missing")
            if p_src not in VALID_PROOFING_DATA_SOURCES:
                p_src = "missing"
            p_status = raw.get("status", "not_measured")
            if p_status not in VALID_DIMENSION_STATUSES:
                p_status = "not_measured"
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
                data_source=p_src,
                status=p_status,
                average_review_duration_seconds=raw.get("average_review_duration_seconds"),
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

        ocr_obj = _opt_ocr(migrated.get("ocr_accuracy"))
        struct_obj = _opt_struct(migrated.get("structure"))
        proof_obj = _opt_proof(migrated.get("proofing_risk"))
        epub_obj = _opt_epub(migrated.get("epub_quality"))
        perf_obj = _opt_perf(migrated.get("performance"))
        stab_obj = _opt_stab(migrated.get("stability"))
        err_tuple = tuple(migrated.get("errors", ()))

        raw_dim_statuses = migrated.get("dimension_statuses")
        dim_statuses: dict[str, DimensionStatus] = {}
        if isinstance(raw_dim_statuses, dict) and raw_dim_statuses:
            for k, v in raw_dim_statuses.items():
                if v in VALID_DIMENSION_STATUSES:
                    dim_statuses[str(k)] = v
        else:
            for key in ALL_DIMENSION_KEYS:
                dim_statuses[key] = "not_measured"
            if ocr_obj is not None and ocr_obj.is_real_model_accuracy:
                dim_statuses["ocr_accuracy"] = (
                    "incomplete" if ocr_obj.incomplete_predictions else "measured"
                )
            if struct_obj is not None and struct_obj.status in VALID_DIMENSION_STATUSES:
                dim_statuses["structure"] = struct_obj.status
            if proof_obj is not None and proof_obj.data_source == "real_proofing_records":
                dim_statuses["proofing_risk"] = "measured"
            if epub_obj is not None:
                dim_statuses["epub_quality"] = (
                    "failed" if epub_obj.epubcheck_status == "failed" else "measured"
                )
            if perf_obj is not None and level == "level2_hardware":
                dim_statuses["performance"] = "measured"
            if stab_obj is not None:
                dim_statuses["stability"] = "measured" if stab_obj.pass_rate >= 1.0 else "failed"

        raw_dim_sources = migrated.get("dimension_sources")
        dim_sources = (
            {str(k): str(v) for k, v in raw_dim_sources.items()}
            if isinstance(raw_dim_sources, dict)
            else {}
        )

        raw_rstatus = migrated.get("report_status")
        if raw_rstatus in VALID_REPORT_STATUSES:
            report_status: ReportStatus = raw_rstatus
        elif err_tuple or any(s == "failed" for s in dim_statuses.values()):
            report_status = "failed"
        elif any(s == "incomplete" for s in dim_statuses.values()) or (
            ocr_obj is not None and ocr_obj.incomplete_predictions
        ):
            report_status = "incomplete"
        elif all(s == "not_measured" for s in dim_statuses.values()):
            report_status = "not_measured"
        else:
            report_status = "passed"

        return cls(
            schema_version=SCHEMA_VERSION,
            level=level,
            provenance=provenance,
            evaluation_mode=eval_mode,
            is_real_model_accuracy=bool(migrated.get("is_real_model_accuracy", False)),
            baseline_establishment=bool(migrated.get("baseline_establishment", False)),
            report_status=report_status,
            dimension_statuses=dim_statuses,
            dimension_sources=dim_sources,
            ocr_accuracy=ocr_obj,
            structure=struct_obj,
            proofing_risk=proof_obj,
            epub_quality=epub_obj,
            performance=perf_obj,
            stability=stab_obj,
            errors=err_tuple,
            notes=tuple(migrated.get("notes", ())),
        )


@dataclass(frozen=True)
class BenchmarkBaselineManifest:
    """Versioned JSON manifest wrapping a verified main-branch Benchmark 2.0 baseline."""

    manifest_version: int
    benchmark_schema_version: int
    dataset_id: str
    dataset_fingerprint: str
    evaluator_version: str
    git_commit_sha: str
    branch: str
    evaluation_mode: EvaluationMode
    is_real_model_accuracy: bool
    hardware: HardwareProfile
    created_at_utc: str
    report: BenchmarkV2Report

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_version": self.manifest_version,
            "benchmark_schema_version": self.benchmark_schema_version,
            "dataset_id": self.dataset_id,
            "dataset_fingerprint": self.dataset_fingerprint,
            "evaluator_version": self.evaluator_version,
            "git_commit_sha": self.git_commit_sha,
            "branch": self.branch,
            "evaluation_mode": self.evaluation_mode,
            "is_real_model_accuracy": self.is_real_model_accuracy,
            "hardware": asdict(self.hardware),
            "created_at_utc": self.created_at_utc,
            "report": self.report.to_dict(),
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> BenchmarkBaselineManifest:
        if not isinstance(payload, dict):
            raise TypeError("baseline manifest payload must be a JSON object")

        required_fields = (
            "manifest_version",
            "benchmark_schema_version",
            "dataset_id",
            "dataset_fingerprint",
            "evaluator_version",
            "git_commit_sha",
            "branch",
            "evaluation_mode",
            "is_real_model_accuracy",
            "hardware",
            "created_at_utc",
            "report",
        )
        missing = [k for k in required_fields if k not in payload]
        if missing:
            raise ValueError(f"baseline manifest missing required field(s): {', '.join(missing)}")

        def _require_strict_int(key: str) -> int:
            val = payload[key]
            if type(val) is not int:
                raise TypeError(
                    f"baseline manifest field {key!r} must be an int, got {type(val).__name__}"
                )
            return val

        def _require_non_empty_str(key: str) -> str:
            val = payload[key]
            if not isinstance(val, str) or not val.strip():
                raise TypeError(
                    f"baseline manifest field {key!r} must be a non-empty string, "
                    f"got {type(val).__name__}"
                )
            return val

        manifest_version = _require_strict_int("manifest_version")
        if manifest_version != BASELINE_MANIFEST_VERSION:
            raise ValueError(f"unsupported baseline manifest_version: {manifest_version!r}")

        benchmark_schema_version = _require_strict_int("benchmark_schema_version")
        dataset_id = _require_non_empty_str("dataset_id")
        dataset_fingerprint = _require_non_empty_str("dataset_fingerprint")
        evaluator_version = _require_non_empty_str("evaluator_version")
        git_commit_sha = _require_non_empty_str("git_commit_sha")
        branch = _require_non_empty_str("branch")
        created_at_utc = _require_non_empty_str("created_at_utc")

        eval_mode = _require_non_empty_str("evaluation_mode")
        if eval_mode not in VALID_EVALUATION_MODES:
            raise ValueError(f"unsupported baseline evaluation_mode: {eval_mode!r}")

        is_real_model_accuracy = payload["is_real_model_accuracy"]
        if not isinstance(is_real_model_accuracy, bool):
            raise TypeError(
                "baseline manifest field 'is_real_model_accuracy' must be a bool, "
                f"got {type(is_real_model_accuracy).__name__}"
            )

        hw_raw = payload["hardware"]
        if not isinstance(hw_raw, dict):
            raise TypeError(
                "baseline manifest field 'hardware' must be a JSON object, "
                f"got {type(hw_raw).__name__}"
            )
        if not isinstance(hw_raw.get("os_platform"), str) or not hw_raw["os_platform"].strip():
            raise TypeError("baseline manifest hardware.os_platform must be a non-empty string")
        if not isinstance(hw_raw.get("cpu_model"), str) or not hw_raw["cpu_model"].strip():
            raise TypeError("baseline manifest hardware.cpu_model must be a non-empty string")
        if type(hw_raw.get("cpu_cores")) is not int or hw_raw["cpu_cores"] <= 0:
            raise TypeError("baseline manifest hardware.cpu_cores must be a positive int")
        ram_val = hw_raw.get("ram_total_gb")
        if ram_val is not None and (
            isinstance(ram_val, bool) or not isinstance(ram_val, (int, float))
        ):
            raise TypeError("baseline manifest hardware.ram_total_gb must be a number or null")
        vram_val = hw_raw.get("vram_total_mib")
        if vram_val is not None and type(vram_val) is not int:
            raise TypeError("baseline manifest hardware.vram_total_mib must be an int or null")
        rt_raw = hw_raw.get("runtime_versions", {})
        if not isinstance(rt_raw, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in rt_raw.items()
        ):
            raise TypeError(
                "baseline manifest hardware.runtime_versions must be a string-to-string object"
            )
        hardware = HardwareProfile(
            os_platform=hw_raw["os_platform"],
            cpu_model=hw_raw["cpu_model"],
            cpu_cores=hw_raw["cpu_cores"],
            ram_total_gb=float(ram_val) if ram_val is not None else None,
            gpu_name=hw_raw.get("gpu_name") if isinstance(hw_raw.get("gpu_name"), str) else None,
            vram_total_mib=vram_val,
            os_version=(
                hw_raw.get("os_version", "")
                if isinstance(hw_raw.get("os_version", ""), str)
                else ""
            ),
            gpu_driver_version=(
                hw_raw.get("gpu_driver_version")
                if isinstance(hw_raw.get("gpu_driver_version"), str)
                else None
            ),
            runtime_versions=dict(rt_raw),
        )

        report_raw = payload["report"]
        if not isinstance(report_raw, dict):
            raise TypeError("baseline manifest field 'report' must be a JSON object")
        report = BenchmarkV2Report.from_dict(report_raw)

        return cls(
            manifest_version=manifest_version,
            benchmark_schema_version=benchmark_schema_version,
            dataset_id=dataset_id,
            dataset_fingerprint=dataset_fingerprint,
            evaluator_version=evaluator_version,
            git_commit_sha=git_commit_sha,
            branch=branch,
            evaluation_mode=eval_mode,
            is_real_model_accuracy=is_real_model_accuracy,
            hardware=hardware,
            created_at_utc=created_at_utc,
            report=report,
        )


def build_baseline_manifest(
    report: BenchmarkV2Report,
    *,
    branch: str = "main",
) -> BenchmarkBaselineManifest:
    """Wrap a verified BenchmarkV2Report in a versioned baseline manifest."""

    return BenchmarkBaselineManifest(
        manifest_version=BASELINE_MANIFEST_VERSION,
        benchmark_schema_version=report.schema_version,
        dataset_id=report.provenance.dataset_id,
        dataset_fingerprint=report.provenance.dataset_sha256,
        evaluator_version=report.provenance.evaluator_version,
        git_commit_sha=report.provenance.git_commit_sha,
        branch=branch,
        evaluation_mode=report.evaluation_mode,
        is_real_model_accuracy=report.is_real_model_accuracy,
        hardware=report.provenance.hardware,
        created_at_utc=datetime.now(timezone.utc).isoformat(),
        report=report,
    )


def save_baseline_manifest(manifest: BenchmarkBaselineManifest, path: Path) -> None:
    """Write a versioned Benchmark 2.0 baseline manifest as UTF-8 JSON."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest.to_json(indent=2) + "\n", encoding="utf-8")


def load_baseline_manifest(path: Path) -> BenchmarkBaselineManifest:
    """Load a BenchmarkBaselineManifest from JSON."""

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError(f"baseline manifest must be a JSON object: {path}")
    return BenchmarkBaselineManifest.from_dict(payload)


def load_report_or_baseline_json(path: Path) -> BenchmarkV2Report:
    """Load either a versioned BenchmarkBaselineManifest or a raw BenchmarkV2Report JSON."""

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError(f"benchmark v2 JSON must be an object: {path}")
    if "manifest_version" in payload and "report" in payload:
        manifest = BenchmarkBaselineManifest.from_dict(payload)
        rep = manifest.report
        if (
            manifest.benchmark_schema_version != rep.schema_version
            or manifest.dataset_id != rep.provenance.dataset_id
            or manifest.dataset_fingerprint != rep.provenance.dataset_sha256
            or manifest.evaluator_version != rep.provenance.evaluator_version
            or manifest.git_commit_sha != rep.provenance.git_commit_sha
            or manifest.evaluation_mode != rep.evaluation_mode
            or manifest.is_real_model_accuracy != rep.is_real_model_accuracy
        ):
            raise ValueError("baseline manifest metadata disagrees with embedded report provenance")
        return rep
    return BenchmarkV2Report.from_dict(payload)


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
    evaluator_version: str = EVALUATOR_VERSION,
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
        evaluator_version=evaluator_version,
    )

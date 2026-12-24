"""Stateful 12-stage commercial digitization workflow & SQLite project bridge."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from scribeforge.adapters.dewarp import DewarpConfig, dewarp_page_image
from scribeforge.adapters.restoration import (
    RestorationPreset,
    assess_scan_quality,
    preset_restoration_config,
    restore_old_scan,
)
from scribeforge.adapters.spread_splitter import split_spread_image
from scribeforge.domain.book_preflight import PreflightGateStatus
from scribeforge.domain.book_release_bundle_builder import (
    ArtifactFormat,
    BookReleaseMetadata,
    ReleaseQASignoff,
    ReleaseVerificationReport,
    build_verified_release_bundle_from_disk,
)
from scribeforge.domain.coordinate_transform import (
    CoordinateTransform,
    CoordinateTransformChain,
)
from scribeforge.domain.export_distribution_profiles import (
    ExportPackageSnapshot,
    evaluate_distribution_readiness,
)
from scribeforge.domain.layout_reading_order import LayoutBlock
from scribeforge.domain.ocr import BoundingBox, OCRLine, PageOCRResult
from scribeforge.domain.ocr_engine_fusion_arbitrator import (
    EngineCandidate,
    arbitrate_page,
)
from scribeforge.domain.publishing_themes import build_theme_stylesheet

if TYPE_CHECKING:
    from scribeforge.pipeline.commercial_book_pipeline import (
        CommercialBookPipelineResult,
    )
from scribeforge.storage.sqlite import SQLiteStore

OcrCallable = Callable[[Path, int], list[dict[str, Any]]]


class PipelineStageName(str, Enum):
    """Canonical 12 stages of the commercial book digitization pipeline."""

    SCAN_INGEST = "01_scan_ingest"
    QUALITY_AUDIT = "02_quality_audit"
    SPREAD_SPLIT = "03_spread_split"
    RESTORATION_DEWARP = "04_restoration_dewarp"
    OCR_RECOGNITION = "05_ocr_recognition"
    OCR_ARBITRATION = "06_ocr_arbitration"
    READING_ORDER = "07_reading_order"
    NOISE_QUARANTINE = "08_noise_quarantine"
    STRUCTURE_RECOVERY = "09_structure_recovery"
    PROOFING_GLOSSARY = "10_proofing_glossary"
    PREFLIGHT_GATE = "11_preflight_gate"
    EXPORT_RELEASE_BUNDLE = "12_export_release_bundle"


class StageStatus(str, Enum):
    """Execution status for an individual pipeline stage."""

    PENDING = "pending"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    MISSING_DEPENDENCY = "missing_dependency"
    BLOCKED = "blocked"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class StageExecutionRecord:
    """Structured audit log entry for one pipeline stage."""

    stage: PipelineStageName
    status: StageStatus
    started_at: str
    finished_at: str
    duration_ms: float
    input_count: int = 0
    output_count: int = 0
    artifacts: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage.value,
            "status": self.status.value,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": round(self.duration_ms, 2),
            "input_count": self.input_count,
            "output_count": self.output_count,
            "artifacts": list(self.artifacts),
            "warnings": list(self.warnings),
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class PageProcessingRecord:
    """Per-page lineage linking raw scans, processed images, transforms, and OCR."""

    page_index: int
    raw_image_path: str
    raw_sha256: str
    processed_image_path: str
    processed_sha256: str
    split_from_spread: bool
    split_side: str
    needs_manual_review: bool
    review_reasons: tuple[str, ...]
    coordinate_chain: CoordinateTransformChain
    quality_before: float
    quality_after: float
    dewarp_applied: bool
    dewarp_fallback_reason: str
    ocr_status: str
    ocr_block_count: int
    ocr_source: str = ""
    ocr_provenance: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "raw_image_path": self.raw_image_path,
            "raw_sha256": self.raw_sha256,
            "processed_image_path": self.processed_image_path,
            "processed_sha256": self.processed_sha256,
            "split_from_spread": self.split_from_spread,
            "split_side": self.split_side,
            "needs_manual_review": self.needs_manual_review,
            "review_reasons": list(self.review_reasons),
            "coordinate_chain": self.coordinate_chain.to_list(),
            "quality_before": round(self.quality_before, 2),
            "quality_after": round(self.quality_after, 2),
            "dewarp_applied": self.dewarp_applied,
            "dewarp_fallback_reason": self.dewarp_fallback_reason,
            "ocr_status": self.ocr_status,
            "ocr_block_count": self.ocr_block_count,
            "ocr_source": self.ocr_source,
            "ocr_provenance": self.ocr_provenance or {},
        }


@dataclass(frozen=True, slots=True)
class StagedWorkflowConfig:
    """Configuration for the 12-stage stateful commercial book workflow."""

    work_dir: Path
    book_title: str
    author: str = ""
    publisher: str = ""
    isbn13: str = ""
    language: str = "zh-Hans"
    publication_date: str = ""
    store_path: Path | None = None
    project_id: int | None = None
    restoration_preset: RestorationPreset = RestorationPreset.AGED_YELLOWED
    theme_id: str = "modern-cjk-literary"
    resume: bool = False
    only_pages: tuple[int, ...] = ()
    ocr_engine: OcrCallable | None = None
    secondary_ocr_engine: OcrCallable | None = None
    allow_store_ocr_fallback: bool = False
    qa_signoff: ReleaseQASignoff | None = None
    require_isbn13: bool = False
    export_formats: tuple[str, ...] = ("epub", "markdown")


@dataclass(frozen=True, slots=True)
class StagedCommercialWorkflowResult:
    """Complete output of the 12-stage commercial digitization workflow."""

    project_id: int | None
    work_dir: Path
    manifest_path: Path
    overall_status: str
    stage_records: tuple[StageExecutionRecord, ...]
    page_records: tuple[PageProcessingRecord, ...]
    pipeline_result: CommercialBookPipelineResult | None = None
    release_manifest_path: Path | None = None
    release_verification: ReleaseVerificationReport | None = None
    missing_dependencies: tuple[str, ...] = ()
    arbitration_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "work_dir": str(self.work_dir),
            "manifest_path": str(self.manifest_path),
            "overall_status": self.overall_status,
            "stage_records": [r.to_dict() for r in self.stage_records],
            "page_records": [p.to_dict() for p in self.page_records],
            "pipeline_summary": (
                self.pipeline_result.to_executive_summary()
                if self.pipeline_result is not None
                else None
            ),
            "release_manifest_path": (
                str(self.release_manifest_path) if self.release_manifest_path is not None else None
            ),
            "release_verification": (
                self.release_verification.to_dict()
                if self.release_verification is not None
                else None
            ),
            "missing_dependencies": list(self.missing_dependencies),
            "arbitration_summary": self.arbitration_summary,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _collect_scan_paths(scan_inputs: Sequence[Path]) -> list[Path]:
    image_exts = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
    resolved: list[Path] = []
    for item in scan_inputs:
        if item.is_dir():
            for child in sorted(item.iterdir()):
                if child.is_file() and child.suffix.lower() in image_exts:
                    resolved.append(child)
        elif item.is_file():
            resolved.append(item)
    return resolved


def _load_latest_ocr_from_store(
    store: SQLiteStore,
    store_path: Path,
    project_id: int,
    page_index: int,
) -> list[dict[str, Any]]:
    """Read the latest persisted OCR run for a page from SQLiteStore."""

    _ = store
    conn = sqlite3.connect(str(store_path))
    try:
        row = conn.execute(
            "SELECT e.id FROM engine_runs e "
            "JOIN pages p ON e.page_id = p.id "
            "WHERE p.project_id = ? AND p.page_index = ? "
            "ORDER BY e.id DESC LIMIT 1",
            (project_id, page_index),
        ).fetchone()
        if row is None:
            return []
        run_id = int(row[0])
        line_rows = conn.execute(
            "SELECT text, x, y, width, height, confidence FROM ocr_lines "
            "WHERE run_id = ? ORDER BY line_index ASC",
            (run_id,),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()

    blocks: list[dict[str, Any]] = []
    for text, x, y, w, h, conf in line_rows:
        fx, fy, fw, fh = float(x), float(y), float(w), float(h)
        blocks.append(
            {
                "text": str(text),
                "bbox": [fx, fy, fx + fw, fy + fh],
                "confidence": float(conf if conf is not None else 0.9),
            }
        )
    return blocks


def _load_latest_ocr_with_provenance(
    store_path: Path,
    project_id: int,
    page_index: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Read latest persisted OCR run plus explicit provenance metadata from SQLite."""
    conn = sqlite3.connect(str(store_path))
    try:
        row = conn.execute(
            "SELECT e.id, e.engine, e.engine_version, e.created_at FROM engine_runs e "
            "JOIN pages p ON e.page_id = p.id "
            "WHERE p.project_id = ? AND p.page_index = ? "
            "ORDER BY e.id DESC LIMIT 1",
            (project_id, page_index),
        ).fetchone()
        if row is None:
            return [], {}
        run_id, engine, engine_version, created_at = row
        line_rows = conn.execute(
            "SELECT text, x, y, width, height, confidence FROM ocr_lines "
            "WHERE run_id = ? ORDER BY line_index ASC",
            (int(run_id),),
        ).fetchall()
    except sqlite3.OperationalError:
        return [], {}
    finally:
        conn.close()

    blocks: list[dict[str, Any]] = []
    for text, x, y, w, h, conf in line_rows:
        fx, fy, fw, fh = float(x), float(y), float(w), float(h)
        blocks.append(
            {
                "text": str(text),
                "bbox": [fx, fy, fx + fw, fy + fh],
                "confidence": float(conf if conf is not None else 0.9),
            }
        )
    provenance = {
        "source": "historical_sqlite_fallback",
        "historical_run_id": int(run_id),
        "historical_engine": str(engine),
        "historical_engine_version": str(engine_version or ""),
        "historical_created_at": str(created_at or ""),
    }
    return blocks, provenance


def _load_latest_decisions_for_page(
    store_path: Path,
    project_id: int,
    page_index: int,
) -> dict[int, str]:
    """Return mapping of pair_index -> latest selected_text persisted in SQLite."""

    conn = sqlite3.connect(str(store_path))
    try:
        rows = conn.execute(
            "SELECT d.pair_index, d.selected_text FROM decisions d "
            "JOIN pages p ON d.page_id = p.id "
            "WHERE p.project_id = ? AND p.page_index = ? "
            "ORDER BY d.id ASC",
            (project_id, page_index),
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()
    return {int(pair_idx): str(text) for pair_idx, text in rows}


def _write_minimal_epub(
    epub_path: Path,
    *,
    title: str,
    author: str,
    language: str,
    theme_id: str,
    body_paragraphs: Sequence[str],
) -> None:
    """Write a clean, valid EPUB 3 package applying the selected publishing theme CSS."""

    css_text = build_theme_stylesheet(theme_id)
    esc_title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    esc_author = (
        (author or "Unknown").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    p_lines = [
        f"    <p>{p.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')}</p>"
        for p in body_paragraphs
        if p.strip()
    ]
    p_html = "\n".join(p_lines) if p_lines else "    <p></p>"
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    uid = hashlib.sha256(title.encode("utf-8")).hexdigest()[:12]

    container_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )
    content_opf = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="pub-id">urn:uuid:scribeforge-{uid}</dc:identifier>\n'
        f"    <dc:title>{esc_title}</dc:title>\n"
        f"    <dc:creator>{esc_author}</dc:creator>\n"
        f"    <dc:language>{language}</dc:language>\n"
        f'    <meta property="dcterms:modified">{modified}</meta>\n'
        "  </metadata>\n"
        "  <manifest>\n"
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>\n'
        '    <item id="ch1" href="chapter_1.xhtml" media-type="application/xhtml+xml"/>\n'
        '    <item id="css" href="theme.css" media-type="text/css"/>\n'
        "  </manifest>\n"
        '  <spine><itemref idref="ch1"/></spine>\n'
        "</package>\n"
    )
    nav_xhtml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">\n'
        f"<head><title>{esc_title}</title></head>\n"
        '<body><nav epub:type="toc"><ol><li><a href="chapter_1.xhtml">Content</a></li></ol></nav></body>\n'
        "</html>\n"
    )
    chapter_xhtml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml">\n'
        f'<head><title>{esc_title}</title><link rel="stylesheet" type="text/css" href="theme.css"/></head>\n'
        f"<body>\n  <h1>{esc_title}</h1>\n{p_html}\n</body>\n"
        "</html>\n"
    )
    epub_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(epub_path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", content_opf, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav_xhtml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/chapter_1.xhtml", chapter_xhtml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/theme.css", css_text, compress_type=zipfile.ZIP_DEFLATED)


def run_staged_commercial_workflow(
    scan_inputs: Sequence[Path],
    config: StagedWorkflowConfig,
) -> StagedCommercialWorkflowResult:
    """Execute the full 12-stage commercial digitization pipeline with checkpoints."""

    work_dir = config.work_dir
    stages_dir = work_dir / "stages"
    stages_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = work_dir / "stage_manifest.json"

    stage_records: list[StageExecutionRecord] = []
    store: SQLiteStore | None = (
        SQLiteStore(config.store_path) if config.store_path is not None else None
    )
    if store is not None:
        store.initialize()
    project_id: int | None = config.project_id

    def _save_manifest(overall: str, page_recs: Sequence[PageProcessingRecord]) -> None:
        payload = {
            "project_id": project_id,
            "book_title": config.book_title,
            "overall_status": overall,
            "updated_at": _now_iso(),
            "stages": [r.to_dict() for r in stage_records],
            "pages": [p.to_dict() for p in page_recs],
        }
        manifest_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # Stage 1: Scan Ingest
    t0 = time.perf_counter()
    s1_start = _now_iso()
    raw_paths = _collect_scan_paths(scan_inputs)
    if not raw_paths:
        stage_records.append(
            StageExecutionRecord(
                stage=PipelineStageName.SCAN_INGEST,
                status=StageStatus.FAILED,
                started_at=s1_start,
                finished_at=_now_iso(),
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                error="No readable scan image files provided",
            )
        )
        _save_manifest("failed", ())
        return StagedCommercialWorkflowResult(
            project_id=project_id,
            work_dir=work_dir,
            manifest_path=manifest_path,
            overall_status="failed",
            stage_records=tuple(stage_records),
            page_records=(),
        )

    raw_hashes = {p: _sha256_file(p) for p in raw_paths}
    if store is not None and project_id is None:
        combined_sha = hashlib.sha256(
            "".join(raw_hashes[p] for p in raw_paths).encode("utf-8")
        ).hexdigest()
        project_id = store.create_project(
            title=config.book_title,
            source_uri=str(raw_paths[0].parent),
            source_sha256=combined_sha,
        )

    stage_records.append(
        StageExecutionRecord(
            stage=PipelineStageName.SCAN_INGEST,
            status=StageStatus.COMPLETED,
            started_at=s1_start,
            finished_at=_now_iso(),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            input_count=len(raw_paths),
            output_count=len(raw_paths),
            artifacts=tuple(str(p) for p in raw_paths),
        )
    )

    # Stage 2: Scan Quality Audit
    t0 = time.perf_counter()
    s2_start = _now_iso()
    audit_reports: dict[str, float] = {}
    audit_path = stages_dir / "02_quality_audit.json"
    audit_details: list[dict[str, Any]] = []
    for raw_p in raw_paths:
        with Image.open(raw_p) as img:
            q = assess_scan_quality(img.convert("RGB"))
            audit_reports[str(raw_p)] = float(q.overall_score)
            audit_details.append({"path": str(raw_p), "overall_score": round(q.overall_score, 2)})
    audit_path.write_text(json.dumps(audit_details, ensure_ascii=False, indent=2), encoding="utf-8")
    stage_records.append(
        StageExecutionRecord(
            stage=PipelineStageName.QUALITY_AUDIT,
            status=StageStatus.COMPLETED,
            started_at=s2_start,
            finished_at=_now_iso(),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            input_count=len(raw_paths),
            output_count=len(audit_details),
            artifacts=(str(audit_path),),
        )
    )

    # Stage 3: Spread Detection & Safe Non-Destructive Split
    t0 = time.perf_counter()
    s3_start = _now_iso()
    split_dir = stages_dir / "03_split"
    split_dir.mkdir(parents=True, exist_ok=True)
    split_entries: list[dict[str, Any]] = []
    page_counter = 0
    for raw_p in raw_paths:
        with Image.open(raw_p) as img:
            rgb = img.convert("RGB")
            split_res = split_spread_image(rgb)
            was_split = len(split_res.pages) > 1
            for side_idx, page_img in enumerate(split_res.pages):
                page_counter += 1
                side_label = ("left" if side_idx == 0 else "right") if was_split else "single"
                out_p = split_dir / f"page_{page_counter:04d}_{side_label}.png"
                if not (
                    config.resume
                    and out_p.exists()
                    and config.only_pages
                    and page_counter not in config.only_pages
                ):
                    page_img.save(out_p)
                page_chain = CoordinateTransformChain()
                if side_idx < len(split_res.coordinate_transforms):
                    page_chain = page_chain.append(split_res.coordinate_transforms[side_idx])
                split_entries.append(
                    {
                        "page_index": page_counter,
                        "raw_path": raw_p,
                        "raw_sha": raw_hashes[raw_p],
                        "split_path": out_p,
                        "split_from_spread": was_split,
                        "split_side": side_label,
                        "needs_manual_review": split_res.needs_manual_review,
                        "review_reasons": split_res.review_reasons,
                        "chain": page_chain,
                        "quality_before": audit_reports.get(str(raw_p), 0.0),
                    }
                )
                if store is not None and project_id is not None:
                    existing_pages = {p.page_index for p in store.list_pages(project_id)}
                    if page_counter not in existing_pages:
                        store.add_page(
                            project_id,
                            page_counter,
                            str(raw_p),
                            page_img.width,
                            page_img.height,
                        )

    stage_records.append(
        StageExecutionRecord(
            stage=PipelineStageName.SPREAD_SPLIT,
            status=StageStatus.COMPLETED,
            started_at=s3_start,
            finished_at=_now_iso(),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            input_count=len(raw_paths),
            output_count=len(split_entries),
            artifacts=tuple(str(e["split_path"]) for e in split_entries),
        )
    )

    # Stage 4: Restoration, Bleed-Through Suppression, Crop & Dewarp
    t0 = time.perf_counter()
    s4_start = _now_iso()
    restored_dir = stages_dir / "04_restored"
    restored_dir.mkdir(parents=True, exist_ok=True)
    rest_cfg = preset_restoration_config(config.restoration_preset)
    dewarp_cfg = DewarpConfig()
    restored_entries: list[dict[str, Any]] = []
    for entry in split_entries:
        p_idx = int(entry["page_index"])
        out_p = restored_dir / f"page_{p_idx:04d}_restored.png"
        meta_p = restored_dir / f"page_{p_idx:04d}_restored.meta.json"
        split_sha = _sha256_file(entry["split_path"])
        rest_cfg_fp = f"v2:{config.restoration_preset.value}"
        cur_chain: CoordinateTransformChain = entry["chain"]
        cached_meta: dict[str, Any] = {}
        if meta_p.exists():
            try:
                cached_meta = json.loads(meta_p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                cached_meta = {}
        reuse_cached = (
            config.resume
            and out_p.exists()
            and cached_meta.get("input_sha256") == split_sha
            and cached_meta.get("config_fingerprint") == rest_cfg_fp
            and (not config.only_pages or p_idx not in config.only_pages)
        )
        if reuse_cached:
            with Image.open(out_p) as cached_img:
                q_after = float(assess_scan_quality(cached_img.convert("RGB")).overall_score)
                out_w, out_h = cached_img.size
            dewarp_applied = bool(cached_meta.get("dewarp_applied", False))
            dewarp_fallback = "resumed_cached"
        else:
            with Image.open(entry["split_path"]) as split_img:
                rgb = split_img.convert("RGB")
                src_w, src_h = rgb.size
                rest_out = restore_old_scan(rgb, rest_cfg)
                if rest_out.crop_box is not None:
                    cur_chain = cur_chain.append(
                        CoordinateTransform(
                            stage="restoration_crop",
                            src_width=src_w,
                            src_height=src_h,
                            dst_width=rest_out.image.width,
                            dst_height=rest_out.image.height,
                            offset_x=float(rest_out.crop_box.left),
                            offset_y=float(rest_out.crop_box.top),
                        )
                    )
                dewarp_out = dewarp_page_image(rest_out.image, dewarp_cfg)
                if dewarp_out.coordinate_transform is not None:
                    cur_chain = cur_chain.append(dewarp_out.coordinate_transform)
                dewarp_out.image.save(out_p)
                out_w, out_h = dewarp_out.image.size
                q_after = float(assess_scan_quality(dewarp_out.image.convert("RGB")).overall_score)
                dewarp_applied = dewarp_out.applied
                dewarp_fallback = dewarp_out.fallback_reason

        proc_sha = _sha256_file(out_p)
        if store is not None and project_id is not None:
            store.record_preprocess(
                project_id,
                p_idx,
                settings={"preset": config.restoration_preset.value},
                applied=("restoration", "dewarp") if dewarp_applied else ("restoration",),
                measured_skew_degrees=0.0,
                output_image=str(out_p),
                output_sha256=proc_sha,
                output_width=out_w,
                output_height=out_h,
                notes={
                    "quality_before": round(float(entry["quality_before"]), 2),
                    "quality_after": round(q_after, 2),
                    "dewarp_fallback": dewarp_fallback,
                },
            )
        restored_entries.append(
            {
                **entry,
                "processed_path": out_p,
                "processed_sha": proc_sha,
                "width": out_w,
                "height": out_h,
                "chain": cur_chain,
                "quality_after": q_after,
                "dewarp_applied": dewarp_applied,
                "dewarp_fallback": dewarp_fallback,
            }
        )

    stage_records.append(
        StageExecutionRecord(
            stage=PipelineStageName.RESTORATION_DEWARP,
            status=StageStatus.COMPLETED,
            started_at=s4_start,
            finished_at=_now_iso(),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            input_count=len(split_entries),
            output_count=len(restored_entries),
            artifacts=tuple(str(e["processed_path"]) for e in restored_entries),
        )
    )

    # Stage 5: Real OCR Engine Execution (NEVER faked)
    t0 = time.perf_counter()
    s5_start = _now_iso()
    ocr_dir = stages_dir / "05_ocr"
    ocr_dir.mkdir(parents=True, exist_ok=True)
    primary_ocr_by_page: dict[int, list[dict[str, Any]]] = {}
    secondary_ocr_by_page: dict[int, list[dict[str, Any]]] = {}
    missing_deps: list[str] = []
    page_records: list[PageProcessingRecord] = []

    ocr_failures: list[str] = []
    fallback_pages: list[int] = []
    ocr_cfg_fp = f"v2:{config.restoration_preset.value}:{config.language}"

    for entry in restored_entries:
        p_idx = int(entry["page_index"])
        proc_p: Path = entry["processed_path"]
        proc_sha = _sha256_file(proc_p)
        page_chain_ocr: CoordinateTransformChain = entry["chain"]
        ocr_cache_path = ocr_dir / f"page_{p_idx:04d}.json"
        blocks: list[dict[str, Any]] | None = None
        ocr_status = "completed"
        ocr_source = "fresh_ocr"
        ocr_provenance: dict[str, Any] = {
            "source": "fresh_ocr",
            "input_sha256": proc_sha,
            "config_fingerprint": ocr_cfg_fp,
        }

        cache_hit = False
        if (
            config.resume
            and ocr_cache_path.exists()
            and (not config.only_pages or p_idx not in config.only_pages)
        ):
            try:
                cached_raw = json.loads(ocr_cache_path.read_text(encoding="utf-8"))
                if (
                    isinstance(cached_raw, dict)
                    and cached_raw.get("cache_version") == "2"
                    and cached_raw.get("input_sha256") == proc_sha
                    and cached_raw.get("config_fingerprint") == ocr_cfg_fp
                    and isinstance(cached_raw.get("blocks"), list)
                ):
                    blocks = cached_raw["blocks"]
                    ocr_status = "resumed_cached"
                    ocr_source = "resumed_cached"
                    ocr_provenance = {
                        "source": "resumed_cached",
                        "input_sha256": proc_sha,
                        "config_fingerprint": ocr_cfg_fp,
                        "cached_at": cached_raw.get("cached_at", ""),
                    }
                    cache_hit = True
            except (OSError, json.JSONDecodeError):
                cache_hit = False

        if not cache_hit:
            if config.ocr_engine is not None:
                try:
                    blocks = config.ocr_engine(proc_p, p_idx)
                    if config.secondary_ocr_engine is not None:
                        secondary_ocr_by_page[p_idx] = config.secondary_ocr_engine(proc_p, p_idx)
                except Exception as exc:  # noqa: BLE001
                    blocks = None
                    ocr_status = StageStatus.FAILED.value
                    ocr_source = "failed"
                    ocr_provenance = {
                        "source": "failed",
                        "input_sha256": proc_sha,
                        "error": str(exc),
                    }
                    ocr_failures.append(f"page {p_idx}: {exc}")
            elif (
                config.allow_store_ocr_fallback
                and store is not None
                and config.store_path is not None
                and project_id is not None
            ):
                stored_blocks, hist_prov = _load_latest_ocr_with_provenance(
                    config.store_path, project_id, p_idx
                )
                if stored_blocks:
                    blocks = stored_blocks
                    ocr_status = "loaded_from_sqlite_fallback"
                    ocr_source = "historical_sqlite_fallback"
                    ocr_provenance = {
                        **hist_prov,
                        "input_sha256": proc_sha,
                        "warning": "Loaded historical OCR from SQLite fallback; not freshly recognized.",
                    }
                    fallback_pages.append(p_idx)

        if blocks is None and ocr_status != StageStatus.FAILED.value:
            ocr_status = StageStatus.MISSING_DEPENDENCY.value
            ocr_source = "missing_dependency"
            ocr_provenance = {"source": "missing_dependency", "input_sha256": proc_sha}
            if "ocr_engine" not in missing_deps:
                missing_deps.append("ocr_engine")
        elif blocks is not None:
            enriched: list[dict[str, Any]] = []
            for blk in blocks:
                bbox = blk.get("bbox", [0.0, 0.0, float(entry["width"]), 24.0])
                raw_bbox = page_chain_ocr.map_bbox_to_raw(
                    (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
                )
                enriched.append({**blk, "raw_bbox": list(raw_bbox)})
            primary_ocr_by_page[p_idx] = enriched
            if ocr_source != "historical_sqlite_fallback":
                ocr_cache_path.write_text(
                    json.dumps(
                        {
                            "cache_version": "2",
                            "input_sha256": proc_sha,
                            "config_fingerprint": ocr_cfg_fp,
                            "cached_at": _now_iso(),
                            "blocks": enriched,
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            if (
                store is not None
                and project_id is not None
                and ocr_status
                not in ("loaded_from_sqlite", "loaded_from_sqlite_fallback", "resumed_cached")
            ):
                pw = max(float(entry["width"]), 1.0)
                ph = max(float(entry["height"]), 1.0)
                ocr_lines = tuple(
                    OCRLine(
                        text=str(b.get("text", "")),
                        box=BoundingBox(
                            x=min(1.0, max(0.0, float(b.get("bbox", [0, 0, 10, 10])[0]) / pw)),
                            y=min(1.0, max(0.0, float(b.get("bbox", [0, 0, 10, 10])[1]) / ph)),
                            width=min(
                                1.0,
                                max(
                                    0.001,
                                    (
                                        float(b.get("bbox", [0, 0, 10, 10])[2])
                                        - float(b.get("bbox", [0, 0, 10, 10])[0])
                                    )
                                    / pw,
                                ),
                            ),
                            height=min(
                                1.0,
                                max(
                                    0.001,
                                    (
                                        float(b.get("bbox", [0, 0, 10, 10])[3])
                                        - float(b.get("bbox", [0, 0, 10, 10])[1])
                                    )
                                    / ph,
                                ),
                            ),
                        ),
                        confidence=float(b.get("confidence", 0.9)),
                    )
                    for b in enriched
                )
                store.record_ocr(
                    project_id,
                    PageOCRResult(
                        page_index=p_idx,
                        engine="commercial_pipeline_ocr",
                        engine_version="1.0",
                        lines=ocr_lines,
                    ),
                )

        page_records.append(
            PageProcessingRecord(
                page_index=p_idx,
                raw_image_path=str(entry["raw_path"]),
                raw_sha256=str(entry["raw_sha"]),
                processed_image_path=str(proc_p),
                processed_sha256=str(entry["processed_sha"]),
                split_from_spread=bool(entry["split_from_spread"]),
                split_side=str(entry["split_side"]),
                needs_manual_review=bool(entry["needs_manual_review"]),
                review_reasons=tuple(entry["review_reasons"]),
                coordinate_chain=page_chain_ocr,
                quality_before=float(entry["quality_before"]),
                quality_after=float(entry["quality_after"]),
                dewarp_applied=bool(entry["dewarp_applied"]),
                dewarp_fallback_reason=str(entry["dewarp_fallback"]),
                ocr_status=ocr_status,
                ocr_block_count=len(primary_ocr_by_page.get(p_idx, ())),
                ocr_source=ocr_source,
                ocr_provenance=ocr_provenance,
            )
        )

    if ocr_failures:
        stage_records.append(
            StageExecutionRecord(
                stage=PipelineStageName.OCR_RECOGNITION,
                status=StageStatus.FAILED,
                started_at=s5_start,
                finished_at=_now_iso(),
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                input_count=len(restored_entries),
                output_count=len(primary_ocr_by_page),
                error="; ".join(ocr_failures),
            )
        )
        for st_name in (
            PipelineStageName.OCR_ARBITRATION,
            PipelineStageName.READING_ORDER,
            PipelineStageName.NOISE_QUARANTINE,
            PipelineStageName.STRUCTURE_RECOVERY,
            PipelineStageName.PROOFING_GLOSSARY,
            PipelineStageName.PREFLIGHT_GATE,
            PipelineStageName.EXPORT_RELEASE_BUNDLE,
        ):
            stage_records.append(
                StageExecutionRecord(
                    stage=st_name,
                    status=StageStatus.SKIPPED,
                    started_at=_now_iso(),
                    finished_at=_now_iso(),
                    duration_ms=0.0,
                    error="Skipped because OCR_RECOGNITION failed",
                )
            )
        return StagedCommercialWorkflowResult(
            project_id=project_id,
            work_dir=work_dir,
            manifest_path=manifest_path,
            overall_status="failed",
            stage_records=tuple(stage_records),
            page_records=tuple(page_records),
            missing_dependencies=tuple(missing_deps),
        )

    if missing_deps:
        stage_records.append(
            StageExecutionRecord(
                stage=PipelineStageName.OCR_RECOGNITION,
                status=StageStatus.MISSING_DEPENDENCY,
                started_at=s5_start,
                finished_at=_now_iso(),
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                input_count=len(restored_entries),
                output_count=0,
                error=(
                    "Real OCR engine unavailable and no persisted OCR runs found in "
                    "SQLite project store; refusing to fabricate OCR text."
                ),
            )
        )
        for skipped_stage in (
            PipelineStageName.OCR_ARBITRATION,
            PipelineStageName.READING_ORDER,
            PipelineStageName.NOISE_QUARANTINE,
            PipelineStageName.STRUCTURE_RECOVERY,
            PipelineStageName.PROOFING_GLOSSARY,
            PipelineStageName.PREFLIGHT_GATE,
            PipelineStageName.EXPORT_RELEASE_BUNDLE,
        ):
            now_s = _now_iso()
            stage_records.append(
                StageExecutionRecord(
                    stage=skipped_stage,
                    status=StageStatus.SKIPPED,
                    started_at=now_s,
                    finished_at=now_s,
                    duration_ms=0.0,
                    warnings=("Skipped because Stage 05 OCR engine dependency is missing",),
                )
            )
        _save_manifest("missing_dependency", page_records)
        return StagedCommercialWorkflowResult(
            project_id=project_id,
            work_dir=work_dir,
            manifest_path=manifest_path,
            overall_status="missing_dependency",
            stage_records=tuple(stage_records),
            page_records=tuple(page_records),
            missing_dependencies=tuple(missing_deps),
        )

    stage_records.append(
        StageExecutionRecord(
            stage=PipelineStageName.OCR_RECOGNITION,
            status=StageStatus.COMPLETED,
            started_at=s5_start,
            finished_at=_now_iso(),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            input_count=len(restored_entries),
            output_count=sum(len(v) for v in primary_ocr_by_page.values()),
            artifacts=tuple(
                str(ocr_dir / f"page_{int(e['page_index']):04d}.json") for e in restored_entries
            ),
        )
    )

    # Stage 6: Multi-Engine OCR Arbitration
    t0 = time.perf_counter()
    s6_start = _now_iso()
    arb_summary: dict[str, Any] = {
        "multi_engine": bool(secondary_ocr_by_page),
        "auto_accepted": 0,
        "flagged": 0,
        "escalated": 0,
    }
    arbitrated_by_page: dict[int, list[dict[str, Any]]] = {}
    for entry in restored_entries:
        p_idx = int(entry["page_index"])
        p_blocks = primary_ocr_by_page.get(p_idx, [])
        s_blocks = secondary_ocr_by_page.get(p_idx, [])
        if s_blocks:
            aligned: list[list[EngineCandidate]] = []
            max_len = max(len(p_blocks), len(s_blocks))
            for i in range(max_len):
                cands: list[EngineCandidate] = []
                if i < len(p_blocks):
                    cands.append(
                        EngineCandidate(
                            "primary_ocr",
                            str(p_blocks[i].get("text", "")),
                            float(p_blocks[i].get("confidence", 0.9)),
                        )
                    )
                if i < len(s_blocks):
                    cands.append(
                        EngineCandidate(
                            "secondary_ocr",
                            str(s_blocks[i].get("text", "")),
                            float(s_blocks[i].get("confidence", 0.85)),
                        )
                    )
                aligned.append(cands)
            fusion = arbitrate_page(p_idx, aligned)
            arb_summary["auto_accepted"] += fusion.auto_accepted
            arb_summary["flagged"] += fusion.flagged
            arb_summary["escalated"] += fusion.escalated
            merged: list[dict[str, Any]] = []
            for idx, dec in enumerate(fusion.decisions):
                base = p_blocks[idx] if idx < len(p_blocks) else s_blocks[idx]
                merged.append(
                    {
                        **base,
                        "text": dec.selected_text,
                        "arbitration_outcome": dec.outcome.value,
                    }
                )
            arbitrated_by_page[p_idx] = merged
        else:
            arbitrated_by_page[p_idx] = p_blocks

    if config.store_path is not None and project_id is not None:
        for p_idx, blks in arbitrated_by_page.items():
            dec_map = _load_latest_decisions_for_page(config.store_path, project_id, p_idx)
            for b_idx, blk in enumerate(blks):
                if b_idx in dec_map:
                    blk["text"] = dec_map[b_idx]
                    blk["human_decided"] = True

    arb_path = stages_dir / "06_arbitration.json"
    arb_path.write_text(json.dumps(arb_summary, ensure_ascii=False, indent=2), encoding="utf-8")
    stage_records.append(
        StageExecutionRecord(
            stage=PipelineStageName.OCR_ARBITRATION,
            status=StageStatus.COMPLETED,
            started_at=s6_start,
            finished_at=_now_iso(),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            input_count=sum(len(v) for v in primary_ocr_by_page.values()),
            output_count=sum(len(v) for v in arbitrated_by_page.values()),
            artifacts=(str(arb_path),),
        )
    )

    # Stages 7-11: Reading Order, Noise Quarantine, Structure, Proofing, Preflight
    t0 = time.perf_counter()
    from scribeforge.pipeline.commercial_book_pipeline import (
        PageDigitizationInput,
        run_commercial_book_pipeline,
    )

    s7_start = _now_iso()
    page_inputs = [
        PageDigitizationInput(
            page_number=int(entry["page_index"]),
            page_width=float(entry["width"]),
            page_height=float(entry["height"]),
            blocks=tuple(
                LayoutBlock(
                    block_id=f"p{int(entry['page_index'])}_b{idx}",
                    bbox=(
                        float(b.get("bbox", [0.0, 0.0, 100.0, 20.0])[0]),
                        float(b.get("bbox", [0.0, 0.0, 100.0, 20.0])[1]),
                        float(b.get("bbox", [0.0, 0.0, 100.0, 20.0])[2]),
                        float(b.get("bbox", [0.0, 0.0, 100.0, 20.0])[3]),
                    ),
                    text=str(b.get("text", "")),
                    confidence=float(b.get("confidence", 0.9)),
                )
                for idx, b in enumerate(arbitrated_by_page.get(int(entry["page_index"]), ()))
            ),
            scan_quality_score=float(entry["quality_after"]),
        )
        for entry in restored_entries
    ]
    pipeline_res = run_commercial_book_pipeline(
        page_inputs,
        title=config.book_title,
        author=config.author,
        language=config.language,
        theme_id=config.theme_id,
    )
    elapsed_7_11 = (time.perf_counter() - t0) * 1000.0
    now_done = _now_iso()

    struct_path = stages_dir / "09_structure_recovery.json"
    struct_path.write_text(
        json.dumps(pipeline_res.to_executive_summary(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    quarantined_cnt = len(pipeline_res.noise_result.quarantined)
    toc_cnt = len(pipeline_res.toc_tree.entries)
    fn_cnt = len(pipeline_res.footnote_report.links)
    proof_cnt = len(pipeline_res.proofing_audit.suggestions)
    preflight_issues_cnt = len(pipeline_res.preflight_report.issues)

    for st, out_cnt in (
        (PipelineStageName.READING_ORDER, len(pipeline_res.page_layouts)),
        (PipelineStageName.NOISE_QUARANTINE, quarantined_cnt),
        (PipelineStageName.STRUCTURE_RECOVERY, toc_cnt + fn_cnt),
        (PipelineStageName.PROOFING_GLOSSARY, proof_cnt),
        (PipelineStageName.PREFLIGHT_GATE, preflight_issues_cnt),
    ):
        stage_records.append(
            StageExecutionRecord(
                stage=st,
                status=StageStatus.COMPLETED,
                started_at=s7_start,
                finished_at=now_done,
                duration_ms=elapsed_7_11 / 5.0,
                input_count=len(page_inputs),
                output_count=out_cnt,
                artifacts=(str(struct_path),),
            )
        )

    # Stage 12: Commercial Export & Verified Release Bundle
    t0 = time.perf_counter()
    s12_start = _now_iso()
    preflight_gate = pipeline_res.preflight_report.gate_status
    if preflight_gate == PreflightGateStatus.BLOCK:
        stage_records.append(
            StageExecutionRecord(
                stage=PipelineStageName.EXPORT_RELEASE_BUNDLE,
                status=StageStatus.BLOCKED,
                started_at=s12_start,
                finished_at=_now_iso(),
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                error="Preflight gate is BLOCK; refusing to build commercial release bundle.",
            )
        )
        _save_manifest("blocked_by_preflight", page_records)
        return StagedCommercialWorkflowResult(
            project_id=project_id,
            work_dir=work_dir,
            manifest_path=manifest_path,
            overall_status="blocked_by_preflight",
            stage_records=tuple(stage_records),
            page_records=tuple(page_records),
            pipeline_result=pipeline_res,
            arbitration_summary=arb_summary,
        )

    release_dir = stages_dir / "12_release"
    release_dir.mkdir(parents=True, exist_ok=True)
    body_paragraphs: list[str] = []
    for p_in in page_inputs:
        for layout_blk in p_in.blocks:
            txt = layout_blk.text.strip()
            if txt:
                body_paragraphs.append(txt)

    from scribeforge.adapters.commercial_exporters import (
        CommercialBookDocument,
        CommercialChapter,
        build_commercial_docx,
        build_commercial_epub3,
        build_commercial_markdown,
        build_commercial_mobi,
        build_html5_web_reader,
        build_print_ready_pdf,
    )

    commercial_doc = CommercialBookDocument(
        metadata=BookReleaseMetadata(
            title=config.book_title,
            subtitle="",
            authors=(config.author,),
            publisher=config.publisher,
            language_iso639=config.language,
            isbn13=config.isbn13,
        ),
        chapters=(
            CommercialChapter(
                chapter_id="ch001",
                title=config.book_title,
                paragraphs=tuple(body_paragraphs) or (config.book_title,),
            ),
        ),
        theme_id=config.theme_id,
    )

    artifact_paths: list[tuple[ArtifactFormat, Path]] = []
    for fmt_name in config.export_formats:
        fmt_lower = fmt_name.strip().lower()
        if fmt_lower in ("markdown", "md"):
            md_path = release_dir / "book.md"
            md_path.write_text(build_commercial_markdown(commercial_doc), encoding="utf-8")
            artifact_paths.append((ArtifactFormat.MARKDOWN, md_path))
        elif fmt_lower in ("epub", "epub3"):
            epub_path = release_dir / "book.epub"
            epub_path.write_bytes(build_commercial_epub3(commercial_doc))
            artifact_paths.append((ArtifactFormat.EPUB3, epub_path))
        elif fmt_lower in ("pdf", "pdf_print"):
            pdf_path = release_dir / "book_print.pdf"
            pdf_bytes, _ = build_print_ready_pdf(commercial_doc, dpi=120)
            pdf_path.write_bytes(pdf_bytes)
            artifact_paths.append((ArtifactFormat.PDF_PRINT, pdf_path))
        elif fmt_lower in ("html", "html5"):
            html_path = release_dir / "book_reader.html"
            html_path.write_text(build_html5_web_reader(commercial_doc), encoding="utf-8")
            artifact_paths.append((ArtifactFormat.HTML5, html_path))
        elif fmt_lower == "docx":
            docx_path = release_dir / "book.docx"
            docx_path.write_bytes(build_commercial_docx(commercial_doc))
            artifact_paths.append((ArtifactFormat.DOCX, docx_path))
        elif fmt_lower == "mobi":
            mobi_path = release_dir / "book.mobi"
            mobi_path.write_bytes(build_commercial_mobi(commercial_doc))
            artifact_paths.append((ArtifactFormat.MOBI, mobi_path))
        else:
            stage_records.append(
                StageExecutionRecord(
                    stage=PipelineStageName.EXPORT_RELEASE_BUNDLE,
                    status=StageStatus.FAILED,
                    started_at=s12_start,
                    finished_at=_now_iso(),
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    error=f"Unsupported/unimplemented export format requested: {fmt_name!r}",
                )
            )
            _save_manifest("failed", page_records)
            return StagedCommercialWorkflowResult(
                project_id=project_id,
                work_dir=work_dir,
                manifest_path=manifest_path,
                overall_status="failed",
                stage_records=tuple(stage_records),
                page_records=tuple(page_records),
                pipeline_result=pipeline_res,
                arbitration_summary=arb_summary,
            )

    if config.qa_signoff is None or not config.qa_signoff.approved:
        stage_records.append(
            StageExecutionRecord(
                stage=PipelineStageName.EXPORT_RELEASE_BUNDLE,
                status=StageStatus.BLOCKED,
                started_at=s12_start,
                finished_at=_now_iso(),
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                artifacts=tuple(str(p) for _, p in artifact_paths),
                warnings=("Draft artifacts written; release bundle awaits explicit QA sign-off",),
            )
        )
        _save_manifest("awaiting_qa_signoff", page_records)
        return StagedCommercialWorkflowResult(
            project_id=project_id,
            work_dir=work_dir,
            manifest_path=manifest_path,
            overall_status="awaiting_qa_signoff",
            stage_records=tuple(stage_records),
            page_records=tuple(page_records),
            pipeline_result=pipeline_res,
            arbitration_summary=arb_summary,
        )

    pub_date_compact = config.publication_date.replace("-", "")
    metadata = BookReleaseMetadata(
        title=config.book_title,
        subtitle="",
        authors=(config.author,) if config.author else (),
        publisher=config.publisher,
        isbn13=config.isbn13,
        language_iso639=config.language,
        publication_date_yyyymmdd=pub_date_compact,
    )
    try:
        _, verification = build_verified_release_bundle_from_disk(
            metadata=metadata,
            artifact_paths=artifact_paths,
            output_dir=release_dir,
            preflight_gate=preflight_gate.value,
            preflight_score=pipeline_res.preflight_report.overall_score,
            qa_signoff=config.qa_signoff,
            require_isbn13=config.require_isbn13,
        )
    except (ValueError, FileNotFoundError) as exc:
        stage_records.append(
            StageExecutionRecord(
                stage=PipelineStageName.EXPORT_RELEASE_BUNDLE,
                status=StageStatus.BLOCKED,
                started_at=s12_start,
                finished_at=_now_iso(),
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                error=str(exc),
            )
        )
        _save_manifest("blocked_release_validation", page_records)
        return StagedCommercialWorkflowResult(
            project_id=project_id,
            work_dir=work_dir,
            manifest_path=manifest_path,
            overall_status="blocked_release_validation",
            stage_records=tuple(stage_records),
            page_records=tuple(page_records),
            pipeline_result=pipeline_res,
            arbitration_summary=arb_summary,
        )

    rel_manifest_path = release_dir / "release_manifest.json"
    stage_records.append(
        StageExecutionRecord(
            stage=PipelineStageName.EXPORT_RELEASE_BUNDLE,
            status=StageStatus.COMPLETED,
            started_at=s12_start,
            finished_at=_now_iso(),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            input_count=len(artifact_paths),
            output_count=len(verification.verified_files),
            artifacts=tuple(str(release_dir / f) for f in verification.verified_files),
        )
    )
    _save_manifest("completed", page_records)
    return StagedCommercialWorkflowResult(
        project_id=project_id,
        work_dir=work_dir,
        manifest_path=manifest_path,
        overall_status="completed",
        stage_records=tuple(stage_records),
        page_records=tuple(page_records),
        pipeline_result=pipeline_res,
        release_manifest_path=rel_manifest_path,
        release_verification=verification,
        arbitration_summary=arb_summary,
    )


def build_project_studio_snapshot(
    store_path: Path,
    *,
    project_id: int | None = None,
) -> dict[str, Any]:
    """Load real SQLite project pages, OCR blocks, decisions, and live analysis."""

    if not store_path.exists():
        raise FileNotFoundError(f"Project store not found: {store_path}")
    store = SQLiteStore(store_path)
    store.initialize()
    projects = store.list_projects()
    if not projects:
        return {
            "has_project": False,
            "project_id": None,
            "book_title": "",
            "message": "No projects found in SQLite store",
        }
    target = (
        next((p for p in projects if p.id == project_id), None)
        if project_id is not None
        else projects[-1]
    )
    if target is None:
        raise ValueError(f"Project ID {project_id} not found in {store_path}")

    pages = store.list_pages(target.id)
    page_inputs: list[PageDigitizationInput] = []
    overlay_blocks: list[dict[str, Any]] = []
    persisted_decisions: list[dict[str, Any]] = []
    total_blocks = 0

    for page in pages:
        blocks = _load_latest_ocr_from_store(store, store_path, target.id, page.page_index)
        dec_map = _load_latest_decisions_for_page(store_path, target.id, page.page_index)
        for b_idx, blk in enumerate(blocks):
            if b_idx in dec_map:
                blk["text"] = dec_map[b_idx]
                persisted_decisions.append(
                    {
                        "page_index": page.page_index,
                        "block_index": b_idx,
                        "selected_text": dec_map[b_idx],
                    }
                )
        total_blocks += len(blocks)
        from scribeforge.pipeline.commercial_book_pipeline import PageDigitizationInput

        page_inputs.append(
            PageDigitizationInput(
                page_number=page.page_index,
                page_width=float(page.width or 1000),
                page_height=float(page.height or 1400),
                blocks=tuple(
                    LayoutBlock(
                        block_id=f"p{page.page_index}_b{idx}",
                        bbox=(
                            float(b.get("bbox", [0.0, 0.0, 100.0, 20.0])[0]),
                            float(b.get("bbox", [0.0, 0.0, 100.0, 20.0])[1]),
                            float(b.get("bbox", [0.0, 0.0, 100.0, 20.0])[2]),
                            float(b.get("bbox", [0.0, 0.0, 100.0, 20.0])[3]),
                        ),
                        text=str(b.get("text", "")),
                        confidence=float(b.get("confidence", 0.9)),
                    )
                    for idx, b in enumerate(blocks)
                ),
            )
        )
        for b_idx, blk in enumerate(blocks):
            bbox = blk.get("bbox", [0.0, 0.0, 100.0, 20.0])
            overlay_blocks.append(
                {
                    "page_number": page.page_index,
                    "block_index": b_idx,
                    "reading_order": b_idx + 1,
                    "text": str(blk.get("text", "")),
                    "role": "body",
                    "bbox": [float(v) for v in bbox[:4]],
                }
            )

    if not page_inputs or total_blocks == 0:
        return {
            "has_project": True,
            "has_real_ocr": False,
            "project_id": target.id,
            "book_title": target.title,
            "page_count": len(pages),
            "ocr_block_count": 0,
            "message": "Project has no persisted OCR runs yet; run OCR first.",
        }

    from scribeforge.pipeline.commercial_book_pipeline import run_commercial_book_pipeline

    res = run_commercial_book_pipeline(page_inputs, title=target.title)
    pkg = ExportPackageSnapshot(
        title=target.title,
        author="",
        language="zh-Hans",
        isbn="",
        file_size_mb=1.0,
        cover_width_px=0,
        cover_height_px=0,
        epub_version="3.0",
        toc_depth=1 if res.toc_tree.entries else 0,
        uses_vertical_rl=False,
        has_valid_mimetype=True,
    )
    channels = evaluate_distribution_readiness(pkg)

    return {
        "has_project": True,
        "has_real_ocr": True,
        "project_id": target.id,
        "book_title": target.title,
        "page_count": len(pages),
        "ocr_block_count": total_blocks,
        "persisted_decisions": persisted_decisions,
        "layout_snapshot": {
            "page_count": len(page_inputs),
            "body_blocks": len(res.noise_result.kept_lines),
            "quarantined_blocks": len(res.noise_result.quarantined),
            "footnote_links": len(res.footnote_report.links),
            "toc_entries": len(res.toc_tree.entries),
        },
        "overlay_blocks": overlay_blocks[:200],
        "toc_nodes": [
            {"title": e.title, "level": e.level, "page_number": e.page_number}
            for e in res.toc_tree.entries
        ],
        "footnotes": [
            {
                "marker": pair.reference.raw_marker,
                "page_number": pair.reference.page_number,
                "body_text": pair.definition.body_text,
                "linked": True,
            }
            for pair in res.footnote_report.links
        ],
        "proofing_suggestions": [
            s.to_dict() if hasattr(s, "to_dict") else {"rule_id": s.rule_id}
            for s in res.proofing_audit.suggestions
        ],
        "preflight_scorecard": {
            "overall_score": round(res.preflight_report.overall_score, 2),
            "gate": res.preflight_report.gate_status.value,
            "issues": [
                {
                    "code": iss.code,
                    "dimension": iss.dimension.value,
                    "severity": iss.severity.value,
                    "message": iss.message,
                }
                for iss in res.preflight_report.issues
            ],
        },
        "distribution_channels": [ch.to_dict() for ch in channels],
    }


def apply_project_proofing_decision(
    store_path: Path,
    *,
    project_id: int,
    page_index: int,
    block_index: int,
    final_text: str,
    rule_id: str = "",
    action: str = "apply",
    actor: str = "human",
) -> dict[str, Any]:
    """Persist a real proofing apply/reject decision into SQLiteStore."""

    store = SQLiteStore(store_path)
    store.initialize()
    decision_id = store.append_decision(
        project_id=project_id,
        page_index=page_index,
        pair_index=block_index,
        selected_text=final_text,
        actor=actor,
        evidence_refs=(f"action:{action}", f"rule:{rule_id or 'manual'}"),
    )
    return {
        "decision_id": decision_id,
        "project_id": project_id,
        "page_index": page_index,
        "block_index": block_index,
        "selected_text": final_text,
        "action": action,
        "rule_id": rule_id,
    }


def run_scan_restore_preview(
    image_path: Path,
    output_dir: Path,
    *,
    preset: RestorationPreset = RestorationPreset.AGED_YELLOWED,
) -> dict[str, Any]:
    """Generate real before/after restoration & dewarp preview PNGs and metrics."""

    if not image_path.exists():
        raise FileNotFoundError(f"Scan image not found: {image_path}")
    output_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as img:
        rgb = img.convert("RGB")
        src_w, src_h = rgb.size
        q_before = assess_scan_quality(rgb)
        before_path = output_dir / "before.png"
        rgb.save(before_path)

        rest = restore_old_scan(rgb, preset_restoration_config(preset))
        dewarp = dewarp_page_image(rest.image, DewarpConfig())
        after_path = output_dir / "after.png"
        dewarp.image.save(after_path)
        q_after = assess_scan_quality(dewarp.image.convert("RGB"))

        chain = CoordinateTransformChain()
        if rest.crop_box is not None:
            chain = chain.append(
                CoordinateTransform(
                    stage="restoration_crop",
                    src_width=src_w,
                    src_height=src_h,
                    dst_width=rest.image.width,
                    dst_height=rest.image.height,
                    offset_x=float(rest.crop_box.left),
                    offset_y=float(rest.crop_box.top),
                )
            )
        if dewarp.coordinate_transform is not None:
            chain = chain.append(dewarp.coordinate_transform)

    return {
        "before_image": str(before_path),
        "after_image": str(after_path),
        "preset": preset.value,
        "quality_before": round(float(q_before.overall_score), 2),
        "quality_after": round(float(q_after.overall_score), 2),
        "quality_delta": round(float(q_after.overall_score - q_before.overall_score), 2),
        "dewarp_applied": dewarp.applied,
        "dewarp_fallback_applied": dewarp.fallback_applied,
        "dewarp_fallback_reason": dewarp.fallback_reason,
        "alignment_before": round(dewarp.alignment_before, 4),
        "alignment_after": round(dewarp.alignment_after, 4),
        "coordinate_chain": chain.to_list(),
    }

"""Unified commercial maturity orchestration bridge connecting SQLite, domain engines, and exporters.

Provides high-level, stateful project operations invoked by both the CLI
(``scan-calibrate``, ``book-continuity``, ``glossary-manage``, ``commercial-export``,
``commercial-dashboard``) and the Flutter Desktop Commercial Studio 2.0 UI.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from scribeforge.adapters.commercial_exporters import (
    CommercialBookDocument,
    CommercialExportSuiteResult,
    export_commercial_release_suite,
)
from scribeforge.adapters.restoration import RestorationPreset
from scribeforge.domain.book_release_bundle_builder import BookReleaseMetadata
from scribeforge.domain.cross_page_continuity import (
    CrossPageContinuityReport,
    PageBlockInput,
    analyze_cross_page_continuity,
)
from scribeforge.domain.glossary_consistency_engine import (
    BatchApplyResult,
    BookTextBlock,
    GlossaryScanSummary,
    apply_glossary_fixes_to_blocks,
    export_glossary_to_csv,
    import_glossary_from_file,
    scan_book_glossary_consistency,
)
from scribeforge.domain.scan_calibration_engine import (
    ScanCalibrationResult,
    calibrate_scan_presets,
)
from scribeforge.storage.commercial_store import CommercialEditorialStore


def _load_blocks_from_json_file(blocks_json_path: Path) -> list[dict[str, Any]]:
    raw = json.loads(blocks_json_path.read_text(encoding="utf-8-sig"))
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, Mapping)]
    if isinstance(raw, Mapping):
        if isinstance(raw.get("blocks"), list):
            return [dict(item) for item in raw["blocks"] if isinstance(item, Mapping)]
        if isinstance(raw.get("pages"), list):
            flattened: list[dict[str, Any]] = []
            for p_idx, page in enumerate(raw["pages"]):
                if not isinstance(page, Mapping):
                    continue
                page_no = int(page.get("page_index", p_idx))
                for b_idx, blk in enumerate(page.get("blocks", [])):
                    if isinstance(blk, Mapping):
                        entry = dict(blk)
                        entry.setdefault("page_index", page_no)
                        entry.setdefault("block_id", f"p{page_no}-b{b_idx}")
                        flattened.append(entry)
            return flattened
    raise ValueError(f"Unsupported blocks JSON structure in {blocks_json_path}")


def load_project_blocks_from_db(db_path: Path, project_id: int) -> list[dict[str, Any]]:
    """Extract latest OCR text blocks from a ScribeForge SQLite project database."""
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "pages" not in tables or "engine_runs" not in tables or "ocr_blocks" not in tables:
            return []
        rows = conn.execute(
            """
            SELECT p.page_index, ob.id AS block_id, ob.label, ob.text,
                   ob.x0, ob.y0, ob.x1, ob.y1, ob.confidence
            FROM pages p
            JOIN engine_runs er ON er.page_id = p.id
            JOIN ocr_blocks ob ON ob.run_id = er.id
            WHERE p.project_id = ?
              AND er.id = (
                  SELECT MAX(er2.id) FROM engine_runs er2
                  WHERE er2.page_id = p.id
              )
            ORDER BY p.page_index ASC, ob.reading_order ASC, ob.id ASC
            """,
            (project_id,),
        ).fetchall()
        blocks: list[dict[str, Any]] = []
        for r in rows:
            label = str(r["label"] or "body").lower()
            mapped_type = (
                "heading"
                if "title" in label or "head" in label
                else "footnote"
                if "foot" in label or "note" in label
                else "table"
                if "table" in label
                else "header"
                if "running_header" in label or label == "header"
                else "footer"
                if "running_footer" in label or label == "footer"
                else "body"
            )
            blocks.append(
                {
                    "page_index": int(r["page_index"]),
                    "block_id": f"db-b{int(r['block_id'])}",
                    "block_type": mapped_type,
                    "text": str(r["text"] or ""),
                    "bbox": [
                        float(r["x0"] or 0.0),
                        float(r["y0"] or 0.0),
                        float(r["x1"] or 1.0),
                        float(r["y1"] or 1.0),
                    ],
                    "confidence": float(r["confidence"] or 1.0),
                }
            )
        return blocks
    finally:
        conn.close()


def resolve_book_blocks(
    *,
    blocks_json_path: Path | None = None,
    db_path: Path | None = None,
    project_id: int | None = None,
) -> list[dict[str, Any]]:
    """Resolve book blocks from explicit JSON file first, else SQLite project DB."""
    if blocks_json_path is not None:
        return _load_blocks_from_json_file(blocks_json_path)
    if db_path is not None and project_id is not None:
        return load_project_blocks_from_db(db_path, project_id)
    return []


def calibrate_project_scans(
    target_path: Path,
    *,
    max_samples: int = 5,
    preset_names: Sequence[str] | None = None,
    db_path: Path | None = None,
    project_id: int | None = None,
    profile_name: str | None = None,
) -> ScanCalibrationResult:
    """Run adaptive scan calibration and optionally persist the profile to SQLite."""
    presets: list[RestorationPreset] | None = None
    if preset_names:
        presets = [RestorationPreset(name) for name in preset_names]
    store = CommercialEditorialStore(db_path) if db_path is not None else None
    return calibrate_scan_presets(
        target_path,
        max_samples=max_samples,
        presets=presets,
        store=store,
        project_id=project_id,
        profile_name=profile_name,
    )


def analyze_project_continuity(
    *,
    blocks_json_path: Path | None = None,
    db_path: Path | None = None,
    project_id: int | None = None,
    max_footnote_distance: int = 3,
) -> CrossPageContinuityReport:
    """Run cross-page continuity analysis on a project's blocks."""
    raw_blocks = resolve_book_blocks(
        blocks_json_path=blocks_json_path,
        db_path=db_path,
        project_id=project_id,
    )
    typed_blocks = [PageBlockInput.from_mapping(b) for b in raw_blocks]
    return analyze_cross_page_continuity(
        typed_blocks,
        max_footnote_page_distance=max_footnote_distance,
    )


def scan_and_sync_project_glossary(
    db_path: Path,
    project_id: int,
    *,
    blocks_json_path: Path | None = None,
) -> GlossaryScanSummary:
    """Scan a project's book text against its SQLite glossary and persist pending hits."""
    store = CommercialEditorialStore(db_path)
    raw_blocks = resolve_book_blocks(
        blocks_json_path=blocks_json_path,
        db_path=db_path,
        project_id=project_id,
    )
    text_blocks = [BookTextBlock.from_mapping(b) for b in raw_blocks]
    return scan_book_glossary_consistency(store, project_id, text_blocks, persist=True)


def apply_glossary_batch_fixes(
    db_path: Path,
    project_id: int,
    *,
    blocks_json_path: Path | None = None,
    occurrence_ids: Sequence[int] | None = None,
    write_updated_json_path: Path | None = None,
) -> BatchApplyResult:
    """Apply pending glossary replacements and optionally write updated blocks JSON."""
    store = CommercialEditorialStore(db_path)
    raw_blocks = resolve_book_blocks(
        blocks_json_path=blocks_json_path,
        db_path=db_path,
        project_id=project_id,
    )
    text_blocks = [BookTextBlock.from_mapping(b) for b in raw_blocks]
    result = apply_glossary_fixes_to_blocks(
        store,
        project_id,
        text_blocks,
        occurrence_ids=occurrence_ids,
    )
    if write_updated_json_path is not None:
        write_updated_json_path.parent.mkdir(parents=True, exist_ok=True)
        write_updated_json_path.write_text(
            json.dumps(
                {
                    "project_id": project_id,
                    "batch_token": result.batch_token,
                    "blocks": [
                        {
                            "page_index": b.page_index,
                            "block_id": b.block_id,
                            "text": b.text,
                        }
                        for b in result.updated_blocks
                    ],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    return result


def export_project_commercial_suite(
    *,
    output_dir: Path,
    title: str,
    authors: Sequence[str] = ("Unknown Author",),
    subtitle: str = "",
    publisher: str = "ScribeForge Press",
    language: str = "zh-CN",
    isbn13: str = "",
    theme_id: str = "modern-cjk-literary",
    trim_size: str = "A5",
    formats: Sequence[str] = ("epub3", "pdf_print", "html5", "docx", "mobi", "markdown"),
    blocks_json_path: Path | None = None,
    db_path: Path | None = None,
    project_id: int | None = None,
    preflight_score: float = 96.0,
    preflight_gate: str = "PASS",
    pdf_dpi: int = 120,
) -> CommercialExportSuiteResult:
    """Build and verify a multi-format commercial release bundle for a project."""
    raw_blocks = resolve_book_blocks(
        blocks_json_path=blocks_json_path,
        db_path=db_path,
        project_id=project_id,
    )
    metadata = BookReleaseMetadata(
        title=title.strip() or "Untitled Book",
        subtitle=subtitle.strip(),
        authors=tuple(a.strip() for a in authors if a.strip()) or ("Unknown Author",),
        publisher=publisher.strip() or "ScribeForge Press",
        language_iso639=language.strip() or "zh-CN",
        isbn13=isbn13.strip(),
    )
    book_doc = CommercialBookDocument.from_blocks(
        metadata=metadata,
        blocks=raw_blocks,
        theme_id=theme_id,
        trim_size=trim_size,
    )
    store = CommercialEditorialStore(db_path) if db_path is not None else None
    return export_commercial_release_suite(
        book_doc,
        output_dir,
        formats=formats,
        preflight_score=preflight_score,
        preflight_gate=preflight_gate,
        store=store,
        project_id=project_id,
        pdf_dpi=pdf_dpi,
    )


def inspect_commercial_project_dashboard(
    db_path: Path,
    project_id: int,
    *,
    blocks_json_path: Path | None = None,
) -> dict[str, Any]:
    """Build a unified live commercial maturity dashboard payload for Flutter Studio 2.0."""
    store = CommercialEditorialStore(db_path)
    store.initialize()
    commercial_state = store.summarize_project_commercial_state(project_id)

    raw_blocks = resolve_book_blocks(
        blocks_json_path=blocks_json_path,
        db_path=db_path,
        project_id=project_id,
    )
    continuity = analyze_cross_page_continuity([PageBlockInput.from_mapping(b) for b in raw_blocks])

    # Calculate concrete maturity readiness score across 4 pillars
    has_calibration = commercial_state["active_calibration"] is not None
    has_glossary = commercial_state["glossary_term_count"] > 0
    pending_glossary = int(commercial_state["glossary_occurrences"].get("pending", 0))
    has_release = commercial_state["release_bundle_count"] > 0

    pillar_scores = {
        "scan_calibration": 100.0 if has_calibration else 35.0,
        "structural_continuity": round(continuity.continuity_score, 2),
        "terminology_consistency": (
            100.0
            if has_glossary and pending_glossary == 0
            else max(45.0, 90.0 - pending_glossary * 3.0)
            if has_glossary
            else 50.0
        ),
        "release_readiness": 100.0 if has_release else 40.0,
    }
    overall_maturity = round(sum(pillar_scores.values()) / len(pillar_scores), 2)

    return {
        "project_id": project_id,
        "db_path": str(db_path),
        "overall_maturity_score": overall_maturity,
        "pillar_scores": pillar_scores,
        "commercial_state": commercial_state,
        "continuity_summary": continuity.to_dict()["summary"],
        "continuity_score": round(continuity.continuity_score, 2),
        "blocks_analyzed": len(raw_blocks),
    }


def _to_large_book_blocks(raw_blocks: Sequence[Mapping[str, Any]]) -> list[Any]:
    from scribeforge.domain.large_book_batch_ops import LargeBookBlock

    return [LargeBookBlock.from_mapping(item) for item in raw_blocks]


def run_project_batch_triage(
    *,
    blocks_json_path: Path | None = None,
    db_path: Path | None = None,
    project_id: int = 1,
    sprint_size: int = 25,
    min_severity: str = "low",
) -> dict[str, Any]:
    """Build a 300-600 page priority triage queue and time-boxed review sprints."""
    from scribeforge.domain.large_book_batch_ops import build_priority_triage_queue

    raw_blocks = resolve_book_blocks(
        blocks_json_path=blocks_json_path,
        db_path=db_path,
        project_id=project_id,
    )
    queue = build_priority_triage_queue(
        _to_large_book_blocks(raw_blocks),
        sprint_size=sprint_size,
        min_severity=min_severity,
    )
    payload: dict[str, Any] = dict(queue.to_dict())
    payload["action"] = "triage"
    return payload


def run_project_batch_find_replace(
    *,
    pattern: str,
    replacement: str,
    blocks_json_path: Path | None = None,
    db_path: Path | None = None,
    project_id: int = 1,
    use_regex: bool = False,
    case_sensitive: bool = True,
    page_start: int | None = None,
    page_end: int | None = None,
    dry_run: bool = True,
    updated_blocks_out: Path | None = None,
) -> dict[str, Any]:
    """Run a safe bulk find-and-replace across a book or page range with undo metadata."""
    from scribeforge.domain.large_book_batch_ops import preview_and_apply_bulk_replace

    raw_blocks = resolve_book_blocks(
        blocks_json_path=blocks_json_path,
        db_path=db_path,
        project_id=project_id,
    )
    result = preview_and_apply_bulk_replace(
        _to_large_book_blocks(raw_blocks),
        pattern=pattern,
        replacement=replacement,
        use_regex=use_regex,
        case_sensitive=case_sensitive,
        page_start=page_start,
        page_end=page_end,
        dry_run=dry_run,
    )
    if updated_blocks_out is not None and not dry_run:
        updated_blocks_out.parent.mkdir(parents=True, exist_ok=True)
        serialized = [
            {
                "page_index": blk.page_index,
                "block_id": blk.block_id,
                "chapter_title": blk.chapter_title,
                "text": blk.text,
                "confidence": blk.confidence,
                "reviewed": blk.reviewed,
                "has_glossary_hit": blk.has_glossary_hit,
                "has_continuity_seam": blk.has_continuity_seam,
            }
            for blk in result.updated_blocks
        ]
        updated_blocks_out.write_text(
            json.dumps(serialized, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    payload: dict[str, Any] = dict(result.to_dict())
    payload["action"] = "find-replace"
    payload["undo_entry_count"] = len(result.undo_snapshot)
    if updated_blocks_out is not None and not dry_run:
        payload["updated_blocks_out"] = str(updated_blocks_out)
    return payload


def run_project_proofing_velocity(
    *,
    blocks_json_path: Path | None = None,
    db_path: Path | None = None,
    project_id: int = 1,
    elapsed_hours: float = 1.0,
) -> dict[str, Any]:
    """Compute chapter-by-chapter proofing velocity and remaining ETA telemetry."""
    from scribeforge.domain.large_book_batch_ops import compute_proofing_velocity_report

    raw_blocks = resolve_book_blocks(
        blocks_json_path=blocks_json_path,
        db_path=db_path,
        project_id=project_id,
    )
    report = compute_proofing_velocity_report(
        _to_large_book_blocks(raw_blocks),
        elapsed_hours=elapsed_hours,
    )
    payload: dict[str, Any] = dict(report.to_dict())
    payload["action"] = "velocity"
    return payload


__all__ = [
    "analyze_project_continuity",
    "apply_glossary_batch_fixes",
    "calibrate_project_scans",
    "export_glossary_to_csv",
    "export_project_commercial_suite",
    "import_glossary_from_file",
    "inspect_commercial_project_dashboard",
    "load_project_blocks_from_db",
    "resolve_book_blocks",
    "run_project_batch_find_replace",
    "run_project_batch_triage",
    "run_project_proofing_velocity",
    "scan_and_sync_project_glossary",
]

"""CLI subcommands for commercial scan audit, layout analysis, preflight, and themes."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from scribeforge.adapters.dewarp import estimate_spine_curve
from scribeforge.adapters.restoration import assess_scan_quality
from scribeforge.adapters.spread_splitter import analyze_spread_gutter
from scribeforge.domain.book_preflight import (
    BookMetadataSnapshot,
    PagePreflightMetrics,
    PreflightGateStatus,
    evaluate_book_preflight,
)
from scribeforge.domain.layout_reading_order import (
    LayoutBlock,
    WritingDirection,
    analyze_page_reading_order,
)
from scribeforge.domain.noise_filter import OCRLineRecord, filter_ocr_noise
from scribeforge.domain.publishing_themes import (
    build_theme_stylesheet,
    list_publishing_themes,
)
from scribeforge.utf8_stdio import configure_utf8_stdio

SCHEMA_VERSION = "1.0"
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}


def _emit_json(payload: dict[str, Any]) -> None:
    """Write a versioned UTF-8 JSON object strictly to stdout."""
    configure_utf8_stdio()
    out_obj = dict(payload)
    out_obj.setdefault("schema_version", SCHEMA_VERSION)
    sys.stdout.write(json.dumps(out_obj, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()


def _emit_error(message: str) -> int:
    """Write an error strictly to stderr so stdout JSON is never polluted."""
    configure_utf8_stdio()
    sys.stderr.write(f"error: {message}\n")
    sys.stderr.flush()
    return 1


def register_analysis_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register commercial analysis & publishing CLI subcommands."""
    scan_p = subparsers.add_parser(
        "scan-audit",
        help="Audit scan image quality, two-page spread gutters, and spine curvature.",
    )
    scan_p.add_argument("target", help="Path to a page image or directory of scanned images.")
    scan_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    scan_p.set_defaults(func=run_scan_audit_command)

    layout_p = subparsers.add_parser(
        "layout-analyze",
        help="Run recursive XY-Cut reading order and quarantine-only noise filter on block JSON.",
    )
    layout_p.add_argument("input_json", help="Path to JSON file with page blocks and dimensions.")
    layout_p.add_argument(
        "--interleave-bilingual",
        action="store_true",
        help="Interleave detected bilingual parallel column pairs.",
    )
    layout_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    layout_p.set_defaults(func=run_layout_analyze_command)

    preflight_p = subparsers.add_parser(
        "preflight-book",
        help="Run 6-dimension commercial publishing preflight scorecard and release gate.",
    )
    preflight_p.add_argument("input_json", help="Path to preflight input JSON (pages + metadata).")
    preflight_p.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="Output format (default: json).",
    )
    preflight_p.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 2 when release gate status is BLOCK.",
    )
    preflight_p.set_defaults(func=run_preflight_book_command)

    themes_p = subparsers.add_parser(
        "themes-list",
        help="List commercial EPUB/HTML publishing themes or export a theme CSS stylesheet.",
    )
    themes_p.add_argument(
        "--export-css",
        default="",
        help="Optional theme ID to print its compiled CSS stylesheet.",
    )
    themes_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    themes_p.set_defaults(func=run_themes_list_command)

    pipe_p = subparsers.add_parser(
        "commercial-pipeline",
        help="Run the 12-stage stateful commercial book digitization workflow",
    )
    pipe_p.add_argument("scan_target", help="Scan image file or directory of scan pages")
    pipe_p.add_argument("--work-dir", required=True, help="Directory for stage artifacts")
    pipe_p.add_argument("--title", required=True, help="Book title")
    pipe_p.add_argument("--author", default="", help="Author name")
    pipe_p.add_argument("--publisher", default="", help="Publisher name")
    pipe_p.add_argument("--isbn13", default="", help="GS1 ISBN-13")
    pipe_p.add_argument("--language", default="zh-Hans", help="ISO-639/BCP-47 language")
    pipe_p.add_argument("--publication-date", default="", help="YYYY-MM-DD publication date")
    pipe_p.add_argument("--store", default="", help="Optional SQLite project store path")
    pipe_p.add_argument("--project-id", type=int, default=None, help="Optional project ID")
    pipe_p.add_argument("--theme", default="modern-cjk-literary", help="Publishing theme ID")
    pipe_p.add_argument("--resume", action="store_true", help="Resume from cached stages")
    pipe_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    pipe_p.set_defaults(func=run_commercial_pipeline_command)

    snap_p = subparsers.add_parser(
        "project-studio-snapshot",
        help="Load real SQLite project analysis snapshot for Commercial Publishing Studio",
    )
    snap_p.add_argument("store_path", help="Path to SQLite project store")
    snap_p.add_argument("--project-id", type=int, default=None, help="Optional project ID")
    snap_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    snap_p.set_defaults(func=run_project_studio_snapshot_command)

    dec_p = subparsers.add_parser(
        "apply-proofing-decision",
        help="Persist a human proofing apply/reject decision into SQLite project store",
    )
    dec_p.add_argument("store_path", help="Path to SQLite project store")
    dec_p.add_argument("--project-id", type=int, required=True)
    dec_p.add_argument("--page-index", type=int, required=True)
    dec_p.add_argument("--block-index", type=int, required=True)
    dec_p.add_argument("--final-text", required=True)
    dec_p.add_argument("--rule-id", default="")
    dec_p.add_argument("--action", default="apply", choices=["apply", "reject"])
    dec_p.add_argument("--actor", default="human")
    dec_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    dec_p.set_defaults(func=run_apply_proofing_decision_command)

    prev_p = subparsers.add_parser(
        "scan-restore-preview",
        help="Generate real before/after restoration & dewarp preview PNGs and metrics",
    )
    prev_p.add_argument("image_path", help="Path to raw scan image")
    prev_p.add_argument("--output-dir", required=True, help="Directory to write before/after PNGs")
    prev_p.add_argument("--profile", default="balanced", help="Restoration profile name")
    prev_p.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    prev_p.set_defaults(func=run_scan_restore_preview_command)


def run_scan_audit_command(args: argparse.Namespace) -> int:
    """Execute `scan-audit` on a single scan image or a directory of images."""
    target = Path(args.target)
    if not target.exists():
        return _emit_error(f"Target not found: {target}")

    if target.is_dir():
        image_paths = sorted(
            p for p in target.iterdir() if p.is_file() and p.suffix.lower() in _IMAGE_SUFFIXES
        )
    else:
        image_paths = [target]

    if not image_paths:
        return _emit_error(f"No supported scan images found in {target}")

    results: list[dict[str, object]] = []
    for img_path in image_paths:
        try:
            with Image.open(img_path) as raw_img:
                img = raw_img.convert("RGB")
        except (OSError, UnidentifiedImageError) as exc:
            return _emit_error(f"Failed to read scan image {img_path}: {exc}")
        quality = assess_scan_quality(img)
        spread = analyze_spread_gutter(img)
        curve = estimate_spine_curve(img)
        conf_val = spread.confidence
        conf_out: object = conf_val.value if hasattr(conf_val, "value") else conf_val
        shift_val = curve.max_displacement_px
        results.append(
            {
                "file": img_path.name,
                "quality_score": round(float(quality.overall_score), 2),
                "is_two_page_spread": bool(spread.is_spread),
                "spread_confidence": conf_out,
                "gutter_x": spread.gutter_width_px,
                "needs_dewarp": bool(curve.should_dewarp),
                "max_curve_shift_px": round(float(shift_val), 2)
                if isinstance(shift_val, (int, float))
                else 0.0,
            }
        )

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "audited_count": len(results),
        "mean_quality_score": round(
            sum(
                float(r["quality_score"])
                for r in results
                if isinstance(r["quality_score"], (int, float))
            )
            / len(results),
            2,
        ),
        "spread_count": sum(1 for r in results if r["is_two_page_spread"]),
        "dewarp_recommended_count": sum(1 for r in results if r["needs_dewarp"]),
        "pages": results,
    }
    if getattr(args, "as_json", False):
        _emit_json(payload)
    else:
        print(
            f"Audited {payload['audited_count']} page(s): "
            f"mean quality {payload['mean_quality_score']}/100, "
            f"spreads={payload['spread_count']}, dewarp_needed={payload['dewarp_recommended_count']}"
        )
    return 0


def run_layout_analyze_command(args: argparse.Namespace) -> int:
    """Execute `layout-analyze` on a JSON file describing page blocks."""
    src_path = Path(args.input_json)
    if not src_path.exists() or not src_path.is_file():
        return _emit_error(f"Input JSON not found: {src_path}")

    try:
        raw = json.loads(src_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return _emit_error("Input JSON root must be an object")
        page_w = float(raw.get("page_width", 1000.0))
        page_h = float(raw.get("page_height", 1400.0))
        page_num = int(raw.get("page_number", 1))
        explicit_dir_raw = raw.get("writing_direction")
        explicit_dir = WritingDirection(explicit_dir_raw) if explicit_dir_raw else None
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        return _emit_error(f"Invalid layout input JSON: {exc}")

    blocks: list[LayoutBlock] = []
    ocr_lines: list[OCRLineRecord] = []
    raw_blocks = raw.get("blocks", [])
    if not isinstance(raw_blocks, list):
        return _emit_error("Field 'blocks' must be a JSON array")

    try:
        for idx, item in enumerate(raw_blocks):
            if not isinstance(item, dict) or "bbox" not in item:
                return _emit_error(f"Block at index {idx} must be an object with 'bbox'")
            bbox_list = item["bbox"]
            bbox = (
                float(bbox_list[0]),
                float(bbox_list[1]),
                float(bbox_list[2]),
                float(bbox_list[3]),
            )
            text = str(item.get("text", ""))
            conf = float(item.get("confidence", 0.95))
            blocks.append(
                LayoutBlock(
                    block_id=str(item.get("block_id", f"b{idx}")),
                    bbox=bbox,
                    text=text,
                    font_size=float(item.get("font_size", 12.0)),
                    confidence=conf,
                    kind_hint=str(item.get("kind_hint", "body")),
                    is_visual_anchor=bool(item.get("is_visual_anchor", False)),
                )
            )
            ocr_lines.append(
                OCRLineRecord(
                    page_number=page_num,
                    line_index=idx,
                    text=text,
                    bbox=bbox,
                    confidence=conf,
                    page_width=page_w,
                    page_height=page_h,
                )
            )
    except (IndexError, TypeError, ValueError) as exc:
        return _emit_error(f"Invalid block entry: {exc}")

    noise = filter_ocr_noise(ocr_lines)
    quarantined_indices = {c.line_index for c in noise.quarantined}
    clean_blocks = [blk for idx, blk in enumerate(blocks) if idx not in quarantined_indices]
    layout = analyze_page_reading_order(
        clean_blocks,
        page_number=page_num,
        page_width=page_w,
        page_height=page_h,
        explicit_direction=explicit_dir,
        interleave_bilingual_pairs=bool(getattr(args, "interleave_bilingual", False)),
    )
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "layout": layout.to_summary_dict(),
        "noise_audit": noise.to_audit_dict(),
    }
    if getattr(args, "as_json", False):
        _emit_json(payload)
    else:
        print(
            f"Page {page_num}: direction={layout.writing_direction.value}, "
            f"columns={len(layout.columns)}, confidence={layout.confidence:.2f}, "
            f"quarantined_noise={len(noise.quarantined)}"
        )
    return 0


def run_preflight_book_command(args: argparse.Namespace) -> int:
    """Execute `preflight-book` commercial release-gate check."""
    src_path = Path(args.input_json)
    if not src_path.exists() or not src_path.is_file():
        return _emit_error(f"Preflight input not found: {src_path}")

    try:
        raw = json.loads(src_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return _emit_error("Preflight input JSON root must be an object")
        pages_raw = raw.get("pages", [])
        if not isinstance(pages_raw, list):
            return _emit_error("Preflight field 'pages' must be a JSON array")
        pages = [
            PagePreflightMetrics(
                page_number=int(p.get("page_number", idx + 1)),
                scan_quality_score=float(p.get("scan_quality_score", 85.0)),
                ocr_confidence=float(p.get("ocr_confidence", 0.94)),
                dual_engine_disagreement_rate=float(p.get("dual_engine_disagreement_rate", 0.03)),
                unresolved_review_items=int(p.get("unresolved_review_items", 0)),
                layout_confidence=float(p.get("layout_confidence", 0.92)),
                quarantined_noise_lines=int(p.get("quarantined_noise_lines", 0)),
                total_lines=int(p.get("total_lines", 25)),
                is_blank_or_empty=bool(p.get("is_blank_or_empty", False)),
                has_severe_skew_or_warp=bool(p.get("has_severe_skew_or_warp", False)),
                orphan_footnotes_on_page=int(p.get("orphan_footnotes_on_page", 0)),
            )
            for idx, p in enumerate(pages_raw)
        ]
        meta_raw = raw.get("metadata", {})
        if not isinstance(meta_raw, dict):
            return _emit_error("Preflight field 'metadata' must be a JSON object")
        metadata = BookMetadataSnapshot(
            title=str(meta_raw.get("title", "")),
            author=str(meta_raw.get("author", "")),
            language=str(meta_raw.get("language", "")),
            identifier=str(meta_raw.get("identifier", "")),
            has_cover_image=bool(meta_raw.get("has_cover_image", False)),
            chapter_count=int(meta_raw.get("chapter_count", 0)),
            empty_chapter_count=int(meta_raw.get("empty_chapter_count", 0)),
            toc_entry_count=int(meta_raw.get("toc_entry_count", 0)),
            toc_anomaly_count=int(meta_raw.get("toc_anomaly_count", 0)),
            footnote_reference_count=int(meta_raw.get("footnote_reference_count", 0)),
            footnote_linked_count=int(meta_raw.get("footnote_linked_count", 0)),
            unreferenced_footnote_count=int(meta_raw.get("unreferenced_footnote_count", 0)),
        )
    except (OSError, ValueError, TypeError, AttributeError, json.JSONDecodeError) as exc:
        return _emit_error(f"Invalid preflight input JSON: {exc}")

    report = evaluate_book_preflight(pages, metadata)
    if getattr(args, "format", "json") == "markdown":
        configure_utf8_stdio()
        print(report.to_markdown_report())
    else:
        _emit_json(report.to_dict())

    if getattr(args, "strict", False) and report.gate_status == PreflightGateStatus.BLOCK:
        return 2
    return 0


def run_themes_list_command(args: argparse.Namespace) -> int:
    """Execute `themes-list` to list commercial themes or export CSS."""
    export_id = str(getattr(args, "export_css", "") or "").strip()
    if export_id:
        try:
            css = build_theme_stylesheet(export_id)
        except KeyError as exc:
            return _emit_error(str(exc))
        configure_utf8_stdio()
        print(css)
        return 0

    themes = list_publishing_themes()
    if getattr(args, "as_json", False):
        _emit_json(
            {
                "schema_version": SCHEMA_VERSION,
                "count": len(themes),
                "themes": [t.to_metadata_dict() for t in themes],
            }
        )
    else:
        configure_utf8_stdio()
        for theme in themes:
            print(f"{theme.theme_id:<22} | {theme.display_name_zh} ({theme.writing_mode.value})")
    return 0


def run_commercial_pipeline_command(args: argparse.Namespace) -> int:
    """Execute the 12-stage commercial pipeline CLI subcommand."""

    from scribeforge.pipeline.staged_commercial_workflow import (
        StagedWorkflowConfig,
        run_staged_commercial_workflow,
    )

    scan_target = Path(args.scan_target)
    if not scan_target.exists():
        return _emit_error(f"Scan target not found: {scan_target}")

    store_p = Path(args.store) if getattr(args, "store", "") else None
    cfg = StagedWorkflowConfig(
        work_dir=Path(args.work_dir),
        book_title=args.title,
        author=args.author,
        publisher=args.publisher,
        isbn13=args.isbn13,
        language=args.language,
        publication_date=args.publication_date,
        store_path=store_p,
        project_id=args.project_id,
        theme_id=args.theme,
        resume=bool(args.resume),
    )
    try:
        res = run_staged_commercial_workflow([scan_target], cfg)
    except Exception as exc:  # noqa: BLE001
        return _emit_error(f"Commercial pipeline failed: {exc}")
    _emit_json(res.to_dict())
    return 0 if res.overall_status in ("completed", "awaiting_qa_signoff") else 2


def run_project_studio_snapshot_command(args: argparse.Namespace) -> int:
    """Emit real SQLite project studio snapshot JSON."""

    from scribeforge.pipeline.staged_commercial_workflow import (
        build_project_studio_snapshot,
    )

    store_path = Path(args.store_path)
    if not store_path.exists() or not store_path.is_file():
        return _emit_error(f"SQLite store not found: {store_path}")

    try:
        payload = build_project_studio_snapshot(
            store_path,
            project_id=args.project_id,
        )
    except Exception as exc:  # noqa: BLE001
        return _emit_error(f"Failed to load project studio snapshot: {exc}")
    _emit_json(payload)
    return 0


def run_apply_proofing_decision_command(args: argparse.Namespace) -> int:
    """Persist a human proofing decision into SQLiteStore."""

    from scribeforge.pipeline.staged_commercial_workflow import (
        apply_project_proofing_decision,
    )

    store_path = Path(args.store_path)
    if not store_path.exists() or not store_path.is_file():
        return _emit_error(f"SQLite store not found: {store_path}")

    try:
        payload = apply_project_proofing_decision(
            store_path,
            project_id=int(args.project_id),
            page_index=int(args.page_index),
            block_index=int(args.block_index),
            final_text=str(args.final_text),
            rule_id=str(args.rule_id),
            action=str(args.action),
            actor=str(args.actor),
        )
    except Exception as exc:  # noqa: BLE001
        return _emit_error(f"Failed to apply proofing decision: {exc}")
    _emit_json(payload)
    return 0


def run_scan_restore_preview_command(args: argparse.Namespace) -> int:
    """Generate before/after restoration preview PNGs and metrics."""

    from scribeforge.adapters.restoration import RestorationPreset
    from scribeforge.pipeline.staged_commercial_workflow import (
        run_scan_restore_preview,
    )

    image_path = Path(args.image_path)
    if not image_path.exists() or not image_path.is_file():
        return _emit_error(f"Scan image not found: {image_path}")

    raw_prof = str(args.profile).strip().lower()
    preset_map = {
        "balanced": RestorationPreset.AGED_YELLOWED,
        "clean_modern": RestorationPreset.CLEAN_MODERN,
        "aged_yellowed": RestorationPreset.AGED_YELLOWED,
        "bleed_through_heavy": RestorationPreset.BLEED_THROUGH_HEAVY,
        "photocopy_noisy": RestorationPreset.PHOTOCOPY_NOISY,
        "ancient_woodblock": RestorationPreset.ANCIENT_WOODBLOCK,
        "library_stamped": RestorationPreset.LIBRARY_STAMPED,
    }
    preset = preset_map.get(raw_prof, RestorationPreset.AGED_YELLOWED)
    try:
        payload = run_scan_restore_preview(
            image_path,
            Path(args.output_dir),
            preset=preset,
        )
    except Exception as exc:  # noqa: BLE001
        return _emit_error(f"Scan restore preview failed: {exc}")
    _emit_json(payload)
    return 0

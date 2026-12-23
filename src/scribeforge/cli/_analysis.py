"""CLI subcommands for commercial scan audit, layout analysis, preflight, and themes."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image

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

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}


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


def run_scan_audit_command(args: argparse.Namespace) -> int:
    """Execute `scan-audit` on a single scan image or a directory of images."""
    target = Path(args.target)
    if not target.exists():
        print(f"Target not found: {target}", file=sys.stderr)
        return 1

    if target.is_dir():
        image_paths = sorted(
            p for p in target.iterdir() if p.is_file() and p.suffix.lower() in _IMAGE_SUFFIXES
        )
    else:
        image_paths = [target]

    if not image_paths:
        print(f"No supported scan images found in {target}", file=sys.stderr)
        return 1

    results: list[dict[str, object]] = []
    for img_path in image_paths:
        with Image.open(img_path) as raw_img:
            img = raw_img.convert("RGB")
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

    payload: dict[str, object] = {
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
        print(json.dumps(payload, ensure_ascii=False, indent=2))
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
    if not src_path.exists():
        print(f"Input JSON not found: {src_path}", file=sys.stderr)
        return 1

    raw = json.loads(src_path.read_text(encoding="utf-8"))
    page_w = float(raw.get("page_width", 1000.0))
    page_h = float(raw.get("page_height", 1400.0))
    page_num = int(raw.get("page_number", 1))
    explicit_dir_raw = raw.get("writing_direction")
    explicit_dir = WritingDirection(explicit_dir_raw) if explicit_dir_raw else None

    blocks: list[LayoutBlock] = []
    ocr_lines: list[OCRLineRecord] = []
    for idx, item in enumerate(raw.get("blocks", [])):
        bbox_list = item["bbox"]
        bbox = (float(bbox_list[0]), float(bbox_list[1]), float(bbox_list[2]), float(bbox_list[3]))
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
    payload = {
        "layout": layout.to_summary_dict(),
        "noise_audit": noise.to_audit_dict(),
    }
    if getattr(args, "as_json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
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
    if not src_path.exists():
        print(f"Preflight input not found: {src_path}", file=sys.stderr)
        return 1

    raw = json.loads(src_path.read_text(encoding="utf-8"))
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
        for idx, p in enumerate(raw.get("pages", []))
    ]
    meta_raw = raw.get("metadata", {})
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

    report = evaluate_book_preflight(pages, metadata)
    if getattr(args, "format", "json") == "markdown":
        print(report.to_markdown_report())
    else:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))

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
            print(str(exc), file=sys.stderr)
            return 1
        print(css)
        return 0

    themes = list_publishing_themes()
    if getattr(args, "as_json", False):
        print(json.dumps([t.to_metadata_dict() for t in themes], ensure_ascii=False, indent=2))
    else:
        for theme in themes:
            print(f"{theme.theme_id:<22} | {theme.display_name_zh} ({theme.writing_mode.value})")
    return 0

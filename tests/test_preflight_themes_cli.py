"""Tests for commercial publishing preflight, 5 EPUB themes, and analysis CLI commands."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from scribeforge.cli._analysis import (
    register_analysis_parsers,
    run_layout_analyze_command,
    run_preflight_book_command,
    run_scan_audit_command,
    run_themes_list_command,
)
from scribeforge.domain.book_preflight import (
    BookMetadataSnapshot,
    PagePreflightMetrics,
    PreflightGateStatus,
    evaluate_book_preflight,
)
from scribeforge.domain.publishing_themes import (
    ThemeOverrides,
    build_theme_stylesheet,
    get_publishing_theme,
    list_publishing_themes,
    render_theme_preview_html,
)


def test_preflight_pass_grade_a_and_markdown() -> None:
    pages = [
        PagePreflightMetrics(
            page_number=i,
            scan_quality_score=92.0,
            ocr_confidence=0.97,
            dual_engine_disagreement_rate=0.01,
            unresolved_review_items=0,
            layout_confidence=0.95,
            quarantined_noise_lines=1,
            total_lines=30,
        )
        for i in range(1, 15)
    ]
    meta = BookMetadataSnapshot(
        title="江南旧事",
        author="沈从文",
        language="zh-Hans",
        has_cover_image=True,
        chapter_count=4,
        toc_entry_count=4,
        footnote_reference_count=5,
        footnote_linked_count=5,
    )
    report = evaluate_book_preflight(pages, meta)
    assert report.gate_status == PreflightGateStatus.PASS
    assert report.overall_score >= 90.0
    assert report.grade in {"A", "A+"}
    assert report.critical_count == 0
    md = report.to_markdown_report()
    assert "# Commercial Publishing Preflight Report" in md
    assert "`PASS`" in md


def test_preflight_block_and_priority_page_ranking() -> None:
    pages = [
        PagePreflightMetrics(1, scan_quality_score=90.0, ocr_confidence=0.96),
        PagePreflightMetrics(
            2,
            scan_quality_score=42.0,
            ocr_confidence=0.68,
            dual_engine_disagreement_rate=0.35,
            unresolved_review_items=12,
            layout_confidence=0.60,
            has_severe_skew_or_warp=True,
            orphan_footnotes_on_page=3,
        ),
        PagePreflightMetrics(3, scan_quality_score=88.0, ocr_confidence=0.95),
    ]
    meta = BookMetadataSnapshot(
        title="",
        author="",
        language="",
        empty_chapter_count=1,
        toc_anomaly_count=2,
        footnote_reference_count=5,
        footnote_linked_count=1,
    )
    report = evaluate_book_preflight(pages, meta)
    assert report.gate_status == PreflightGateStatus.BLOCK
    assert report.critical_count >= 3
    assert report.priority_pages[0].page_number == 2
    data = report.to_dict()
    assert data["gate_status"] == "block"


def test_preflight_empty_book_blocks() -> None:
    report = evaluate_book_preflight([], BookMetadataSnapshot(title="Test", language="en"))
    assert report.gate_status == PreflightGateStatus.BLOCK
    assert report.overall_score == 0.0


def test_publishing_themes_catalog_css_and_preview() -> None:
    themes = list_publishing_themes()
    assert len(themes) == 5
    for theme in themes:
        css = build_theme_stylesheet(theme.theme_id)
        assert theme.theme_id in css
        assert "table.sf-table" in css
        assert "aside.sf-footnote" in css
        preview = render_theme_preview_html(theme.theme_id)
        assert "<!DOCTYPE html>" in preview

    vertical_css = build_theme_stylesheet(
        "classic-cjk-vertical",
        overrides=ThemeOverrides(base_font_size_em=1.15, line_height=2.1),
    )
    assert "writing-mode: vertical-rl;" in vertical_css
    assert "font-size: 1.15em;" in vertical_css

    western_css = build_theme_stylesheet("classic-western-serif")
    assert "::first-letter" in western_css

    assert get_publishing_theme("eink-minimal").typography.ink_hex == "#000000"
    with pytest.raises(KeyError):
        get_publishing_theme("nonexistent-theme")


def test_cli_analysis_handlers_end_to_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 1. Parser registration
    root = argparse.ArgumentParser()
    sub = root.add_subparsers(dest="command")
    register_analysis_parsers(sub)
    parsed = root.parse_args(["themes-list", "--json"])
    assert parsed.command == "themes-list"

    # 2. themes-list
    rc = run_themes_list_command(argparse.Namespace(export_css="", as_json=True))
    assert rc == 0
    themes_json = json.loads(capsys.readouterr().out)
    assert len(themes_json["themes"]) == 5

    rc_css = run_themes_list_command(
        argparse.Namespace(export_css="modern-cjk-literary", as_json=False)
    )
    assert rc_css == 0
    assert "modern-cjk-literary" in capsys.readouterr().out

    # 3. scan-audit on synthetic scan image
    img_path = tmp_path / "page_001.png"
    img = Image.new("RGB", (600, 800), (250, 248, 242))
    draw = ImageDraw.Draw(img)
    for y in range(100, 700, 36):
        draw.rectangle([80, y, 520, y + 8], fill=(30, 30, 30))
    img.save(img_path)

    rc_scan = run_scan_audit_command(argparse.Namespace(target=str(img_path), as_json=True))
    assert rc_scan == 0
    scan_data = json.loads(capsys.readouterr().out)
    assert scan_data["audited_count"] == 1

    # 4. layout-analyze
    layout_file = tmp_path / "layout.json"
    layout_file.write_text(
        json.dumps(
            {
                "page_number": 1,
                "page_width": 1000,
                "page_height": 1400,
                "blocks": [
                    {"block_id": "b1", "bbox": [80, 180, 460, 400], "text": "Left col"},
                    {"block_id": "b2", "bbox": [540, 180, 920, 400], "text": "Right col"},
                    {
                        "block_id": "wm",
                        "bbox": [100, 1300, 600, 1340],
                        "text": "Digitized by Google",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    rc_layout = run_layout_analyze_command(
        argparse.Namespace(input_json=str(layout_file), interleave_bilingual=False, as_json=True)
    )
    assert rc_layout == 0
    layout_out = json.loads(capsys.readouterr().out)
    assert layout_out["layout"]["column_count"] == 2
    assert layout_out["noise_audit"]["quarantined_count"] == 1

    # 5. preflight-book (--strict returns 2 on BLOCK)
    pf_file = tmp_path / "preflight.json"
    pf_file.write_text(
        json.dumps(
            {"pages": [{"page_number": 1, "scan_quality_score": 40.0}], "metadata": {"title": ""}}
        ),
        encoding="utf-8",
    )
    rc_pf = run_preflight_book_command(
        argparse.Namespace(input_json=str(pf_file), format="json", strict=True)
    )
    assert rc_pf == 2
    pf_out = json.loads(capsys.readouterr().out)
    assert pf_out["gate_status"] == "block"

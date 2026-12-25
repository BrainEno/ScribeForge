"""Real subprocess E2E tests for Commercial Maturity v2 CLI commands (Windows UTF-8 safe)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "scribeforge", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        env=env,
        check=False,
    )


def _create_sample_scan(path: Path) -> Path:
    img = Image.new("RGB", (220, 300), color=(236, 226, 204))
    draw = ImageDraw.Draw(img)
    for y in range(40, 260, 28):
        draw.line([(24, y), (196, y)], fill=(30, 28, 26), width=3)
    img.save(path)
    return path


def _create_sample_blocks_json(path: Path) -> Path:
    payload = {
        "blocks": [
            {
                "page_index": 0,
                "block_id": "p0-h",
                "block_type": "header",
                "text": "第一章 江南旧事",
            },
            {
                "page_index": 0,
                "block_id": "p0-t",
                "block_type": "heading",
                "text": "第一章 江南旧事・日本語テスト",
            },
            {
                "page_index": 0,
                "block_id": "p0-b1",
                "block_type": "body",
                "text": "黑格尔的辨证法与晚清藏书史[1]在运河之畔悄然延续",
                "bbox": [0.1, 0.78, 0.9, 0.92],
            },
            {
                "page_index": 0,
                "block_id": "p0-f",
                "block_type": "footer",
                "text": "1",
            },
            {
                "page_index": 1,
                "block_id": "p1-b0",
                "block_type": "body",
                "text": "直到二十世纪初仍为学者所珍视。",
                "bbox": [0.1, 0.10, 0.9, 0.22],
                "indent_ratio": 0.0,
            },
            {
                "page_index": 1,
                "block_id": "p1-fn",
                "block_type": "footnote",
                "text": "[1] 见《江南书林记》校注本。",
            },
            {
                "page_index": 1,
                "block_id": "p1-f",
                "block_type": "footer",
                "text": "2",
            },
        ]
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_commercial_maturity_cli_end_to_end_utf8(tmp_path: Path) -> None:
    db_path = tmp_path / "studio.db"
    scan_path = _create_sample_scan(tmp_path / "scan_001.png")
    blocks_json = _create_sample_blocks_json(tmp_path / "blocks.json")
    release_dir = tmp_path / "release_out"

    # 1. scan-calibrate -> persists calibration profile into SQLite
    p_cal = _run_cli(
        [
            "scan-calibrate",
            str(scan_path),
            "--presets",
            "clean_modern,aged_yellowed",
            "--db-path",
            str(db_path),
            "--project-id",
            "1",
            "--profile-name",
            "民国石印校准",
            "--json",
        ]
    )
    assert p_cal.returncode == 0, p_cal.stderr
    cal_data = json.loads(p_cal.stdout)
    assert cal_data["schema_version"] == "1.0"
    assert cal_data["persisted_profile"]["profile_name"] == "民国石印校准"

    # 2. book-continuity -> detects cross-page paragraph merge & cross-page footnote
    p_cont = _run_cli(
        [
            "book-continuity",
            "--blocks-json",
            str(blocks_json),
            "--json",
        ]
    )
    assert p_cont.returncode == 0, p_cont.stderr
    cont_data = json.loads(p_cont.stdout)
    assert cont_data["schema_version"] == "1.0"
    assert cont_data["summary"]["paragraph_merge_count"] == 1
    assert cont_data["summary"]["footnote_cross_page_linked"] == 1

    # 3. glossary-manage -> upsert, scan, apply, rollback, export CSV
    p_up = _run_cli(
        [
            "glossary-manage",
            str(db_path),
            "--project-id",
            "1",
            "--action",
            "upsert",
            "--term",
            "辩证法",
            "--aliases",
            "辨证法",
            "--category",
            "concept",
            "--match-mode",
            "cjk_variant",
            "--json",
        ]
    )
    assert p_up.returncode == 0, p_up.stderr
    up_data = json.loads(p_up.stdout)
    assert up_data["term"]["canonical_term"] == "辩证法"

    p_scan = _run_cli(
        [
            "glossary-manage",
            str(db_path),
            "--project-id",
            "1",
            "--action",
            "scan",
            "--blocks-json",
            str(blocks_json),
            "--json",
        ]
    )
    assert p_scan.returncode == 0, p_scan.stderr
    scan_data = json.loads(p_scan.stdout)
    assert scan_data["hits_found"] == 1

    updated_out = tmp_path / "updated_blocks.json"
    p_apply = _run_cli(
        [
            "glossary-manage",
            str(db_path),
            "--project-id",
            "1",
            "--action",
            "apply",
            "--blocks-json",
            str(blocks_json),
            "--updated-blocks-out",
            str(updated_out),
            "--json",
        ]
    )
    assert p_apply.returncode == 0, p_apply.stderr
    apply_data = json.loads(p_apply.stdout)
    assert apply_data["applied_occurrence_count"] == 1
    assert updated_out.exists()
    assert "辩证法" in updated_out.read_text(encoding="utf-8")

    p_exp_csv = _run_cli(
        [
            "glossary-manage",
            str(db_path),
            "--project-id",
            "1",
            "--action",
            "export",
            "--file-path",
            str(tmp_path / "glossary.csv"),
            "--json",
        ]
    )
    assert p_exp_csv.returncode == 0, p_exp_csv.stderr
    assert json.loads(p_exp_csv.stdout)["exported_count"] == 1

    # 4. commercial-export -> builds verified 6-format release bundle + ONIX 3.0 + SQLite record
    p_export = _run_cli(
        [
            "commercial-export",
            "--output-dir",
            str(release_dir),
            "--title",
            "江南旧事・精校版",
            "--authors",
            "周作人",
            "--theme",
            "modern-cjk-literary",
            "--trim-size",
            "A5",
            "--formats",
            "epub3,pdf_print,html5,docx,mobi,markdown",
            "--blocks-json",
            str(blocks_json),
            "--db-path",
            str(db_path),
            "--project-id",
            "1",
            "--pdf-dpi",
            "96",
            "--json",
        ]
    )
    assert p_export.returncode == 0, p_export.stderr
    exp_data = json.loads(p_export.stdout)
    assert exp_data["schema_version"] == "1.0"
    assert exp_data["verification"]["valid"] is True
    assert len(exp_data["artifacts"]) == 6

    # 5. commercial-dashboard -> aggregates live SQLite + continuity maturity score
    p_dash = _run_cli(
        [
            "commercial-dashboard",
            str(db_path),
            "--project-id",
            "1",
            "--blocks-json",
            str(blocks_json),
            "--json",
        ]
    )
    assert p_dash.returncode == 0, p_dash.stderr
    dash_data = json.loads(p_dash.stdout)
    assert dash_data["schema_version"] == "1.0"
    assert dash_data["overall_maturity_score"] == 100.0
    assert dash_data["commercial_state"]["release_bundle_count"] == 1
    assert dash_data["commercial_state"]["glossary_term_count"] == 1


def test_commercial_maturity_cli_error_exit_codes(tmp_path: Path) -> None:
    p1 = _run_cli(["scan-calibrate", str(tmp_path / "does_not_exist.png"), "--json"])
    assert p1.returncode != 0
    assert p1.stdout.strip() == ""
    assert "error:" in p1.stderr.lower()

    p2 = _run_cli(["book-continuity", "--json"])
    assert p2.returncode != 0
    assert p2.stdout.strip() == ""


def test_batch_ops_cli_triage_find_replace_and_velocity(tmp_path: Path) -> None:
    blocks_file = tmp_path / "large_book_blocks.json"
    blocks = [
        {
            "page_index": 1,
            "block_id": "p1_b1",
            "chapter_title": "第一章 导论",
            "text": "克尔凯廓尔在1843年出版了《非此即彼》。",
            "confidence": 0.62,
            "reviewed": False,
            "has_glossary_hit": True,
            "has_continuity_seam": False,
        },
        {
            "page_index": 2,
            "block_id": "p2_b1",
            "chapter_title": "第一章 导论",
            "text": "克尔凯廓尔的思想深刻影响了存在主义。",
            "confidence": 0.96,
            "reviewed": True,
            "has_glossary_hit": False,
            "has_continuity_seam": True,
        },
    ]
    blocks_file.write_text(json.dumps(blocks, ensure_ascii=False), encoding="utf-8")

    # 1. triage
    triage_proc = _run_cli(
        [
            "batch-ops",
            "--action",
            "triage",
            "--blocks-json",
            str(blocks_file),
            "--json",
        ]
    )
    assert triage_proc.returncode == 0, triage_proc.stderr
    triage = json.loads(triage_proc.stdout)
    assert triage["schema_version"] == "1.0"
    assert triage["action"] == "triage"
    assert triage["unreviewed_blocks"] == 1
    assert len(triage["sprints"]) >= 1

    # 2. find-replace dry-run + apply
    updated_out = tmp_path / "updated_blocks.json"
    applied_proc = _run_cli(
        [
            "batch-ops",
            "--action",
            "find-replace",
            "--blocks-json",
            str(blocks_file),
            "--pattern",
            "克尔凯廓尔",
            "--replacement",
            "克尔凯郭尔",
            "--apply",
            "--updated-blocks-out",
            str(updated_out),
            "--json",
        ]
    )
    assert applied_proc.returncode == 0, applied_proc.stderr
    applied = json.loads(applied_proc.stdout)
    assert applied["schema_version"] == "1.0"
    assert applied["total_replacements"] == 2
    assert applied["dry_run"] is False
    assert updated_out.exists()
    assert "克尔凯郭尔" in updated_out.read_text(encoding="utf-8")

    # 3. velocity
    velocity_proc = _run_cli(
        [
            "batch-ops",
            "--action",
            "velocity",
            "--blocks-json",
            str(blocks_file),
            "--elapsed-hours",
            "0.5",
            "--json",
        ]
    )
    assert velocity_proc.returncode == 0, velocity_proc.stderr
    velocity = json.loads(velocity_proc.stdout)
    assert velocity["schema_version"] == "1.0"
    assert velocity["total_blocks"] == 2
    assert velocity["reviewed_blocks"] == 1
    assert velocity["overall_completion_pct"] == 50.0

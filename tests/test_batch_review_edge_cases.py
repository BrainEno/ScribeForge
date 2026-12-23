"""Additional edge-case & coverage tests for batch review, GPU advisor, and mirrors."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from scribeforge.cli import EXIT_FATAL, EXIT_OK, run
from scribeforge.domain.batch_review import (
    BatchActionKind,
    BatchFilterCriteria,
    BatchReviewItem,
    BatchUndoStack,
    FindReplaceSpec,
    build_batch_decision_plan,
    filter_review_items,
    preview_find_replace,
    summarize_book_progress,
)
from scribeforge.runtime.gpu_advisor import (
    GpuDeviceInfo,
    HardwareSnapshot,
    probe_local_hardware,
    recommend_acceleration,
)
from scribeforge.runtime.mirror_config import (
    get_mirror_preset,
    inspect_offline_model_bundle,
)


def test_batch_review_edge_cases_and_defer_action() -> None:
    items = [
        BatchReviewItem(
            item_key="p0-0",
            page_index=0,
            pair_index=0,
            primary_text="",
            secondary_text="次引擎文本",
            vlm_text=None,
            risk_level="low",
            confidence=0.95,
        ),
        BatchReviewItem(
            item_key="p1-0",
            page_index=1,
            pair_index=0,
            primary_text="Word word",
            secondary_text="Word word",
            risk_level="medium",
            confidence=0.60,
        ),
    ]

    # Empty primary_text is skipped safely on ACCEPT_PRIMARY
    plan_primary = build_batch_decision_plan(items, {"p0-0"}, action=BatchActionKind.ACCEPT_PRIMARY)
    assert plan_primary.applied_count == 0
    assert plan_primary.skipped_count == 1

    # DEFER marks item without mutating text
    plan_defer = build_batch_decision_plan(items, {"p1-0"}, action=BatchActionKind.DEFER)
    assert plan_defer.applied_count == 1

    # Case-insensitive & whole-word find/replace
    preview = preview_find_replace(
        items,
        FindReplaceSpec(
            pattern="word",
            replacement="term",
            case_sensitive=False,
            whole_word=True,
        ),
    )
    assert preview.matched_items == 1
    assert preview.total_replacements == 2
    assert preview.matches[0].after_text == "term term"

    # Selective key inclusion in to_decision_plan
    empty_plan = preview.to_decision_plan(include_keys={"non-existent"})
    assert empty_plan.applied_count == 0

    # Undo stack ignores no-op plans and rejects invalid max_depth
    stack = BatchUndoStack(max_depth=3)
    stack.push(empty_plan)
    assert stack.undo_depth == 0
    assert stack.pop_redo() is None

    with pytest.raises(ValueError, match="max_depth"):
        BatchUndoStack(max_depth=0)

    # Confidence bounds filtering
    low_only = filter_review_items(
        items, BatchFilterCriteria(min_confidence=0.5, max_confidence=0.7)
    )
    assert [i.item_key for i in low_only] == ["p1-0"]

    # Empty book progress
    empty_progress = summarize_book_progress([], total_pages=0)
    assert empty_progress.completion_ratio == 1.0
    assert empty_progress.pages == ()


def test_gpu_advisor_compact_vram_and_local_probe(tmp_path: Path) -> None:
    snap_compact = HardwareSnapshot(
        os_name="windows",
        arch="x86_64",
        cpu_cores=8,
        ram_mb=16384,
        free_disk_mb=20000,
        gpus=(GpuDeviceInfo("NVIDIA GeForce MX450", "nvidia", vram_mb=2048),),
    )
    rec = recommend_acceleration(snap_compact)
    assert rec.backend_mode == "cuda"
    assert rec.tier == "compact"

    local = probe_local_hardware(str(tmp_path))
    assert local.cpu_cores >= 1
    assert local.os_name in {"windows", "macos", "linux"}
    assert "os_name" in local.to_dict()


def test_mirror_cli_text_mode_and_errors(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Unknown mirror preset"):
        get_mirror_preset("mars")

    # Non-directory file fails offline bundle check
    not_a_dir = tmp_path / "file.txt"
    not_a_dir.write_text("hello", encoding="utf-8")
    report = inspect_offline_model_bundle(not_a_dir)
    assert report.valid is False

    # Text-mode CLI output for runtime-advisor and runtime-mirrors
    out_text = io.StringIO()
    assert run(["runtime-advisor", "--runtime-root", str(tmp_path)], stdout=out_text) == EXIT_OK
    assert "Backend mode:" in out_text.getvalue()

    out_m = io.StringIO()
    assert run(["runtime-mirrors", "--runtime-root", str(tmp_path)], stdout=out_m) == EXIT_OK
    assert "Active mirror preset:" in out_m.getvalue()

    # Invalid custom URL returns EXIT_FATAL
    out_bad = io.StringIO()
    code_bad = run(
        [
            "runtime-mirrors",
            "--runtime-root",
            str(tmp_path),
            "--preset",
            "custom",
            "--pypi-url",
            "ftp://invalid.example.com/simple",
            "--json",
        ],
        stdout=out_bad,
    )
    assert code_bad == EXIT_FATAL

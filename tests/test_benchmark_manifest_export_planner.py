"""Comprehensive tests for benchmark harness, incremental manifest, and export planner."""

from __future__ import annotations

from pathlib import Path

from scribeforge.domain.book_benchmark_harness import (
    compute_cer,
    compute_punctuation_f1,
    compute_reading_order_accuracy,
    compute_set_f1,
    compute_wer,
    evaluate_book_benchmark,
)
from scribeforge.domain.multiformat_export_planner import (
    ExportFormat,
    ExportTargetSpec,
    PrintTrimSize,
    plan_multiformat_export,
)
from scribeforge.domain.project_workspace_manifest import (
    STAGE_ORDER,
    PipelineStage,
    ProjectWorkspaceManifest,
    compute_stage_config_hash,
    mark_stage_completed,
    plan_incremental_resume,
)


def test_benchmark_metrics_and_scorecard() -> None:
    assert compute_cer("江南旧事", "江南旧事") == 0.0
    assert 0.0 < compute_cer("江南旧事", "江南旧亊") <= 0.3
    assert compute_wer("The old book", "The old book") == 0.0
    assert compute_punctuation_f1("你好，世界！", "你好，世界！") == 1.0
    assert compute_reading_order_accuracy(["a", "b", "c"], ["a", "b", "c"]) == 1.0
    assert compute_reading_order_accuracy(["a", "b", "c"], ["c", "b", "a"]) == 0.0
    assert compute_set_f1([("1", "fn1")], [("1", "fn1")]) == 1.0

    report = evaluate_book_benchmark(
        "republic_anthology_1934",
        [
            (1, "第一章 江南旧事。", "第一章 江南旧事。", ["h1", "p1"], ["h1", "p1"]),
            (2, "窗外下着细雨。", "窗外下着细雨。", ["p2", "p3"], ["p2", "p3"]),
        ],
        expected_footnotes=[("1", "fn1")],
        predicted_footnotes=[("1", "fn1")],
        expected_table_cells=[("0", "0", "Year")],
        predicted_table_cells=[("0", "0", "Year")],
    )
    assert report.composite_accuracy_score == 100.0
    assert "republic_anthology_1934" in report.to_markdown_table()
    assert report.to_dict()["page_count"] == 2


def test_project_manifest_incremental_resume_and_persistence(tmp_path: Path) -> None:
    manifest = ProjectWorkspaceManifest(
        schema_version=1,
        project_id="proj_001",
        book_title="江南旧事",
        source_sha256="abc123",
        total_pages=120,
        active_profile_id="republic-lead-type",
        active_theme_id="modern-cjk-literary",
    )
    hashes = {
        stage: compute_stage_config_hash({"stage": stage.value, "v": 1}) for stage in STAGE_ORDER
    }

    for stage in STAGE_ORDER[:4]:
        manifest = mark_stage_completed(manifest, stage, hashes[stage], completed_pages=[1, 2, 3])

    assert manifest.completion_ratio() == 0.5

    # Save and reload round-trip
    manifest_file = tmp_path / "manifest.json"
    manifest.save(manifest_file)
    reloaded = ProjectWorkspaceManifest.load(manifest_file)
    assert reloaded.project_id == "proj_001"
    assert reloaded.completion_ratio() == 0.5

    # Resume with unchanged hashes skips first 4 stages
    plan_same = plan_incremental_resume(reloaded, hashes)
    assert len(plan_same.reusable_stages) == 4
    assert plan_same.stages_to_run == STAGE_ORDER[4:]

    # Tweaking RESTORE_AND_DEWARP config invalidates from RESTORE_AND_DEWARP onward
    changed_hashes = dict(hashes)
    changed_hashes[PipelineStage.RESTORE_AND_DEWARP] = compute_stage_config_hash(
        {"sauvola_k": 0.30}
    )
    plan_changed = plan_incremental_resume(reloaded, changed_hashes)
    assert plan_changed.reusable_stages == (PipelineStage.INGEST, PipelineStage.SPREAD_SPLIT)
    assert plan_changed.stages_to_run[0] == PipelineStage.RESTORE_AND_DEWARP


def test_multiformat_export_planner() -> None:
    plan = plan_multiformat_export(
        book_title="古籍诗选",
        page_count=88,
        requested_targets=[
            ExportTargetSpec(
                ExportFormat.EPUB3,
                "book.epub",
                theme_id="classic-cjk-vertical",
                include_back_index=True,
            ),
            ExportTargetSpec(
                ExportFormat.PDF_PRINT, "book_print.pdf", trim_size=PrintTrimSize.A5_CJK
            ),
            ExportTargetSpec(ExportFormat.MARKDOWN, "book.md", theme_id="classic-cjk-vertical"),
        ],
        has_tables=True,
        has_poetry=True,
    )
    assert len(plan.targets) == 3
    assert "append_back_of_book_index" in plan.targets[0].estimated_steps
    assert any("vertical-rl" in w for w in plan.targets[2].warnings)
    assert plan.to_dict()["target_count"] == 3

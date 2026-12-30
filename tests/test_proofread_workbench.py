"""Tests for Sigil-style Dry-Run ReplaceAll, rollback, char report & proofread CLI (#320, #330)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scribeforge.cli import main
from scribeforge.delivery.sfbundle import BundleMetadata, export_sfbundle, restore_sfbundle
from scribeforge.domain.content import LineRole, VerifiedBook, VerifiedChapter, VerifiedPage
from scribeforge.domain.proofread_batch import (
    apply_replace_plan,
    build_book_character_report,
    build_dry_run_replace_plan,
    build_heading_normalization_plan,
    compute_book_text_digest,
    rollback_replace_batch,
)
from scribeforge.pipeline.proofread_workbench import (
    HistoryCorruptionError,
    _history_path_for,
    apply_replace_on_bundle,
    load_rollback_history,
    normalize_headings_on_bundle,
    preview_replace_on_bundle_or_store,
    rollback_bundle_batch,
    scan_bundle_or_store,
)


def _sample_book() -> VerifiedBook:
    p1 = VerifiedPage(
        page_index=1,
        printed_label="1",
        lines=(
            "第  一  章  码头",
            "本尼·普鲁费思走在诺福克街头，普鲁费思回头看了一眼。",
            "他说:“今晚风真大。9",
            "注1：普鲁费思在本书中多次出现。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.BODY,
            LineRole.BODY,
            LineRole.FOOTNOTE,
        ),
    )
    p2 = VerifiedPage(
        page_index=2,
        printed_label="2",
        lines=(
            "第  二  章  酒吧",
            "普鲁费思推开了水手之墓酒吧的木门—里面灯光昏暗。",
            "桌上放着一台老旧的1955年收音机和一张字迹模糊的A字条。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.BODY,
            LineRole.BODY,
        ),
    )
    return VerifiedBook(
        title="V. 校对测试本",
        pages=(p1, p2),
        chapters=(
            VerifiedChapter(title="第  一  章  码头", level=1, page_index=1, printed_page="1"),
            VerifiedChapter(title="第  二  章  酒吧", level=1, page_index=2, printed_page="2"),
        ),
    )


class TestDryRunReplacePlanAndApply:
    def test_plain_text_preview_and_selective_apply_with_rollback(self) -> None:
        book = _sample_book()
        original_digest = compute_book_text_digest(book)

        plan = build_dry_run_replace_plan(book, "普鲁费思", "普鲁费恩")
        assert plan.match_count == 4
        assert plan.affected_page_count == 2
        assert plan.source_digest == original_digest
        assert len({m.match_id for m in plan.matches}) == 4

        # Verify context preview fields on first line (two matches on same line!)
        first_two = [m for m in plan.matches if m.page_index == 1 and m.line_index == 1]
        assert len(first_two) == 2
        assert first_two[0].matched_text == "普鲁费思"
        assert first_two[0].replacement_text == "普鲁费恩"
        assert "普鲁费恩" in first_two[0].line_after

        # Apply ONLY body matches by excluding the footnote match
        footnote_ids = [m.match_id for m in plan.matches if m.role == LineRole.FOOTNOTE.value]
        assert len(footnote_ids) == 1
        applied = apply_replace_plan(book, plan, excluded_match_ids=footnote_ids)

        assert applied.rollback.applied_count == 3
        assert applied.skipped_match_ids == tuple(footnote_ids)
        # Original book must remain completely untouched
        assert compute_book_text_digest(book) == original_digest
        # Updated book has 3 replacements applied, footnote untouched
        assert "普鲁费恩" in applied.updated_book.pages[0].lines[1]
        assert "普鲁费思" not in applied.updated_book.pages[0].lines[1]
        assert "普鲁费思" in applied.updated_book.pages[0].lines[3]
        assert "普鲁费恩" in applied.updated_book.pages[1].lines[1]

        # Atomic rollback restores exact original digest and content
        reverted = rollback_replace_batch(applied.updated_book, applied.rollback)
        assert compute_book_text_digest(reverted) == original_digest
        assert reverted.pages[0].lines == book.pages[0].lines
        assert reverted.pages[1].lines == book.pages[1].lines

    def test_scope_filtering_and_regex_capture_groups(self) -> None:
        book = _sample_book()
        plan = build_dry_run_replace_plan(
            book,
            r"第\s+([一二])\s+章\s+(\S+)",
            r"第\1章 \2",
            is_regex=True,
            scopes=(LineRole.HEADING,),
        )
        assert plan.match_count == 2
        assert all(m.role == LineRole.HEADING.value for m in plan.matches)
        applied = apply_replace_plan(book, plan)
        assert applied.updated_book.pages[0].lines[0] == "第一章 码头"
        assert applied.updated_book.pages[1].lines[0] == "第二章 酒吧"

    def test_case_insensitive_search_and_max_matches_truncation(self) -> None:
        book = VerifiedBook(
            title="Case Test",
            pages=(
                VerifiedPage(
                    page_index=1,
                    lines=("Alpha alpha ALPHA aLpHa",),
                    line_roles=(LineRole.BODY,),
                ),
            ),
        )
        plan = build_dry_run_replace_plan(
            book,
            "alpha",
            "Beta",
            case_sensitive=False,
            max_matches=2,
        )
        assert plan.match_count == 2
        assert plan.truncated is True
        applied = apply_replace_plan(book, plan)
        assert applied.updated_book.pages[0].lines[0] == "Beta Beta ALPHA aLpHa"

    def test_rejects_empty_pattern_invalid_regex_and_zero_length_matches(self) -> None:
        book = _sample_book()
        with pytest.raises(ValueError, match="empty"):
            build_dry_run_replace_plan(book, "", "x")
        with pytest.raises(ValueError, match="(?i)invalid regular expression"):
            build_dry_run_replace_plan(book, "[unclosed", "x", is_regex=True)
        with pytest.raises(ValueError, match="zero-length"):
            build_dry_run_replace_plan(book, "^", "x", is_regex=True)
        with pytest.raises(ValueError, match="zero-length"):
            build_dry_run_replace_plan(book, "a*", "x", is_regex=True)

    def test_optimistic_lock_rejects_stale_plan_and_stale_rollback(self) -> None:
        book = _sample_book()
        plan = build_dry_run_replace_plan(book, "普鲁费思", "普鲁费恩")
        applied = apply_replace_plan(book, plan)

        # Re-applying the stale plan against the mutated book must fail!
        with pytest.raises(ValueError, match="digest mismatch"):
            apply_replace_plan(applied.updated_book, plan)

        # Applying a second edit then trying to rollback the first batch out-of-order must fail!
        plan2 = build_dry_run_replace_plan(applied.updated_book, "酒吧", "酒馆")
        applied2 = apply_replace_plan(applied.updated_book, plan2)
        with pytest.raises(ValueError, match="rollback rejected"):
            rollback_replace_batch(applied2.updated_book, applied.rollback)

        # Rolling back in LIFO order succeeds cleanly
        after_r2 = rollback_replace_batch(applied2.updated_book, applied2.rollback)
        after_r1 = rollback_replace_batch(after_r2, applied.rollback)
        assert compute_book_text_digest(after_r1) == compute_book_text_digest(book)

    def test_heading_normalization_plan_updates_headings_and_chapters(self) -> None:
        book = _sample_book()
        plan = build_heading_normalization_plan(book)
        assert plan.match_count == 2
        applied = apply_replace_plan(book, plan)
        assert applied.updated_book.pages[0].lines[0] == "第一章 码头"
        assert applied.updated_book.pages[1].lines[0] == "第二章 酒吧"


class TestBookCharacterReport:
    def test_computes_frequencies_rare_chars_scannos_and_typography(self) -> None:
        book = _sample_book()
        report = build_book_character_report(book, top_limit=10, rare_max_count=1)
        assert report.book_title == "V. 校对测试本"
        assert report.total_pages == 2
        assert report.total_lines == 7
        assert report.total_chars > 50
        assert report.unique_chars > 20
        assert report.script_counts["cjk"] > 0
        assert len(report.top_characters) <= 10
        assert len(report.rare_characters) > 0
        assert all(entry.count <= 1 for entry in report.rare_characters)
        # Integrated typography audit should catch colon, quote 9, dash, and 2 headings
        assert report.typography_audit.summary.total_findings >= 4
        # Should detect scanno suspicions or mixed script noise
        assert isinstance(report.scanno_suspicions, tuple)
        payload = report.to_dict()
        assert payload["book_digest"] == compute_book_text_digest(book)
        assert "typography_audit" in payload


class TestProofreadWorkbenchAndCliEndToEnd:
    def test_workbench_bundle_workflow_and_history_persistence(self, tmp_path: Path) -> None:
        bundle_path = tmp_path / "novel.sfbundle"
        export_sfbundle(
            _sample_book(),
            bundle_path,
            metadata=BundleMetadata(title="V. 校对测试本", author="托马斯·品钦"),
        )

        # 1. Scan
        report = scan_bundle_or_store(bundle_path=bundle_path)
        assert report.total_pages == 2
        assert report.typography_audit.summary.heading_normalization_count == 2

        # 2. Preview
        plan = preview_replace_on_bundle_or_store("普鲁费思", "普鲁费恩", bundle_path=bundle_path)
        assert plan.match_count == 4

        # 3. Apply in-place
        batch = apply_replace_on_bundle(bundle_path, "普鲁费思", "普鲁费恩")
        assert batch.rollback.applied_count == 4
        restored = restore_sfbundle(bundle_path)
        assert "普鲁费思" not in restored.book.pages[0].lines[1]
        assert "普鲁费恩" in restored.book.pages[0].lines[1]

        history = load_rollback_history(bundle_path)
        assert len(history) == 1
        assert history[0].reverted is False

        # 4. Normalize headings
        h_plan, h_batch = normalize_headings_on_bundle(bundle_path, apply_changes=True)
        assert h_plan.match_count == 2
        assert h_batch is not None
        assert restore_sfbundle(bundle_path).book.pages[0].lines[0] == "第一章 码头"

        # 5. Rollback heading normalization, then rollback name replacement
        rollback_bundle_batch(bundle_path, h_batch.rollback.batch_id)
        rollback_bundle_batch(bundle_path, batch.rollback.batch_id)
        final_restored = restore_sfbundle(bundle_path)
        assert final_restored.book.pages[0].lines[0] == "第  一  章  码头"
        assert "普鲁费思" in final_restored.book.pages[0].lines[1]
        assert all(entry.reverted for entry in load_rollback_history(bundle_path))

    def test_cli_proofread_subcommands_json_and_text(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        bundle_path = tmp_path / "cli_book.sfbundle"
        export_sfbundle(_sample_book(), bundle_path)

        # proofread scan --json
        code = main(["proofread", "scan", "--bundle", str(bundle_path), "--json"])
        assert code == 0
        scan_data = json.loads(capsys.readouterr().out)
        assert scan_data["total_pages"] == 2
        assert scan_data["typography_audit"]["summary"]["total_findings"] >= 4

        # proofread replace-preview --json
        code = main(
            [
                "proofread",
                "replace-preview",
                "--bundle",
                str(bundle_path),
                "--pattern",
                "普鲁费思",
                "--replacement",
                "普鲁费恩",
                "--json",
            ]
        )
        assert code == 0
        preview_data = json.loads(capsys.readouterr().out)
        assert preview_data["match_count"] == 4
        first_id = preview_data["matches"][0]["match_id"]

        # proofread replace-apply --select <first_id> --json
        code = main(
            [
                "proofread",
                "replace-apply",
                "--bundle",
                str(bundle_path),
                "--pattern",
                "普鲁费思",
                "--replacement",
                "普鲁费恩",
                "--include-id",
                first_id,
                "--json",
            ]
        )
        assert code == 0
        apply_data = json.loads(capsys.readouterr().out)
        assert apply_data["applied_count"] == 1
        batch_id = apply_data["batch_id"]

        # proofread replace-rollback --batch-id <batch_id> --json
        code = main(
            [
                "proofread",
                "replace-rollback",
                "--bundle",
                str(bundle_path),
                "--batch-id",
                batch_id,
                "--json",
            ]
        )
        assert code == 0
        rb_data = json.loads(capsys.readouterr().out)
        assert rb_data["status"] == "reverted"
        assert rb_data["batch_id"] == batch_id

        # proofread normalize-headings --apply (human text mode)
        code = main(
            [
                "proofread",
                "normalize-headings",
                "--bundle",
                str(bundle_path),
                "--apply",
            ]
        )
        assert code == 0
        text_out = capsys.readouterr().out
        assert "Normalized" in text_out or "第一章" in text_out or "applied" in text_out.lower()

    def test_three_sequential_batches_lifo_rollback_restart_and_manual_edit_guard(
        self, tmp_path: Path
    ) -> None:
        bundle_path = tmp_path / "中文 书稿" / "book_v1.sfbundle"
        export_sfbundle(_sample_book(), bundle_path)
        initial_digest = compute_book_text_digest(restore_sfbundle(bundle_path).book)

        # Apply 3 sequential batches
        b1 = apply_replace_on_bundle(bundle_path, "普鲁费思", "普鲁费恩")
        b2 = apply_replace_on_bundle(bundle_path, "酒吧", "酒馆")
        b3 = apply_replace_on_bundle(bundle_path, "码头", "港口")
        assert len({b1.rollback.batch_id, b2.rollback.batch_id, b3.rollback.batch_id}) == 3

        # Simulate process restart: re-load history purely from disk
        disk_history = load_rollback_history(bundle_path)
        assert [entry.record.batch_id for entry in disk_history] == [
            b1.rollback.batch_id,
            b2.rollback.batch_id,
            b3.rollback.batch_id,
        ]

        # Trying to roll back the 2nd batch out-of-order MUST fail and keep bundle intact
        bytes_before_bad_rb = bundle_path.read_bytes()
        with pytest.raises(ValueError, match="rollback rejected"):
            rollback_bundle_batch(bundle_path, b2.rollback.batch_id)
        assert bundle_path.read_bytes() == bytes_before_bad_rb

        # Optimistic lock: preview digest then simulate a manual edit before apply -> rejected
        preview = preview_replace_on_bundle_or_store("港口", "船坞", bundle_path=bundle_path)
        current_restored = restore_sfbundle(bundle_path)
        # Manually edit bundle
        manual_book = VerifiedBook(
            title=current_restored.book.title,
            pages=(
                VerifiedPage(
                    page_index=1,
                    printed_label="1",
                    lines=("手动修改过的第一行",) + current_restored.book.pages[0].lines[1:],
                    line_roles=current_restored.book.pages[0].line_roles,
                ),
                current_restored.book.pages[1],
            ),
            chapters=current_restored.book.chapters,
        )
        export_sfbundle(manual_book, bundle_path, metadata=current_restored.metadata)

        # Apply with stale expected_digest must be rejected
        with pytest.raises(ValueError, match="modified after preview"):
            apply_replace_on_bundle(
                bundle_path,
                "港口",
                "船坞",
                expected_digest=preview.source_digest,
            )

        # Rollback after manual edit must also be rejected cleanly
        with pytest.raises(ValueError, match="rollback rejected"):
            rollback_bundle_batch(bundle_path, b3.rollback.batch_id)

        # Restore pre-manual-edit bytes and verify full 3-batch LIFO rollback succeeds
        bundle_path.write_bytes(bytes_before_bad_rb)
        rollback_bundle_batch(bundle_path, b3.rollback.batch_id)
        rollback_bundle_batch(bundle_path, b2.rollback.batch_id)
        rollback_bundle_batch(bundle_path, b1.rollback.batch_id)
        assert compute_book_text_digest(restore_sfbundle(bundle_path).book) == initial_digest

    def test_corrupted_history_and_write_interruption_never_damage_bundle_and_isolation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import scribeforge.pipeline.proofread_workbench as wb_mod

        # 1. Corrupted rollback history file must fail BEFORE touching the bundle
        bundle_a = tmp_path / "book_a.sfbundle"
        bundle_b = tmp_path / "book_b.sfbundle"
        export_sfbundle(_sample_book(), bundle_a)
        export_sfbundle(_sample_book(), bundle_b)
        orig_a_bytes = bundle_a.read_bytes()

        hist_a = _history_path_for(bundle_a)
        hist_a.write_text("{corrupted json!!!", encoding="utf-8")
        with pytest.raises(HistoryCorruptionError):
            apply_replace_on_bundle(bundle_a, "普鲁费思", "普鲁费恩")
        assert bundle_a.read_bytes() == orig_a_bytes

        # 2. Bundle isolation: bundle_b is completely unaffected by bundle_a's corrupted history
        b_batch = apply_replace_on_bundle(bundle_b, "普鲁费思", "普鲁费恩")
        assert b_batch.rollback.applied_count == 4
        assert len(load_rollback_history(bundle_b)) == 1
        assert _history_path_for(bundle_a) != _history_path_for(bundle_b)

        # 3. Write interruption during history save restores original bundle bytes atomically
        orig_b_bytes = bundle_b.read_bytes()

        def fail_history_save(*_args: object, **_kwargs: object) -> Path:
            raise OSError("simulated power loss during history write")

        monkeypatch.setattr(wb_mod, "save_rollback_history", fail_history_save)
        with pytest.raises(OSError, match="simulated power loss"):
            apply_replace_on_bundle(bundle_b, "酒吧", "酒馆")
        assert bundle_b.read_bytes() == orig_b_bytes

    def test_cli_proofread_expected_digest_and_error_exit_codes(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        bundle_path = tmp_path / "err_test.sfbundle"
        export_sfbundle(_sample_book(), bundle_path)

        # Wrong expected_digest returns EXIT_FATAL (non-zero) and writes error to stderr
        code = main(
            [
                "proofread",
                "replace-apply",
                "--bundle",
                str(bundle_path),
                "--pattern",
                "普鲁费思",
                "--replacement",
                "普鲁费恩",
                "--expected-digest",
                "0" * 64,
            ]
        )
        assert code != 0
        captured = capsys.readouterr()
        assert "modified after preview" in captured.err
        assert captured.out == ""

        # Missing bundle returns non-zero with clean stderr error
        code2 = main(["proofread", "scan", "--bundle", str(tmp_path / "missing.sfbundle")])
        assert code2 != 0
        assert capsys.readouterr().err.strip() != ""

    def test_cli_proofread_history_lists_applied_and_reverted_batches(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        bundle_path = tmp_path / "history_test.sfbundle"
        export_sfbundle(_sample_book(), bundle_path)

        # 1. Empty history before any replacements
        assert main(["proofread", "history", "--bundle", str(bundle_path), "--json"]) == 0
        empty_payload = json.loads(capsys.readouterr().out)
        assert empty_payload["count"] == 0
        assert empty_payload["entries"] == []

        # 2. Apply a replacement batch and inspect history
        batch = apply_replace_on_bundle(bundle_path, "普鲁费思", "普鲁费恩")
        assert main(["proofread", "history", "--bundle", str(bundle_path), "--json"]) == 0
        after_apply = json.loads(capsys.readouterr().out)
        assert after_apply["count"] == 1
        entry = after_apply["entries"][0]
        assert entry["reverted"] is False
        assert entry["record"]["batch_id"] == batch.rollback.batch_id
        assert entry["record"]["applied_count"] == 4

        # 3. Roll back the batch and verify history marks it reverted
        rollback_bundle_batch(bundle_path, batch.rollback.batch_id)
        assert main(["proofread", "history", "--bundle", str(bundle_path), "--json"]) == 0
        after_rb = json.loads(capsys.readouterr().out)
        assert after_rb["count"] == 1
        assert after_rb["entries"][0]["reverted"] is True
        assert after_rb["entries"][0]["reverted_at"] is not None

        # 4. Duplicate rollback of an already-reverted batch fails cleanly via CLI
        dup_code = main(
            [
                "proofread",
                "replace-rollback",
                "--bundle",
                str(bundle_path),
                "--batch-id",
                batch.rollback.batch_id,
            ]
        )
        assert dup_code != 0
        assert "already been reverted" in capsys.readouterr().err

    def test_cli_proofread_cjk_space_path_corrupted_history_and_corrupted_store(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # CJK + spaces directory path round-trip
        cjk_dir = tmp_path / "中文 书库 目录"
        cjk_dir.mkdir(parents=True)
        bundle_path = cjk_dir / "V. 珍藏本 01.sfbundle"
        export_sfbundle(_sample_book(), bundle_path)

        assert main(["proofread", "scan", "--bundle", str(bundle_path), "--json"]) == 0
        scan_payload = json.loads(capsys.readouterr().out)
        assert scan_payload["total_pages"] == 2

        # Corrupted rollback history sidecar returns EXIT_FATAL cleanly without crashing
        hist_path = _history_path_for(bundle_path)
        hist_path.write_text("{corrupted json", encoding="utf-8")
        bad_hist_code = main(["proofread", "history", "--bundle", str(bundle_path), "--json"])
        assert bad_hist_code != 0
        assert "corrupted rollback history" in capsys.readouterr().err

        # Corrupted SQLite store returns EXIT_FATAL cleanly (sqlite3.Error handled)
        bad_store = tmp_path / "corrupt_store"
        bad_store.mkdir()
        (bad_store / "project.sqlite3").write_bytes(b"not a valid sqlite database")
        bad_store_code = main(["proofread", "scan", "--store", str(bad_store), "--json"])
        assert bad_store_code != 0
        assert capsys.readouterr().err.strip() != ""

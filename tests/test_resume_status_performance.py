"""Regression tests for batched decision lookup and fast status timing summary."""

from __future__ import annotations

from pathlib import Path

import pytest

from scribeforge.cli._format import _project_timing_summary
from scribeforge.domain.alignment import AlignmentStatus, LineAlignment, PageAlignment
from scribeforge.domain.jobs import JobStage
from scribeforge.domain.ocr import BoundingBox, OCRLine, PageOCRResult
from scribeforge.domain.risk import PairRisk, RiskReason
from scribeforge.processing_report import build_processing_report
from scribeforge.storage.sqlite import SQLiteStore


def _make_ocr(engine: str, texts: tuple[str, ...]) -> PageOCRResult:
    return PageOCRResult(
        engine=engine,
        engine_version="1.0",
        page_index=0,
        lines=tuple(
            OCRLine(
                text=text,
                box=BoundingBox(0.0, idx * 0.1, 0.5, 0.05),
                confidence=0.95,
            )
            for idx, text in enumerate(texts)
        ),
    )


def _seed_verification(store: SQLiteStore, project_id: int, page_index: int = 0) -> int:
    primary_id = store.record_ocr(project_id, _make_ocr("mineru", ("alpha", "beta")))
    secondary_id = store.record_ocr(project_id, _make_ocr("paddleocr", ("alpha", "beta")))
    alignment = PageAlignment(
        page_index=page_index,
        primary_engine="mineru",
        secondary_engine="paddleocr",
        pairs=(
            LineAlignment(
                primary_line_index=0,
                secondary_line_index=0,
                text_similarity=1.0,
                cross_axis_distance=0.0,
                conflicts=(),
                primary_line_indexes=(0,),
                secondary_line_indexes=(0,),
                status=AlignmentStatus.MATCHED,
            ),
            LineAlignment(
                primary_line_index=1,
                secondary_line_index=1,
                text_similarity=1.0,
                cross_axis_distance=0.0,
                conflicts=(),
                primary_line_indexes=(1,),
                secondary_line_indexes=(1,),
                status=AlignmentStatus.MATCHED,
            ),
        ),
    )
    risks = (
        PairRisk(pair_index=0, score=0.1, reasons=()),
        PairRisk(pair_index=1, score=0.7, reasons=(RiskReason.TEXT_DISAGREEMENT,)),
    )
    return store.record_verification(
        primary_run_id=primary_id,
        secondary_run_id=secondary_id,
        alignment=alignment,
        risks=risks,
        candidates=(),
    )


def _seed_project(tmp_path: Path) -> tuple[SQLiteStore, int, int]:
    db_path = tmp_path / "project.sqlite3"
    page_img = tmp_path / "page0.png"
    page_img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    store = SQLiteStore(db_path)
    store.initialize()
    project_id = store.create_project("Test", str(tmp_path / "book.pdf"), "a" * 64)
    store.add_page(project_id, 0, str(page_img), 800, 1200)
    verification_id = _seed_verification(store, project_id, page_index=0)
    return store, project_id, verification_id


def test_latest_decisions_for_verification_matches_single_lookup(tmp_path: Path) -> None:
    store, project_id, verification_id = _seed_project(tmp_path)
    try:
        # Pair 0 bound decision, pair 1 undecided.
        store.append_decision(
            project_id=project_id,
            page_index=0,
            pair_index=0,
            selected_text="alpha",
            actor="automatic",
            evidence_refs=(f"verification_run:{verification_id}",),
            expected_verification_id=verification_id,
        )
        # Revision on pair 0 should pick the newest row.
        newest_id = store.append_decision(
            project_id=project_id,
            page_index=0,
            pair_index=0,
            selected_text="alpha!",
            actor="human",
            evidence_refs=(f"verification_run:{verification_id}",),
            expected_verification_id=verification_id,
        )
        batch = store.latest_decisions_for_verification(
            project_id, 0, verification_id=verification_id
        )
        single = store.latest_decision_for_verification(
            project_id, 0, 0, verification_id=verification_id
        )
        assert set(batch.keys()) == {0}
        assert batch[0] == single
        assert batch[0].id == newest_id
        assert batch[0].selected_text == "alpha!"

        # Filtered pair_indexes returns only requested pairs.
        assert (
            store.latest_decisions_for_verification(
                project_id, 0, verification_id=verification_id, pair_indexes=[1]
            )
            == {}
        )
    finally:
        store.close()


def test_latest_decisions_for_verification_accepts_legacy_single_run(tmp_path: Path) -> None:
    store, project_id, verification_id = _seed_project(tmp_path)
    try:
        store.append_decision(
            project_id=project_id,
            page_index=0,
            pair_index=0,
            selected_text="legacy",
            actor="human",
            evidence_refs=(),
        )
        batch = store.latest_decisions_for_verification(
            project_id, 0, verification_id=verification_id
        )
        assert batch[0].selected_text == "legacy"
    finally:
        store.close()


def test_latest_decisions_for_verification_fails_closed(tmp_path: Path) -> None:
    store, project_id, first_vid = _seed_project(tmp_path)
    try:
        second_vid = _seed_verification(store, project_id, page_index=0)
        store.append_decision(
            project_id=project_id,
            page_index=0,
            pair_index=0,
            selected_text="legacy",
            actor="human",
            evidence_refs=(),
        )

        # Stale verification rejected.
        with pytest.raises(ValueError, match="verification changed"):
            store.latest_decisions_for_verification(project_id, 0, verification_id=first_vid)

        # Ambiguous legacy decision across multiple verification runs rejected.
        with pytest.raises(ValueError, match="ambiguous verification batch"):
            store.latest_decisions_for_verification(project_id, 0, verification_id=second_vid)

        # Skipping pair 0 via pair_indexes matches single-pair lookup semantics.
        assert (
            store.latest_decisions_for_verification(
                project_id, 0, verification_id=second_vid, pair_indexes=[1]
            )
            == {}
        )

        # Corrupt evidence_refs_json rejected.
        with store._connection() as connection:
            connection.execute(
                "UPDATE decisions SET evidence_refs_json = '{bad json' WHERE pair_index = 0"
            )
        with pytest.raises(ValueError, match="ambiguous verification batch"):
            store.latest_decisions_for_verification(project_id, 0, verification_id=second_vid)

        # Decision referencing a pair missing from alignment rejected.
        store.append_decision(
            project_id=project_id,
            page_index=0,
            pair_index=99,
            selected_text="orphan",
            actor="human",
            evidence_refs=(f"verification_run:{second_vid}",),
        )
        with pytest.raises(ValueError, match="ambiguous verification batch"):
            store.latest_decisions_for_verification(
                project_id, 0, verification_id=second_vid, pair_indexes=[99]
            )
    finally:
        store.close()


def test_project_timing_summary_matches_processing_report(tmp_path: Path) -> None:
    store, project_id, _ = _seed_project(tmp_path)
    try:
        # Empty jobs case.
        report = build_processing_report(store, project_id)
        expected = (
            report.observed_seconds,
            report.bottleneck_stage,
            {item.engine: item.observed_seconds for item in report.engine_timings},
        )
        assert _project_timing_summary(store, project_id) == expected

        # Unmeasured jobs (pending) stay None.
        p1 = store.ensure_job(project_id, JobStage.PRIMARY_OCR, page_index=0)
        p2 = store.ensure_job(project_id, JobStage.SECONDARY_OCR, page_index=0)
        p3 = store.ensure_job(project_id, JobStage.PREPROCESS, page_index=0)
        report = build_processing_report(store, project_id)
        expected = (
            report.observed_seconds,
            report.bottleneck_stage,
            {item.engine: item.observed_seconds for item in report.engine_timings},
        )
        assert _project_timing_summary(store, project_id) == expected

        # Timed jobs with tie between primary_ocr and secondary_ocr.
        with store._connection() as connection:
            connection.execute(
                "UPDATE jobs SET state='succeeded', started_at=?, finished_at=? WHERE id=?",
                ("2026-12-23T00:00:00+00:00", "2026-12-23T00:00:05+00:00", p3),
            )
            connection.execute(
                "UPDATE jobs SET state='succeeded', started_at=?, finished_at=? WHERE id=?",
                ("2026-12-23T00:00:05+00:00", "2026-12-23T00:00:15+00:00", p1),
            )
            connection.execute(
                "UPDATE jobs SET state='succeeded', started_at=?, finished_at=? WHERE id=?",
                ("2026-12-23T00:00:15+00:00", "2026-12-23T00:00:25+00:00", p2),
            )
        report = build_processing_report(store, project_id)
        expected = (
            report.observed_seconds,
            report.bottleneck_stage,
            {item.engine: item.observed_seconds for item in report.engine_timings},
        )
        actual = _project_timing_summary(store, project_id)
        assert actual == expected
        assert actual[0] == pytest.approx(25.0)
        assert actual[1] == "primary_ocr"
        assert actual[2] == {"primary": 10.0, "secondary": 10.0}
    finally:
        store.close()

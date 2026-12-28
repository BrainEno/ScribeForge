from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from scribeforge.domain.alignment import (
    AlignmentStatus,
    LineAlignment,
    PageAlignment,
    align_pages,
)
from scribeforge.domain.alignment_guard import detect_duplicate_unpaired_pairs
from scribeforge.domain.normalize import (
    fold_for_alignment,
    fold_for_comparison,
    similarity_for_comparison,
)
from scribeforge.domain.ocr import BoundingBox, OCRLine, PageOCRResult
from scribeforge.domain.risk import PairRisk
from scribeforge.export_readiness import ReadinessOptions, read_export_readiness
from scribeforge.storage.sqlite import SQLiteStore


def _page(engine: str, lines: list[tuple[str, float]], *, page_index: int = 0) -> PageOCRResult:
    return PageOCRResult(
        page_index=page_index,
        engine=engine,
        engine_version="1",
        lines=tuple(OCRLine(text, BoundingBox(0.1, y, 0.8, 0.04)) for text, y in lines),
    )


def _pair(
    primary_idx: int | None,
    secondary_idx: int | None,
    *,
    similarity: float = 0.0,
    status: AlignmentStatus = AlignmentStatus.UNMATCHED,
) -> LineAlignment:
    return LineAlignment(
        primary_line_index=primary_idx,
        secondary_line_index=secondary_idx,
        text_similarity=similarity,
        cross_axis_distance=None if primary_idx is None or secondary_idx is None else 0.0,
        conflicts=(),
        status=status,
    )


def test_fold_for_alignment_collapses_ellipsis_and_middle_dot_runs() -> None:
    assert fold_for_alignment("“……那出歌剧……”") == '"…那出歌剧…"'
    assert fold_for_alignment("····那出歌剧·····") == "…那出歌剧…"
    assert fold_for_alignment("·.···先生，开罗") == "…先生,开罗"
    assert fold_for_alignment("不禁潸然泪下……") == "不禁潸然泪下…"
    # Non-ellipsis single dots and spacing remain untouched.
    assert fold_for_alignment("3.14") == "3.14"
    assert fold_for_alignment("V.") == "v."
    assert fold_for_alignment("New York") == "new york"
    assert fold_for_alignment("NewYork") == "newyork"
    # Strict adjudication comparison still distinguishes ellipsis styles.
    assert fold_for_comparison("“……那出歌剧……”") != fold_for_comparison("····那出歌剧·····")


def test_similarity_for_comparison_matches_ellipsis_variants() -> None:
    score = similarity_for_comparison("“……那出歌剧……”", "····那出歌剧·····")
    assert score >= 0.85


def test_align_pages_pairs_ellipsis_vs_middle_dots() -> None:
    primary = _page(
        "mineru",
        [
            ("“……那出歌剧……”", 0.10),
            ("“……什么地方？不是那歌剧……”", 0.16),
        ],
    )
    secondary = _page(
        "paddle",
        [
            ("····那出歌剧·····", 0.10),
            ("···什么地方？不是那歌剧·····", 0.16),
        ],
    )
    alignment = align_pages(primary, secondary)
    matched = [p for p in alignment.pairs if p.primary_line_indexes and p.secondary_line_indexes]
    assert len(matched) == 2
    assert all(p.status is AlignmentStatus.MATCHED for p in matched)


def test_detect_duplicate_unpaired_pairs_catches_stale_poem_duplicates() -> None:
    primary = _page(
        "mineru",
        [
            ("本尼·普鲁费恩，一个大傻瓜蛋，活人溜溜球，", 0.10),
            ("溜达到", 0.16),
            ("远手", 0.22),
            ("1955年圣诞前夜，本尼身穿黑色牛仔裤。", 0.30),
        ],
        page_index=18,
    )
    secondary = _page(
        "paddle",
        [
            ("本尼·普鲁费恩，一个大傻瓜蛋，活人溜溜球，", 0.10),
            ("溜达到", 0.16),
            ("远手", 0.22),
            ("1955年圣诞前夜，本尼身穿黑色牛仔裤。", 0.30),
        ],
        page_index=18,
    )
    stale_alignment = PageAlignment(
        page_index=18,
        primary_engine="mineru",
        secondary_engine="paddle",
        pairs=(
            _pair(0, None),
            _pair(None, 0),
            _pair(1, None),
            _pair(None, 1),
            _pair(2, None),
            _pair(None, 2),
            _pair(3, 3, similarity=1.0, status=AlignmentStatus.MATCHED),
        ),
    )
    findings = detect_duplicate_unpaired_pairs(18, stale_alignment, primary, secondary)
    assert len(findings) == 3
    assert [(f.pair_index, f.conflicting_pair_index) for f in findings] == [
        (0, 1),
        (2, 3),
        (4, 5),
    ]
    assert "primary-only" in findings[0].warning()
    assert "secondary-only" in findings[0].warning()


def test_detect_duplicate_unpaired_pairs_catches_one_to_many_split_granularity() -> None:
    primary = _page(
        "mineru",
        [
            ("本尼·普鲁费恩，一个大傻瓜蛋，活人溜溜球，", 0.10),
            (
                "②里斯曼(1909一):美国社会活动家，曾任芝加哥大学教授，《孤独的人群》作者之一，还著有《为何富足？》等。",
                0.85,
            ),
        ],
        page_index=18,
    )
    secondary = _page(
        "paddle",
        [
            ("本尼·普鲁费恩，", 0.10),
            ("一个大傻瓜蛋，", 0.13),
            ("活人溜溜球，", 0.16),
            ("里斯曼（1909一", 0.85),
            ("）:美国社会活动家，曾任芝加哥大学教授，《孤独的人群》作者之一，还著", 0.88),
            ("有《为何富足？》等。", 0.91),
        ],
        page_index=18,
    )
    stale_alignment = PageAlignment(
        page_index=18,
        primary_engine="mineru",
        secondary_engine="paddle",
        pairs=(
            _pair(0, None),
            _pair(None, 0),
            _pair(None, 1),
            _pair(None, 2),
            _pair(None, 3),
            _pair(None, 4),
            _pair(1, None),
            _pair(None, 5),
        ),
    )
    findings = detect_duplicate_unpaired_pairs(18, stale_alignment, primary, secondary)
    assert len(findings) == 2
    assert findings[0].primary_pair_indexes == (0,)
    assert findings[0].secondary_pair_indexes == (1, 2, 3)
    assert findings[0].similarity == 1.0
    assert "pairs 1,2,3" in findings[0].warning()
    assert findings[1].primary_pair_indexes == (6,)
    assert findings[1].secondary_pair_indexes == (4, 5, 7)
    assert findings[1].similarity >= 0.95


def test_detect_duplicate_unpaired_pairs_ignores_matched_refrains_and_suppressed() -> None:
    primary = _page(
        "mineru",
        [
            ("溜达到远手点", 0.10),
            ("溜达到远手点", 0.20),
        ],
    )
    secondary = _page(
        "paddle",
        [
            ("溜达到远手点", 0.10),
            ("溜达到远手点", 0.20),
        ],
    )
    alignment = PageAlignment(
        page_index=0,
        primary_engine="mineru",
        secondary_engine="paddle",
        pairs=(
            _pair(0, 0, similarity=1.0, status=AlignmentStatus.MATCHED),
            _pair(1, 1, similarity=1.0, status=AlignmentStatus.MATCHED),
        ),
    )
    assert detect_duplicate_unpaired_pairs(0, alignment, primary, secondary) == ()

    unpaired = PageAlignment(
        page_index=0,
        primary_engine="mineru",
        secondary_engine="paddle",
        pairs=(_pair(0, None), _pair(None, 0)),
    )
    assert (
        detect_duplicate_unpaired_pairs(0, unpaired, primary, secondary, ignored_pair_indexes={1})
        == ()
    )


def test_detect_duplicate_unpaired_pairs_respects_window_and_min_chars() -> None:
    primary = _page(
        "mineru",
        [
            ("1955年圣诞前夜，本尼身穿黑色牛仔裤。", 0.10),
            ("1", 0.90),
        ],
    )
    secondary = _page(
        "paddle",
        [
            ("1955年圣诞前夜，本尼身穿黑色牛仔裤。", 0.10),
            ("2", 0.90),
        ],
    )
    alignment = PageAlignment(
        page_index=0,
        primary_engine="mineru",
        secondary_engine="paddle",
        pairs=(
            _pair(0, None),
            _pair(1, None),
            _pair(None, 1),
            _pair(None, 0),
        ),
    )
    # window=2 excludes distance=3 between pair 0 and pair 3; '1' vs '2' ignored.
    assert detect_duplicate_unpaired_pairs(0, alignment, primary, secondary, window=2) == ()
    with pytest.raises(ValueError, match="window"):
        detect_duplicate_unpaired_pairs(0, alignment, primary, secondary, window=0)
    with pytest.raises(ValueError, match="max_group_span"):
        detect_duplicate_unpaired_pairs(0, alignment, primary, secondary, max_group_span=0)


def test_export_readiness_surfaces_and_clears_duplicate_unpaired_warnings(tmp_path: Path) -> None:
    db_path = tmp_path / "project.sqlite3"
    store = SQLiteStore(db_path)
    store.initialize()
    project_id = store.create_project("V.", str(tmp_path / "V.pdf"), "hash")
    page_img = tmp_path / "page_0001.png"
    Image.new("RGB", (100, 100), "white").save(page_img)
    store.add_page(project_id, 0, str(page_img), 100, 100)

    primary = _page("mineru", [("本尼·普鲁费恩，一个大傻瓜蛋，活人溜溜球，", 0.10)], page_index=0)
    secondary = _page(
        "paddle",
        [
            ("本尼·普鲁费恩，", 0.10),
            ("一个大傻瓜蛋，", 0.13),
            ("活人溜溜球，", 0.16),
        ],
        page_index=0,
    )
    primary_run_id = store.record_ocr(project_id, primary)
    secondary_run_id = store.record_ocr(project_id, secondary)
    stale = PageAlignment(
        page_index=0,
        primary_engine="mineru",
        secondary_engine="paddle",
        pairs=(_pair(0, None), _pair(None, 0), _pair(None, 1), _pair(None, 2)),
    )
    risks = tuple(PairRisk(idx, 0.0, ()) for idx in range(len(stale.pairs)))
    store.record_verification(primary_run_id, secondary_run_id, stale, risks, ())
    store.append_decision(
        project_id=project_id,
        page_index=0,
        pair_index=0,
        selected_text="本尼·普鲁费恩，一个大傻瓜蛋，活人溜溜球，",
        actor="human",
        evidence_refs=(),
    )
    for pair_idx, text in ((1, "本尼·普鲁费恩，"), (2, "一个大傻瓜蛋，"), (3, "活人溜溜球，")):
        store.append_decision(
            project_id=project_id,
            page_index=0,
            pair_index=pair_idx,
            selected_text=text,
            actor="human",
            evidence_refs=(),
        )

    report = read_export_readiness(db_path, ReadinessOptions())
    assert report["ready"] is True
    assert report["blocking_count"] == 0
    assert report["issue_counts"] == {"duplicate_unpaired_pair": 1}
    assert report["issues"][0]["kind"] == "duplicate_unpaired_pair"
    assert report["issues"][0]["blocking"] is False
    assert report["issues"][0]["pair_index"] == 0

    # Suppressing the redundant secondary-only rows clears the warning.
    for pair_idx in (1, 2, 3):
        store.append_decision(
            project_id=project_id,
            page_index=0,
            pair_index=pair_idx,
            selected_text="",
            actor="human",
            evidence_refs=(),
        )
    cleared = read_export_readiness(db_path, ReadinessOptions())
    assert cleared["issue_counts"] == {}
    assert cleared["issues"] == []

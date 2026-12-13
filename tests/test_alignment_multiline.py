"""Evidence-level multiline alignment regressions for issue #79.

The JSON fixtures are hand-labelled at the *original OCR line-index* level.  The
metrics deliberately compare groups, never page-wide concatenated text.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest

from scribeforge.domain.alignment import (
    AlignmentStatus,
    LineAlignment,
    PageAlignment,
    align_pages,
)
from scribeforge.domain.alignment_eval import (
    AlignmentSample,
    ExpectedGroup,
    SampleEvaluation,
    evaluate_alignment_sample,
    evaluate_alignment_samples,
)
from scribeforge.domain.normalize import fold_for_alignment, fold_for_comparison
from scribeforge.domain.ocr import (
    BlockType,
    BoundingBox,
    OCRBlock,
    OCRLine,
    PageDirection,
    PageOCRResult,
)
from scribeforge.domain.risk import RiskReason, assess_page, review_candidates
from scribeforge.pipeline.adjudication import adjudicate_verification, review_detail
from scribeforge.storage.sqlite import SQLiteStore

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "alignment_groundtruth.json"
_FIXTURES = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))


def _page(engine: str, rows: list[dict[str, object]], direction: PageDirection) -> PageOCRResult:
    lines: list[OCRLine] = []
    blocks: list[OCRBlock] = []
    for index, row in enumerate(rows):
        x, y, width, height = row["box"]  # type: ignore[misc]
        box = BoundingBox(float(x), float(y), float(width), float(height))
        lines.append(OCRLine(str(row["text"]), box))
        # A separate block per line is intentional: compatibility must come from
        # the declared role, not from accidentally sharing one large block.
        blocks.append(OCRBlock(BlockType(str(row["role"])), box, index, index + 1))
    return PageOCRResult(
        0,
        engine,
        "fixture-1",
        tuple(lines),
        blocks=tuple(blocks),
        direction=direction,
        direction_declared=True,
    )


def _pages(fixture: dict[str, object]) -> tuple[PageOCRResult, PageOCRResult]:
    direction = PageDirection(str(fixture["direction"]))
    return (
        _page("mineru", fixture["primary"], direction),  # type: ignore[arg-type]
        _page("paddleocr", fixture["secondary"], direction),  # type: ignore[arg-type]
    )


def _group(pair: LineAlignment) -> tuple[tuple[int, ...], tuple[int, ...]]:
    return pair.primary_line_indexes, pair.secondary_line_indexes


def _labelled_groups(
    fixture: dict[str, object], key: str = "expected_groups"
) -> set[tuple[tuple[int, ...], tuple[int, ...]]]:
    return {
        (tuple(item["primary"]), tuple(item["secondary"]))
        for item in fixture.get(key, [])  # type: ignore[union-attr]
    }


def _sample(
    fixture: dict[str, object], primary: PageOCRResult, secondary: PageOCRResult
) -> AlignmentSample:
    return AlignmentSample(
        name=str(fixture["name"]),
        primary=primary,
        secondary=secondary,
        expected_groups=tuple(
            ExpectedGroup(tuple(item["primary"]), tuple(item["secondary"]))  # type: ignore[misc]
            for item in fixture.get("expected_groups", [])  # type: ignore[union-attr]
        ),
        primary_columns=tuple(
            str(row["column"])
            for row in fixture["primary"]  # type: ignore[index]
        ),
        secondary_columns=tuple(
            str(row["column"])
            for row in fixture["secondary"]  # type: ignore[index]
        ),
        expect_ambiguity=bool(fixture.get("expected_ambiguities")),
    )


def _measure(
    fixture: dict[str, object],
    primary: PageOCRResult,
    secondary: PageOCRResult,
    pairs: tuple[LineAlignment, ...],
) -> SampleEvaluation:
    alignment = PageAlignment(0, primary.engine, secondary.engine, pairs)
    return evaluate_alignment_sample(_sample(fixture, primary, secondary), alignment=alignment)


@pytest.mark.parametrize(
    "fixture",
    [item for item in _FIXTURES if not item.get("expected_ambiguities")],
    ids=lambda item: item["name"],
)
def test_hand_labelled_layout_groups_and_metrics(fixture: dict[str, object]) -> None:
    primary, secondary = _pages(fixture)
    result = align_pages(primary, secondary)
    metrics = _measure(fixture, primary, secondary, result.pairs)

    print(
        f"{fixture['name']}: precision={metrics.precision:.3f} "
        f"recall={metrics.recall:.3f} f1={metrics.f1:.3f} "
        f"order_errors={metrics.reading_order_errors} "
        f"cross_column={metrics.cross_column_errors} "
        f"1:n={metrics.one_to_many} n:1={metrics.many_to_one}"
    )
    assert metrics.precision == metrics.recall == metrics.f1 == 1.0
    assert metrics.reading_order_errors == 0
    assert metrics.cross_column_errors == 0
    assert metrics.unresolved_ambiguities == 0
    assert {
        _group(pair) for pair in result.pairs if pair.status is AlignmentStatus.UNMATCHED
    } == _labelled_groups(fixture, "expected_unmatched")


def test_aggregate_groundtruth_precision_recall_f1_and_structure_counts() -> None:
    samples = []
    for fixture in _FIXTURES:
        if fixture.get("expected_ambiguities"):
            continue
        primary, secondary = _pages(fixture)
        samples.append(_sample(fixture, primary, secondary))
    total = evaluate_alignment_samples(samples).totals
    print(
        f"aggregate: precision={total.precision:.3f} recall={total.recall:.3f} "
        f"f1={total.f1:.3f} order_errors={total.reading_order_errors} "
        f"cross_column={total.cross_column_errors} "
        f"unresolved_ambiguities={total.unresolved_ambiguities} "
        f"1:n={total.one_to_many} n:1={total.many_to_one}"
    )
    assert (total.precision, total.recall, total.f1) == (1.0, 1.0, 1.0)
    assert total.reading_order_errors == total.cross_column_errors == 0
    assert total.unresolved_ambiguities == 0
    assert total.one_to_many >= 3
    assert total.many_to_one >= 3


def test_close_scores_expose_original_line_alternatives_without_pairing() -> None:
    fixture = next(item for item in _FIXTURES if item.get("expected_ambiguities"))
    primary, secondary = _pages(fixture)

    result = align_pages(primary, secondary)

    assert not [pair for pair in result.pairs if pair.status is AlignmentStatus.MATCHED]
    assert len(result.pairs) == 1
    pair = result.pairs[0]
    expected = fixture["expected_ambiguities"][0]  # type: ignore[index]
    assert pair.status is AlignmentStatus.AMBIGUOUS
    assert pair.is_ambiguous
    assert pair.primary_line_indexes == tuple(expected["primary"])
    assert pair.secondary_line_indexes == tuple(expected["secondary"])
    assert pair.ambiguity is not None
    assert pair.ambiguity.score_margin <= 0.20
    assert {
        (alternative.primary_line_indexes, alternative.secondary_line_indexes)
        for alternative in pair.ambiguity.alternatives
    } == {(tuple(item["primary"]), tuple(item["secondary"])) for item in expected["alternatives"]}


def test_alignment_is_deterministic_including_ambiguity() -> None:
    for fixture in _FIXTURES:
        primary, secondary = _pages(fixture)
        first = align_pages(primary, secondary)
        assert all(align_pages(primary, secondary) == first for _ in range(5)), fixture["name"]


def test_group_size_is_explicitly_bounded() -> None:
    fixture = _FIXTURES[0]
    primary, secondary = _pages(fixture)

    with pytest.raises(ValueError, match="max_group_size"):
        align_pages(primary, secondary, max_group_size=0)
    with pytest.raises(ValueError, match="max_group_size"):
        align_pages(primary, secondary, max_group_size=5)


def test_large_page_remains_bounded_and_preserves_every_source_index() -> None:
    count = 120
    lines = tuple(
        OCRLine(f"第 {index} 行固定文本", BoundingBox(0.10, index / 200, 0.70, 0.003))
        for index in range(count)
    )
    primary = PageOCRResult(0, "primary", "1", lines)
    secondary = PageOCRResult(0, "secondary", "1", lines)

    started = time.perf_counter()
    result = align_pages(primary, secondary, max_cross_axis_distance=0.01)
    elapsed = time.perf_counter() - started

    assert elapsed < 8.0, f"alignment took {elapsed:.3f}s for {count} lines"
    assert len(result.pairs) == count
    assert [pair.primary_line_indexes for pair in result.pairs] == [(i,) for i in range(count)]
    assert [pair.secondary_line_indexes for pair in result.pairs] == [(i,) for i in range(count)]


def test_multiline_alignment_and_ambiguity_round_trip_without_text_loss(
    tmp_path: Path,
) -> None:
    store = SQLiteStore(tmp_path / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Book", "book.pdf", "hash")
    store.add_page(project_id, 0, "page.png", 1000, 2000)

    for fixture in (
        _FIXTURES[0],
        next(item for item in _FIXTURES if item.get("expected_ambiguities")),
    ):
        primary, secondary = _pages(fixture)
        primary_id = store.record_ocr(project_id, primary)
        secondary_id = store.record_ocr(project_id, secondary)
        alignment = align_pages(primary, secondary)
        risks = assess_page(alignment, primary, secondary)
        candidates = review_candidates(alignment, risks, primary, secondary)
        verification_id = store.record_verification(
            primary_id, secondary_id, alignment, risks, candidates
        )

        restored = store.load_verification(verification_id)
        assert restored.alignment == alignment
        assert store.load_ocr_run(primary_id).lines == primary.lines
        assert store.load_ocr_run(secondary_id).lines == secondary.lines


def test_ambiguous_alignment_cannot_be_machine_accepted(tmp_path: Path) -> None:
    fixture = next(item for item in _FIXTURES if item.get("expected_ambiguities"))
    primary, secondary = _pages(fixture)
    store = SQLiteStore(tmp_path / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Book", "book.pdf", "hash")
    store.add_page(project_id, 0, "page.png", 1000, 2000)
    primary_id = store.record_ocr(project_id, primary)
    secondary_id = store.record_ocr(project_id, secondary)
    alignment = align_pages(primary, secondary)
    risks = assess_page(alignment, primary, secondary)
    candidates = review_candidates(alignment, risks, primary, secondary)
    verification_id = store.record_verification(
        primary_id, secondary_id, alignment, risks, candidates
    )

    outcome = adjudicate_verification(store, project_id, verification_id)

    assert outcome.recorded == 0
    assert outcome.unresolved == (0,)
    assert outcome.blocked == (0,)
    assert RiskReason.ALIGNMENT_AMBIGUITY in risks[0].reasons
    assert candidates[0].pair_index == 0
    assert store.latest_decision(project_id, 0, 0) is None


def test_multiline_decision_cites_the_whole_group_not_only_scalar_anchors(
    tmp_path: Path,
) -> None:
    primary, secondary = _pages(_FIXTURES[0])
    store = SQLiteStore(tmp_path / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Book", "book.pdf", "hash")
    store.add_page(project_id, 0, "page.png", 1000, 2000)
    primary_id = store.record_ocr(project_id, primary)
    secondary_id = store.record_ocr(project_id, secondary)
    alignment = align_pages(primary, secondary)
    risks = assess_page(alignment, primary, secondary)
    verification_id = store.record_verification(primary_id, secondary_id, alignment, risks, ())

    outcome = adjudicate_verification(store, project_id, verification_id)
    decision = store.latest_decision(project_id, 0, 0)
    detail = review_detail(store, project_id, 0, 0)

    assert outcome.recorded == 2
    assert decision is not None
    assert decision.selected_text == "春眠不觉晓"
    assert decision.evidence_refs == (
        f"verification_run:{verification_id}",
        f"engine_run:{primary_id}",
        f"engine_run:{secondary_id}",
    )
    assert detail.primary_line_indexes == (0,)
    assert detail.secondary_line_indexes == (0, 1)
    assert detail.primary_box == primary.lines[0].box
    assert detail.secondary_box is not None
    assert (
        detail.secondary_box.x,
        detail.secondary_box.y,
        detail.secondary_box.width,
        detail.secondary_box.height,
    ) == (0.10, 0.18, 0.50, pytest.approx(0.08))
    assert store.load_ocr_run(secondary_id).lines[0].text == "春眠"
    assert store.load_ocr_run(secondary_id).lines[1].text == "不觉晓"


def test_v14_upgrade_preserves_pair_indexes_source_lines_and_human_decision(
    tmp_path: Path,
) -> None:
    """v15 is additive; removing its new tables yields an actual v14 shape."""

    path = tmp_path / "legacy-v14.sqlite3"
    legacy = SQLiteStore(path)
    legacy.initialize()
    project_id = legacy.create_project("Legacy", "old.pdf", "hash")
    legacy.add_page(project_id, 0, "old.png", 1000, 2000)
    primary = PageOCRResult(
        0, "primary", "1", (OCRLine("原文甲", BoundingBox(0.1, 0.1, 0.6, 0.04)),)
    )
    secondary = PageOCRResult(
        0, "secondary", "1", (OCRLine("原文乙", BoundingBox(0.1, 0.1, 0.6, 0.04)),)
    )
    primary_id = legacy.record_ocr(project_id, primary)
    secondary_id = legacy.record_ocr(project_id, secondary)
    old_alignment = align_pages(primary, secondary)
    old_risks = assess_page(old_alignment, primary, secondary)
    verification_id = legacy.record_verification(
        primary_id, secondary_id, old_alignment, old_risks, ()
    )
    decision_id = legacy.append_decision(
        project_id=project_id,
        page_index=0,
        pair_index=0,
        selected_text="人工保留的文字",
        actor="human",
        evidence_refs=(
            f"verification_run:{verification_id}",
            f"engine_run:{primary_id}",
            f"engine_run:{secondary_id}",
        ),
        expected_verification_id=verification_id,
    )

    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            DROP TABLE alignment_alternative_members;
            DROP TABLE alignment_alternatives;
            DROP TABLE alignment_ambiguities;
            DROP TABLE alignment_line_members;
            PRAGMA user_version = 14;
            """
        )

    upgraded = SQLiteStore(path)
    upgraded.initialize()
    restored = upgraded.load_verification(verification_id)
    decision = upgraded.latest_decision(project_id, 0, 0)

    assert SQLiteStore.SCHEMA_VERSION == 21
    assert restored.id == verification_id
    assert upgraded.latest_verification_id(project_id, 0) == verification_id
    assert restored.alignment.pairs[0].primary_line_indexes == (0,)
    assert restored.alignment.pairs[0].secondary_line_indexes == (0,)
    assert restored.alignment.pairs[0].primary_line_index == 0
    assert restored.alignment.pairs[0].secondary_line_index == 0
    assert upgraded.load_ocr_run(primary_id).lines[0].text == "原文甲"
    assert upgraded.load_ocr_run(secondary_id).lines[0].text == "原文乙"
    assert decision is not None
    assert decision.id == decision_id
    assert decision.pair_index == 0
    assert decision.selected_text == "人工保留的文字"
    assert decision.actor == "human"
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 21
        assert connection.execute(
            "SELECT side, member_index, line_index FROM alignment_line_members "
            "ORDER BY side, member_index"
        ).fetchall() == [("primary", 0, 0), ("secondary", 0, 0)]


def test_missing_new_membership_evidence_fails_closed(tmp_path: Path) -> None:
    primary, secondary = _pages(_FIXTURES[0])
    store = SQLiteStore(tmp_path / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Book", "book.pdf", "hash")
    store.add_page(project_id, 0, "page.png", 1000, 2000)
    primary_id = store.record_ocr(project_id, primary)
    secondary_id = store.record_ocr(project_id, secondary)
    alignment = align_pages(primary, secondary)
    risks = assess_page(alignment, primary, secondary)
    verification_id = store.record_verification(primary_id, secondary_id, alignment, risks, ())

    with sqlite3.connect(tmp_path / "project.sqlite3") as connection:
        connection.execute("DELETE FROM alignment_line_members WHERE side = 'secondary'")

    with pytest.raises(ValueError, match="membership evidence"):
        store.load_verification(verification_id)


# --- pr-294: granularity reconciliation and normalization ---------------------

_DIRECTION = PageDirection("horizontal-lr")


def _granularity_page(
    engine: str,
    rows: list[tuple[str, tuple[float, float, float, float]]],
) -> PageOCRResult:
    lines: list[OCRLine] = []
    blocks: list[OCRBlock] = []
    for index, (text, box) in enumerate(rows):
        bounds = BoundingBox(*box)
        lines.append(OCRLine(text, bounds))
        blocks.append(OCRBlock(BlockType("text"), bounds, index, index + 1))
    return PageOCRResult(
        0,
        engine,
        "1.0",
        tuple(lines),
        blocks=tuple(blocks),
        direction=_DIRECTION,
        direction_declared=True,
    )


def _matched(alignment) -> list:
    return [
        pair
        for pair in alignment.pairs
        if pair.primary_line_indexes and pair.secondary_line_indexes
    ]


def _unmatched(alignment) -> list:
    return [
        pair
        for pair in alignment.pairs
        if not (pair.primary_line_indexes and pair.secondary_line_indexes)
    ]


# --- 11. MinerU paragraph vs PaddleOCR visual lines -------------------------


def test_mineru_paragraph_aligns_with_every_paddle_visual_line() -> None:
    """One block against five visual lines must match completely, not partly."""

    paragraph = (
        "盖闻天地之数，有十二万九千六百岁为一元。"
        "将一元分为十二会，乃子丑寅卯辰巳午未申酉戌亥之十二支也。"
    )
    chunks = [paragraph[i * 10 : (i + 1) * 10] for i in range(5)]
    assert "".join(chunks) == paragraph
    assert all(chunks)

    primary = _granularity_page("mineru", [(paragraph, (0.1, 0.10, 0.8, 0.30))])
    secondary = _granularity_page(
        "paddleocr",
        [(chunk, (0.1, 0.10 + i * 0.04, 0.8, 0.035)) for i, chunk in enumerate(chunks)],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].primary_line_indexes == (0,)
    assert matched[0].secondary_line_indexes == (0, 1, 2, 3, 4)
    assert matched[0].text_similarity == pytest.approx(1.0)
    assert matched[0].conflicts == ()
    assert _unmatched(alignment) == []


def test_paddle_multiline_block_aligns_with_one_mineru_block() -> None:
    """The mirror image: several lines on the primary side, one block opposite."""

    paragraph = "靈根育孕源流出，心性修持大道生。"
    chunks = [paragraph[i * 4 : (i + 1) * 4] for i in range(4)]
    assert "".join(chunks) == paragraph
    assert all(chunks)

    primary = _granularity_page(
        "mineru",
        [(chunk, (0.1, 0.10 + i * 0.05, 0.8, 0.045)) for i, chunk in enumerate(chunks)],
    )
    secondary = _granularity_page("paddleocr", [(paragraph, (0.1, 0.10, 0.8, 0.30))])

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].primary_line_indexes == (0, 1, 2, 3)
    assert matched[0].secondary_line_indexes == (0,)
    assert matched[0].text_similarity == pytest.approx(1.0)
    assert _unmatched(alignment) == []


def test_leftover_lines_are_absorbed_only_when_text_actually_improves() -> None:
    """Absorption must be earned: an unrelated neighbour stays unmatched."""

    first = "第一段文字在这里结束。"
    second = "完全无关的另一段内容啊。"
    primary = _granularity_page("mineru", [(first + second, (0.1, 0.10, 0.8, 0.30))])
    secondary = _granularity_page(
        "paddleocr",
        [
            (first, (0.1, 0.10, 0.8, 0.14)),
            (second, (0.1, 0.16, 0.8, 0.14)),
        ],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].text_similarity >= 0.85


def test_reconciliation_never_rewrites_a_verified_exact_match() -> None:
    """Identical splits stay identical: five lines match five lines 1:1."""

    lines_text = ["甲乙丙丁", "戊己庚辛", "壬癸子丑"]
    primary = _granularity_page(
        "mineru",
        [(text, (0.1, 0.10 + i * 0.06, 0.8, 0.05)) for i, text in enumerate(lines_text)],
    )
    secondary = _granularity_page(
        "paddleocr",
        [(text, (0.1, 0.10 + i * 0.06, 0.8, 0.05)) for i, text in enumerate(lines_text)],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert [pair.primary_line_indexes for pair in matched] == [(0,), (1,), (2,)]
    assert [pair.secondary_line_indexes for pair in matched] == [(0,), (1,), (2,)]
    assert all(pair.text_similarity == pytest.approx(1.0) for pair in matched)


def test_line_break_position_does_not_change_alignment_similarity() -> None:
    """Same characters, different split points: still a perfect match."""

    text = "西遊記註解卷之一"
    primary = _granularity_page("mineru", [(text, (0.1, 0.10, 0.8, 0.20))])
    secondary = _granularity_page(
        "paddleocr",
        [
            ("西遊記", (0.1, 0.10, 0.8, 0.09)),
            ("註解卷之一", (0.1, 0.11, 0.8, 0.09)),
        ],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].text_similarity == pytest.approx(1.0)
    assert matched[0].conflicts == ()


# --- 13. Chinese punctuation and spacing -----------------------------------


def test_punctuation_width_difference_still_aligns() -> None:
    """Full-width vs half-width punctuation is an orthographic difference."""

    primary = _granularity_page("mineru", [("天地玄黃，宇宙洪荒。", (0.1, 0.1, 0.8, 0.15))])
    secondary = _granularity_page("paddleocr", [("天地玄黄,宇宙洪荒.", (0.1, 0.1, 0.8, 0.15))])

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].text_similarity == pytest.approx(1.0)


def test_glyph_variant_difference_still_aligns() -> None:
    """繁/简 and 异体字 fold to one key for alignment purposes."""

    primary = _granularity_page("mineru", [("學而時習之，不亦說乎", (0.1, 0.1, 0.8, 0.15))])
    secondary = _granularity_page("paddleocr", [("学而时习之,不亦说乎", (0.1, 0.1, 0.8, 0.15))])

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].text_similarity == pytest.approx(1.0)


def test_word_space_difference_is_not_hidden_by_the_alignment_fold() -> None:
    """``New York`` vs ``NewYork`` must stay different: a space is content."""

    assert fold_for_alignment("New York") != fold_for_alignment("NewYork")
    assert fold_for_comparison("New York") != fold_for_comparison("NewYork")


def test_line_breaks_fold_away_but_spaces_survive() -> None:
    """Line breaks are the engine's choice; word spaces are printed content."""

    assert fold_for_alignment("New\nYork") == fold_for_alignment("NewYork")
    assert fold_for_alignment("New\r\nYork") == fold_for_alignment("NewYork")
    assert fold_for_alignment("New York") != fold_for_alignment("NewYork")
    assert fold_for_alignment("新\u3000冊") != fold_for_alignment("新冊")
    assert fold_for_alignment("新　冊") != fold_for_alignment("新冊")
    assert fold_for_alignment("New\u00a0York") == fold_for_alignment("New\u00a0York")


def test_line_break_fold_does_not_leak_into_adjudication_keys() -> None:
    """Adjudication still sees a real spacing difference as a difference."""

    from scribeforge.domain.normalize import is_variant_only_difference

    assert not is_variant_only_difference("New York", "NewYork")
    assert fold_for_comparison("新\n冊") != fold_for_comparison("新冊")


# --- cross-side geometry: never merge text from another region --------------


def _vertical_page(
    engine: str, rows: list[tuple[str, tuple[float, float, float, float]]]
) -> PageOCRResult:
    """Build a page whose reading direction is top-to-bottom, columns right-to-left."""

    lines: list[OCRLine] = []
    blocks: list[OCRBlock] = []
    for index, (text, box) in enumerate(rows):
        bounds = BoundingBox(*box)
        lines.append(OCRLine(text, bounds))
        blocks.append(OCRBlock(BlockType("text"), bounds, index, index + 1))
    return PageOCRResult(
        0,
        engine,
        "1.0",
        tuple(lines),
        blocks=tuple(blocks),
        direction=PageDirection("vertical-rl"),
        direction_declared=True,
    )


def test_leftover_below_the_paragraph_region_is_not_absorbed() -> None:
    """A line just past the opposite group's box must stay unresolved."""

    primary = _granularity_page("mineru", [("12345", (0.1, 0.10, 0.7, 0.05))])
    secondary = _granularity_page(
        "paddleocr",
        [
            ("1", (0.1, 0.10, 0.7, 0.01)),
            ("2", (0.1, 0.11, 0.7, 0.01)),
            ("3", (0.1, 0.12, 0.7, 0.01)),
            ("4", (0.1, 0.13, 0.7, 0.01)),
            ("5", (0.1, 0.16, 0.7, 0.04)),
        ],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)
    unmatched = _unmatched(alignment)

    assert matched[0].secondary_line_indexes == (0, 1, 2, 3)
    assert len(unmatched) == 1
    assert unmatched[0].secondary_line_indexes == (4,)
    assert unmatched[0].text_similarity == 0.0


def test_visual_lines_inside_the_paragraph_still_absorb() -> None:
    """The same shape with the leftover inside the block's box still grows."""

    primary = _granularity_page("mineru", [("12345", (0.1, 0.10, 0.7, 0.20))])
    secondary = _granularity_page(
        "paddleocr",
        [
            ("1", (0.1, 0.10, 0.7, 0.035)),
            ("2", (0.1, 0.14, 0.7, 0.035)),
            ("3", (0.1, 0.18, 0.7, 0.035)),
            ("4", (0.1, 0.22, 0.7, 0.035)),
            ("5", (0.1, 0.26, 0.7, 0.035)),
        ],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].secondary_line_indexes == (0, 1, 2, 3, 4)
    assert matched[0].text_similarity == pytest.approx(1.0)
    assert _unmatched(alignment) == []


def test_footnote_in_the_other_column_is_not_absorbed() -> None:
    """A line in the next column shares no X overlap with the paragraph."""

    primary = _granularity_page("mineru", [("正文内容在此", (0.10, 0.10, 0.35, 0.10))])
    secondary = _granularity_page(
        "paddleocr",
        [
            ("正文", (0.10, 0.10, 0.35, 0.04)),
            ("内容", (0.10, 0.14, 0.35, 0.04)),
            ("另一栏", (0.55, 0.10, 0.35, 0.04)),
        ],
    )

    alignment = align_pages(primary, secondary)
    unmatched = _unmatched(alignment)
    absorbed = _matched(alignment)

    assert any(pair.secondary_line_indexes == (2,) for pair in unmatched)
    assert absorbed[0].secondary_line_indexes != (0, 1, 2)


def test_vertical_page_leftover_across_columns_is_not_absorbed() -> None:
    """Vertical reading order must obey the same cross-side envelope rule."""

    primary = _vertical_page("mineru", [("甲乙丙", (0.70, 0.10, 0.10, 0.40))])
    secondary = _vertical_page(
        "paddleocr",
        [
            ("甲", (0.70, 0.10, 0.10, 0.08)),
            ("乙", (0.70, 0.20, 0.10, 0.08)),
            ("丙", (0.70, 0.30, 0.10, 0.08)),
            ("丁", (0.70, 0.40, 0.10, 0.08)),
            ("戊", (0.30, 0.10, 0.10, 0.08)),
        ],
    )

    assert any(
        pair.secondary_line_indexes == (4,) and not pair.primary_line_indexes
        for pair in align_pages(primary, secondary).pairs
    ), "a line from the next column must stay unmatched"

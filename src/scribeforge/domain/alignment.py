from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import Enum
from itertools import pairwise

from scribeforge.domain.direction import resolve_page_direction
from scribeforge.domain.normalize import similarity_for_comparison
from scribeforge.domain.ocr import BlockType, BoundingBox, OCRLine, PageDirection, PageOCRResult
from scribeforge.domain.reading_order import reading_order_key
from scribeforge.domain.text_assembly import assemble_group_text

#: A hard cap, not merely a performance hint.  Larger groups make both the DP and
#: the resulting evidence harder to explain; a larger region must be reviewed in
#: several bounded pieces instead of causing an unbounded combination search.
MAX_GROUP_SIZE_LIMIT = 4
_DEFAULT_GROUP_SIZE = 3
_UNMATCHED_SCORE = -1.5
_MULTI_GROUP_PENALTY = 0.25
_CONSOLIDATION_REWARD = 2.25
_MIN_MULTI_SIMILARITY = 0.70


class ConflictKind(str, Enum):
    SUBSTITUTION = "substitution"
    INSERTION = "insertion"
    DELETION = "deletion"
    PUNCTUATION = "punctuation"


class AlignmentStatus(str, Enum):
    MATCHED = "matched"
    UNMATCHED = "unmatched"
    AMBIGUOUS = "ambiguous"


class AmbiguityReason(str, Enum):
    CLOSE_SCORES = "close_scores"
    COLUMN_MAPPING = "column_mapping"


@dataclass(frozen=True, slots=True)
class AlignmentConflict:
    kind: ConflictKind
    primary_text: str
    secondary_text: str
    primary_start: int
    primary_end: int
    secondary_start: int
    secondary_end: int


@dataclass(frozen=True, slots=True)
class AlignmentAlternative:
    """One uncommitted mapping in an ambiguous alignment region."""

    primary_line_indexes: tuple[int, ...]
    secondary_line_indexes: tuple[int, ...]
    score: float
    text_similarity: float
    cross_axis_distance: float

    def __post_init__(self) -> None:
        if not self.primary_line_indexes or not self.secondary_line_indexes:
            raise ValueError("an alignment alternative needs lines from both engines")
        _validate_indexes(self.primary_line_indexes, "primary")
        _validate_indexes(self.secondary_line_indexes, "secondary")


@dataclass(frozen=True, slots=True)
class AlignmentAmbiguity:
    """Why a region was not paired, with the competing evidence preserved."""

    reason: AmbiguityReason
    score_margin: float
    alternatives: tuple[AlignmentAlternative, ...]

    def __post_init__(self) -> None:
        if self.score_margin < 0:
            raise ValueError("ambiguity score margin must be non-negative")
        if len(self.alternatives) < 2:
            raise ValueError("an ambiguity needs at least two alternatives")


@dataclass(frozen=True, slots=True)
class LineAlignment:
    """A bounded group mapping, an unmatched line, or an ambiguous region.

    The two scalar indexes are the original v2-era fields and remain the first
    member of each group.  Consequently every old 1:1 record has exactly its old
    meaning.  New code must use the tuple fields, which contain *all* original
    OCR indexes in reading order.  No source text is stored or rewritten here.

    ``cross_axis_distance`` is the gap perpendicular to the reading direction:
    Y for horizontal pages and X for vertical pages.  ``vertical_distance`` is
    retained as a source-compatible alias.
    """

    primary_line_index: int | None
    secondary_line_index: int | None
    text_similarity: float
    cross_axis_distance: float | None
    conflicts: tuple[AlignmentConflict, ...]
    primary_line_indexes: tuple[int, ...] = ()
    secondary_line_indexes: tuple[int, ...] = ()
    status: AlignmentStatus = AlignmentStatus.MATCHED
    ambiguity: AlignmentAmbiguity | None = None

    def __post_init__(self) -> None:
        primary = self.primary_line_indexes
        secondary = self.secondary_line_indexes
        if not primary and self.primary_line_index is not None:
            primary = (self.primary_line_index,)
            object.__setattr__(self, "primary_line_indexes", primary)
        if not secondary and self.secondary_line_index is not None:
            secondary = (self.secondary_line_index,)
            object.__setattr__(self, "secondary_line_indexes", secondary)
        if primary and self.primary_line_index is None:
            object.__setattr__(self, "primary_line_index", primary[0])
        if secondary and self.secondary_line_index is None:
            object.__setattr__(self, "secondary_line_index", secondary[0])
        if primary and self.primary_line_index != primary[0]:
            raise ValueError("primary scalar index must be the first group member")
        if secondary and self.secondary_line_index != secondary[0]:
            raise ValueError("secondary scalar index must be the first group member")
        if primary:
            _validate_indexes(primary, "primary")
        if secondary:
            _validate_indexes(secondary, "secondary")
        if not primary and not secondary:
            raise ValueError("an alignment needs at least one original OCR line")
        if self.status is AlignmentStatus.MATCHED and (not primary or not secondary):
            object.__setattr__(self, "status", AlignmentStatus.UNMATCHED)
        if self.status is AlignmentStatus.UNMATCHED and primary and secondary:
            raise ValueError("an unmatched alignment cannot reference both engines")
        if self.status is AlignmentStatus.AMBIGUOUS:
            if not primary or not secondary or self.ambiguity is None:
                raise ValueError("an ambiguous alignment needs both sides and alternatives")
            primary_members = set(primary)
            secondary_members = set(secondary)
            if any(
                not set(alternative.primary_line_indexes).issubset(primary_members)
                or not set(alternative.secondary_line_indexes).issubset(secondary_members)
                for alternative in self.ambiguity.alternatives
            ):
                raise ValueError("ambiguity alternative references a line outside its region")
        elif self.ambiguity is not None:
            raise ValueError("ambiguity evidence requires ambiguous status")

    @property
    def vertical_distance(self) -> float | None:
        """Backwards-compatible alias for :attr:`cross_axis_distance`."""

        return self.cross_axis_distance

    @property
    def is_ambiguous(self) -> bool:
        return self.status is AlignmentStatus.AMBIGUOUS


@dataclass(frozen=True, slots=True)
class PageAlignment:
    page_index: int
    primary_engine: str
    secondary_engine: str
    pairs: tuple[LineAlignment, ...]
    direction: PageDirection = PageDirection.HORIZONTAL_LR

    @property
    def ambiguous_pairs(self) -> tuple[LineAlignment, ...]:
        return tuple(pair for pair in self.pairs if pair.is_ambiguous)


def _validate_indexes(indexes: tuple[int, ...], side: str) -> None:
    if any(index < 0 for index in indexes):
        raise ValueError(f"{side} line indexes must be non-negative")
    if len(set(indexes)) != len(indexes):
        raise ValueError(f"{side} line indexes must not repeat within a group")


def _center_x(line: OCRLine) -> float:
    return line.box.x + line.box.width / 2


def _is_punctuation(text: str) -> bool:
    return bool(text) and all(unicodedata.category(char).startswith("P") for char in text)


def _classify_replace(primary: str, secondary: str) -> ConflictKind:
    if _is_punctuation(primary) and _is_punctuation(secondary):
        return ConflictKind.PUNCTUATION
    return ConflictKind.SUBSTITUTION


def _diff_text(primary: str, secondary: str) -> tuple[AlignmentConflict, ...]:
    matcher = SequenceMatcher(a=primary, b=secondary, autojunk=False)
    conflicts: list[AlignmentConflict] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        left = primary[i1:i2]
        right = secondary[j1:j2]
        if tag == "replace":
            kind = _classify_replace(left, right)
        elif tag == "delete":
            kind = ConflictKind.DELETION
        else:
            kind = ConflictKind.INSERTION
        conflicts.append(AlignmentConflict(kind, left, right, i1, i2, j1, j2))
    return tuple(conflicts)


def _union_boxes_from_boxes(*boxes: BoundingBox) -> BoundingBox:
    if not boxes:
        raise ValueError("cannot compute the box of an empty box group")
    left = min(box.x for box in boxes)
    top = min(box.y for box in boxes)
    right = max(box.x + box.width for box in boxes)
    bottom = max(box.y + box.height for box in boxes)
    return BoundingBox(left, top, right - left, bottom - top)


def _union_boxes(lines: Sequence[OCRLine]) -> BoundingBox:
    if not lines:
        raise ValueError("cannot compute the box of an empty line group")
    return _union_boxes_from_boxes(*(line.box for line in lines))


def _overlap_ratio(
    first_start: float, first_end: float, second_start: float, second_end: float
) -> float:
    overlap = max(0.0, min(first_end, second_end) - max(first_start, second_start))
    shortest = min(first_end - first_start, second_end - second_start)
    return overlap / shortest if shortest > 0 else 0.0


def _interval_gap(
    first_start: float, first_end: float, second_start: float, second_end: float
) -> float:
    return max(0.0, first_start - second_end, second_start - first_end)


def _box_cross_center(box: BoundingBox, direction: PageDirection) -> float:
    return box.x + box.width / 2 if direction.is_vertical else box.y + box.height / 2


def _group_line_indexes_into_columns(
    lines: Sequence[OCRLine], direction: PageDirection, column_gap: float = 0.05
) -> list[list[int]]:
    """Cluster physical page columns by X geometry for every page direction.

    Horizontal lines stack in Y inside a column; vertical lines stack in Y too,
    while adjacent vertical *columns* differ in X.  The old direction-dependent
    main-axis grouping used Y for vertical pages and therefore could not hold a
    split vertical column together.  X-overlap handles short centred lines, but
    a large centre gap always wins over a small accidental overlap: that is what
    keeps left/right columns apart when their boxes nearly touch.
    """

    del direction  # X is the physical column-separation axis in both writing modes.
    if not lines:
        return []
    order = sorted(range(len(lines)), key=lambda i: (_center_x(lines[i]), i))
    columns: list[list[int]] = [[order[0]]]
    for index in order[1:]:
        previous = columns[-1][-1]
        current_line = lines[index]
        previous_line = lines[previous]
        centre_gap = abs(_center_x(current_line) - _center_x(previous_line))
        x_overlap = _overlap_ratio(
            current_line.box.x,
            current_line.box.x + current_line.box.width,
            previous_line.box.x,
            previous_line.box.x + previous_line.box.width,
        )
        if (
            centre_gap <= column_gap
            or (centre_gap <= column_gap * 2.5 and x_overlap >= 0.75)
            or (centre_gap <= column_gap * 4.0 and x_overlap >= 0.90)
        ):
            columns[-1].append(index)
        else:
            columns.append([index])
    return columns


@dataclass(frozen=True, slots=True)
class _Candidate:
    primary_line_indexes: tuple[int, ...]
    secondary_line_indexes: tuple[int, ...]
    score: float
    text_similarity: float
    cross_axis_distance: float | None


@dataclass(frozen=True, slots=True)
class _DPEntry:
    score: float
    previous: tuple[int, int, int] | None
    candidate: _Candidate | None


@dataclass(frozen=True, slots=True)
class _AlignedPath:
    score: float
    candidates: tuple[_Candidate, ...]


@dataclass(frozen=True, slots=True)
class _GroupProfile:
    indexes: tuple[int, ...]
    box: BoundingBox
    text: str
    roles: frozenset[BlockType]
    internally_adjacent: bool
    # True when any line in the group has missing bbox; the group's geometry
    # is unreliable and must not be used for geometric matching decisions.
    bbox_missing: bool = False


def _internally_adjacent(lines: Sequence[OCRLine], max_gap: float) -> bool:
    # A group with missing bbox cannot be verified as internally adjacent.
    if any(line.bbox_missing for line in lines):
        return False
    for first, second in pairwise(lines):
        gap = _interval_gap(
            first.box.y,
            first.box.y + first.box.height,
            second.box.y,
            second.box.y + second.box.height,
        )
        if gap > max_gap:
            return False
    return True


def _group_profile(
    result: PageOCRResult, indexes: tuple[int, ...], max_gap: float
) -> _GroupProfile:
    lines = [result.lines[index] for index in indexes]
    roles: set[BlockType] = set()
    for index in indexes:
        block = result.block_of_line(index)
        roles.add(BlockType.UNKNOWN if block is None else block.block_type)
    return _GroupProfile(
        indexes=indexes,
        box=_union_boxes(lines),
        text=assemble_group_text(line.text for line in lines),
        roles=frozenset(roles),
        internally_adjacent=_internally_adjacent(lines, max_gap),
        bbox_missing=any(line.bbox_missing for line in lines),
    )


def _group_profiles(
    result: PageOCRResult,
    order: tuple[int, ...],
    max_group_size: int,
    max_gap: float,
) -> dict[tuple[int, int], _GroupProfile]:
    """Compute each side's bounded runs once, not once per opposing run."""

    return {
        (start, count): _group_profile(result, order[start : start + count], max_gap)
        for start in range(len(order))
        for count in range(1, max_group_size + 1)
        if start + count <= len(order)
    }


def _roles_allow_group(primary: _GroupProfile, secondary: _GroupProfile) -> bool:
    """Apply declared block roles without inventing labels for unknown evidence.

    Two wholly unknown sides may form a geometry-constrained multiline candidate.
    When exactly one side has labels, a multiline candidate is allowed only when
    that side is uniformly ``TEXT``: ordinary PP-OCR has no layout output, and a
    blanket asymmetric ban made the default MinerU + PaddleOCR path unable to
    align any split body line.  A known title/header/footer/footnote never gains
    this relaxation, mixed known/unknown roles still fail, and all geometric hard
    gates below remain unchanged.  Unknown lines are not relabelled as text.
    """

    primary_known = primary.roles - {BlockType.UNKNOWN}
    secondary_known = secondary.roles - {BlockType.UNKNOWN}
    if len(primary.roles) > 1 or len(secondary.roles) > 1:
        return False
    if len(primary_known) > 1 or len(secondary_known) > 1:
        return False
    if primary_known and secondary_known and primary_known != secondary_known:
        return False
    asymmetric_evidence = bool(primary_known) != bool(secondary_known)
    multiline = len(primary.indexes) > 1 or len(secondary.indexes) > 1
    if not asymmetric_evidence or not multiline:
        return True
    known = primary_known or secondary_known
    return known == {BlockType.TEXT}


def _make_candidate(
    primary_order: tuple[int, ...],
    secondary_order: tuple[int, ...],
    primary_profiles: dict[tuple[int, int], _GroupProfile],
    secondary_profiles: dict[tuple[int, int], _GroupProfile],
    i: int,
    j: int,
    primary_count: int,
    secondary_count: int,
    direction: PageDirection,
    max_cross_axis_distance: float,
) -> _Candidate | None:
    primary_indexes = primary_order[i : i + primary_count]
    secondary_indexes = secondary_order[j : j + secondary_count]
    if primary_count == 0 or secondary_count == 0:
        return _Candidate(primary_indexes, secondary_indexes, _UNMATCHED_SCORE, 0.0, None)
    return _matched_profiles(
        primary_profiles[i, primary_count],
        secondary_profiles[j, secondary_count],
        direction,
        max_cross_axis_distance,
    )


def _matched_candidate(
    primary: PageOCRResult,
    secondary: PageOCRResult,
    primary_indexes: tuple[int, ...],
    secondary_indexes: tuple[int, ...],
    direction: PageDirection,
    max_cross_axis_distance: float,
) -> _Candidate | None:
    return _matched_profiles(
        _group_profile(primary, primary_indexes, max_cross_axis_distance),
        _group_profile(secondary, secondary_indexes, max_cross_axis_distance),
        direction,
        max_cross_axis_distance,
    )


def _matched_profiles(
    primary: _GroupProfile,
    secondary: _GroupProfile,
    direction: PageDirection,
    max_cross_axis_distance: float,
) -> _Candidate | None:
    if not _roles_allow_group(primary, secondary):
        return None
    if not primary.internally_adjacent or not secondary.internally_adjacent:
        return None
    # Geometry is a hard gate: when either side has missing bbox we cannot
    # verify cross-axis distance or main-axis overlap, so the group cannot be
    # matched.  This prevents faking geometry-based agreement from absent
    # coordinates.
    if primary.bbox_missing or secondary.bbox_missing:
        return None
    distance = abs(
        _box_cross_center(primary.box, direction) - _box_cross_center(secondary.box, direction)
    )
    # Geometry is a hard gate and is deliberately checked before SequenceMatcher.
    if distance > max_cross_axis_distance:
        return None
    if direction.is_vertical:
        main_gap = _interval_gap(
            primary.box.y,
            primary.box.y + primary.box.height,
            secondary.box.y,
            secondary.box.y + secondary.box.height,
        )
    else:
        main_gap = _interval_gap(
            primary.box.x,
            primary.box.x + primary.box.width,
            secondary.box.x,
            secondary.box.x + secondary.box.width,
        )
    if main_gap > 0.05:
        return None

    similarity = similarity_for_comparison(primary.text, secondary.text)
    if (
        len(primary.indexes) > 1 or len(secondary.indexes) > 1
    ) and similarity < _MIN_MULTI_SIMILARITY:
        return None
    spatial_score = max(0.0, 1.0 - distance / max_cross_axis_distance)
    extra_boundaries = len(primary.indexes) + len(secondary.indexes) - 2
    group_penalty = _MULTI_GROUP_PENALTY * extra_boundaries
    # Without a coverage reward, two mediocre 1:1 matches receive the spatial
    # base score twice and can beat one exact 2:2 partition of the same text.
    consolidation_reward = _CONSOLIDATION_REWARD * similarity * extra_boundaries
    score = 4.0 * similarity + 0.5 * spatial_score - group_penalty + consolidation_reward
    return _Candidate(primary.indexes, secondary.indexes, score, similarity, distance)


def _entry_order(entry: _DPEntry) -> tuple[float, int, int, int, tuple[int, ...], tuple[int, ...]]:
    candidate = entry.candidate
    previous = entry.previous or (0, 0, 0)
    return (
        -entry.score,
        previous[2],
        previous[0],
        previous[1],
        () if candidate is None else candidate.primary_line_indexes,
        () if candidate is None else candidate.secondary_line_indexes,
    )


def _add_entry(target: list[_DPEntry | None], entry: _DPEntry) -> None:
    entries = [item for item in target if item is not None]
    entries.append(entry)
    entries.sort(key=_entry_order)
    # Two complete paths are enough to recognise a near tie.  Keeping only two at
    # every state bounds memory and still preserves the global runner-up.
    target[:] = [*entries[:2], *([None] * max(0, 2 - len(entries)))]


def _reconstruct(entry: _DPEntry, states: list[list[list[_DPEntry | None]]]) -> _AlignedPath:
    candidates: list[_Candidate] = []
    current = entry
    while current.previous is not None:
        if current.candidate is None:
            raise RuntimeError("alignment backpointer is missing its candidate")
        candidates.append(current.candidate)
        i, j, rank = current.previous
        previous = states[i][j][rank]
        if previous is None:
            raise RuntimeError("alignment backpointer references an empty state")
        current = previous
    candidates.reverse()
    return _AlignedPath(entry.score, tuple(candidates))


def _two_best_paths(
    primary: PageOCRResult,
    secondary: PageOCRResult,
    primary_order: tuple[int, ...],
    secondary_order: tuple[int, ...],
    direction: PageDirection,
    max_cross_axis_distance: float,
    max_group_size: int,
) -> tuple[_AlignedPath, _AlignedPath | None]:
    """Constrained sequence alignment with bounded contiguous transitions.

    There are O(n*m) states and at most (K+1)^2-1 transitions per state.  Two
    backpointers per state preserve the best and runner-up complete paths without
    copying paths or storing an exponential set of group combinations.
    """

    n = len(primary_order)
    m = len(secondary_order)
    primary_profiles = _group_profiles(
        primary, primary_order, max_group_size, max_cross_axis_distance
    )
    secondary_profiles = _group_profiles(
        secondary, secondary_order, max_group_size, max_cross_axis_distance
    )
    states: list[list[list[_DPEntry | None]]] = [
        [[None, None] for _ in range(m + 1)] for _ in range(n + 1)
    ]
    states[0][0][0] = _DPEntry(0.0, None, None)

    for i in range(n + 1):
        for j in range(m + 1):
            # Entries at this state are final: every predecessor has smaller i/j.
            if all(previous is None for previous in states[i][j]):
                continue
            for primary_count in range(max_group_size + 1):
                if i + primary_count > n:
                    break
                for secondary_count in range(max_group_size + 1):
                    if j + secondary_count > m:
                        break
                    if primary_count == 0 and secondary_count == 0:
                        continue
                    if primary_count == 0 and secondary_count != 1:
                        continue
                    if secondary_count == 0 and primary_count != 1:
                        continue
                    candidate = _make_candidate(
                        primary_order,
                        secondary_order,
                        primary_profiles,
                        secondary_profiles,
                        i,
                        j,
                        primary_count,
                        secondary_count,
                        direction,
                        max_cross_axis_distance,
                    )
                    if candidate is None:
                        continue
                    for rank, previous in enumerate(states[i][j]):
                        if previous is None:
                            continue
                        entry = _DPEntry(
                            previous.score + candidate.score,
                            (i, j, rank),
                            candidate,
                        )
                        _add_entry(states[i + primary_count][j + secondary_count], entry)

    terminal = states[n][m]
    if terminal[0] is None:
        raise RuntimeError("unmatched transitions must make every sequence alignable")
    best = _reconstruct(terminal[0], states)
    second = None if terminal[1] is None else _reconstruct(terminal[1], states)
    return best, second


def _with_close_score_ambiguity(
    best: _AlignedPath,
    second: _AlignedPath | None,
    ambiguity_margin: float,
    primary_order: tuple[int, ...],
    secondary_order: tuple[int, ...],
) -> tuple[_Candidate | LineAlignment, ...]:
    if second is None or best.score - second.score > ambiguity_margin:
        return best.candidates
    best_candidates = set(best.candidates)
    second_candidates = set(second.candidates)
    changed = best_candidates ^ second_candidates
    alternatives = [
        candidate
        for candidate in changed
        if candidate.primary_line_indexes and candidate.secondary_line_indexes
    ]
    if len(alternatives) < 2:
        return best.candidates
    changed_primary = {index for candidate in changed for index in candidate.primary_line_indexes}
    changed_secondary = {
        index for candidate in changed for index in candidate.secondary_line_indexes
    }
    affected_primary = tuple(index for index in primary_order if index in changed_primary)
    affected_secondary = tuple(index for index in secondary_order if index in changed_secondary)
    if not affected_primary or not affected_secondary:
        return best.candidates
    alternatives.sort(
        key=lambda candidate: (
            -candidate.score,
            candidate.primary_line_indexes,
            candidate.secondary_line_indexes,
        )
    )
    ambiguity = AlignmentAmbiguity(
        AmbiguityReason.CLOSE_SCORES,
        max(0.0, best.score - second.score),
        tuple(
            AlignmentAlternative(
                candidate.primary_line_indexes,
                candidate.secondary_line_indexes,
                candidate.score,
                candidate.text_similarity,
                candidate.cross_axis_distance or 0.0,
            )
            for candidate in alternatives
        ),
    )
    leader = alternatives[0]
    ambiguous = LineAlignment(
        affected_primary[0],
        affected_secondary[0],
        leader.text_similarity,
        leader.cross_axis_distance,
        (),
        primary_line_indexes=affected_primary,
        secondary_line_indexes=affected_secondary,
        status=AlignmentStatus.AMBIGUOUS,
        ambiguity=ambiguity,
    )
    common = [candidate for candidate in best.candidates if candidate in second_candidates]
    return (*common, ambiguous)


def _improve_local_crossings(
    groups: tuple[_Candidate | LineAlignment, ...],
    primary: PageOCRResult,
    secondary: PageOCRResult,
    direction: PageDirection,
    max_cross_axis_distance: float,
    ambiguity_margin: float,
) -> tuple[_Candidate | LineAlignment, ...]:
    """Allow one strong 1:1 inversion inside overlapping two-line bands.

    Strict monotonic DP is right for printed reading order, but OCR engines can
    report two overlapping boxes in opposite orders.  A swap is considered only
    for adjacent 1:1 matches, only when both pairs of source boxes overlap in Y,
    and only when its total score beats the monotonic path by more than the
    ambiguity margin.  Otherwise the conservative DP result is retained.
    """

    if any(isinstance(group, LineAlignment) for group in groups):
        return groups
    candidates = [group for group in groups if isinstance(group, _Candidate)]
    result: list[_Candidate | LineAlignment] = []
    index = 0
    while index < len(candidates):
        if index + 1 >= len(candidates):
            result.append(candidates[index])
            break
        first = candidates[index]
        second = candidates[index + 1]
        if not (
            len(first.primary_line_indexes) == len(first.secondary_line_indexes) == 1
            and len(second.primary_line_indexes) == len(second.secondary_line_indexes) == 1
        ):
            result.append(first)
            index += 1
            continue
        primary_lines = [
            primary.lines[first.primary_line_indexes[0]],
            primary.lines[second.primary_line_indexes[0]],
        ]
        secondary_lines = [
            secondary.lines[first.secondary_line_indexes[0]],
            secondary.lines[second.secondary_line_indexes[0]],
        ]
        if not (
            _internally_adjacent(primary_lines, 0.0) and _internally_adjacent(secondary_lines, 0.0)
        ):
            result.append(first)
            index += 1
            continue
        crossed_first = _matched_candidate(
            primary,
            secondary,
            first.primary_line_indexes,
            second.secondary_line_indexes,
            direction,
            max_cross_axis_distance,
        )
        crossed_second = _matched_candidate(
            primary,
            secondary,
            second.primary_line_indexes,
            first.secondary_line_indexes,
            direction,
            max_cross_axis_distance,
        )
        improvement = float("-inf")
        if crossed_first is not None and crossed_second is not None:
            improvement = crossed_first.score + crossed_second.score - first.score - second.score
        if improvement > ambiguity_margin:
            assert crossed_first is not None and crossed_second is not None
            result.extend((crossed_first, crossed_second))
            index += 2
        else:
            result.append(first)
            index += 1
    return tuple(result)


def _column_score(primary_box: BoundingBox, secondary_box: BoundingBox) -> float | None:
    centre_gap = abs(
        primary_box.x + primary_box.width / 2 - secondary_box.x - secondary_box.width / 2
    )
    x_overlap = _overlap_ratio(
        primary_box.x,
        primary_box.x + primary_box.width,
        secondary_box.x,
        secondary_box.x + secondary_box.width,
    )
    # No zip-by-ordinal fallback: geometrically unrelated columns cannot pair.
    if centre_gap > 0.10 and x_overlap < 0.50:
        return None
    y_overlap = _overlap_ratio(
        primary_box.y,
        primary_box.y + primary_box.height,
        secondary_box.y,
        secondary_box.y + secondary_box.height,
    )
    return 3.0 * max(0.0, 1.0 - centre_gap / 0.20) + 2.0 * x_overlap + 0.5 * y_overlap


def _pair_columns(
    primary: PageOCRResult,
    secondary: PageOCRResult,
    primary_columns: list[list[int]],
    secondary_columns: list[list[int]],
    direction: PageDirection,
) -> tuple[list[tuple[list[int], list[int]]], tuple[LineAlignment, ...]]:
    """Monotonic geometric assignment with explicit structural uncertainty.

    Near-equal alternatives are excluded from the deterministic column DP, but
    are no longer flattened into unrelated unmatched lines.  Their connected
    region becomes one AMBIGUOUS group with the competing mappings, scores and
    every original line index preserved.
    """

    if not primary_columns or not secondary_columns:
        return [], ()
    primary_boxes = [_union_boxes([primary.lines[i] for i in column]) for column in primary_columns]
    secondary_boxes = [
        _union_boxes([secondary.lines[i] for i in column]) for column in secondary_columns
    ]
    scores: dict[tuple[int, int], float] = {}
    for p, primary_box in enumerate(primary_boxes):
        for s, secondary_box in enumerate(secondary_boxes):
            score = _column_score(primary_box, secondary_box)
            if score is None:
                continue
            scores[p, s] = score
    near_edges: set[tuple[int, int]] = set()

    def add_near_edges(edges: list[tuple[int, int]]) -> None:
        if len(edges) < 2:
            return
        highest = max(scores[edge] for edge in edges)
        near_edges.update(edge for edge in edges if highest - scores[edge] <= 0.05)

    for p in range(len(primary_columns)):
        add_near_edges([(p, s) for s in range(len(secondary_columns)) if (p, s) in scores])
    for s in range(len(secondary_columns)):
        add_near_edges([(p, s) for p in range(len(primary_columns)) if (p, s) in scores])

    # A row and a column can participate in overlapping near-equal choices.  A
    # union-find keeps the whole connected region together instead of emitting
    # duplicate review pairs that cite the same original OCR line.
    parent: dict[tuple[str, int], tuple[str, int]] = {}
    for p, s in near_edges:
        parent.setdefault(("p", p), ("p", p))
        parent.setdefault(("s", s), ("s", s))

    def find(node: tuple[str, int]) -> tuple[str, int]:
        root = node
        while parent[root] != root:
            root = parent[root]
        while parent[node] != node:
            following = parent[node]
            parent[node] = root
            node = following
        return root

    for p, s in near_edges:
        primary_root = find(("p", p))
        secondary_root = find(("s", s))
        if primary_root != secondary_root:
            parent[primary_root] = secondary_root

    components: dict[tuple[str, int], list[tuple[int, int]]] = {}
    for p, s in near_edges:
        components.setdefault(find(("p", p)), []).append((p, s))

    ambiguous_primary = {p for p, _s in near_edges}
    ambiguous_secondary = {s for _p, s in near_edges}
    geometric_scores = scores
    scores = {
        (p, s): score
        for (p, s), score in scores.items()
        if p not in ambiguous_primary and s not in ambiguous_secondary
    }

    structural_ambiguities: list[LineAlignment] = []
    for edges in components.values():
        candidates = sorted(set(edges))
        candidate_evidence: list[AlignmentAlternative] = []
        candidate_similarities: list[float] = []
        candidate_distances: list[float] = []
        for p, s in candidates:
            primary_indexes = tuple(
                sorted(
                    primary_columns[p],
                    key=lambda index: (
                        *reading_order_key(primary.lines[index], direction),
                        index,
                    ),
                )
            )
            secondary_indexes = tuple(
                sorted(
                    secondary_columns[s],
                    key=lambda index: (
                        *reading_order_key(secondary.lines[index], direction),
                        index,
                    ),
                )
            )
            primary_text = assemble_group_text(
                primary.lines[index].text for index in primary_indexes
            )
            secondary_text = assemble_group_text(
                secondary.lines[index].text for index in secondary_indexes
            )
            primary_box = _union_boxes([primary.lines[index] for index in primary_indexes])
            secondary_box = _union_boxes([secondary.lines[index] for index in secondary_indexes])
            distance = abs(
                _box_cross_center(primary_box, direction)
                - _box_cross_center(secondary_box, direction)
            )
            score = geometric_scores[p, s]
            similarity = similarity_for_comparison(primary_text, secondary_text)
            candidate_similarities.append(similarity)
            candidate_distances.append(distance)
            candidate_evidence.append(
                AlignmentAlternative(
                    primary_indexes,
                    secondary_indexes,
                    score,
                    similarity,
                    distance,
                )
            )
        if len(candidate_evidence) < 2:
            continue
        order = sorted(
            range(len(candidate_evidence)),
            key=lambda index: (
                -candidate_evidence[index].score,
                candidate_evidence[index].primary_line_indexes,
                candidate_evidence[index].secondary_line_indexes,
            ),
        )
        alternatives = tuple(candidate_evidence[index] for index in order)
        component_primary = {index for edge in candidates for index in primary_columns[edge[0]]}
        component_secondary = {index for edge in candidates for index in secondary_columns[edge[1]]}
        affected_primary = tuple(
            sorted(
                component_primary,
                key=lambda index: (*reading_order_key(primary.lines[index], direction), index),
            )
        )
        affected_secondary = tuple(
            sorted(
                component_secondary,
                key=lambda index: (*reading_order_key(secondary.lines[index], direction), index),
            )
        )
        leader = order[0]
        structural_ambiguities.append(
            LineAlignment(
                affected_primary[0],
                affected_secondary[0],
                candidate_similarities[leader],
                candidate_distances[leader],
                (),
                primary_line_indexes=affected_primary,
                secondary_line_indexes=affected_secondary,
                status=AlignmentStatus.AMBIGUOUS,
                ambiguity=AlignmentAmbiguity(
                    AmbiguityReason.COLUMN_MAPPING,
                    max(0.0, alternatives[0].score - alternatives[1].score),
                    alternatives,
                ),
            )
        )

    n = len(primary_columns)
    m = len(secondary_columns)
    values = [[float("-inf") for _ in range(m + 1)] for _ in range(n + 1)]
    moves: list[list[tuple[int, int, str] | None]] = [
        [None for _ in range(m + 1)] for _ in range(n + 1)
    ]
    values[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            if i == 0 and j == 0:
                continue
            options: list[tuple[float, int, tuple[int, int, str]]] = []
            if i and j and (i - 1, j - 1) in scores and values[i - 1][j - 1] != float("-inf"):
                options.append(
                    (values[i - 1][j - 1] + scores[i - 1, j - 1], 2, (i - 1, j - 1, "pair"))
                )
            if i and values[i - 1][j] != float("-inf"):
                options.append((values[i - 1][j] - 2.5, 1, (i - 1, j, "primary")))
            if j and values[i][j - 1] != float("-inf"):
                options.append((values[i][j - 1] - 2.5, 0, (i, j - 1, "secondary")))
            if not options:
                continue
            score, _preference, best_move = max(options, key=lambda option: (option[0], option[1]))
            values[i][j] = score
            moves[i][j] = best_move

    pairs: list[tuple[list[int], list[int]]] = []
    i, j = n, m
    while i or j:
        back_move = moves[i][j]
        if back_move is None:
            raise RuntimeError("column alignment lost a reachable backpointer")
        previous_i, previous_j, kind = back_move
        if kind == "pair":
            pairs.append((primary_columns[i - 1], secondary_columns[j - 1]))
        i, j = previous_i, previous_j
    pairs.reverse()
    return pairs, tuple(structural_ambiguities)


#: Minimum assembled-text similarity for a granularity re-join.  Deliberately
#: strict: this stage exists to recognise *the same paragraph printed at two
#: different granularities*, not to manufacture extra matches by loosening a
#: threshold.
_REJOIN_MIN_SIMILARITY = 0.85
#: Longest run of one-side lines that may be rejoined against a single line on
#: the other side.  Bounded so a runaway paragraph cannot swallow a column.
_REJOIN_MAX_RUN = 8
#: Maximum gap between consecutive lines of one run, in page units.
_REJOIN_MAX_GAP = 0.05
#: Both axes must overlap the opposite box by at least this fraction of the
#: shorter side, so text that merely shares a column is never rejoined.
_REJOIN_MIN_AXIS_OVERLAP = 0.5


def _reading_order_indexes(
    indexes: Sequence[int], lines: Sequence[OCRLine], direction: PageDirection
) -> list[int]:
    return sorted(indexes, key=lambda index: (*reading_order_key(lines[index], direction), index))


def _geometric_runs(
    order: Sequence[int], lines: Sequence[OCRLine], direction: PageDirection
) -> list[list[int]]:
    """Split reading-ordered indexes into runs of geometrically adjacent lines."""

    runs: list[list[int]] = []
    current: list[int] = []
    for index in order:
        if current:
            previous = lines[current[-1]].box
            box = lines[index].box
            if direction.is_vertical:
                gap = _interval_gap(
                    previous.x, previous.x + previous.width, box.x, box.x + box.width
                )
            else:
                gap = _interval_gap(
                    previous.y, previous.y + previous.height, box.y, box.y + box.height
                )
            if gap > _REJOIN_MAX_GAP:
                runs.append(current)
                current = []
        current.append(index)
        if len(current) >= _REJOIN_MAX_RUN:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    return runs


def _axes_overlap(first: BoundingBox, second: BoundingBox) -> bool:
    horizontal = _overlap_ratio(first.x, first.x + first.width, second.x, second.x + second.width)
    vertical = _overlap_ratio(first.y, first.y + first.height, second.y, second.y + second.height)
    return horizontal >= _REJOIN_MIN_AXIS_OVERLAP and vertical >= _REJOIN_MIN_AXIS_OVERLAP


def _union_box(lines: Sequence[OCRLine], indexes: Sequence[int]) -> BoundingBox:
    """Smallest box covering every line in ``indexes``.

    Absorption is judged against this envelope rather than any single line: a
    leftover has to overlap the *whole* opposite group's region, which is what
    keeps a footnote or the next column's first line from joining a paragraph
    it merely sits beside.
    """

    boxes = [lines[index].box for index in indexes]
    if not boxes:  # pragma: no cover - callers only pass non-empty groups
        raise ValueError("a union box needs at least one line")
    left = min(box.x for box in boxes)
    top = min(box.y for box in boxes)
    right = max(box.x + box.width for box in boxes)
    bottom = max(box.y + box.height for box in boxes)
    return BoundingBox(left, top, right - left, bottom - top)


def _best_rejoin(
    run: Sequence[int],
    candidates: Sequence[int],
    run_lines: Sequence[OCRLine],
    other_lines: Sequence[OCRLine],
    covered: set[int],
) -> tuple[int, float] | None:
    """Best opposite-side single line matching ``run``, or ``None``.

    Requires real box overlap *and* high assembled-text similarity, so a
    neighbouring paragraph in the same column can never be rejoined just
    because it is close.
    """

    if len(run) < 2:
        return None
    run_box = _union_boxes([run_lines[index] for index in run])
    run_text = assemble_group_text(run_lines[index].text for index in run)
    best: tuple[int, float] | None = None
    for index in candidates:
        if index in covered:
            continue
        other_box = other_lines[index].box
        if not _axes_overlap(run_box, other_box):
            continue
        similarity = similarity_for_comparison(run_text, other_lines[index].text)
        if similarity < _REJOIN_MIN_SIMILARITY:
            continue
        if best is None or similarity > best[1]:
            best = (index, similarity)
    return best


def _rebuilt_group(
    group: _Candidate | LineAlignment,
    primary_indexes: list[int],
    secondary_indexes: list[int],
    similarity: float,
    primary: PageOCRResult,
    secondary: PageOCRResult,
) -> _Candidate | LineAlignment:
    """Re-emit ``group`` with more members, preserving what made it special."""

    primary_text = assemble_group_text(primary.lines[i].text for i in primary_indexes)
    secondary_text = assemble_group_text(secondary.lines[i].text for i in secondary_indexes)
    conflicts = _diff_text(primary_text, secondary_text)
    if isinstance(group, _Candidate):
        return _Candidate(
            tuple(primary_indexes),
            tuple(secondary_indexes),
            4.0 * similarity,
            similarity,
            group.cross_axis_distance,
        )
    # LineAlignment is frozen and validates that the scalar index is the first
    # group member and that every ambiguity alternative stays inside the region,
    # both of which hold after adding members at reading-order positions.
    return LineAlignment(
        primary_indexes[0],
        secondary_indexes[0],
        similarity,
        group.cross_axis_distance,
        conflicts,
        primary_line_indexes=tuple(primary_indexes),
        secondary_line_indexes=tuple(secondary_indexes),
        status=group.status,
        ambiguity=group.ambiguity,
    )


def _reconcile_granularity(
    groups: list[_Candidate | LineAlignment],
    primary: PageOCRResult,
    secondary: PageOCRResult,
    direction: PageDirection,
) -> list[_Candidate | LineAlignment]:
    """Resolve granularity differences the line-level DP could not express.

    The DP caps group size, so a paragraph one engine prints as a single block
    is matched against only *some* of the other engine's visual lines; the
    leftovers survive inside ``groups`` as single-sided candidates scored at
    ``text_similarity = 0.0``.  This stage:

    1. grows an existing pair -- matched or ambiguous -- by absorbing
       geometrically adjacent leftovers whenever the assembled text moves
       strictly closer to the opposite side *and* the leftover overlaps the
       opposite group's envelope on both axes (a footnote below a paragraph
       improves the score while belonging to another region);
    2. pairs leftovers that remain on *both* sides into a new candidate;
    3. re-emits whatever is still unmatched, unchanged.

    Only indexes the DP left free are ever absorbed, so no verified pair is
    discarded, and each absorption must strictly improve similarity *and* clear
    ``_REJOIN_MIN_SIMILARITY``, so a neighbouring paragraph in the same column
    is never pulled in merely because it is close.  Ambiguity evidence survives
    a growth: the alternatives remain subsets of the enlarged region.
    """

    matched: list[_Candidate | LineAlignment] = []
    others: list[_Candidate | LineAlignment] = []
    leftover_primary: set[int] = set()
    leftover_secondary: set[int] = set()

    for group in groups:
        primary_indexes = group.primary_line_indexes
        secondary_indexes = group.secondary_line_indexes
        if primary_indexes and secondary_indexes:
            matched.append(group)
        elif isinstance(group, _Candidate):
            # Single-sided ambiguity/unmatched evidence is re-emitted verbatim;
            # only plain candidates act as absorbable leftovers.
            if primary_indexes:
                leftover_primary.update(primary_indexes)
            elif secondary_indexes:
                leftover_secondary.update(secondary_indexes)
            else:
                others.append(group)
        else:
            others.append(group)

    # Stage 1: absorb leftovers into a pair that only partly matched.
    expanded: list[_Candidate | LineAlignment] = []
    for group in matched:
        grown_primary = list(group.primary_line_indexes)
        grown_secondary = list(group.secondary_line_indexes)
        similarity = group.text_similarity
        absorbed = True
        while absorbed:
            absorbed = False
            for index in _reading_order_indexes(
                sorted(leftover_secondary), secondary.lines, direction
            ):
                if index in grown_secondary:
                    continue
                trial = _reading_order_indexes(
                    [*grown_secondary, index], secondary.lines, direction
                )
                if not _runs_are_adjacent(trial, secondary.lines, direction):
                    continue
                # Cross-side geometry: the leftover must overlap the opposite
                # group's whole envelope on both axes. Same-side adjacency plus
                # a better score is not enough -- a footnote directly below a
                # paragraph improves the concatenation while belonging to a
                # different region entirely. Prefer an unresolved pair over a
                # wrong merge.
                if not _axes_overlap(
                    _union_box(primary.lines, grown_primary), secondary.lines[index].box
                ):
                    continue
                primary_text = assemble_group_text(primary.lines[i].text for i in grown_primary)
                secondary_text = assemble_group_text(secondary.lines[i].text for i in trial)
                candidate = similarity_for_comparison(primary_text, secondary_text)
                if candidate <= similarity or candidate < _REJOIN_MIN_SIMILARITY:
                    continue
                grown_secondary = trial
                similarity = candidate
                leftover_secondary.discard(index)
                absorbed = True
                break
            if absorbed:
                continue
            for index in _reading_order_indexes(sorted(leftover_primary), primary.lines, direction):
                if index in grown_primary:
                    continue
                trial = _reading_order_indexes([*grown_primary, index], primary.lines, direction)
                if not _runs_are_adjacent(trial, primary.lines, direction):
                    continue
                if not _axes_overlap(
                    _union_box(secondary.lines, grown_secondary), primary.lines[index].box
                ):
                    continue
                primary_text = assemble_group_text(primary.lines[i].text for i in trial)
                secondary_text = assemble_group_text(
                    secondary.lines[i].text for i in grown_secondary
                )
                candidate = similarity_for_comparison(primary_text, secondary_text)
                if candidate <= similarity or candidate < _REJOIN_MIN_SIMILARITY:
                    continue
                grown_primary = trial
                similarity = candidate
                leftover_primary.discard(index)
                absorbed = True
                break

        if len(grown_primary) == len(group.primary_line_indexes) and len(grown_secondary) == len(
            group.secondary_line_indexes
        ):
            expanded.append(group)
        else:
            expanded.append(
                _rebuilt_group(
                    group, grown_primary, grown_secondary, similarity, primary, secondary
                )
            )

    # Stage 2: pair leftovers that survive on both sides.
    rejoined, joined_primary, joined_secondary = _rejoin_granularity_mismatch(
        primary,
        secondary,
        tuple(sorted(leftover_primary)),
        tuple(sorted(leftover_secondary)),
        direction,
    )
    leftover_primary -= joined_primary
    leftover_secondary -= joined_secondary

    result: list[_Candidate | LineAlignment] = [*expanded, *rejoined, *others]
    result.extend(
        _Candidate((index,), (), _UNMATCHED_SCORE, 0.0, None) for index in sorted(leftover_primary)
    )
    result.extend(
        _Candidate((), (index,), _UNMATCHED_SCORE, 0.0, None)
        for index in sorted(leftover_secondary)
    )
    return result


def _runs_are_adjacent(
    indexes: Sequence[int], lines: Sequence[OCRLine], direction: PageDirection
) -> bool:
    """True when every consecutive pair in ``indexes`` touches on the page."""

    ordered = list(indexes)
    if len(ordered) < 2:
        return True
    for first, second in pairwise(ordered):
        first_box = lines[first].box
        second_box = lines[second].box
        if direction.is_vertical:
            gap = _interval_gap(
                first_box.x,
                first_box.x + first_box.width,
                second_box.x,
                second_box.x + second_box.width,
            )
        else:
            gap = _interval_gap(
                first_box.y,
                first_box.y + first_box.height,
                second_box.y,
                second_box.y + second_box.height,
            )
        if gap > _REJOIN_MAX_GAP:
            return False
    return True


def _rejoin_granularity_mismatch(
    primary: PageOCRResult,
    secondary: PageOCRResult,
    unmatched_primary: Sequence[int],
    unmatched_secondary: Sequence[int],
    direction: PageDirection,
) -> tuple[list[_Candidate], set[int], set[int]]:
    """Re-join lines one engine split against a block the other kept whole.

    The line-level DP caps group size (``MAX_GROUP_SIZE_LIMIT``) so a runaway
    match cannot swallow the column.  That leaves a paragraph MinerU reports as
    one block only partly matched against PaddleOCR's five visual lines -- and
    every unmatched pair is stored with ``text_similarity = 0.0``, which is what
    drags a page's mean similarity towards zero even when both engines read the
    same words.

    This stage runs *after* the DP and only ever looks at indexes the DP left
    unmatched, so no existing pair is rewritten.  A join needs contiguous
    reading-order lines, geometric adjacency inside the run, box overlap against
    the opposite line, and assembled-text similarity at or above
    ``_REJOIN_MIN_SIMILARITY``; meeting all four recognises a genuine
    granularity difference rather than inventing agreement.
    """

    primary_order = _reading_order_indexes(unmatched_primary, primary.lines, direction)
    secondary_order = _reading_order_indexes(unmatched_secondary, secondary.lines, direction)

    covered_primary: set[int] = set()
    covered_secondary: set[int] = set()
    rejoined: list[_Candidate] = []

    # Envelope-guided rejoin: when one engine emits paragraph-level boxes (e.g.
    # MinerU) and the other emits single visual lines (e.g. PaddleOCR), blindly
    # slicing adjacent lines into fixed 8-line chunks splits across paragraph
    # boundaries and fails similarity. Match each unmatched box against the exact
    # reading-ordered subset of opposite unmatched lines overlapping its envelope
    # on both axes, tallest/largest envelopes first.
    def _box_iou(a: BoundingBox, b: BoundingBox) -> float:
        inter_x = max(0.0, min(a.x + a.width, b.x + b.width) - max(a.x, b.x))
        inter_y = max(0.0, min(a.y + a.height, b.y + b.height) - max(a.y, b.y))
        inter = inter_x * inter_y
        if inter <= 0.0:
            return 0.0
        union = a.width * a.height + b.width * b.height - inter
        return inter / union if union > 0.0 else 0.0

    def _is_strongly_elongated(box: BoundingBox) -> str | None:
        if box.width <= 0.0 or box.height <= 0.0:
            return None
        ratio = box.width / box.height
        if ratio >= 2.5:
            return "wide"
        if ratio <= 0.4:
            return "tall"
        return None

    def _same_orientation_and_iou(a: BoundingBox, b: BoundingBox, *, min_iou: float) -> bool:
        oa = _is_strongly_elongated(a)
        ob = _is_strongly_elongated(b)
        if oa is not None and ob is not None and oa != ob:
            return False
        return _box_iou(a, b) >= min_iou

    page_has_rotation_clash = any(
        not primary.lines[i].bbox_missing
        and not secondary.lines[j].bbox_missing
        and (oi := _is_strongly_elongated(primary.lines[i].box)) is not None
        and (oj := _is_strongly_elongated(secondary.lines[j].box)) is not None
        and oi != oj
        and _axes_overlap(primary.lines[i].box, secondary.lines[j].box)
        for i in primary_order
        for j in secondary_order
    )

    def _envelope_pass(
        envelope_order: Sequence[int],
        member_order: Sequence[int],
        envelope_lines: Sequence[OCRLine],
        member_lines: Sequence[OCRLine],
        covered_env: set[int],
        covered_mem: set[int],
        *,
        envelope_is_primary: bool,
    ) -> None:
        ranked = sorted(
            (
                i
                for i in envelope_order
                if i not in covered_env and not envelope_lines[i].bbox_missing
            ),
            key=lambda i: (
                -(envelope_lines[i].box.width * envelope_lines[i].box.height),
                i,
            ),
        )
        for env_idx in ranked:
            if env_idx in covered_env:
                continue
            env_box = envelope_lines[env_idx].box
            overlapping = [
                m_idx
                for m_idx in member_order
                if m_idx not in covered_mem
                and not member_lines[m_idx].bbox_missing
                and _axes_overlap(env_box, member_lines[m_idx].box)
            ]
            if not overlapping:
                continue
            if len(overlapping) == 1:
                # 1:1 rejoin is only for genuine same-box leftovers (e.g. a
                # footnote or short line stranded by an adjacent 1:N paragraph
                # mismatch). Require strong 2D IoU and compatible orientation,
                # and never override a page with rotated-box geometry clashes.
                if page_has_rotation_clash:
                    continue
                mem_box = member_lines[overlapping[0]].box
                if not _same_orientation_and_iou(env_box, mem_box, min_iou=0.30):
                    continue
            elif not _runs_are_adjacent(overlapping, member_lines, direction):
                continue
            assembled = assemble_group_text(member_lines[m_idx].text for m_idx in overlapping)
            similarity = similarity_for_comparison(envelope_lines[env_idx].text, assembled)
            if similarity < _REJOIN_MIN_SIMILARITY:
                continue
            covered_env.add(env_idx)
            covered_mem.update(overlapping)
            if envelope_is_primary:
                rejoined.append(
                    _Candidate((env_idx,), tuple(overlapping), 4.0 * similarity, similarity, 0.0)
                )
            else:
                rejoined.append(
                    _Candidate(tuple(overlapping), (env_idx,), 4.0 * similarity, similarity, 0.0)
                )

    _envelope_pass(
        primary_order,
        secondary_order,
        primary.lines,
        secondary.lines,
        covered_primary,
        covered_secondary,
        envelope_is_primary=True,
    )
    _envelope_pass(
        secondary_order,
        primary_order,
        secondary.lines,
        primary.lines,
        covered_secondary,
        covered_primary,
        envelope_is_primary=False,
    )

    rem_primary = [i for i in primary_order if i not in covered_primary]
    rem_secondary = [j for j in secondary_order if j not in covered_secondary]
    primary_runs = _geometric_runs(rem_primary, primary.lines, direction)
    secondary_runs = _geometric_runs(rem_secondary, secondary.lines, direction)

    # Longest runs first: a whole paragraph is stronger evidence than two words.
    ordered_primary = sorted(primary_runs, key=len, reverse=True)
    ordered_secondary = sorted(secondary_runs, key=len, reverse=True)

    for run in ordered_primary:
        match = _best_rejoin(
            run, secondary_order, primary.lines, secondary.lines, covered_secondary
        )
        if match is None:
            continue
        other_index, similarity = match
        covered_primary.update(run)
        covered_secondary.add(other_index)
        rejoined.append(
            _Candidate(
                tuple(run),
                (other_index,),
                4.0 * similarity,
                similarity,
                0.0,
            )
        )

    for run in ordered_secondary:
        if all(index in covered_secondary for index in run):
            continue
        run = [index for index in run if index not in covered_secondary]
        match = _best_rejoin(run, primary_order, secondary.lines, primary.lines, covered_primary)
        if match is None:
            continue
        other_index, similarity = match
        covered_secondary.update(run)
        covered_primary.add(other_index)
        rejoined.append(
            _Candidate(
                (other_index,),
                tuple(run),
                4.0 * similarity,
                similarity,
                0.0,
            )
        )

    return rejoined, covered_primary, covered_secondary


def _line_alignment(
    candidate: _Candidate,
    primary: PageOCRResult,
    secondary: PageOCRResult,
) -> LineAlignment:
    primary_indexes = candidate.primary_line_indexes
    secondary_indexes = candidate.secondary_line_indexes
    primary_text = assemble_group_text(primary.lines[index].text for index in primary_indexes)
    secondary_text = assemble_group_text(secondary.lines[index].text for index in secondary_indexes)
    if primary_indexes and secondary_indexes:
        conflicts = _diff_text(primary_text, secondary_text)
    elif primary_indexes:
        conflicts = (
            AlignmentConflict(
                ConflictKind.DELETION,
                primary_text,
                "",
                0,
                len(primary_text),
                0,
                0,
            ),
        )
    else:
        conflicts = (
            AlignmentConflict(
                ConflictKind.INSERTION,
                "",
                secondary_text,
                0,
                0,
                0,
                len(secondary_text),
            ),
        )
    return LineAlignment(
        primary_indexes[0] if primary_indexes else None,
        secondary_indexes[0] if secondary_indexes else None,
        candidate.text_similarity,
        candidate.cross_axis_distance,
        conflicts,
        primary_line_indexes=primary_indexes,
        secondary_line_indexes=secondary_indexes,
    )


def _box_overlaps_envelope(line: OCRLine, envelope: BoundingBox) -> bool:
    """True when ``line``'s box overlaps ``envelope`` on both X and Y axes.

    This is the hard geometric gate for granularity reconciliation: a leftover
    line is only absorbed into a matched pair when it sits inside the opposite
    side's envelope on both axes, so text from another region (a footnote, the
    next column) is never merged in just because it is adjacent in reading
    order.

    A line with missing bbox never overlaps any envelope: its geometry is
    absent, not zero.
    """

    if line.bbox_missing:
        return False
    x_overlap = (
        _overlap_ratio(
            line.box.x, line.box.x + line.box.width, envelope.x, envelope.x + envelope.width
        )
        > 0.0
    )
    y_overlap = (
        _overlap_ratio(
            line.box.y, line.box.y + line.box.height, envelope.y, envelope.y + envelope.height
        )
        > 0.0
    )
    return x_overlap and y_overlap


def _rebuilt_pair(
    pair: LineAlignment,
    primary: PageOCRResult,
    secondary: PageOCRResult,
    new_primary_indexes: tuple[int, ...],
    new_secondary_indexes: tuple[int, ...],
) -> LineAlignment:
    """Rebuild a matched pair with new group membership, re-scoring the text."""

    primary_text = assemble_group_text(primary.lines[i].text for i in new_primary_indexes)
    secondary_text = assemble_group_text(secondary.lines[j].text for j in new_secondary_indexes)
    new_sim = similarity_for_comparison(primary_text, secondary_text)
    conflicts = _diff_text(primary_text, secondary_text)
    return LineAlignment(
        new_primary_indexes[0],
        new_secondary_indexes[0],
        new_sim,
        pair.cross_axis_distance,
        conflicts,
        primary_line_indexes=new_primary_indexes,
        secondary_line_indexes=new_secondary_indexes,
    )


def _reconcile_leftovers(
    pairs: list[LineAlignment],
    primary: PageOCRResult,
    secondary: PageOCRResult,
) -> list[LineAlignment]:
    """Grow matched pairs by absorbing adjacent unmatched lines.

    A leftover line is absorbed only when all of:
      * the pair is not already a verified exact match (similarity 1.0 with no
        conflicts — those are never rewritten), and
      * the candidate line overlaps the opposite side's envelope on both axes,
        and
      * the assembled text becomes more similar than before.

    Iterates to a fixed point so absorptions can cascade (absorbing one line
    can widen the envelope enough to admit a neighbour).
    """

    result = list(pairs)
    primary_to_pair: dict[int, int] = {}
    secondary_to_pair: dict[int, int] = {}
    matched_pairs: list[int] = []
    matched_primary: set[int] = set()
    matched_secondary: set[int] = set()

    for pair_index, pair in enumerate(result):
        if pair.primary_line_indexes and pair.secondary_line_indexes:
            matched_pairs.append(pair_index)
            for i in pair.primary_line_indexes:
                primary_to_pair[i] = pair_index
                matched_primary.add(i)
            for j in pair.secondary_line_indexes:
                secondary_to_pair[j] = pair_index
                matched_secondary.add(j)

    changed = True
    while changed:
        changed = False
        for pair_index in matched_pairs:
            pair = result[pair_index]
            if pair.text_similarity == 1.0 and not pair.conflicts:
                continue  # verified exact match: never rewrite
            primary_indexes = list(pair.primary_line_indexes)
            secondary_indexes = list(pair.secondary_line_indexes)
            primary_env = _union_boxes([primary.lines[i] for i in primary_indexes])
            secondary_env = _union_boxes([secondary.lines[j] for j in secondary_indexes])

            grown = False
            # Absorb an adjacent unmatched PRIMARY line before/after the pair.
            for candidate in (primary_indexes[0] - 1, primary_indexes[-1] + 1):
                if (
                    0 <= candidate < len(primary.lines)
                    and candidate not in matched_primary
                    and _box_overlaps_envelope(primary.lines[candidate], secondary_env)
                ):
                    new_primary_indexes = tuple(sorted([*primary_indexes, candidate]))
                    new_sim = similarity_for_comparison(
                        assemble_group_text(primary.lines[i].text for i in new_primary_indexes),
                        assemble_group_text(secondary.lines[j].text for j in secondary_indexes),
                    )
                    if new_sim > pair.text_similarity:
                        result[pair_index] = _rebuilt_pair(
                            pair, primary, secondary, new_primary_indexes, tuple(secondary_indexes)
                        )
                        matched_primary.add(candidate)
                        primary_indexes = list(new_primary_indexes)
                        primary_env = _union_boxes([primary.lines[i] for i in primary_indexes])
                        pair = result[pair_index]
                        grown = True
                        changed = True
                        break
            if grown:
                continue

            # Absorb an adjacent unmatched SECONDARY line before/after the pair.
            for candidate in (secondary_indexes[0] - 1, secondary_indexes[-1] + 1):
                if (
                    0 <= candidate < len(secondary.lines)
                    and candidate not in matched_secondary
                    and _box_overlaps_envelope(secondary.lines[candidate], primary_env)
                ):
                    new_secondary_indexes = tuple(sorted([*secondary_indexes, candidate]))
                    new_sim = similarity_for_comparison(
                        assemble_group_text(primary.lines[i].text for i in primary_indexes),
                        assemble_group_text(secondary.lines[j].text for j in new_secondary_indexes),
                    )
                    if new_sim > pair.text_similarity:
                        result[pair_index] = _rebuilt_pair(
                            pair, primary, secondary, tuple(primary_indexes), new_secondary_indexes
                        )
                        matched_secondary.add(candidate)
                        secondary_indexes = list(new_secondary_indexes)
                        secondary_env = _union_boxes(
                            [secondary.lines[j] for j in secondary_indexes]
                        )
                        pair = result[pair_index]
                        grown = True
                        changed = True
                        break

    # Drop unmatched pairs whose lines were absorbed into matched pairs.
    kept: list[LineAlignment] = []
    for pair in result:
        if pair.primary_line_indexes and pair.secondary_line_indexes:
            kept.append(pair)  # matched pairs always stay
        elif not pair.primary_line_indexes:
            if not all(j in matched_secondary for j in pair.secondary_line_indexes):
                kept.append(pair)  # some secondary line still unmatched
        else:
            if not all(i in matched_primary for i in pair.primary_line_indexes):
                kept.append(pair)  # some primary line still unmatched

    return kept


def align_pages(
    primary: PageOCRResult,
    secondary: PageOCRResult,
    *,
    max_cross_axis_distance: float = 0.08,
    direction: PageDirection | None = None,
    max_group_size: int = _DEFAULT_GROUP_SIZE,
    ambiguity_margin: float = 0.20,
) -> PageAlignment:
    """Align two OCR pages with bounded groups and explicit ambiguity.

    Candidates are contiguous runs inside geometrically paired physical columns.
    Declared block roles, internal adjacency, cross-axis distance and main-axis
    overlap are hard constraints; text similarity is only one component of the
    score.  The DP maximises the complete column path rather than greedily taking
    the locally best pair.  If its best and runner-up paths differ by at most
    ``ambiguity_margin``, the affected lines become an AMBIGUOUS evidence group.

    For each paired column with n/m lines and group cap K, time is O(n*m*K^2)
    (plus sequence-comparison cost) and space is O(n*m); column assignment adds
    O(Cp*Cs).  K is limited to four even when a caller requests a larger value.
    """

    if primary.page_index != secondary.page_index:
        raise ValueError("OCR results must describe the same page")
    if max_cross_axis_distance <= 0:
        raise ValueError("cross-axis distance threshold must be positive")
    if not 1 <= max_group_size <= MAX_GROUP_SIZE_LIMIT:
        raise ValueError(f"max_group_size must be between 1 and {MAX_GROUP_SIZE_LIMIT}")
    if ambiguity_margin < 0:
        raise ValueError("ambiguity margin must be non-negative")

    page_direction = (
        direction if direction is not None else resolve_page_direction(primary, secondary)
    )
    primary_columns = _group_line_indexes_into_columns(primary.lines, page_direction)
    secondary_columns = _group_line_indexes_into_columns(secondary.lines, page_direction)
    paired_columns, column_ambiguities = _pair_columns(
        primary, secondary, primary_columns, secondary_columns, page_direction
    )

    groups: list[_Candidate | LineAlignment] = list(column_ambiguities)
    covered_primary: set[int] = {
        index for pair in column_ambiguities for index in pair.primary_line_indexes
    }
    covered_secondary: set[int] = {
        index for pair in column_ambiguities for index in pair.secondary_line_indexes
    }
    for primary_column, secondary_column in paired_columns:
        primary_order = tuple(
            sorted(
                primary_column,
                key=lambda index: (*reading_order_key(primary.lines[index], page_direction), index),
            )
        )
        secondary_order = tuple(
            sorted(
                secondary_column,
                key=lambda index: (
                    *reading_order_key(secondary.lines[index], page_direction),
                    index,
                ),
            )
        )
        best, second = _two_best_paths(
            primary,
            secondary,
            primary_order,
            secondary_order,
            page_direction,
            max_cross_axis_distance,
            max_group_size,
        )
        column_groups = _with_close_score_ambiguity(
            best, second, ambiguity_margin, primary_order, secondary_order
        )
        column_groups = _improve_local_crossings(
            column_groups,
            primary,
            secondary,
            page_direction,
            max_cross_axis_distance,
            ambiguity_margin,
        )
        groups.extend(column_groups)
        covered_primary.update(primary_column)
        covered_secondary.update(secondary_column)

    # Unpaired columns remain unmatched; ambiguous columns already carry their
    # complete region and alternatives above and must not be duplicated here.
    for index in range(len(primary.lines)):
        if index not in covered_primary:
            groups.append(_Candidate((index,), (), _UNMATCHED_SCORE, 0.0, None))
    for index in range(len(secondary.lines)):
        if index not in covered_secondary:
            groups.append(_Candidate((), (index,), _UNMATCHED_SCORE, 0.0, None))

    # Granularity reconcile: one engine printed a paragraph the other split into
    # visual lines, and the DP's group cap cannot express that. Absorb leftovers
    # into the pair that only partly matched, then pair whatever survives on both
    # sides. Only indexes the DP left free are ever touched, so no verified pair
    # is discarded -- and a page whose engines read the same words no longer
    # stores every such pair at similarity 0.0.
    groups = _reconcile_granularity(groups, primary, secondary, page_direction)

    pairs = [
        group if isinstance(group, LineAlignment) else _line_alignment(group, primary, secondary)
        for group in groups
    ]
    # Granularity reconciliation: absorb leftover lines into neighbouring
    # matched pairs when geometry overlaps and text similarity improves.
    pairs = _reconcile_leftovers(pairs, primary, secondary)
    order = sorted(
        range(len(pairs)),
        key=lambda index: (
            *reading_order_key(
                _pair_reference_line(pairs[index], primary, secondary), page_direction
            ),
            pairs[index].primary_line_indexes,
            pairs[index].secondary_line_indexes,
        ),
    )
    return PageAlignment(
        page_index=primary.page_index,
        primary_engine=primary.engine,
        secondary_engine=secondary.engine,
        pairs=tuple(pairs[index] for index in order),
        direction=page_direction,
    )


def _pair_reference_line(
    pair: LineAlignment,
    primary: PageOCRResult,
    secondary: PageOCRResult,
) -> OCRLine:
    """Synthetic union used only for sorting; source lines remain untouched."""

    lines = [primary.lines[index] for index in pair.primary_line_indexes]
    lines.extend(secondary.lines[index] for index in pair.secondary_line_indexes)
    return OCRLine("", _union_boxes(lines))

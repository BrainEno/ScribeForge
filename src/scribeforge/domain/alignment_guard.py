"""Read-only guard detecting duplicate unpaired rows across OCR engines.

When dual-engine alignment is stale or leaves a split-granularity mismatch
unpaired, both engines can emit the same line independently (one ``primary-only``
pair and one or more nearby ``secondary-only`` pairs, or vice versa).  At export
time, accepting both silently prints the same poem or prose line twice
(issue #324).

This module is pure and conservative:

* Only **unpaired** pairs are compared, so legitimate repeated refrains in
  poetry/songs that both engines matched are never flagged.
* Supports both 1:1 and bounded 1:N / N:1 contiguous unpaired runs (up to
  ``max_group_span`` pairs on one side) to catch split-granularity duplicates
  where one engine emitted a single block and the other emitted several lines.
* Exact folded equality matches even short lines (1+ word characters), while
  fuzzy similarity or substring containment requires at least ``min_fuzzy_chars``
  word characters to avoid false positives on isolated page numbers or noise.
* Already-suppressed pairs (dropped furniture or explicit empty decisions) can
  be excluded via ``ignored_pair_indexes``.
* Text is never mutated; findings are diagnostic evidence for readiness checks
  and escalation queues.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Collection
from dataclasses import dataclass

from scribeforge.domain.alignment import LineAlignment, PageAlignment
from scribeforge.domain.normalize import fold_for_alignment, similarity_for_comparison
from scribeforge.domain.ocr import PageOCRResult
from scribeforge.domain.text_assembly import assemble_group_text

__all__ = [
    "DuplicateUnpairedFinding",
    "detect_duplicate_unpaired_pairs",
]


@dataclass(frozen=True, slots=True)
class DuplicateUnpairedFinding:
    """Primary-only unpaired pair(s) that likely duplicate nearby secondary-only pair(s)."""

    page_index: int
    pair_index: int
    conflicting_pair_index: int
    similarity: float
    primary_text: str
    secondary_text: str
    primary_pair_indexes: tuple[int, ...] = ()
    secondary_pair_indexes: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if not self.primary_pair_indexes:
            object.__setattr__(self, "primary_pair_indexes", (self.pair_index,))
        if not self.secondary_pair_indexes:
            object.__setattr__(self, "secondary_pair_indexes", (self.conflicting_pair_index,))

    def warning(self) -> str:
        primary_label = _format_pair_indexes(self.primary_pair_indexes)
        secondary_label = _format_pair_indexes(self.secondary_pair_indexes)
        primary_preview = _preview(self.primary_text)
        secondary_preview = _preview(self.secondary_text)
        return (
            f"unpaired {primary_label} (primary-only) overlaps unpaired "
            f"{secondary_label} (secondary-only) with similarity "
            f"{self.similarity:.2f}: {primary_preview!r} vs {secondary_preview!r}; "
            "re-align this page or escalate to agent review before exporting"
        )


def _format_pair_indexes(indexes: tuple[int, ...]) -> str:
    if len(indexes) == 1:
        return f"pair {indexes[0]}"
    return f"pairs {','.join(str(i) for i in indexes)}"


def _preview(text: str, limit: int = 48) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1] + "…"


def _pair_text(result: PageOCRResult, indexes: tuple[int, ...]) -> str:
    return assemble_group_text(result.lines[i].text for i in indexes)


def _content_char_count(folded: str) -> int:
    return sum(
        1 for ch in folded if not ch.isspace() and not unicodedata.category(ch).startswith("P")
    )


def _group_matches(
    primary_folded: str,
    secondary_folded: str,
    primary_raw: str,
    secondary_raw: str,
    *,
    min_similarity: float,
    min_fuzzy_chars: int,
) -> float | None:
    p_chars = _content_char_count(primary_folded)
    s_chars = _content_char_count(secondary_folded)
    if p_chars == 0 or s_chars == 0:
        return None
    if primary_folded == secondary_folded:
        return 1.0
    if min(p_chars, s_chars) < min_fuzzy_chars:
        return None
    if primary_folded in secondary_folded or secondary_folded in primary_folded:
        shorter = min(len(primary_folded), len(secondary_folded))
        longer = max(len(primary_folded), len(secondary_folded))
        # Require meaningful coverage so a short phrase inside a giant block
        # doesn't falsely flag unrelated lines.
        if longer > 0 and shorter / longer >= 0.45:
            return similarity_for_comparison(primary_raw, secondary_raw)
    score = similarity_for_comparison(primary_raw, secondary_raw)
    if score >= min_similarity:
        return score
    return None


@dataclass(frozen=True, slots=True)
class _UnpairedGroup:
    pair_indexes: tuple[int, ...]
    raw_text: str
    folded_text: str

    @property
    def span(self) -> int:
        return len(self.pair_indexes)

    def distance_to(self, other: _UnpairedGroup) -> int:
        if self.pair_indexes[-1] < other.pair_indexes[0]:
            return other.pair_indexes[0] - self.pair_indexes[-1]
        if other.pair_indexes[-1] < self.pair_indexes[0]:
            return self.pair_indexes[0] - other.pair_indexes[-1]
        return 0


def _build_groups(
    items: list[tuple[int, LineAlignment, str]],
    *,
    max_group_span: int,
    max_internal_gap: int,
) -> list[_UnpairedGroup]:
    groups: list[_UnpairedGroup] = []
    count = len(items)
    for start in range(count):
        pair_idxs: list[int] = []
        raw_parts: list[str] = []
        for offset in range(max_group_span):
            pos = start + offset
            if pos >= count:
                break
            pair_idx, _pair, raw = items[pos]
            if pair_idxs and pair_idx - pair_idxs[-1] > max_internal_gap:
                break
            pair_idxs.append(pair_idx)
            raw_parts.append(raw)
            assembled = assemble_group_text(raw_parts)
            groups.append(
                _UnpairedGroup(
                    pair_indexes=tuple(pair_idxs),
                    raw_text=assembled,
                    folded_text=fold_for_alignment(assembled),
                )
            )
    return groups


def detect_duplicate_unpaired_pairs(
    page_index: int,
    alignment: PageAlignment,
    primary_result: PageOCRResult,
    secondary_result: PageOCRResult,
    *,
    window: int = 12,
    min_similarity: float = 0.80,
    min_fuzzy_chars: int = 4,
    max_group_span: int = 4,
    ignored_pair_indexes: Collection[int] = (),
) -> tuple[DuplicateUnpairedFinding, ...]:
    """Return likely duplicate pairs among unpaired primary-only and secondary-only rows."""

    if window < 1:
        raise ValueError("window must be positive")
    if max_group_span < 1:
        raise ValueError("max_group_span must be positive")

    ignored = frozenset(ignored_pair_indexes)
    primary_only: list[tuple[int, LineAlignment, str]] = []
    secondary_only: list[tuple[int, LineAlignment, str]] = []

    for pair_index, pair in enumerate(alignment.pairs):
        if pair_index in ignored:
            continue
        if pair.primary_line_indexes and not pair.secondary_line_indexes:
            primary_only.append(
                (pair_index, pair, _pair_text(primary_result, pair.primary_line_indexes))
            )
        elif pair.secondary_line_indexes and not pair.primary_line_indexes:
            secondary_only.append(
                (pair_index, pair, _pair_text(secondary_result, pair.secondary_line_indexes))
            )

    if not primary_only or not secondary_only:
        return ()

    # Allow small gaps (up to 2) between unpaired lines of the same engine so a
    # split block interleaved with the opposite side's unmatched row still groups.
    p_groups = _build_groups(primary_only, max_group_span=max_group_span, max_internal_gap=2)
    s_groups = _build_groups(secondary_only, max_group_span=max_group_span, max_internal_gap=2)

    candidates: list[tuple[float, int, int, _UnpairedGroup, _UnpairedGroup]] = []
    for p_group in p_groups:
        for s_group in s_groups:
            # Restrict multi-pair grouping to 1:N or N:1 so two unrelated
            # 1:1 duplicates don't get merged into one synthetic 2:2 finding.
            if p_group.span > 1 and s_group.span > 1:
                continue
            distance = p_group.distance_to(s_group)
            if distance > window:
                continue
            score = _group_matches(
                p_group.folded_text,
                s_group.folded_text,
                p_group.raw_text,
                s_group.raw_text,
                min_similarity=min_similarity,
                min_fuzzy_chars=min_fuzzy_chars,
            )
            if score is not None:
                # A multi-pair group must strictly improve similarity over any
                # individual constituent pair so unrelated neighbors (e.g. a
                # stray page number) are never absorbed into a match.
                if (
                    p_group.span > 1
                    and max(
                        similarity_for_comparison(
                            _pair_text(primary_result, alignment.pairs[i].primary_line_indexes),
                            s_group.raw_text,
                        )
                        for i in p_group.pair_indexes
                    )
                    >= score
                ):
                    continue
                if (
                    s_group.span > 1
                    and max(
                        similarity_for_comparison(
                            p_group.raw_text,
                            _pair_text(secondary_result, alignment.pairs[j].secondary_line_indexes),
                        )
                        for j in s_group.pair_indexes
                    )
                    >= score
                ):
                    continue
                # Prefer higher similarity, then larger explained coverage (so
                # a complete 1:3 match beats a partial 1:1 substring match),
                # then closer proximity.
                coverage = p_group.span + s_group.span
                candidates.append((score, coverage, -distance, p_group, s_group))

    candidates.sort(
        key=lambda item: (
            round(item[0], 4),
            item[1],
            item[2],
            -item[3].pair_indexes[0],
            -item[4].pair_indexes[0],
        ),
        reverse=True,
    )

    used_primary: set[int] = set()
    used_secondary: set[int] = set()
    findings: list[DuplicateUnpairedFinding] = []
    for score, _coverage, _neg_dist, p_group, s_group in candidates:
        if any(idx in used_primary for idx in p_group.pair_indexes) or any(
            idx in used_secondary for idx in s_group.pair_indexes
        ):
            continue
        used_primary.update(p_group.pair_indexes)
        used_secondary.update(s_group.pair_indexes)
        findings.append(
            DuplicateUnpairedFinding(
                page_index=page_index,
                pair_index=p_group.pair_indexes[0],
                conflicting_pair_index=s_group.pair_indexes[0],
                similarity=score,
                primary_text=p_group.raw_text,
                secondary_text=s_group.raw_text,
                primary_pair_indexes=p_group.pair_indexes,
                secondary_pair_indexes=s_group.pair_indexes,
            )
        )

    findings.sort(key=lambda item: item.pair_index)
    return tuple(findings)

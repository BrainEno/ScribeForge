"""Human Correction Cost telemetry for dual-engine OCR verification.

Measures the practical proofreading burden of a verified book rather than raw
character error rate alone:

- ``review_candidates_per_100_pages``: how many review items a proofreader must
  inspect per 100 scanned pages.
- ``estimated_minutes_per_100_pages``: transparent, reproducible time estimate
  weighted by risk category (punctuation-only checks are faster than missing
  lines or substantive text disagreements).
- ``repeated_patterns`` & ``dedup_savings_pairs``: systematic identical OCR
  disagreements across the book that batch find-and-resolve can settle once
  instead of N times.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from scribeforge.domain.alignment import PageAlignment
from scribeforge.domain.risk import PairRisk, ReviewCandidate, RiskReason

#: Conservative per-item human inspection seconds by dominant risk class.
_SECONDS_PUNCTUATION_OR_VARIANT = 2.5
_SECONDS_LOW_CONFIDENCE = 4.0
_SECONDS_TEXT_OR_MISSING = 6.0
_SECONDS_AMBIGUOUS = 9.0


@dataclass(frozen=True, slots=True)
class RepeatedDisagreementPattern:
    """An identical (kind, primary_text, secondary_text) conflict repeating across pages."""

    kind: str
    primary_text: str
    secondary_text: str
    occurrences: int

    @property
    def batch_savings(self) -> int:
        return max(0, self.occurrences - 1)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "primary_text": self.primary_text,
            "secondary_text": self.secondary_text,
            "occurrences": self.occurrences,
            "batch_savings": self.batch_savings,
        }


@dataclass(frozen=True, slots=True)
class HumanCorrectionCostReport:
    """Reproducible Human Correction Cost summary across a book or sample."""

    pages: int
    total_pairs: int
    auto_clean_pairs: int
    review_candidate_pairs: int
    by_reason: dict[str, int]
    repeated_patterns: tuple[RepeatedDisagreementPattern, ...]
    dedup_savings_pairs: int
    estimated_seconds_raw: float
    estimated_seconds_after_batch_dedup: float

    @property
    def auto_clean_rate(self) -> float:
        return self.auto_clean_pairs / self.total_pairs if self.total_pairs else 1.0

    @property
    def review_candidates_per_page(self) -> float:
        return self.review_candidate_pairs / self.pages if self.pages else 0.0

    @property
    def review_candidates_per_100_pages(self) -> float:
        return self.review_candidates_per_page * 100.0

    @property
    def effective_review_pairs_after_batch_dedup(self) -> int:
        return max(0, self.review_candidate_pairs - self.dedup_savings_pairs)

    @property
    def estimated_minutes_per_100_pages(self) -> float:
        if not self.pages:
            return 0.0
        return (self.estimated_seconds_raw / 60.0) * (100.0 / self.pages)

    @property
    def estimated_minutes_per_100_pages_after_batch_dedup(self) -> float:
        if not self.pages:
            return 0.0
        return (self.estimated_seconds_after_batch_dedup / 60.0) * (100.0 / self.pages)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pages": self.pages,
            "total_pairs": self.total_pairs,
            "auto_clean_pairs": self.auto_clean_pairs,
            "auto_clean_rate": round(self.auto_clean_rate, 4),
            "review_candidate_pairs": self.review_candidate_pairs,
            "review_candidates_per_page": round(self.review_candidates_per_page, 2),
            "review_candidates_per_100_pages": round(self.review_candidates_per_100_pages, 1),
            "effective_review_pairs_after_batch_dedup": self.effective_review_pairs_after_batch_dedup,
            "dedup_savings_pairs": self.dedup_savings_pairs,
            "estimated_minutes_per_100_pages": round(self.estimated_minutes_per_100_pages, 1),
            "estimated_minutes_per_100_pages_after_batch_dedup": round(
                self.estimated_minutes_per_100_pages_after_batch_dedup, 1
            ),
            "by_reason": dict(self.by_reason),
            "top_repeated_patterns": [p.to_dict() for p in self.repeated_patterns],
        }


def _candidate_seconds(reasons: tuple[RiskReason, ...]) -> float:
    reason_set = set(reasons)
    if RiskReason.ALIGNMENT_AMBIGUITY in reason_set:
        return _SECONDS_AMBIGUOUS
    if (
        RiskReason.TEXT_DISAGREEMENT in reason_set
        or RiskReason.MISSING_OR_EXTRA_LINE in reason_set
        or RiskReason.UNICODE_ANOMALY in reason_set
        or RiskReason.SPATIAL_MISMATCH in reason_set
    ):
        return _SECONDS_TEXT_OR_MISSING
    if RiskReason.LOW_CONFIDENCE in reason_set:
        return _SECONDS_LOW_CONFIDENCE
    return _SECONDS_PUNCTUATION_OR_VARIANT


def measure_human_correction_cost(
    page_results: Sequence[tuple[PageAlignment, tuple[PairRisk, ...], tuple[ReviewCandidate, ...]]],
    *,
    top_n_patterns: int = 20,
    min_pattern_occurrences: int = 2,
) -> HumanCorrectionCostReport:
    """Compute Human Correction Cost from aligned, risk-scored pages."""

    pages = len(page_results)
    total_pairs = 0
    review_candidate_pairs = 0
    reason_counts: Counter[str] = Counter()
    pattern_counts: Counter[tuple[str, str, str]] = Counter()
    pair_signature_counts: Counter[tuple[tuple[str, str, str], ...]] = Counter()
    pair_signature_seconds: dict[tuple[tuple[str, str, str], ...], float] = {}
    estimated_seconds_raw = 0.0

    for alignment, _risks, candidates in page_results:
        total_pairs += len(alignment.pairs)
        review_candidate_pairs += len(candidates)
        for cand in candidates:
            secs = _candidate_seconds(cand.reasons)
            estimated_seconds_raw += secs
            for reason in cand.reasons:
                reason_counts[reason.value] += 1
            pair = alignment.pairs[cand.pair_index]
            if not pair.conflicts:
                continue
            sig: list[tuple[str, str, str]] = []
            for conflict in pair.conflicts:
                key = (conflict.kind.value, conflict.primary_text, conflict.secondary_text)
                pattern_counts[key] += 1
                sig.append(key)
            sig_tuple = tuple(sig)
            pair_signature_counts[sig_tuple] += 1
            pair_signature_seconds[sig_tuple] = min(
                pair_signature_seconds.get(sig_tuple, secs), secs
            )

    repeated = tuple(
        RepeatedDisagreementPattern(
            kind=kind,
            primary_text=primary_text,
            secondary_text=secondary_text,
            occurrences=count,
        )
        for (kind, primary_text, secondary_text), count in pattern_counts.most_common(
            top_n_patterns
        )
        if count >= min_pattern_occurrences
    )

    dedup_savings_pairs = 0
    dedup_seconds_saved = 0.0
    for sig_tuple, count in pair_signature_counts.items():
        if count >= min_pattern_occurrences:
            saved = count - 1
            dedup_savings_pairs += saved
            dedup_seconds_saved += saved * pair_signature_seconds[sig_tuple]

    estimated_seconds_after_batch = max(0.0, estimated_seconds_raw - dedup_seconds_saved)
    auto_clean_pairs = max(0, total_pairs - review_candidate_pairs)

    return HumanCorrectionCostReport(
        pages=pages,
        total_pairs=total_pairs,
        auto_clean_pairs=auto_clean_pairs,
        review_candidate_pairs=review_candidate_pairs,
        by_reason=dict(reason_counts.most_common()),
        repeated_patterns=repeated,
        dedup_savings_pairs=dedup_savings_pairs,
        estimated_seconds_raw=estimated_seconds_raw,
        estimated_seconds_after_batch_dedup=estimated_seconds_after_batch,
    )

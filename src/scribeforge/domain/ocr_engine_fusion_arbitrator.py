"""Multi-engine OCR candidate fusion & deterministic confidence arbitrator.

When ScribeForge runs dual or triple OCR engines on degraded historical pages,
this module scores aligned line candidates and decides whether to:
- ``AUTO_ACCEPT`` a unanimous or high-margin winner;
- ``PREFER_WITH_FLAG`` select a clear winner while marking for spot-check; or
- ``ESCALATE_REVIEW`` route to the human proofing queue when engines disagree
  materially or all candidates exhibit optical corruption (mojibake / gibberish).
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum


class ArbitrationOutcome(str, Enum):
    """Decision state for an aligned OCR line."""

    AUTO_ACCEPT = "auto_accept"
    PREFER_WITH_FLAG = "prefer_with_flag"
    ESCALATE_REVIEW = "escalate_review"


@dataclass(frozen=True, slots=True)
class EngineCandidate:
    """Single OCR engine output for an aligned line."""

    engine_name: str
    text: str
    confidence: float  # 0.0 .. 1.0


@dataclass(frozen=True, slots=True)
class ScoredCandidate:
    """Candidate augmented with linguistic & optical quality heuristics."""

    engine_name: str
    text: str
    raw_confidence: float
    composite_score: float
    penalties: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LineArbitrationDecision:
    """Arbitration verdict for a single aligned line."""

    line_index: int
    outcome: ArbitrationOutcome
    selected_engine: str
    selected_text: str
    agreement_ratio: float
    margin: float
    scored_candidates: tuple[ScoredCandidate, ...]
    rationale: str


@dataclass(frozen=True, slots=True)
class PageFusionReport:
    """Page-level summary of multi-engine OCR arbitration."""

    page_number: int
    decisions: tuple[LineArbitrationDecision, ...]
    auto_accepted: int
    flagged: int
    escalated: int
    engine_win_counts: dict[str, int]

    @property
    def automation_rate(self) -> float:
        total = len(self.decisions)
        if total == 0:
            return 1.0
        return round(self.auto_accepted / total, 4)


_REPLACEMENT_CHAR_RE = re.compile(r"[\ufffd\x00-\x08\x0b\x0c\x0e-\x1f]")
_GIBBERISH_SYMBOL_RE = re.compile(r"[|~^\\`@#$%]{2,}")
_PAIR_CHECK = (("(", ")"), ("（", "）"), ("《", "》"), ("「", "」"))


def score_candidate(candidate: EngineCandidate) -> ScoredCandidate:
    """Compute a composite quality score combining OCR confidence & text sanity."""
    text = candidate.text.strip()
    penalties: list[str] = []
    score = max(0.0, min(1.0, candidate.confidence))

    if not text:
        return ScoredCandidate(
            engine_name=candidate.engine_name,
            text=text,
            raw_confidence=candidate.confidence,
            composite_score=0.0,
            penalties=("empty_text",),
        )

    if _REPLACEMENT_CHAR_RE.search(text):
        score -= 0.45
        penalties.append("replacement_or_control_char")

    if _GIBBERISH_SYMBOL_RE.search(text):
        score -= 0.25
        penalties.append("gibberish_symbol_run")

    # Unbalanced paired punctuation penalty.
    unbalanced = 0
    for op, cl in _PAIR_CHECK:
        if text.count(op) != text.count(cl):
            unbalanced += 1
    if unbalanced:
        score -= min(0.15, unbalanced * 0.06)
        penalties.append(f"unbalanced_pairs:{unbalanced}")

    # Excessive isolated single-character noise ratio in Latin lines.
    tokens = text.split()
    if len(tokens) >= 5:
        single_alpha = sum(1 for t in tokens if len(t) == 1 and t.lower() not in {"a", "i"})
        if single_alpha / len(tokens) >= 0.4:
            score -= 0.20
            penalties.append("fragmented_single_chars")

    return ScoredCandidate(
        engine_name=candidate.engine_name,
        text=text,
        raw_confidence=candidate.confidence,
        composite_score=round(max(0.0, min(1.0, score)), 4),
        penalties=tuple(penalties),
    )


def arbitrate_line(
    line_index: int,
    candidates: Sequence[EngineCandidate],
    *,
    auto_accept_min_score: float = 0.85,
    auto_accept_min_margin: float = 0.12,
    escalate_min_agreement: float = 0.72,
) -> LineArbitrationDecision:
    """Arbitrate among 1..N OCR engine candidates for a single line."""
    if not candidates:
        return LineArbitrationDecision(
            line_index=line_index,
            outcome=ArbitrationOutcome.ESCALATE_REVIEW,
            selected_engine="none",
            selected_text="",
            agreement_ratio=0.0,
            margin=0.0,
            scored_candidates=(),
            rationale="无可用 OCR 候选结果",
        )

    scored = sorted(
        (score_candidate(c) for c in candidates),
        key=lambda sc: (-sc.composite_score, -sc.raw_confidence, sc.engine_name),
    )
    winner = scored[0]

    if len(scored) == 1:
        outcome = (
            ArbitrationOutcome.AUTO_ACCEPT
            if winner.composite_score >= auto_accept_min_score and not winner.penalties
            else ArbitrationOutcome.ESCALATE_REVIEW
        )
        return LineArbitrationDecision(
            line_index=line_index,
            outcome=outcome,
            selected_engine=winner.engine_name,
            selected_text=winner.text,
            agreement_ratio=1.0,
            margin=1.0,
            scored_candidates=tuple(scored),
            rationale="单引擎输出"
            if outcome == ArbitrationOutcome.AUTO_ACCEPT
            else "单引擎低置信度或含异常字符",
        )

    runner_up = scored[1]
    agreement = round(
        difflib.SequenceMatcher(a=winner.text, b=runner_up.text, autojunk=False).ratio(),
        4,
    )
    margin = round(winner.composite_score - runner_up.composite_score, 4)

    # Exact unanimous match with clean text -> auto-accept even at moderate confidence.
    if (
        winner.text == runner_up.text
        and winner.text
        and not winner.penalties
        and winner.composite_score >= 0.70
    ):
        return LineArbitrationDecision(
            line_index=line_index,
            outcome=ArbitrationOutcome.AUTO_ACCEPT,
            selected_engine=winner.engine_name,
            selected_text=winner.text,
            agreement_ratio=1.0,
            margin=margin,
            scored_candidates=tuple(scored),
            rationale="多引擎识别结果完全一致",
        )

    # Corrupt winner -> always escalate.
    if "replacement_or_control_char" in winner.penalties or winner.composite_score < 0.55:
        return LineArbitrationDecision(
            line_index=line_index,
            outcome=ArbitrationOutcome.ESCALATE_REVIEW,
            selected_engine=winner.engine_name,
            selected_text=winner.text,
            agreement_ratio=agreement,
            margin=margin,
            scored_candidates=tuple(scored),
            rationale="最高分候选仍包含乱码/控制字符或置信度过低",
        )

    # High-margin clean winner beats degraded runner-up.
    if (
        winner.composite_score >= auto_accept_min_score
        and margin >= auto_accept_min_margin
        and not winner.penalties
    ):
        return LineArbitrationDecision(
            line_index=line_index,
            outcome=ArbitrationOutcome.AUTO_ACCEPT,
            selected_engine=winner.engine_name,
            selected_text=winner.text,
            agreement_ratio=agreement,
            margin=margin,
            scored_candidates=tuple(scored),
            rationale=f"优选引擎 {winner.engine_name} 领先优势显著 (margin={margin:.2f})",
        )

    # Close agreement with minor punctuation/char diff -> prefer with flag.
    if agreement >= escalate_min_agreement and winner.composite_score >= 0.72:
        return LineArbitrationDecision(
            line_index=line_index,
            outcome=ArbitrationOutcome.PREFER_WITH_FLAG,
            selected_engine=winner.engine_name,
            selected_text=winner.text,
            agreement_ratio=agreement,
            margin=margin,
            scored_candidates=tuple(scored),
            rationale=f"引擎高度一致 (sim={agreement:.2f})，存在细微差异供抽检",
        )

    return LineArbitrationDecision(
        line_index=line_index,
        outcome=ArbitrationOutcome.ESCALATE_REVIEW,
        selected_engine=winner.engine_name,
        selected_text=winner.text,
        agreement_ratio=agreement,
        margin=margin,
        scored_candidates=tuple(scored),
        rationale=f"多引擎分歧较大 (sim={agreement:.2f}, margin={margin:.2f})，转入人工校对",
    )


def arbitrate_page(
    page_number: int,
    aligned_lines: Sequence[Sequence[EngineCandidate]],
) -> PageFusionReport:
    """Arbitrate all aligned lines on a page."""
    decisions: list[LineArbitrationDecision] = []
    auto_cnt = 0
    flag_cnt = 0
    esc_cnt = 0
    wins: dict[str, int] = {}

    for idx, cands in enumerate(aligned_lines):
        dec = arbitrate_line(idx, cands)
        decisions.append(dec)
        if dec.outcome == ArbitrationOutcome.AUTO_ACCEPT:
            auto_cnt += 1
        elif dec.outcome == ArbitrationOutcome.PREFER_WITH_FLAG:
            flag_cnt += 1
        else:
            esc_cnt += 1
        if dec.selected_engine != "none":
            wins[dec.selected_engine] = wins.get(dec.selected_engine, 0) + 1

    return PageFusionReport(
        page_number=page_number,
        decisions=tuple(decisions),
        auto_accepted=auto_cnt,
        flagged=flag_cnt,
        escalated=esc_cnt,
        engine_win_counts=wins,
    )

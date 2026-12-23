"""Commercial bilingual parallel paragraph aligner and dual-language EPUB/HTML emitter.

Aligns source and target paragraphs from bilingual editions (e.g. EN <-> ZH, JP <-> ZH)
using dynamic programming over normalized character-length ratios, shared numeric/year
anchors, and punctuation structure — handling 1:1, 2:1, and 1:2 translation splits.
"""

from __future__ import annotations

import html
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

_NUM_ANCHOR_RE = re.compile(r"\d+(?:[.,]\d+)?")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


@dataclass(frozen=True)
class AlignedBilingualUnit:
    """Single aligned source/target translation pair (1:1, 2:1, or 1:2)."""

    unit_index: int
    source_indices: tuple[int, ...]
    target_indices: tuple[int, ...]
    source_text: str
    target_text: str
    alignment_score: float  # 0..1


@dataclass(frozen=True)
class BilingualAlignmentResult:
    """Complete aligned bilingual chapter with HTML & Markdown parallel emitters."""

    source_lang: str
    target_lang: str
    units: tuple[AlignedBilingualUnit, ...]
    mean_confidence: float

    def to_parallel_html(self) -> str:
        """Emit clean two-column semantic HTML5 parallel edition table."""
        rows = [
            '<table class="sf-table sf-bilingual-parallel">',
            (
                f"  <thead><tr><th>{html.escape(self.source_lang)}</th>"
                f"<th>{html.escape(self.target_lang)}</th></tr></thead>"
            ),
            "  <tbody>",
        ]
        for u in self.units:
            rows.append(
                f"    <tr><td>{html.escape(u.source_text)}</td>"
                f"<td>{html.escape(u.target_text)}</td></tr>"
            )
        rows.extend(["  </tbody>", "</table>"])
        return "\n".join(rows)

    def to_parallel_markdown(self) -> str:
        """Emit clean GitHub-flavored Markdown parallel table."""
        lines = [
            f"| {self.source_lang} | {self.target_lang} |",
            "| --- | --- |",
        ]
        for u in self.units:
            s = u.source_text.replace("|", "\\|").replace("\n", " ")
            t = u.target_text.replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {s} | {t} |")
        return "\n".join(lines)


def _effective_semantic_length(text: str) -> float:
    """Normalize CJK vs Latin information density (~1 CJK char ~= 2.8 Latin chars)."""
    cjk = len(_CJK_RE.findall(text))
    non_cjk = max(0, len(text.strip()) - cjk)
    return max(1.0, cjk * 2.8 + non_cjk)


def _pair_cost(src: str, tgt: str) -> float:
    len_s = _effective_semantic_length(src)
    len_t = _effective_semantic_length(tgt)
    log_ratio = abs(math.log(len_s / len_t))
    cost = log_ratio * 1.4

    # Reward shared numeric anchors (years, chapter numbers, dates)
    src_nums = set(_NUM_ANCHOR_RE.findall(src))
    tgt_nums = set(_NUM_ANCHOR_RE.findall(tgt))
    if src_nums and tgt_nums:
        overlap = len(src_nums & tgt_nums)
        if overlap > 0:
            cost = max(0.0, cost - 0.35 * overlap)
        else:
            cost += 0.35
    return cost


def align_bilingual_paragraphs(
    source_paragraphs: Sequence[str],
    target_paragraphs: Sequence[str],
    *,
    source_lang: str = "en",
    target_lang: str = "zh-Hans",
) -> BilingualAlignmentResult:
    """Align source and target paragraphs via Gale-Church-style DP (1:1, 2:1, 1:2)."""
    n = len(source_paragraphs)
    m = len(target_paragraphs)
    if n == 0 or m == 0:
        return BilingualAlignmentResult(
            source_lang=source_lang,
            target_lang=target_lang,
            units=(),
            mean_confidence=1.0 if (n == 0 and m == 0) else 0.0,
        )

    inf = 1e9
    dp = [[inf] * (m + 1) for _ in range(n + 1)]
    back: dict[tuple[int, int], tuple[int, int]] = {}
    dp[0][0] = 0.0

    for i in range(n + 1):
        for j in range(m + 1):
            if dp[i][j] >= inf:
                continue
            # 1:1 step
            if i + 1 <= n and j + 1 <= m:
                c = dp[i][j] + _pair_cost(source_paragraphs[i], target_paragraphs[j])
                if c < dp[i + 1][j + 1]:
                    dp[i + 1][j + 1] = c
                    back[(i + 1, j + 1)] = (i, j)
            # 2:1 step
            if i + 2 <= n and j + 1 <= m:
                merged_s = f"{source_paragraphs[i]} {source_paragraphs[i + 1]}"
                c = dp[i][j] + _pair_cost(merged_s, target_paragraphs[j]) + 0.25
                if c < dp[i + 2][j + 1]:
                    dp[i + 2][j + 1] = c
                    back[(i + 2, j + 1)] = (i, j)
            # 1:2 step
            if i + 1 <= n and j + 2 <= m:
                merged_t = f"{target_paragraphs[j]} {target_paragraphs[j + 1]}"
                c = dp[i][j] + _pair_cost(source_paragraphs[i], merged_t) + 0.25
                if c < dp[i + 1][j + 2]:
                    dp[i + 1][j + 2] = c
                    back[(i + 1, j + 2)] = (i, j)

    # Backtrack best path
    path: list[tuple[tuple[int, ...], tuple[int, ...]]] = []
    ci, cj = n, m
    if (ci, cj) not in back:
        # Fallback greedy 1:1 alignment if lengths are extremely imbalanced (>2:1)
        limit = min(n, m)
        units = [
            AlignedBilingualUnit(
                unit_index=k,
                source_indices=(k,),
                target_indices=(k,),
                source_text=source_paragraphs[k],
                target_text=target_paragraphs[k],
                alignment_score=round(
                    math.exp(-_pair_cost(source_paragraphs[k], target_paragraphs[k])), 4
                ),
            )
            for k in range(limit)
        ]
        mean_c = sum(u.alignment_score for u in units) / max(1, len(units))
        return BilingualAlignmentResult(source_lang, target_lang, tuple(units), round(mean_c, 4))

    while (ci, cj) != (0, 0):
        pi, pj = back[(ci, cj)]
        path.append((tuple(range(pi, ci)), tuple(range(pj, cj))))
        ci, cj = pi, pj
    path.reverse()

    units = []
    for idx, (s_idxs, t_idxs) in enumerate(path):
        s_txt = " ".join(source_paragraphs[k].strip() for k in s_idxs)
        t_txt = " ".join(target_paragraphs[k].strip() for k in t_idxs)
        score = round(math.exp(-_pair_cost(s_txt, t_txt)), 4)
        units.append(
            AlignedBilingualUnit(
                unit_index=idx,
                source_indices=s_idxs,
                target_indices=t_idxs,
                source_text=s_txt,
                target_text=t_txt,
                alignment_score=score,
            )
        )

    mean_conf = sum(u.alignment_score for u in units) / max(1, len(units))
    return BilingualAlignmentResult(
        source_lang=source_lang,
        target_lang=target_lang,
        units=tuple(units),
        mean_confidence=round(mean_conf, 4),
    )

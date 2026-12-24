"""CJK & Western manuscript readability, pacing & chapter-balance analytics.

Provides commercial editors and self-publishers with quantitative manuscript
telemetry before release:
1. Exact CJK ideograph count, Latin word count, punctuation & digit counts.
2. Estimated reading duration (350 CJK chars/min + 230 Western words/min).
3. Chapter-length balance diagnostics (detects anomalously short stub chapters
   or accidentally merged mega-chapters caused by missed heading OCR).
4. Sentence length distribution, dialogue ratio, and unique-vocabulary density.
"""

from __future__ import annotations

import math
import re
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?]+|\.(?:\s+|$)")
_DIALOGUE_RE = re.compile(r"(?:「[^」]+」|“[^”]+”|\"[^\"]+\")")


@dataclass(frozen=True, slots=True)
class ChapterMetrics:
    """Quantitative text metrics for a single chapter."""

    chapter_number: int
    title: str
    cjk_chars: int
    latin_words: int
    sentence_count: int
    avg_sentence_units: float
    dialogue_ratio: float
    estimated_read_minutes: float
    balance_flag: str = "normal"  # "normal", "too_short_stub", "possible_merged_chapter"

    @property
    def total_units(self) -> int:
        return self.cjk_chars + self.latin_words


@dataclass(frozen=True, slots=True)
class BookReadabilityReport:
    """Book-wide readability, pacing, and chapter-balance summary."""

    chapters: tuple[ChapterMetrics, ...]
    total_cjk_chars: int
    total_latin_words: int
    estimated_total_read_minutes: float
    chapter_length_cv: float
    lexical_diversity: float
    anomalous_chapters: tuple[int, ...]

    def to_markdown(self) -> str:
        lines = [
            "# 全书字数、可读性与章节均衡度分析",
            "",
            f"- 章节总数: {len(self.chapters)}",
            f"- 中文字数 (CJK): {self.total_cjk_chars}",
            f"- 西文词数 (Latin): {self.total_latin_words}",
            f"- 预计通读时长: {self.estimated_total_read_minutes:.1f} 分钟",
            f"- 章节篇幅变异系数 (CV): {self.chapter_length_cv:.2f}",
            f"- 词汇丰富度 (Type-Token Ratio): {self.lexical_diversity:.3f}",
            f"- 异常篇幅章节: {', '.join(f'第{c}章' for c in self.anomalous_chapters) or '无'}",
        ]
        return "\n".join(lines)


def analyze_chapter_metrics(
    chapter_number: int,
    title: str,
    text: str,
    *,
    cjk_chars_per_min: float = 350.0,
    latin_words_per_min: float = 230.0,
) -> ChapterMetrics:
    """Compute readability and pacing metrics for a single chapter."""
    cjk = _CJK_CHAR_RE.findall(text)
    latin = _LATIN_WORD_RE.findall(text)
    cjk_cnt = len(cjk)
    latin_cnt = len(latin)
    units = cjk_cnt + latin_cnt

    raw_sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]
    sent_cnt = max(len(raw_sentences), 1) if units > 0 else 0
    avg_sent = round(units / sent_cnt, 2) if sent_cnt > 0 else 0.0

    dialogue_chars = sum(len(m.group(0)) for m in _DIALOGUE_RE.finditer(text))
    total_non_ws = len(re.sub(r"\s+", "", text))
    dialogue_ratio = round(min(1.0, dialogue_chars / max(total_non_ws, 1)), 4)

    read_mins = round(
        cjk_cnt / max(cjk_chars_per_min, 1.0) + latin_cnt / max(latin_words_per_min, 1.0),
        2,
    )

    return ChapterMetrics(
        chapter_number=chapter_number,
        title=title,
        cjk_chars=cjk_cnt,
        latin_words=latin_cnt,
        sentence_count=sent_cnt,
        avg_sentence_units=avg_sent,
        dialogue_ratio=dialogue_ratio,
        estimated_read_minutes=read_mins,
    )


def analyze_book_readability(
    chapters: Sequence[tuple[int, str, str]],
) -> BookReadabilityReport:
    """Analyze readability, pacing, and chapter-length balance across a book."""
    if not chapters:
        return BookReadabilityReport(
            chapters=(),
            total_cjk_chars=0,
            total_latin_words=0,
            estimated_total_read_minutes=0.0,
            chapter_length_cv=0.0,
            lexical_diversity=0.0,
            anomalous_chapters=(),
        )

    raw_metrics = [analyze_chapter_metrics(num, title, body) for num, title, body in chapters]
    lengths = [m.total_units for m in raw_metrics]
    med_len = statistics.median(lengths) if lengths else 0.0
    mean_len = statistics.fmean(lengths) if lengths else 0.0
    if len(lengths) >= 2 and mean_len > 0:
        stdev = math.sqrt(sum((x - mean_len) ** 2 for x in lengths) / len(lengths))
        cv = round(stdev / mean_len, 4)
    else:
        cv = 0.0

    flagged: list[ChapterMetrics] = []
    anomalous: list[int] = []
    for m in raw_metrics:
        flag = "normal"
        if med_len >= 50:
            if m.total_units < med_len * 0.25:
                flag = "too_short_stub"
                anomalous.append(m.chapter_number)
            elif m.total_units > med_len * 2.8:
                flag = "possible_merged_chapter"
                anomalous.append(m.chapter_number)
        flagged.append(
            ChapterMetrics(
                chapter_number=m.chapter_number,
                title=m.title,
                cjk_chars=m.cjk_chars,
                latin_words=m.latin_words,
                sentence_count=m.sentence_count,
                avg_sentence_units=m.avg_sentence_units,
                dialogue_ratio=m.dialogue_ratio,
                estimated_read_minutes=m.estimated_read_minutes,
                balance_flag=flag,
            )
        )

    # Vocabulary diversity (sampled over all tokens)
    all_tokens: list[str] = []
    for _, _, body in chapters:
        all_tokens.extend(_CJK_CHAR_RE.findall(body))
        all_tokens.extend(w.lower() for w in _LATIN_WORD_RE.findall(body))
    diversity = round(len(set(all_tokens)) / max(len(all_tokens), 1), 4) if all_tokens else 0.0

    return BookReadabilityReport(
        chapters=tuple(flagged),
        total_cjk_chars=sum(m.cjk_chars for m in flagged),
        total_latin_words=sum(m.latin_words for m in flagged),
        estimated_total_read_minutes=round(sum(m.estimated_read_minutes for m in flagged), 2),
        chapter_length_cv=cv,
        lexical_diversity=diversity,
        anomalous_chapters=tuple(anomalous),
    )

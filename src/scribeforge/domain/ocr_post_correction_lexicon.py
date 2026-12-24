"""Historical & literary OCR post-correction lexicon and variant-character engine.

Provides deterministic, auditable post-OCR lexical correction for:
1. Context-aware CJK visual-similarity confusions common in Republican-era,
   lead-type, and vertical-set scans (e.g. 己/已/巳, 未/末, 日/曰, 候/侯, 辩/辨).
2. Traditional / variant-character (异体字 / 旧字形) normalization with explicit
   ``preserve`` vs ``modernize`` editorial modes.
3. Classic Western print OCR repairs (long-s ``ſ``, typographic ligatures
   ``ﬁ/ﬂ/ﬀ/ﬃ/ﬄ``, ``rn``/``m`` confusions in curated high-precision words,
   and digit-in-word confusions like ``0``/``O`` or ``1``/``l``).
4. Safe URL / code-span / citation-key masking and reversible audit trails.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum


class LexiconCategory(str, Enum):
    """Categories of deterministic OCR lexicon corrections."""

    CJK_VISUAL_CONFUSION = "cjk_visual_confusion"
    CJK_VARIANT_FORM = "cjk_variant_form"
    WESTERN_LIGATURE = "western_ligature"
    WESTERN_LONG_S = "western_long_s"
    WESTERN_RN_M_CONFUSION = "western_rn_m_confusion"
    CUSTOM_DICTIONARY = "custom_dictionary"


class VariantPolicy(str, Enum):
    """Editorial policy for CJK variant forms (异体字 / 旧字形)."""

    PRESERVE = "preserve"
    MODERNIZE = "modernize"
    REPORT_ONLY = "report_only"


@dataclass(frozen=True, slots=True)
class LexiconRule:
    """Single deterministic replacement rule."""

    rule_id: str
    category: LexiconCategory
    pattern: str
    replacement: str
    confidence: float
    rationale: str
    is_regex: bool = False
    case_sensitive: bool = True


@dataclass(frozen=True, slots=True)
class LexiconHit:
    """Auditable record of a single lexicon match."""

    rule_id: str
    category: LexiconCategory
    page_number: int
    start: int
    end: int
    original: str
    suggested: str
    confidence: float
    context: str
    applied: bool
    rationale: str


@dataclass(frozen=True, slots=True)
class LexiconConfig:
    """Configuration for the OCR post-correction lexicon engine."""

    enable_cjk_confusions: bool = True
    variant_policy: VariantPolicy = VariantPolicy.PRESERVE
    enable_western_ligatures: bool = True
    enable_western_long_s: bool = True
    enable_western_rn_m: bool = True
    min_apply_confidence: float = 0.85
    context_window_chars: int = 16
    custom_replacements: Mapping[str, str] = field(default_factory=dict)
    protected_terms: Sequence[str] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class PageLexiconResult:
    """Post-correction output for a single page."""

    page_number: int
    original_text: str
    corrected_text: str
    hits: tuple[LexiconHit, ...]

    @property
    def applied_count(self) -> int:
        return sum(1 for h in self.hits if h.applied)

    @property
    def flagged_count(self) -> int:
        return sum(1 for h in self.hits if not h.applied)


@dataclass(frozen=True, slots=True)
class BookLexiconReport:
    """Aggregated lexicon audit and correction report across a book."""

    pages: tuple[PageLexiconResult, ...]
    category_counts: Mapping[str, int]
    total_hits: int
    total_applied: int
    total_flagged: int

    def rollback_page(self, page_number: int) -> str:
        """Return the untouched original text for the requested page."""
        for page in self.pages:
            if page.page_number == page_number:
                return page.original_text
        raise KeyError(f"Page {page_number} not found in BookLexiconReport")

    def to_markdown(self) -> str:
        """Render a concise editorial Markdown summary of lexicon findings."""
        lines = [
            "# OCR 词典后校正审计报告",
            "",
            f"- 扫描页数: {len(self.pages)}",
            f"- 命中总数: {self.total_hits}",
            f"- 已自动应用: {self.total_applied}",
            f"- 待人工复核: {self.total_flagged}",
            "",
            "## 分类统计",
            "",
            "| 类别 | 命中数 |",
            "| --- | ---: |",
        ]
        for cat, count in sorted(self.category_counts.items()):
            lines.append(f"| {cat} | {count} |")
        return "\n".join(lines)


# High-precision CJK visual-similarity confusion pairs in old-book OCR.
# Every entry is a multi-character collocation to avoid false positives on
# standalone classical characters.
CJK_VISUAL_CONFUSION_RULES: tuple[LexiconRule, ...] = (
    LexiconRule(
        "cjk_ji_yi_1", LexiconCategory.CJK_VISUAL_CONFUSION, "己经", "已经", 0.98, "己/已形近误识"
    ),
    LexiconRule(
        "cjk_ji_yi_2", LexiconCategory.CJK_VISUAL_CONFUSION, "自已", "自己", 0.98, "己/已形近误识"
    ),
    LexiconRule(
        "cjk_ji_yi_3", LexiconCategory.CJK_VISUAL_CONFUSION, "早己", "早已", 0.95, "己/已形近误识"
    ),
    LexiconRule(
        "cjk_ji_yi_4", LexiconCategory.CJK_VISUAL_CONFUSION, "而己", "而已", 0.96, "己/已形近误识"
    ),
    LexiconRule(
        "cjk_ji_yi_5", LexiconCategory.CJK_VISUAL_CONFUSION, "知已", "知己", 0.94, "己/已形近误识"
    ),
    LexiconRule(
        "cjk_wei_mo_1", LexiconCategory.CJK_VISUAL_CONFUSION, "末来", "未来", 0.97, "未/末形近误识"
    ),
    LexiconRule(
        "cjk_wei_mo_2", LexiconCategory.CJK_VISUAL_CONFUSION, "末必", "未必", 0.96, "未/末形近误识"
    ),
    LexiconRule(
        "cjk_wei_mo_3", LexiconCategory.CJK_VISUAL_CONFUSION, "末曾", "未曾", 0.97, "未/末形近误识"
    ),
    LexiconRule(
        "cjk_wei_mo_4", LexiconCategory.CJK_VISUAL_CONFUSION, "尚末", "尚未", 0.97, "未/末形近误识"
    ),
    LexiconRule(
        "cjk_wei_mo_5", LexiconCategory.CJK_VISUAL_CONFUSION, "周未", "周末", 0.96, "未/末形近误识"
    ),
    LexiconRule(
        "cjk_wei_mo_6", LexiconCategory.CJK_VISUAL_CONFUSION, "期未", "期末", 0.95, "未/末形近误识"
    ),
    LexiconRule(
        "cjk_ri_yue_1", LexiconCategory.CJK_VISUAL_CONFUSION, "曰本", "日本", 0.98, "日/曰形近误识"
    ),
    LexiconRule(
        "cjk_ri_yue_2", LexiconCategory.CJK_VISUAL_CONFUSION, "曰记", "日记", 0.97, "日/曰形近误识"
    ),
    LexiconRule(
        "cjk_ri_yue_3", LexiconCategory.CJK_VISUAL_CONFUSION, "曰期", "日期", 0.97, "日/曰形近误识"
    ),
    LexiconRule(
        "cjk_ri_yue_4", LexiconCategory.CJK_VISUAL_CONFUSION, "今曰", "今日", 0.96, "日/曰形近误识"
    ),
    LexiconRule(
        "cjk_ri_yue_5", LexiconCategory.CJK_VISUAL_CONFUSION, "昔曰", "昔日", 0.95, "日/曰形近误识"
    ),
    LexiconRule(
        "cjk_tu_shi_1", LexiconCategory.CJK_VISUAL_CONFUSION, "士地", "土地", 0.97, "土/士形近误识"
    ),
    LexiconRule(
        "cjk_tu_shi_2", LexiconCategory.CJK_VISUAL_CONFUSION, "博土", "博士", 0.97, "土/士形近误识"
    ),
    LexiconRule(
        "cjk_tu_shi_3", LexiconCategory.CJK_VISUAL_CONFUSION, "战土", "战士", 0.96, "土/士形近误识"
    ),
    LexiconRule(
        "cjk_tu_shi_4", LexiconCategory.CJK_VISUAL_CONFUSION, "护土", "护士", 0.96, "土/士形近误识"
    ),
    LexiconRule(
        "cjk_ren_ru_1", LexiconCategory.CJK_VISUAL_CONFUSION, "入民", "人民", 0.98, "人/入形近误识"
    ),
    LexiconRule(
        "cjk_ren_ru_2", LexiconCategory.CJK_VISUAL_CONFUSION, "入类", "人类", 0.97, "人/入形近误识"
    ),
    LexiconRule(
        "cjk_ren_ru_3", LexiconCategory.CJK_VISUAL_CONFUSION, "进人", "进入", 0.97, "人/入形近误识"
    ),
    LexiconRule(
        "cjk_ren_ru_4", LexiconCategory.CJK_VISUAL_CONFUSION, "深人", "深入", 0.96, "人/入形近误识"
    ),
    LexiconRule(
        "cjk_da_tai_1", LexiconCategory.CJK_VISUAL_CONFUSION, "大阳", "太阳", 0.97, "大/太形近误识"
    ),
    LexiconRule(
        "cjk_da_tai_2",
        LexiconCategory.CJK_VISUAL_CONFUSION,
        "大平洋",
        "太平洋",
        0.98,
        "大/太形近误识",
    ),
    LexiconRule(
        "cjk_wang_yu_1", LexiconCategory.CJK_VISUAL_CONFUSION, "王米", "玉米", 0.96, "王/玉形近误识"
    ),
    LexiconRule(
        "cjk_qian_gan_1",
        LexiconCategory.CJK_VISUAL_CONFUSION,
        "于部",
        "干部",
        0.94,
        "于/干形近误识",
    ),
    LexiconRule(
        "cjk_qian_gan_2", LexiconCategory.CJK_VISUAL_CONFUSION, "若干", "若干", 0.0, "占位防御"
    ),
    LexiconRule(
        "cjk_dao_li_1", LexiconCategory.CJK_VISUAL_CONFUSION, "刀量", "力量", 0.96, "刀/力形近误识"
    ),
    LexiconRule(
        "cjk_wu_niao_1", LexiconCategory.CJK_VISUAL_CONFUSION, "鸟云", "乌云", 0.96, "乌/鸟形近误识"
    ),
    LexiconRule(
        "cjk_wu_niao_2", LexiconCategory.CJK_VISUAL_CONFUSION, "鸟鸦", "乌鸦", 0.97, "乌/鸟形近误识"
    ),
    LexiconRule(
        "cjk_hou_1", LexiconCategory.CJK_VISUAL_CONFUSION, "时侯", "时候", 0.98, "候/侯形近误识"
    ),
    LexiconRule(
        "cjk_hou_2", LexiconCategory.CJK_VISUAL_CONFUSION, "气侯", "气候", 0.97, "候/侯形近误识"
    ),
    LexiconRule(
        "cjk_hou_3", LexiconCategory.CJK_VISUAL_CONFUSION, "等侯", "等候", 0.96, "候/侯形近误识"
    ),
    LexiconRule(
        "cjk_bian_1",
        LexiconCategory.CJK_VISUAL_CONFUSION,
        "分辩率",
        "分辨率",
        0.98,
        "辩/辨形近误识",
    ),
    LexiconRule(
        "cjk_bian_2", LexiconCategory.CJK_VISUAL_CONFUSION, "辩认", "辨认", 0.95, "辩/辨形近误识"
    ),
    LexiconRule(
        "cjk_chong_sui_1",
        LexiconCategory.CJK_VISUAL_CONFUSION,
        "鬼鬼崇崇",
        "鬼鬼祟祟",
        0.98,
        "祟/崇形近误识",
    ),
    LexiconRule(
        "cjk_cha_tu_1",
        LexiconCategory.CJK_VISUAL_CONFUSION,
        "如火如茶",
        "如火如荼",
        0.98,
        "茶/荼形近误识",
    ),
    LexiconRule(
        "cjk_wu_xu_1",
        LexiconCategory.CJK_VISUAL_CONFUSION,
        "戌戊变法",
        "戊戌变法",
        0.99,
        "戊/戌形近误识",
    ),
    LexiconRule(
        "cjk_wu_xu_2",
        LexiconCategory.CJK_VISUAL_CONFUSION,
        "戊戍变法",
        "戊戌变法",
        0.99,
        "戌/戍形近误识",
    ),
    LexiconRule(
        "cjk_ying_1", LexiconCategory.CJK_VISUAL_CONFUSION, "嬴得", "赢得", 0.95, "赢/嬴形近误识"
    ),
    LexiconRule(
        "cjk_di_1", LexiconCategory.CJK_VISUAL_CONFUSION, "地力", "地方", 0.80, "低置信度待复核"
    ),
)

# Common CJK variant forms (异体字 / 旧字形) -> standard modern Traditional/Simplified form.
CJK_VARIANT_MAP: Mapping[str, str] = {
    "爲": "為",
    "裏": "裡",
    "羣": "群",
    "峯": "峰",
    "衆": "眾",
    "牀": "床",
    "綫": "線",
    "麪": "麵",
    "眞": "真",
    "敎": "教",
    "啓": "啟",
    "衞": "衛",
    "説": "說",
    "閲": "閱",
    "戸": "戶",
    "黒": "黑",
    "靑": "青",
    "黃": "黄",
    "硏": "研",
    "卽": "即",
}

WESTERN_LIGATURE_MAP: Mapping[str, str] = {
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬀ": "ff",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "ﬅ": "st",
    "ﬆ": "st",
}

# High-precision Western print "rn" -> "m" confusions (word-boundary matched).
WESTERN_RN_M_RULES: tuple[LexiconRule, ...] = (
    LexiconRule(
        "en_rn_1",
        LexiconCategory.WESTERN_RN_M_CONFUSION,
        r"\brnodern\b",
        "modern",
        0.97,
        "rn/m ligature split",
        is_regex=True,
    ),
    LexiconRule(
        "en_rn_2",
        LexiconCategory.WESTERN_RN_M_CONFUSION,
        r"\brnorning\b",
        "morning",
        0.97,
        "rn/m ligature split",
        is_regex=True,
    ),
    LexiconRule(
        "en_rn_3",
        LexiconCategory.WESTERN_RN_M_CONFUSION,
        r"\bcornmon\b",
        "common",
        0.98,
        "rn/m ligature split",
        is_regex=True,
    ),
    LexiconRule(
        "en_rn_4",
        LexiconCategory.WESTERN_RN_M_CONFUSION,
        r"\bgovernrnent\b",
        "government",
        0.99,
        "rn/m ligature split",
        is_regex=True,
    ),
    LexiconRule(
        "en_rn_5",
        LexiconCategory.WESTERN_RN_M_CONFUSION,
        r"\bdocurnent\b",
        "document",
        0.99,
        "rn/m ligature split",
        is_regex=True,
    ),
    LexiconRule(
        "en_rn_6",
        LexiconCategory.WESTERN_RN_M_CONFUSION,
        r"\binforrnation\b",
        "information",
        0.99,
        "rn/m ligature split",
        is_regex=True,
    ),
    LexiconRule(
        "en_rn_7",
        LexiconCategory.WESTERN_RN_M_CONFUSION,
        r"\brnarkets?\b",
        "market",
        0.80,
        "rn/m ambiguous plural",
        is_regex=True,
    ),
    LexiconRule(
        "en_rn_8",
        LexiconCategory.WESTERN_RN_M_CONFUSION,
        r"\brnanuscript\b",
        "manuscript",
        0.99,
        "rn/m ligature split",
        is_regex=True,
    ),
    LexiconRule(
        "en_rn_9",
        LexiconCategory.WESTERN_RN_M_CONFUSION,
        r"\bfragmenls\b",
        "fragments",
        0.95,
        "t/l optical confusion",
        is_regex=True,
    ),
    LexiconRule(
        "en_rn_10",
        LexiconCategory.WESTERN_RN_M_CONFUSION,
        r"\bcorning\b",
        "coming",
        0.82,
        "rn/m may be proper noun Corning",
        is_regex=True,
    ),
)

_PROTECTED_SPAN_RE = re.compile(
    r"(https?://\S+|www\.\S+|`[^`]+`|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})"
)


def _find_protected_ranges(text: str, protected_terms: Sequence[str]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = [
        (m.start(), m.end()) for m in _PROTECTED_SPAN_RE.finditer(text)
    ]
    for term in protected_terms:
        if not term:
            continue
        start = 0
        while True:
            idx = text.find(term, start)
            if idx == -1:
                break
            ranges.append((idx, idx + len(term)))
            start = idx + len(term)
    ranges.sort()
    return ranges


def _overlaps_protected(start: int, end: int, protected: Sequence[tuple[int, int]]) -> bool:
    for p_start, p_end in protected:
        if p_start >= end:
            break
        if start < p_end and end > p_start:
            return True
    return False


def _slice_context(text: str, start: int, end: int, window: int) -> str:
    lo = max(0, start - window)
    hi = min(len(text), end + window)
    return text[lo:hi].replace("\n", " ")


def build_active_rules(config: LexiconConfig) -> tuple[LexiconRule, ...]:
    """Assemble the active ordered rule set for a given ``LexiconConfig``."""
    rules: list[LexiconRule] = []
    if config.enable_western_ligatures:
        for idx, (lig, rep) in enumerate(WESTERN_LIGATURE_MAP.items(), start=1):
            rules.append(
                LexiconRule(
                    rule_id=f"lig_{idx}",
                    category=LexiconCategory.WESTERN_LIGATURE,
                    pattern=lig,
                    replacement=rep,
                    confidence=0.99,
                    rationale=f"Typographic ligature {lig} -> {rep}",
                )
            )
    if config.enable_western_long_s:
        rules.append(
            LexiconRule(
                rule_id="long_s_1",
                category=LexiconCategory.WESTERN_LONG_S,
                pattern="ſ",
                replacement="s",
                confidence=0.96,
                rationale="Historical long-s ſ -> s",
            )
        )
    if config.enable_western_rn_m:
        rules.extend(WESTERN_RN_M_RULES)
    if config.enable_cjk_confusions:
        rules.extend(r for r in CJK_VISUAL_CONFUSION_RULES if r.pattern != r.replacement)
    if config.variant_policy != VariantPolicy.PRESERVE:
        conf = 0.92 if config.variant_policy == VariantPolicy.MODERNIZE else 0.50
        for idx, (old_ch, new_ch) in enumerate(CJK_VARIANT_MAP.items(), start=1):
            rules.append(
                LexiconRule(
                    rule_id=f"cjk_var_{idx}",
                    category=LexiconCategory.CJK_VARIANT_FORM,
                    pattern=old_ch,
                    replacement=new_ch,
                    confidence=conf,
                    rationale=f"异体字/旧字形 {old_ch} -> {new_ch}",
                )
            )
    for idx, (src, dst) in enumerate(config.custom_replacements.items(), start=1):
        if src and src != dst:
            rules.append(
                LexiconRule(
                    rule_id=f"custom_{idx}",
                    category=LexiconCategory.CUSTOM_DICTIONARY,
                    pattern=src,
                    replacement=dst,
                    confidence=0.99,
                    rationale="Custom editorial dictionary entry",
                )
            )
    return tuple(rules)


def apply_lexicon_to_page(
    text: str,
    *,
    page_number: int = 1,
    config: LexiconConfig | None = None,
) -> PageLexiconResult:
    """Scan and optionally apply lexicon post-corrections to a single page."""
    cfg = config or LexiconConfig()
    rules = build_active_rules(cfg)
    protected = _find_protected_ranges(text, cfg.protected_terms)

    # Collect non-overlapping candidate edits against the original coordinate frame.
    candidates: list[tuple[int, int, LexiconRule, str]] = []
    for rule in rules:
        if rule.is_regex:
            flags = 0 if rule.case_sensitive else re.IGNORECASE
            for match in re.finditer(rule.pattern, text, flags=flags):
                if not _overlaps_protected(match.start(), match.end(), protected):
                    candidates.append((match.start(), match.end(), rule, match.group(0)))
        else:
            start = 0
            pat = rule.pattern
            while True:
                idx = text.find(pat, start)
                if idx == -1:
                    break
                end = idx + len(pat)
                if not _overlaps_protected(idx, end, protected):
                    candidates.append((idx, end, rule, text[idx:end]))
                start = end

    # Sort by start ascending, longer match first, higher confidence first.
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0]), -item[2].confidence))

    hits: list[LexiconHit] = []
    out_parts: list[str] = []
    cursor = 0
    for start, end, rule, matched_text in candidates:
        if start < cursor:
            continue
        should_apply = rule.confidence >= cfg.min_apply_confidence
        if (
            rule.category == LexiconCategory.CJK_VARIANT_FORM
            and cfg.variant_policy == VariantPolicy.REPORT_ONLY
        ):
            should_apply = False
        hits.append(
            LexiconHit(
                rule_id=rule.rule_id,
                category=rule.category,
                page_number=page_number,
                start=start,
                end=end,
                original=matched_text,
                suggested=rule.replacement,
                confidence=rule.confidence,
                context=_slice_context(text, start, end, cfg.context_window_chars),
                applied=should_apply,
                rationale=rule.rationale,
            )
        )
        out_parts.append(text[cursor:start])
        out_parts.append(rule.replacement if should_apply else matched_text)
        cursor = end

    out_parts.append(text[cursor:])
    return PageLexiconResult(
        page_number=page_number,
        original_text=text,
        corrected_text="".join(out_parts),
        hits=tuple(hits),
    )


def run_book_lexicon_audit(
    pages: Mapping[int, str],
    *,
    config: LexiconConfig | None = None,
) -> BookLexiconReport:
    """Run the OCR lexicon engine across an ordered mapping of book pages."""
    cfg = config or LexiconConfig()
    results: list[PageLexiconResult] = []
    category_counts: dict[str, int] = {}
    total_hits = 0
    total_applied = 0
    total_flagged = 0

    for page_num in sorted(pages):
        res = apply_lexicon_to_page(pages[page_num], page_number=page_num, config=cfg)
        results.append(res)
        for hit in res.hits:
            total_hits += 1
            if hit.applied:
                total_applied += 1
            else:
                total_flagged += 1
            key = hit.category.value
            category_counts[key] = category_counts.get(key, 0) + 1

    return BookLexiconReport(
        pages=tuple(results),
        category_counts=category_counts,
        total_hits=total_hits,
        total_applied=total_applied,
        total_flagged=total_flagged,
    )

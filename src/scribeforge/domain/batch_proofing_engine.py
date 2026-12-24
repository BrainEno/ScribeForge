"""Commercial batch proofreading, CJK punctuation normalization, and OCR confusion engine."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ProofingSuggestion:
    """Reviewable OCR correction suggestion on a specific page and line."""

    page_number: int
    line_index: int
    rule_id: str
    original_span: str
    suggested_span: str
    context_excerpt: str
    confidence: float
    auto_safe: bool


@dataclass(frozen=True)
class BatchReplaceEntry:
    """Single line mutation produced by a batch find-and-replace operation."""

    page_number: int
    line_index: int
    before: str
    after: str
    match_count: int


@dataclass(frozen=True)
class BatchReplacePlan:
    """Dry-run diff preview and reversible journal for a batch replace rule."""

    pattern: str
    replacement: str
    use_regex: bool
    entries: tuple[BatchReplaceEntry, ...]
    total_replacements: int

    def apply_to_pages(self, pages: Mapping[int, Sequence[str]]) -> dict[int, list[str]]:
        """Return a new copy of pages with all planned mutations applied."""
        updated = {p: list(lines) for p, lines in pages.items()}
        for entry in self.entries:
            if entry.page_number in updated and 0 <= entry.line_index < len(
                updated[entry.page_number]
            ):
                updated[entry.page_number][entry.line_index] = entry.after
        return updated

    def revert_pages(self, pages: Mapping[int, Sequence[str]]) -> dict[int, list[str]]:
        """Revert all mutations in this plan cleanly using the stored before-snapshots."""
        reverted = {p: list(lines) for p, lines in pages.items()}
        for entry in self.entries:
            if entry.page_number in reverted and 0 <= entry.line_index < len(
                reverted[entry.page_number]
            ):
                reverted[entry.page_number][entry.line_index] = entry.before
        return reverted


@dataclass(frozen=True)
class BookProofingAudit:
    """Aggregate batch proofreading findings across a full book."""

    total_lines_scanned: int
    suggestions: tuple[ProofingSuggestion, ...]
    rule_counts: dict[str, int] = field(default_factory=dict)

    @property
    def auto_safe_count(self) -> int:
        return sum(1 for s in self.suggestions if s.auto_safe)


_URL_OR_EMAIL_RE = re.compile(r"(?:https?://\S+|www\.\S+|\S+@\S+\.\S+)", re.IGNORECASE)
_CJK_PUNCT_CONTEXT_RE = re.compile(r"([\u4e00-\u9fff])([,;!?])([\u4e00-\u9fff]|$)")
_CJK_COLON_RE = re.compile(r"([\u4e00-\u9fff]):([\u4e00-\u9fff“「])")
_HALF_TO_FULL: dict[str, str] = {",": "，", ";": "；", "!": "！", "?": "？", ":": "："}

_CJK_CONFUSION_RULES: tuple[tuple[re.Pattern[str], str, str, float], ...] = (
    (re.compile(r"自已"), "自己", "cjk_confusion_zi_ji", 0.96),
    (re.compile(r"已往(?=常|经)"), "以往", "cjk_confusion_yi_wang", 0.88),
    (re.compile(r"己经"), "已经", "cjk_confusion_yi_jing", 0.97),
    (re.compile(r"未尾"), "末尾", "cjk_confusion_mo_wei", 0.95),
    (re.compile(r"周未"), "周末", "cjk_confusion_zhou_mo", 0.96),
    (re.compile(r"子日(?=[：:“「])"), "子曰", "cjk_confusion_zi_yue", 0.94),
    (re.compile(r"戊守"), "戍守", "cjk_confusion_shu_shou", 0.94),
    (re.compile(r"拆扣"), "折扣", "cjk_confusion_zhe_kou", 0.94),
)

_EN_OCR_DIGIT_IN_WORD_RE = re.compile(r"\b([A-Za-z]+)0([a-z]{2,})\b")


def normalize_cjk_punctuation_line(text: str) -> tuple[str, int]:
    """Normalize stray halfwidth punctuation adjacent to CJK characters, preserving URLs/numbers."""
    if not text or not any("\u4e00" <= ch <= "\u9fff" for ch in text):
        return text, 0

    placeholders: list[str] = []

    def _mask(match: re.Match[str]) -> str:
        placeholders.append(match.group(0))
        return f"__SFURL{len(placeholders) - 1}__"

    masked = _URL_OR_EMAIL_RE.sub(_mask, text)
    changes = 0

    def _repl_punct(match: re.Match[str]) -> str:
        nonlocal changes
        changes += 1
        return f"{match.group(1)}{_HALF_TO_FULL[match.group(2)]}{match.group(3)}"

    def _repl_colon(match: re.Match[str]) -> str:
        nonlocal changes
        changes += 1
        return f"{match.group(1)}：{match.group(2)}"

    out = _CJK_PUNCT_CONTEXT_RE.sub(_repl_punct, masked)
    out = _CJK_COLON_RE.sub(_repl_colon, out)

    for idx, orig in enumerate(placeholders):
        out = out.replace(f"__SFURL{idx}__", orig)
    return out, changes


def scan_book_for_proofing_suggestions(
    pages: Mapping[int, Sequence[str]],
) -> BookProofingAudit:
    """Scan all pages for OCR confusion pairs, halfwidth CJK punctuation, and digit-in-word errors."""
    suggestions: list[ProofingSuggestion] = []
    rule_counts: dict[str, int] = {}
    total_lines = 0

    for page_num in sorted(pages):
        for line_idx, line in enumerate(pages[page_num]):
            total_lines += 1
            if not line.strip():
                continue

            norm_line, punct_changes = normalize_cjk_punctuation_line(line)
            if punct_changes > 0:
                suggestions.append(
                    ProofingSuggestion(
                        page_number=page_num,
                        line_index=line_idx,
                        rule_id="cjk_halfwidth_punctuation",
                        original_span=line,
                        suggested_span=norm_line,
                        context_excerpt=line[:80],
                        confidence=0.95,
                        auto_safe=True,
                    )
                )
                rule_counts["cjk_halfwidth_punctuation"] = (
                    rule_counts.get("cjk_halfwidth_punctuation", 0) + 1
                )

            for pat, repl, rule_id, conf in _CJK_CONFUSION_RULES:
                for m in pat.finditer(line):
                    start = max(0, m.start() - 12)
                    end = min(len(line), m.end() + 12)
                    suggestions.append(
                        ProofingSuggestion(
                            page_number=page_num,
                            line_index=line_idx,
                            rule_id=rule_id,
                            original_span=m.group(0),
                            suggested_span=repl,
                            context_excerpt=line[start:end],
                            confidence=conf,
                            auto_safe=(conf >= 0.95),
                        )
                    )
                    rule_counts[rule_id] = rule_counts.get(rule_id, 0) + 1

            for m in _EN_OCR_DIGIT_IN_WORD_RE.finditer(line):
                fixed = f"{m.group(1)}o{m.group(2)}"
                suggestions.append(
                    ProofingSuggestion(
                        page_number=page_num,
                        line_index=line_idx,
                        rule_id="en_ocr_zero_for_o",
                        original_span=m.group(0),
                        suggested_span=fixed,
                        context_excerpt=line[max(0, m.start() - 15) : min(len(line), m.end() + 15)],
                        confidence=0.90,
                        auto_safe=False,
                    )
                )
                rule_counts["en_ocr_zero_for_o"] = rule_counts.get("en_ocr_zero_for_o", 0) + 1

    return BookProofingAudit(
        total_lines_scanned=total_lines,
        suggestions=tuple(suggestions),
        rule_counts=rule_counts,
    )


def plan_batch_replace(
    pages: Mapping[int, Sequence[str]],
    pattern: str,
    replacement: str,
    *,
    use_regex: bool = False,
    case_sensitive: bool = True,
) -> BatchReplacePlan:
    """Build a dry-run diff plan for batch find-and-replace across all book pages."""
    if not pattern:
        return BatchReplacePlan(
            pattern=pattern,
            replacement=replacement,
            use_regex=use_regex,
            entries=(),
            total_replacements=0,
        )

    flags = 0 if case_sensitive else re.IGNORECASE
    compiled = re.compile(pattern if use_regex else re.escape(pattern), flags)
    entries: list[BatchReplaceEntry] = []
    total = 0

    for page_num in sorted(pages):
        for line_idx, line in enumerate(pages[page_num]):
            if use_regex:
                after, count = compiled.subn(replacement, line)
            else:
                after, count = compiled.subn(lambda _m: replacement, line)
            if count > 0 and after != line:
                total += count
                entries.append(
                    BatchReplaceEntry(
                        page_number=page_num,
                        line_index=line_idx,
                        before=line,
                        after=after,
                        match_count=count,
                    )
                )

    return BatchReplacePlan(
        pattern=pattern,
        replacement=replacement,
        use_regex=use_regex,
        entries=tuple(entries),
        total_replacements=total,
    )

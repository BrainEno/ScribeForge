"""Chinese typography and high-frequency OCR scanno pre-check rules (issue #330).

Real-book visual verification on 562-page Chinese scanned literature revealed four
highly concentrated OCR error families:
1. Double-dash degradation: ``——`` misread as ``—``, ``一``, or ``一一``.
2. Closing double-quote misreads: ``”`` misread as ``9``, ``99``, or ``’``.
3. Full-width vs. half-width colon mixing inside CJK prose and footnotes.
4. Irregular internal whitespace inside Chinese chapter headings
   (e.g. ``第 二 章 全病帮`` or ``第 九 章蒙多根的故事``).

All rules in this module are strictly diagnostic and evidence-first: they emit
structured findings and suggested edits for review/dry-run approval and NEVER
silently mutate literary text.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import Any

from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.paragraphs import LineRole

_CJK_CHAR = r"[\u4e00-\u9fff]"
_CJK_PUNCT = r"[，。！？；：、…—《》「」『』“”‘’（）【】]"
_CN_NUMERALS = r"[一二三四五六七八九十百千万零〇两\d]+"

# Chapter heading pattern with optional stray spaces inside "第 X 章" or "卷 X" or missing
# separator space between the chapter ordinal and title.
_CHAPTER_HEADING_RE = re.compile(
    rf"^(?P<lead>\s*)(?:第(?P<sp1>\s*)(?P<num>{_CN_NUMERALS})(?P<sp2>\s*)(?P<unit>[章节卷回部篇])|(?P<vol_unit>卷)(?P<vol_sp>\s*)(?P<vol_num>{_CN_NUMERALS}))(?P<sep>\s*)(?P<title>.*?)\s*$"
)

# Double-dash degradation patterns:
# (a) "一一" followed by closing quote, speech verb, CJK narration, or end-of-line
_DOUBLE_YI_DASH_RE = re.compile(
    r"(?P<before>[\u4e00-\u9fff，。！？；、])(?P<match>一一)(?P<after>[”’」』\"'\s\u4e00-\u9fff]|$)"
)
# (b) single "一" immediately before a closing quote or at line end after an unclosed quote
_SINGLE_YI_QUOTE_DASH_RE = re.compile(
    r"(?P<before>[\u4e00-\u9fff])(?P<match>一)(?P<after>[”’」』\"']|\s*[99]{1,2}\s*$)"
)
# (c) lone em-dash "—" (not part of "——") or ASCII "--" adjacent to CJK text or closing quote
_SINGLE_EM_DASH_RE = re.compile(r"(?<!—)(?P<match>—)(?!—)(?=[ \t]*[\u4e00-\u9fff“”‘’」』9]|$)")
_ASCII_DOUBLE_HYPHEN_RE = re.compile(
    r"(?<=[\u4e00-\u9fff，。！？；、])(?P<match>--)(?=[\u4e00-\u9fff“”‘’])"
)

# Valid Chinese words/idioms containing "一一" or ending in "一" before punctuation
# that must NOT be flagged as degraded double-dashes.
_SAFE_DOUBLE_YI_CONTEXTS: tuple[str, ...] = (
    "一一列举",
    "一一对应",
    "一一说明",
    "一一解答",
    "一一核对",
    "一一记录",
    "一一告别",
    "一一握手",
    "一一回应",
    "一一询问",
    "一一作答",
    "一一检视",
    "一一排查",
    "一一查看",
    "一一介绍",
    "一一呈现",
    "一一验证",
)
_SAFE_SINGLE_YI_PREFIXES: tuple[str, ...] = (
    "之一",
    "第一",
    "唯一",
    "唯一",
    "万一",
    "统一",
    "单一",
    "专一",
    "逐一",
    "初一",
    "十一",
    "二十一",
    "三十一",
    "星期一",
    "周一",
    "礼拜一",
    "大一",
    "高一",
    "研一",
    "不一",
    "如一",
    "合一",
    "归一",
    "其一",
    "无一",
    "仅一",
)

# Closing quote misread as "9", "99", or "’" after CJK sentence-end punctuation
# or dash when an opening quote is present earlier on the line.
_CLOSING_QUOTE_NINE_RE = re.compile(
    r"(?P<anchor>[。！？…—，、]\s*)(?P<match>99|9)(?=\s*$|[\s，。！？；：\u4e00-\u9fff])"
)
_CLOSING_QUOTE_SINGLE_RE = re.compile(
    r"(?P<anchor>[。！？…—])(?P<match>’)(?=\s*$|[\s，。！？；：\u4e00-\u9fff])"
)

# Half-width ASCII colon adjacent to CJK characters (excluding URLs, times, ratios).
_HALF_WIDTH_COLON_RE = re.compile(r"(?P<before>[\u4e00-\u9fff》”」』）)])(?P<match>:)(?P<after>.)?")
_URL_SPAN_RE = re.compile(r"https?://\S+|mailto:\S+|urn:\S+", re.IGNORECASE)
_TIME_OR_RATIO_RE = re.compile(r"\b\d{1,4}:\d{1,4}(?::\d{1,2})?\b")


class RuleSeverity(str, Enum):
    """Triage severity for typography pre-check findings."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ProofreadRuleCategory(str, Enum):
    """Stable rule identifiers matching issue #330."""

    DASH_DEGRADATION = "cjk_dash_degradation"
    CLOSING_QUOTE_MISREAD = "cjk_closing_quote_misread"
    COLON_WIDTH_MIX = "cjk_colon_width_mix"
    CHAPTER_HEADING_SPACE = "cjk_chapter_heading_space"


@dataclass(frozen=True, slots=True)
class ProofreadFinding:
    """One non-destructive typography / OCR scanno diagnostic finding."""

    finding_id: str
    category: ProofreadRuleCategory
    severity: RuleSeverity
    page_index: int
    line_index: int
    role: str
    start: int
    end: int
    matched_text: str
    suggested_text: str
    reason: str
    line_text: str
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "category": self.category.value,
            "severity": self.severity.value,
            "page_index": self.page_index,
            "line_index": self.line_index,
            "role": self.role,
            "start": self.start,
            "end": self.end,
            "matched_text": self.matched_text,
            "suggested_text": self.suggested_text,
            "reason": self.reason,
            "line_text": self.line_text,
            "confidence": round(self.confidence, 4),
        }


@dataclass(frozen=True, slots=True)
class HeadingNormalizationSuggestion:
    """Suggested whitespace normalization for a Chinese chapter heading."""

    page_index: int
    line_index: int
    original_title: str
    normalized_title: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "line_index": self.line_index,
            "original_title": self.original_title,
            "normalized_title": self.normalized_title,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class TypographyAuditSummary:
    """Aggregate statistics suitable for visual QA and proofreading reports."""

    total_pages: int
    total_lines: int
    total_findings: int
    affected_pages: int
    findings_per_100_lines: float
    counts_by_category: dict[str, int]
    counts_by_severity: dict[str, int]
    heading_normalization_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_pages": self.total_pages,
            "total_lines": self.total_lines,
            "total_findings": self.total_findings,
            "affected_pages": self.affected_pages,
            "findings_per_100_lines": round(self.findings_per_100_lines, 4),
            "counts_by_category": dict(self.counts_by_category),
            "counts_by_severity": dict(self.counts_by_severity),
            "heading_normalization_count": self.heading_normalization_count,
        }


@dataclass(frozen=True, slots=True)
class TypographyAuditReport:
    """Complete non-destructive typography pre-check report for a verified book."""

    book_title: str
    summary: TypographyAuditSummary
    findings: tuple[ProofreadFinding, ...]
    heading_suggestions: tuple[HeadingNormalizationSuggestion, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "book_title": self.book_title,
            "summary": self.summary.to_dict(),
            "findings": [f.to_dict() for f in self.findings],
            "heading_suggestions": [h.to_dict() for h in self.heading_suggestions],
        }

    def render_markdown(self, *, max_examples: int = 25) -> str:
        lines = [
            f"# Typography & OCR Scanno Pre-Check: {self.book_title}",
            "",
            "## Summary",
            "",
            f"- Pages scanned: {self.summary.total_pages}",
            f"- Lines scanned: {self.summary.total_lines}",
            (
                f"- Total findings: {self.summary.total_findings} "
                f"({self.summary.findings_per_100_lines:.2f} per 100 lines, "
                f"{self.summary.affected_pages} affected page(s))"
            ),
            f"- Heading normalization suggestions: {self.summary.heading_normalization_count}",
            "",
            "| Category | Count |",
            "| --- | ---: |",
        ]
        for cat in ProofreadRuleCategory:
            count = self.summary.counts_by_category.get(cat.value, 0)
            lines.append(f"| `{cat.value}` | {count} |")
        lines.append("")
        if self.heading_suggestions:
            lines.append("## Chapter Heading Normalization Suggestions")
            lines.append("")
            lines.append("| Page | Original | Suggested |")
            lines.append("| ---: | --- | --- |")
            for item in self.heading_suggestions[:max_examples]:
                orig = item.original_title.replace("|", "\\|")
                norm = item.normalized_title.replace("|", "\\|")
                lines.append(f"| {item.page_index + 1} | {orig} | {norm} |")
            lines.append("")
        if self.findings:
            lines.append("## Priority Review Findings")
            lines.append("")
            lines.append("| ID | Page | Severity | Category | Matched | Suggested | Reason |")
            lines.append("| --- | ---: | --- | --- | --- | --- | --- |")
            for f in self.findings[:max_examples]:
                matched = f.matched_text.replace("|", "\\|")
                suggested = f.suggested_text.replace("|", "\\|")
                reason = f.reason.replace("|", "\\|")
                lines.append(
                    f"| `{f.finding_id}` | {f.page_index + 1} | {f.severity.value} "
                    f"| `{f.category.value}` | `{matched}` | `{suggested}` | {reason} |"
                )
            lines.append("")
        return "\n".join(lines)


def normalize_cjk_chapter_heading(text: str) -> str | None:
    """Normalize internal whitespace in a Chinese chapter heading.

    Examples:
    - ``"第 二 章 全病帮"`` -> ``"第二章 全病帮"``
    - ``"第 七章  归来"`` -> ``"第七章 归来"``
    - ``"第 九 章蒙多根的故事"`` -> ``"第九章 蒙多根的故事"``
    - ``"第二章 全病帮"`` -> ``None`` (already normalized)
    - ``"第一章"`` -> ``None`` (already normalized)
    """
    stripped = text.strip()
    if not stripped:
        return None
    match = _CHAPTER_HEADING_RE.match(stripped)
    if not match:
        return None
    if match.group("vol_unit"):
        num = re.sub(r"\s+", "", match.group("vol_num"))
        prefix = f"{match.group('vol_unit')}{num}"
    else:
        num = re.sub(r"\s+", "", match.group("num"))
        unit = match.group("unit")
        prefix = f"第{num}{unit}"
    title = re.sub(r"\s+", " ", match.group("title")).strip()
    normalized = f"{prefix} {title}" if title else prefix
    if normalized == stripped:
        return None
    return normalized


def _inside_spans(pos: int, spans: list[tuple[int, int]]) -> bool:
    return any(start <= pos < end for start, end in spans)


def _has_unclosed_opening_quote(text: str, pos: int) -> bool:
    prefix = text[:pos]
    return prefix.count("“") > prefix.count("”")


def _scan_dash_degradations(
    text: str,
    *,
    page_index: int,
    line_index: int,
    role: str,
    counter_start: int,
) -> list[ProofreadFinding]:
    findings: list[ProofreadFinding] = []
    idx = counter_start

    for match in _DOUBLE_YI_DASH_RE.finditer(text):
        start = match.start("match")
        end = match.end("match")
        window = text[max(0, start - 2) : min(len(text), end + 4)]
        if any(safe in window for safe in _SAFE_DOUBLE_YI_CONTEXTS):
            continue
        idx += 1
        findings.append(
            ProofreadFinding(
                finding_id=f"typ_p{page_index}_l{line_index}_{idx}",
                category=ProofreadRuleCategory.DASH_DEGRADATION,
                severity=RuleSeverity.HIGH,
                page_index=page_index,
                line_index=line_index,
                role=role,
                start=start,
                end=end,
                matched_text="一一",
                suggested_text="——",
                reason="Double-dash '——' likely OCR-degraded into '一一'",
                line_text=text,
                confidence=0.88,
            )
        )

    for match in _SINGLE_YI_QUOTE_DASH_RE.finditer(text):
        start = match.start("match")
        end = match.end("match")
        prefix_window = text[max(0, start - 3) : end]
        if any(prefix_window.endswith(safe) for safe in _SAFE_SINGLE_YI_PREFIXES):
            continue
        # Only flag single "一" before a closing quote when an opening quote is active
        # or the trailing token is a misread closing quote ("9"/"99").
        after_text = match.group("after")
        if not (_has_unclosed_opening_quote(text, start) or "9" in after_text):
            continue
        idx += 1
        findings.append(
            ProofreadFinding(
                finding_id=f"typ_p{page_index}_l{line_index}_{idx}",
                category=ProofreadRuleCategory.DASH_DEGRADATION,
                severity=RuleSeverity.MEDIUM,
                page_index=page_index,
                line_index=line_index,
                role=role,
                start=start,
                end=end,
                matched_text="一",
                suggested_text="——",
                reason="Line/quote-end '一' may be an OCR-degraded double-dash '——'",
                line_text=text,
                confidence=0.78,
            )
        )

    for match in _SINGLE_EM_DASH_RE.finditer(text):
        start = match.start("match")
        end = match.end("match")
        idx += 1
        findings.append(
            ProofreadFinding(
                finding_id=f"typ_p{page_index}_l{line_index}_{idx}",
                category=ProofreadRuleCategory.DASH_DEGRADATION,
                severity=RuleSeverity.MEDIUM,
                page_index=page_index,
                line_index=line_index,
                role=role,
                start=start,
                end=end,
                matched_text="—",
                suggested_text="——",
                reason="Single em-dash '—' in CJK context likely truncated from '——'",
                line_text=text,
                confidence=0.82,
            )
        )

    for match in _ASCII_DOUBLE_HYPHEN_RE.finditer(text):
        start = match.start("match")
        end = match.end("match")
        idx += 1
        findings.append(
            ProofreadFinding(
                finding_id=f"typ_p{page_index}_l{line_index}_{idx}",
                category=ProofreadRuleCategory.DASH_DEGRADATION,
                severity=RuleSeverity.MEDIUM,
                page_index=page_index,
                line_index=line_index,
                role=role,
                start=start,
                end=end,
                matched_text="--",
                suggested_text="——",
                reason="ASCII double-hyphen '--' in CJK context should likely be '——'",
                line_text=text,
                confidence=0.85,
            )
        )

    return findings


def _scan_closing_quote_misreads(
    text: str,
    *,
    page_index: int,
    line_index: int,
    role: str,
    counter_start: int,
) -> list[ProofreadFinding]:
    findings: list[ProofreadFinding] = []
    idx = counter_start
    has_cjk = bool(re.search(_CJK_CHAR, text))
    if not has_cjk:
        return findings

    for match in _CLOSING_QUOTE_NINE_RE.finditer(text):
        start = match.start("match")
        end = match.end("match")
        token = match.group("match")
        # Require either an unclosed opening quote on the line or "99" after CJK punctuation.
        if token == "9" and not _has_unclosed_opening_quote(text, start):
            continue
        idx += 1
        findings.append(
            ProofreadFinding(
                finding_id=f"typ_p{page_index}_l{line_index}_{idx}",
                category=ProofreadRuleCategory.CLOSING_QUOTE_MISREAD,
                severity=RuleSeverity.HIGH,
                page_index=page_index,
                line_index=line_index,
                role=role,
                start=start,
                end=end,
                matched_text=token,
                suggested_text="”",
                reason=f"Closing quote '”' likely OCR-misread as '{token}'",
                line_text=text,
                confidence=0.92 if token == "99" else 0.85,
            )
        )

    for match in _CLOSING_QUOTE_SINGLE_RE.finditer(text):
        start = match.start("match")
        end = match.end("match")
        if not _has_unclosed_opening_quote(text, start):
            continue
        idx += 1
        findings.append(
            ProofreadFinding(
                finding_id=f"typ_p{page_index}_l{line_index}_{idx}",
                category=ProofreadRuleCategory.CLOSING_QUOTE_MISREAD,
                severity=RuleSeverity.MEDIUM,
                page_index=page_index,
                line_index=line_index,
                role=role,
                start=start,
                end=end,
                matched_text="’",
                suggested_text="”",
                reason="Line-end single quote '’' closes an open double quote '“'",
                line_text=text,
                confidence=0.84,
            )
        )

    return findings


def _scan_half_width_colons(
    text: str,
    *,
    page_index: int,
    line_index: int,
    role: str,
    counter_start: int,
) -> list[ProofreadFinding]:
    findings: list[ProofreadFinding] = []
    idx = counter_start
    excluded_spans = [m.span() for m in _URL_SPAN_RE.finditer(text)] + [
        m.span() for m in _TIME_OR_RATIO_RE.finditer(text)
    ]
    for match in _HALF_WIDTH_COLON_RE.finditer(text):
        start = match.start("match")
        end = match.end("match")
        if _inside_spans(start, excluded_spans):
            continue
        idx += 1
        findings.append(
            ProofreadFinding(
                finding_id=f"typ_p{page_index}_l{line_index}_{idx}",
                category=ProofreadRuleCategory.COLON_WIDTH_MIX,
                severity=RuleSeverity.LOW,
                page_index=page_index,
                line_index=line_index,
                role=role,
                start=start,
                end=end,
                matched_text=":",
                suggested_text="：",
                reason="Half-width ASCII colon ':' inside CJK prose/footnote",
                line_text=text,
                confidence=0.90,
            )
        )
    return findings


def audit_page_typography(
    page: VerifiedPage,
) -> tuple[list[ProofreadFinding], list[HeadingNormalizationSuggestion]]:
    """Run all conservative Chinese typography pre-check rules on one page."""
    findings: list[ProofreadFinding] = []
    headings: list[HeadingNormalizationSuggestion] = []
    roles = page.line_roles if page.line_roles else tuple(LineRole.BODY for _ in page.lines)

    for line_index, (line, role_enum) in enumerate(zip(page.lines, roles, strict=True)):
        role = role_enum.value
        stripped = line.strip()
        if not stripped:
            continue

        # 1. Chapter heading spacing normalization (check HEADING lines and short
        #    standalone chapter-like lines even if role defaulted to BODY).
        if role_enum is LineRole.HEADING or len(stripped) <= 36:
            normalized = normalize_cjk_chapter_heading(stripped)
            if normalized is not None:
                headings.append(
                    HeadingNormalizationSuggestion(
                        page_index=page.page_index,
                        line_index=line_index,
                        original_title=stripped,
                        normalized_title=normalized,
                        reason="Chinese chapter heading contains irregular internal or separator whitespace",
                    )
                )
                findings.append(
                    ProofreadFinding(
                        finding_id=f"typ_p{page.page_index}_l{line_index}_h1",
                        category=ProofreadRuleCategory.CHAPTER_HEADING_SPACE,
                        severity=RuleSeverity.MEDIUM,
                        page_index=page.page_index,
                        line_index=line_index,
                        role=role,
                        start=0,
                        end=len(line),
                        matched_text=stripped,
                        suggested_text=normalized,
                        reason="Irregular whitespace in Chinese chapter heading",
                        line_text=line,
                        confidence=0.95,
                    )
                )

        # 2. Double-dash degradation
        dash_hits = _scan_dash_degradations(
            line,
            page_index=page.page_index,
            line_index=line_index,
            role=role,
            counter_start=len(findings),
        )
        findings.extend(dash_hits)

        # 3. Closing double-quote misreads
        quote_hits = _scan_closing_quote_misreads(
            line,
            page_index=page.page_index,
            line_index=line_index,
            role=role,
            counter_start=len(findings),
        )
        findings.extend(quote_hits)

        # 4. Full/half-width colon mixing
        colon_hits = _scan_half_width_colons(
            line,
            page_index=page.page_index,
            line_index=line_index,
            role=role,
            counter_start=len(findings),
        )
        findings.extend(colon_hits)

    return findings, headings


def audit_book_typography(book: VerifiedBook) -> TypographyAuditReport:
    """Audit an entire VerifiedBook for high-frequency CJK OCR typography issues."""
    all_findings: list[ProofreadFinding] = []
    all_headings: list[HeadingNormalizationSuggestion] = []
    total_lines = 0
    affected_pages: set[int] = set()

    for page in book.pages:
        total_lines += len(page.lines)
        page_findings, page_headings = audit_page_typography(page)
        if page_findings:
            affected_pages.add(page.page_index)
        all_findings.extend(page_findings)
        all_headings.extend(page_headings)

    cat_counts = Counter(f.category.value for f in all_findings)
    sev_counts = Counter(f.severity.value for f in all_findings)
    rate = (len(all_findings) / total_lines * 100.0) if total_lines > 0 else 0.0

    summary = TypographyAuditSummary(
        total_pages=len(book.pages),
        total_lines=total_lines,
        total_findings=len(all_findings),
        affected_pages=len(affected_pages),
        findings_per_100_lines=rate,
        counts_by_category={
            cat.value: cat_counts.get(cat.value, 0) for cat in ProofreadRuleCategory
        },
        counts_by_severity={sev.value: sev_counts.get(sev.value, 0) for sev in RuleSeverity},
        heading_normalization_count=len(all_headings),
    )
    return TypographyAuditReport(
        book_title=book.title,
        summary=summary,
        findings=tuple(all_findings),
        heading_suggestions=tuple(all_headings),
    )

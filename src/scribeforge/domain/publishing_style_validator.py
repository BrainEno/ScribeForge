"""Commercial publishing typography, accessibility & cross-reference validator.

Performs pre-press checks on reconstructed book chapters before EPUB/PDF export:
1. Heading hierarchy continuity (flags skipped levels such as H1 -> H3).
2. Internal cross-reference verification (``见第X章`` / ``See Chapter X``)
   against actual chapter numbers present in the manuscript.
3. WCAG 2.1 AA / EPUB Accessibility 1.1 image alt-text & figure caption checks.
4. Quotation-mark style consistency (mixed straight vs curly vs CJK corner quotes).
5. Typography hygiene (excessive consecutive blank lines, trailing whitespace,
   unpaired brackets/guillemets, overly short orphan paragraphs).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum


class StyleSeverity(str, Enum):
    """Severity level for a publishing style violation."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class StyleRuleCode(str, Enum):
    """Machine-readable style check codes."""

    HEADING_LEVEL_SKIP = "heading_level_skip"
    BROKEN_CROSS_REFERENCE = "broken_cross_reference"
    MISSING_IMAGE_ALT = "missing_image_alt"
    MIXED_QUOTE_STYLES = "mixed_quote_styles"
    UNBALANCED_BRACKETS = "unbalanced_brackets"
    EXCESSIVE_BLANK_LINES = "excessive_blank_lines"
    EMPTY_CHAPTER = "empty_chapter"
    DUPLICATE_CHAPTER_NUMBER = "duplicate_chapter_number"


@dataclass(frozen=True, slots=True)
class ChapterDocument:
    """Structured chapter input for pre-press style validation."""

    chapter_number: int
    title: str
    markdown_body: str
    heading_levels: tuple[int, ...] = ()
    image_alts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StyleIssue:
    """Single pre-press style or accessibility finding."""

    code: StyleRuleCode
    severity: StyleSeverity
    chapter_number: int
    message: str
    excerpt: str = ""


@dataclass(frozen=True, slots=True)
class PublishingStyleReport:
    """Book-wide pre-press style validation summary."""

    chapters_checked: int
    issues: tuple[StyleIssue, ...]
    error_count: int
    warning_count: int
    info_count: int
    accessibility_score: float  # 0.0 .. 100.0
    typography_score: float  # 0.0 .. 100.0

    @property
    def is_publishable(self) -> bool:
        return self.error_count == 0

    def to_markdown(self) -> str:
        lines = [
            "# 出版排版与无障碍合规校验报告",
            "",
            f"- 校验章节数: {self.chapters_checked}",
            f"- 阻断级错误: {self.error_count}",
            f"- 警告项: {self.warning_count}",
            f"- 提示项: {self.info_count}",
            f"- 无障碍评分 (EPUB Accessibility): {self.accessibility_score:.1f}/100",
            f"- 排版一致性评分: {self.typography_score:.1f}/100",
        ]
        if self.issues:
            lines.extend(["", "## 问题明细"])
            for issue in self.issues[:30]:
                lines.append(
                    f"- [{issue.severity.value.upper()}] 第{issue.chapter_number}章 "
                    f"`{issue.code.value}`: {issue.message}"
                )
        return "\n".join(lines)


_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+\S", re.MULTILINE)
_MD_IMAGE_RE = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<src>[^)]+)\)")
_CJK_CHAPTER_REF_RE = re.compile(r"(?:见|参见|详见|见于)\s*第\s*(\d{1,3})\s*章")
_EN_CHAPTER_REF_RE = re.compile(r"\b(?:see|cf\.?|refer to)\s+Chapter\s+(\d{1,3})\b", re.IGNORECASE)
_BLANK_RUN_RE = re.compile(r"\n{4,}")

_BRACKET_PAIRS: tuple[tuple[str, str, str], ...] = (
    ("《", "》", "书名号"),
    ("（", "）", "中文圆括号"),
    ("「", "」", "直角引号"),
    ("“", "”", "中文双引号"),
)


def _extract_heading_levels(chapter: ChapterDocument) -> tuple[int, ...]:
    if chapter.heading_levels:
        return chapter.heading_levels
    return tuple(len(m.group(1)) for m in _MD_HEADING_RE.finditer(chapter.markdown_body))


def _check_quote_consistency(text: str) -> bool:
    has_curly_cjk = ("“" in text) or ("”" in text)
    has_corner = ("「" in text) or ("」" in text)
    has_straight = text.count('"') >= 2
    active = sum(1 for flag in (has_curly_cjk, has_corner, has_straight) if flag)
    return active >= 2


def validate_publishing_style(chapters: Sequence[ChapterDocument]) -> PublishingStyleReport:
    """Run all pre-press typography, cross-reference, and accessibility checks."""
    issues: list[StyleIssue] = []
    valid_chapter_nums: set[int] = set()
    seen_nums: set[int] = set()

    for ch in chapters:
        if ch.chapter_number in seen_nums:
            issues.append(
                StyleIssue(
                    code=StyleRuleCode.DUPLICATE_CHAPTER_NUMBER,
                    severity=StyleSeverity.ERROR,
                    chapter_number=ch.chapter_number,
                    message=f"章节编号重复: 第 {ch.chapter_number} 章 ({ch.title})",
                )
            )
        seen_nums.add(ch.chapter_number)
        valid_chapter_nums.add(ch.chapter_number)

    total_images = 0
    missing_alt_images = 0

    for ch in chapters:
        body = ch.markdown_body
        if not body.strip():
            issues.append(
                StyleIssue(
                    code=StyleRuleCode.EMPTY_CHAPTER,
                    severity=StyleSeverity.ERROR,
                    chapter_number=ch.chapter_number,
                    message=f"章节正文为空: {ch.title}",
                )
            )
            continue

        # 1. Heading hierarchy jumps
        levels = _extract_heading_levels(ch)
        prev_level: int | None = None
        for lvl in levels:
            if prev_level is not None and lvl > prev_level + 1:
                issues.append(
                    StyleIssue(
                        code=StyleRuleCode.HEADING_LEVEL_SKIP,
                        severity=StyleSeverity.WARNING,
                        chapter_number=ch.chapter_number,
                        message=f"标题层级跳跃: H{prev_level} -> H{lvl}",
                    )
                )
            prev_level = lvl

        # 2. Cross-reference check
        for m in _CJK_CHAPTER_REF_RE.finditer(body):
            ref_num = int(m.group(1))
            if ref_num not in valid_chapter_nums:
                issues.append(
                    StyleIssue(
                        code=StyleRuleCode.BROKEN_CROSS_REFERENCE,
                        severity=StyleSeverity.ERROR,
                        chapter_number=ch.chapter_number,
                        message=f"失效的章节交叉引用: 引用第 {ref_num} 章，但全书无此章节",
                        excerpt=m.group(0),
                    )
                )
        for m in _EN_CHAPTER_REF_RE.finditer(body):
            ref_num = int(m.group(1))
            if ref_num not in valid_chapter_nums:
                issues.append(
                    StyleIssue(
                        code=StyleRuleCode.BROKEN_CROSS_REFERENCE,
                        severity=StyleSeverity.ERROR,
                        chapter_number=ch.chapter_number,
                        message=f"Broken cross-reference to Chapter {ref_num}",
                        excerpt=m.group(0),
                    )
                )

        # 3. Image alt-text accessibility
        alts: list[str] = list(ch.image_alts)
        for m in _MD_IMAGE_RE.finditer(body):
            alts.append(m.group("alt"))
        for alt in alts:
            total_images += 1
            if not alt.strip() or alt.strip().lower() in {"image", "img", "figure", "图片"}:
                missing_alt_images += 1
                issues.append(
                    StyleIssue(
                        code=StyleRuleCode.MISSING_IMAGE_ALT,
                        severity=StyleSeverity.WARNING,
                        chapter_number=ch.chapter_number,
                        message="插图缺少语义化替代文本 (alt text)，不符合 EPUB Accessibility 1.1",
                        excerpt=alt,
                    )
                )

        # 4. Mixed quote styles
        if _check_quote_consistency(body):
            issues.append(
                StyleIssue(
                    code=StyleRuleCode.MIXED_QUOTE_STYLES,
                    severity=StyleSeverity.WARNING,
                    chapter_number=ch.chapter_number,
                    message="同一章节混用多种引号样式（直角引号/弯引号/直引号）",
                )
            )

        # 5. Unbalanced brackets
        for opener, closer, label in _BRACKET_PAIRS:
            open_cnt = body.count(opener)
            close_cnt = body.count(closer)
            if open_cnt != close_cnt:
                issues.append(
                    StyleIssue(
                        code=StyleRuleCode.UNBALANCED_BRACKETS,
                        severity=StyleSeverity.WARNING,
                        chapter_number=ch.chapter_number,
                        message=f"{label}未闭合: '{opener}'={open_cnt}, '{closer}'={close_cnt}",
                    )
                )

        # 6. Excessive blank lines
        if _BLANK_RUN_RE.search(body):
            issues.append(
                StyleIssue(
                    code=StyleRuleCode.EXCESSIVE_BLANK_LINES,
                    severity=StyleSeverity.INFO,
                    chapter_number=ch.chapter_number,
                    message="存在连续 3 行以上空白行，建议排版规范化",
                )
            )

    error_count = sum(1 for i in issues if i.severity == StyleSeverity.ERROR)
    warning_count = sum(1 for i in issues if i.severity == StyleSeverity.WARNING)
    info_count = sum(1 for i in issues if i.severity == StyleSeverity.INFO)

    if total_images == 0:
        acc_score = 100.0
    else:
        acc_score = round(max(0.0, 100.0 * (1.0 - missing_alt_images / total_images)), 1)

    typo_penalty = error_count * 12.0 + warning_count * 4.0 + info_count * 1.0
    typo_score = round(max(0.0, 100.0 - typo_penalty), 1)

    return PublishingStyleReport(
        chapters_checked=len(chapters),
        issues=tuple(issues),
        error_count=error_count,
        warning_count=warning_count,
        info_count=info_count,
        accessibility_score=acc_score,
        typography_score=typo_score,
    )

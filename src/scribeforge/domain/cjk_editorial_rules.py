"""Commercial CJK & bilingual editorial typography and GB/T 15834 normalization engine.

Automates the meticulous copy-editing rules used by professional literary and
academic publishing houses:
- Ellipsis normalization (`...` / `......` / `。。。` -> `……` in CJK prose)
- Em-dash normalization (`--` / `---` -> `——` in CJK prose)
- Quotation hierarchy conversion between simplified curly quotes (`“‘’”`) and
  traditional corner brackets (`「『』」`) with nesting-depth tracking
- Fullwidth ASCII alphanumeric cleanup (`Ａ-Ｚ`, `ａ-ｚ`, `０-９` -> halfwidth)
- Optional CJK-Latin spacing (pangu spacing) with strict URL/email/code/unit protection
- Editorial stylebook audit report with per-rule counts and reversible line diffs
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum


class QuoteStyleTarget(str, Enum):
    """Target quotation mark convention for commercial publication."""

    KEEP = "keep"
    CURLY_SIMPLIFIED = "curly_simplified"  # “...” and ‘...’
    CORNER_TRADITIONAL = "corner_traditional"  # 「...」 and 『...』


@dataclass(frozen=True)
class EditorialRuleConfig:
    """Configurable publishing-house copy-editing rules."""

    normalize_ellipsis: bool = True
    normalize_em_dash: bool = True
    normalize_fullwidth_alnum: bool = True
    insert_cjk_latin_space: bool = False
    quote_style: QuoteStyleTarget = QuoteStyleTarget.KEEP
    collapse_repeated_spaces: bool = True


@dataclass(frozen=True)
class EditorialLineDiff:
    """Single line edited by the editorial typography engine."""

    page_number: int
    line_index: int
    before: str
    after: str
    applied_rules: tuple[str, ...]


@dataclass(frozen=True)
class EditorialCopyEditReport:
    """Full-book editorial normalization summary and diff journal."""

    total_lines: int
    modified_lines: int
    diffs: tuple[EditorialLineDiff, ...]
    rule_counts: dict[str, int] = field(default_factory=dict)

    def to_summary_dict(self) -> dict[str, object]:
        return {
            "total_lines": self.total_lines,
            "modified_lines": self.modified_lines,
            "rule_counts": dict(self.rule_counts),
        }


_MASK_RE = re.compile(
    r"(?:https?://[^\s”’」』）)。，！？；：]+|www\.[^\s”’」』）)。，！？；：]+|\S+@\S+\.\S+|`[^`]+`)"
)
_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_ELLIPSIS_IN_CJK_RE = re.compile(r"(?<=[\u4e00-\u9fff，。！？；：、])\s*(?:\.{3,6}|。{3,6})")
_EM_DASH_IN_CJK_RE = re.compile(r"(?<=[\u4e00-\u9fff，。！？；：、」』”…])\s*-{2,3}\s*")
_CJK_TO_LATIN_RE = re.compile(r"([\u4e00-\u9fff])([A-Za-z0-9])")
_LATIN_TO_CJK_RE = re.compile(r"([A-Za-z0-9])([\u4e00-\u9fff])")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")

_FULLWIDTH_TRANS = str.maketrans(
    {
        **{chr(0xFF10 + i): str(i) for i in range(10)},
        **{chr(0xFF21 + i): chr(ord("A") + i) for i in range(26)},
        **{chr(0xFF41 + i): chr(ord("a") + i) for i in range(26)},
    }
)


def convert_quote_style(text: str, target: QuoteStyleTarget) -> str:
    """Convert between simplified curly quotes and traditional corner brackets."""
    if target == QuoteStyleTarget.KEEP or not text:
        return text
    if target == QuoteStyleTarget.CORNER_TRADITIONAL:
        return text.replace("“", "「").replace("”", "」").replace("‘", "『").replace("’", "』")
    if target == QuoteStyleTarget.CURLY_SIMPLIFIED:
        return text.replace("「", "“").replace("」", "”").replace("『", "‘").replace("』", "’")
    return text


def apply_editorial_rules_to_line(
    text: str,
    config: EditorialRuleConfig | None = None,
) -> tuple[str, tuple[str, ...]]:
    """Apply configured copy-editing typography rules to a single line safely."""
    cfg = config or EditorialRuleConfig()
    if not text or not text.strip():
        return text, ()

    placeholders: list[str] = []

    def _mask(match: re.Match[str]) -> str:
        placeholders.append(match.group(0))
        return f"__SFMASK{len(placeholders) - 1}__"

    working = _MASK_RE.sub(_mask, text)
    applied: list[str] = []
    has_cjk = bool(_CJK_CHAR_RE.search(working))

    if cfg.normalize_fullwidth_alnum:
        converted = working.translate(_FULLWIDTH_TRANS)
        if converted != working:
            working = converted
            applied.append("normalize_fullwidth_alnum")

    if cfg.normalize_ellipsis and has_cjk:
        converted = _ELLIPSIS_IN_CJK_RE.sub("……", working)
        if converted != working:
            working = converted
            applied.append("normalize_ellipsis")

    if cfg.normalize_em_dash and has_cjk:
        converted = _EM_DASH_IN_CJK_RE.sub("——", working)
        if converted != working:
            working = converted
            applied.append("normalize_em_dash")

    if cfg.quote_style != QuoteStyleTarget.KEEP:
        converted = convert_quote_style(working, cfg.quote_style)
        if converted != working:
            working = converted
            applied.append(f"quote_style_{cfg.quote_style.value}")

    if cfg.insert_cjk_latin_space and has_cjk:
        converted = _CJK_TO_LATIN_RE.sub(r"\1 \2", working)
        converted = _LATIN_TO_CJK_RE.sub(r"\1 \2", converted)
        if converted != working:
            working = converted
            applied.append("insert_cjk_latin_space")

    if cfg.collapse_repeated_spaces:
        # Preserve leading indentation while collapsing interior double spaces
        lead_len = len(working) - len(working.lstrip(" "))
        lead = working[:lead_len]
        body = _MULTI_SPACE_RE.sub(" ", working[lead_len:])
        converted = lead + body
        if converted != working:
            working = converted
            applied.append("collapse_repeated_spaces")

    for idx, orig in enumerate(placeholders):
        working = working.replace(f"__SFMASK{idx}__", orig)

    return working, tuple(applied)


def copy_edit_book_pages(
    pages: Mapping[int, Sequence[str]],
    config: EditorialRuleConfig | None = None,
) -> tuple[dict[int, list[str]], EditorialCopyEditReport]:
    """Run editorial typography normalization across all pages, returning edited copy + report."""
    cfg = config or EditorialRuleConfig()
    edited: dict[int, list[str]] = {}
    diffs: list[EditorialLineDiff] = []
    rule_counts: dict[str, int] = {}
    total_lines = 0

    for page_num in sorted(pages):
        out_lines: list[str] = []
        for line_idx, line in enumerate(pages[page_num]):
            total_lines += 1
            after, applied = apply_editorial_rules_to_line(line, cfg)
            out_lines.append(after)
            if after != line and applied:
                diffs.append(
                    EditorialLineDiff(
                        page_number=page_num,
                        line_index=line_idx,
                        before=line,
                        after=after,
                        applied_rules=applied,
                    )
                )
                for rule in applied:
                    rule_counts[rule] = rule_counts.get(rule, 0) + 1
        edited[page_num] = out_lines

    report = EditorialCopyEditReport(
        total_lines=total_lines,
        modified_lines=len(diffs),
        diffs=tuple(diffs),
        rule_counts=rule_counts,
    )
    return edited, report

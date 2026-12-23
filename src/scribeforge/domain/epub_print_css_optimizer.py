"""Commercial EPUB 3 & CSS Paged Media (@page) typography optimizer.

Generates production-grade stylesheets for both digital reading systems
(Apple Books, Kindle, Kobo, WeChat Read, E-Ink readers) and print-on-demand
PDF engines (WeasyPrint / Prince / Paged.js):
1. Trim-size presets (A5, B5, US Trade 6x9in, Royal Octavo, Pocket).
2. ``@page`` margin boxes (running headers, folios, verso/recto mirrors,
   ``:first`` chapter opener suppression).
3. CJK vertical/horizontal typography rules (``line-break: strict``,
   ``hanging-punctuation``, ``widows``/``orphans``, ruby/footnote styling).
4. E-Ink & dark-mode media queries plus a CSS compliance & byte-budget auditor.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class TrimSizePreset(str, Enum):
    """Standard commercial book trim sizes."""

    A5 = "a5"  # 148mm x 210mm
    B5 = "b5"  # 176mm x 250mm
    US_TRADE_6X9 = "us_trade_6x9"  # 152.4mm x 228.6mm
    POCKET = "pocket"  # 110mm x 178mm
    ACADEMIC_MONOGRAPH = "academic_monograph"  # 170mm x 240mm


class WritingDirection(str, Enum):
    """Supported book writing directions."""

    HORIZONTAL_TB = "horizontal-tb"
    VERTICAL_RL = "vertical-rl"


@dataclass(frozen=True, slots=True)
class TrimDimensions:
    """Physical trim box and inner/outer margins in millimeters."""

    width_mm: float
    height_mm: float
    margin_top_mm: float
    margin_bottom_mm: float
    margin_inside_mm: float
    margin_outside_mm: float


TRIM_DIMENSIONS_MAP: dict[TrimSizePreset, TrimDimensions] = {
    TrimSizePreset.A5: TrimDimensions(148.0, 210.0, 18.0, 20.0, 20.0, 15.0),
    TrimSizePreset.B5: TrimDimensions(176.0, 250.0, 22.0, 24.0, 24.0, 18.0),
    TrimSizePreset.US_TRADE_6X9: TrimDimensions(152.4, 228.6, 19.0, 21.0, 22.0, 16.0),
    TrimSizePreset.POCKET: TrimDimensions(110.0, 178.0, 14.0, 16.0, 16.0, 12.0),
    TrimSizePreset.ACADEMIC_MONOGRAPH: TrimDimensions(170.0, 240.0, 22.0, 24.0, 24.0, 18.0),
}


@dataclass(frozen=True, slots=True)
class PrintCssConfig:
    """Configuration for commercial EPUB + Print CSS compilation."""

    book_title: str
    trim_size: TrimSizePreset = TrimSizePreset.A5
    writing_direction: WritingDirection = WritingDirection.HORIZONTAL_TB
    body_font_family: str = "'Noto Serif SC', 'Songti SC', Georgia, serif"
    heading_font_family: str = "'Noto Sans SC', 'PingFang SC', sans-serif"
    body_font_size_pt: float = 10.5
    line_height: float = 1.72
    first_line_indent_em: float = 2.0
    widows: int = 2
    orphans: int = 2
    include_dark_mode: bool = True
    include_eink_profile: bool = True
    suppress_first_page_header: bool = True


@dataclass(frozen=True, slots=True)
class CssAuditResult:
    """Validation result for a compiled EPUB/Print stylesheet."""

    byte_size: int
    rule_count: int
    has_paged_media: bool
    has_dark_mode: bool
    has_eink_overrides: bool
    warnings: tuple[str, ...]

    @property
    def is_compliant(self) -> bool:
        return not any("禁止" in w or "超出" in w for w in self.warnings)


def _escape_css_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def compile_commercial_stylesheet(config: PrintCssConfig) -> str:
    """Compile a complete EPUB 3 + CSS Paged Media commercial stylesheet."""
    dims = TRIM_DIMENSIONS_MAP[config.trim_size]
    safe_title = _escape_css_string(config.book_title)
    is_vertical = config.writing_direction == WritingDirection.VERTICAL_RL

    blocks: list[str] = [
        f"/* ScribeForge Commercial Stylesheet — {safe_title} ({config.trim_size.value}) */",
        (
            "@page {\n"
            f"  size: {dims.width_mm}mm {dims.height_mm}mm;\n"
            f"  margin-top: {dims.margin_top_mm}mm;\n"
            f"  margin-bottom: {dims.margin_bottom_mm}mm;\n"
            "  @bottom-center {\n"
            "    content: counter(page);\n"
            "    font-size: 8.5pt;\n"
            "    color: #555555;\n"
            "  }\n"
            "}"
        ),
        (
            "@page :left {\n"
            f"  margin-left: {dims.margin_outside_mm}mm;\n"
            f"  margin-right: {dims.margin_inside_mm}mm;\n"
            "  @top-left {\n"
            f'    content: "{safe_title}";\n'
            "    font-size: 8pt;\n"
            "    color: #666666;\n"
            "  }\n"
            "}"
        ),
        (
            "@page :right {\n"
            f"  margin-left: {dims.margin_inside_mm}mm;\n"
            f"  margin-right: {dims.margin_outside_mm}mm;\n"
            "  @top-right {\n"
            "    content: string(chapter-title);\n"
            "    font-size: 8pt;\n"
            "    color: #666666;\n"
            "  }\n"
            "}"
        ),
    ]

    if config.suppress_first_page_header:
        blocks.append(
            "@page :first {\n  @top-left { content: none; }\n  @top-right { content: none; }\n}"
        )

    writing_css = (
        "  writing-mode: vertical-rl;\n  text-orientation: mixed;\n"
        if is_vertical
        else "  writing-mode: horizontal-tb;\n"
    )
    blocks.append(
        "body {\n"
        f"{writing_css}"
        f"  font-family: {config.body_font_family};\n"
        f"  font-size: {config.body_font_size_pt}pt;\n"
        f"  line-height: {config.line_height};\n"
        "  color: #1c1917;\n"
        "  line-break: strict;\n"
        "  hanging-punctuation: allow-end;\n"
        f"  widows: {config.widows};\n"
        f"  orphans: {config.orphans};\n"
        "}"
    )

    blocks.append(
        "h1, h2, h3 {\n"
        f"  font-family: {config.heading_font_family};\n"
        "  break-after: avoid;\n"
        "  page-break-after: avoid;\n"
        "}\n"
        "h1 {\n"
        "  string-set: chapter-title content();\n"
        "  break-before: page;\n"
        "  margin-bottom: 1.2em;\n"
        "}\n"
        "p {\n"
        f"  text-indent: {config.first_line_indent_em}em;\n"
        "  margin: 0 0 0.4em 0;\n"
        "  text-align: justify;\n"
        "}\n"
        "blockquote.poetry {\n"
        "  text-indent: 0;\n"
        "  margin: 1em 2em;\n"
        "  white-space: pre-line;\n"
        "  font-style: italic;\n"
        "}\n"
        "aside[epub|type='footnote'] {\n"
        "  font-size: 0.85em;\n"
        "  color: #44403c;\n"
        "  border-top: 0.5pt solid #d6d3d1;\n"
        "  padding-top: 0.4em;\n"
        "}\n"
        "table {\n"
        "  border-collapse: collapse;\n"
        "  width: 100%;\n"
        "  break-inside: avoid;\n"
        "  font-size: 0.9em;\n"
        "}\n"
        "th, td {\n"
        "  border: 0.5pt solid #a8a29e;\n"
        "  padding: 0.35em 0.5em;\n"
        "}"
    )

    if config.include_dark_mode:
        blocks.append(
            "@media (prefers-color-scheme: dark) {\n"
            "  body { color: #e7e5e4; background-color: #1c1917; }\n"
            "  aside[epub|type='footnote'] { color: #a8a29e; border-top-color: #44403c; }\n"
            "}"
        )

    if config.include_eink_profile:
        blocks.append(
            "@media (monochrome) {\n"
            "  body { color: #000000; background-color: #ffffff; }\n"
            "  a { color: #000000; text-decoration: underline; }\n"
            "}"
        )

    return "\n\n".join(blocks) + "\n"


_DISALLOWED_EPUB_CSS_RE = re.compile(r"\b(position\s*:\s*fixed|!important)\b", re.IGNORECASE)


def audit_stylesheet(css_text: str, *, max_bytes: int = 65536) -> CssAuditResult:
    """Validate compiled CSS against EPUB 3 reading-system best practices."""
    raw_bytes = len(css_text.encode("utf-8"))
    rule_count = css_text.count("{")
    has_paged = "@page" in css_text
    has_dark = "prefers-color-scheme: dark" in css_text
    has_eink = "@media (monochrome)" in css_text
    warnings: list[str] = []

    if raw_bytes > max_bytes:
        warnings.append(f"样式表体积 {raw_bytes} 字节超出预算 {max_bytes} 字节")
    for m in _DISALLOWED_EPUB_CSS_RE.finditer(css_text):
        warnings.append(f"检测到 EPUB 阅读器禁止或高风险 CSS 属性: {m.group(1)}")
    if "widows:" not in css_text or "orphans:" not in css_text:
        warnings.append("缺少 widows/orphans 孤寡行控制规则")

    return CssAuditResult(
        byte_size=raw_bytes,
        rule_count=rule_count,
        has_paged_media=has_paged,
        has_dark_mode=has_dark,
        has_eink_overrides=has_eink,
        warnings=tuple(warnings),
    )

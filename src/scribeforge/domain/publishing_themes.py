"""Commercial EPUB 3 / HTML5 publishing theme studio and CSS generator.

Provides 5 professionally typeset book themes covering CJK vertical classics,
modern literary editions, academic monographs, Western serif typography, and
high-contrast E-Ink readers, with full semantic styling for poetry, drama,
epigraphs, tables, footnotes, and drop caps.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from enum import Enum


class ThemeWritingMode(str, Enum):
    """CSS writing mode used by a publishing theme."""

    HORIZONTAL_TB = "horizontal-tb"
    VERTICAL_RL = "vertical-rl"


@dataclass(frozen=True)
class ThemeTypographySpec:
    """Typographic tokens for a commercial publishing theme."""

    body_font_family: str
    heading_font_family: str
    mono_font_family: str
    base_font_size_em: float
    line_height: float
    paragraph_indent_em: float
    paragraph_spacing_em: float
    letter_spacing_em: float
    background_hex: str
    ink_hex: str
    muted_ink_hex: str
    accent_hex: str
    border_hex: str
    enable_drop_cap: bool = False
    cjk_hanging_punctuation: bool = True


@dataclass(frozen=True)
class PublishingTheme:
    """Complete commercial publishing theme definition."""

    theme_id: str
    display_name: str
    display_name_zh: str
    category: str
    description: str
    writing_mode: ThemeWritingMode
    typography: ThemeTypographySpec
    recommended_for: tuple[str, ...]

    def to_metadata_dict(self) -> dict[str, object]:
        return {
            "theme_id": self.theme_id,
            "display_name": self.display_name,
            "display_name_zh": self.display_name_zh,
            "category": self.category,
            "description": self.description,
            "writing_mode": self.writing_mode.value,
            "accent_hex": self.typography.accent_hex,
            "background_hex": self.typography.background_hex,
            "ink_hex": self.typography.ink_hex,
            "recommended_for": list(self.recommended_for),
        }


@dataclass(frozen=True)
class ThemeOverrides:
    """Optional user customizations layered over any built-in theme."""

    base_font_size_em: float | None = None
    line_height: float | None = None
    paragraph_indent_em: float | None = None
    enable_drop_cap: bool | None = None


_THEMES: dict[str, PublishingTheme] = {
    "classic-cjk-vertical": PublishingTheme(
        theme_id="classic-cjk-vertical",
        display_name="Classic CJK Vertical",
        display_name_zh="古籍竖排典藏版",
        category="cjk_classic",
        description="Traditional right-to-left vertical CJK typography with crimson editorial accents and Songti serif rhythm.",
        writing_mode=ThemeWritingMode.VERTICAL_RL,
        typography=ThemeTypographySpec(
            body_font_family='"Songti SC", "Noto Serif CJK SC", "Source Han Serif SC", "SimSun", serif',
            heading_font_family='"Kaiti SC", "STKaiti", "Noto Serif CJK SC", serif',
            mono_font_family='"SF Mono", "Menlo", monospace',
            base_font_size_em=1.05,
            line_height=1.95,
            paragraph_indent_em=2.0,
            paragraph_spacing_em=0.4,
            letter_spacing_em=0.04,
            background_hex="#FBF7EE",
            ink_hex="#1E1B18",
            muted_ink_hex="#635B52",
            accent_hex="#9B2C2C",
            border_hex="#D9CEBC",
            enable_drop_cap=False,
            cjk_hanging_punctuation=True,
        ),
        recommended_for=("古籍影印", "传统线装书", "竖排民国文献", "Classical CJK"),
    ),
    "modern-cjk-literary": PublishingTheme(
        theme_id="modern-cjk-literary",
        display_name="Modern CJK Literary",
        display_name_zh="现代文学精装版",
        category="literary",
        description="Refined horizontal CJK literary typesetting with generous line rhythm, 2em indents, poetry stanzas, and warm paper tone.",
        writing_mode=ThemeWritingMode.HORIZONTAL_TB,
        typography=ThemeTypographySpec(
            body_font_family='"Noto Serif CJK SC", "Source Han Serif SC", "Songti SC", "PingFang SC", serif',
            heading_font_family='"PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif',
            mono_font_family='"JetBrains Mono", "SF Mono", monospace',
            base_font_size_em=1.0,
            line_height=1.85,
            paragraph_indent_em=2.0,
            paragraph_spacing_em=0.35,
            letter_spacing_em=0.02,
            background_hex="#FDFBF7",
            ink_hex="#22201E",
            muted_ink_hex="#6B665E",
            accent_hex="#235347",
            border_hex="#E2DDD3",
            enable_drop_cap=False,
            cjk_hanging_punctuation=True,
        ),
        recommended_for=("小说", "散文集", "诗集", "现代文学译著"),
    ),
    "academic-monograph": PublishingTheme(
        theme_id="academic-monograph",
        display_name="Academic Monograph",
        display_name_zh="学术专著标准版",
        category="academic",
        description="Structured scholarly edition with tabular numerals, crisp tables, semantic EPUB 3 footnotes, and clear section hierarchy.",
        writing_mode=ThemeWritingMode.HORIZONTAL_TB,
        typography=ThemeTypographySpec(
            body_font_family='"Georgia", "Noto Serif CJK SC", "Times New Roman", serif',
            heading_font_family='"Inter", "PingFang SC", "Helvetica Neue", sans-serif',
            mono_font_family='"JetBrains Mono", "Consolas", monospace',
            base_font_size_em=0.98,
            line_height=1.68,
            paragraph_indent_em=1.5,
            paragraph_spacing_em=0.55,
            letter_spacing_em=0.0,
            background_hex="#FFFFFF",
            ink_hex="#181A1F",
            muted_ink_hex="#555B66",
            accent_hex="#1D4E89",
            border_hex="#D6DCE5",
            enable_drop_cap=False,
            cjk_hanging_punctuation=True,
        ),
        recommended_for=("学术专著", "论文汇编", "历史档案", "双语评注本"),
    ),
    "classic-western-serif": PublishingTheme(
        theme_id="classic-western-serif",
        display_name="Classic Western Serif",
        display_name_zh="经典西文衬线版",
        category="western_classic",
        description="Traditional European/American book typography featuring Garamond/Georgia serifs, opening drop caps, and balanced margins.",
        writing_mode=ThemeWritingMode.HORIZONTAL_TB,
        typography=ThemeTypographySpec(
            body_font_family='"EB Garamond", "Garamond", "Georgia", "Palatino", serif',
            heading_font_family='"EB Garamond", "Georgia", serif',
            mono_font_family='"Courier Prime", "SF Mono", monospace',
            base_font_size_em=1.02,
            line_height=1.62,
            paragraph_indent_em=1.4,
            paragraph_spacing_em=0.25,
            letter_spacing_em=0.005,
            background_hex="#FAF8F3",
            ink_hex="#1F1D1A",
            muted_ink_hex="#686258",
            accent_hex="#7A3E2D",
            border_hex="#DED8CB",
            enable_drop_cap=True,
            cjk_hanging_punctuation=False,
        ),
        recommended_for=("English Fiction", "Biography", "Essays", "Classical Translations"),
    ),
    "eink-minimal": PublishingTheme(
        theme_id="eink-minimal",
        display_name="E-Ink Minimal High-Contrast",
        display_name_zh="墨水屏极简高对比版",
        category="eink",
        description="Zero-tint monochrome stylesheet engineered for Kindle, Kobo, and Boox e-ink displays with crisp borders and zero ghosting.",
        writing_mode=ThemeWritingMode.HORIZONTAL_TB,
        typography=ThemeTypographySpec(
            body_font_family="serif",
            heading_font_family="sans-serif",
            mono_font_family="monospace",
            base_font_size_em=1.0,
            line_height=1.75,
            paragraph_indent_em=2.0,
            paragraph_spacing_em=0.45,
            letter_spacing_em=0.0,
            background_hex="#FFFFFF",
            ink_hex="#000000",
            muted_ink_hex="#333333",
            accent_hex="#000000",
            border_hex="#666666",
            enable_drop_cap=False,
            cjk_hanging_punctuation=True,
        ),
        recommended_for=("Kindle", "Kobo", "Boox 墨水屏", "长时间无损阅读"),
    ),
}


def list_publishing_themes() -> tuple[PublishingTheme, ...]:
    """Return all built-in commercial publishing themes in deterministic order."""
    return tuple(_THEMES.values())


def get_publishing_theme(theme_id: str) -> PublishingTheme:
    """Look up a built-in theme by ID, raising KeyError with valid options if unknown."""
    key = theme_id.strip().lower()
    if key not in _THEMES:
        valid = ", ".join(sorted(_THEMES))
        raise KeyError(f"Unknown publishing theme {theme_id!r}. Valid themes: {valid}")
    return _THEMES[key]


def build_theme_stylesheet(
    theme_id: str,
    overrides: ThemeOverrides | None = None,
) -> str:
    """Compile a complete EPUB 3 / HTML5 CSS stylesheet for the chosen theme."""
    theme = get_publishing_theme(theme_id)
    t = theme.typography
    ov = overrides or ThemeOverrides()

    font_size = ov.base_font_size_em if ov.base_font_size_em is not None else t.base_font_size_em
    line_height = ov.line_height if ov.line_height is not None else t.line_height
    indent = ov.paragraph_indent_em if ov.paragraph_indent_em is not None else t.paragraph_indent_em
    drop_cap = ov.enable_drop_cap if ov.enable_drop_cap is not None else t.enable_drop_cap

    writing_css = (
        "  writing-mode: vertical-rl;\n  -epub-writing-mode: vertical-rl;\n  text-orientation: mixed;\n"
        if theme.writing_mode == ThemeWritingMode.VERTICAL_RL
        else "  writing-mode: horizontal-tb;\n"
    )
    hanging_css = "  hanging-punctuation: allow-end;\n" if t.cjk_hanging_punctuation else ""
    drop_cap_css = (
        """
p.sf-chapter-first::first-letter {
  float: left;
  font-size: 3.1em;
  line-height: 0.85;
  padding-right: 0.12em;
  font-weight: 600;
  color: var(--sf-accent);
}
"""
        if drop_cap
        else ""
    )

    return f"""/* ScribeForge Commercial Publishing Theme: {theme.display_name} ({theme.theme_id}) */
:root {{
  --sf-bg: {t.background_hex};
  --sf-ink: {t.ink_hex};
  --sf-muted: {t.muted_ink_hex};
  --sf-accent: {t.accent_hex};
  --sf-border: {t.border_hex};
}}

html, body {{
{writing_css}  background-color: var(--sf-bg);
  color: var(--sf-ink);
  font-family: {t.body_font_family};
  font-size: {font_size:.2f}em;
  line-height: {line_height:.2f};
  letter-spacing: {t.letter_spacing_em:.3f}em;
{hanging_css}  margin: 0;
  padding: 1.2em 1.4em;
  text-align: justify;
  hyphens: auto;
}}

h1, h2, h3, h4 {{
  font-family: {t.heading_font_family};
  color: var(--sf-ink);
  page-break-after: avoid;
  break-after: avoid;
  text-indent: 0;
}}

h1 {{
  font-size: 1.65em;
  border-bottom: 1px solid var(--sf-border);
  padding-bottom: 0.35em;
  margin: 1.4em 0 0.8em;
}}

h2 {{
  font-size: 1.32em;
  color: var(--sf-accent);
  margin: 1.25em 0 0.6em;
}}

p {{
  text-indent: {indent:.2f}em;
  margin: 0 0 {t.paragraph_spacing_em:.2f}em 0;
  orphans: 2;
  widows: 2;
}}

p.sf-no-indent, p.sf-chapter-first {{
  text-indent: 0;
}}
{drop_cap_css}
blockquote.sf-blockquote {{
  margin: 1.0em 1.6em;
  padding: 0.4em 0.9em;
  border-left: 3px solid var(--sf-accent);
  color: var(--sf-muted);
  font-style: italic;
}}

div.sf-epigraph {{
  margin: 0.8em 2.0em 1.4em;
  color: var(--sf-muted);
  font-style: italic;
  text-align: right;
}}

div.sf-poetry {{
  margin: 1.0em 1.8em;
  page-break-inside: avoid;
}}

div.sf-poetry p {{
  text-indent: 0;
  margin: 0.15em 0;
  text-align: left;
}}

p.sf-drama-dialogue {{
  text-indent: -1.2em;
  padding-left: 1.2em;
}}

p.sf-stage-direction {{
  text-indent: 0;
  font-style: italic;
  color: var(--sf-muted);
}}

table.sf-table {{
  width: 100%;
  border-collapse: collapse;
  margin: 1.1em 0;
  font-size: 0.92em;
  font-variant-numeric: tabular-nums;
}}

table.sf-table th, table.sf-table td {{
  border: 1px solid var(--sf-border);
  padding: 0.4em 0.55em;
  text-align: left;
}}

table.sf-table th {{
  border-bottom: 2px solid var(--sf-accent);
  font-weight: 600;
}}

table.sf-table td.num {{
  text-align: right;
}}

a.sf-noteref {{
  color: var(--sf-accent);
  text-decoration: none;
  font-size: 0.78em;
}}

aside.sf-footnote {{
  margin-top: 0.9em;
  padding-top: 0.45em;
  border-top: 1px solid var(--sf-border);
  font-size: 0.86em;
  color: var(--sf-muted);
}}

figcaption.sf-caption {{
  font-size: 0.86em;
  color: var(--sf-muted);
  text-align: center;
  margin-top: 0.35em;
}}
"""


def render_theme_preview_html(
    theme_id: str,
    sample_title: str = "第一章 江南旧事",
    sample_body: str = "窗外细雨如丝，案头的旧书散发出淡淡的油墨与纸张气息。",
    overrides: ThemeOverrides | None = None,
) -> str:
    """Generate a self-contained HTML5 specimen page for live theme preview."""
    css = build_theme_stylesheet(theme_id, overrides=overrides)
    safe_title = html.escape(sample_title)
    safe_body = html.escape(sample_body)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-Hans"><head><meta charset="utf-8" />'
        f"<title>{safe_title}</title><style>\n{css}\n</style></head>\n"
        f"<body><article><h1>{safe_title}</h1>"
        f'<p class="sf-chapter-first">{safe_body}</p>'
        '<div class="sf-poetry"><p>风急天高猿啸哀，</p><p>渚清沙白鸟飞回。</p></div>'
        "</article></body></html>"
    )

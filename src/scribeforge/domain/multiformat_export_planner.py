"""Commercial Multi-Format Ebook & Print Export Planner.

Plans and validates unified multi-format publishing outputs from one ScribeForge
manuscript across 6 commercial deliverables:
- EPUB 3 (`epub3`)
- Kindle MOBI / AZW3 (`mobi`)
- Print-Ready Typeset PDF (`pdf_print`)
- Self-Contained HTML5 Web Book (`html5`)
- Clean Archival Markdown (`markdown`)
- Editable Word Manuscript (`docx`)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum

from scribeforge.domain.publishing_themes import (
    ThemeWritingMode,
    get_publishing_theme,
)


class ExportFormat(str, Enum):
    """Supported commercial publishing export formats."""

    EPUB3 = "epub3"
    MOBI = "mobi"
    PDF_PRINT = "pdf_print"
    HTML5 = "html5"
    MARKDOWN = "markdown"
    DOCX = "docx"


class PrintTrimSize(str, Enum):
    """Standard commercial print-on-demand trim dimensions."""

    TRADE_6X9 = "6x9_in"
    DIGEST_5_5X8_5 = "5.5x8.5_in"
    A5_CJK = "a5_148x210mm"
    B5_ACADEMIC = "b5_176x250mm"


@dataclass(frozen=True)
class ExportTargetSpec:
    """User-selected export format with format-specific options."""

    fmt: ExportFormat
    output_filename: str
    theme_id: str = "modern-cjk-literary"
    trim_size: PrintTrimSize = PrintTrimSize.A5_CJK
    embed_fonts: bool = True
    include_footnotes: bool = True
    include_back_index: bool = False


@dataclass(frozen=True)
class FormatExecutionStep:
    """Validated execution plan for one output format."""

    fmt: ExportFormat
    output_filename: str
    theme_id: str
    supports_vertical_rl: bool
    supports_interactive_footnotes: bool
    estimated_steps: tuple[str, ...]
    warnings: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class MultiFormatExportPlan:
    """Complete multi-format export plan with cross-format compatibility checks."""

    book_title: str
    page_count: int
    targets: tuple[FormatExecutionStep, ...]
    shared_warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "book_title": self.book_title,
            "page_count": self.page_count,
            "target_count": len(self.targets),
            "targets": [
                {
                    "format": t.fmt.value,
                    "output_filename": t.output_filename,
                    "theme_id": t.theme_id,
                    "supports_vertical_rl": t.supports_vertical_rl,
                    "supports_interactive_footnotes": t.supports_interactive_footnotes,
                    "warnings": list(t.warnings),
                }
                for t in self.targets
            ],
            "shared_warnings": list(self.shared_warnings),
        }


_FORMAT_CAPABILITIES: dict[ExportFormat, tuple[bool, bool, tuple[str, ...]]] = {
    ExportFormat.EPUB3: (
        True,
        True,
        (
            "compile_theme_css",
            "emit_xhtml_chapters",
            "build_epub3_nav",
            "package_ocf_zip",
            "audit_epub3",
        ),
    ),
    ExportFormat.MOBI: (
        True,
        True,
        ("compile_epub3_intermediate", "convert_to_mobi_azw3", "verify_kindle_toc"),
    ),
    ExportFormat.PDF_PRINT: (
        True,
        False,
        ("compute_trim_and_bleed", "paginate_running_headers", "render_print_pdf"),
    ),
    ExportFormat.HTML5: (
        True,
        True,
        ("compile_theme_css", "emit_single_file_html5", "embed_toc_sidebar"),
    ),
    ExportFormat.MARKDOWN: (
        False,
        True,
        ("emit_clean_gfm", "emit_pandoc_footnotes"),
    ),
    ExportFormat.DOCX: (
        False,
        True,
        ("apply_editorial_styles", "emit_docx_chapters", "emit_word_footnotes"),
    ),
}


def plan_multiformat_export(
    book_title: str,
    page_count: int,
    requested_targets: Sequence[ExportTargetSpec],
    *,
    has_tables: bool = False,
    has_poetry: bool = False,
) -> MultiFormatExportPlan:
    """Validate and plan a batch multi-format commercial book export."""
    shared_warnings: list[str] = []
    if not book_title.strip():
        shared_warnings.append(
            "Book title is blank; generated packages will use fallback filename."
        )
    if page_count <= 0:
        shared_warnings.append("Book has zero digitized pages.")

    steps: list[FormatExecutionStep] = []
    seen_filenames: set[str] = set()

    for req in requested_targets:
        theme = get_publishing_theme(req.theme_id)
        supports_vrl, supports_fn, base_steps = _FORMAT_CAPABILITIES[req.fmt]
        warnings: list[str] = []

        if req.output_filename in seen_filenames:
            warnings.append(f"Duplicate output filename {req.output_filename!r}.")
        seen_filenames.add(req.output_filename)

        if theme.writing_mode == ThemeWritingMode.VERTICAL_RL and not supports_vrl:
            warnings.append(
                f"Format {req.fmt.value} does not preserve vertical-rl writing mode; will fall back to horizontal."
            )
        if req.fmt == ExportFormat.PDF_PRINT and has_tables:
            warnings.append(f"Verify wide table wrapping for print trim {req.trim_size.value}.")
        if req.fmt == ExportFormat.MARKDOWN and has_poetry:
            warnings.append(
                "Poetry stanza line breaks will be preserved with trailing hard-breaks."
            )

        step_list = list(base_steps)
        if req.include_back_index:
            step_list.append("append_back_of_book_index")

        steps.append(
            FormatExecutionStep(
                fmt=req.fmt,
                output_filename=req.output_filename,
                theme_id=theme.theme_id,
                supports_vertical_rl=supports_vrl,
                supports_interactive_footnotes=supports_fn,
                estimated_steps=tuple(step_list),
                warnings=tuple(warnings),
            )
        )

    return MultiFormatExportPlan(
        book_title=book_title,
        page_count=page_count,
        targets=tuple(steps),
        shared_warnings=tuple(shared_warnings),
    )

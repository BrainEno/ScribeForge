from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium

from scribeforge.domain.source import RenderedPage

DEFAULT_DPI = 300


@dataclass(frozen=True, slots=True)
class PdfTocItem:
    """One bookmark entry extracted from a PDF's embedded outline (TOC)."""

    level: int
    title: str
    page_index: int


def extract_pdf_toc(path: Path) -> tuple[PdfTocItem, ...]:
    """Extract embedded outline/bookmark entries from a PDF file via pdfium.

    Returns an empty tuple when the PDF has no embedded bookmarks or cannot be
    read. Entries with empty titles or out-of-range page destinations are
    skipped rather than guessed.
    """

    pdf_path = Path(path)
    if not pdf_path.is_file():
        return ()
    try:
        document = pdfium.PdfDocument(str(pdf_path))
    except Exception:  # noqa: BLE001 - unreadable/non-PDF inputs yield no outline
        return ()
    try:
        page_count = len(document)
        entries: list[PdfTocItem] = []
        for item in document.get_toc():
            title = (item.title or "").strip()
            page_index = item.page_index
            if not title or page_index is None:
                continue
            if not 0 <= int(page_index) < page_count:
                continue
            level = max(1, int(item.level) + 1)
            entries.append(PdfTocItem(level=level, title=title, page_index=int(page_index)))
        return tuple(entries)
    except Exception:  # noqa: BLE001 - malformed outline tree yields no outline
        return ()
    finally:
        document.close()


class PdfPageSource:
    """Rasterizes PDF pages to PNG through pdfium, one immutable page at a time.

    The underlying pdfium document is opened once and reused across
    ``render_page`` calls instead of being re-opened per page, which avoids
    re-parsing the PDF file on every page (see review finding F-019).
    """

    def __init__(self, path: Path, *, dpi: int = DEFAULT_DPI) -> None:
        if dpi <= 0:
            raise ValueError("PDF render DPI must be positive")
        self._path = Path(path)
        self._dpi = dpi
        self._scale = dpi / 72.0
        self._document = pdfium.PdfDocument(str(self._path))
        try:
            self._page_count = len(self._document)
        except Exception:
            self._document.close()
            raise
        if self._page_count < 1:
            self._document.close()
            raise ValueError("PDF source contains no pages")

    @property
    def page_count(self) -> int:
        return self._page_count

    def render_page(self, page_index: int) -> RenderedPage:
        if not 0 <= page_index < self._page_count:
            raise IndexError(f"PDF page index out of range: {page_index}")
        document = self._document
        page = document[page_index]
        try:
            bitmap = page.render(scale=self._scale)
            image = bitmap.to_pil()
        finally:
            page.close()

        try:
            width, height = image.size
            buffer = BytesIO()
            image.save(buffer, format="PNG")
        finally:
            image.close()
        return RenderedPage(
            page_index=page_index,
            width=int(width),
            height=int(height),
            image_bytes=buffer.getvalue(),
            extension="png",
            render_parameters={
                "dpi": self._dpi,
                "renderer": "pdfium",
                "source_format": "pdf",
            },
        )

    def close(self) -> None:
        """Close the underlying pdfium document and release its file handle."""

        self._document.close()

    def __enter__(self) -> PdfPageSource:  # noqa: PYI034 - typing_extensions is dev-only
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object,
    ) -> None:
        self.close()

"""Commercial ebook store distribution validator and ISBN-10/13 check-digit engine.

Validates an exported book's metadata, cover dimensions, file size, TOC depth,
and vertical-writing compatibility against 5 real-world retail channels:
- Apple Books
- Amazon Kindle Direct Publishing (KDP)
- Kobo Writing Life
- Google Play Books
- WeChat Read (微信读书)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum


class DistributionChannel(str, Enum):
    """Supported commercial ebook retail channels."""

    APPLE_BOOKS = "apple_books"
    KINDLE_KDP = "kindle_kdp"
    KOBO = "kobo"
    GOOGLE_PLAY_BOOKS = "google_play_books"
    WECHAT_READ = "wechat_read"


@dataclass(frozen=True)
class StoreChannelSpec:
    """Technical submission limits for a commercial ebook store."""

    channel: DistributionChannel
    display_name: str
    max_file_size_mb: float
    min_cover_width_px: int
    min_cover_height_px: int
    requires_epub3: bool
    supports_vertical_rl: bool
    max_toc_depth: int


@dataclass(frozen=True)
class ExportPackageSnapshot:
    """Measured properties of a candidate commercial ebook export."""

    title: str
    author: str
    language: str
    isbn: str = ""
    file_size_mb: float = 2.0
    cover_width_px: int = 1600
    cover_height_px: int = 2400
    epub_version: str = "3.0"
    toc_depth: int = 2
    uses_vertical_rl: bool = False
    has_valid_mimetype: bool = True


@dataclass(frozen=True)
class ChannelCheckResult:
    """Compliance verdict for a single distribution channel."""

    channel: DistributionChannel
    display_name: str
    is_ready: bool
    blockers: tuple[str, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "channel": self.channel.value,
            "display_name": self.display_name,
            "is_ready": self.is_ready,
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
        }


_CHANNEL_SPECS: tuple[StoreChannelSpec, ...] = (
    StoreChannelSpec(
        channel=DistributionChannel.APPLE_BOOKS,
        display_name="Apple Books",
        max_file_size_mb=2000.0,
        min_cover_width_px=1400,
        min_cover_height_px=1873,
        requires_epub3=True,
        supports_vertical_rl=True,
        max_toc_depth=4,
    ),
    StoreChannelSpec(
        channel=DistributionChannel.KINDLE_KDP,
        display_name="Amazon Kindle KDP",
        max_file_size_mb=650.0,
        min_cover_width_px=1000,
        min_cover_height_px=1600,
        requires_epub3=False,
        supports_vertical_rl=True,
        max_toc_depth=3,
    ),
    StoreChannelSpec(
        channel=DistributionChannel.KOBO,
        display_name="Kobo Writing Life",
        max_file_size_mb=100.0,
        min_cover_width_px=1000,
        min_cover_height_px=1500,
        requires_epub3=False,
        supports_vertical_rl=True,
        max_toc_depth=4,
    ),
    StoreChannelSpec(
        channel=DistributionChannel.GOOGLE_PLAY_BOOKS,
        display_name="Google Play Books",
        max_file_size_mb=2000.0,
        min_cover_width_px=1000,
        min_cover_height_px=1500,
        requires_epub3=False,
        supports_vertical_rl=True,
        max_toc_depth=4,
    ),
    StoreChannelSpec(
        channel=DistributionChannel.WECHAT_READ,
        display_name="WeChat Read (微信读书)",
        max_file_size_mb=100.0,
        min_cover_width_px=900,
        min_cover_height_px=1200,
        requires_epub3=True,
        supports_vertical_rl=False,
        max_toc_depth=3,
    ),
)


def validate_isbn(raw_isbn: str) -> tuple[bool, str]:
    """Validate ISBN-10 or ISBN-13 checksum digits."""
    cleaned = re.sub(r"[\s-]+", "", raw_isbn.strip()).upper()
    if not cleaned:
        return False, "empty_isbn"
    if len(cleaned) == 10:
        if not re.match(r"^\d{9}[\dX]$", cleaned):
            return False, "invalid_isbn10_format"
        total = 0
        for idx, ch in enumerate(cleaned):
            val = 10 if ch == "X" else int(ch)
            total += val * (10 - idx)
        return (total % 11 == 0), ("valid_isbn10" if total % 11 == 0 else "invalid_isbn10_checksum")
    if len(cleaned) == 13:
        if not cleaned.isdigit():
            return False, "invalid_isbn13_format"
        total = sum(int(ch) * (1 if idx % 2 == 0 else 3) for idx, ch in enumerate(cleaned))
        return (total % 10 == 0), ("valid_isbn13" if total % 10 == 0 else "invalid_isbn13_checksum")
    return False, "invalid_isbn_length"


def evaluate_distribution_readiness(
    pkg: ExportPackageSnapshot,
) -> tuple[ChannelCheckResult, ...]:
    """Validate an export package against all 5 commercial ebook store channels."""
    isbn_valid, isbn_reason = validate_isbn(pkg.isbn) if pkg.isbn.strip() else (True, "optional")
    results: list[ChannelCheckResult] = []

    for spec in _CHANNEL_SPECS:
        blockers: list[str] = []
        warnings: list[str] = []

        if not pkg.has_valid_mimetype:
            blockers.append("Invalid EPUB mimetype entry")
        if not pkg.title.strip():
            blockers.append("Missing required book title")
        if not pkg.author.strip():
            warnings.append("Author metadata is blank")
        if not pkg.language.strip():
            blockers.append("Missing BCP-47 language metadata")
        if pkg.isbn.strip() and not isbn_valid:
            blockers.append(f"Invalid ISBN ({isbn_reason})")
        if pkg.file_size_mb > spec.max_file_size_mb:
            blockers.append(
                f"Package {pkg.file_size_mb:.1f} MB exceeds {spec.max_file_size_mb:.0f} MB limit"
            )
        if (
            pkg.cover_width_px < spec.min_cover_width_px
            or pkg.cover_height_px < spec.min_cover_height_px
        ):
            warnings.append(
                f"Cover {pkg.cover_width_px}x{pkg.cover_height_px} below recommended "
                f"{spec.min_cover_width_px}x{spec.min_cover_height_px}"
            )
        if spec.requires_epub3 and not pkg.epub_version.startswith("3"):
            blockers.append(
                f"{spec.display_name} requires EPUB 3.x (got {pkg.epub_version or 'unknown'})"
            )
        if pkg.uses_vertical_rl and not spec.supports_vertical_rl:
            warnings.append(f"{spec.display_name} has limited vertical-rl rendering support")
        if pkg.toc_depth > spec.max_toc_depth:
            warnings.append(
                f"TOC depth {pkg.toc_depth} exceeds recommended max {spec.max_toc_depth}"
            )

        results.append(
            ChannelCheckResult(
                channel=spec.channel,
                display_name=spec.display_name,
                is_ready=(len(blockers) == 0),
                blockers=tuple(blockers),
                warnings=tuple(warnings),
            )
        )
    return tuple(results)

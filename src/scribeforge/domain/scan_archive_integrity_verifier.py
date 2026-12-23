"""Archival preservation & BagIt-style SHA-256 package integrity verifier.

Designed for library digitization contracts and commercial archival deliveries:
1. Generates standard BagIt-style ``manifest-sha256.txt`` payload digests.
2. Verifies a package directory or in-memory file map against an expected
   manifest, classifying files as ``valid``, ``missing``, ``corrupted``, or
   ``unexpected``.
3. Validates page-scan filename sequence continuity (detects gaps such as
   ``page_0001.png``, ``page_0002.png``, ``page_0004.png``).
"""

from __future__ import annotations

import hashlib
import itertools
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum


class FileVerificationStatus(str, Enum):
    """Verification status of a single archival payload file."""

    VALID = "valid"
    MISSING = "missing"
    CORRUPTED = "corrupted"
    UNEXPECTED = "unexpected"


@dataclass(frozen=True, slots=True)
class FileIntegrityItem:
    """Single file integrity verification outcome."""

    relative_path: str
    status: FileVerificationStatus
    expected_sha256: str = ""
    actual_sha256: str = ""


@dataclass(frozen=True, slots=True)
class ArchiveVerificationReport:
    """Complete BagIt-style archive verification report."""

    items: tuple[FileIntegrityItem, ...]
    valid_count: int
    missing_count: int
    corrupted_count: int
    unexpected_count: int
    sequence_gaps: tuple[int, ...]

    @property
    def is_intact(self) -> bool:
        return self.missing_count == 0 and self.corrupted_count == 0 and self.unexpected_count == 0

    def to_markdown(self) -> str:
        lines = [
            "# 归档包完整性校验报告 (BagIt SHA-256)",
            "",
            f"- 完整性结论: **{'PASS' if self.is_intact else 'FAIL'}**",
            f"- 校验通过: {self.valid_count}",
            f"- 缺失文件: {self.missing_count}",
            f"- 摘要损坏: {self.corrupted_count}",
            f"- 未登记额外文件: {self.unexpected_count}",
            f"- 扫描页编号缺口: {', '.join(str(g) for g in self.sequence_gaps) or '无'}",
        ]
        return "\n".join(lines)


_PAGE_NUM_RE = re.compile(r"(\d+)(?=\.[^.]+$)")


def build_bagit_manifest(files: Mapping[str, bytes]) -> str:
    """Generate a deterministic ``manifest-sha256.txt`` payload string."""
    lines: list[str] = []
    for rel_path in sorted(files):
        digest = hashlib.sha256(files[rel_path]).hexdigest()
        lines.append(f"{digest}  {rel_path}")
    return "\n".join(lines) + ("\n" if lines else "")


def parse_bagit_manifest(manifest_text: str) -> dict[str, str]:
    """Parse a ``manifest-sha256.txt`` string into ``{relative_path: sha256}``."""
    expected: dict[str, str] = {}
    for raw_line in manifest_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) == 2:
            digest, rel_path = parts[0].lower(), parts[1].strip()
            expected[rel_path] = digest
    return expected


def detect_filename_sequence_gaps(filenames: Sequence[str]) -> tuple[int, ...]:
    """Detect missing integer indices in numbered page scan filenames."""
    indices: list[int] = []
    for name in filenames:
        m = _PAGE_NUM_RE.search(name)
        if m:
            indices.append(int(m.group(1)))
    if len(indices) < 2:
        return ()
    uniq = sorted(set(indices))
    gaps: list[int] = []
    for a, b in itertools.pairwise(uniq):
        if b - a > 1:
            gaps.extend(range(a + 1, b))
    return tuple(gaps)


def verify_archive_payload(
    manifest_text: str,
    actual_files: Mapping[str, bytes],
) -> ArchiveVerificationReport:
    """Verify an archive payload map against a BagIt SHA-256 manifest."""
    expected = parse_bagit_manifest(manifest_text)
    items: list[FileIntegrityItem] = []
    valid = 0
    missing = 0
    corrupted = 0
    unexpected = 0

    for rel_path in sorted(expected):
        exp_hash = expected[rel_path]
        if rel_path not in actual_files:
            missing += 1
            items.append(
                FileIntegrityItem(
                    relative_path=rel_path,
                    status=FileVerificationStatus.MISSING,
                    expected_sha256=exp_hash,
                )
            )
            continue
        act_hash = hashlib.sha256(actual_files[rel_path]).hexdigest()
        if act_hash == exp_hash:
            valid += 1
            items.append(
                FileIntegrityItem(
                    relative_path=rel_path,
                    status=FileVerificationStatus.VALID,
                    expected_sha256=exp_hash,
                    actual_sha256=act_hash,
                )
            )
        else:
            corrupted += 1
            items.append(
                FileIntegrityItem(
                    relative_path=rel_path,
                    status=FileVerificationStatus.CORRUPTED,
                    expected_sha256=exp_hash,
                    actual_sha256=act_hash,
                )
            )

    for rel_path in sorted(actual_files):
        if rel_path not in expected:
            unexpected += 1
            items.append(
                FileIntegrityItem(
                    relative_path=rel_path,
                    status=FileVerificationStatus.UNEXPECTED,
                    actual_sha256=hashlib.sha256(actual_files[rel_path]).hexdigest(),
                )
            )

    gaps = detect_filename_sequence_gaps(sorted(actual_files.keys()))
    return ArchiveVerificationReport(
        items=tuple(items),
        valid_count=valid,
        missing_count=missing,
        corrupted_count=corrupted,
        unexpected_count=unexpected,
        sequence_gaps=gaps,
    )

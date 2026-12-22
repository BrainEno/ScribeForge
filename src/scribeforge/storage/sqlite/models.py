"""Data records, exceptions, and asset helpers for SQLiteStore."""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scribeforge.domain.alignment import PageAlignment
from scribeforge.domain.page_asset import PageAssetEvidence, parse_page_asset_evidence
from scribeforge.domain.risk import PairRisk, ReviewCandidate
from scribeforge.domain.vlm import VLMReading


def _measure_page_asset(path: Path) -> tuple[str, int]:
    """Hash and count the same byte stream, even if the path is replaced."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


class JobAlreadyRunningError(RuntimeError):
    """A process cannot claim work while another process owns the project lock."""


class DecisionAlreadyExists(RuntimeError):
    """A machine decision lost a race to an existing decision."""


class JobOwnershipError(RuntimeError):
    """Only the store that claimed a job may complete or fail that job."""


@dataclass(frozen=True, slots=True)
class DecisionRecord:
    id: int
    project_id: int
    page_index: int
    pair_index: int
    selected_text: str
    actor: str
    evidence_refs: tuple[str, ...]
    created_at: str
    #: Risk the page reported for this pair when the decision was accepted, and the
    #: reason codes behind it. ``None`` for rows written before schema v9 and for
    #: pairs whose page reported no risk at all. Stored rather than recomputed so an
    #: audit years later sees the numbers the decision was actually made on, even
    #: after the scoring heuristics change.
    risk_score: float | None = None
    risk_reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PageConfirmation:
    """A deliberate statement that a page has no text to transcribe.

    Both engines returning nothing is *not* the same fact as a blank leaf: it is
    also what a crashed worker, a mis-decoded raster or a page torn out of the scan
    look like. Only an explicit confirmation — by a person, or by a measurement
    that proves there is no ink — lets such a page into the export (issue #74).
    """

    id: int
    page_index: int
    kind: str
    actor: str
    reason: str
    ink_ratio: float | None
    created_at: str

    verification_id: int | None = None
    raster_sha256: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in ("blank", "non_text"):
            raise ValueError("page confirmation kind must be 'blank' or 'non_text'")
        if self.actor not in ("human", "evidence"):
            raise ValueError("page confirmation actor must be 'human' or 'evidence'")
        if not self.reason.strip():
            raise ValueError("a page confirmation must record why it was made")
        if self.ink_ratio is not None and not 0.0 <= self.ink_ratio <= 1.0:
            raise ValueError("ink ratio must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class FigureConfirmation:
    """A person's decision to embed one OCR-reported region on a mixed page.

    The crop is bound to the source raster digest and the latest verification
    batch it was reviewed against. Assembly refuses stale confirmations rather
    than silently dropping or re-cropping an approved illustration.
    """

    id: int
    page_index: int
    verification_id: int
    run_id: int
    block_index: int
    box_x: float
    box_y: float
    box_width: float
    box_height: float
    source_sha256: str
    crop_sha256: str
    crop_png: bytes = field(repr=False)
    anchor_pair_index: int
    caption: str
    reason: str
    created_at: str

    def __post_init__(self) -> None:
        if (
            min(self.run_id, self.verification_id) < 1
            or min(self.page_index, self.block_index, self.anchor_pair_index) < 0
        ):
            raise ValueError("invalid figure confirmation scope")
        if len(self.source_sha256) != 64 or len(self.crop_sha256) != 64:
            raise ValueError("figure confirmation digests must be SHA-256 hex")
        if hashlib.sha256(self.crop_png).hexdigest() != self.crop_sha256:
            raise ValueError("figure confirmation crop bytes do not match their digest")
        if not self.reason.strip():
            raise ValueError("a figure confirmation must record why it was made")
        if not 0 < self.box_width <= 1 or not 0 < self.box_height <= 1:
            raise ValueError("figure confirmation box must have positive size")
        if self.box_x < 0 or self.box_y < 0:
            raise ValueError("figure confirmation box cannot start outside the page")
        if self.box_x + self.box_width > 1 or self.box_y + self.box_height > 1:
            raise ValueError("figure confirmation box must fit inside the page")


@dataclass(frozen=True, slots=True)
class ProjectRecord:
    id: int
    title: str
    source_uri: str
    source_sha256: str
    created_at: str


@dataclass(frozen=True, slots=True)
class PageRecord:
    id: int
    project_id: int
    page_index: int
    source_image: str
    width: int
    height: int
    #: Evidence about the rendered page image (schema v11+). Nullable so projects
    #: imported before v11 keep opening; all four NULLs mean "evidence missing".
    page_asset_sha256: str | None = None
    page_asset_byte_size: int | None = None
    page_asset_parameters_json: str | None = None
    page_asset_version: int | None = None

    def asset_evidence(self) -> PageAssetEvidence | None:
        return parse_page_asset_evidence(
            self.page_asset_sha256,
            self.page_asset_byte_size,
            self.page_asset_parameters_json,
            self.page_asset_version,
        )


def _page_record(row: sqlite3.Row) -> PageRecord:
    return PageRecord(
        id=int(row["id"]),
        project_id=int(row["project_id"]),
        page_index=int(row["page_index"]),
        source_image=str(row["source_image"]),
        width=int(row["width"]),
        height=int(row["height"]),
        page_asset_sha256=row["page_asset_sha256"],
        page_asset_byte_size=row["page_asset_byte_size"],
        page_asset_parameters_json=row["page_asset_parameters_json"],
        page_asset_version=row["page_asset_version"],
    )


@dataclass(frozen=True, slots=True)
class PreprocessRecord:
    """Stored preprocessing evidence for one page."""

    page_index: int
    settings: dict[str, Any]
    applied: tuple[str, ...]
    measured_skew_degrees: float
    output_image: str
    output_sha256: str
    output_width: int
    output_height: int
    notes: dict[str, Any]
    created_at: str


@dataclass(frozen=True, slots=True)
class VerificationRecord:
    id: int
    primary_run_id: int
    secondary_run_id: int
    alignment: PageAlignment
    risks: tuple[PairRisk, ...]
    candidates: tuple[ReviewCandidate, ...]


@dataclass(frozen=True, slots=True)
class VLMReviewRecord:
    id: int
    verification_run_id: int
    pair_index: int
    crop_path: str
    crop_sha256: str
    reading: VLMReading
    created_at: str


@dataclass(frozen=True, slots=True)
class OCRInputFrame:
    kind: str
    sha256: str
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class CropInputEvidence:
    verification_id: int
    pair_index: int
    frame_sha256: str
    crop_sha256: str
    crop_path: str
    x: int
    y: int
    width: int
    height: int
    scale: int

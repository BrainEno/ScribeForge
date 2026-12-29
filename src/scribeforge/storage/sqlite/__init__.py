"""Layered SQLite storage package for ScribeForge.

Decomposes ``SQLiteStore`` into cohesive repository mixins:
- ``models``: dataclasses, exceptions, and asset measurement helpers
- ``_base``: connection lifecycle, writer locking, and core lookup helpers
- ``schema``: schema creation and incremental migrations (v1..v21)
- ``projects``: project records, page assets, rehashing, and source metadata
- ``jobs``: page-granular and book-level job state transitions
- ``ocr``: preprocessing, book structure, and OCR evidence persistence
- ``verification``: alignment verification, risk, and VLM review evidence
- ``decisions``: append-only human decisions, page & figure confirmations
"""

from __future__ import annotations

from .adjudication_calibration import _AdjudicationCalibrationMixin
from .adjudication_engine import _AdjudicationEngineRepositoryMixin
from .adjudication_escalations import _AdjudicationEscalationMixin
from .decisions import _DecisionRepositoryMixin
from .ignore_regions import _IgnoreRegionRepositoryMixin
from .jobs import _JobRepositoryMixin
from .models import (
    CropInputEvidence,
    DecisionAlreadyExists,
    DecisionRecord,
    FigureConfirmation,
    JobAlreadyRunningError,
    JobOwnershipError,
    OCRInputFrame,
    PageConfirmation,
    PageRecord,
    PreprocessRecord,
    ProjectRecord,
    VerificationRecord,
    VLMReviewRecord,
    _measure_page_asset,
    _page_record,
)
from .ocr import _OcrRepositoryMixin
from .projects import _ProjectRepositoryMixin
from .schema import _SchemaMixin
from .verification import _VerificationRepositoryMixin


class SQLiteStore(
    _SchemaMixin,
    _ProjectRepositoryMixin,
    _JobRepositoryMixin,
    _OcrRepositoryMixin,
    _VerificationRepositoryMixin,
    _DecisionRepositoryMixin,
    _AdjudicationEngineRepositoryMixin,
    _AdjudicationCalibrationMixin,
    _AdjudicationEscalationMixin,
    _IgnoreRegionRepositoryMixin,
):
    """Evidence-grade SQLite persistence store for ScribeForge projects."""


__all__ = [
    "CropInputEvidence",
    "DecisionAlreadyExists",
    "DecisionRecord",
    "FigureConfirmation",
    "JobAlreadyRunningError",
    "JobOwnershipError",
    "OCRInputFrame",
    "PageConfirmation",
    "PageRecord",
    "PreprocessRecord",
    "ProjectRecord",
    "SQLiteStore",
    "VLMReviewRecord",
    "VerificationRecord",
    "_measure_page_asset",
    "_page_record",
]

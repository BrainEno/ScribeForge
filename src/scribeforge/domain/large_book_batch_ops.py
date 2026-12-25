"""Production-grade batch proofing, triage, and bulk-edit engine for 300–600+ page books.

Addresses the primary bottleneck in commercial book digitization: reviewing and
normalizing hundreds of scanned pages efficiently without losing auditability.
Provides:

1. **Priority Triage Queue**: ranks pages and blocks by composite risk
   (low OCR confidence, cross-page continuity seams, glossary conflicts, and
   suspicious punctuation/mojibake) and chunks them into manageable review
   sprints with realistic time estimates.
2. **Safe Bulk Find & Replace**: supports literal and regex replacements across
   targeted page ranges with dry-run diff previews, match histograms, and
   exact reversible undo snapshots.
3. **Chapter & Book Proofing Velocity**: computes chapter-by-chapter completion
   rates, reviewer throughput (pages/hr, blocks/hr), and remaining ETA.
"""

from __future__ import annotations

import math
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

_MOJIBAKE_RE = re.compile(r"[\ufffd\x00-\x08\x0b\x0c\x0e-\x1f]")
_SUSPICIOUS_PUNCT_RE = re.compile(r"(?:[，。！？]{3,}|[,.;:]{3,}|\s{4,})")


@dataclass(frozen=True, slots=True)
class LargeBookBlock:
    """Normalized block representation for large-book batch operations."""

    page_index: int
    block_id: str
    chapter_title: str
    text: str
    confidence: float = 0.95
    reviewed: bool = False
    has_glossary_hit: bool = False
    has_continuity_seam: bool = False

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> LargeBookBlock:
        return cls(
            page_index=int(data.get("page_index", 0)),
            block_id=str(data.get("block_id", "b0")),
            chapter_title=str(data.get("chapter_title", "Chapter 1")),
            text=str(data.get("text", "")),
            confidence=float(data.get("confidence", 0.95)),
            reviewed=bool(data.get("reviewed", False)),
            has_glossary_hit=bool(data.get("has_glossary_hit", False)),
            has_continuity_seam=bool(data.get("has_continuity_seam", False)),
        )


@dataclass(frozen=True, slots=True)
class TriageQueueItem:
    """Single prioritized review item in a large-book proofing queue."""

    page_index: int
    block_id: str
    chapter_title: str
    risk_score: float
    severity: str  # "critical" | "high" | "medium" | "low"
    reasons: tuple[str, ...]
    excerpt: str
    estimated_seconds: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "block_id": self.block_id,
            "chapter_title": self.chapter_title,
            "risk_score": round(self.risk_score, 2),
            "severity": self.severity,
            "reasons": list(self.reasons),
            "excerpt": self.excerpt,
            "estimated_seconds": self.estimated_seconds,
        }


@dataclass(frozen=True, slots=True)
class ReviewSprintBatch:
    """Time-boxed proofing sprint grouping consecutive high-priority items."""

    sprint_index: int
    page_range: tuple[int, int]
    item_count: int
    critical_count: int
    high_count: int
    estimated_minutes: float
    items: tuple[TriageQueueItem, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sprint_index": self.sprint_index,
            "page_range": [self.page_range[0], self.page_range[1]],
            "item_count": self.item_count,
            "critical_count": self.critical_count,
            "high_count": self.high_count,
            "estimated_minutes": round(self.estimated_minutes, 1),
            "items": [i.to_dict() for i in self.items],
        }


@dataclass(frozen=True, slots=True)
class PriorityTriageReport:
    """Complete priority triage queue and sprint schedule for a large book."""

    total_pages: int
    total_blocks: int
    unreviewed_blocks: int
    flagged_items_count: int
    estimated_total_minutes: float
    severity_counts: dict[str, int]
    sprints: tuple[ReviewSprintBatch, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_pages": self.total_pages,
            "total_blocks": self.total_blocks,
            "unreviewed_blocks": self.unreviewed_blocks,
            "flagged_items_count": self.flagged_items_count,
            "estimated_total_minutes": round(self.estimated_total_minutes, 1),
            "severity_counts": dict(self.severity_counts),
            "sprints": [s.to_dict() for s in self.sprints],
        }


@dataclass(frozen=True, slots=True)
class BulkReplaceDiffEntry:
    """Single block change record produced by bulk find-and-replace."""

    page_index: int
    block_id: str
    before_text: str
    after_text: str
    replacements_in_block: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "block_id": self.block_id,
            "before_text": self.before_text,
            "after_text": self.after_text,
            "replacements_in_block": self.replacements_in_block,
        }


@dataclass(frozen=True, slots=True)
class BulkReplaceResult:
    """Result of a dry-run or committed bulk find-and-replace operation."""

    operation_id: str
    pattern: str
    replacement: str
    use_regex: bool
    dry_run: bool
    total_replacements: int
    modified_block_count: int
    pages_affected: tuple[int, ...]
    diffs: tuple[BulkReplaceDiffEntry, ...]
    updated_blocks: tuple[LargeBookBlock, ...]
    undo_snapshot: dict[tuple[int, str], str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "pattern": self.pattern,
            "replacement": self.replacement,
            "use_regex": self.use_regex,
            "dry_run": self.dry_run,
            "total_replacements": self.total_replacements,
            "modified_block_count": self.modified_block_count,
            "pages_affected": list(self.pages_affected),
            "diffs": [d.to_dict() for d in self.diffs],
        }


@dataclass(frozen=True, slots=True)
class ChapterProgressMetrics:
    """Proofing completion breakdown for one chapter."""

    chapter_title: str
    page_count: int
    total_blocks: int
    reviewed_blocks: int
    completion_pct: float
    avg_confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_title": self.chapter_title,
            "page_count": self.page_count,
            "total_blocks": self.total_blocks,
            "reviewed_blocks": self.reviewed_blocks,
            "completion_pct": round(self.completion_pct, 2),
            "avg_confidence": round(self.avg_confidence, 3),
        }


@dataclass(frozen=True, slots=True)
class ProofingVelocityReport:
    """Throughput and ETA telemetry for a large-book proofing campaign."""

    total_pages: int
    reviewed_pages: int
    total_blocks: int
    reviewed_blocks: int
    overall_completion_pct: float
    blocks_per_hour: float
    pages_per_hour: float
    estimated_remaining_hours: float
    chapters: tuple[ChapterProgressMetrics, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_pages": self.total_pages,
            "reviewed_pages": self.reviewed_pages,
            "total_blocks": self.total_blocks,
            "reviewed_blocks": self.reviewed_blocks,
            "overall_completion_pct": round(self.overall_completion_pct, 2),
            "blocks_per_hour": round(self.blocks_per_hour, 1),
            "pages_per_hour": round(self.pages_per_hour, 1),
            "estimated_remaining_hours": round(self.estimated_remaining_hours, 2),
            "chapters": [c.to_dict() for c in self.chapters],
        }


def _score_block_risk(blk: LargeBookBlock) -> TriageQueueItem | None:
    if blk.reviewed:
        return None
    risk = 0.0
    reasons: list[str] = []

    if blk.confidence < 0.70:
        risk += 50.0 + (0.70 - blk.confidence) * 60.0
        reasons.append("very_low_ocr_confidence")
    elif blk.confidence < 0.85:
        risk += 24.0 + (0.85 - blk.confidence) * 80.0
        reasons.append("moderate_ocr_confidence")

    if _MOJIBAKE_RE.search(blk.text):
        risk += 45.0
        reasons.append("mojibake_or_control_char")

    if _SUSPICIOUS_PUNCT_RE.search(blk.text):
        risk += 16.0
        reasons.append("repeated_punctuation_or_spacing")

    if blk.has_glossary_hit:
        risk += 22.0
        reasons.append("glossary_inconsistency")

    if blk.has_continuity_seam:
        risk += 18.0
        reasons.append("cross_page_continuity_seam")

    if risk <= 0.0:
        return None

    capped = min(100.0, risk)
    if capped >= 70.0:
        severity = "critical"
        est_sec = 25
    elif capped >= 45.0:
        severity = "high"
        est_sec = 16
    elif capped >= 22.0:
        severity = "medium"
        est_sec = 10
    else:
        severity = "low"
        est_sec = 6

    excerpt = blk.text.replace("\n", " ").strip()[:80]
    return TriageQueueItem(
        page_index=blk.page_index,
        block_id=blk.block_id,
        chapter_title=blk.chapter_title,
        risk_score=capped,
        severity=severity,
        reasons=tuple(reasons),
        excerpt=excerpt,
        estimated_seconds=est_sec,
    )


def build_priority_triage_queue(
    blocks: Sequence[LargeBookBlock | Mapping[str, Any]],
    *,
    sprint_size: int = 25,
    min_severity: str = "low",
) -> PriorityTriageReport:
    """Rank unreviewed blocks by risk and partition them into time-boxed review sprints."""
    severity_rank = {"low": 0, "medium": 1, "high": 2, "critical": 3}
    min_rank = severity_rank.get(min_severity.lower(), 0)

    normalized = [
        b if isinstance(b, LargeBookBlock) else LargeBookBlock.from_mapping(b) for b in blocks
    ]
    pages = {b.page_index for b in normalized}
    unreviewed = sum(1 for b in normalized if not b.reviewed)

    scored: list[TriageQueueItem] = []
    for blk in normalized:
        item = _score_block_risk(blk)
        if item is not None and severity_rank[item.severity] >= min_rank:
            scored.append(item)

    # Sort highest risk first, then page order for reviewer locality
    scored.sort(key=lambda i: (-i.risk_score, i.page_index, i.block_id))

    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for item in scored:
        counts[item.severity] += 1

    batch_size = max(1, int(sprint_size))
    sprints: list[ReviewSprintBatch] = []
    for idx in range(0, len(scored), batch_size):
        chunk = scored[idx : idx + batch_size]
        p_min = min(i.page_index for i in chunk)
        p_max = max(i.page_index for i in chunk)
        est_min = sum(i.estimated_seconds for i in chunk) / 60.0
        sprints.append(
            ReviewSprintBatch(
                sprint_index=len(sprints) + 1,
                page_range=(p_min, p_max),
                item_count=len(chunk),
                critical_count=sum(1 for i in chunk if i.severity == "critical"),
                high_count=sum(1 for i in chunk if i.severity == "high"),
                estimated_minutes=est_min,
                items=tuple(chunk),
            )
        )

    total_minutes = sum(s.estimated_minutes for s in sprints)
    return PriorityTriageReport(
        total_pages=len(pages),
        total_blocks=len(normalized),
        unreviewed_blocks=unreviewed,
        flagged_items_count=len(scored),
        estimated_total_minutes=total_minutes,
        severity_counts=counts,
        sprints=tuple(sprints),
    )


def preview_and_apply_bulk_replace(
    blocks: Sequence[LargeBookBlock | Mapping[str, Any]],
    *,
    pattern: str,
    replacement: str,
    use_regex: bool = False,
    case_sensitive: bool = True,
    page_start: int | None = None,
    page_end: int | None = None,
    dry_run: bool = False,
) -> BulkReplaceResult:
    """Perform a safe bulk find-and-replace across a page range with undo snapshot."""
    if not pattern:
        raise ValueError("pattern must not be empty")
    flags = 0 if case_sensitive else re.IGNORECASE
    compiled = re.compile(pattern if use_regex else re.escape(pattern), flags)

    normalized = [
        b if isinstance(b, LargeBookBlock) else LargeBookBlock.from_mapping(b) for b in blocks
    ]
    op_id = f"bulk-{uuid.uuid4().hex[:10]}"
    diffs: list[BulkReplaceDiffEntry] = []
    updated: list[LargeBookBlock] = []
    undo_snapshot: dict[tuple[int, str], str] = {}
    affected_pages: set[int] = set()
    total_replacements = 0

    for blk in normalized:
        in_range = (page_start is None or blk.page_index >= page_start) and (
            page_end is None or blk.page_index <= page_end
        )
        if not in_range:
            updated.append(blk)
            continue

        new_text, count = compiled.subn(replacement, blk.text)
        if count > 0 and new_text != blk.text:
            total_replacements += count
            affected_pages.add(blk.page_index)
            diffs.append(
                BulkReplaceDiffEntry(
                    page_index=blk.page_index,
                    block_id=blk.block_id,
                    before_text=blk.text,
                    after_text=new_text,
                    replacements_in_block=count,
                )
            )
            undo_snapshot[(blk.page_index, blk.block_id)] = blk.text
            if dry_run:
                updated.append(blk)
            else:
                updated.append(
                    LargeBookBlock(
                        page_index=blk.page_index,
                        block_id=blk.block_id,
                        chapter_title=blk.chapter_title,
                        text=new_text,
                        confidence=blk.confidence,
                        reviewed=blk.reviewed,
                        has_glossary_hit=blk.has_glossary_hit,
                        has_continuity_seam=blk.has_continuity_seam,
                    )
                )
        else:
            updated.append(blk)

    return BulkReplaceResult(
        operation_id=op_id,
        pattern=pattern,
        replacement=replacement,
        use_regex=use_regex,
        dry_run=dry_run,
        total_replacements=total_replacements,
        modified_block_count=len(diffs),
        pages_affected=tuple(sorted(affected_pages)),
        diffs=tuple(diffs),
        updated_blocks=tuple(updated),
        undo_snapshot=undo_snapshot,
    )


def revert_bulk_replace(
    blocks: Sequence[LargeBookBlock],
    undo_snapshot: Mapping[tuple[int, str], str],
) -> tuple[LargeBookBlock, ...]:
    """Restore original block texts using a BulkReplaceResult undo snapshot."""
    restored: list[LargeBookBlock] = []
    for blk in blocks:
        key = (blk.page_index, blk.block_id)
        if key in undo_snapshot:
            restored.append(
                LargeBookBlock(
                    page_index=blk.page_index,
                    block_id=blk.block_id,
                    chapter_title=blk.chapter_title,
                    text=undo_snapshot[key],
                    confidence=blk.confidence,
                    reviewed=blk.reviewed,
                    has_glossary_hit=blk.has_glossary_hit,
                    has_continuity_seam=blk.has_continuity_seam,
                )
            )
        else:
            restored.append(blk)
    return tuple(restored)


def compute_proofing_velocity_report(
    blocks: Sequence[LargeBookBlock | Mapping[str, Any]],
    *,
    elapsed_hours: float = 1.0,
) -> ProofingVelocityReport:
    """Compute chapter-by-chapter completion metrics, throughput, and remaining ETA."""
    normalized = [
        b if isinstance(b, LargeBookBlock) else LargeBookBlock.from_mapping(b) for b in blocks
    ]
    if not normalized:
        return ProofingVelocityReport(
            total_pages=0,
            reviewed_pages=0,
            total_blocks=0,
            reviewed_blocks=0,
            overall_completion_pct=100.0,
            blocks_per_hour=0.0,
            pages_per_hour=0.0,
            estimated_remaining_hours=0.0,
            chapters=(),
        )

    pages_blocks: dict[int, list[LargeBookBlock]] = {}
    chapter_blocks: dict[str, list[LargeBookBlock]] = {}
    for blk in normalized:
        pages_blocks.setdefault(blk.page_index, []).append(blk)
        chapter_blocks.setdefault(blk.chapter_title, []).append(blk)

    total_pages = len(pages_blocks)
    reviewed_pages = sum(1 for p_blks in pages_blocks.values() if all(b.reviewed for b in p_blks))
    total_blocks = len(normalized)
    reviewed_blocks = sum(1 for b in normalized if b.reviewed)
    completion_pct = (reviewed_blocks / total_blocks) * 100.0

    safe_hours = max(0.05, float(elapsed_hours))
    blocks_per_hr = reviewed_blocks / safe_hours
    pages_per_hr = reviewed_pages / safe_hours
    remaining_blocks = total_blocks - reviewed_blocks
    if remaining_blocks == 0:
        eta_hours = 0.0
    elif blocks_per_hr > 0.0:
        eta_hours = remaining_blocks / blocks_per_hr
    else:
        # Fallback baseline: 180 blocks/hour for an experienced proofreader
        eta_hours = remaining_blocks / 180.0

    chapters: list[ChapterProgressMetrics] = []
    for title, ch_blks in chapter_blocks.items():
        ch_pages = {b.page_index for b in ch_blks}
        ch_rev = sum(1 for b in ch_blks if b.reviewed)
        ch_avg_conf = sum(b.confidence for b in ch_blks) / len(ch_blks)
        chapters.append(
            ChapterProgressMetrics(
                chapter_title=title,
                page_count=len(ch_pages),
                total_blocks=len(ch_blks),
                reviewed_blocks=ch_rev,
                completion_pct=(ch_rev / len(ch_blks)) * 100.0,
                avg_confidence=ch_avg_conf,
            )
        )

    return ProofingVelocityReport(
        total_pages=total_pages,
        reviewed_pages=reviewed_pages,
        total_blocks=total_blocks,
        reviewed_blocks=reviewed_blocks,
        overall_completion_pct=completion_pct,
        blocks_per_hour=blocks_per_hr,
        pages_per_hour=pages_per_hr,
        estimated_remaining_hours=0.0 if math.isnan(eta_hours) else eta_hours,
        chapters=tuple(chapters),
    )


__all__ = [
    "BulkReplaceDiffEntry",
    "BulkReplaceResult",
    "ChapterProgressMetrics",
    "LargeBookBlock",
    "PriorityTriageReport",
    "ProofingVelocityReport",
    "ReviewSprintBatch",
    "TriageQueueItem",
    "build_priority_triage_queue",
    "compute_proofing_velocity_report",
    "preview_and_apply_bulk_replace",
    "revert_bulk_replace",
]

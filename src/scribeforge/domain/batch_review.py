"""Large-book (300–600 page) batch review engine: triage, find-replace, undo, progress.

Pure domain logic shared by CLI batch commands and desktop workflow tools.
Designed for safety on multi-hundred-page books:
  - Every batch decision produces an explicit dry-run plan before commit.
  - Multi-step undo/redo stack tracks exact before/after text per item.
  - Plain-text and bounded regex find-and-replace detects systematic OCR errors
    (e.g. ``巳`` -> ``已``, ``曰`` -> ``日``) across hundreds of review items.
  - Page-level heatmap & ETA telemetry keeps long proofreading sessions legible.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class BatchActionKind(str, Enum):
    ACCEPT_PRIMARY = "accept_primary"
    ACCEPT_SECONDARY = "accept_secondary"
    ACCEPT_VLM = "accept_vlm"
    SET_CUSTOM_TEXT = "set_custom_text"
    DEFER = "defer"


class TriagePreset(str, Enum):
    ALL = "all"
    HIGH_RISK = "high_risk"
    MULTILINE_MISMATCH = "multiline_mismatch"
    PUNCTUATION_ONLY = "punctuation_only"
    LOW_CONFIDENCE = "low_confidence"
    BOOKMARKED = "bookmarked"


_PUNCTUATION_RE = re.compile(r"[\s,.;:!?，。；：！？、（）()《》〈〉「」『』“”\"'—…\-·]+")


@dataclass(frozen=True, slots=True)
class BatchReviewItem:
    """Lightweight review-queue projection used by batch operations."""

    item_key: str
    page_index: int  # 0-based physical page index
    pair_index: int
    primary_text: str | None = None
    secondary_text: str | None = None
    vlm_text: str | None = None
    current_draft: str | None = None
    risk_level: str = "medium"  # "low", "medium", "high"
    confidence: float = 0.85
    is_multiline_group: bool = False
    is_bookmarked: bool = False
    is_resolved: bool = False
    reason: str = "disagreement"

    @property
    def page_number(self) -> int:
        return self.page_index + 1

    def effective_text(self) -> str:
        if self.current_draft is not None:
            return self.current_draft
        return self.primary_text or self.secondary_text or ""

    def is_punctuation_only_diff(self) -> bool:
        if not self.primary_text or not self.secondary_text:
            return False
        if self.primary_text == self.secondary_text:
            return False
        left = _PUNCTUATION_RE.sub("", self.primary_text)
        right = _PUNCTUATION_RE.sub("", self.secondary_text)
        return bool(left) and left == right


@dataclass(frozen=True, slots=True)
class BatchFilterCriteria:
    """Composable filter criteria for large-book review queues."""

    preset: TriagePreset = TriagePreset.ALL
    page_start: int | None = None  # 1-based inclusive
    page_end: int | None = None  # 1-based inclusive
    search_query: str = ""
    min_confidence: float | None = None
    max_confidence: float | None = None
    unresolved_only: bool = False

    def matches(self, item: BatchReviewItem) -> bool:
        if self.unresolved_only and item.is_resolved:
            return False
        if self.page_start is not None and item.page_number < self.page_start:
            return False
        if self.page_end is not None and item.page_number > self.page_end:
            return False
        if self.min_confidence is not None and item.confidence < self.min_confidence:
            return False
        if self.max_confidence is not None and item.confidence > self.max_confidence:
            return False
        if self.preset == TriagePreset.HIGH_RISK and item.risk_level != "high":
            return False
        if self.preset == TriagePreset.MULTILINE_MISMATCH and not item.is_multiline_group:
            return False
        if self.preset == TriagePreset.PUNCTUATION_ONLY and not item.is_punctuation_only_diff():
            return False
        if self.preset == TriagePreset.LOW_CONFIDENCE and item.confidence >= 0.75:
            return False
        if self.preset == TriagePreset.BOOKMARKED and not item.is_bookmarked:
            return False
        q = self.search_query.strip().lower()
        if q:
            haystack = " ".join(
                part
                for part in (
                    item.primary_text or "",
                    item.secondary_text or "",
                    item.vlm_text or "",
                    item.current_draft or "",
                )
            ).lower()
            if q not in haystack:
                return False
        return True


def filter_review_items(
    items: Sequence[BatchReviewItem],
    criteria: BatchFilterCriteria,
) -> tuple[BatchReviewItem, ...]:
    """Filter items preserving their original book reading order."""

    return tuple(item for item in items if criteria.matches(item))


def preset_counts(items: Sequence[BatchReviewItem]) -> dict[TriagePreset, int]:
    """Compute item counts for every smart triage preset in a single pass."""

    counts = {preset: 0 for preset in TriagePreset}
    counts[TriagePreset.ALL] = len(items)
    for item in items:
        if item.risk_level == "high":
            counts[TriagePreset.HIGH_RISK] += 1
        if item.is_multiline_group:
            counts[TriagePreset.MULTILINE_MISMATCH] += 1
        if item.is_punctuation_only_diff():
            counts[TriagePreset.PUNCTUATION_ONLY] += 1
        if item.confidence < 0.75:
            counts[TriagePreset.LOW_CONFIDENCE] += 1
        if item.is_bookmarked:
            counts[TriagePreset.BOOKMARKED] += 1
    return counts


@dataclass(frozen=True, slots=True)
class BatchDecisionChange:
    """Single item mutation inside a batch transaction."""

    item_key: str
    page_number: int
    before_text: str | None
    after_text: str | None
    action: BatchActionKind
    skipped_reason: str | None = None

    @property
    def applied(self) -> bool:
        return self.skipped_reason is None


@dataclass(frozen=True, slots=True)
class BatchDecisionPlan:
    """Dry-run or committed batch transaction record."""

    action: BatchActionKind
    changes: tuple[BatchDecisionChange, ...]
    label: str = ""

    @property
    def applied_count(self) -> int:
        return sum(1 for c in self.changes if c.applied)

    @property
    def skipped_count(self) -> int:
        return sum(1 for c in self.changes if not c.applied)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "label": self.label,
            "applied_count": self.applied_count,
            "skipped_count": self.skipped_count,
            "changes": [
                {
                    "item_key": c.item_key,
                    "page_number": c.page_number,
                    "before_text": c.before_text,
                    "after_text": c.after_text,
                    "action": c.action.value,
                    "skipped_reason": c.skipped_reason,
                }
                for c in self.changes
            ],
        }


def build_batch_decision_plan(
    items: Sequence[BatchReviewItem],
    selected_keys: set[str],
    action: BatchActionKind,
    *,
    custom_text: str | None = None,
    label: str = "",
) -> BatchDecisionPlan:
    """Plan a batch decision across selected items without mutating anything."""

    changes: list[BatchDecisionChange] = []
    for item in items:
        if item.item_key not in selected_keys:
            continue
        before = item.current_draft
        if action == BatchActionKind.ACCEPT_PRIMARY:
            if not item.primary_text:
                changes.append(
                    BatchDecisionChange(
                        item.item_key,
                        item.page_number,
                        before,
                        before,
                        action,
                        skipped_reason="missing_primary_text",
                    )
                )
            else:
                changes.append(
                    BatchDecisionChange(
                        item.item_key, item.page_number, before, item.primary_text, action
                    )
                )
        elif action == BatchActionKind.ACCEPT_SECONDARY:
            if not item.secondary_text:
                changes.append(
                    BatchDecisionChange(
                        item.item_key,
                        item.page_number,
                        before,
                        before,
                        action,
                        skipped_reason="missing_secondary_text",
                    )
                )
            else:
                changes.append(
                    BatchDecisionChange(
                        item.item_key, item.page_number, before, item.secondary_text, action
                    )
                )
        elif action == BatchActionKind.ACCEPT_VLM:
            if not item.vlm_text:
                changes.append(
                    BatchDecisionChange(
                        item.item_key,
                        item.page_number,
                        before,
                        before,
                        action,
                        skipped_reason="missing_vlm_text",
                    )
                )
            else:
                changes.append(
                    BatchDecisionChange(
                        item.item_key, item.page_number, before, item.vlm_text, action
                    )
                )
        elif action == BatchActionKind.SET_CUSTOM_TEXT:
            changes.append(
                BatchDecisionChange(
                    item.item_key, item.page_number, before, custom_text or "", action
                )
            )
        elif action == BatchActionKind.DEFER:
            changes.append(
                BatchDecisionChange(item.item_key, item.page_number, before, before, action)
            )
    return BatchDecisionPlan(action=action, changes=tuple(changes), label=label)


@dataclass(frozen=True, slots=True)
class FindReplaceSpec:
    """Parameters for batch find-and-replace across review drafts."""

    pattern: str
    replacement: str
    use_regex: bool = False
    case_sensitive: bool = True
    whole_word: bool = False

    def compile(self) -> re.Pattern[str]:
        if not self.pattern:
            raise ValueError("Search pattern cannot be empty")
        raw = self.pattern if self.use_regex else re.escape(self.pattern)
        if self.whole_word:
            raw = rf"\b{raw}\b"
        flags = 0 if self.case_sensitive else re.IGNORECASE
        try:
            return re.compile(raw, flags)
        except re.error as exc:
            raise ValueError(f"Invalid search regex: {exc}") from exc


@dataclass(frozen=True, slots=True)
class FindReplaceMatch:
    """One item matched by a batch find-and-replace preview."""

    item_key: str
    page_number: int
    before_text: str
    after_text: str
    match_count: int


@dataclass(frozen=True, slots=True)
class FindReplacePreview:
    """Dry-run summary of a batch find-and-replace operation."""

    spec: FindReplaceSpec
    matches: tuple[FindReplaceMatch, ...]

    @property
    def matched_items(self) -> int:
        return len(self.matches)

    @property
    def total_replacements(self) -> int:
        return sum(m.match_count for m in self.matches)

    def to_decision_plan(
        self,
        *,
        include_keys: set[str] | None = None,
    ) -> BatchDecisionPlan:
        changes: list[BatchDecisionChange] = []
        for match in self.matches:
            if include_keys is not None and match.item_key not in include_keys:
                continue
            changes.append(
                BatchDecisionChange(
                    item_key=match.item_key,
                    page_number=match.page_number,
                    before_text=match.before_text,
                    after_text=match.after_text,
                    action=BatchActionKind.SET_CUSTOM_TEXT,
                )
            )
        return BatchDecisionPlan(
            action=BatchActionKind.SET_CUSTOM_TEXT,
            changes=tuple(changes),
            label=f"replace:{self.spec.pattern}->{self.spec.replacement}",
        )


def preview_find_replace(
    items: Sequence[BatchReviewItem],
    spec: FindReplaceSpec,
) -> FindReplacePreview:
    """Preview plain-text or regex replacements without mutating any drafts."""

    compiled = spec.compile()
    matches: list[FindReplaceMatch] = []
    for item in items:
        source = item.effective_text()
        if not source:
            continue
        if spec.use_regex:
            try:
                after, count = compiled.subn(spec.replacement, source)
            except re.error as exc:
                raise ValueError(f"invalid regex replacement '{spec.replacement}': {exc}") from exc
        else:
            after, count = compiled.subn(lambda _m: spec.replacement, source)
        if count > 0 and after != source:
            matches.append(
                FindReplaceMatch(
                    item_key=item.item_key,
                    page_number=item.page_number,
                    before_text=source,
                    after_text=after,
                    match_count=count,
                )
            )
    return FindReplacePreview(spec=spec, matches=tuple(matches))


class BatchUndoStack:
    """Bounded multi-step undo/redo history for batch review mutations."""

    def __init__(self, *, max_depth: int = 50) -> None:
        if max_depth < 1:
            raise ValueError("max_depth must be positive")
        self._max_depth = max_depth
        self._undo: list[BatchDecisionPlan] = []
        self._redo: list[BatchDecisionPlan] = []

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    @property
    def undo_depth(self) -> int:
        return len(self._undo)

    @property
    def redo_depth(self) -> int:
        return len(self._redo)

    def push(self, plan: BatchDecisionPlan) -> None:
        if plan.applied_count == 0:
            return
        self._undo.append(plan)
        if len(self._undo) > self._max_depth:
            del self._undo[0]
        self._redo.clear()

    def pop_undo(self) -> BatchDecisionPlan | None:
        if not self._undo:
            return None
        plan = self._undo.pop()
        self._redo.append(plan)
        return plan

    def pop_redo(self) -> BatchDecisionPlan | None:
        if not self._redo:
            return None
        plan = self._redo.pop()
        self._undo.append(plan)
        return plan


@dataclass(frozen=True, slots=True)
class PageHeatmapBucket:
    """Aggregated review status for one physical page in the book minimap."""

    page_number: int
    total_items: int
    resolved_items: int
    high_risk_items: int
    bookmarked_items: int

    @property
    def status(self) -> str:
        if self.total_items == 0 or self.resolved_items >= self.total_items:
            return "done"
        if self.high_risk_items > 0:
            return "high_risk"
        if self.resolved_items > 0:
            return "in_progress"
        return "pending"


@dataclass(frozen=True, slots=True)
class BookReviewProgress:
    """Book-level progress, heatmap, and ETA telemetry for 300–600 page runs."""

    total_pages: int
    total_items: int
    resolved_items: int
    high_risk_remaining: int
    bookmarked_count: int
    pages: tuple[PageHeatmapBucket, ...] = field(default_factory=tuple)
    items_per_minute: float | None = None
    estimated_remaining_minutes: float | None = None

    @property
    def completion_ratio(self) -> float:
        if self.total_items == 0:
            return 1.0
        return self.resolved_items / self.total_items

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_pages": self.total_pages,
            "total_items": self.total_items,
            "resolved_items": self.resolved_items,
            "high_risk_remaining": self.high_risk_remaining,
            "bookmarked_count": self.bookmarked_count,
            "completion_ratio": round(self.completion_ratio, 4),
            "items_per_minute": self.items_per_minute,
            "estimated_remaining_minutes": self.estimated_remaining_minutes,
            "pages": [
                {
                    "page_number": p.page_number,
                    "total_items": p.total_items,
                    "resolved_items": p.resolved_items,
                    "high_risk_items": p.high_risk_items,
                    "bookmarked_items": p.bookmarked_items,
                    "status": p.status,
                }
                for p in self.pages
            ],
        }


def summarize_book_progress(
    items: Sequence[BatchReviewItem],
    *,
    total_pages: int | None = None,
    session_resolved_count: int = 0,
    session_elapsed_seconds: float = 0.0,
) -> BookReviewProgress:
    """Compute page-level heatmap buckets and velocity/ETA metrics."""

    by_page: dict[int, list[BatchReviewItem]] = {}
    for item in items:
        by_page.setdefault(item.page_number, []).append(item)

    max_page = max(by_page.keys(), default=0)
    page_count = max(total_pages or 0, max_page)
    buckets: list[PageHeatmapBucket] = []
    for page_num in range(1, page_count + 1):
        page_items = by_page.get(page_num, [])
        buckets.append(
            PageHeatmapBucket(
                page_number=page_num,
                total_items=len(page_items),
                resolved_items=sum(1 for it in page_items if it.is_resolved),
                high_risk_items=sum(
                    1 for it in page_items if not it.is_resolved and it.risk_level == "high"
                ),
                bookmarked_items=sum(1 for it in page_items if it.is_bookmarked),
            )
        )

    total_items = len(items)
    resolved_items = sum(1 for it in items if it.is_resolved)
    remaining = max(0, total_items - resolved_items)
    high_risk_remaining = sum(1 for it in items if not it.is_resolved and it.risk_level == "high")
    bookmarked = sum(1 for it in items if it.is_bookmarked)

    items_per_minute: float | None = None
    eta_minutes: float | None = None
    if session_resolved_count > 0 and session_elapsed_seconds >= 5.0:
        rate = session_resolved_count / (session_elapsed_seconds / 60.0)
        items_per_minute = round(rate, 2)
        eta_minutes = round(remaining / rate, 1) if rate > 0 else None

    return BookReviewProgress(
        total_pages=page_count,
        total_items=total_items,
        resolved_items=resolved_items,
        high_risk_remaining=high_risk_remaining,
        bookmarked_count=bookmarked,
        pages=tuple(buckets),
        items_per_minute=items_per_minute,
        estimated_remaining_minutes=eta_minutes,
    )

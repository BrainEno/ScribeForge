"""Stateful proofreading workbench orchestration with atomic rollback history (issues #320, #330).

Bridges ``domain/proofread_batch.py`` and ``domain/cjk_proofread_rules.py`` with
ScribeForge project stores or portable ``.sfbundle`` archives:
- Loads a ``VerifiedBook`` from either a SQLite project store or a ``.sfbundle``.
- Runs full-book character/scanno + CJK typography audits.
- Previews Dry-Run ReplaceAll plans and chapter heading normalizations.
- Applies selective replacements atomically (with optional optimistic-lock
  ``expected_digest`` guard) and persists ``RollbackRecord`` entries into a
  dedicated per-target sidecar history file using unique temp files + ``fsync``
  + ``os.replace``.
- Protects the original bundle if the rollback history file is corrupted or if
  persisting history fails mid-write.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scribeforge.delivery.sfbundle import (
    BundleMetadata,
    export_sfbundle,
    restore_sfbundle,
)
from scribeforge.domain.content import VerifiedBook
from scribeforge.domain.paragraphs import LineRole
from scribeforge.domain.proofread_batch import (
    AppliedReplacementBatch,
    BookCharacterReport,
    DryRunReplacePlan,
    RollbackRecord,
    apply_replace_plan,
    build_book_character_report,
    build_dry_run_replace_plan,
    build_heading_normalization_plan,
    compute_book_text_digest,
    rollback_replace_batch,
)
from scribeforge.pipeline.assembly import assemble_verified_content
from scribeforge.storage.sqlite import SQLiteStore

HISTORY_FILENAME = "proofread_rollback_history.json"


class HistoryCorruptionError(ValueError):
    """Raised when a persisted rollback history sidecar is corrupted or unreadable."""


@dataclass(frozen=True, slots=True)
class ProofreadHistoryEntry:
    """One persisted rollback entry with timestamp."""

    applied_at: str
    reverted: bool
    reverted_at: str | None
    record: RollbackRecord

    def to_dict(self) -> dict[str, Any]:
        return {
            "applied_at": self.applied_at,
            "reverted": self.reverted,
            "reverted_at": self.reverted_at,
            "record": self.record.to_dict(),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ProofreadHistoryEntry:
        if not isinstance(raw, dict) or not isinstance(raw.get("record"), dict):
            raise HistoryCorruptionError("invalid rollback history entry structure")
        try:
            record = RollbackRecord.from_dict(raw["record"])
        except (KeyError, ValueError, TypeError) as exc:
            raise HistoryCorruptionError(f"invalid rollback record in history: {exc}") from exc
        return cls(
            applied_at=str(raw.get("applied_at") or ""),
            reverted=bool(raw.get("reverted", False)),
            reverted_at=str(raw["reverted_at"]) if raw.get("reverted_at") else None,
            record=record,
        )


def load_book_from_store(
    store_dir: Path, *, project_id: int | None = None
) -> tuple[VerifiedBook, int]:
    """Assemble the latest ``VerifiedBook`` from a ScribeForge SQLite store directory."""
    db_path = store_dir / "project.sqlite3" if store_dir.is_dir() else store_dir
    if not db_path.is_file():
        raise FileNotFoundError(f"ScribeForge project database not found: {db_path}")
    store = SQLiteStore(db_path)
    projects = store.list_projects()
    if not projects:
        raise ValueError(f"No projects found in store: {db_path}")
    target_id = project_id if project_id is not None else projects[0].id
    book = assemble_verified_content(store, target_id)
    return book, target_id


def _history_path_for(target_path: Path) -> Path:
    resolved = target_path.resolve()
    if resolved.is_dir():
        return resolved / HISTORY_FILENAME
    return resolved.with_name(f"{resolved.name}.{HISTORY_FILENAME}")


def load_rollback_history(target_path: Path) -> list[ProofreadHistoryEntry]:
    """Load persisted proofreading rollback entries for a bundle or store directory.

    Raises ``HistoryCorruptionError`` if the history file exists but contains
    malformed JSON or invalid records, without modifying the book archive.
    """
    hist_path = _history_path_for(target_path)
    if not hist_path.is_file():
        return []
    try:
        raw = json.loads(hist_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HistoryCorruptionError(
            f"corrupted rollback history file {hist_path.name}: {exc}"
        ) from exc
    if not isinstance(raw, list):
        raise HistoryCorruptionError(
            f"corrupted rollback history file {hist_path.name}: expected JSON list"
        )
    return [ProofreadHistoryEntry.from_dict(item) for item in raw]


def save_rollback_history(target_path: Path, entries: list[ProofreadHistoryEntry]) -> Path:
    """Atomically persist proofreading rollback history using a unique temp file + fsync."""
    hist_path = _history_path_for(target_path)
    hist_path.parent.mkdir(parents=True, exist_ok=True)
    payload = (
        json.dumps([e.to_dict() for e in entries], ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    tmp_fd, tmp_name = tempfile.mkstemp(
        dir=str(hist_path.parent),
        prefix=f".{hist_path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, hist_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return hist_path


def _atomic_restore_bytes(target: Path, original_bytes: bytes) -> None:
    tmp_fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.recover.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as fh:
            fh.write(original_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _commit_bundle_and_history(
    *,
    target: Path,
    updated_book: VerifiedBook,
    metadata: BundleMetadata,
    colophon: dict[str, Any] | None,
    updated_history: list[ProofreadHistoryEntry],
) -> None:
    """Write updated bundle and rollback history atomically; restore bundle if history save fails."""
    resolved_target = target.resolve()
    original_bytes: bytes | None = (
        resolved_target.read_bytes() if resolved_target.is_file() else None
    )
    export_sfbundle(
        updated_book,
        resolved_target,
        metadata=metadata,
        colophon=colophon,
    )
    try:
        save_rollback_history(resolved_target, updated_history)
    except BaseException:
        if original_bytes is not None:
            _atomic_restore_bytes(resolved_target, original_bytes)
        else:
            resolved_target.unlink(missing_ok=True)
        raise


def scan_bundle_or_store(
    *,
    bundle_path: Path | None = None,
    store_dir: Path | None = None,
    project_id: int | None = None,
    top_limit: int = 50,
    rare_max_count: int = 1,
) -> BookCharacterReport:
    """Scan a ``.sfbundle`` or SQLite project store for character frequency & CJK scannos."""
    if bundle_path is not None:
        restored = restore_sfbundle(bundle_path)
        book = restored.book
    elif store_dir is not None:
        book, _ = load_book_from_store(store_dir, project_id=project_id)
    else:
        raise ValueError("either bundle_path or store_dir must be provided")
    return build_book_character_report(
        book,
        top_limit=top_limit,
        rare_max_count=rare_max_count,
    )


def preview_replace_on_bundle_or_store(
    pattern: str,
    replacement: str,
    *,
    bundle_path: Path | None = None,
    store_dir: Path | None = None,
    project_id: int | None = None,
    is_regex: bool = False,
    case_sensitive: bool = True,
    scopes: Iterable[LineRole | str] | None = None,
    max_matches: int = 5000,
) -> DryRunReplacePlan:
    """Run a non-destructive Dry-Run ReplaceAll preview on a bundle or store."""
    if bundle_path is not None:
        book = restore_sfbundle(bundle_path).book
    elif store_dir is not None:
        book, _ = load_book_from_store(store_dir, project_id=project_id)
    else:
        raise ValueError("either bundle_path or store_dir must be provided")
    return build_dry_run_replace_plan(
        book,
        pattern,
        replacement,
        is_regex=is_regex,
        case_sensitive=case_sensitive,
        scopes=scopes,
        max_matches=max_matches,
    )


def apply_replace_on_bundle(
    bundle_path: Path,
    pattern: str,
    replacement: str,
    *,
    is_regex: bool = False,
    case_sensitive: bool = True,
    scopes: Iterable[LineRole | str] | None = None,
    selected_match_ids: Collection[str] | None = None,
    excluded_match_ids: Collection[str] | None = None,
    output_bundle_path: Path | None = None,
    expected_digest: str | None = None,
) -> AppliedReplacementBatch:
    """Selectively apply a Dry-Run ReplaceAll plan to a ``.sfbundle`` and persist rollback history."""
    target = (output_bundle_path or bundle_path).resolve()
    # Validate existing history BEFORE mutating the bundle so corrupted history never damages the book.
    history = load_rollback_history(target)

    restored = restore_sfbundle(bundle_path)
    if expected_digest is not None:
        actual_digest = compute_book_text_digest(restored.book)
        if actual_digest != expected_digest:
            raise ValueError(
                f"book content digest mismatch: expected {expected_digest[:12]}, "
                f"got {actual_digest[:12]} (book was modified after preview)"
            )

    plan = build_dry_run_replace_plan(
        restored.book,
        pattern,
        replacement,
        is_regex=is_regex,
        case_sensitive=case_sensitive,
        scopes=scopes,
    )
    batch = apply_replace_plan(
        restored.book,
        plan,
        selected_match_ids=selected_match_ids,
        excluded_match_ids=excluded_match_ids,
    )
    updated_history = list(history)
    updated_history.append(
        ProofreadHistoryEntry(
            applied_at=datetime.now(timezone.utc).isoformat(),
            reverted=False,
            reverted_at=None,
            record=batch.rollback,
        )
    )
    _commit_bundle_and_history(
        target=target,
        updated_book=batch.updated_book,
        metadata=restored.metadata,
        colophon=restored.colophon,
        updated_history=updated_history,
    )
    return batch


def normalize_headings_on_bundle(
    bundle_path: Path,
    *,
    apply_changes: bool = False,
    selected_match_ids: Collection[str] | None = None,
    excluded_match_ids: Collection[str] | None = None,
    output_bundle_path: Path | None = None,
) -> tuple[DryRunReplacePlan, AppliedReplacementBatch | None]:
    """Preview or apply CJK chapter heading whitespace normalization on a ``.sfbundle``."""
    restored = restore_sfbundle(bundle_path)
    plan = build_heading_normalization_plan(restored.book)
    if not apply_changes or plan.match_count == 0:
        return plan, None

    target = (output_bundle_path or bundle_path).resolve()
    history = load_rollback_history(target)
    batch = apply_replace_plan(
        restored.book,
        plan,
        selected_match_ids=selected_match_ids,
        excluded_match_ids=excluded_match_ids,
    )
    updated_history = list(history)
    updated_history.append(
        ProofreadHistoryEntry(
            applied_at=datetime.now(timezone.utc).isoformat(),
            reverted=False,
            reverted_at=None,
            record=batch.rollback,
        )
    )
    _commit_bundle_and_history(
        target=target,
        updated_book=batch.updated_book,
        metadata=restored.metadata,
        colophon=restored.colophon,
        updated_history=updated_history,
    )
    return plan, batch


def rollback_bundle_batch(bundle_path: Path, batch_id: str) -> RollbackRecord:
    """Atomically revert a recorded replacement batch on a ``.sfbundle``."""
    history = load_rollback_history(bundle_path)
    restored = restore_sfbundle(bundle_path)
    target_idx: int | None = None
    for idx in range(len(history) - 1, -1, -1):
        if history[idx].record.batch_id == batch_id:
            target_idx = idx
            break
    if target_idx is None:
        raise KeyError(f"rollback batch ID not found: {batch_id}")
    entry = history[target_idx]
    if entry.reverted:
        raise ValueError(f"batch {batch_id} has already been reverted")

    reverted_book = rollback_replace_batch(restored.book, entry.record)
    updated_history = list(history)
    updated_history[target_idx] = ProofreadHistoryEntry(
        applied_at=entry.applied_at,
        reverted=True,
        reverted_at=datetime.now(timezone.utc).isoformat(),
        record=entry.record,
    )
    _commit_bundle_and_history(
        target=bundle_path,
        updated_book=reverted_book,
        metadata=restored.metadata,
        colophon=restored.colophon,
        updated_history=updated_history,
    )
    return entry.record


def export_store_to_sfbundle(
    store_dir: Path,
    output_path: Path,
    *,
    project_id: int | None = None,
    author: str = "",
    language: str = "zh-CN",
    subtitle: str = "",
    publisher: str = "",
    isbn: str = "",
    colophon: dict[str, Any] | None = None,
) -> tuple[VerifiedBook, Path]:
    """Convenience helper exporting a SQLite project store directly to ``.sfbundle``."""
    book, _ = load_book_from_store(store_dir, project_id=project_id)
    meta = BundleMetadata(
        title=book.title,
        author=author,
        language=language,
        subtitle=subtitle,
        publisher=publisher,
        isbn=isbn,
    )
    report = export_sfbundle(book, output_path, metadata=meta, colophon=colophon)
    return book, report.output_path

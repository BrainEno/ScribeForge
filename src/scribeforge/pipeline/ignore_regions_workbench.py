"""Workbench orchestration for Visual Ignore Regions across SQLite stores & .sfbundle (#321).

Bridges ``domain/ignore_regions.py``, ``storage/sqlite/ignore_regions.py``, and
``adapters/image_masking.py`` for both SQLite project stores and portable
``.sfbundle`` archives:
- Stores regions in SQLite ``project_ignore_regions`` for project stores, or in
  an isolated atomic sidecar ``<bundle.name>.ignore_regions.json`` for bundles.
- Runs non-destructive Dry-Run impact previews and auto-discovery recommendations.
- Applies active ignore regions to ``.sfbundle`` archives atomically while
  writing an auditable ``<bundle.name>.ignore_regions_audit.json`` trail.
- Renders Pre-OCR paper-tone masked images and color-coded visual overlays.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scribeforge.adapters.image_masking import mask_page_file
from scribeforge.delivery.sfbundle import export_sfbundle, restore_sfbundle
from scribeforge.domain.content import VerifiedBook
from scribeforge.domain.ignore_regions import (
    BookFilterResult,
    CandidateIgnoreRegion,
    IgnoreRegion,
    discover_candidate_ignore_regions,
    filter_verified_book_by_ignore_regions,
    get_ignore_region_preset,
    merge_ignore_regions,
)
from scribeforge.pipeline.proofread_workbench import load_book_from_store
from scribeforge.storage.sqlite import SQLiteStore

BUNDLE_REGIONS_SUFFIX = "ignore_regions.json"
BUNDLE_AUDIT_SUFFIX = "ignore_regions_audit.json"


def bundle_regions_sidecar_path(bundle_path: Path) -> Path:
    """Return the isolated sidecar JSON path storing ignore regions for ``bundle_path``."""
    resolved = bundle_path.resolve()
    return resolved.with_name(f"{resolved.name}.{BUNDLE_REGIONS_SUFFIX}")


def bundle_audit_sidecar_path(bundle_path: Path) -> Path:
    """Return the isolated sidecar JSON path storing exclusion audit logs for ``bundle_path``."""
    resolved = bundle_path.resolve()
    return resolved.with_name(f"{resolved.name}.{BUNDLE_AUDIT_SUFFIX}")


def _atomic_write_json(target: Path, payload: Any) -> Path:
    resolved = target.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=f".{resolved.name}.",
        suffix=".tmp",
        dir=str(resolved.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp_path, resolved)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
        return resolved
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _open_store(store_dir: Path, project_id: int | None = None) -> tuple[SQLiteStore, int]:
    db_path = store_dir / "project.sqlite3" if store_dir.is_dir() else store_dir
    if not db_path.is_file():
        raise FileNotFoundError(f"ScribeForge project database not found: {db_path}")
    store = SQLiteStore(db_path)
    store.initialize()
    projects = store.list_projects()
    if not projects:
        raise ValueError(f"No projects found in store: {db_path}")
    target_id = project_id if project_id is not None else projects[0].id
    return store, target_id


def _load_bundle_regions(bundle_path: Path) -> tuple[IgnoreRegion, ...]:
    sidecar = bundle_regions_sidecar_path(bundle_path)
    if not sidecar.is_file():
        return ()
    raw = json.loads(sidecar.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise TypeError(f"invalid ignore regions sidecar (expected JSON list): {sidecar}")
    return tuple(IgnoreRegion.from_dict(item) for item in raw)


def _save_bundle_regions(bundle_path: Path, regions: Sequence[IgnoreRegion]) -> Path:
    sidecar = bundle_regions_sidecar_path(bundle_path)
    return _atomic_write_json(sidecar, [r.to_dict() for r in regions])


def load_regions(
    *,
    store_dir: Path | None = None,
    bundle_path: Path | None = None,
    project_id: int | None = None,
    enabled_only: bool = False,
) -> tuple[IgnoreRegion, ...]:
    """Load persisted ignore regions from either a SQLite store or ``.sfbundle``."""
    if store_dir is not None and bundle_path is not None:
        raise ValueError("specify either store_dir or bundle_path, not both")
    if store_dir is not None:
        store, pid = _open_store(store_dir, project_id)
        return store.list_ignore_regions(pid, enabled_only=enabled_only)
    if bundle_path is not None:
        regions = _load_bundle_regions(bundle_path)
        return tuple(r for r in regions if r.enabled) if enabled_only else regions
    raise ValueError("either store_dir or bundle_path is required")


def sync_regions(
    regions: Sequence[IgnoreRegion],
    *,
    store_dir: Path | None = None,
    bundle_path: Path | None = None,
    project_id: int | None = None,
) -> tuple[IgnoreRegion, ...]:
    """Atomically replace all persisted ignore regions for a store or bundle."""
    if store_dir is not None and bundle_path is not None:
        raise ValueError("specify either store_dir or bundle_path, not both")
    seen_ids: set[str] = set()
    normalized_list: list[IgnoreRegion] = []
    for region in regions:
        if not isinstance(region, IgnoreRegion):
            raise TypeError(f"expected IgnoreRegion, got {type(region).__name__}")
        if region.region_id in seen_ids:
            raise ValueError(f"duplicate region_id in ignore regions: {region.region_id!r}")
        seen_ids.add(region.region_id)
        normalized_list.append(region)
    normalized = tuple(normalized_list)
    if store_dir is not None:
        store, pid = _open_store(store_dir, project_id)
        store.replace_project_ignore_regions(pid, normalized)
        return store.list_ignore_regions(pid)
    if bundle_path is not None:
        _save_bundle_regions(bundle_path, normalized)
        return normalized
    raise ValueError("either store_dir or bundle_path is required")


def add_or_update_region(
    region: IgnoreRegion,
    *,
    store_dir: Path | None = None,
    bundle_path: Path | None = None,
    project_id: int | None = None,
) -> IgnoreRegion:
    """Persist a new or updated ignore region to a store or bundle sidecar."""
    if store_dir is not None:
        store, pid = _open_store(store_dir, project_id)
        return store.upsert_ignore_region(pid, region)
    if bundle_path is not None:
        existing = _load_bundle_regions(bundle_path)
        merged = merge_ignore_regions(existing, (region,))
        _save_bundle_regions(bundle_path, merged)
        return region
    raise ValueError("either store_dir or bundle_path is required")


def remove_region(
    region_id: str,
    *,
    store_dir: Path | None = None,
    bundle_path: Path | None = None,
    project_id: int | None = None,
) -> bool:
    """Delete an ignore region by ID from a store or bundle sidecar."""
    if store_dir is not None:
        store, pid = _open_store(store_dir, project_id)
        return store.delete_ignore_region(pid, region_id)
    if bundle_path is not None:
        existing = _load_bundle_regions(bundle_path)
        remaining = [r for r in existing if r.region_id != region_id]
        if len(remaining) == len(existing):
            return False
        _save_bundle_regions(bundle_path, remaining)
        return True
    raise ValueError("either store_dir or bundle_path is required")


def toggle_region(
    region_id: str,
    *,
    enabled: bool,
    store_dir: Path | None = None,
    bundle_path: Path | None = None,
    project_id: int | None = None,
) -> IgnoreRegion:
    """Enable or disable a stored ignore region without losing its coordinates."""
    if store_dir is not None:
        store, pid = _open_store(store_dir, project_id)
        return store.set_ignore_region_enabled(pid, region_id, enabled=enabled)
    if bundle_path is not None:
        existing = _load_bundle_regions(bundle_path)
        updated_list: list[IgnoreRegion] = []
        found: IgnoreRegion | None = None
        for r in existing:
            if r.region_id == region_id:
                found = IgnoreRegion(
                    region_id=r.region_id,
                    name=r.name,
                    rect=r.rect,
                    scope=r.scope,
                    category=r.category,
                    enabled=enabled,
                    match_strategy=r.match_strategy,
                    min_coverage=r.min_coverage,
                    margin_tolerance=r.margin_tolerance,
                    fill_mode=r.fill_mode,
                    notes=r.notes,
                )
                updated_list.append(found)
            else:
                updated_list.append(r)
        if found is None:
            raise KeyError(f"ignore region not found: {region_id!r}")
        _save_bundle_regions(bundle_path, updated_list)
        return found
    raise ValueError("either store_dir or bundle_path is required")


def apply_preset(
    preset_id: str,
    *,
    store_dir: Path | None = None,
    bundle_path: Path | None = None,
    project_id: int | None = None,
) -> tuple[IgnoreRegion, ...]:
    """Merge a built-in scan mask preset into a store or bundle sidecar."""
    preset = get_ignore_region_preset(preset_id)
    if store_dir is not None:
        store, pid = _open_store(store_dir, project_id)
        for region in preset.regions:
            store.upsert_ignore_region(pid, region)
        return store.list_ignore_regions(pid)
    if bundle_path is not None:
        existing = _load_bundle_regions(bundle_path)
        merged = merge_ignore_regions(existing, preset.regions)
        _save_bundle_regions(bundle_path, merged)
        return merged
    raise ValueError("either store_dir or bundle_path is required")


def _load_target_book(
    *,
    store_dir: Path | None = None,
    bundle_path: Path | None = None,
    project_id: int | None = None,
) -> VerifiedBook:
    if bundle_path is not None:
        return restore_sfbundle(bundle_path, verify_checksums=True).book
    if store_dir is not None:
        book, _ = load_book_from_store(store_dir, project_id=project_id)
        return book
    raise ValueError("either store_dir or bundle_path is required")


def suggest_regions(
    *,
    store_dir: Path | None = None,
    bundle_path: Path | None = None,
    project_id: int | None = None,
    auto_save: bool = False,
) -> tuple[CandidateIgnoreRegion, ...]:
    """Analyze a book and propose recurring header/footer/parity ignore regions."""
    book = _load_target_book(
        store_dir=store_dir,
        bundle_path=bundle_path,
        project_id=project_id,
    )
    candidates = discover_candidate_ignore_regions(book.pages)
    if auto_save and candidates:
        for cand in candidates:
            add_or_update_region(
                cand.region,
                store_dir=store_dir,
                bundle_path=bundle_path,
                project_id=project_id,
            )
    return candidates


def preview_ignore_regions_impact(
    *,
    store_dir: Path | None = None,
    bundle_path: Path | None = None,
    project_id: int | None = None,
    override_regions: Sequence[IgnoreRegion] | None = None,
) -> BookFilterResult:
    """Dry-run active ignore regions against the book and return an impact report."""
    book = _load_target_book(
        store_dir=store_dir,
        bundle_path=bundle_path,
        project_id=project_id,
    )
    regions = (
        tuple(override_regions)
        if override_regions is not None
        else load_regions(
            store_dir=store_dir,
            bundle_path=bundle_path,
            project_id=project_id,
            enabled_only=False,
        )
    )
    return filter_verified_book_by_ignore_regions(book, regions)


def apply_ignore_regions_to_bundle(
    bundle_path: Path,
    *,
    output_bundle_path: Path | None = None,
    allow_high_severity_warnings: bool = False,
) -> dict[str, Any]:
    """Filter a ``.sfbundle`` using its enabled ignore regions and save an audit trail.

    Refuses to overwrite if high-severity safety warnings (such as emptying a
    page or masking >35% of body prose) are triggered unless
    ``allow_high_severity_warnings=True``.
    """
    restored = restore_sfbundle(bundle_path, verify_checksums=True)
    regions = _load_bundle_regions(bundle_path)
    result = filter_verified_book_by_ignore_regions(restored.book, regions)
    if result.has_high_severity_warnings and not allow_high_severity_warnings:
        summary = "; ".join(w.message_en for w in result.warnings if w.severity == "high")
        raise ValueError(
            f"aborted applying ignore regions due to high-severity safety warnings: {summary}"
        )

    dest = output_bundle_path.resolve() if output_bundle_path is not None else bundle_path.resolve()
    export_report = export_sfbundle(
        result.filtered_book,
        dest,
        metadata=restored.metadata,
        colophon=restored.colophon,
    )
    audit_payload = {
        "applied_at": datetime.now(timezone.utc).isoformat(),
        "source_bundle": str(bundle_path.resolve()),
        "output_bundle": str(dest),
        "applied_regions": [r.to_dict() for r in regions if r.enabled],
        "impact": result.to_report_dict(max_samples=500),
    }
    audit_path = _atomic_write_json(bundle_audit_sidecar_path(dest), audit_payload)
    return {
        "status": "applied",
        "output_bundle": str(dest),
        "archive_sha256": export_report.archive_sha256,
        "audit_path": str(audit_path),
        "total_excluded_lines": result.total_excluded_lines,
        "total_kept_lines": result.total_kept_lines,
        "warnings": [w.to_dict() for w in result.warnings],
    }


def render_page_mask_preview(
    image_path: Path,
    output_path: Path,
    *,
    page_index: int = 0,
    total_pages: int | None = None,
    store_dir: Path | None = None,
    bundle_path: Path | None = None,
    project_id: int | None = None,
    overlay_output_path: Path | None = None,
) -> dict[str, Any]:
    """Render a paper-tone masked image (and optional hatched visual overlay) for one page."""
    regions = load_regions(
        store_dir=store_dir,
        bundle_path=bundle_path,
        project_id=project_id,
        enabled_only=False,
    )
    return mask_page_file(
        image_path,
        output_path,
        regions,
        page_index=page_index,
        total_pages=total_pages,
        overlay_output_path=overlay_output_path,
    )

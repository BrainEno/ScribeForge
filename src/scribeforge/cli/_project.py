"""Project source management, integrity auditing, rehashing, and backup CLI handlers."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import TextIO

from scribeforge.domain.page_asset import PageAssetError
from scribeforge.project_audit import audit_project_store
from scribeforge.project_backup import (
    ProjectBackupError,
    create_project_backup,
    restore_project_backup,
    verify_project_backup,
)
from scribeforge.storage.sqlite import SQLiteStore

from ._common import (
    EXIT_FATAL,
    EXIT_OK,
    EXIT_PARTIAL,
    StoreLayout,
    _file_sha256,
    _open_store,
)


def _relink_source(args: argparse.Namespace, out: TextIO) -> int:
    """Relink a moved source only when its bytes match the project's recorded identity."""
    source_path: Path = args.source.resolve()
    if not source_path.is_file():
        print(f"error: source file not found: {source_path}", file=sys.stderr)
        return EXIT_FATAL

    try:
        store = _open_store(args.store)
        if store is None:
            print(
                f"error: no store found at {StoreLayout(args.store).db_path}",
                file=sys.stderr,
            )
            return EXIT_FATAL

        projects = store.list_projects()
        if len(projects) != 1:
            detail = (
                "no project found"
                if not projects
                else "store contains multiple projects; select a dedicated project store"
            )
            print(f"error: cannot relink source: {detail}", file=sys.stderr)
            return EXIT_FATAL

        project = projects[0]
        source_sha256 = _file_sha256(source_path)
        if source_sha256 != project.source_sha256:
            print(
                "error: cannot relink source because the selected file's SHA-256 "
                "does not match the project's recorded source. The project path and "
                "existing processing evidence were not modified; use a new project "
                "store for changed source content.",
                file=sys.stderr,
            )
            return EXIT_FATAL

        store.relink_project_source(
            project.id,
            str(source_path),
            expected_sha256=source_sha256,
        )
    except Exception as exc:  # noqa: BLE001 - report storage and I/O errors as a fatal CLI result
        print(f"error: could not relink source: {exc}", file=sys.stderr)
        return EXIT_FATAL

    print(
        f"relinked source path for project {project.id}: {project.source_uri} -> {source_path}; "
        "SHA-256 unchanged and existing processing evidence preserved",
        file=out,
    )
    return EXIT_OK


def _audit_project(args: argparse.Namespace, out: TextIO) -> int:
    report = audit_project_store(args.store)
    payload = report.to_dict()
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True), file=out)
    else:
        state = "healthy" if report.healthy else "findings detected"
        print(f"Project audit: {state}", file=out)
        print(
            f"projects={report.project_count} pages={report.page_count} "
            f"sqlite={report.sqlite_integrity} foreign_key_violations="
            f"{report.foreign_key_violations}",
            file=out,
        )
        if not report.findings:
            print("No issues found.", file=out)
        for finding in report.findings:
            location = f" ({finding.path})" if finding.path else ""
            print(
                f"[{finding.severity}] {finding.code}: {finding.message}{location}",
                file=out,
            )

    if any(finding.severity == "fatal" for finding in report.findings):
        return EXIT_FATAL
    return EXIT_PARTIAL if report.findings else EXIT_OK


def _rehash_pages(args: argparse.Namespace, out: TextIO) -> int:
    """Record page asset digests for pages imported before schema v11."""

    store = SQLiteStore(StoreLayout(args.store).db_path)
    try:
        store.initialize()
    except (OSError, sqlite3.Error) as exc:
        print(f"error: could not open store at {args.store}: {exc}", file=sys.stderr)
        return EXIT_FATAL
    try:
        rehashed, missing = store.rehash_missing_page_assets()
    except (OSError, sqlite3.Error, PageAssetError) as exc:
        print(f"error: could not rehash page evidence: {exc}", file=sys.stderr)
        return EXIT_FATAL
    payload = {
        "store": str(args.store),
        "rehashed": rehashed,
        "missing": missing,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True), file=out)
    else:
        print(
            f"rehash-pages: {rehashed} page digest(es) recorded, "
            f"{missing} page raster(s) missing from disk",
            file=out,
        )
    return EXIT_FATAL if missing else EXIT_OK


def _backup_project(args: argparse.Namespace, out: TextIO) -> int:
    try:
        report = create_project_backup(args.store, args.out, overwrite=args.overwrite)
    except (ProjectBackupError, FileExistsError, OSError) as exc:
        print(f"error: could not create project backup: {exc}", file=sys.stderr)
        return EXIT_FATAL
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True), file=out)
    else:
        print(
            f"created verified backup {report['archive']} "
            f"({report['file_count']} files, {report['total_bytes']} bytes)",
            file=out,
        )
    return EXIT_OK


def _verify_project_backup(args: argparse.Namespace, out: TextIO) -> int:
    try:
        report = verify_project_backup(args.backup)
    except (ProjectBackupError, OSError) as exc:
        print(f"error: backup verification failed: {exc}", file=sys.stderr)
        return EXIT_FATAL
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True), file=out)
    else:
        print(
            f"verified backup {report['archive']}: {report['file_count']} files, "
            f"{report['total_bytes']} bytes; SQLite {report['sqlite_integrity']}",
            file=out,
        )
        for warning in report.get("audit_warnings", []):
            if isinstance(warning, dict):
                print(f"[warning] {warning.get('code')}: {warning.get('message')}", file=out)
    return EXIT_OK


def _restore_project_backup(args: argparse.Namespace, out: TextIO) -> int:
    try:
        report = restore_project_backup(args.backup, args.to)
    except (ProjectBackupError, FileExistsError, OSError) as exc:
        print(f"error: could not restore project backup: {exc}", file=sys.stderr)
        return EXIT_FATAL
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True), file=out)
    else:
        print(
            f"restored verified backup to {report['store']} "
            f"({report['project_count']} projects, {report['page_count']} pages)",
            file=out,
        )
        for warning in report.get("audit_warnings", []):
            if isinstance(warning, dict):
                print(f"[warning] {warning.get('code')}: {warning.get('message')}", file=out)
    return EXIT_OK if report["healthy"] else EXIT_PARTIAL

"""Pipeline processing, structure, repair, diagnosis, and reporting CLI handlers."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import TextIO

import scribeforge.cli as _cli
from scribeforge import report_comparison
from scribeforge.domain.cancellation import (
    ProcessingCancelled,
    raise_if_cancelled,
)
from scribeforge.domain.jobs import JobStage, JobState
from scribeforge.pipeline.adjudication import review_queue
from scribeforge.pipeline.events import EventLog
from scribeforge.pipeline.importing import import_source
from scribeforge.pipeline.rounds import RepairSettings, reader_for
from scribeforge.pipeline.source_snapshot import verified_source_snapshot
from scribeforge.pipeline.structure import (
    build_book_structure,
    persist_book_structure,
)
from scribeforge.processing_report import (
    build_processing_report,
    processing_report_json,
    render_processing_report,
)
from scribeforge.runtime.paths import runtime_root_for_store
from scribeforge.storage.sqlite import JobAlreadyRunningError, SQLiteStore

from ._common import (
    EXIT_CANCELLED,
    EXIT_FATAL,
    EXIT_OK,
    EXIT_PARTIAL,
    EngineFactory,
    StoreLayout,
    _open_store,
    _preprocess_settings,
    _repair_settings,
    default_store_dir,
)
from ._format import (
    _print_progress,
    _print_rounds,
    _progress_json,
    _project_timing_summary,
    _rounds_json,
    _structure_summary,
)


def _process(
    args: argparse.Namespace,
    out: TextIO,
    factory: EngineFactory,
    *,
    uses_default_engine_factory: bool = False,
) -> int:
    book: Path = args.book
    if not book.is_file():
        print(f"error: book not found: {book}", file=sys.stderr)
        return EXIT_FATAL

    store_root: Path = args.store if args.store is not None else default_store_dir(book)
    layout = StoreLayout(store_root)
    runtime_root: Path = (
        args.runtime_root if args.runtime_root is not None else runtime_root_for_store(layout.root)
    )
    selected_pages = getattr(args, "page_index", None)
    if selected_pages is not None:
        if not layout.db_path.is_file():
            print("error: scoped processing requires an existing project store", file=sys.stderr)
            return EXIT_FATAL
        events_path = getattr(args, "events_file", None)
        if events_path is not None and events_path.exists():
            print("error: scoped processing requires a new events file", file=sys.stderr)
            return EXIT_FATAL
        if getattr(args, "repair_rounds", 0):
            print("error: scoped processing cannot run book-wide repair rounds", file=sys.stderr)
            return EXIT_FATAL
        if any(index < 0 for index in selected_pages) or len(set(selected_pages)) != len(
            selected_pages
        ):
            print("error: page indexes must be distinct non-negative integers", file=sys.stderr)
            return EXIT_FATAL
    try:
        store = SQLiteStore(layout.db_path)
        store.initialize()
        if selected_pages is not None:
            existing = store.list_projects()
            if len(existing) != 1:
                raise ValueError("scoped processing requires a single existing project")
            existing_id = existing[0].id
            jobs = store.list_jobs(existing_id)
            if not any(
                job.stage is JobStage.IMPORT and job.state is JobState.SUCCEEDED for job in jobs
            ):
                raise ValueError("scoped processing requires a completed import")
            available = {page.page_index for page in store.list_pages(existing_id)}
            missing = set(selected_pages) - available
            if missing:
                raise ValueError(f"selected physical page indexes not imported: {sorted(missing)}")
        project_id = _cli._ensure_project(store, book)
        reencode = None
        fmt = getattr(args, "reencode_format", None)
        if fmt is not None:
            reencode = {"format": fmt}
            quality = getattr(args, "reencode_quality", None)
            if quality is not None:
                reencode["quality"] = quality
        project = next(project for project in store.list_projects() if project.id == project_id)
        import_started = False
        try:
            # Closing the source before the snapshot directory is removed
            # matters on Windows: the PDF holds a file handle, and a still-open
            # file cannot be deleted.
            with (
                verified_source_snapshot(book, project.source_sha256) as snapshot,
                closing(_cli.open_page_source(snapshot)) as source,
            ):
                import_started = True
                imported = import_source(
                    store,
                    project_id,
                    source,
                    layout.assets_dir,
                    reencode=reencode,
                    verified_source_sha256=project.source_sha256,
                )
        except ProcessingCancelled as exc:
            if not import_started:
                job_id = store.ensure_job(project_id, JobStage.IMPORT)
                if store.load_job(job_id).state is not JobState.SUCCEEDED:
                    try:
                        store.start_job(job_id)
                    except JobAlreadyRunningError:
                        # Never alter a job owned by another process.
                        pass
                    else:
                        store.fail_job(job_id, str(exc).strip() or "processing cancelled")
            raise
        raise_if_cancelled()
        engines = factory(runtime_root)
        gpu_memory_mib = getattr(args, "gpu_memory_mib", None)
        if gpu_memory_mib is not None:
            from scribeforge.domain.scheduling import (
                format_worker_plan,
                per_page_vram_mib,
                resolve_cpu_workers,
            )

            print(
                format_worker_plan(
                    resolve_cpu_workers(getattr(args, "workers", 0)),
                    memory_budget_mib=gpu_memory_mib,
                    per_page_vram_mib=per_page_vram_mib((engines.primary, engines.secondary)),
                ),
                file=out,
            )
        events_path = getattr(args, "events_file", None)
        event_log = EventLog(events_path) if events_path is not None else None
        try:
            outcome = _cli.process_book(
                store,
                project_id,
                primary_engine=engines.primary,
                secondary_engine=engines.secondary,
                reviewer=engines.reviewer,
                crops_dir=layout.crops_dir,
                preprocess=_preprocess_settings(args),
                repair=_repair_settings(args),
                max_workers=getattr(args, "workers", 0),
                gpu_memory_mib=gpu_memory_mib,
                event_log=event_log,
                page_indexes=selected_pages,
            )
        finally:
            if event_log is not None:
                event_log.close()
            for engine in (engines.primary, engines.secondary):
                close_fn = getattr(engine, "close", None)
                if callable(close_fn):
                    try:
                        close_fn()
                    except Exception:  # noqa: BLE001, S110 - never mask OCR exception during cleanup
                        pass
    except ProcessingCancelled as exc:
        print(f"processing cancelled: {exc}", file=out)
        return EXIT_CANCELLED
    except Exception as exc:  # noqa: BLE001 - report any setup/stage failure as a fatal exit
        message = str(exc)
        if uses_default_engine_factory and (
            "not ready" in message.lower() or "uv bootstrap tool" in message.lower()
        ):
            message += f'; run scribeforge setup --runtime-root="{runtime_root}" and retry'
        print(f"error: {message}", file=sys.stderr)
        return EXIT_FATAL

    print(
        f"imported {len(imported.imported_page_indexes)} new page(s), {imported.page_count} total",
        file=out,
    )
    print(
        f"processed {len(outcome.pages)} page(s), {len(outcome.failed_pages)} failed",
        file=out,
    )
    if selected_pages is not None:
        print("structure: unchanged for scoped processing; rebuild separately if needed", file=out)
    else:
        # Structure is derived after OCR, from the runs that were just stored. It is
        # advisory: a failure here must not turn a successful book into a failed run,
        # because the export falls back to physical page numbering.
        try:
            raise_if_cancelled()
            derived = build_book_structure(
                store,
                project_id,
                engine=engines.primary.name,
                source_pdf=book if book.suffix.lower() == ".pdf" else None,
            )
            raise_if_cancelled()
            report = persist_book_structure(store, project_id, derived)
            print(f"structure: {_structure_summary(report)}", file=out)
        except ProcessingCancelled as exc:
            print(f"processing cancelled: {exc}", file=out)
            return EXIT_CANCELLED
        except Exception as exc:  # noqa: BLE001 - structure is advisory, never fatal
            print(f"structure: skipped ({exc})", file=out)
    decisions = sum(page.decision_count for page in outcome.pages)
    summary = _cli.progress(store, project_id)
    # Counted after repair rounds, not before: what matters to the operator is how
    # many pairs still need a person now, not how many needed one mid-run.
    print(
        f"recorded {decisions} decision(s), {summary.open_pairs} pair(s) need review",
        file=out,
    )
    _print_rounds(out, outcome.rounds)
    _print_progress(out, summary)
    for page_index, error in outcome.failed_pages:
        print(f"  page {page_index}: {error}", file=out)
    return EXIT_PARTIAL if outcome.failed_pages else EXIT_OK


def _structure(args: argparse.Namespace, out: TextIO) -> int:
    """Derive and persist book structure from the stored OCR evidence."""

    store = _open_store(args.store)
    if store is None:
        print(f"error: no store found at {StoreLayout(args.store).db_path}", file=sys.stderr)
        return EXIT_FATAL
    projects = store.list_projects()
    if not projects:
        print("error: store contains no projects", file=sys.stderr)
        return EXIT_FATAL
    project_id = projects[-1].id
    try:
        source_candidate = getattr(projects[-1], "source_path", None) or getattr(
            projects[-1], "source_file", None
        )
        source_pdf = (
            Path(source_candidate)
            if isinstance(source_candidate, (str, Path))
            and str(source_candidate).lower().endswith(".pdf")
            else None
        )
        derived = build_book_structure(store, project_id, engine=args.engine, source_pdf=source_pdf)
    except KeyError:
        print(
            f"error: no stored OCR run for engine {args.engine!r}; "
            "run `scribeforge process` first or pass --engine",
            file=sys.stderr,
        )
        return EXIT_FATAL
    report = persist_book_structure(store, project_id, derived)
    if args.json:
        print(
            json.dumps(
                {
                    "pages": len(report.pages),
                    "labelled_pages": list(report.labelled_pages),
                    "chapters": report.chapters,
                    "chapter_source": report.chapter_source,
                    "roles": report.roles,
                    "blank_pages": list(report.blank_pages),
                    "plate_pages": list(report.plate_pages),
                    "unmeasured_pages": list(report.unmeasured_pages),
                    "confirmed_textless": list(report.confirmed_textless),
                    "toc_entries": report.toc_entries,
                    "toc_mapped": report.toc_mapped,
                    "toc_unmapped": list(report.toc_unmapped),
                },
                ensure_ascii=False,
            ),
            file=out,
        )
        return EXIT_OK
    print(_structure_summary(report), file=out)
    for role, count in sorted(report.roles.items()):
        print(f"  {role}: {count}", file=out)
    for title in report.toc_unmapped[:10]:
        print(f"  contents entry not anchored to a page: {title}", file=out)
    if len(report.toc_unmapped) > 10:
        print(
            f"  ... and {len(report.toc_unmapped) - 10} more unanchored contents entries",
            file=out,
        )
    return EXIT_OK


def _repair(args: argparse.Namespace, out: TextIO, factory: EngineFactory) -> int:
    """Re-read the disputed lines of an already-processed store."""

    store = _open_store(args.store)
    if store is None:
        print(f"error: no store found at {StoreLayout(args.store).db_path}", file=sys.stderr)
        return EXIT_FATAL
    projects = store.list_projects()
    if not projects:
        print("error: store contains no projects", file=sys.stderr)
        return EXIT_FATAL
    project_id = projects[-1].id
    layout = StoreLayout(args.store)
    runtime_root: Path = (
        args.runtime_root if args.runtime_root is not None else runtime_root_for_store(layout.root)
    )
    settings = _repair_settings(args) or RepairSettings(max_rounds=1)
    try:
        engines = factory(runtime_root)
        reports = _cli.repair_book(
            store,
            project_id,
            readers=(reader_for(engines.primary), reader_for(engines.secondary)),
            crops_dir=layout.crops_dir / "repair",
            reviewer=engines.reviewer,
            settings=settings,
            include_page_furniture=args.include_page_furniture,
        )
    except Exception as exc:  # noqa: BLE001 - report any engine/stage failure as fatal
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL

    summary = _cli.progress(store, project_id, include_page_furniture=args.include_page_furniture)
    if args.json:
        print(
            json.dumps(
                {"rounds": _rounds_json(reports), "progress": _progress_json(summary)},
                ensure_ascii=False,
            ),
            file=out,
        )
    else:
        if not reports:
            print("repair: nothing left to re-read", file=out)
        _print_rounds(out, reports)
        _print_progress(out, summary)
    return EXIT_OK if not summary.needs_review else EXIT_PARTIAL


def _diagnose_book(args: argparse.Namespace, out: TextIO) -> int:
    import zipfile
    from xml.etree import ElementTree

    from scribeforge.book_diagnosis import diagnose_book

    try:
        result = diagnose_book(StoreLayout(args.store).db_path, args.source, args.epub)
    except (
        OSError,
        ValueError,
        KeyError,
        sqlite3.Error,
        zipfile.BadZipFile,
        ElementTree.ParseError,
    ) as exc:
        print(f"error: could not diagnose book: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(json.dumps(result, ensure_ascii=False, indent=2), file=out)
    return EXIT_OK


def _layout_preview(args: argparse.Namespace, out: TextIO) -> int:
    from scribeforge.pipeline.layout_preview import create_layout_preview

    try:
        preview = create_layout_preview(
            StoreLayout(args.store).db_path,
            project_id=args.project,
            page_index=args.page,
            run_id=args.run,
            block_index=args.block,
            output=args.out,
            context_output=args.context_out,
        )
    except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
        print(f"error: could not create layout preview: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(json.dumps(preview, ensure_ascii=False, indent=2), file=out)
    return EXIT_OK


def _confirm_figure(args: argparse.Namespace, out: TextIO) -> int:
    from scribeforge.pipeline.figure_review import submit_figure_confirmation

    try:
        confirmation = submit_figure_confirmation(
            StoreLayout(args.store).db_path,
            project_id=args.project_id,
            page_index=args.page,
            run_id=args.run,
            block_index=args.block,
            crop_path=args.crop,
            token=args.confirmation_token,
            anchor_pair_index=args.anchor_pair,
            caption=args.caption,
            reason=args.reason,
        )
    except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
        print(f"error: could not confirm inline figure: {exc}", file=sys.stderr)
        return EXIT_FATAL
    receipt = {
        "schema_version": 1,
        "status": "figure_confirmed",
        "id": confirmation.id,
        "project_id": args.project_id,
        "page_index": confirmation.page_index,
        "verification_id": confirmation.verification_id,
        "run_id": confirmation.run_id,
        "block_index": confirmation.block_index,
        "anchor_pair_index": confirmation.anchor_pair_index,
        "crop_sha256": confirmation.crop_sha256,
        "source_sha256": confirmation.source_sha256,
        "caption": confirmation.caption,
        "reason": confirmation.reason,
        "notice": (
            "Human-confirmed inline figure; export embeds these exact crop bytes "
            "at the recorded reading anchor."
        ),
    }
    if args.json:
        print(json.dumps(receipt, ensure_ascii=False, indent=2), file=out)
    else:
        print(
            f"confirmed inline figure #{confirmation.id} on page "
            f"{confirmation.page_index} before pair {confirmation.anchor_pair_index}",
            file=out,
        )
    return EXIT_OK


def _job_history(args: argparse.Namespace, out: TextIO) -> int:
    from scribeforge.storage.job_history import JobHistoryQuery, read_job_history

    try:
        payload = read_job_history(
            StoreLayout(args.store).db_path,
            JobHistoryQuery(
                project_id=args.project_id,
                page_index=args.page_index,
                stage=args.stage,
                before=args.before,
                limit=args.limit,
            ),
        )
    except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
        print(f"error: could not read job history: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(json.dumps(payload, ensure_ascii=False, indent=2), file=out)
    return EXIT_OK


def _status(args: argparse.Namespace, out: TextIO) -> int:
    store = _open_store(args.store)
    if store is None:
        print(f"error: no store found at {StoreLayout(args.store).db_path}", file=sys.stderr)
        return EXIT_FATAL

    projects = store.list_projects()
    if args.json:
        summaries: list[dict[str, object]] = []
        for project in projects:
            pages = store.list_pages(project.id)
            jobs = store.list_jobs(project.id)
            state_counts = {
                state: sum(job.state.value == state for job in jobs)
                for state in ("pending", "running", "succeeded", "failed")
            }
            successful_pages: dict[str, set[int]] = {}
            for job in jobs:
                if job.page_index is not None and job.state.value == "succeeded":
                    successful_pages.setdefault(job.stage.value, set()).add(job.page_index)
            dual_ocr_pages = successful_pages.get("primary_ocr", set()) & successful_pages.get(
                "secondary_ocr", set()
            )
            failed_jobs = [
                {
                    "stage": job.stage.value,
                    "page_index": job.page_index,
                    "attempts": job.attempts,
                    "last_error": job.last_error,
                }
                for job in reversed(jobs)
                if job.state.value == "failed"
            ][:20]
            observed, bottleneck, engine_seconds = _project_timing_summary(store, project.id)
            summaries.append(
                {
                    "id": project.id,
                    "title": project.title,
                    "source_uri": project.source_uri,
                    "source_sha256": project.source_sha256,
                    "pages_total": len(pages),
                    "source_pages_total": store.source_page_count(project.id),
                    "import_state": next(
                        (job.state.value for job in jobs if job.stage is JobStage.IMPORT), None
                    ),
                    "pages_total_meaning": "imported_pages_not_source_page_count",
                    "pages_with_both_ocr_success": len(dual_ocr_pages),
                    "review_queued": len(review_queue(store, project.id)),
                    "job_counts": state_counts,
                    "active_jobs": [
                        {
                            "stage": job.stage.value,
                            "page_index": job.page_index,
                            "attempts": job.attempts,
                        }
                        for job in jobs
                        if job.state.value == "running"
                    ],
                    "failed_jobs": failed_jobs,
                    "observed_seconds": observed,
                    "bottleneck_stage": bottleneck,
                    "engine_seconds": engine_seconds,
                }
            )
        print(
            json.dumps(
                {"schema_version": 1, "store": str(args.store), "projects": summaries},
                ensure_ascii=False,
                sort_keys=True,
            ),
            file=out,
        )
        return EXIT_OK

    if not projects:
        print("no projects", file=out)
        return EXIT_OK

    for project in projects:
        pages = store.list_pages(project.id)
        observed, bottleneck, engine_seconds = _project_timing_summary(store, project.id)
        observed_text = "unknown" if observed is None else f"{observed:.3f} s"
        print(f"project {project.id}: {project.title} ({project.source_uri})", file=out)
        print(f"  pages: {len(pages)}", file=out)
        print(f"  review queued: {len(review_queue(store, project.id))}", file=out)
        print(f"  observed job time: {observed_text}", file=out)
        print(f"  bottleneck stage: {bottleneck if bottleneck else 'not measurable'}", file=out)
        for engine in sorted(engine_seconds):
            seconds = engine_seconds[engine]
            engine_text = "unknown" if seconds is None else f"{seconds:.3f} s"
            print(f"  engine {engine}: {engine_text}", file=out)
        for job in store.list_jobs(project.id):
            scope = "project" if job.page_index is None else f"page {job.page_index}"
            print(
                f"  {job.stage.value} [{scope}] {job.state.value} attempts={job.attempts}",
                file=out,
            )
    return EXIT_OK


def _events_report(args: argparse.Namespace, out: TextIO) -> int:
    from scribeforge.pipeline.event_analysis import (
        analyze_events,
        events_json,
        parse_events,
        render_events_markdown,
    )

    if not args.file.is_file():
        print(f"error: event log not found: {args.file}", file=sys.stderr)
        return EXIT_FATAL
    if args.top < 1:
        print("error: --top must be >= 1", file=sys.stderr)
        return EXIT_FATAL
    with args.file.open("r", encoding="utf-8") as handle:
        analysis = analyze_events(parse_events(handle))
    if args.json:
        print(
            events_json(
                analysis,
                top=args.top,
                estimate_remaining_pages=getattr(args, "estimate_remaining", None),
            ),
            file=out,
            end="",
        )
    else:
        print(render_events_markdown(analysis, top=args.top), file=out, end="")
    if getattr(args, "estimate_remaining", None) is not None:
        from scribeforge.domain.scheduling import estimate_remaining_seconds, plan_book_schedule

        if args.estimate_remaining < 0:
            print("error: --estimate-remaining must be >= 0", file=sys.stderr)
            return EXIT_FATAL
        if not args.json:
            # In --json mode the estimate is part of the JSON payload above.
            observed = [page.elapsed_seconds for page in analysis.pages]
            workers = analysis.book_workers or 1
            estimated = estimate_remaining_seconds(
                observed, remaining_pages=args.estimate_remaining, workers=workers
            )
            print(
                f"estimated remaining: {estimated:.1f} s for {args.estimate_remaining} page(s) "
                f"at {workers} worker(s) (observed mean page time over {len(observed)} page(s))",
                file=out,
            )
            if getattr(args, "plan", False) and analysis.book_pages:
                from scribeforge.domain.scheduling import render_schedule_markdown

                plan = plan_book_schedule(
                    observed, total_pages=analysis.book_pages, workers=workers
                )
                print(render_schedule_markdown(plan, workers=workers), file=out, end="")
    return 0


def _processing_report(args: argparse.Namespace, out: TextIO) -> int:
    store = _open_store(args.store)
    if store is None:
        print(f"error: no store found at {StoreLayout(args.store).db_path}", file=sys.stderr)
        return EXIT_FATAL
    projects = store.list_projects()
    if args.project is None:
        if not projects:
            print("error: no projects in store", file=sys.stderr)
            return EXIT_FATAL
        if len(projects) != 1:
            print("error: multiple projects; select one with --project", file=sys.stderr)
            return EXIT_FATAL
        project_id = projects[0].id
    else:
        project_id = args.project
        if not any(project.id == project_id for project in projects):
            print(f"error: unknown project ID: {project_id}", file=sys.stderr)
            return EXIT_FATAL
    if getattr(args, "top", 10) < 1:
        print("error: --top must be >= 1", file=sys.stderr)
        return EXIT_FATAL
    try:
        report = build_processing_report(store, project_id)
    except (KeyError, ValueError) as exc:
        print(f"error: cannot build processing report: {exc}", file=sys.stderr)
        return EXIT_FATAL
    event_summary = None
    if getattr(args, "events", None) is not None:
        from scribeforge.pipeline.events import summarize_events

        event_summary = summarize_events(Path(args.events).read_text(encoding="utf-8").splitlines())
    if getattr(args, "compare", None) is not None:
        import json as _json

        from scribeforge.processing_report import (
            compare_report_dicts,
            processing_report_dict,
            render_comparison_markdown,
        )

        compare_path: Path = args.compare
        if not compare_path.is_file():
            print(f"error: comparison report not found: {compare_path}", file=sys.stderr)
            return EXIT_FATAL
        try:
            old_payload = _json.loads(compare_path.read_text(encoding="utf-8"))
        except _json.JSONDecodeError as exc:
            print(f"error: comparison report is not valid JSON: {exc}", file=sys.stderr)
            return EXIT_FATAL
        if not isinstance(old_payload, dict):
            print("error: comparison report must be a JSON object", file=sys.stderr)
            return EXIT_FATAL
        try:
            comparison = compare_report_dicts(old_payload, processing_report_dict(report))
        except ValueError as exc:
            print(f"error: cannot compare reports: {exc}", file=sys.stderr)
            return EXIT_FATAL
        out.write(render_comparison_markdown(comparison))
        return EXIT_OK
    if args.json:
        out.write(
            processing_report_json(report, event_summary=event_summary, slowest_limit=args.top)
        )
    else:
        text = render_processing_report(report, slowest_limit=args.top)
        if event_summary is not None:
            from scribeforge.processing_report import render_event_summary

            text = text + "\n" + render_event_summary(event_summary)
        out.write(text)
    return EXIT_OK


def _compare_processing_reports(args: argparse.Namespace, out: TextIO) -> int:
    snapshots = []
    for label in ("baseline", "candidate"):
        try:
            snapshots.append(report_comparison.load_snapshot(getattr(args, label)))
        except (ValueError, OSError) as exc:
            print(f"error: {label} report: {exc}", file=sys.stderr)
            return EXIT_FATAL
    try:
        result = report_comparison.compare_snapshots(
            snapshots[0],
            snapshots[1],
            options=report_comparison.CompareOptions(
                args.filter,
                args.order,
                args.offset,
                args.limit,
                args.baseline_sha256,
                args.candidate_sha256,
                args.allow_unmatched,
            ),
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(json.dumps(result, ensure_ascii=True, allow_nan=False), file=out)
    return EXIT_OK

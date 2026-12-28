"""Verified EPUB/DOCX export, readiness checks, and candidate preview CLI handlers."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

import scribeforge.cli as _cli
from scribeforge.adapters.candidate_epub import build_candidate_epub
from scribeforge.adapters.docx import build_docx
from scribeforge.adapters.epub import DEFAULT_THEME, build_epub
from scribeforge.adapters.export_common import write_atomic
from scribeforge.adapters.fb2 import build_fb2
from scribeforge.adapters.html_markdown_export import build_html5, build_markdown
from scribeforge.adapters.mobi import build_mobi
from scribeforge.adapters.opencc_text import opencc_simplifier
from scribeforge.delivery.lan_server import LanBookShareServer, SharedBookItem
from scribeforge.domain.candidate import OcrCandidateBook, OcrCandidatePage
from scribeforge.domain.export_normalization import (
    NormalizationPolicy,
    derive_normalized_book,
    normalization_report_json,
)
from scribeforge.domain.flow import build_flow
from scribeforge.domain.personal_colophon import (
    ExLibrisStyle,
    PersonalColophonSpec,
    colophon_sidecar_json,
)
from scribeforge.export_readiness import (
    ReadinessOptions,
    read_export_readiness,
    strict_acceptance_blocks,
)
from scribeforge.export_receipt import (
    FileFingerprint,
    make_export_receipt,
    receipt_path,
    verify_export_artifact,
)
from scribeforge.pipeline.assembly import (
    PageImageError,
    UnresolvedContentError,
)

from ._common import (
    EXIT_FATAL,
    EXIT_OK,
    StoreLayout,
    _open_store,
)
from ._review import _parse_modified


@dataclass(frozen=True, slots=True)
class ExportFormatCapabilities:
    """Authoritative per-format capabilities for layout and image handling."""

    extension: str
    is_flow: bool
    embeds_page_images: bool
    embeds_inline_figures: bool
    image_mode: str  # "embedded" | "embedded_data_uri" | "inline_only" | "relative_reference"
    assets_copied: bool
    relative_image_dir: str | None = None
    image_note: str = ""


EXPORT_FORMAT_CAPABILITIES: dict[str, ExportFormatCapabilities] = {
    ".epub": ExportFormatCapabilities(
        extension=".epub",
        is_flow=True,
        embeds_page_images=True,
        embeds_inline_figures=True,
        image_mode="embedded",
        assets_copied=True,
        image_note="Page images and confirmed inline figures are embedded inside OEBPS/images/.",
    ),
    ".html": ExportFormatCapabilities(
        extension=".html",
        is_flow=True,
        embeds_page_images=True,
        embeds_inline_figures=True,
        image_mode="embedded_data_uri",
        assets_copied=True,
        image_note=(
            "Page images and confirmed inline figures are embedded as self-contained "
            "base64 data URIs inside the HTML5 file."
        ),
    ),
    ".mobi": ExportFormatCapabilities(
        extension=".mobi",
        is_flow=True,
        embeds_page_images=True,
        embeds_inline_figures=True,
        image_mode="embedded",
        assets_copied=True,
        image_note="Page images and confirmed inline figures are embedded inside the MOBI package.",
    ),
    ".fb2": ExportFormatCapabilities(
        extension=".fb2",
        is_flow=True,
        embeds_page_images=True,
        embeds_inline_figures=True,
        image_mode="embedded",
        assets_copied=True,
        image_note="Page images and confirmed inline figures are embedded as FB2 <binary> sections.",
    ),
    ".docx": ExportFormatCapabilities(
        extension=".docx",
        is_flow=False,
        embeds_page_images=False,
        embeds_inline_figures=True,
        image_mode="inline_only",
        assets_copied=True,
        image_note=(
            "DOCX embeds confirmed inline figures inside word/media/ and omits whole-page "
            "plate images."
        ),
    ),
    ".md": ExportFormatCapabilities(
        extension=".md",
        is_flow=True,
        embeds_page_images=False,
        embeds_inline_figures=False,
        image_mode="relative_reference",
        assets_copied=False,
        relative_image_dir="images",
        image_note=(
            "Markdown writes relative links (images/<file_name>) resolved relative to the "
            ".md output directory and does NOT copy image asset files automatically."
        ),
    ),
}


def _verify_export(args: argparse.Namespace, out: TextIO) -> int:
    try:
        result = verify_export_artifact(args.file, expected_source=args.source_sha256)
    except (ValueError, OSError) as exc:
        print(f"error: could not verify export: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(json.dumps(result, ensure_ascii=True, allow_nan=False), file=out)
    return EXIT_OK


def _export_readiness(args: argparse.Namespace, out: TextIO) -> int:
    try:
        result = read_export_readiness(
            StoreLayout(args.store).db_path,
            ReadinessOptions(
                include_page_furniture=args.include_page_furniture,
                strict_acceptance=args.strict_acceptance,
                page=args.page,
                limit=args.limit,
            ),
        )
        payload = json.dumps(result, ensure_ascii=True, allow_nan=False)
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(f"error: could not check export readiness: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(payload, file=out)
    return EXIT_OK


def _report_blocked_export(exc: UnresolvedContentError, out: TextIO) -> None:
    """Say exactly what is missing, and what command clears each kind."""

    print("error: cannot export unresolved content:", file=out)
    if exc.unresolved_pairs:
        print(f"  {len(exc.unresolved_pairs)} unresolved pair(s):", file=out)
        for item in exc.unresolved_pairs[:10]:
            detail = f"    page {item.page_index} pair {item.pair_index}"
            if item.blockers:
                detail += f": {'+'.join(item.blockers)}"
            if item.characters:
                detail += f" ({', '.join(item.characters)})"
            print(detail, file=out)
        if len(exc.unresolved_pairs) > 10:
            print(f"    ... and {len(exc.unresolved_pairs) - 10} more", file=out)
        print("    inspect with 'scribeforge review'", file=out)
        print("    decide with 'scribeforge resolve --page N --pair M --text ...'", file=out)
    if exc.unverified_pages:
        print(f"  {len(exc.unverified_pages)} unverified page(s):", file=out)
        print("    " + ", ".join(str(index) for index in exc.unverified_pages[:20]), file=out)
        print("    re-run the pipeline for these pages", file=out)
    if exc.unconfirmed_pages:
        # A textless page is exportable only once somebody says so on the record.
        print(
            f"  {len(exc.unconfirmed_pages)} page(s) with no text at all, "
            "not yet confirmed as textless:",
            file=out,
        )
        for index in exc.unconfirmed_pages[:20]:
            ink = exc.measured_ink.get(index)
            if ink is None:
                print(f"    page {index}: no ink measurement available", file=out)
            else:
                # The number tells the operator which of the two problems this is.
                hint = (
                    "nothing on the page"
                    if ink < 0.01
                    else "there is content here that was not read"
                )
                print(f"    page {index}: measured ink {ink:.2%} — {hint}", file=out)
        print(
            "    if the page really has no text: "
            "'scribeforge confirm --page N --kind blank --reason ...'",
            file=out,
        )
        print(
            "    if it is a plate or illustration with no caption to read: --kind non_text",
            file=out,
        )
        print("    otherwise those pages failed to read and must be re-run", file=out)


def _export(args: argparse.Namespace, out: TextIO) -> int:
    store = _open_store(args.store)
    if store is None:
        print(f"error: no store found at {StoreLayout(args.store).db_path}", file=sys.stderr)
        return EXIT_FATAL

    projects = store.list_projects()
    if not projects:
        print("error: no projects in store", file=sys.stderr)
        return EXIT_FATAL

    if args.title is not None and not args.title.strip():
        print("error: title must not be empty", file=sys.stderr)
        return EXIT_FATAL
    try:
        modified = (
            _parse_modified(args.modified)
            if args.modified is not None
            else datetime.now(timezone.utc)
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
    author = args.author if args.author and args.author.strip() else None

    project = projects[0]
    try:
        book = _cli.assemble_verified_content(
            store,
            project.id,
            include_page_furniture=args.include_page_furniture,
        )
    except UnresolvedContentError as exc:
        _report_blocked_export(exc, sys.stderr)
        return EXIT_FATAL
    except PageImageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
    except ValueError as exc:
        # Fail closed on ambiguous historical batches (#150): never export a
        # decision that cannot be bound to the page's latest verification run.
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL

    from scribeforge.pipeline.layout_evidence import collect_layout_observations

    suffix = args.out.suffix.lower()
    capabilities = EXPORT_FORMAT_CAPABILITIES.get(suffix)
    try:
        layout_observations = collect_layout_observations(
            store,
            project.id,
            embedded_pages=(
                frozenset(image.page_index for image in book.images)
                if (capabilities is not None and capabilities.embeds_page_images)
                else frozenset()
            ),
            confirmed_regions=(
                frozenset((figure.run_id, figure.block_index) for figure in book.inline_figures)
                if (capabilities is not None and capabilities.embeds_inline_figures)
                else frozenset()
            ),
        )
    except (ValueError, KeyError, sqlite3.Error) as exc:
        print(f"error: could not inspect OCR layout evidence: {exc}", file=sys.stderr)
        return EXIT_FATAL

    if not book.pages:
        print("error: no pages to export", file=sys.stderr)
        return EXIT_FATAL
    summary = book.acceptance
    if strict_acceptance_blocks(book, args.strict_acceptance):
        print(
            "error: --strict-acceptance: "
            f"{len(summary.spot_check)} accepted pair(s) still need a spot check "
            f"(highest machine content risk {summary.max_machine_risk:.2f}); "
            "'scribeforge export' without the flag will still write them",
            file=sys.stderr,
        )
        return EXIT_FATAL
    if args.title is not None:
        book = replace(book, title=args.title)

    if capabilities is None:
        print(
            f"error: unsupported export extension {suffix or '(none)'}; "
            "use .epub, .html, .md, .mobi, .fb2, or .docx",
            file=sys.stderr,
        )
        return EXIT_FATAL

    selected_theme = getattr(args, "theme", None) or DEFAULT_THEME

    normalization_policy = NormalizationPolicy(args.normalization)
    if normalization_policy is NormalizationPolicy.SIMPLIFIED:
        converter, converter_name = opencc_simplifier()
        derived = derive_normalized_book(
            book,
            normalization_policy,
            converter=converter,
            converter_name=converter_name,
        )
    else:
        derived = derive_normalized_book(book, normalization_policy)
    book = derived.book
    normalization_path = Path(f"{args.out}.normalization.json")
    ex_libris_owner = str(getattr(args, "ex_libris_owner", "") or "").strip()
    include_colophon = bool(getattr(args, "colophon", False)) or bool(ex_libris_owner)
    colophon_spec: PersonalColophonSpec | None = None
    colophon_path: Path | None = None
    if include_colophon:
        raw_style = str(getattr(args, "ex_libris_style", "classic_seal") or "classic_seal")
        colophon_spec = PersonalColophonSpec(
            book_title=book.title,
            owner_name=ex_libris_owner,
            motto=str(getattr(args, "ex_libris_motto", "") or "").strip(),
            style=ExLibrisStyle(raw_style),
            archive_serial=str(getattr(args, "archive_serial", "") or "").strip(),
            restored_at=modified.isoformat(),
            page_count=len(book.pages),
            chapter_count=len(book.chapters),
            accepted_pairs=summary.pairs,
            theme_id=selected_theme,
            normalization_policy=normalization_policy.value,
            source_sha256=project.source_sha256,
            language=args.language,
        )
        colophon_path = Path(f"{args.out}.colophon.json")

    try:
        if suffix == ".epub":
            data = build_epub(
                book,
                identifier=f"urn:scribeforge:{project.source_sha256}",
                language=args.language,
                modified=modified,
                author=author,
                layout=args.layout,
                normalization=normalization_policy.value,
                theme=selected_theme,
                colophon=colophon_spec,
            )
        elif suffix == ".html":
            data = build_html5(
                book,
                identifier=f"urn:scribeforge:{project.source_sha256}",
                language=args.language,
                modified=modified,
                author=author,
                layout=args.layout,
                normalization=normalization_policy.value,
                theme=selected_theme,
            )
        elif suffix == ".md":
            data = build_markdown(
                book,
                identifier=f"urn:scribeforge:{project.source_sha256}",
                language=args.language,
                modified=modified,
                author=author,
                layout=args.layout,
                normalization=normalization_policy.value,
            )
        elif suffix == ".mobi":
            data = build_mobi(
                book,
                identifier=f"urn:scribeforge:{project.source_sha256}",
                language=args.language,
                modified=modified,
                author=author,
                layout=args.layout,
                normalization=normalization_policy.value,
            )
        elif suffix == ".fb2":
            data = build_fb2(
                book,
                identifier=f"urn:scribeforge:{project.source_sha256}",
                language=args.language,
                modified=modified,
                author=author,
                layout=args.layout,
                normalization=normalization_policy.value,
            )
        else:
            data = build_docx(
                book,
                identifier=f"urn:scribeforge:{project.source_sha256}",
                language=args.language,
                modified=modified,
                author=author,
                layout=args.layout,
                normalization=normalization_policy.value,
            )
        output = FileFingerprint.from_bytes(data)
        write_atomic(args.out, data)
        del data
        output_sha256 = output.sha256
        normalization_bytes = normalization_report_json(
            derived.report, output_file=args.out.name, output_sha256=output_sha256
        ).encode("utf-8")
        write_atomic(normalization_path, normalization_bytes)
        if colophon_spec is not None and colophon_path is not None:
            colophon_bytes = colophon_sidecar_json(
                colophon_spec,
                output_file=args.out.name,
                output_sha256=output_sha256,
            ).encode("utf-8")
            write_atomic(colophon_path, colophon_bytes)
        receipt = receipt_path(args.out)
        write_atomic(
            receipt,
            make_export_receipt(
                args.out,
                artifact=output,
                normalization=FileFingerprint.from_bytes(normalization_bytes),
                source_sha256=project.source_sha256,
                project_id=project.id,
                title=book.title,
                timestamp=modified.isoformat(),
                strict_acceptance=args.strict_acceptance,
                include_page_furniture=args.include_page_furniture,
                policy=normalization_policy.value,
                pages=len(book.pages),
                accepted_pairs=summary.pairs,
            ),
        )
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL

    # DOCX is written page by page, so a layout would be a claim about a file that
    # was never re-flowed; only flow-based formats report one.
    written = build_flow(book, layout=args.layout) if capabilities.is_flow else None
    if args.json:
        report = {
            "output": str(args.out),
            "receipt": str(receipt),
            "theme": selected_theme,
            "colophon": str(colophon_path) if colophon_path is not None else None,
            "pages": len(book.pages),
            "chapters": len(book.chapters),
            "images": len(book.images) if capabilities.embeds_page_images else 0,
            "inline_figures": (
                [
                    {
                        "page": figure.page_index,
                        "confirmation_id": figure.confirmation_id,
                        "file": figure.file_name,
                        "sha256": figure.sha256,
                        "reading_position": figure.reading_position,
                        "caption": figure.caption,
                    }
                    for figure in book.inline_figures
                ]
                if capabilities.embeds_inline_figures
                else []
            ),
            "image_handling": {
                "mode": capabilities.image_mode,
                "embeds_page_images": capabilities.embeds_page_images,
                "embeds_inline_figures": capabilities.embeds_inline_figures,
                "assets_copied": capabilities.assets_copied,
                "relative_image_dir": capabilities.relative_image_dir,
                "note": capabilities.image_note,
            },
            "cover_image": (
                None
                if not capabilities.embeds_page_images or book.cover_image is None
                else {
                    "page": book.cover_image.page_index,
                    "file": book.cover_image.file_name,
                    "media_type": book.cover_image.media_type,
                    "sha256": book.cover_image.sha256,
                }
            ),
            "confirmed_blank_pages": list(book.confirmed_blank_pages),
            "empty_pairs": len(book.empty_pairs),
            "layout_observations": [entry.as_json() for entry in layout_observations],
            "layout_notice": (
                "OCR layout observations are not human confirmation; unreported regions "
                "may still exist. Only human-confirmed inline figures are embedded."
            ),
            "docx_omitted_page_images": (
                [image.page_index for image in book.images] if suffix == ".docx" else []
            ),
            "docx_omitted_inline_figures": (
                [
                    {"page": figure.page_index, "confirmation_id": figure.confirmation_id}
                    for figure in book.inline_figures
                ]
                if suffix == ".docx"
                else []
            ),
            "accepted_pairs": summary.pairs,
            "machine_accepted": summary.machine_accepted,
            "human_accepted": summary.human_accepted,
            "machine_acceptance": round(summary.machine_acceptance, 4),
            "max_machine_content_risk": round(summary.max_machine_risk, 4),
            "requires_human_review": summary.requires_human_review,
            "spot_check": [
                {
                    "page": item.page_index,
                    "pair": item.pair_index,
                    "actor": item.actor,
                    "content_risk": round(item.score, 4),
                    "reasons": [reason.value for reason in item.reasons],
                    "note": item.note,
                }
                for item in summary.spot_check
            ],
            "dropped_furniture": len(book.dropped_furniture),
            "dropped_furniture_details": [
                {
                    "page_index": item.page_index,
                    "pair_index": item.pair_index,
                    "verification_id": item.verification_id,
                    "primary_line_indexes": list(item.primary_line_indexes),
                    "secondary_line_indexes": list(item.secondary_line_indexes),
                    "text": item.text,
                    "reason": item.reason,
                }
                for item in book.dropped_furniture
            ],
            "normalization": {
                "policy": derived.report.policy.value,
                "converter": derived.report.converter,
                "source_sha256": derived.report.source_sha256,
                "normalized_sha256": derived.report.normalized_sha256,
                "change_count": len(derived.report.changes),
                "output_sha256": output_sha256,
                "report": str(normalization_path),
            },
        }
        if written is not None:
            report["layout"] = written.layout
            report["documents"] = len(written.documents)
            report["paragraphs"] = len(written.paragraphs)
        print(json.dumps(report, ensure_ascii=False, indent=2), file=out)
        return EXIT_OK

    print(f"exported {len(book.pages)} page(s) to {args.out}", file=out)
    for observation in layout_observations:
        if observation.may_be_omitted:
            print(f"warning: page {observation.page_index}: {observation.warning()}", file=out)
    print(
        "notice: OCR layout reports may miss figures or tables; inspect source pages. "
        "Mixed-page figures and tables are not embedded.",
        file=out,
    )
    print(f"export receipt: {receipt}", file=out)
    print(
        f"normalization: {derived.report.policy.value} "
        f"({len(derived.report.changes)} change(s)); "
        f"report: {normalization_path}",
        file=out,
    )
    if written is not None:
        print(
            f"layout: {written.layout} — {len(written.documents)} document(s), "
            f"{len(written.paragraphs)} paragraph(s)",
            file=out,
        )
        carried = sum(
            1 for paragraph in written.paragraphs if paragraph.end_page > paragraph.start_page
        )
        if carried:
            print(
                f"paragraphs continued across a page turn: {carried}",
                file=out,
            )
    if book.images:
        if capabilities.embeds_page_images:
            covers = sum(1 for image in book.images if image.is_cover)
            print(
                f"page images: {len(book.images)} embedded "
                f"(cover {covers}, plate {len(book.images) - covers})",
                file=out,
            )
        elif capabilities.image_mode == "relative_reference":
            print(
                f"page images: {len(book.images)} referenced via relative links "
                f"({capabilities.relative_image_dir}/<file_name>, resolved relative to "
                f"{args.out.parent}); asset files are not copied automatically",
                file=out,
            )
        else:
            print(
                "warning: DOCX export omits whole-page images, so "
                f"{len(book.images)} page image(s) are not in this file",
                file=sys.stderr,
            )
    if book.inline_figures:
        if capabilities.embeds_inline_figures:
            print(
                f"confirmed inline figures: {len(book.inline_figures)} embedded "
                "at their recorded reading anchors",
                file=out,
            )
        elif capabilities.image_mode == "relative_reference":
            print(
                f"confirmed inline figures: {len(book.inline_figures)} referenced via relative "
                f"links ({capabilities.relative_image_dir}/<file_name>, resolved relative to "
                f"{args.out.parent}); asset files are not copied automatically",
                file=out,
            )
        else:
            print(
                "warning: this export format omits confirmed inline figures, so "
                f"{len(book.inline_figures)} figure(s) are not in this file",
                file=sys.stderr,
            )
    if book.chapters:
        print(
            f"table of contents: {len(book.chapters)} chapter(s) from the book's structure",
            file=out,
        )
    print(
        f"accepted pairs: {summary.pairs} "
        f"(machine {summary.machine_accepted}, human {summary.human_accepted})",
        file=out,
    )
    if book.confirmed_blank_pages:
        print(
            "confirmed textless page(s): "
            + ", ".join(str(index) for index in book.confirmed_blank_pages),
            file=out,
        )
    if summary.requires_human_review:
        # Never let a machine-certified document look fully human-verified.
        print(
            f"warning: {len(summary.spot_check)} accepted pair(s) need a spot check "
            f"(highest machine content risk {summary.max_machine_risk:.2f})",
            file=out,
        )
    if book.dropped_furniture:
        # Say what was removed, grouped by reason: an export must never silently
        # decide that some text was not worth printing.
        reasons: dict[str, int] = {}
        for dropped in book.dropped_furniture:
            reasons[dropped.reason] = reasons.get(dropped.reason, 0) + 1
        detail = ", ".join(f"{reason} {count}" for reason, count in sorted(reasons.items()))
        print(
            f"excluded {len(book.dropped_furniture)} page-furniture line(s) ({detail})",
            file=out,
        )
    return EXIT_OK


def _export_candidates(args: argparse.Namespace, out: TextIO) -> int:
    """Export raw per-engine EPUB candidates without confusing them with verified exports."""
    store = _open_store(args.store)
    if store is None:
        print(f"error: no store found at {StoreLayout(args.store).db_path}", file=sys.stderr)
        return EXIT_FATAL

    projects = store.list_projects()
    if not projects:
        print("error: no projects in store", file=sys.stderr)
        return EXIT_FATAL
    selected_project = None
    if args.project_id is None:
        if len(projects) != 1:
            print(
                "error: store contains multiple projects; choose one with --project-id",
                file=sys.stderr,
            )
            return EXIT_FATAL
        selected_project = projects[0]
    else:
        selected_project = next((item for item in projects if item.id == args.project_id), None)
        if selected_project is None:
            print(f"error: unknown project ID: {args.project_id}", file=sys.stderr)
            return EXIT_FATAL

    project = selected_project
    from scribeforge.pipeline.import_integrity import require_completed_import

    try:
        require_completed_import(store, project.id)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
    pages = store.list_pages(project.id)
    if not pages:
        print("error: project has no imported pages", file=sys.stderr)
        return EXIT_FATAL
    engines: list[str] = list(args.engine) if args.engine else ["mineru", "paddleocr"]
    if not engines or len(set(engines)) != len(engines):
        print("error: candidate engine names must be non-empty and unique", file=sys.stderr)
        return EXIT_FATAL
    invalid = [name for name in engines if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name)]
    if invalid:
        print(f"error: invalid candidate engine name: {invalid[0]!r}", file=sys.stderr)
        return EXIT_FATAL

    modified = datetime.now(timezone.utc)
    candidate_payloads: list[tuple[str, bytes, dict[str, object]]] = []
    try:
        for engine in engines:
            candidate_pages: list[OcrCandidatePage] = []
            run_manifest: list[dict[str, object]] = []
            for page in pages:
                run_id = store.latest_engine_run(project.id, page.page_index, engine)
                result = store.load_ocr_run(run_id)
                candidate_pages.append(
                    OcrCandidatePage(
                        page_index=page.page_index,
                        run_id=run_id,
                        engine_version=result.engine_version,
                        lines=tuple(line.text for line in result.lines),
                    )
                )
                run_manifest.append(
                    {
                        "page_index": page.page_index,
                        "run_id": run_id,
                        "engine_version": result.engine_version,
                    }
                )
            candidate = OcrCandidateBook(
                source_title=project.title,
                engine=engine,
                pages=tuple(candidate_pages),
            )
            data = build_candidate_epub(
                candidate,
                identifier=f"urn:scribeforge:candidate:{project.source_sha256}:{engine}",
                language=args.language,
                modified=modified,
            )
            candidate_payloads.append(
                (
                    engine,
                    data,
                    {
                        "engine": engine,
                        "engine_versions": list(candidate.engine_versions),
                        "path": str(args.out_dir / f"candidate-{engine}.epub"),
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "verification_status": "unverified",
                        "page_runs": run_manifest,
                    },
                )
            )
    except (KeyError, ValueError, OSError) as exc:
        print(f"error: could not build every OCR candidate: {exc}", file=sys.stderr)
        return EXIT_FATAL

    manifest = {
        "schema_version": 1,
        "project_id": project.id,
        "source_title": project.title,
        "source_uri": project.source_uri,
        "source_sha256": project.source_sha256,
        "created_at": modified.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verification_status": "unverified",
        "candidates": [item[2] for item in candidate_payloads],
    }
    try:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        for engine, data, _item in candidate_payloads:
            from scribeforge.adapters.export_common import write_atomic

            write_atomic(args.out_dir / f"candidate-{engine}.epub", data)
        manifest_path = args.out_dir / "candidate-manifest.json"
        temporary = manifest_path.with_name(f".{manifest_path.name}.tmp")
        try:
            temporary.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            temporary.replace(manifest_path)
        finally:
            temporary.unlink(missing_ok=True)
    except OSError as exc:
        print(f"error: cannot write candidate exports: {exc}", file=sys.stderr)
        return EXIT_FATAL

    for engine, _data, item in candidate_payloads:
        print(f"exported unverified {engine} candidate to {item['path']}", file=out)
    print(f"wrote candidate manifest to {args.out_dir / 'candidate-manifest.json'}", file=out)
    return EXIT_OK


def _share(args: argparse.Namespace, out: TextIO) -> int:
    """Serve exported book files over LAN with QR code and OPDS 1.2 feed (#319)."""
    import time

    files: list[Path] = list(getattr(args, "file", []) or [])
    if not files:
        print("error: at least one --file is required", file=sys.stderr)
        return EXIT_FATAL
    try:
        items = [
            SharedBookItem.from_file(
                path,
                title=args.title if len(files) == 1 else None,
                author=str(getattr(args, "author", "") or ""),
                language=str(getattr(args, "language", "zh-CN") or "zh-CN"),
            )
            for path in files
        ]
    except (FileNotFoundError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL

    ttl = int(getattr(args, "ttl", 900))
    if ttl <= 0:
        print("error: --ttl must be positive", file=sys.stderr)
        return EXIT_FATAL

    server = LanBookShareServer(
        items,
        advertised_host=getattr(args, "host", None),
        port=int(getattr(args, "port", 0)),
        ttl_seconds=ttl,
    )
    try:
        session = server.start()
        if getattr(args, "json", False):
            print(json.dumps(session.to_json_dict(), ensure_ascii=False), file=out, flush=True)
        else:
            print(f"LAN wireless transfer ready: {session.url}", file=out, flush=True)
            print(f"OPDS 1.2 catalog feed:      {session.opds_url}", file=out, flush=True)
            print(f"Expires at:                 {session.expires_at}", file=out, flush=True)

        if getattr(args, "once", False):
            return EXIT_OK

        deadline = time.monotonic() + ttl
        while time.monotonic() < deadline and server.session is not None:
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as exc:
        print(f"error: failed to start LAN share server: {exc}", file=sys.stderr)
        return EXIT_FATAL
    finally:
        server.stop()
    return EXIT_OK

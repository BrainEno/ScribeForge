"""Human review queue, evidence search, resolution, and textless confirmation CLI handlers."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from scribeforge.domain.ocr import BoundingBox
from scribeforge.pipeline.adjudication import (
    record_human_decision,
    review_detail,
    review_queue,
)
from scribeforge.pipeline.crop_evidence import verified_vlm_crop
from scribeforge.pipeline.ocr_frame import verification_frame
from scribeforge.pipeline.textless_review import (
    submit_textless_confirmation,
    textless_preview,
)
from scribeforge.storage.evidence_search import EvidenceSearchQuery, read_evidence_search
from scribeforge.storage.ocr_evidence import EvidenceQuery, read_ocr_evidence
from scribeforge.storage.review_history import HistoryQuery, read_review_history
from scribeforge.storage.sqlite import DecisionAlreadyExists, SQLiteStore

from ._common import (
    EXIT_FATAL,
    EXIT_OK,
    EXIT_PARTIAL,
    StoreLayout,
    _open_store,
    _render_text,
)


def _review(args: argparse.Namespace, out: TextIO) -> int:
    store = _open_store(args.store)
    if store is None:
        print(f"error: no store found at {StoreLayout(args.store).db_path}", file=sys.stderr)
        return EXIT_FATAL

    projects = store.list_projects()
    layout = StoreLayout(args.store)
    if args.json:
        project_reports: list[dict[str, object]] = []
        for project in projects:
            pages = {page.page_index: page for page in store.list_pages(project.id)}
            item_reports: list[dict[str, object]] = []
            for queued in review_queue(
                store,
                project.id,
                include_page_furniture=args.include_page_furniture,
            ):
                detail = review_detail(
                    store,
                    project.id,
                    queued.page_index,
                    queued.pair_index,
                    crops_dir=layout.crops_dir,
                    furniture_reason=queued.furniture_reason,
                )
                page = pages[detail.page_index]
                frame_kind = "unknown"
                frame_path = None
                trusted_crop_path = None
                try:
                    verification_id = detail.verification_id
                    if verification_id is None:
                        raise ValueError("review has no verification identifier")
                    frame, path = verification_frame(store, project.id, page, verification_id)
                    frame_kind = frame.kind
                    frame_path = str(path)
                    pair_reviews = [
                        review
                        for review in store.list_vlm_reviews(verification_id)
                        if review.id == detail.vlm_review_id
                    ]
                    if pair_reviews:
                        evidence = verified_vlm_crop(
                            store, verification_id, frame, pair_reviews[-1]
                        )
                        trusted_crop_path = evidence.crop_path
                except (ValueError, OSError, KeyError):
                    # Legacy or corrupt evidence must not be represented as a known frame.
                    pass
                item_reports.append(
                    {
                        "page_index": detail.page_index,
                        "pair_index": detail.pair_index,
                        "review_token": detail.review_token,
                        "score": detail.score,
                        "reasons": [reason.value for reason in detail.reasons],
                        "furniture_reason": detail.furniture_reason,
                        "primary_text": detail.primary_text,
                        "secondary_text": detail.secondary_text,
                        "primary_line_indexes": list(detail.primary_line_indexes),
                        "secondary_line_indexes": list(detail.secondary_line_indexes),
                        "alignment_status": detail.alignment_status.value,
                        "ambiguity": (
                            None
                            if detail.ambiguity is None
                            else {
                                "reason": detail.ambiguity.reason.value,
                                "score_margin": detail.ambiguity.score_margin,
                                "alternatives": [
                                    {
                                        "primary_line_indexes": list(
                                            alternative.primary_line_indexes
                                        ),
                                        "secondary_line_indexes": list(
                                            alternative.secondary_line_indexes
                                        ),
                                        "score": alternative.score,
                                        "text_similarity": alternative.text_similarity,
                                        "cross_axis_distance": (alternative.cross_axis_distance),
                                    }
                                    for alternative in detail.ambiguity.alternatives
                                ],
                            }
                        ),
                        "vlm_text": detail.vlm_text,
                        "vlm_uncertain": detail.vlm_uncertain,
                        "crop_path": trusted_crop_path,
                        "source_image_path": page.source_image,
                        "coordinate_frame": frame_kind,
                        "ocr_frame_image_path": frame_path,
                        "source_box": _bounding_box_json(detail.source_box),
                        "primary_box": _bounding_box_json(detail.primary_box),
                        "secondary_box": _bounding_box_json(detail.secondary_box),
                        "conflicts": [
                            {
                                "kind": conflict.kind.value,
                                "primary_text": conflict.primary_text,
                                "secondary_text": conflict.secondary_text,
                                "primary_start": conflict.primary_start,
                                "primary_end": conflict.primary_end,
                                "secondary_start": conflict.secondary_start,
                                "secondary_end": conflict.secondary_end,
                            }
                            for conflict in detail.conflicts
                        ],
                    }
                )
            project_reports.append(
                {
                    "id": project.id,
                    "title": project.title,
                    "source_uri": project.source_uri,
                    "items": item_reports,
                }
            )
        print(
            json.dumps(
                {"schema_version": 1, "store": str(args.store), "projects": project_reports},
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
        items = review_queue(
            store,
            project.id,
            include_page_furniture=args.include_page_furniture,
        )
        print(f"project {project.id}: {project.title}", file=out)
        print(f"review queued: {len(items)}", file=out)
        pages = {page.page_index: page for page in store.list_pages(project.id)}
        for item in items:
            detail = review_detail(
                store,
                project.id,
                item.page_index,
                item.pair_index,
                crops_dir=layout.crops_dir,
                furniture_reason=item.furniture_reason,
            )
            reasons = ",".join(reason.value for reason in detail.reasons)
            print(
                f"  page {detail.page_index} pair {detail.pair_index} "
                f"score={detail.score:.2f} reasons={reasons}",
                file=out,
            )
            if detail.furniture_reason is not None:
                print(f"    page_furniture={detail.furniture_reason}", file=out)
            print(
                f"    primary_lines={list(detail.primary_line_indexes)} "
                f"secondary_lines={list(detail.secondary_line_indexes)} "
                f"status={detail.alignment_status.value}",
                file=out,
            )
            print(f"    primary={_render_text(detail.primary_text)}", file=out)
            print(f"    secondary={_render_text(detail.secondary_text)}", file=out)
            if detail.ambiguity is not None:
                print(
                    f"    ambiguity={detail.ambiguity.reason.value} "
                    f"margin={detail.ambiguity.score_margin:.4f} "
                    f"alternatives={len(detail.ambiguity.alternatives)}",
                    file=out,
                )
            if detail.vlm_text is None:
                print("    vlm=none", file=out)
            else:
                uncertain = "true" if detail.vlm_uncertain else "false"
                print(f'    vlm="{detail.vlm_text}" uncertain={uncertain}', file=out)
            trusted_crop_path = None
            text_frame_kind = "unknown"
            text_frame_image: str | None = None
            try:
                verification_id = store.latest_verification_id(project.id, item.page_index)
                frame, path = verification_frame(
                    store, project.id, pages[item.page_index], verification_id
                )
                text_frame_kind = frame.kind
                text_frame_image = str(path)
                reviews = [
                    review
                    for review in store.list_vlm_reviews(verification_id)
                    if review.pair_index == item.pair_index
                ]
                if reviews:
                    trusted_crop_path = verified_vlm_crop(
                        store, verification_id, frame, reviews[-1]
                    ).crop_path
            except (ValueError, OSError, KeyError):
                # Legacy or corrupt evidence must not be represented as a known frame.
                pass
            # Boxes and crops are coordinates in the OCR frame, which may be the
            # preprocessed raster rather than the original scan (#124): say so
            # explicitly instead of letting a reviewer misread the frame.
            print(
                f"    frame={text_frame_kind} frame_image={text_frame_image or 'unknown'}", file=out
            )
            print(f"    crop={trusted_crop_path or 'none'}", file=out)
    return EXIT_OK


def _bounding_box_json(box: BoundingBox | None) -> dict[str, float] | None:
    if box is None:
        return None
    return {"x": box.x, "y": box.y, "width": box.width, "height": box.height}


def _evidence_search(args: argparse.Namespace, out: TextIO) -> int:
    try:
        query = EvidenceSearchQuery(
            project_id=args.project_id,
            source=args.source,
            term=args.term,
            page_start=args.page_start,
            page_end=args.page_end,
            actor=args.actor,
            snapshot_id=args.snapshot_id,
            before_id=args.before_id,
            record_id=args.record_id,
            limit=args.limit,
        )
        result = read_evidence_search(StoreLayout(args.store).db_path, query)
        payload = json.dumps(result, ensure_ascii=True, allow_nan=False)
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(f"error: could not search evidence: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(payload, file=out)
    return EXIT_OK


def _ocr_evidence(args: argparse.Namespace, out: TextIO) -> int:
    try:
        query = EvidenceQuery(
            args.project_id, args.section, args.page, args.run, args.after, args.limit
        )
        result = read_ocr_evidence(StoreLayout(args.store).db_path, query)
        payload = json.dumps(result, ensure_ascii=True, allow_nan=False)
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(f"error: could not read OCR evidence: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(payload, file=out)
    return EXIT_OK


def _review_history(args: argparse.Namespace, out: TextIO) -> int:
    try:
        query = HistoryQuery(
            project_id=args.project_id,
            page=args.page,
            pair=args.pair,
            actor=args.actor,
            snapshot_id=args.snapshot_id,
            before_id=args.before_id,
            decision_id=args.decision_id,
            limit=args.limit,
        )
        payload = read_review_history(StoreLayout(args.store).db_path, query)
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(f"error: could not read decision history: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(json.dumps(payload, ensure_ascii=True, sort_keys=True), file=out)
    return EXIT_OK


def _resolve(args: argparse.Namespace, out: TextIO) -> int:
    store = _open_store(args.store)
    if store is None:
        print(f"error: no store found at {StoreLayout(args.store).db_path}", file=sys.stderr)
        return EXIT_FATAL

    projects = store.list_projects()
    if not projects:
        print("error: no projects in store", file=sys.stderr)
        return EXIT_FATAL

    project = (
        projects[0]
        if args.project_id is None
        else next((candidate for candidate in projects if candidate.id == args.project_id), None)
    )
    if project is None:
        print(f"error: no project {args.project_id} in store", file=sys.stderr)
        return EXIT_FATAL

    try:
        decision_id = record_human_decision(
            store, project.id, args.page, args.pair, args.text, review_token=args.review_token
        )
    except (ValueError, DecisionAlreadyExists) as exc:
        print(f"error: review decision was not recorded: {exc}", file=sys.stderr)
        return EXIT_PARTIAL
    except KeyError as exc:
        message = exc.args[0] if exc.args else exc
        print(f"error: {message}", file=sys.stderr)
        return EXIT_FATAL

    print(
        f"recorded human decision #{decision_id} for project {project.id} "
        f"page {args.page} pair {args.pair}",
        file=out,
    )
    return EXIT_OK


def _textless_preview(args: argparse.Namespace, out: TextIO) -> int:
    try:
        store = SQLiteStore(StoreLayout(args.store).db_path, read_only=True)
        result = textless_preview(store, args.project_id, args.page)
    except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
        print(f"error: could not prepare textless preview: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(json.dumps(result, ensure_ascii=True, allow_nan=False), file=out)
    return EXIT_OK


def _confirm(args: argparse.Namespace, out: TextIO) -> int:
    """Record that a page has no text, so a textless page is not a guess.

    Deliberately not automatic: the whole point is that a person (or a measured
    ink ratio, in a later stage) states this on the record. ``--reason`` is
    required for the same reason.
    """

    store = _open_store(args.store)
    if store is None:
        print(f"error: no store found at {StoreLayout(args.store).db_path}", file=sys.stderr)
        return EXIT_FATAL

    projects = store.list_projects()
    if not projects:
        print("error: no projects in store", file=sys.stderr)
        return EXIT_FATAL

    if args.confirmation_token is not None:
        if args.project_id is None:
            print("error: --project-id is required with --confirmation-token", file=sys.stderr)
            return EXIT_FATAL
        try:
            confirmation_id = submit_textless_confirmation(
                store,
                args.project_id,
                args.page,
                token=args.confirmation_token,
                kind=args.kind,
                reason=args.reason,
            )
        except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
            print(f"error: confirmation not recorded: {exc}", file=sys.stderr)
            return EXIT_FATAL
        if args.json:
            print(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": confirmation_id,
                        "project_id": args.project_id,
                        "page_index": args.page,
                        "kind": args.kind,
                    }
                ),
                file=out,
            )
        else:
            print(
                f"confirmed page {args.page} as {args.kind} (confirmation #{confirmation_id})",
                file=out,
            )
        return EXIT_OK
    if args.project_id is not None or args.json:
        print("error: --project-id and --json require --confirmation-token", file=sys.stderr)
        return EXIT_FATAL

    project = projects[0]
    reason = args.reason.strip()
    if not reason:
        print("error: --reason must not be empty", file=sys.stderr)
        return EXIT_FATAL
    page_indexes = {page.page_index for page in store.list_pages(project.id)}
    if args.page not in page_indexes:
        print(f"error: no page {args.page} in project {project.id}", file=sys.stderr)
        return EXIT_FATAL

    confirmation_id = store.record_page_confirmation(
        project_id=project.id,
        page_index=args.page,
        kind=args.kind,
        actor="human",
        reason=reason,
    )
    print(
        f"confirmed page {args.page} as {args.kind} (confirmation #{confirmation_id}): {reason}",
        file=out,
    )
    return EXIT_OK


def _parse_modified(value: str) -> datetime:
    text = value.strip()
    if text.endswith(("z", "Z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"invalid ISO 8601 timestamp: {value!r}") from exc
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def register_adjudication_audit_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register the ``adjudication-audit`` CLI subcommand."""

    adj_audit = subparsers.add_parser(
        "adjudication-audit",
        help="Inspect autonomous adjudication scorecard, spot-check samples, or roll back an agent batch.",
    )
    adj_audit.add_argument("--store", type=Path, required=True, help="Project store directory.")
    adj_audit.add_argument("--project-id", type=int, default=None)
    adj_audit.add_argument(
        "--action",
        choices=(
            "scorecard",
            "rollback",
            "spot-check",
            "sample-evidence",
            "record-spot-check",
            "escalations",
            "leases",
            "release-leases",
        ),
        default="scorecard",
    )
    adj_audit.add_argument("--batch-id", type=str, default=None)
    adj_audit.add_argument("--rule-key", type=str, default=None)
    adj_audit.add_argument("--decision-ids", type=str, default=None)
    adj_audit.add_argument("--reason", type=str, default="")
    adj_audit.add_argument("--strategy", type=str, default="stratified_all")
    adj_audit.add_argument("--sample-size", type=int, default=15)
    adj_audit.add_argument("--routing", type=str, default=None)
    adj_audit.add_argument("--limit", type=int, default=100)
    adj_audit.add_argument("--owner-agent", type=str, default=None)
    adj_audit.add_argument("--lease-token", type=str, default=None)
    adj_audit.add_argument("--force-all", action="store_true")
    adj_audit.add_argument("--decision-id", type=int, default=None)
    adj_audit.add_argument(
        "--view-mode",
        choices=("tight_crop", "expanded_context", "full_page"),
        default="tight_crop",
    )
    adj_audit.add_argument(
        "--verdict",
        choices=("confirmed", "corrected", "unresolvable"),
        default=None,
    )
    adj_audit.add_argument("--corrected-text", type=str, default=None)
    adj_audit.add_argument("--notes", type=str, default="")
    adj_audit.add_argument("--dry-run", action="store_true")


def run_adjudication_audit(args: argparse.Namespace, out: TextIO) -> int:
    """Execute the ``adjudication-audit`` CLI subcommand."""

    from scribeforge.mcp_server import ScribeForgeProofreadMCPServer

    server = ScribeForgeProofreadMCPServer(args.store, project_id=args.project_id)
    if args.action == "scorecard":
        res = server.call_tool("scribeforge_adjudication_scorecard", {})
    elif args.action == "spot-check":
        res = server.call_tool(
            "scribeforge_spot_check_sample",
            {"strategy": args.strategy, "sample_size": args.sample_size},
        )
    elif args.action == "sample-evidence":
        if args.decision_id is None:
            print(
                json.dumps(
                    {"error": "--decision-id is required for sample-evidence"},
                    ensure_ascii=False,
                ),
                file=out,
            )
            return EXIT_FATAL
        res = server.call_tool(
            "scribeforge_spot_check_evidence",
            {"decision_id": args.decision_id, "view_mode": args.view_mode},
        )
    elif args.action == "record-spot-check":
        if args.decision_id is None or args.verdict is None:
            print(
                json.dumps(
                    {"error": "--decision-id and --verdict are required for record-spot-check"},
                    ensure_ascii=False,
                ),
                file=out,
            )
            return EXIT_FATAL
        res = server.call_tool(
            "scribeforge_record_spot_check_feedback",
            {
                "decision_id": args.decision_id,
                "human_verdict": args.verdict,
                "corrected_text": args.corrected_text,
                "notes": args.notes,
            },
        )
    elif args.action == "escalations":
        res = server.call_tool(
            "scribeforge_list_escalations",
            {
                "routing": args.routing,
                "limit": args.limit,
            },
        )
    elif args.action == "leases":
        res = server.call_tool("scribeforge_manage_leases", {"action": "list"})
    elif args.action == "release-leases":
        has_owner = bool(args.owner_agent and args.owner_agent.strip())
        has_token = bool(args.lease_token and args.lease_token.strip())
        if not args.force_all and not has_owner and not has_token:
            print(
                json.dumps(
                    {
                        "error": (
                            "specify --owner-agent, --lease-token, or --force-all "
                            "for release-leases"
                        )
                    },
                    ensure_ascii=False,
                ),
                file=out,
            )
            return EXIT_FATAL
        res = server.call_tool(
            "scribeforge_manage_leases",
            {
                "action": "release",
                "owner_agent": args.owner_agent,
                "lease_token": args.lease_token,
                "force_all": bool(args.force_all),
            },
        )
    else:
        parsed_ids: list[int] | None = None
        if args.decision_ids:
            parsed_ids = [
                int(part.strip()) for part in args.decision_ids.split(",") if part.strip()
            ]
        res = server.call_tool(
            "scribeforge_rollback_agent_batch",
            {
                "batch_id": args.batch_id,
                "rule_key": args.rule_key,
                "decision_ids": parsed_ids,
                "reason": args.reason or "desktop user rollback",
                "dry_run": bool(args.dry_run),
            },
        )
    print(res["content"][0]["text"], file=out)
    return EXIT_OK if not res.get("isError") else EXIT_FATAL

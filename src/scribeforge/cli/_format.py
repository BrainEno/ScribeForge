"""Pure display/aggregation helpers split out of the CLI God module (F-001).

These functions format persisted pipeline reports for human- or machine-readable
output. They depend only on domain/pipeline types and the store, never on
argparse state, so they can live outside the command dispatcher.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TextIO

from scribeforge.pipeline.rounds import ProgressReport, RoundReport
from scribeforge.pipeline.structure import StructureReport
from scribeforge.storage.sqlite import SQLiteStore


def _structure_summary(report: StructureReport) -> str:
    """One line an operator can read: where the chapter tree came from."""

    summary = (
        f"pages {len(report.pages)}, labelled {len(report.labelled_pages)}, "
        f"chapters {report.chapters} from {report.chapter_source}"
    )
    if report.toc_entries:
        summary += f" (contents lists {report.toc_entries}, {report.toc_mapped} anchored)"
    if report.blank_pages or report.plate_pages:
        summary += f"; blank {len(report.blank_pages)}, plate {len(report.plate_pages)}"
    return summary


def _print_rounds(out: TextIO, rounds: Sequence[RoundReport]) -> None:
    for report in rounds:
        print(
            f"repair round {report.round_index}: read {len(report.examined)} pair(s), "
            f"resolved {len(report.resolved)}, "
            f"still ambiguous {len(report.still_open)}, "
            f"out of attempts {len(report.skipped)}, "
            f"deferred {len(report.deferred)}, "
            f"decided elsewhere {len(report.already_decided)}",
            file=out,
        )


def _print_progress(out: TextIO, report: ProgressReport) -> None:
    print(
        f"accepted without a person: {report.accepted_automatic} automatic, "
        f"{report.accepted_vlm} by vision model, {report.accepted_human} by a human",
        file=out,
    )
    print(
        f"still open: {report.open_pairs} pair(s), "
        f"{report.open_high_risk} of them high risk, "
        f"{report.open_blocked} a machine may not accept "
        f"(auto-acceptance {report.auto_acceptance:.1%})",
        file=out,
    )


def _rounds_json(rounds: Sequence[RoundReport]) -> list[dict[str, object]]:
    return [
        {
            "round": report.round_index,
            "examined": len(report.examined),
            "resolved": len(report.resolved),
            "still_open": len(report.still_open),
            "skipped": len(report.skipped),
            "deferred": len(report.deferred),
            "already_decided": len(report.already_decided),
        }
        for report in rounds
    ]


def _progress_json(report: ProgressReport) -> dict[str, object]:
    return {
        "pages": report.pages,
        "pairs": report.pairs,
        "accepted_automatic": report.accepted_automatic,
        "accepted_vlm": report.accepted_vlm,
        "accepted_human": report.accepted_human,
        "open_pairs": report.open_pairs,
        "open_high_risk": report.open_high_risk,
        "open_blocked": report.open_blocked,
        "auto_acceptance": round(report.auto_acceptance, 6),
    }


def _project_timing_summary(
    store: SQLiteStore, project_id: int
) -> tuple[float | None, str | None, dict[str, float | None]]:
    """(observed seconds, bottleneck stage, per-engine seconds) for one project.

    Read-only aggregation over persisted latest-attempt job timestamps;
    unmeasured values stay ``None`` instead of being reported as zero.
    """

    from scribeforge.processing_report import build_processing_report

    report = build_processing_report(store, project_id)
    engine_seconds = {item.engine: item.observed_seconds for item in report.engine_timings}
    return report.observed_seconds, report.bottleneck_stage, engine_seconds

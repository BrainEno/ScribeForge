"""Benchmark execution, comparison, trend gating, alignment evaluation, and oracle ceiling CLI handlers."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from scribeforge.benchmark.corpus import (
    CorpusFingerprint,
    fingerprint_corpus,
    validate_corpus,
)
from scribeforge.benchmark.manifest import BenchmarkManifest, load_manifest
from scribeforge.benchmark.metrics import scoring_text
from scribeforge.benchmark.oracle import OracleEngine
from scribeforge.benchmark.pipeline_runner import run_pipeline_benchmark
from scribeforge.benchmark.report import render_report, render_report_json
from scribeforge.benchmark.runner import run_benchmark
from scribeforge.domain.ocr import BoundingBox, PageDirection
from scribeforge.runtime.paths import default_runtime_root

from ._common import (
    _BENCHMARK_BACKENDS,
    _PIPELINE_BACKENDS,
    EXIT_FATAL,
    EXIT_OK,
    BenchmarkEngineFactory,
    _configured_vlm_reviewer,
)


def _verify_corpus_fingerprint(
    manifest_path: Path,
    manifest: BenchmarkManifest,
    root: Path,
    expected: CorpusFingerprint,
) -> bool:
    """Refuse a result if evidence changed after it was measured."""

    try:
        current = fingerprint_corpus(manifest_path, manifest, root)
    except (OSError, ValueError) as exc:
        print(f"error: cannot recheck benchmark corpus: {exc}", file=sys.stderr)
        return False
    if current != expected:
        print(
            "error: benchmark corpus changed while the benchmark was running; "
            "refusing to write a report",
            file=sys.stderr,
        )
        return False
    return True


def _benchmark(args: argparse.Namespace, out: TextIO, factory: BenchmarkEngineFactory) -> int:
    try:
        reviewer = _configured_vlm_reviewer(args, benchmark=True)
    except ValueError as exc:
        print(f"error: VLM configuration: {exc}", file=sys.stderr)
        return EXIT_FATAL

    manifest_path: Path = args.manifest
    if not manifest_path.is_file():
        print(f"error: manifest not found: {manifest_path}", file=sys.stderr)
        return EXIT_FATAL
    try:
        manifest = load_manifest(manifest_path)
    except (KeyError, TypeError, ValueError) as exc:
        print(f"error: invalid manifest: {exc}", file=sys.stderr)
        return EXIT_FATAL

    root: Path = args.root if args.root is not None else manifest_path.parent
    problems = validate_corpus(manifest, root)
    if problems:
        for problem in problems:
            print(f"error: case {problem.case_id}: {problem.problem}", file=sys.stderr)
        return EXIT_FATAL
    try:
        corpus_fingerprint = fingerprint_corpus(manifest_path, manifest, root)
    except (OSError, ValueError) as exc:
        print(f"error: cannot fingerprint benchmark corpus: {exc}", file=sys.stderr)
        return EXIT_FATAL

    if args.oracle_ceiling:
        return _oracle_ceiling(args, out, manifest, root, manifest_path, corpus_fingerprint)

    backends: list[str] = list(args.engine) if args.engine else ["mineru", "paddleocr"]
    if args.include_pipeline and (len(backends) != 2 or set(backends) != set(_PIPELINE_BACKENDS)):
        print(
            "error: --include-pipeline requires both mineru and paddleocr exactly once",
            file=sys.stderr,
        )
        return EXIT_FATAL

    unknown = [backend for backend in backends if backend not in _BENCHMARK_BACKENDS]
    if unknown:
        print(f"error: unknown benchmark engine: {unknown[0]}", file=sys.stderr)
        return EXIT_FATAL

    runtime_root: Path = (
        args.runtime_root if args.runtime_root is not None else default_runtime_root()
    )
    try:
        engines = factory(runtime_root, tuple(backends))
    except Exception as exc:  # noqa: BLE001 - a missing backend must fail as fatal
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
    try:
        reports_list = [run_benchmark(manifest, root, engine) for engine in engines]
        if args.include_pipeline:
            engines_by_name = {engine.name: engine for engine in engines}
            missing = [name for name in ("mineru", "paddleocr") if name not in engines_by_name]
            if missing:
                raise ValueError(
                    "benchmark factory did not provide required backend(s): " + ", ".join(missing)
                )
            reports_list.append(
                run_pipeline_benchmark(
                    manifest,
                    root,
                    engines_by_name["mineru"],
                    engines_by_name["paddleocr"],
                )
            )
            if reviewer is not None:
                reports_list.append(
                    run_pipeline_benchmark(
                        manifest,
                        root,
                        engines_by_name["mineru"],
                        engines_by_name["paddleocr"],
                        reviewer=reviewer,
                    )
                )
        reports = tuple(reports_list)
    except Exception as exc:  # noqa: BLE001 - engine/pipeline failure must fail as fatal
        print(f"error: benchmark run failed: {exc}", file=sys.stderr)
        return EXIT_FATAL

    if not _verify_corpus_fingerprint(manifest_path, manifest, root, corpus_fingerprint):
        return EXIT_FATAL

    report_text = render_report(
        reports,
        corpus=str(manifest_path),
        manifest_sha256=corpus_fingerprint.manifest_sha256,
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        corpus_sha256=corpus_fingerprint.corpus_sha256,
        ground_truth_review_status=manifest.ground_truth_review_status,
        ground_truth_note=manifest.ground_truth_note,
        manifest_license=manifest.license,
    )
    try:
        args.out.write_text(report_text, encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot write report: {exc}", file=sys.stderr)
        return EXIT_FATAL
    want_json = (
        getattr(args, "report_json", None) is not None or getattr(args, "history", None) is not None
    )
    if want_json:
        json_text = render_report_json(
            reports,
            corpus=str(manifest_path),
            manifest_sha256=corpus_fingerprint.manifest_sha256,
            generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            corpus_sha256=corpus_fingerprint.corpus_sha256,
            ground_truth_review_status=manifest.ground_truth_review_status,
            ground_truth_note=manifest.ground_truth_note,
            manifest_license=manifest.license,
        )
        if getattr(args, "report_json", None) is not None:
            try:
                args.report_json.write_text(json_text, encoding="utf-8")
            except OSError as exc:
                print(f"error: cannot write JSON report: {exc}", file=sys.stderr)
                return EXIT_FATAL
        if getattr(args, "history", None) is not None:
            from scribeforge.benchmark.trend import append_history

            try:
                append_history(args.history, json.loads(json_text))
            except (OSError, ValueError) as exc:
                print(f"error: cannot append to history: {exc}", file=sys.stderr)
                return EXIT_FATAL

    print(
        f"wrote benchmark report for {len(reports)} variant(s) to {args.out}",
        file=out,
    )
    return EXIT_OK


def _benchmark_compare(args: argparse.Namespace, out: TextIO) -> int:
    """Compare two benchmark report JSONs; exit 3 on gated regression (#62/#68/#90)."""

    from scribeforge.benchmark.regression import (
        RegressionError,
        RegressionThresholds,
        compare_payloads,
        load_report_json,
        regression_json,
        render_regression_markdown,
    )

    try:
        thresholds = RegressionThresholds(
            cer_pp=args.cer_pp, wer_pp=args.wer_pp, reading_order_pp=args.ro_pp
        )
        baseline = load_report_json(args.baseline)
        current = load_report_json(args.current)
    except (RegressionError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL

    report = compare_payloads(baseline, current)
    text = (
        regression_json(report, thresholds)
        if args.json
        else render_regression_markdown(report, thresholds)
    )
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    else:
        out.write(text)
    failures = report.gate_failures(thresholds)
    print(
        f"benchmark-compare: gate {'FAIL' if failures else 'PASS'} "
        f"({len(failures)} regression(s) beyond threshold)",
        file=out,
    )
    if args.fail_on_regression and failures:
        return 3
    return EXIT_OK


def _benchmark_trend(args: argparse.Namespace, out: TextIO) -> int:
    """Render metric trends over a benchmark history; exit 3 on degrading trend."""

    from scribeforge.benchmark.trend import (
        DEFAULT_METRICS,
        HistoryError,
        analyze_series,
        extract_series,
        load_history,
        render_trend_markdown,
        trend_json,
    )

    try:
        history = load_history(args.history)
    except HistoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
    if args.window < 1:
        print("error: --window must be >= 1", file=sys.stderr)
        return EXIT_FATAL
    if args.max_adverse_pp < 0:
        print("error: --max-adverse-pp must be non-negative", file=sys.stderr)
        return EXIT_FATAL

    engines = args.engine or sorted({v.get("engine") for p in history for v in p["variants"]})
    metrics = args.metric or list(DEFAULT_METRICS)
    analyses = [
        analyze_series(
            extract_series(history, engine=engine, scope=args.scope, metric=metric),
            window=args.window,
            max_adverse_pp=args.max_adverse_pp,
        )
        for engine in engines
        for metric in metrics
    ]
    text = (
        trend_json(
            analyses,
            history=str(args.history),
            run_count=len(history),
            window=args.window,
            max_adverse_pp=args.max_adverse_pp,
        )
        if args.json
        else render_trend_markdown(
            analyses,
            history=str(args.history),
            run_count=len(history),
            window=args.window,
            max_adverse_pp=args.max_adverse_pp,
        )
    )
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    else:
        out.write(text)
    degrading = [a for a in analyses if a.gate_fail]
    print(
        f"benchmark-trend: {len(analyses)} series over {len(history)} run(s); "
        f"{'FAIL' if degrading else 'PASS'} ({len(degrading)} degrading beyond threshold)",
        file=out,
    )
    if args.fail_on_trend and degrading:
        return 3
    return EXIT_OK


def _alignment_eval(args: argparse.Namespace, out: TextIO) -> int:
    """Report #79 alignment accuracy on hand-labelled layout fixtures.

    This is a regression/acceptance artifact over synthetic labelled pages, not
    an OCR accuracy measurement: no model is run and no real scan is read.
    """

    from scribeforge.domain.alignment_eval import (
        evaluate_alignment_samples,
        load_alignment_samples,
        render_alignment_report,
    )

    try:
        samples = load_alignment_samples(args.fixtures)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: cannot load alignment fixtures: {exc}", file=sys.stderr)
        return EXIT_FATAL

    evaluation = evaluate_alignment_samples(samples)
    totals = evaluation.totals
    if args.json:
        payload = {
            "sample_count": len(evaluation.samples),
            "samples": [
                {
                    "name": item.name,
                    "true_positive": item.true_positive,
                    "false_positive": item.false_positive,
                    "false_negative": item.false_negative,
                    "precision": item.precision,
                    "recall": item.recall,
                    "f1": item.f1,
                    "reading_order_errors": item.reading_order_errors,
                    "cross_column_errors": item.cross_column_errors,
                    "unresolved_ambiguities": item.unresolved_ambiguities,
                    "one_to_many": item.one_to_many,
                    "many_to_one": item.many_to_one,
                    "review_candidates": item.review_candidates,
                }
                for item in evaluation.samples
            ],
            "totals": {
                "true_positive": totals.true_positive,
                "false_positive": totals.false_positive,
                "false_negative": totals.false_negative,
                "precision": totals.precision,
                "recall": totals.recall,
                "f1": totals.f1,
                "reading_order_errors": totals.reading_order_errors,
                "cross_column_errors": totals.cross_column_errors,
                "unresolved_ambiguities": totals.unresolved_ambiguities,
                "one_to_many": totals.one_to_many,
                "many_to_one": totals.many_to_one,
                "review_candidates": totals.review_candidates,
            },
        }
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True), file=out)
    else:
        report = render_alignment_report(evaluation)
        if args.out is not None:
            try:
                args.out.write_text(report, encoding="utf-8")
            except OSError as exc:
                print(f"error: cannot write report: {exc}", file=sys.stderr)
                return EXIT_FATAL
        else:
            print(report, file=out)
    summary = (
        "alignment evaluation: "
        f"precision={totals.precision:.4f} recall={totals.recall:.4f} f1={totals.f1:.4f} "
        f"order_errors={totals.reading_order_errors} "
        f"cross_column={totals.cross_column_errors} "
        f"ambiguities={totals.unresolved_ambiguities} review_queue={totals.review_candidates}"
    )
    # In --json mode stdout must stay pure machine-readable JSON.
    print(summary, file=sys.stderr if args.json else out)
    return EXIT_OK


def _oracle_ceiling(
    args: argparse.Namespace,
    out: TextIO,
    manifest: BenchmarkManifest,
    root: Path,
    manifest_path: Path,
    corpus_fingerprint: CorpusFingerprint,
) -> int:
    """Score the pipeline with recognition error forced to zero.

    Two identical oracle engines agree on every pair, so nothing is left
    unresolved and the only error left in the report is what the pipeline itself
    removes or reorders. Reported as a ceiling so it cannot be mistaken for an
    accuracy figure.
    """

    if args.engine:
        print(
            "error: --oracle-ceiling cannot be combined with --engine",
            file=sys.stderr,
        )
        return EXIT_FATAL

    primary = OracleEngine("oracle")
    secondary = OracleEngine("oracle")
    reference_layout: dict[str, tuple[BoundingBox, ...]] = {}
    for case in manifest.cases:
        image = (root / case.image).resolve()
        text = (root / case.ground_truth).read_text(encoding="utf-8")
        direction = (
            PageDirection(case.direction)
            if case.direction is not None
            else PageDirection.HORIZONTAL_LR
        )
        primary.register(image, text, direction=direction)
        secondary.register(image, text, direction=direction)
        # Declare the reference geometry so the report can separate spatial
        # missing/extra lines from strict text-based LCS counts. The boxes are
        # aligned with the same scored text the runner computes.
        reference_layout[case.id] = primary.boxes_for_text(scoring_text(text), direction=direction)

    try:
        reports = [
            run_benchmark(manifest, root, primary, reference_layout=reference_layout),
            run_pipeline_benchmark(manifest, root, primary, secondary, label="oracle-ceiling"),
        ]
    except Exception as exc:  # noqa: BLE001 - a harness failure must fail loudly
        print(f"error: oracle ceiling failed: {exc}", file=sys.stderr)
        return EXIT_FATAL

    if not _verify_corpus_fingerprint(manifest_path, manifest, root, corpus_fingerprint):
        return EXIT_FATAL

    report_text = render_report(
        reports,
        corpus=str(manifest_path),
        manifest_sha256=corpus_fingerprint.manifest_sha256,
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        corpus_sha256=corpus_fingerprint.corpus_sha256,
        ground_truth_review_status=manifest.ground_truth_review_status,
        ground_truth_note=manifest.ground_truth_note,
        manifest_license=manifest.license,
    )
    try:
        args.out.write_text(report_text, encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot write report: {exc}", file=sys.stderr)
        return EXIT_FATAL
    if getattr(args, "report_json", None) is not None:
        json_text = render_report_json(
            reports,
            corpus=str(manifest_path),
            manifest_sha256=corpus_fingerprint.manifest_sha256,
            generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            corpus_sha256=corpus_fingerprint.corpus_sha256,
            ground_truth_review_status=manifest.ground_truth_review_status,
            ground_truth_note=manifest.ground_truth_note,
            manifest_license=manifest.license,
        )
        try:
            args.report_json.write_text(json_text, encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write JSON report: {exc}", file=sys.stderr)
            return EXIT_FATAL

    print(f"wrote oracle ceiling report to {args.out}", file=out)
    return EXIT_OK

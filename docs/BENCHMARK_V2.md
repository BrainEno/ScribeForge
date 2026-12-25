# ScribeForge Benchmark 2.0 — Quality, Performance & Stability Suite

Benchmark 2.0 provides a unified, commit-comparable evaluation framework across **six dimensions** and **three execution tiers**, built directly on top of ScribeForge's existing OCR metrics, SQLite storage, EPUB 3 auditor, and persistent worker architecture.

## 1. Six Evaluation Dimensions

| Dimension | Module | Core Metrics |
| :--- | :--- | :--- |
| **A. OCR Accuracy** | `evaluate_ocr_accuracy` | Separates `processing_success_rate` from `text_recognition_accuracy` (`1 - CER`) and `document_structure_accuracy`; tracks CER, `worst_sample_cer`, language-aware WER (CJK character/token vs. Latin whitespace tokenization), `char_omission_rate`, `punctuation_error_rate`, `paragraph_completeness`, `reading_order_accuracy`, `prediction_source`, and `missing_prediction_count`. |
| **B. Document Structure** | `evaluate_document_structure` | Headings F1, chapter hierarchy accuracy, paragraph segmentation F1, headers/footers F1, footnotes F1, tables F1, figures F1, cross-page paragraphs F1, multi-column reading order accuracy. Uses globally sorted 1-to-1 greedy fuzzy matching and returns `None` (never `1.0`) when both GT and predictions are empty. |
| **C. Proofing & Risk Control** | `evaluate_proofing_risk` | `auto_accept_accuracy`, `high_risk_error_recall`, dual false acceptance rates (`false_acceptance_rate_of_auto_accepted` and `false_acceptance_rate_of_all_items`), `human_review_ratio`, `human_review_per_1k_chars`, `forbid_machine_accept_reliability`, zero-denominator `None` safety, and anti-gaming warnings. |
| **D. EPUB Export Quality** | `evaluate_epub_quality` | Official EPUBCheck 5.4.0 integration, `EpubQualityAuditor` structural score, TOC `href` target validation, image integrity, special-character retention, footnote link resolution, XHTML/CSS validity, `content_quality_ok`, text consistency vs reference, and repeatable-export hash determinism. |
| **E. Performance & Resources** | `evaluate_performance_from_telemetry` / `aggregate_repeated_performance` | Cold start, warm P50/P95/P99 latency, `warm_page_stdev_seconds`, `warm_page_iqr_seconds`, stage breakdown, peak RAM/VRAM, GPU utilization, live cross-platform OS worker detection (`inspect_live_scribeforge_processes`), tri-state `resource_release_status` / `vram_release_status` (`verified` / `failed` / `not_measured`), and `effective_runs`. |
| **F. Stability & Recovery** | `run_stability_recovery_suite` | Automated checks for interrupt/resume idempotency, worker crash recovery & cleanup, SQLite write failure, model init failure, duplicate import idempotency, duplicate export determinism, low disk space guard, and multi-task isolation. |

## 2. Three Execution Tiers & Evaluation Modes

All three tiers emit `schema_version = 3` JSON reports (`BenchmarkV2Report`, with automatic migration from legacy `schema_version = 2` via `migrate_report_dict`) and append cleanly to JSONL history:

- **Evaluation Modes (`evaluation_mode`)**:
  - `real_predictions`: Real OCR engine outputs (`is_real_model_accuracy = true`). Required by default for `level3_quality`.
  - `oracle_self_check`: Explicit evaluator/fixture self-check using Ground Truth as input (`is_real_model_accuracy = false`). Used by `level1_ci` and only allowed in `level3_quality` when `--evaluation-mode oracle_self_check` is explicitly passed.
  - `simulated_predictions`: Controlled synthetic predictions (`is_real_model_accuracy = false`).
- **Level 1 — CI Regression Benchmark (`level1_ci`)**: Runs on CPU-only GitHub Actions runners (`benchmark-v2-ci` job in `.github/workflows/ci.yml`) with Java 17 + EPUBCheck 5.4.0. Validates PDF fixture authenticity, canonical dataset fingerprint, deterministic evaluator invariants, proofing anti-gaming rules, EPUBCheck positive/negative controls, live OS worker cleanup, and all 8 stability/recovery scenarios.
- **Level 2 — Hardware Benchmark (`level2_hardware`)**: Runs locally on real GPU hardware or imports verified telemetry directories (`*.events.jsonl` + `metrics.csv`). Historical telemetry defaults `resource_release_status` and `vram_release_status` to `not_measured` unless `--probe-live-resources` is executed on the live host.
- **Level 3 — Quality Benchmark (`level3_quality`)**: Scores real engine predictions in `--predictions-dir` against human-verified Ground Truth text, structure JSON, proofing decisions, and exported EPUBs. Refuses to run without `--predictions-dir` in `real_predictions` mode and explicitly flags any missing sample predictions (`status="missing"`, `incomplete_predictions=true`).

## 3. Dataset Governance, Fixture Authenticity & Comparability Rules

- **No OCR-as-Ground-Truth**: `dataset.py` rejects `ocr-engine-output`, `mineru-output`, `paddleocr-output`, and `auto-generated-ocr` as `ground_truth_origin`.
- **Visible PDF Fixture Authenticity**: `validate_sample_fixture_authenticity()` parses every PDF with `pypdfium2` to verify page counts, page dimensions, visible text alignment with Ground Truth, true multi-page cross-page paragraphs (`>= 2` pages), and physical two-column bounding-box separation.
- **Canonical Dataset Fingerprint**: `compute_dataset_fingerprint()` hashes all evaluation-affecting fields (`dataset_id`, `version`, per-sample SHA-256s, page ranges, language, direction, document type, `quality_targets`, and canonicalized GT structure JSON) while excluding descriptive `description`/`notes` and remaining invariant to JSON key ordering and host paths.
- **Comparability Lock & Repeated-Run Gate**: `benchmark-v2-compare` requires matching `level`, `evaluation_mode`, `dataset_sha256`, `model_hashes`, `engine_versions`, `workers`, `engine_profile`, and full `hardware.fingerprint()` (OS + CPU + RAM + GPU + driver + runtime packages). Any performance improvement claim requires `effective_runs >= 3` on both runs and low inter-run dispersion; single-run comparisons are routed to `insufficient_evidence`.
- **Separate Verdict Buckets**: Comparisons report `quality_regressions`, `performance_improvements`, `resource_changes`, `quality_cost_tradeoffs`, and `insufficient_evidence` separately.

## 4. Comparison Scope & Non-Claims (Level 1 vs. Level 2 vs. Level 3)

Benchmark 2.0 explicitly separates what each tier can and **cannot** prove:

| Tier | What Comparison Proves | What Comparison CANNOT Prove |
| :--- | :--- | :--- |
| **Level 1 (`level1_ci`)** | Deterministic dataset & PDF fixture authenticity, EPUBCheck 5.4.0 positive/negative controls, stability & recovery scenarios, and evaluator contract regressions. | **Cannot prove real OCR model accuracy has not regressed.** `ocr_accuracy` and `structure` remain `not_measured` (`is_real_model_accuracy = false`, `real_ocr_accuracy_measured = false`). |
| **Level 2 (`level2_hardware`)** | Real latency (`cold_start`, `warm_page_p50/p95/p99`) and RAM/VRAM/GPU telemetry regressions under identical hardware, driver, workers, and engine profile (`>= 3` repeated runs for perf claims). | Does not measure real OCR text or structure accuracy (`ocr_accuracy = not_measured`). |
| **Level 3 (`level3_quality`, `real_predictions`)** | Real OCR engine text and structure accuracy (`CER`, `WER`, `worst_sample_cer`, heading/footnote/table/multicolumn F1) against human-verified Ground Truth. | Non-real modes (`oracle_self_check` and `simulated_predictions`) are **strictly forbidden** from serving as a real OCR model accuracy baseline. |

## 5. Main Branch Baseline Bootstrap & Fail-Closed PR Enforcement

- **Fail-Closed PR Gate**: In `.github/workflows/ci.yml`, `pull_request` runs **never** pass `--allow-missing-baseline` and never mask comparison or API failures with `continue-on-error` or `|| true`.
- **Distinct Exit Codes (`scribeforge.benchmark.v2.ci_baseline`)**:
  - `0`: Newest successful `CI` run on `main` (sorted newest-first by `createdAt`, then `databaseId`) with a non-expired `benchmark-v2-main-baseline` artifact was downloaded and passed strict `verify_baseline_artifact_manifest` checks (`branch == "main"`, `git_commit_sha == run.headSha`, `level == "level1_ci"`, `benchmark_schema_version == SCHEMA_VERSION`, and full top-level vs embedded-report provenance consistency).
  - `5` (`baseline_not_established`): Scanned successful `main` runs genuinely contain zero non-expired `benchmark-v2-main-baseline` artifacts. CI still writes and uploads `benchmark-v2-comparison.json` / `benchmark-v2-comparison.md` and fails with exit code `5`.
  - `6` (`BaselineDiscoveryInfraError`): GitHub API query, auth/permissions, or `gh run download` failed. Fails immediately without disguising the infrastructure error as a missing baseline.
  - `2` (`BaselineArtifactValidationError`): The newest `main` baseline artifact is missing its manifest, corrupted, has wrong types/missing fields, or mismatches expected `main` branch, `headSha`, `level`, or `schema_version`. Fails immediately without falling back to an older baseline.
- **Bootstrap Closure Procedure (Integration Branch -> `main` -> PRs)**:
  1. **Integrate PR into integration branch** (e.g., PR #305 -> `feat/commercial-maturity-v2-desktop-pipeline-export-ux`). While `main` has no baseline yet, PR CI honestly fails with exit code `5` (`baseline_not_established`) and emits a notice when `base_ref != main`; feature branches can **never** publish `benchmark-v2-main-baseline` (manual `workflow_dispatch` on non-`main` branches is explicitly rejected).
  2. **Promote to `main` & Establish First Baseline**: Merge the integration branch into `main` (triggering `CI` on `push` to `refs/heads/main`), **or** manually run `Actions -> CI -> Run workflow` (`workflow_dispatch`) on branch `main`. The job runs `--baseline-establishment`, verifies full manifest provenance against `GITHUB_SHA`, and uploads `benchmark-v2-main-baseline` (90-day retention).
  3. **Normal PR Regression Loop**: All subsequent PRs (whether targeting `main` or an integration branch) automatically fetch the newest verified `main` baseline and run fail-closed regression comparisons.
  4. **90-Day Artifact Expiration Recovery**: If all `main` baseline artifacts expire after 90 days, trigger `Actions -> CI -> Run workflow` (`workflow_dispatch`) on `refs/heads/main` to publish a fresh verified baseline without relaxing PR gates.
- **CI Job Conclusion Policy**: Only a GitHub Actions job conclusion of `success` counts as passing (`is_ci_job_passing`). `cancelled`, `skipped`, `pending`, `neutral`, `timed_out`, and `failure` are **never** treated as `passed`.

## 6. CLI Usage

```bash
# Validate Benchmark 2.0 core dataset (including pypdfium2 fixture authenticity)
scribeforge benchmark-v2-dataset --validate benchmark/v2/dataset.json

# Scaffold a new human-verified sample (never fabricates ground truth)
scribeforge benchmark-v2-dataset --init-sample my-book-001 --source path/to/book.pdf --out-dir benchmark/v2/samples --document-type modern-novel

# Run Level 1 CI Regression Benchmark
scribeforge benchmark-v2-run --level level1_ci --dataset benchmark/v2/dataset.json --baseline-establishment --out-json out/l1.json --out-md out/l1.md --history out/history.jsonl

# Run Level 2 Hardware Benchmark from a local telemetry directory (historical -> not_measured unless --probe-live-resources)
scribeforge benchmark-v2-run --level level2_hardware --telemetry-dir E:\ScribeForge-bench-persistent-20261225 --dataset-id v-562p --dataset-sha256 <sha256> --out-json out/l2.json --out-md out/l2.md

# Run Level 3 Real Quality Benchmark (requires --predictions-dir in default real_predictions mode)
scribeforge benchmark-v2-run --level level3_quality --dataset benchmark/v2/dataset.json --predictions-dir out/predictions --probe-live-resources --out-json out/l3.json --out-md out/l3.md

# Compare two commits with strict comparability and regression checks
scribeforge benchmark-v2-compare baseline.json current.json --fail-on-incomparable --fail-on-regression
```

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

To cleanly separate **controlled baseline establishment** from **daily PR regression enforcement**, Benchmark 2.0 uses a two-workflow architecture:

1. **Dedicated Main Baseline Bootstrap Workflow (`.github/workflows/benchmark-v2-bootstrap.yml`, `name: Benchmark 2.0 Main Baseline Bootstrap`)**:
   - **Sole official publisher** of the `benchmark-v2-main-baseline` artifact (90-day retention).
   - Triggered only on `push` to `refs/heads/main` or manual `workflow_dispatch` on `refs/heads/main` (optional inputs: `target_commit_sha` to pin an exact 40-char hex `main` commit and `bootstrap_reason` allowlisted for audit logs).
   - **Shell Injection Hardening**: Zero `${{ ... }}` expressions appear inside any `run:` block in either `benchmark-v2-bootstrap.yml` or `ci.yml`. All external/user-controlled inputs (`target_commit_sha`, `bootstrap_reason`, `github.ref_name`, `github.base_ref`, `github.head_ref`, `github.repository`) are passed strictly via `env:` and validated before use (40-char hex SHA regex, allowlist check, safe branch/repo slug validation).
   - **Governance & Protection Separation**:
     - *Workflow-code protections (active today)*: Enforces `GITHUB_REF == refs/heads/main`, validates 40-char hex `GITHUB_SHA` and optional `target_commit_sha == GITHUB_SHA`, validates `bootstrap_reason` allowlist, verifies manifest provenance via `verify_baseline_artifact_manifest()`, and emits `benchmark-v2-bootstrap-record.json`.
     - *GitHub Environment protections (`environment: benchmark-v2-main-baseline`, **not yet configured in repository settings**)*: As verified via `gh api repos/BrainEno/ScribeForge/environments`, no GitHub Environments, Required Reviewers, or Deployment Branch Policies are currently configured. Even without Environment rules configured, workflow code still strictly blocks non-`main` branches from publishing `benchmark-v2-main-baseline`.
     - *Optional admin setup (recommended before merging to `main`)*: In GitHub **Settings -> Environments**, create `benchmark-v2-main-baseline`, enable **Required reviewers**, and set **Deployment branches and tags** to Selected branches -> `main`. Verify with `gh api repos/BrainEno/ScribeForge/environments/benchmark-v2-main-baseline`.
2. **Daily PR Regression Gate (`.github/workflows/ci.yml`, `benchmark-v2-ci` job)**:
   - **Never** uploads `benchmark-v2-main-baseline`, **never** passes `--allow-missing-baseline`, and **never** masks comparison or API failures with `continue-on-error` or `|| true`.
   - Emits an auditable `benchmark-v2-gate-status.json` artifact on every run with one of six explicit `gate_state` values:
     - `passed` (`exit 0`): Verified `main` baseline downloaded, provenance-checked, and compared with zero regressions.
     - `not_applicable` (`exit 0`): Non-PR event (e.g., `push` to `main`) where PR regression comparison does not apply.
     - `baseline_not_established` (`exit 5`, fail-closed): Distinguishes `unregistered_bootstrap_workflow` (strictly scoped transition state `transition_state = "initial_bootstrap_pending"`, `can_pass_pr_gate = false`, automatically impossible once `benchmark-v2-bootstrap.yml` is registered on `main`), `bootstrap_workflow_no_successful_runs`, `no_baseline_artifact`, and `baseline_artifacts_expired`.
     - `infrastructure_error` (`exit 6`, fail-closed): GitHub API (`403`/`404`/`5xx`), auth/permissions, or `gh run download` error.
     - `artifact_validation_error` (`exit 2`, fail-closed): Missing manifest, corrupted JSON, schema mismatch, or SHA/branch provenance mismatch on the newest baseline artifact (never falls back to an older baseline).
     - `regression` (`exit 3`/`4`, fail-closed): Detected quality/stability regression or incomparable run.
- **Distinct Exit Codes (`scribeforge.benchmark.v2.ci_baseline`)**:
  - `0`: Newest successful `main` run with a non-expired `benchmark-v2-main-baseline` artifact was downloaded and passed strict `verify_baseline_artifact_manifest` checks (`branch == "main"`, `git_commit_sha == run.headSha`, `level == "level1_ci"`, `benchmark_schema_version == SCHEMA_VERSION`, and full top-level vs embedded-report provenance consistency).
  - `5` (`baseline_not_established`): Scanned successful `main` runs genuinely contain zero non-expired `benchmark-v2-main-baseline` artifacts. CI still writes and uploads `benchmark-v2-comparison.json` / `benchmark-v2-comparison.md` and fails with exit code `5`.
  - `6` (`BaselineDiscoveryInfraError`): GitHub API query, auth/permissions, or `gh run download` failed. Fails immediately without disguising the infrastructure error as a missing baseline.
  - `2` (`BaselineArtifactValidationError`): The newest `main` baseline artifact is missing its manifest, corrupted, has wrong types/missing fields, or mismatches expected `main` branch, `headSha`, `level`, or `schema_version`. Fails immediately without falling back to an older baseline.
- **Exact Bootstrap Deadlock Resolution, Two-Phase Branch Protection & Admin Promotion Protocol**:
  - **Why a Deadlock Can Occur**: If a repository administrator adds `Benchmark 2.0 Level 1 CI Gate` to `main`'s Required Status Checks *before* `.github/workflows/benchmark-v2-bootstrap.yml` is merged into `main` and publishes the first canonical `benchmark-v2-main-baseline`, then the promotion PR to `main` will fail closed with exit code `5` (`baseline_not_established`), creating a circular dependency. Benchmark 2.0 resolves this **without ever weakening fail-closed PR enforcement** (no `--allow-missing-baseline`, no `continue-on-error`, no `|| true`, and no treating `baseline_not_established` as `passed`) by separating the lifecycle into **four explicit stages** recorded in `benchmark-v2-gate-status.json` (`lifecycle_stage`, `branch_protection_phase`, `admin_intervention_required`, `can_publish_main_baseline`, `promotion_protocol`):
    1. **`ordinary_pr_pre_bootstrap`** (PR -> non-`main` integration branch, e.g., PR #305 -> `feat/commercial-maturity-v2-desktop-pipeline-export-ux`): `gate_state = "baseline_not_established"`, `transition_state = "initial_bootstrap_pending"`, `exit_code = 5`, `can_pass_pr_gate = false`, `can_publish_main_baseline = false`. Feature/integration branches can **never** publish or masquerade as `main` baseline. All other CI checks (`core`, `Python 3.14` Linux/Windows, `package`, `flutter-desktop`) must pass before merging PR #305 into the integration branch.
    2. **`integration_promotion_to_main`** (Integration branch PR -> `main` while `main` has no baseline yet): `gate_state = "baseline_not_established"`, `branch_protection_phase = "phase_1_pre_bootstrap_do_not_require_gate_yet"`, `admin_intervention_required = true`, `can_pass_pr_gate = false`. Under **Two-Phase Branch Protection**:
       - **Phase 1 (Pre-Bootstrap)**: Keep `Benchmark 2.0 Level 1 CI Gate` **out** of `main`'s Required Status Checks during this one-time promotion PR, while keeping `core`, `Python 3.14.4 core compatibility`, `Windows/macOS Desktop Package`, and `Flutter Desktop` green. (If an admin prematurely required `Benchmark 2.0 Level 1 CI Gate` on `main`, use an explicit, auditable **admin break-glass merge** only after verifying that the sole failure is exit code `5` with `baseline_reason == "unregistered_bootstrap_workflow"` and `transition_state == "initial_bootstrap_pending"` in `benchmark-v2-gate-status.json`.)
       - Currently verified via live GitHub API: `BrainEno/ScribeForge` has **no** Branch Protection (`404`), **no** Rulesets (`[]`), and **no** GitHub Environments (`total_count: 0`) on `main`, so Phase 1 promotion is unblocked today.
    3. **`first_main_bootstrap`** (Push/merge to `refs/heads/main`): Merging the integration branch into `main` registers `.github/workflows/benchmark-v2-bootstrap.yml` and automatically triggers `Benchmark 2.0 Main Baseline Bootstrap` on `refs/heads/main` (minimal permissions: `contents: read` only). It runs dataset validation, unit tests, EPUBCheck 5.4.0 positive/negative controls, generates and verifies `benchmark-v2-baseline-manifest.json` + `benchmark-v2-bootstrap-record.json` (verifying regular non-symlink files <= 10 MiB), and uploads `benchmark-v2-main-baseline` (90-day retention).
    4. **`normal_pr_post_bootstrap`** (Steady-state PRs after first verified `main` baseline exists): As soon as `Benchmark 2.0 Main Baseline Bootstrap` completes with `conclusion == "success"` on `refs/heads/main` and publishes a valid, non-expired `benchmark-v2-main-baseline`, `initial_bootstrap_pending` becomes unreachable and every PR (targeting `main` or any integration branch) automatically restores the full six-state fail-closed regression gate (`passed` / `regression` / `artifact_validation_error` / `infrastructure_error` / `baseline_not_established`). At this point, the admin activates **Phase 2 Branch Protection**: add `Benchmark 2.0 Level 1 CI Gate` to `main`'s Required Status Checks.
  - **GitHub Environment Required Reviewers Setup (Recommended Admin Configuration)**:
    - *Current status*: **Not configured** (`gh api repos/BrainEno/ScribeForge/environments` returns `total_count: 0`). Workflow code enforces `refs/heads/main` + 40-char SHA + allowlisted `bootstrap_reason` independently, but Environment-level approval is inactive until an admin configures it.
    - *Setup steps*: In GitHub **Settings -> Environments -> New environment**, create `benchmark-v2-main-baseline`, enable **Required reviewers** (add repository maintainers), and set **Deployment branches and tags -> Selected branches -> `main`**.
    - *Verification*: `gh api repos/BrainEno/ScribeForge/environments/benchmark-v2-main-baseline` must list `protection_rules` with `required_reviewers` and `branch_policy` restricted to `main`.
  - **Failure Recovery if First Baseline Establishment Fails**:
    - If the first `Benchmark 2.0 Main Baseline Bootstrap` run on `refs/heads/main` fails, `benchmark-v2-main-baseline` is **not** published. Subsequent PRs stay fail-closed with `baseline_reason = "bootstrap_workflow_no_successful_runs"` (exit `5`).
    - Recovery: diagnose the failed `refs/heads/main` run log, fix the issue on a PR/hotfix branch, merge to `main` under Phase 1, and either let the `push` to `main` re-run `Benchmark 2.0 Main Baseline Bootstrap` or manually dispatch `workflow_dispatch` on `refs/heads/main` with `target_commit_sha=<40-char main HEAD>` and `bootstrap_reason=initial-bootstrap`. Only move to Phase 2 Required Status Checks after `benchmark-v2-main-baseline` is verified on `main`.
  - **When Admin Intervention Is Required vs. Automatic**:

| Scenario | Gate State / Exit Code | Admin Intervention Required? | Required Action |
| :--- | :--- | :--- | :--- |
| Pre-bootstrap PR to integration branch or `main` (`unregistered_bootstrap_workflow`) | `baseline_not_established` (exit `5`) | **Yes (one-time)** | Merge under Phase 1 (or auditable break-glass), promote integration branch to `main`, then activate Phase 2 after first `main` baseline succeeds. |
| Bootstrap registered on `main` with 0 successful runs or first run failed | `baseline_not_established` (exit `5`) | **Yes** | Fix root cause on `main` and re-run `Benchmark 2.0 Main Baseline Bootstrap` on `refs/heads/main`. |
| All `main` baseline artifacts expired (>90 days) | `baseline_not_established` (exit `5`) | **Yes** | Dispatch `Benchmark 2.0 Main Baseline Bootstrap` on `refs/heads/main` (`bootstrap_reason=artifact-expired`). |
| Corrupted manifest, symlink/oversized artifact, or SHA/branch mismatch | `artifact_validation_error` (exit `2`) | **Yes** | Inspect compromised `main` run; never fall back to an older baseline; republish a clean `main` baseline via Bootstrap workflow. |
| GitHub API `403`/`404`/`5xx` or artifact download failure | `infrastructure_error` (exit `6`) | **No (retry / check token)** | Re-run the CI job or check GitHub Actions service/token permissions; never disguised as missing baseline. |
| Verified `main` baseline exists, PR introduces regression | `regression` (exit `3`/`4`) | **No (author fixes PR)** | Author resolves regression or updates PR; Phase 2 gate blocks merge automatically. |
| Verified `main` baseline exists, PR passes all checks | `passed` (exit `0`) | **No** | Automatic green gate (`lifecycle_stage = normal_pr_post_bootstrap`). |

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

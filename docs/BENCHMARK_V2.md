# ScribeForge Benchmark 2.0 — Quality, Performance & Stability Suite

Benchmark 2.0 provides a unified, commit-comparable evaluation framework across **six dimensions** and **three execution tiers**, built directly on top of ScribeForge's existing OCR metrics, SQLite storage, EPUB 3 auditor, and persistent worker architecture.

## 1. Six Evaluation Dimensions

| Dimension | Module | Core Metrics |
| :--- | :--- | :--- |
| **A. OCR Accuracy** | `evaluate_ocr_accuracy` | Separates `processing_success_rate` from `text_recognition_accuracy` (`1 - CER`) and `document_structure_accuracy`; tracks CER, WER (language-aware), `char_omission_rate`, `punctuation_error_rate`, `paragraph_completeness`, `reading_order_accuracy`. |
| **B. Document Structure** | `evaluate_document_structure` | Headings F1, chapter hierarchy accuracy, paragraph segmentation F1, headers/footers F1, footnotes F1, tables F1, figures F1, cross-page paragraphs F1, multi-column reading order accuracy. |
| **C. Proofing & Risk Control** | `evaluate_proofing_risk` | `auto_accept_accuracy`, `high_risk_error_recall`, `false_acceptance_rate`, `human_review_ratio`, `human_review_per_1k_chars`, `forbid_machine_accept_reliability`, plus anti-gaming warning if thresholds are lowered at the expense of FAR or forbidden-rule safety. |
| **D. EPUB Export Quality** | `evaluate_epub_quality` | Optional official EPUBCheck integration, `EpubQualityAuditor` structural score, TOC/chapter match, image integrity, special-character retention, footnote link resolution, XHTML/CSS validity, text consistency vs reference, and repeatable-export hash determinism. |
| **E. Performance & Resources** | `evaluate_performance_from_telemetry` / `aggregate_repeated_performance` | Cold start, warm P50/P95/P99 latency, stage breakdown, peak RAM/VRAM, GPU utilization, leftover worker verification, and `single` vs `repeated` run distinction. |
| **F. Stability & Recovery** | `run_stability_recovery_suite` | Automated checks for interrupt/resume idempotency, worker crash recovery & cleanup, SQLite write failure, model init failure, duplicate import idempotency, duplicate export determinism, low disk space guard, and multi-task isolation. |

## 2. Three Execution Tiers

All three tiers emit the same `schema_version = 2` JSON report (`BenchmarkV2Report`) and append cleanly to JSONL history:

1. **Level 1 — CI Regression Benchmark (`level1_ci`)**: Runs in seconds on CPU-only CI runners without GPU or heavy models. Validates dataset SHA-256, deterministic evaluator invariants, proofing/risk anti-gaming rules, repeatable EPUB export, and all 8 stability/recovery scenarios.
2. **Level 2 — Hardware Benchmark (`level2_hardware`)**: Runs locally on real GPU hardware (e.g., 24 GB RAM + RTX 5080 16 GB VRAM) or ingests verified local telemetry directories (`*.events.jsonl` + `metrics.csv`), recording RAM/VRAM peaks and resource release.
3. **Level 3 — Quality Benchmark (`level3_quality`)**: Runs after major releases or algorithm changes to score live engine predictions against human-verified Ground Truth text, structure JSON, proofing decisions, and exported EPUBs (with optional EPUBCheck).

## 3. Dataset Governance & Comparability Rules

- **No OCR-as-Ground-Truth**: `dataset.py` rejects `ocr-engine-output`, `mineru-output`, `paddleocr-output`, and `auto-generated-ocr` as `ground_truth_origin`.
- **Comparability Lock**: `benchmark-v2-compare` verifies matching `level`, `dataset_sha256`, `model_hashes`, and (for Level 2) hardware profile fingerprint. Incompatible runs are explicitly marked `comparable: false` and placed in `insufficient_evidence`.
- **Quality-Cost Trade-offs**: Speed or human-review reductions accompanied by regressions in CER, structure accuracy, false acceptance rate, or stability are surfaced explicitly under `quality_cost_tradeoffs`.

## 4. CLI Usage

```bash
# Validate Benchmark 2.0 core dataset
scribeforge benchmark-v2-dataset --validate benchmark/v2/dataset.json

# Scaffold a new human-verified sample (never fabricates ground truth)
scribeforge benchmark-v2-dataset --init-sample my-book-001 --source path/to/book.pdf --out-dir benchmark/v2/samples --document-type modern-novel

# Run Level 1 CI Regression Benchmark
scribeforge benchmark-v2-run --level level1_ci --dataset benchmark/v2/dataset.json --out-json out/l1.json --out-md out/l1.md --history out/history.jsonl

# Run Level 2 Hardware Benchmark from a local telemetry directory
scribeforge benchmark-v2-run --level level2_hardware --telemetry-dir E:\ScribeForge-bench-persistent-20261225 --dataset-id v-562p --dataset-sha256 <sha256> --out-json out/l2.json --out-md out/l2.md

# Compare two commits with strict comparability and regression checks
scribeforge benchmark-v2-compare baseline.json current.json --fail-on-incomparable --fail-on-regression
```

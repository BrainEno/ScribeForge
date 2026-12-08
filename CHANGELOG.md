# Changelog

All notable changes to this project are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0] - 2026-12-06

### Added

- **Project library.** The desktop client no longer remembers a single book.
  Every project you open is now recorded in `settings.json` under a capped,
  newest-first list, and the **已导入的书籍** page renders it as a real library:
  each row shows the title, the store path and when it was last opened, the
  currently open project is labelled, and a click reopens it. Reopening a book
  promotes its row instead of appending a duplicate, and a trailing-slash or
  Windows backslash/forward-slash variant of the same path is recognised as the
  same project. Entries whose folder or `project.sqlite3` is gone stay visible
  and are marked unavailable rather than silently vanishing (an unplugged drive
  should not forget your library), with an explicit **清理失效项** action to
  prune them; removing an entry never deletes anything on disk. An older
  `settings.json` that only knew `last_project_store` keeps working and seeds the
  library the next time that book is opened.
- `README.zh-CN.md`: the README is now a proper English/Chinese pair with a
  language switcher at the top of both files.

### Fixed

- **Book titles lost their case on Windows.** `defaultProjectTitle` stripped
  the `.scribeforge` suffix by reusing the path normaliser, which folds case on
  Windows because the filesystem does. A project at `Book A.scribeforge`
  therefore rendered as `book a`, and any Chinese title was mangled the same
  way. Display text no longer goes through path normalisation.
- **The library read could hang the whole workspace.** The recent-projects
  spinner started at `true` and only cleared on the success path, so a settings
  store that never answered left a `CircularProgressIndicator` animating
  forever and every `pumpAndSettle` in the widget tests timed out. It now
  starts false, and the read is isolated in its own `try/catch`: a corrupt key
  degrades to an empty library instead of a startup failure.
- The Windows and macOS Flutter jobs now tee test output and turn failures into
  annotations. A bare "Process completed with exit code 1" is not diagnosable.

### Changed

- Both READMEs were rewritten against the current product instead of the
  feature history. They now describe the actual shipped workflow (install →
  five-minute wizard → import → review → export), the real per-platform
  downloads, the library, and an honest capability table. Removed: the
  `scribeforge ui` command section, which documented a Tkinter shell that no
  longer exists; and the claim that "prebuilt desktop installers are not yet
  published", which has been false since v0.2.0 shipped a Windows installer and
  a macOS dmg (issue #276).
- `release_gate.py check` now requires the version pointer in **both** READMEs,
  so a release cannot leave the Chinese page advertising an older build. A fork
  that ships only `README.md` is still accepted; a missing `README.md` is not.
- `docs/user-guide-zh.md` no longer links to the deleted
  `#桌面端快速开始windows-优先` anchor and no longer claims Windows-only support.

## [0.2.0] - 2026-12-06

### Fixed

- **F-019 follow-up (Windows).** Opening the pdfium document once left a file
  handle open for the whole import, so `verified_source_snapshot` could not
  remove the snapshot directory on Windows and the source stayed locked
  (`test_process_pdf_keeps_every_page_bound_to_same_snapshot` failed there).
  `PageSource` now declares `close()`, and both the CLI import and
  `diagnose_book` release the source before the snapshot is cleaned up.
- **Frozen backend startup.** `pdf_pages.py` imported `typing_extensions` for
  `Self` while the package never declared it; it was only present because the
  dev extra pulled it in via `mypy`, so the PyInstaller build (installed with
  `-e .` and `pyinstaller` only) crashed on the first import. The annotation is
  now the plain class name (Python 3.10-safe) and `typing_extensions` is a
  declared runtime dependency so no module can rely on another package pulling
  it in.

### Added

- **macOS desktop package.** ScribeForge now ships a real installer for macOS
  (`ScribeForge-macos-universal.dmg`) alongside the Windows one, so a release is
  no longer Windows-only. `packaging/macos/` assembles `ScribeForge.app` from the
  Flutter release bundle plus the same frozen backend, writes the bundle
  identifiers and `LSMinimumSystemVersion`, ad-hoc signs when no identity is
  available, and the new `macos-desktop` CI job mounts the finished image, copies
  the app out the way Finder does, and runs the bundled backend with no system
  Python on `PATH`. The image is universal (Apple silicon + Intel) because
  Flutter builds arm64 and x86_64 by default and the frozen backend is built for
  the runner's native architecture.
- `scripts/release_gate.py` gained `merge-sums` and `verify-assets`, so a
  multi-platform release merges one checksum file per platform and then asserts
  that **every platform it claims actually contributes an installer**. Claiming
  macOS without a `.dmg` fails the publish job instead of shipping a
  Windows-only download page.
- Release notes now carry per-platform download guidance (including the
  Gatekeeper "unidentified developer" steps) and the security section covers
  macOS as well as SmartScreen.

### Fixed
- **Local model reuse.** `scribeforge runtime-discover-models [--json]` finds OCR
  models that are already downloaded on this machine without writing anything.
  The scan is bounded (depth 3, 50 candidates) and only marks a directory
  `reusable` when the full managed layout exists *and* the PaddleOCR weights pass
  their locked SHA-256 checks; an incomplete layout lists what is missing, and a
  Hugging Face cache holding the pinned snapshots is reported separately instead
  of being promised as reusable (`src/scribeforge/runtime/discovery.py`).
- `runtime-status --json` now includes a `models` block (MinerU presence/size,
  PaddleOCR verification state and problems, Hugging Face cache hits) so the
  desktop client can label a reinstall as "already on disk".
- Flutter **first-run wizard** rewritten as a four-step journey (machine check →
  engine environments → models → sample self-check) with a shared step model
  (`lib/models/setup_journey.dart`), disk budget card, model-reuse card with
  one-click "使用这些模型", collapsed support panels and a trust footer.
- **Library first-run banner** with exactly one primary action (connect core /
  configure OCR / import first book); a successful setup now ends with
  **去导入书籍** instead of the settings page.
- Settings reorganized into grouped sections (本地模型, 检测结果与存储,
  复核与高级配置, 运行时状态（只读）) with a model-presence summary and a
  "查找本机已有模型" action.
- Shared UI components `ScribeStatusPill`, `ScribeStepList`, `ScribeTrustFooter`
  and palette tokens `surfaceMuted`, `surfaceRaised`, `neutralInk`,
  `imageBackdrop`, `imagePlaceholder`, `selectionOutline`, `onImage`; the
  recurring 12/13/14/17 px sizes live on `ScribeType` (`caption`, `label`,
  `body`, `sectionTitle`) instead of bare numbers. The help
  dialog now teaches the same four-step journey.
- The wizard's model search hands a verified folder to the existing
  runtime-location flow (`runtime-location-check` → `setup` → activate), so
  "使用这些模型" is validated by the CLI before anything is switched; a failed
  location check explains how to use the model section instead.
- After a setup that ends without a ready runtime, the workspace lands on
  **设置 → 本地模型** rather than repeating "download and configure", so a user
  who declined a re-download because the models already exist has an immediate
  next step.
- `tool/bootstrap_desktop.{ps1,sh}` now fail with the exact fix (missing
  Flutter, `wrong content-hash` mirror) and end with the in-app next step.

### Changed

- Screens no longer use raw `Colors.grey.shadeNN` / `orange` / `red` / `green`;
  they use `ScribePalette` tokens, so neutral text meets AA contrast and every
  state reads the same across the wizard, settings and processing pages.
- README quick start rewritten around the in-app wizard (5-minute table,
  privacy and disk guarantees, model-reuse rules) and the CLI examples now show
  `setup --json` and `runtime-discover-models`; the removed `scribeforge ui`
  command is gone from the docs. `docs/ui.md` was rewritten for the Flutter
  client, `design-pattern.md` gained the onboarding rules, and
  `docs/runtime-manager.md` documents model reuse.

## [0.1.2] - 2026-12-03

### Fixed

- Review finding F-019 (performance): `PdfPageSource` now opens the pdfium document once and reuses it across `render_page` calls instead of re-opening the PDF per page (`src/scribeforge/adapters/pdf_pages.py`).
- Review finding F-007 (duplicate logic): deduplicated `_union_boxes` between `domain/alignment.py` and `domain/risk.py`; the shared implementation lives in `alignment.py` and `risk.py` imports it.
- Review finding F-006 (constants): CLI `--vlm-timeout` default now converges to `DEFAULT_VLM_TIMEOUT_SECONDS` in `adapters/subprocess_ocr.py` instead of a hardcoded `120.0`.

### Removed

- Removed the Tkinter desktop shell (`src/scribeforge/ui/tk_window.py`, `runtime_window.py`, `app.run_ui`); Flutter Desktop (`clients/flutter_desktop`) is now the sole UI client. The `ui` CLI subcommand and interactive `setup` wizard were removed; `setup --json` is retained.

### Fixed

- Desktop settings persistence is now atomic and lossless (issues #216/#218):
  all writes to `settings.json` go through a serialized queue (100+ concurrent
  saves keep every field), are written to `settings.json.tmp`, fsynced, then
  renamed over the main file, so an interrupted write never leaves a torn
  config. A corrupt `settings.json` is quarantined to
  `settings.corrupt-<timestamp>.json` and surfaced in the UI as a visible
  recovery banner instead of being silently reset. Saves return a
  `SettingsSaveResult`; on failure the UI keeps the user's input and offers
  a retry.
- The custom CLI path in 设置 is validated before it is persisted (issue
  #221): the new `CliPathValidator` checks existence, directory/non-executable
  rejection, and runs `<path> --help` (or `--version` for the Python
  interpreter path) with a timeout and cancellation. Invalid paths are never
  saved — the old configured value stays in effect — and the settings row
  shows the detected origin (内置核心 / 已初始化的本地环境 / 自定义路径 /
  PATH 开发模式) plus the probe result.

- Desktop first-run initialization is hardened (issue #212):
  `PythonLocator` rejects the Windows Microsoft Store app-execution alias
  (exit 9009 / "Microsoft Store" probe output), requires a working
  `import venv, ensurepip` before provisioning, and also discovers Python
  installed via the Microsoft Store package folder; the provisioner fails
  fast with an actionable hint when the chosen interpreter cannot create
  venvs. Backend resolution now checks the provisioned `backend-venv` CLI
  before the PATH fallback, and a `ProcessException` launch failure gets a
  clear "go to 设置 → 初始化环境" message instead of a raw error.

### Added

- Windows desktop release pipeline (issues #220/#245): the new
  `.github/workflows/release.yml` is triggered by a `vX.Y.Z` tag (or a manual
  dispatch for an existing tag), verifies that the tag points at a commit on
  `main` whose `core` / `flutter-desktop` / `flutter-desktop-windows` checks
  are already green, re-runs the exact `windows-desktop.yml` packaging job via
  `workflow_call`, re-verifies `SHA256SUMS.txt`, and publishes a GitHub
  Release containing the installer, the portable ZIP and a bare-filename
  `SHA256SUMS.txt`. Release notes disclose in Chinese and English that the
  artifacts are **unsigned** (no code-signing certificate yet) and that
  SmartScreen warnings are expected. The Inno Setup version is now read from
  `pyproject.toml` instead of a hardcoded `0.1.0`, so tag, package metadata
  and installer can no longer drift apart; `scripts/release_gate.py` enforces
  version consistency across `pyproject.toml`, `__init__.py`, `ScribeForge.iss`,
  `pubspec.yaml`, `README.md` and the `CHANGELOG.md` section.
- Upgrade/uninstall data-preservation smoke test (issue #245):
  `packaging/windows/Test-UpgradeUninstall.ps1` runs after the installed-EPUB
  smoke in the package job. It seeds user data outside `{app}`
  (`%APPDATA%\ScribeForge\settings.json`, a user project folder and a runtime
  model marker), then verifies that an upgrade over the existing install, a
  deliberately failing install (uncreatable `/DIR`), an uninstall and a
  reinstall all leave those files byte-for-byte intact while the uninstaller
  still removes `scribeforge_desktop.exe` and the bundled backend. The Inno
  script has no `[UninstallDelete]` entries for user data locations.
- Processing report export and copy coverage (issue #219): widget tests now
  drive the sheet's Markdown/JSON export handler (path, cancel-on-null and
  button visibility) and assert that the copy buttons place the raw JSON and
  the rendered Markdown summary on the clipboard with the matching notice.
- VLM pre-check output copy test (issue #217): the settings dialog test now
  asserts that the copy button puts the probe output — including the trailing
  `退出码：N` line — on the clipboard for both success and failure exits.
- The runtime setup dialog is now driven by the `runtime-status` schema
  instead of a hardcoded backend list (issue #215): all reported backends are
  parsed (including the `optional` flag), core engines render as top-level
  cards, and the optional technology-route engines from #90 (PaddleOCR-VL,
  Surya) appear in a collapsed "高级 / 实验性引擎（可选）" section with a
  volume/license note and a per-engine install button that runs
  `setup --backend <name>` for just that engine.
- Structured JSON logging, run ids and secret redaction (issue #69):
  `--log-format json` emits one JSON object per log line (`ts` / `level` /
  `logger` / `run` / `message`, plus `exception` for tracebacks). Every CLI
  invocation gets a fresh 8-hex run id that also tags every line of the
  `process --events-file` JSONL log and the `events` / `report` summaries, so
  logs and events correlate across files. `redact_text` now also masks common
  secret shapes (`Bearer` tokens, `sk-…`/`ghp_…`/`xoxb-…` keys, and
  `password:`/`api_key=`-style credentials) in addition to the home directory.
- Benchmark trend history (issues #62/#68/#90):
  `scribeforge benchmark --history runs.jsonl` appends every scored run's
  schema-v1 report JSON as one JSONL line, and the new `benchmark-trend`
  subcommand renders per-engine metric series (aggregate, language, direction,
  case, vertical reading-order scopes) across those runs. A metric whose last
  `--window` deltas are all adverse beyond `--max-adverse-pp` fails the
  `--fail-on-trend` gate (exit 3). N/A values are skipped, never read as 0.
- Benchmark regression comparison (issues #62/#68/#90):
  `scribeforge.benchmark.regression` compares two schema-v1
  `benchmark --report-json` payloads metric by metric — aggregate,
  per-language, per-direction, vertical reading order and per-case — and
  renders a Markdown or schema-v1 JSON report. The new `benchmark-compare`
  subcommand adds a CI gate (`--fail-on-regression`, exit 3) with
  configurable CER/WER/reading-order thresholds in percentage points
  (`--cer-pp`/`--wer-pp`/`--ro-pp`). N/A metrics (e.g. WER for zh/ja) stay
  null and are never treated as 0 or as regressions.
- Synthetic multilingual benchmark corpus (issues #62/#68):
  `scribeforge.benchmark.multilingual_synthetic.build_multilingual_corpus`
  generates a deterministic zh/en/ja fixture corpus (English two-column page,
  Japanese vertical-rl pages, CC0-1.0) with an oracle binding
  (`oracle_for_manifest`), so the per-language / per-direction / vertical
  reading-order report and JSON strata are exercised in CI even before real
  en/ja scans land. A scripted column-swapping engine proves the vertical
  reading-order error rate fires. Synthetic pages are pipeline-mechanics
  fixtures, never OCR accuracy samples.
- License documentation guard (issue #90): tests pin that every backend in
  `build_runtime_plan` is named in `docs/licenses.md`, optional backends are
  marked optional there, and non-Apache weights (Surya: OpenRAIL-M) are called
  out.

- Corpus annotation tooling (issues #62/#68): `scribeforge.benchmark.annotation`
  adds per-page spec overrides (`load_page_spec` / `resolve_case_metadata`) so
  one PDF can yield a multilingual corpus, and an annotation-status report
  (`annotation_status`, Markdown + schema-v1 JSON) showing per-language and
  per-direction coverage, empty/missing ground truths and the quality-gate
  verdict. `scribeforge benchmark --annotation-status [--quality-json]` writes
  it to `--out` and exits 2 while annotations are incomplete;
  `benchmark/analysis/build_corpus.py --page-spec spec.json` applies the
  per-page overrides when building a corpus.

- Technology-route backends are first-class by name (issue #90): `setup
  --json --backend paddleocr-vl|surya` repairs the named optional backend,
  `runtime-status` (Markdown/JSON) and the final `setup --json` record report
  all four backends with an `optional` flag, and `RuntimeOverview` gained
  `optional_backends`. `summarize_engine_votes` / `EngineVoteSummary` expose
  the per-pair vote distribution (cluster sizes, winner, unanimous/majority/
  split) and every `PairAdjudication` carries it; `adjudicate_readings` remains
  the single N-ary rule, pinned by an exhaustive truth-table test (448 cells
  for 3 engines, 1792 for 4). See `docs/multi-engine-adjudication.md`.

- Processing report engine timing (issue #69): `EngineTiming` aggregates each
  OCR engine's latest-attempt seconds, share of all measured job time and mean
  per timed job (unmeasured stays `None`, never zero). The Markdown report
  gains an `Engine timing` section, a bottleneck-stage header line and a
  `Slowest pages` section (`report --top N` controls the limit, default 10);
  the schema-v1 JSON gains `timing.engines`, `timing.bottleneck_stage` and
  `slowest_pages`. `report --compare` also renders per-engine timing deltas,
  and `status` (Markdown and JSON) shows observed job time, the bottleneck
  stage and per-engine seconds per project.

- Multilingual benchmark reporting (issue #68): `reading_order_error_rate`
  (inversions per reference line) is computed per case and per aggregate and
  rendered as `RO err rate` in the variants, per-case, per-language and
  per-direction tables. The `Results by language` table is mandatory and
  carries reading-order columns; a new `Vertical text reading order` section
  reports the vertical reading-order error rate separately, and the writing
  direction table renders whenever any case declares a `direction`.
  `benchmark/manifest.example.json` now models an English two-column case and
  a Japanese vertical case, and README.md marks English/Japanese support as
  pending verification instead of a bare claim. `scribeforge benchmark
  --report-json PATH` writes the run as schema-v1 JSON with mandatory
  per-language strata and vertical reading-order rates.

- Benchmark manifests now carry `license` / `license_url` at top level and
  `source` per case (issue #62, provenance for redistributable corpora). The
  quality gate fails on a missing license and warns on non-standard license
  strings or missing sources; benchmark reports render the corpus license.

- Scheduling estimators (issue #70): `estimate_remaining_seconds` and
  `plan_book_schedule` in `scribeforge.domain.scheduling` project remaining
  wall time and a wave schedule from observed per-page seconds; exposed as
  `scribeforge events <log> --estimate-remaining PAGES [--plan]`. Opt-in
  performance baseline `tests/test_parallel_performance.py` (benchmark marker)
  proves page parallelism exceeds 2x over serial on a 120-page fake book.

- Processing reports now include a risk-score distribution (5 equal-width
  buckets over all latest-verification pair scores, with high-risk totals) in
  Markdown and schema-v1 JSON, and `scribeforge report --compare old.json`
  renders field-level deltas between two exported reports (issue #69).

- Event-log analysis (issue #69): `process --events-file` traces now include
  per-stage `stage_finished` events, and the new `scribeforge events <file>
  [--json] [--top N]` command renders a bottleneck report (per-stage
  totals/means with the slowest engine called out, slowest pages, failure
  reasons, book elapsed) via `scribeforge.pipeline.event_analysis`.

- Structured JSONL pipeline events (issue #69): `process --events-file PATH`
  writes `book_started` / `page_started` / `page_finished` / `page_failed` /
  `book_finished` / `book_aborted` lines with page-level elapsed seconds and
  book totals. New `scribeforge.pipeline.events` module; the sink is
  thread-safe (page events come from pool workers) and home-redacted.

- Benchmark corpus quality gate (issues #62/#68): new
  `scribeforge.benchmark.quality_gate` module checks a manifest for minimum
  size, per-language coverage (zh/en/ja >= 8 pages each), vertical Japanese and
  two-column English samples, duplicate images and empty ground truth. Run via
  `scribeforge benchmark --check-only` (Markdown or `--quality-json` report,
  exit 2 on blocking issues); rendered benchmark reports embed the same
  coverage warnings.

- GPU memory-budget scheduling for page parallelism (issue #70):
  `process --gpu-memory-mib <MiB>` caps the page worker count so in-flight
  pages fit the budget (`min(--workers, budget // per-page VRAM)`); engines may
  declare their footprint via `vram_mib`, with a conservative per-page default.
  New `scribeforge.domain.scheduling` module with pure, exhaustively tested
  resolution rules.
- Page-level parallel processing: `process --workers <n>` (default `0` = half
  the CPU cores, `1` = serial) runs independent pages on a bounded thread pool
  (issue #70). Job writer locks are now page-granular, so concurrent pages of
  one project no longer conflict while the same page still conflicts across
  processes; book-level stages keep the project-wide lock.

## [0.1.0] - 2026-11-11

First tagged release. ScribeForge is a local-first, evidence-grade
digitization pipeline for scanned literature: dual-engine OCR
(MinerU + PaddleOCR) with per-page disagreement risk scoring, an
evidence-backed human review queue, and verified EPUB 3 / DOCX export.

### Added

- Resumable `process` pipeline (import, preprocess, dual OCR, alignment,
  risk scoring, optional VLM review) with cancellable, retryable jobs.
- Trusted review queue with immutable decision log (`resolve`/`confirm`)
  and restart-safe persistence in a per-book SQLite store.
- Candidate comparison (A/B/Tie ratings) stored in a SHA-256-bound
  sidecar, separate from accepted text.
- Verified export to EPUB 3 and DOCX with a strict acceptance gate.
- Project safety commands: read-only `audit`, hashed `backup`,
  `verify-backup`, and restore-only-to-new-directory.
- Flutter desktop client with one-click backend provisioning, a
  next-step guidance banner, resume-last-project, and a Chinese help
  dialog.
- Apache-2.0 license (see [LICENSE](LICENSE)); dependency license inventory in
  [docs/licenses.md](docs/licenses.md) (Surya weights are OpenRAIL-M, not Apache-2.0).

[Unreleased]: https://github.com/BrainEno/ScribeForge/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/BrainEno/ScribeForge/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/BrainEno/ScribeForge/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/BrainEno/ScribeForge/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/BrainEno/ScribeForge/releases/tag/v0.1.1
[0.1.0]: https://github.com/BrainEno/ScribeForge/releases/tag/v0.1.0

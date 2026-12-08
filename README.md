# ScribeForge

**Local-first, evidence-grade digitization for scanned literature.**

ScribeForge turns scanned books into high-confidence, traceable digital text and exports verified results to EPUB 3 and DOCX.

The project does not build another OCR engine. It orchestrates multiple OCR / document-analysis engines, detects disagreements, preserves page-level evidence, escalates uncertainty to human review, and can optionally ask a vision-language model to inspect selected crops. **VLM review is off by default; no crop is sent unless you explicitly enable and configure it.** Every accepted decision stays traceable to the source scan.

**[中文](./README.zh-CN.md)** · [Documentation](./docs/) · [Releases](https://github.com/BrainEno/ScribeForge/releases) · [Changelog](./CHANGELOG.md)

---

## What it is good at today

| Capability | Status |
| --- | --- |
| Resumable, page-granular book-scale processing (500–800 pages) | Works |
| Dual-engine OCR (MinerU + PaddleOCR) with spatial/text alignment | Works |
| Evidence-preserving human review queue | Works |
| Verified EPUB 3 and DOCX export | Works |
| Chapter tree, printed folios, page roles, paragraph reflow | Works |
| Blank-page / plate handling with recorded confirmation | Works |
| Project audit, backup, verify-backup, restore | Works |
| Ancient books, complex layouts, degraded scans | **Not yet** — see [Ancient book support](./docs/ancient-book-support.md) |
| Measured real-engine CER/WER | **Not yet** — no GPU and no model hosting in the review environment |

Two facts are never inferred. *Agreement is not acceptance*: every automatic path still passes an acceptance gate that refuses text no machine should certify (U+FFFD, XML-illegal control characters, two low-confidence readers, evidence-quality risk above the policy ceiling). *An empty page is not a blank page*: a page with zero aligned pairs blocks export until someone records that it carries no text. See [The acceptance gate](./docs/acceptance-gate.md).

---

## Install

Released builds come from `vX.Y.Z` tags on `main`, and a release only publishes commits whose CI has already passed.

| Platform | Download | Notes |
| --- | --- | --- |
| Windows 10/11 x64 | [`ScribeForge-Setup-x64.exe`](https://github.com/BrainEno/ScribeForge/releases/latest) | Per-user install, no administrator rights |
| Windows (portable) | `ScribeForge-windows-x64.zip` | Extract and run `scribeforge_desktop.exe` |
| macOS 11+ (Apple silicon + Intel) | `ScribeForge-macos-universal.dmg` | Open the image and drag `ScribeForge.app` into Applications |

Verify the download with the `SHA256SUMS.txt` on the same release page:

```bash
sha256sum -c SHA256SUMS.txt        # Linux
shasum -a 256 -c SHA256SUMS.txt    # macOS
# Windows PowerShell: Get-FileHash <file> -Algorithm SHA256
```

**The builds are unsigned.** There is no code-signing certificate yet, so a Windows SmartScreen warning and macOS's "unidentified developer" prompt are expected.

- **Windows** — click *More info → Run anyway*, or compare the SHA-256 first.
- **macOS** — right-click `ScribeForge.app` in Finder and choose **Open**, or allow it under *System Settings → Privacy & Security*. Do not run `xattr -d com.apple.quarantine` unless you have verified the checksum yourself.

The installer only copies program files. It does **not** install Python, write to system directories, or download models in the background. Everything below is a choice you make inside the app.

---

## The first five minutes

The desktop app is the only supported entry point; no terminal work is required.

| Step | What you see | What you do |
| --- | --- | --- |
| 1. Check this machine | GPU / RAM / runtime location / disk budget | Nothing — if space is short it says exactly how much is missing |
| 2. Prepare engines | A private Python 3.12 environment, MinerU, PaddleOCR | Click **install all backends** (first run is roughly 15–20 GB, an estimate not a measurement) |
| 3. Prepare models | Local models already on this machine are detected and marked "download will be skipped" | If you already have models elsewhere: **find local models → use these models** |
| 4. Sample self-check | A built-in sample proves both engines actually run, and shows the result | Nothing; on failure only the broken engine needs repair |

The wizard finishes with **go import a book**, not a trip back to Settings.

Guarantees during that setup:

- **Writes only to its own directory** — by default `%LOCALAPPDATA%\ScribeForge\runtime` on Windows, `~/Library/Application Support/ScribeForge` on macOS, `~/.local/share/ScribeForge` on Linux. Change it to another disk in the wizard or under **Settings → Local models**.
- **Never downloads twice** — models already on disk (managed or a directory you point at) are reused across reinstall, repair and upgrade, with their hashes checked first.
- **Interruptible** — cancelling or failing leaves no half-installed state, keeps what finished, and resumes later.
- **Private by default** — VLM review is off, so no page image leaves the machine unless you turn it on.

## The workflow

1. **Import** a scanned PDF, JPG or PNG, then **Process → Start**. A failed page can be retried on its own; the book is never rebuilt.
2. **Review** shows each disputable pair beside the source page. Picking a candidate only fills the edit box — the text is accepted when you click **record decision**. Both engines' readings, the VLM reading (if any), risk reasons and the crop stay attached as evidence.
3. **Export** produces a re-read, verified EPUB 3 or DOCX. The pre-export check lists anything unresolved first.

Supporting surfaces: **Candidates** compares the two engines' unverified EPUBs page by page (quality ratings only, never accepted text); **Project safety** audits, backs up, verifies and restores a project without overwriting anything; **Settings** holds the runtime, model and VLM configuration.

Press **Help** (top right) for the four-step guide, review shortcuts and evidence rules. `scribeforge runtime-status --json` and `scribeforge runtime-discover-models --json` expose the same information the app shows.

---

## Development

### Build the desktop client from source

Requirements: Git, Flutter 3.47.7 stable, the platform's desktop build tools (`flutter doctor`), and a system Python able to create a venv (3.11, or the CI-verified 3.14.4). You do **not** need to pre-create `.venv`, install the CLI, or download models first.

```bash
git clone https://github.com/BrainEno/ScribeForge.git
cd ScribeForge/clients/flutter_desktop
./tool/bootstrap_desktop.sh          # Windows: .\tool\bootstrap_desktop.ps1
flutter run -d macos                 # or -d windows
```

The repository deliberately ships **no** platform directories (`macos/`, `windows/`, `linux/`). The bootstrap script and every CI job generate them with `flutter create --platforms=<os> --project-name scribeforge_desktop .`, so generated runner code cannot go stale in Git. Generate the runner **after** formatting, analysing and testing: `flutter create` overwrites `analysis_options.yaml` and drops the template's `lib/main.dart` into the tree.

If the processing core is not connected, **Settings → Backend environment** offers **create backend environment automatically**. This development backend is separate from the application-managed Python 3.12 OCR environment.

### Python core and CLI

Python 3.11 is the reference runtime. Package metadata allows `>=3.10`; CI also exercises the core and CLI on **CPython 3.14.4 on Windows and Linux**. 3.10 is the declared floor, not a version in that matrix.

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
python -m pip install -U pip
pip install -e ".[dev]"
pytest -m "not benchmark and not gpu"
```

Gates the CI enforces locally as well:

```bash
python -m ruff check .
python -m ruff format --check .
python -m mypy src
```

This host Python applies to ScribeForge's own core. OCR backends are installed by `scribeforge setup` into separate managed environments, currently Python 3.12; 3.14.4 compatibility does not mean MinerU or PaddleOCR are importable into the host environment. See [Model Environments](./docs/model-environments.md).

### Repository layout

```text
src/scribeforge/           Python core (pipeline, verification, export)
tests/                     unit / integration / contract tests
clients/flutter_desktop/   Flutter desktop workspace (the only UI client)
benchmark/                 reproducible fixtures and reports
packaging/                 Windows (Inno Setup) and macOS (.app/.dmg) packaging
docs/                      architecture, policies, user guides
.github/workflows/         Python, Flutter, packaging and release automation
```

---

## CLI

The CLI is the app's local backend and an automation surface. Run `scribeforge --help` for all 39 subcommands; the core path is:

```bash
scribeforge setup --json                       # first-run runtime and model setup
scribeforge process book.pdf                   # import + process every page
scribeforge status --store book.scribeforge    # jobs, review queue, timings
scribeforge review --store book.scribeforge    # pairs awaiting a human decision
scribeforge resolve --store book.scribeforge --page 0 --pair 3 --text "鸦"
scribeforge export --store book.scribeforge --out book.epub
scribeforge export --store book.scribeforge --out book.docx
```

Protective commands worth knowing:

```bash
scribeforge audit --store book.scribeforge --json        # read-only integrity check
scribeforge backup --store book.scribeforge --out Book.zip
scribeforge verify-backup --backup Book.zip
scribeforge restore --backup Book.zip --to Book-restored.scribeforge
scribeforge runtime-discover-models --json                # reuse models already on disk
```

Exit codes are semantic: `0` every page processed, `1` some pages failed (retryable), `2` fatal setup or usage error, `130` you cancelled.

The full command reference, the processing-report format, the acceptance gate, and the benchmark methodology live in [docs/](./docs/). See [docs/export.md](./docs/export.md), [docs/book-structure.md](./docs/book-structure.md), [docs/acceptance-gate.md](./docs/acceptance-gate.md), and [docs/self-correction.md](./docs/self-correction.md).

---

## Language support

Honest status, by language, measured against the corpus that exists:

| Language | Benchmark status |
| --- | --- |
| Chinese (`zh`), including vertical `zh-Hant` | Baseline corpus only (6 horizontal + 3 vertical pages, single-pass transcription) |
| English | **Pending** — gate requires ≥ 8 pages including two-column (`scribeforge benchmark --check-only`) |
| Japanese, including vertical 縦書き | **Pending** — gate requires ≥ 8 pages including vertical |

No real-engine end-to-end CER has been measured. `--oracle-ceiling` reports 0.0000 CER on the current fixtures only because reference text is replayed with recognition error forced to zero; that measures pipeline text loss, **not OCR accuracy**. Ancient-book and multilingual claims stay blocked until the R4/R5 gates in [Ancient book support](./docs/ancient-book-support.md) are met.

---

## Core principles

- **Faithful transcription over fluent rewriting.** No layer silently rewrites the source.
- **Evidence before confidence.** Every verified fragment traces back to page coordinates and source imagery.
- **Multi-engine disagreement is a signal.** Independent outputs are aligned and compared instead of trusting one model.
- **Human review is exception-driven.** Review unresolved or high-risk regions, not the whole book.
- **Local-first.** Source books stay on your machine.
- **TDD by default.** Every behaviour change starts with a failing test.
- **Benchmark-driven.** Real scanned pages decide which model or pipeline stays.

## Non-goals for the first milestone

Accounts, cloud sync, payments, collaboration, mobile apps, decorative animation, general-purpose PDF tooling. The milestone exists to prove one thing:

> A difficult scanned literary book can be converted into structured text while preserving evidence and surfacing every unresolved uncertainty efficiently.

## Documentation

- [Release process](./docs/release-process.md) — invariants, readiness checklist, rollback
- [Development plan](./docs/development-plan.md) — phases and gates
- [Architecture](./docs/architecture.md) — layers and boundaries
- [TDD policy](./docs/tdd.md)
- [Data model](./docs/data-model.md)
- [Export](./docs/export.md) · [Paragraphs](./docs/paragraphs.md) · [Export normalization](./docs/export-normalization.md)
- [Acceptance gate](./docs/acceptance-gate.md) · [Self-correction](./docs/self-correction.md)
- [Book structure](./docs/book-structure.md) · [Fonts and glyphs](./docs/glyph-variants.md)
- [Runtime manager](./docs/runtime-manager.md) · [Model environments](./docs/model-environments.md)
- [Windows desktop distribution](./docs/windows-desktop-distribution.md)
- [Flutter desktop client](./clients/flutter_desktop/README.md) · [UI design pattern](./design-pattern.md)
- [中文使用指南](./docs/user-guide-zh.md)
- [AGENTS.md](./AGENTS.md)

## License

Apache License 2.0 — see [LICENSE](LICENSE). Runtime-downloaded engines carry their own licenses (notably Surya weights under OpenRAIL-M); the full inventory is in [docs/licenses.md](./docs/licenses.md).

Released versions are anchored by git tags and documented in [CHANGELOG.md](./CHANGELOG.md) (current: v0.3.0).

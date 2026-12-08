# ScribeForge

**Local-first, evidence-grade digitization for scanned literature.**

ScribeForge turns scanned books into high-confidence, traceable digital text and exports verified results to EPUB/DOCX.

The project is not trying to build yet another OCR engine. It orchestrates multiple OCR/document-analysis engines, detects disagreements, preserves page-level evidence, escalates uncertainty to human review, and can optionally ask a vision-language model to inspect selected crops. **VLM review is off by default; no crop is sent unless the user explicitly enables and configures it.** Every final decision remains traceable to the source scan.

## 桌面端快速开始（Windows 优先）

**用户和开发者都从 Flutter 桌面工作台开始。** 默认流程是：**打开桌面端 → 初始化环境 → 导入书籍 → OCR 识别 → 人工复核 → 导出 EPUB 3**。Python CLI 是桌面端的本地后端，也可单独用于自动化，不是普通用户的第一步。

> **UI 客户端界定**：Flutter 桌面（`clients/flutter_desktop`）是 ScribeForge 的**唯一 UI 客户端**。Python 不再提供 tkinter 桌面 shell（`src/scribeforge/ui/` 中的 `tk_window.py`、`runtime_window.py` 已移除）；Python CLI 仅作为本地后端和自动化入口，不负责呈现桌面窗口。

### 使用 Windows 桌面包

包分两类，用途和可信度不同，请按需选择：

- **正式 Release 包（推荐）**：打开 [Releases](https://github.com/BrainEno/ScribeForge/releases) 中最新的 `vX.Y.Z` 版本，按平台下载：
  - **Windows**：`ScribeForge-Setup-x64.exe`（每用户安装器，无需管理员）或 `ScribeForge-windows-x64.zip`（便携版）。
  - **macOS**：`ScribeForge-macos-universal.dmg`（Apple 芯片与 Intel 通用），打开后把 `ScribeForge.app` 拖进「应用程序」。
  用同一页面的 `SHA256SUMS.txt` 校验下载文件（`sha256sum -c`、`shasum -a 256 -c` 或 `Get-FileHash`）。Release 由 `vX.Y.Z` 标签自动发布：标签必须指向 `main` 上 `core`/`flutter-desktop`/`flutter-desktop-windows`/`macos-desktop` 检查已通过的提交，打包流程与 CI 完全一致。发布任务会**断言每个声明平台的安装器确实存在**，缺一个 `.dmg` 或 `.exe` 都会失败而不是发出一个只有源码的 Release。**当前所有资产均未签名**（尚无代码签名证书），Windows 的 SmartScreen 警告与 macOS 的「无法验证开发者」提示属预期，发布说明中亦有中英文披露与首次打开步骤。发布时间线与流程见 [docs/release-process.md](docs/release-process.md)。
- **未签名的 CI 测试包（临时 artifact）**：打开 GitHub Actions 的 [Windows Desktop Package](https://github.com/BrainEno/ScribeForge/actions/workflows/windows-desktop.yml?query=branch%3Amain) 或 [macOS Desktop Package](https://github.com/BrainEno/ScribeForge/actions/workflows/macos-desktop.yml?query=branch%3Amain)，选择 `main` 上成功且产物未过期的运行，下载 `ScribeForge-windows-x64-unsigned` 或 `ScribeForge-macos-universal-unsigned`（需登录 GitHub）。这类安装包是 **CI 临时产物**，随运行过期，不属于任何版本，仅供抢先验证，出问题请以 Release 资产为准。

两类包的安装方式相同：运行 `ScribeForge-Setup-x64.exe`，或完整解压便携 ZIP 后打开 `scribeforge_desktop.exe`。安装器只复制程序文件，**不会**安装 Python、写入系统目录或在后台下载模型；所有运行数据都在下一步由你在应用内决定。

**第一次打开的 5 分钟向导**（桌面端是唯一入口，全程无需命令行）：

| 步骤 | 你会看到 | 需要做什么 |
| --- | --- | --- |
| 1. 检查本机 | GPU / 内存 / 运行目录 / 磁盘预算 | 无；空间不足会直接提示还差多少 |
| 2. 准备引擎 | 私有 Python 3.12 环境、MinerU、PaddleOCR | 点击 **开始安装全部后端**（首次约 15–20 GB，预估非实测） |
| 3. 准备模型 | **自动检测本地已有模型**，可复用的直接标记“将跳过下载” | 已在别处下载过模型时，点 **查找本机已有模型 → 使用这些模型** |
| 4. 示例自检 | 用内置示例验证两个引擎真的能运行，并给出示例结果 | 无；失败时可只修复单个引擎 |

向导结束后客户端会直接询问 **去导入书籍**，无需回设置页。整个过程：

- **只写专属目录**：默认 `<用户目录>/AppData/Local/ScribeForge/runtime`（macOS：`~/Library/Application Support/ScribeForge`，Linux：`~/.local/share/ScribeForge`）。可在向导与 **设置 → 本地模型** 中改到其它磁盘。
- **不会重复下载**：已下载的模型留在此目录（或你指定的旧模型目录）中，重装、修复、升级都会直接复用；模型完整性和哈希会先被校验。
- **可随时中断**：取消或失败不会留下半成品，已完成的部分保留，之后可断点续装。
- **隐私默认**：VLM 视觉模型默认关闭，未启用时不会发送任何页面图像。

配置完成后：

1. 选择扫描 PDF、JPG 或 PNG，进入 **处理 → 开始处理**。部分页面失败时可重试，不用重建整本书。
2. 打开 **复核**，对照原页和 OCR 候选；选择候选只填入编辑框，点击 **记录人工决策** 才会接受文本。未确认的无文字页可从 **导出前检查** 打开原页核对。
3. 打开 **导出**，选择 **EPUB 3** 和输出目录，处理导出前检查发现的问题后点击 **开始导出**。DOCX 也是可选格式。VLM 默认关闭，不是完成上述流程的前提。

遇到问题：右上角 **使用帮助** 给出四步向导、复核快捷键和证据规则；**设置 → 检测结果与存储** 展示只读诊断；`scribeforge runtime-status --json` 与 `scribeforge runtime-discover-models --json` 提供同一份机器可读信息（见 [中文使用指南](./docs/user-guide-zh.md#4-环境与模型首次配置--environment-and-models)）。

### 从源码启动桌面端（开发者）

在 Windows 上准备 Git、Flutter 3.47.7 stable、Windows 桌面构建工具（见 `flutter doctor`）和可创建 venv 的系统 Python（3.11 或已验证的 3.14.4）。先启动桌面端，**不需要提前创建 `.venv`、安装 CLI 或从终端下载模型**：

```powershell
git clone https://github.com/BrainEno/ScribeForge.git
cd ScribeForge\clients\flutter_desktop
.\tool\bootstrap_desktop.ps1
flutter run -d windows
```

如果未连接处理核心，在 **设置 → 后端环境（Python 虚拟环境）** 点击 **自动创建后端环境**。工作台检测本机 Python 和源码目录，创建并安装开发用后端，然后接入同一个 OCR 运行时向导。若自动检测未找到解释器或仓库，可在设置中手动选择。开发用后端和应用管理的 Python 3.12 OCR 环境彼此独立。

**验证范围：** CI 分别验证桌面首次设置到导出的交互（可替换后端），以及 Windows CI 安装包的启动和 EPUB 导出（固定 OCR 证据）。二者不等于在全新用户机器上用真实模型跑完整本书，也不证明识别准确率。详见 [中文使用指南](./docs/user-guide-zh.md) 和 [Windows 桌面分发方案](./docs/windows-desktop-distribution.md)。

## Core principles

- **Faithful transcription over fluent rewriting.** OCR and verification layers must never silently rewrite the source.
- **Evidence before confidence.** Every verified fragment must remain traceable to page coordinates and source imagery.
- **Multi-engine disagreement is a signal.** Independent OCR outputs are aligned and compared instead of blindly trusting one model.
- **Human review is exception-driven.** Users review unresolved/high-risk regions rather than rereading the whole book.
- **Local-first privacy.** Source books stay on the user's machine by default.
- **TDD by default.** Every behavior change starts with a failing test, followed by the smallest implementation that makes it pass.
- **Benchmark-driven architecture.** Real scanned-book benchmarks decide which model or pipeline stays.

## Initial target

First-class development target:

- Windows 11
- NVIDIA RTX 5080 / 16 GB VRAM
- 20 GB system RAM minimum for the reference machine
- SSD
- Scanned literature in multiple languages, with per-language verification status:

  | Language | Benchmark status |
  | --- | --- |
  | Chinese (`zh`, incl. vertical `zh-Hant` 古籍) | Verified on the baseline corpus (6 horizontal + 3 vertical pages, single-pass ground truth) |
  | English | Pending — quality gate requires ≥ 8 pages incl. two-column (`scribeforge benchmark --check-only`, #62/#68) |
  | Japanese (incl. vertical 縦書き) | Pending — quality gate requires ≥ 8 pages incl. vertical (#62/#68) |
- PDF, JPG and PNG inputs
- EPUB 3 and DOCX outputs

### Current top priority: ancient books and old-edition scans

A 2026-10-28 review of the pipeline against a 562-page real scan found that
ScribeForge handles **clean modern horizontal print** and book-scale processing
(500–800 pages, resumable, page-granular), but does **not** yet handle
**complex-layout, non-standard, low-quality scans of ancient books and old
editions**. Four P0 gaps were identified: no image preprocessing, no
vertical/right-to-left text support, layout analysis delegated entirely to
MinerU's basic tier, and no chapter/printed-page model.

Handling old books and ancient books — and exporting them faithfully to EPUB and
DOCX — is therefore the **primary development goal** until the P0 gate is met.

The code now includes a preprocessing stage (deskew, deshadow, contrast,
page-adaptive restoration), OCR worker contract v2, chapter/printed-page/page-role
metadata with chapter-based EPUB navigation, glyph-variant folding for comparison,
page-furniture removal, and direction-aware vertical/right-to-left alignment.
These code paths and regression fixtures do not by themselves prove real-engine
accuracy. The current corpora contain six single-pass horizontal pages and three
single-pass vertical pages; the vertical set is below the R4 gate of at least 20
pages, double proofreading, and broader complex-layout coverage. Oracle-ceiling
runs report 0.0000 CER on those fixtures only because the reference text is replayed
with recognition error forced to zero: that measures pipeline text loss, **not OCR
accuracy**. No real-engine end-to-end CER has been measured. See the [Technology
route](./docs/technology-route.md), [Ancient book support](./docs/ancient-book-support.md),
and [current benchmark report](./benchmark/benchmark_report.md). Do not claim
ancient-book support in user-facing material before the R4/R5 gates are passed.

Export used to write one `<p>` per accepted text line, so a scanned page arrived
as 30-odd hard-wrapped fragments — 161 paragraphs for the 36 paragraphs that the
six `benchmark/corpus/v` pages actually contain. `VerifiedPage.blocks()` now
reconstructs paragraphs from line geometry and engine block labels (indent, short
line, line gap, sentence-final punctuation, hyphenless-Latin rules), keeps
headings and footnotes distinct (`<h2>`, `<aside epub:type="footnote">`), and the
six pages recover **36 / 36** paragraphs exactly, with no character lost. The
evidence layer is untouched: `VerifiedPage.lines` stays one entry per accepted
line and every export is re-read and compared block by block.

Export also stopped writing one XHTML file per scan. A verified book now re-flows
into **one document per chapter** (`--layout chapter`, the default once a chapter
tree exists), so a paragraph cut by a page turn is one paragraph again: two
independent signals must agree before lines are joined — the previous page's last
line does not end a sentence and is not a short line, and the next page's first
line is not indented. Every scanned page still leaves an
`epub:type="pagebreak"` marker carrying its printed folio, and the self-check
proves each page appears exactly once, in order, before the file is written.
On the six real transcriptions in `benchmark/corpus/v`, placing the page break
inside the page's longest paragraph rejoins the paragraph on **6 / 6** pages with
the paragraph count and every character unchanged (`pytest tests/test_flow.py -m
benchmark`). `--layout page` keeps the old facsimile shape for comparing against
the scans. See [Export](./docs/export.md) and
[Paragraphs and structural fidelity](./docs/paragraphs.md).

Export also carries what reflow cannot. A scanned page with **no accepted text**
becomes an image, so the book's **cover** (declared `cover-image` plus the EPUB 2
`meta name="cover"`) and its confirmed **plates** (`<figure>` at their own page
break) reach the reader instead of disappearing; a page of prose is still re-flowed,
never mirrored. The raster is copied byte for byte and its SHA-256 is re-derived
from the written archive, so a swapped page image fails the build. On this book the
cover measures **94.05% ink** and no engine reads a line from it, which is why the
rule is ink *plus* position (a picture on the first page of the scan is the cover)
rather than text. DOCX stays text-only and prints what it does not carry.

A disagreement no longer ends in the human queue by default. `scribeforge repair`
re-reads each disputed line from a wider, enlarged crop, stores every re-read as
region-scoped evidence, and accepts a text only when **two independent readers**
agree — the two whole-page engines and (when configured) a vision model re-reading the
same crop. Fresh re-reads of an existing engine are additional evidence, not
independent votes. Original verification risk and supporting crop confidence still
pass through the machine acceptance gate. Rounds stop on budget, when attempts run
out, or when nothing is left to try, and `src/scribeforge/pipeline/rounds.py`'s
`progress()` reports how much of the book was accepted without a person, so the
operator can decide between spot-checking and another round. A vision model's
self-reported confidence is no longer enough on its own: it must corroborate an
engine (issue #76). What this cannot do is see a line that *both* engines missed,
or a glyph both misread the same way — that needs an independent full-page reader
and is listed as the next step. See
[Self-comparison and self-correction](./docs/self-correction.md).

## Planned processing pipeline

```text
Import
  -> page decoding
  -> preprocessing (deskew / deshadow / restoration, page-adaptive)
  -> MinerU analysis
  -> PaddleOCR independent analysis
  -> spatial/text alignment
  -> disagreement + risk scoring
  -> optional cropped VLM verification (explicit opt-in; off by default)
  -> human verification queue
  -> verified structured document
  -> EPUB / DOCX export
```

## Repository structure

```text
src/scribeforge/       Python core
tests/                 unit / integration / contract tests
docs/                  architecture, TDD rules, data model, roadmap
benchmark/             reproducible benchmark fixtures and reports
clients/flutter_desktop/ Flutter desktop end-to-end OCR workflow
.github/workflows/     Python + Flutter CI enforcement
```

## Development status

The repository is in **Phase 3 — desktop workflow integration**, with the Python processing, decision, and export layers implemented. The Flutter client now provides a guided single-book flow for import/open, source identity checks, runtime inspection and setup, resumable processing with page/stage progress, evidence-backed keyboard-assisted human review, separate A/B evaluation of unverified OCR EPUBs, EPUB 3/DOCX export, and a project-safety center for read-only audit, backup, archive verification, and non-overwriting restore. Flutter invokes the local Python CLI through versioned JSON contracts; candidate ratings remain in a source/candidate-hash-bound sidecar and do not affect accepted text or verified export. The shared Flutter visual standards and component rules are in [`design-pattern.md`](./design-pattern.md). Desktop builds are published from `vX.Y.Z` tags (an unsigned installer and a portable ZIP); the OCR Python runtime itself is not bundled — the app prepares it on first run inside its own directory.

**Phase 5 — ancient books and old-edition scans — is now the top development priority**
(see the section above and [Ancient book support](./docs/ancient-book-support.md)).
Its accuracy report is still pending: the review environment has no GPU and no access
to model hosting, so no real A/B/C/D accuracy run has been possible. What does
exist are reproducible pixel-level measurements (preprocessing separability and
residual skew on real corpus pages) — those are not a substitute for CER.

## CLI

```bash
scribeforge runtime-discover-models            # find already-downloaded OCR models (read-only)
scribeforge runtime-discover-models --json     # same, schema-v1 JSON for the desktop client
scribeforge setup --json                       # first-run runtime/model setup (driven by the desktop app)
scribeforge runtime-status --json                 # inspect backend readiness and hardware (incl. optional paddleocr-vl / surya, see docs/multi-engine-adjudication.md)
scribeforge vlm-check --image crop.png --vlm-endpoint http://127.0.0.1:1234/v1 --vlm-model local-vision-model --json # test a VLM endpoint; no project data is changed
scribeforge setup --runtime-root runtime/     # choose a private runtime directory
scribeforge setup --json --cancelable --step-timeout 1800 # cancellable automation with an overall per-step deadline
scribeforge process book.pdf                  # import + process every page
scribeforge process book.pdf --vlm-endpoint http://127.0.0.1:1234/v1 --vlm-model local-vision-model # optional local crop review
scribeforge process book.pdf --store store/ --worker-timeout 600 # per-page OCR deadline
scribeforge status --store store/             # jobs, review queue, observed job time, bottleneck stage, per-engine seconds
scribeforge report --store store/             # timing/risk/review report (add --json, --top N, --compare OLD_JSON); includes per-engine timing, bottleneck stage and slowest pages

The processing report answers "where did the hours go": an `Engine timing`
table shows each OCR engine's measured seconds, its share of all measured job
time and its mean per page, the header names the bottleneck stage, and a
`Slowest pages` section lists the most expensive pages (`--top N`, default
10). Unmeasured jobs render as `—` and are never counted as zero. `status`
shows the same observed-time, bottleneck and per-engine summary per project,
and `report --compare OLD_JSON` diffs two runs — including per-engine timing
deltas — so a threshold or engine change can be judged from data.
scribeforge structure --store store/ --json   # page roles, printed page numbers, chapter tree
scribeforge audit --store store/ --json        # read-only project integrity audit
scribeforge backup --store store/ --out Book.zip # project DB, assets and verified source PDF
scribeforge verify-backup --backup Book.zip     # verify hashes, manifest and SQLite integrity
scribeforge restore --backup Book.zip --to Book-restored.scribeforge # restore to new folder
scribeforge review --store store/             # pairs awaiting a human decision
scribeforge review --store store/ --include-page-furniture # inspect headers/footers/folios
scribeforge resolve --store store/ \
  --page 0 --pair 3 --text "鸦"              # record the accepted reading
scribeforge confirm --store store/ --page 5 \
  --kind blank --reason "empty leaf"        # declare a page has no text
scribeforge export --store store/ --out book.epub   # verified text -> EPUB 3
scribeforge export --store store/ --out book.docx   # verified text -> DOCX
scribeforge export --store store/ --out book.epub --include-page-furniture # keep margins
scribeforge export --store store/ --out book.epub --json           # acceptance report
scribeforge export --store store/ --out book.epub --strict-acceptance # machine-certified only
scribeforge export --store store/ --out book.epub --normalization canonical_variants # derived variants
scribeforge export --store store/ --out book.docx --normalization simplified # OpenCC t2s
scribeforge export --store store/ --out scans.epub --layout page    # facsimile layout
scribeforge export-candidates --store store/ --out-dir comparison/ # raw OCR EPUB candidates
scribeforge export --store store/ --out book.epub \
  --title "书名" --author "作者" --modified 2026-10-20T00:00:00Z
scribeforge benchmark --manifest benchmark/manifest.json \
  --out benchmark/benchmark_report.md         # score MinerU + PaddleOCR
scribeforge alignment-eval --fixtures tests/fixtures/alignment_groundtruth.json \
  --out alignment_report.md                    # #79: alignment accuracy on labelled layouts
```

`process` writes a project store beside the book by default (`<book-stem>.scribeforge`). Each OCR page worker has a 600-second deadline by default; `--worker-timeout SECONDS` configures the per-page limit for `process`, `repair`, and `benchmark`. Worker stdout/stderr are captured to disk with 64 MiB/4 MiB limits rather than accumulated in memory. Timeout or output-limit failures are recorded against the page stage and can be retried without rewriting imported page images, completed OCR evidence, or human decisions. The Flutter workbench adds `--cancelable` and sends a versioned JSON cancel message over the child process's stdin; cancellation terminates the worker process tree, returns exit code `130`, and leaves already-persisted evidence intact. OCR runtimes are shared in the per-user application data folder by default; `setup`, `process`, and `benchmark` accept `--runtime-root` to override it. Run `scribeforge setup --json` once (the desktop client drives it for you) to install the private Python environments and OCR models. Existing model directories are detected and reused; `runtime-discover-models` reports what was found. Use `scribeforge runtime-status --json` to inspect hardware, backend readiness, and private model/cache paths without changing the installation. Exit codes are semantic: `0` every page processed, `1` some pages failed (retryable), `2` fatal setup error (missing file, unsupported source, backend runtime not installed), `130` user cancellation.

`report` renders a deterministic per-project Markdown or schema-v1 JSON summary of page/job outcomes, primary/secondary OCR timestamp spans, risk reasons and open-review ratio. It omits source paths and error strings. Durations cover only each job's latest recorded attempt with valid whole-second timestamps; earlier retries and unavailable intervals are disclosed rather than counted as zero, and the sum is not total book wall time. See [Processing report](./docs/processing-report.md).

`setup --json` streams progress and always writes a final result record. With `--cancelable`, the Flutter setup dialog (or another controller) can send `{"schema_version":1,"type":"cancel"}` on stdin; setup terminates the active installer process tree, persists the interrupted step as `cancelled`, emits the final backend states, and returns `130`. Install/model/health steps have 30-minute/2-hour/5-minute defaults; retries share one overall budget, and `--step-timeout` overrides that budget. The uv bootstrap archive and default Paddle weight identities, verification rules, rollback behavior, and remaining supply-chain gaps are documented in [Runtime Manager](./docs/runtime-manager.md).

Run `scribeforge audit --store store/ --json` before archiving or resuming a project to check SQLite integrity, foreign-key references, source-file SHA-256, and whether every imported page image still exists. The audit opens SQLite read-only and never repairs or changes evidence. Exit code 0 means no findings, 1 means audit findings need attention, and 2 means the audit could not read the project database.

Create a project backup with `scribeforge backup --store store/ --out Book.zip`. The archive includes a consistent SQLite snapshot, all regular project-store files, and each original source document after confirming its recorded SHA-256. Backup is refused while a job is running or when database/page evidence is damaged or the source identity cannot be verified. Existing archives are never overwritten unless `--overwrite` is supplied. Run `scribeforge verify-backup --backup Book.zip` before restoring; `scribeforge restore --backup Book.zip --to Book-restored.scribeforge` verifies member hashes and SQLite integrity, then restores into a new directory without overwriting an existing destination. Internal page-image and source paths are updated to the restored location; processing/review evidence remains intact.

When two engines agree a decision is recorded as `automatic`; a confident VLM reading is recorded as `vlm`. Anything else stays in the review queue for a human decision — ScribeForge never rewrites source OCR. `review` prints each queued pair with both engine readings, the VLM reading (when one exists), its risk score/reasons, and the crop file to inspect; detected page furniture is filtered by default, while `--include-page-furniture` exposes its OCR evidence and classification. The same opt-in on `export` preserves detected headers, footers, and continuous folios; unresolved disagreements still block verified export. `resolve` appends a `human` decision that cites the verification run, both engine runs, and any VLM reading, superseding earlier automatic/VLM decisions on that pair without deleting them.

A scanned book is not a list of rasters. `structure` derives what each page *is*
(cover, copyright, contents, front matter, body, plate, blank), the printed page
number a reader would cite (three separate numbering runs in this book, restarting
at 1), and the chapter tree — from the book's own contents page when an entry can be
proved against the page it points at, otherwise from heading typography. The EPUB
nav then mirrors that tree instead of emitting 562 flat `Page N` entries, each
chapter becomes a real document instead of a nav entry pointing at a flat run of
pages, and every page keeps its printed folio in a page-break marker. Roles are decided from engine report plus
a **measured ink ratio** (this book: blank leaves 0.39%, sparsest text page 2.45%,
body 6-13%, coloured cover 94%): a textless page measuring under 1% is confirmed
blank by the measurement, while anything above it stays blocked until a person says
whether it is a plate or a page the engines failed to read. See
[Book structure](./docs/book-structure.md).

Two facts are never inferred. First, *agreement is not acceptance*: `adjudicate_pair` sends every automatic path through an acceptance gate that refuses text no machine should certify — the replacement character `U+FFFD`, XML-illegal control characters, a pair where both readers admit low confidence, or a pair whose evidence-quality risk exceeds the policy ceiling. Blocked pairs stay in `review_queue`, which lists every undecided pair (not just score-thresholded candidates), so a blocked pair always has a command that can clear it. Second, *an empty page is not a blank page*: a page with zero aligned pairs blocks export until `scribeforge confirm` records who says it carries no text and why. The export report says how much of the book a machine certified (`machine_accepted` vs `human_accepted`, the highest machine-accepted content risk, and the pairs worth a spot check); `--strict-acceptance` refuses while any of those remain. See [The acceptance gate](./docs/acceptance-gate.md).

`export-candidates` writes explicitly **unverified** raw OCR outputs for each requested engine (MinerU and PaddleOCR by default), preserving the source page index in each XHTML spine item. It also writes a `candidate-manifest.json` with source hash, engine version, run IDs, candidate hashes and paths. These files are for visual comparison only and are never accepted by the verified export pipeline. `export` writes the accepted decisions as an EPUB 3 or DOCX file (chosen by the destination extension), re-flowing EPUB into chapter documents with page-break markers (`--layout chapter`, the default when a chapter tree exists; `--layout page` for the facsimile shape; DOCX stays page-by-page), and refuses to run while any page is unverified or any pair is still unresolved, so a partial book can never be exported silently. `--title` and `--author` override the export metadata (the author becomes `dc:creator` in both formats), and `--modified` pins the timestamp for byte-reproducible builds. Every build is re-read and checked against the accepted text before it is written. Verified export defaults to literal `preserve`; explicit `--normalization canonical_variants` or `simplified` creates only a derived reading copy, labels the package policy, and writes an adjacent change report bound to the output SHA-256 without modifying accepted decisions. See [Export](./docs/export.md) and [Export-only normalization](./docs/export-normalization.md).

`ui` opens the desktop review shell over the store: library/job status, an unresolved-pair queue, evidence, page raster, and review crop. Selecting a conflict focuses its region on the source-page preview; `a`/`d` locate the primary/secondary OCR line, while `p` restores the pair region. The `Compare` tab displays both OCR lines side by side and highlights persisted character-level substitutions, insertions, deletions, and punctuation differences. Reviewers can explicitly accept either OCR reading or a VLM reading, or enter literal corrected text; keyboard shortcuts (`1`, `2`, `3`, `n`, `Ctrl+Enter`) keep the common path fast. Source highlights are drawn only on transient previews, and each decision appends a human record with evidence references. See [Desktop shell](./docs/ui.md).

`clients/flutter_desktop` is the Flutter-first, single-book pipeline workspace: import or resume a project, check/relink its source identity, inspect runtime readiness, run OCR with page/stage progress, review OCR/VLM evidence, record explicit human decisions, compare unverified candidate EPUBs, export accepted EPUB 3 or DOCX, and audit/backup/verify/restore projects from **项目安全**. Candidate-fill shortcuts are Alt+1/2/3; Ctrl+Enter records the edited decision. The client communicates with Python through versioned JSON CLI contracts; candidate A/B ratings remain separate from accepted decisions, restore requires explicit confirmation and a new directory, and the client does not silently launch a VLM or auto-accept its suggestions. See the [Flutter UI design pattern](./design-pattern.md) and [Flutter Desktop setup](./clients/flutter_desktop/README.md). A Flutter SDK is required today; prebuilt desktop installers are not yet published.

`benchmark` validates each manifest, image, and reference-text path and rejects missing/blank files, but it does **not** certify that ground truth has been proofread. The declared `ground_truth_review_status` and note are included in the report; the current six horizontal and three vertical pages are single-pass transcriptions, not double-proofread gold. It builds only the requested managed backends and scores CER, applicable WER, punctuation, strict/changed/net line differences, per-page time, and pages/minute. Reports show per-case-equal macro rates alongside raw-count-weighted micro rates (`sum edits / sum reference units`), exact edit/unit denominators, deterministic confidence intervals (Wilson score interval for count-based per-case and micro rates, normal approximation for macro rates, 95% by default), non-exclusive manifest-tag strata, per-language strata with a declared-language coverage line in the header (a language without corpus cases has no row, so unverified multilingual claims stay visible as absences), a reading-order error rate (`RO err rate`, inversions per reference line) in every results table plus a dedicated vertical-text reading-order section, and an optional schema-v1 JSON rendering via `benchmark --report-json`, and — when a case declares reference line geometry, as the oracle ceiling does — spatial missing/extra line counts from greedy one-to-one box matching (IoU >= 0.5), kept separate from strict text-based LCS missing/extra; missing raw counts or geometry in legacy scores produce N/A rather than inferred values. Chinese/Japanese WER is N/A (`not-applicable`) without an implicit segmenter — a whitespace WER above 1.0 on unsegmented Chinese would be a tokenizer artifact (one giant token per line), not recognition quality — while English and other applicable cases declare `whitespace-v1` per row and aggregate WER shows its applicable-case denominator. Add `--include-pipeline` to score variant C through production dual-engine alignment/risk/decision stages; unresolved pairs are omitted rather than guessed and reported as coverage counts. Variant D requires explicit `--include-vlm`, an endpoint, and a model; when opted in, only generated review crops are sent. Remote endpoints require HTTPS and explicit `--allow-remote-vlm`. The Markdown report records both the manifest SHA-256 and a corpus-content SHA-256 over the manifest, every referenced image, and every ground-truth file; the runner rechecks that fingerprint after scoring and refuses to write a report if corpus content changed. Per-case rows prevent an aggregate gain from hiding a hard-page regression. Variants A (MinerU), B (PaddleOCR), C (conservative dual-engine decisions), and D (VLM-assisted decisions through an explicit OpenAI-compatible endpoint) are runnable, but real-engine accuracy remains pending. `--oracle-ceiling` reports 0.0000 CER on the current fixtures by replaying ground truth through the pipeline with OCR error forced to zero; this is a pipeline text-loss ceiling, **not OCR accuracy**. See [Benchmark](./benchmark/README.md) and the [current report](./benchmark/benchmark_report.md). Corpus growth is tracked with `benchmark --annotation-status` (per-language/direction coverage, empty transcriptions, gate verdict; exits 2 until complete).

See:

- [AGENTS.md](./AGENTS.md)
- [Ancient book support (current top priority)](./docs/ancient-book-support.md)
- [Architecture](./docs/architecture.md)
- [Development plan](./docs/development-plan.md)
- [TDD policy](./docs/tdd.md)
- [Data model](./docs/data-model.md)
- [Export](./docs/export.md)
- [Paragraphs and structural fidelity](./docs/paragraphs.md)
- [Self-comparison and self-correction](./docs/self-correction.md)
- [Desktop shell](./docs/ui.md)
- [Flutter Desktop comparison client](./clients/flutter_desktop/README.md)

## Optional Python core and CLI development

Python 3.11 remains the reference runtime. The package metadata allows Python `>=3.10`; CI also exercises the core/CLI on **CPython 3.14.4 on Windows and Linux**. The compatibility job installs the editable development package, checks the CLI entry point, and runs the non-benchmark/non-GPU test suite. Python 3.10 is the declared floor, not a version currently covered by that CI matrix.

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
python -m pip install -U pip
pip install -e ".[dev]"
pytest
```

This host Python version applies to ScribeForge's core and CLI. OCR backends are installed by `scribeforge setup` into separate managed environments, currently provisioned with Python 3.12; Python 3.14.4 compatibility does not imply that MinerU or PaddleOCR are imported into the host environment, nor does this CI job validate model downloads, GPU drivers, or OCR accuracy. See [Model Environments](./docs/model-environments.md).

## Non-goals for the first milestone

Do not spend first-milestone effort on accounts, cloud sync, payments, collaboration, mobile apps, decorative animation, or general-purpose PDF tooling.

The first milestone exists to prove one thing:

> A difficult scanned literary book can be converted into structured text while preserving evidence and surfacing every unresolved uncertainty efficiently.

## License

ScribeForge is released under the **Apache License 2.0** — see [LICENSE](LICENSE).
Runtime-downloaded engines have their own licenses (notably Surya weights under
OpenRAIL-M); see the full inventory in [docs/licenses.md](docs/licenses.md).
Released versions are anchored by git tags and documented in [CHANGELOG.md](CHANGELOG.md)
(current: v0.2.0).

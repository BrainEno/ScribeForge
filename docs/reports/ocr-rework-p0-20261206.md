# OCR 解析与双引擎对齐专项返工报告（P0-1～P0-4）

- **分支**：`arena/fa3b6083-scribeforge`（PR #294，保持开放，等待独立验收）
- **基线**：`714beba`（PR #294 head）
- **代码最终 commit**：`ec6e1fd`（此后所有提交仅修改本报告，`src/`、`tests/` 无改动）
- **提交链**：`e29619d`（P0-1～P0-4 主实现）→ `080dc08`/`5efcfa9`/`828331a`/`4c64db1`（报告）→ `bb3a2f3`/`35db7c6`/`ec6e1fd`（SQLite busy timeout + 混合读写并发测试收敛）→ docs
- **改动规模（相对基线 `714beba`）**：代码 27 文件 +2390 / −261；含本报告共 28 文件 +2703 / −261
- **PR #295 head**（选择性吸收参照）：`0a875ac`
- **报告日期**：2026-12-06

> **结果分类声明**（按验收要求）
>
> | 类别 | 本报告中的内容 |
> |---|---|
> | 真实模型重新推理 | **未执行**（沙箱无 GPU、无 MinerU/Paddle 模型、无 `V..pdf`） |
> | 真实 OCR JSON 离线解析 | **已执行**：真实 MinerU 4.0.12 `page-000017.json` fixture（227 行 middle-JSON，来自 Windows 验收 run，随 #295 提供） |
> | 已有 OCR 结果回放 | **未执行**（无六页 corrected corpus、无 replay-store） |
> | 人工构造合成测试 | **已执行**：P0-3 正负向几何用例、P0-4 trailing_space/punct_width 变体、crop/MFR 非 list 回归、1MB 存储降级 |

---

## 1. 从 #295 吸收 / 未吸收

### 已吸收

| #295 内容 | 处理 | 说明 |
|---|---|---|
| `tests/fixtures/mineru-4.0.12-page-000017.json` | **原样吸收** | 真实 Windows 验收 run 的 middle-JSON，P0-1 的验收标准数据 |
| `PageOCRResult.raw_evidence` 概念 | **吸收并补足** | 见 §3；补 SHA-256、parser version、512KB 内联上限、1MB 存储上限 |
| SQLite `ocr_parse_failures` append-only 表 | **吸收** | schema v21；`record_ocr_parse_failure` / `list_ocr_parse_failures` |
| adapter 严格字符串校验 | **吸收** | `_line`/`_box` 拒绝非 str/非数值，`OCREvidenceError` 单独类型 |
| worker diagnostics 结构 | **吸收并扩展** | 每条含 `code/severity/path/block_index/block_type/value_type/raw/message` |
| schema v21 迁移 | **吸收** | 8 个测试文件的版本断言 20→21 |

### 未吸收（及原因）

| #295 内容 | 原因 |
|---|---|
| `_is_nested_block` 判定（要求子项带 `index` 键） | **真实 fixture 的子项没有 `index` 键**，两版照搬均只产 2 个 block；改为按 parent type ∈ {list, index} 判定 content 为子块列表 |
| `docs/acceptance/mineru-page-17-parser-repair-20261209.md` | 验收文档，其结论基于 #295 的 2-block 行为，与本轮 P0-1 的 20-block 行为不符，不搬运 |
| #295 `test_mineru_content_parsing.py` 的期望值 | 其 `blocks == [("title",0,1),("text",1,13)]` 是"18 子项塌缩成 1 个 text block"的旧契约；P0-1 任务明确要求"不得只展开成 18 行却仍产一个全量 text block" |
| #295 page-17 期望行 `第 七 章` | **fixture 原文是 `第 七章`**（七/章之间无空格）；本轮以 fixture 为准 |

---

## 2. P0-1 MinerU 递归解析与结构保留

### 关键函数（`src/scribeforge/workers/mineru_worker.py`，全量重写）

- `_extract_block`：递归容器（`list`/`index`）→ 空结构父块 + 每个子项独立 block
- `_is_child_block`：按 parent type（而非 bbox）判定子块，兼容无 `index` 键的真实数据
- `_collect_spans` / `_extract_span_item`：InlineSpan 联合类型分派（text/hyperlink/equation_inline/…）
- `_diagnostic` / `_json_safe`：结构化诊断，原始值 JSON-safe 保留
- `build_raw_evidence`：worker 侧证据组装
- `_TEXTUAL_CONTENT_TYPES` vs `_VISUAL_CONTENT_TYPES`：caption/footnote 可提取，table HTML/image payload 不进文本层

### 真实 fixture 前后对照

**输入**：`tests/fixtures/mineru-4.0.12-page-000017.json`（`page_idx` 未标注，blocks = `[paragraph_title, index]`，index 含 18 个子项）

| | #294 基线（修复前） | #295 | 本轮 P0-1 |
|---|---|---|---|
| 结果 | `TypeError: MinerU text content must be a string` | 2 blocks（title + 1 个覆盖 19 行的 text block） | **20 blocks / 19 lines / 0 diagnostics** |
| 目录子项 | 崩溃 | 塌缩进 1 个 text block | **18 个独立 block**，各有 `line_start/line_end` |
| 层级 | — | 不可区分 | `parent_path = pages[0].blocks[1]`，`source_path = pages[0].blocks[1].content[i]` |
| 来源类型 | — | 丢失 | `source_type = text`（子项）/ `index`（容器）/ `paragraph_title`（标题） |
| 阅读顺序 | — | — | `reading_order = 0..19` |

**实测输出**（`tests/test_mineru_page17_fixture.py`）：

```
blocks[0]  = title   (0, 1)   source_type=paragraph_title  source_index=0
blocks[1]  = text    (1, 1)   source_type=index            source_path=pages[0].blocks[1]   ← 空容器父
blocks[2]  = text    (1, 2)   source_path=pages[0].blocks[1].content[0]   parent_path=pages[0].blocks[1]
...
blocks[19] = text    (18,19)  source_path=pages[0].blocks[1].content[17]
line[1].source_paths = ["pages[0].blocks[1].content[0].content[0].content"]
line[18].text = "尾声 1919 年 502"
```

**诊断策略**（未知/无效内容）：
- 合法文本继续提取（`test_non_list_content_never_fabricates_text_via_str_coercion`：混入 dict payload 的页仍产出 `保留正文`）
- 无效节点留诊断 + 原始值：`{"code": "unsupported_dict", "path": "...", "value_type": "object", "raw": {"payload": [1,2,3]}, "severity": "error"}`
- 未知 block type → `unknown_block_type` warning；未知 span type → `unknown_item_type` error
- **不 `str(value)` 强转、不静默丢弃**（两条各有回归测试）

---

## 3. P0-2 原始失败证据（worker → adapter → SQLite → overview）

### 链路

1. **worker** `build_raw_evidence`：`parser_version`（`scribeforge-mineru-worker/3`）、`source_sha256`、`source_bytes`、`captured_at`、`engine/engine_version/page_index/image_path`、`diagnostics_error_count`；**仅在有 error diagnostic 或 parse_error 时**内联完整 middle-JSON（≤512KB，`MAX_INLINE_SOURCE_BYTES`）
2. **protocol** `result_document(..., diagnostics=, raw_evidence=)`（v1/v2 worker 不带这些字段时保持兼容）
3. **adapter** `parse_document`：`parse_error` → 抛 `OCREvidenceError`（**退出码 0 保证 stdout 可读**，不 `sys.exit(3)`）；严格校验 line text/block range
4. **domain** `PageOCRResult.raw_evidence: dict[str, Any] | None`
5. **SQLite** schema **v21**：`record_ocr` 经 `_bounded_evidence_json`（**1MB 两级降级**：先剥 `source_json`，再截 traceback ≤8192，`source_sha256`/`parser_version` 永不丢）；`ocr_parse_failures` append-only（`source_json` >1MB → NULL + `source_json_omitted="exceeds_storage_limit"`）
6. **overview** `ocr_evidence._page_overview`：探测 `raw_evidence_available/diagnostics/parse_failed/parse_failures`
7. **orchestrator** `_run_stage`：捕 `OCREvidenceError` → `record_ocr_parse_failure`；**证据持久化失败走 event_log `evidence_persist_failed`，不掩盖原异常**

### round-trip 证据（实测）

`tests/test_mineru_page17_fixture.py::test_real_page17_contract_and_storage_round_trip`：

```
extract_page(fixture) → build_raw_evidence(sha256=...)
  → protocol.result_document(raw_evidence=...)
  → SubprocessOCREngine.parse_document(...)
  → SQLiteStore.record_ocr(...) → load_ocr_run(run_id)

断言：
  reloaded.raw_evidence == parsed.raw_evidence          # 字节级一致
  reloaded.raw_evidence["source_sha256"] == evidence["source_sha256"]
  reloaded.raw_evidence["source_bytes"] == len(raw_bytes)
  reloaded.raw_evidence["parser_version"].startswith("scribeforge-mineru-worker/")
  reloaded.raw_evidence["engine_version"] == "4.0.12"
  reloaded.raw_evidence["page_index"] == 17
  len(reloaded.lines) == 19 / len(reloaded.blocks) == 20
```

**存储降级**（`test_raw_evidence_over_the_storage_limit_degrades_to_digest`）：1MB+1KB 的 `source_json` → 存储后 `source_sha256`/`parser_version` 保留，JSON 总大小 ≤ 1MB+4KB，`source_json` 被剥离或标记。

**append-only**（`test_ocr_parse_failure_is_append_only_and_round_trips`）：同一失败记录两次 → `list_ocr_parse_failures` 返回 2 条；`error_type/error_path/source_sha256/parser_version/diagnostics/has_source_json` 全部可读。

---

## 4. P0-3 Stage 1 误合并风险修复

### 修改（`src/scribeforge/domain/alignment.py`）

- 新增 `_union_box(lines, indexes)`：一组行的并集 bbox
- `_reconcile_granularity` **Stage 1** 的两个吸收循环（secondary 侧 leftover 吸入 primary 组、primary 侧 leftover 吸入 secondary 组）在 `_runs_are_adjacent` 之后追加：
  `_axes_overlap(_union_box(对面组), leftover.box)`
- docstring 更新：吸收必须"相邻 **且** 跨侧几何重叠"

### 反例验证（合成，钉住任务给的场景）

```
P: 甲乙丙 y=0.10–0.15   S: 甲乙 y=0.10–0.15   S leftover: 丙 y=0.16–0.20
修前：leftover 被吸收（拼接相似度提升）
修后：P=(0,1,2,3) sim=0.75 + S(4) → P=() S=(4,) sim=0.0000  ← 拒绝吸收，保持 unresolved
```

### 测试结果（`tests/test_alignment_granularity.py`，14/14 通过）

| 测试 | 方向 | 结果 |
|---|---|---|
| `test_leftover_below_the_paragraph_region_is_not_absorbed` | 负向（任务反例） | **不合并** ✓ |
| `test_footnote_in_the_other_column_is_not_absorbed` | 负向（双栏脚注） | **不合并** ✓ |
| `test_vertical_page_leftover_across_columns_is_not_absorbed` | 负向（垂直阅读跨栏） | **不合并** ✓ |
| `test_visual_lines_inside_the_paragraph_still_absorb` | 正向（段落↔视觉行） | `sim=1.0000` 全吸收 ✓ |
| 其余 10 个既有粒度测试 | 正/负向 | 全过 ✓ |

**对齐相关 6 个测试文件合计 64 通过。** 未降低任何相似度阈值、未提高置信度门槛、未强行配对。

---

## 5. P0-4「6 个匹配组未进最终文本」根因与修复

### 链路调查方法

`/tmp/trace_pipeline.py`（已失，本轮重建）：真实 fixture 19 行做 primary，secondary 构造 4 个变体（identical / trailing_space / punct_width / one_char），跑 `align_pages → consensus → decisions`，逐阶段计数。

### 根因

**OCR 分行产物的行首尾空白**被 `fold_for_comparison` 当成内容差异：

| 变体（仅 secondary 与 primary 的差异） | 修前 pairs / accepted | 修前 votes | 修后 pairs / accepted | 修后 votes |
|---|---|---|---|---|
| identical | 19 / **19** | engines_agree | 19 / 19 | engines_agree |
| **trailing_space**（每行尾多一个空格） | 18 / **0** | **18× engines_disagree**（sim avg 0.9709 全 ≥0.95） | **19 / 19** | **19× engines_agree** |
| punct_width | 19 / **19** | engines_agree | 19 / 19 | engines_agree |
| one_char（真差异） | — | engines_disagree（正确） | 18 / 0 | engines_disagree（**正确保留**） |

**为什么没进最终文本**：不是 fusion 未实现，也不是 PageOCRResult 过滤——`decisions._engine_agreement` 用**精确字符串比较**分组，`"目录 "` ≠ `"目录"` → 单元素组 → `len(best) < 2` → 返回 `None` → `rationale = engines_disagree` → pair 保持 unresolved → `assembly.assemble_verified_content` 对 unresolved **阻断导出**（这是既有安全设计，未改动）。匹配证据（sim ≥0.95）一直都在，只是被投票层否决。

### 修复（不放宽任何门槛）

| 文件 | 修改 |
|---|---|
| `domain/normalize.py` | `fold_for_comparison` → `fold_chars(text.strip())`：词间空白保留（`New York` ≠ `NewYork`），仅剥离行首尾 |
| `domain/decisions.py` | `summarize_engine_votes`、`_engine_agreement` 三处精确比较改 `text.strip() == x.strip()` |
| `domain/consensus.py` | `_same_reading` 同样 strip |

**未改动**：相似度阈值 0.95、置信度门槛、`machine_blockers`、unresolved 阻断导出的设计、`MAX_GROUP_SIZE_LIMIT`。

### 最终文本影响（合成回放，真实 fixture 行）

```
'目录 ' vs '目录'              -> engines_agree  resolved=True
'第一章 x' vs '第一章 x '       -> engines_agree  resolved=True
'尾声 1919 年 502' vs 同       -> engines_agree  resolved=True
fold: '目录 ' == '目录'  ✓  |  'New York' != 'NewYork'  ✓
```

**回归测试**：
- `test_normalize.py::test_fold_for_comparison_ignores_line_edge_whitespace_only`
- `test_decisions.py::test_engines_agree_ignores_trailing_space_from_line_splitting`
- `test_decisions.py::test_real_inner_text_difference_still_disagrees`（真差异仍 unresolved）

---

## 6. CER / WER / false accept

| 指标 | 结果 |
|---|---|
| CER / WER | **未执行**。本环境无六页 corrected corpus、无 `V..pdf`、无 OCR 运行产物；不提供数字 |
| 漏字 / 误字 | **未执行**（同上） |
| 错误合并 | **合成测试**：P0-3 三个负向用例全部不合并；未观测到新的错误合并 |
| false accept | **未执行**（需可信 GT）。P0-4 修复只作用于"行尾空白"这一非内容差异，`one_char` 真差异变体修后仍 `engines_disagree`（不 accept），未放宽接受条件 |

**V Benchmark 局限**（沿用既有声明）：6 页、单人 GT、缺英日样本，仅作探索性回归；其 OCR 结果**不得**当作人工校订 GT。

---

## 7. 全量测试 / 类型 / CI

| 门禁 | 命令 | 结果 |
|---|---|---|
| 全量测试 | `python -m pytest tests/ --deselect tests/test_runtime_relocation.py::test_real_uv_hash_install_and_console_script_survive_relocation` | **EXIT=0，0 FAILED / 0 ERROR**（约 3400+ 用例，含本轮新增 fixture/round-trip/fold/存储测试） |
| 覆盖率 | pytest-cov | **91.65% ≥ 90%** |
| Ruff check | `ruff check .` | **All checks passed** |
| Ruff format | `ruff format --check .` | **349 files already formatted** |
| mypy | `mypy src` | **Success: no issues found in 127 source files** |
| CI | `gh pr checks 294`，**最终 run（commit `0041bd8`，代码与 `ec6e1fd` 完全一致）** | **10/10 全部 pass**：`Python 3.14.4 core compatibility (windows-latest)` **35m57s**、`(ubuntu-24.04)` 3m02s、`core` 4m07s、`flutter-desktop` 2m32s、`flutter-desktop-windows` 4m07s、`macos-desktop` 2m29s、`package`(Windows) 6m02s、`package`(macOS) 9m27s、`smoke`×2 全过 |
| CI（run `48388439044`，commit `0191100`） | 9 pass / 1 fail：Windows Py3.14 **29m07s PASS**；唯一 fail = `package`(macOS arm64) 被 **GitHub runner 容量取消**（annotation: "The job was not acquired by Runner of type hosted even after multiple attempts"）——**基础设施问题，非代码**，同一 run 的 Windows `package`/`flutter-desktop-windows`/`smoke` 均 pass |
| CI（docs-only run `48403097171`，commit `fd3b80c`） | 8 pass / 1 **cancelled** / 1 未完：`macos-desktop` 同样是 **macOS arm64 runner 容量未 acquire**（"The job was not acquired by Runner of type hosted even after multiple attempts"）——**同一基础设施问题在 docs-only 改动上复现，进一步证明与本轮代码无关** |
| CI（前一 run，commit `ec6e1fd`，代码相同） | **10/10 全 pass**，含 Windows Py3.14 **40m56s**（首次通过，此前基线在该 job 因 `database is locked` 失败） |
| CI（中间 run `48359023819`，commit `080dc08`） | 8 pass / 1 fail / 2 pending：唯一失败 = Windows Py3.14 `test_gpu_memory_scheduling`（barrier flaky，非本轮改动）；`mac package` 曾因 GitHub runner 容量被 cancel（"job was not acquired by Runner"） |

**Windows 失败任务定位（run `48359023819`，job `148500103131`）**：
- 失败测试 = `tests.test_gpu_memory_scheduling::test_memory_budget_caps_effective_concurrency`，`AssertionError: assert 4 == 6`（第三段 18GiB 宽预算 barrier 场景只完成 4 页）
- **该测试本轮未被改动**（`git diff 714beba..e29619d` 不含 `test_gpu_memory_scheduling.py` / 调度代码），本地 Linux 连跑 3 次全过
- 历史波动：同分支 `e63217c` 曾在 `core` 失败、`08788d6`/`99d57c4` 成功、**基线 `714beba` 也在同一 Windows job 失败**（失败的是另一个测试，见 §8.1）
- **结论**：barrier 时序类 flaky，非本轮引入；**不以单次重跑通过证明其消失**

**测试文件变更**（26 files 中的测试部分）：
- 新增 `tests/test_mineru_page17_fixture.py`（7 tests：结构 3 + round-trip 1 + crop/MFR 非 list 3）
- 新增 `tests/test_page_writer_locks.py::test_concurrent_readers_and_writers_wait_instead_of_failing_locked`（混合读写风暴）
- 新增 `tests/fixtures/mineru-4.0.12-page-000017.json`
- `test_mineru_content_parsing.py`：7 个测试更新到 P0-1 新契约（诊断替代抛错、子块展开、caption 独立 block）
- `test_alignment_granularity.py`：+4 正负向测试（14 total）
- `test_normalize.py` / `test_decisions.py`：+3 whitespace 回归
- `test_sqlite_store.py`：+2（1MB 降级、append-only round-trip）
- schema 断言 20→21：8 个文件

---

## 8. 实测环境与命令

### Linux（本报告所有"已执行"项）

```
环境：Linux 6.1.158+ x86_64 / Python 3.11.2（venv: /tmp/v5）
门禁：ruff format --check . && ruff check . && mypy src && pytest tests/ --deselect <relocation>
  → 349 files already formatted / All checks passed / no issues in 127 source files
全量：pytest tests/ -q -x --no-cov --deselect <relocation>
  → /tmp/pytest_head.log EXIT=0（代码最终 commit ec6e1fd 上复跑，约 223s）
CI 命令：python -m pytest -m "not benchmark and not gpu" --no-cov --maxfail=1
  → 本地同命令模拟 /tmp/ci_sim.log EXIT=0（170s；最慢 test_memory_budget_caps_effective_concurrency 10.98s）
分支：arena/fa3b6083-scribeforge（代码最终 ec6e1fd，PR #294 head 见 git log）
```

### 8.1 Windows Py3.14 `SQLite database is locked`（issue #265）排查

**失败机制（从代码与 CI annotation 分析）**：

1. `SQLiteStore._connection()` 原先调用 `sqlite3.connect(path)`，**CPython 默认 `timeout=5.0` 秒**（busy timeout）。
2. `tests/test_page_writer_locks.py::test_many_threads_can_start_and_complete_distinct_page_jobs` 让 **12 个线程 × 3 个 stage** 背靠背执行 `ensure_job`/`start_job`/`complete_job`（每次都是写事务）。
3. Windows 文件锁语义更严格 + CI runner 负载高时，竞争线程等待超过 5 秒 → SQLite 返回 `SQLITE_BUSY` → Python 抛 `OperationalError('database is locked')`。
4. **基线 `714beba` 的同一 Windows job 正是失败在这个测试**（annotation 原文：`OperationalError('database is locked')`，`tests\test_page_writer_locks.py:155`）——**该问题在本轮之前就存在，不是 P0 改动引入的**。

**本轮处理**：

| 动作 | 说明 |
|---|---|
| `SQLiteStore.BUSY_TIMEOUT_SECONDS = 10.0` | 两处 `sqlite3.connect(..., timeout=10)`（CPython 默认 5s 的 2 倍）；**只延长等待，不改任何写入内容**；真正卡死的写者仍会在 10s 后报同样错误（不掩盖死锁）。首轮曾设 30s，但 `start_job` 的项目级 OS 锁会把 12 线程风暴串行放大到数十分钟，故收敛到 10s |
| 新增 `test_concurrent_readers_and_writers_wait_instead_of_failing_locked` | 10 写线程 + 4 读线程混合风暴，断言 `errors == []`，钉住"等待而非立刻 locked"的行为 |
| 既有 12 线程写风暴测试保留 | 写-only 场景继续覆盖 |

**诚实边界**：
- 本轮 Windows CI 的失败**换成了** `test_gpu_memory_scheduling`（barrier flaky），`test_page_writer_locks` 在本轮 run 中**未失败**——但**单次未失败 ≠ 问题消失**（#265 历史上就是"首跑 fail、重跑 pass"）。
- **Windows CI 时长变化（如实记录）**：基线 `714beba` 因锁测试失败被 `--maxfail=1` **早停于 8m49s**；本轮锁测试通过后跑**完整套件**，Windows job 用时 **40m56s**（本地 Linux 同命令 170s，Windows 约 14×）。慢的原因是锁竞争下的 busy wait 串行放大 + 套件不再早停，**不是死锁**（最终 pass）。若后续需要压缩时长，可再调 `BUSY_TIMEOUT_SECONDS` 或拆分并发测试——**本轮以先通过为准，不再反复改动**。
- 10s 超时在更极端的 runner 负载下是否仍足够，**须由后续 Windows CI 多次运行验证**；本环境（Linux、单机）无法复现原始失败。
- **未执行**：Windows 上的多进程（非多线程）并发写、杀进程中断写、防病毒软件占用句柄等更极端场景。

### Windows（本机 **未执行**；仅 GitHub Actions `windows-latest` 部分覆盖）

| 项 | 状态 |
|---|---|
| 真实 page-17 解析（Windows 环境复跑） | **未执行**（无 `D:\` 环境） |
| 11 项验收（真实模型 / replay / 迁移 / 并发…） | **未执行** |
| `SQLite database is locked` 并发复现与测试 | **本地未执行；改由 GitHub Actions `windows-latest` / Python 3.14.4 验证**：基线该 job 失败，本轮 busy timeout + 混合读写并发测试后连续三次 pass（40m56s / 29m07s / 35m57s）。**runner 通过 ≠ 用户本机通过**，仍属外部近似环境 |
| CER/WER 六页语料 | **未执行** |

**说明**：本轮的 fixture 解析是**真实 JSON 离线解析**（数据来自真实 Windows run），不是本机 GPU 推理；P0-3/P0-4 的几何与变体用例是**合成测试**（基于真实 fixture 行文本构造 secondary 变体）。

---

## 9. 未解决问题 / 限制 / 风险

1. **Windows 真实验收 11 项未执行**。`SQLite database is locked` 的**失败机制已定位**（§8.1：默认 5s busy timeout 在 12 线程写风暴下耗尽，基线 `714beba` 同样失败），已加 busy timeout + 混合读写并发测试；**修复后 Windows Py3.14 job 已连续四次通过**（40m56s @ `ec6e1fd`、29m07s @ `0191100`、35m57s @ `0041bd8`、约 63 分钟 @ docs-only `fd3b80c`——四次均为同一份代码或其 docs 后续），基线 `714beba` 同 job 则报 `database is locked`。但历史呈现"首跑 fail、重跑 pass"，且本环境单机通过不构成 Windows 证据，故**不宣称问题已永久消失**，仍建议后续多次运行确认。
2. **CER/WER/false accept 无数字**——缺可信 GT；六页单人语料到位后才可测。
3. **Windows CI 时长代价未优化**：锁测试通过后套件不再被 `--maxfail=1` 早停，Windows Py3.14 job 从基线 8m49s（失败早停）变为 **29–63 分钟**（完整套件 + 锁竞争 busy wait，且受 runner 负载影响）。功能上已 pass，但**时长是本轮引入的新成本**；后续可考虑拆分并发测试、或给 CI 单独更小的 page 数。**本轮以先通过为准，未继续调参**。
4. **P0-4 修复的边界**——只处理行**首尾**空白；若 OCR 在词间产生多余空格（`新 冊`），仍判分歧（**故意保守**，宁可 unresolved）。
5. **`_engine_agreement` 返回的 `selected_text` 保留原文**（可能带尾空格）——比较层 strip，不改写文本；若下游导出需要 trim，属导出层职责，本轮未改。
6. **#295 的验收文档未合并**——其结论基于 2-block 行为，与本轮 20-block 契约冲突；如需保留须重写。
7. **重试/断点续跑、人工裁决保护、历史项目打开**——本轮未改动这些路径（`adjudication.py`/`assembly.py`/`risk.py` 未动），依赖既有测试覆盖；**未新增**针对它们的测试。

---

## 10. 结论

- **P0-1**：真实 page-17 无 TypeError，19 行完整提取，18 子项独立 block + 层级 + 来源可追溯，未知内容诊断不丢不造。
- **P0-2**：raw JSON + SHA-256 + parser version 全链路 worker→adapter→SQLite→overview 可读，round-trip 字节一致，1MB 降级与 append-only 有回归测试。
- **P0-3**：Stage 1 吸收加跨侧几何约束，任务反例不合并，正向段落↔视觉行仍协调；未降阈值。
- **P0-4**：找到并修复「匹配组不进最终文本」真因（行首尾空白导致 `engines_disagree`），trailing_space 变体从 0/19 → 19/19 accepted，真差异仍拒绝；未放宽接受门槛。
- **门禁**：`0041bd8`/`ec6e1fd` 代码上全量 pytest **EXIT=0**、`ruff format --check` 349 files、`ruff check` All checks passed、`mypy src` 127 files no issues；**CI 10/10 全 pass（含 Windows Py3.14 35m57s）**，此前一轮仅因 macOS runner 容量取消 1 项（基础设施，非代码）。
- **issue #265**：锁定失败机制已定位并缓解（busy timeout 5s→10s + 混合并发测试），基线同样失败证明非本轮引入；**Windows Py3.14 首次在本轮通过，但单次通过不宣称问题永久消失**（历史就是"首跑 fail、重跑 pass"）。
- **PR #294 保持开放**，等待独立验收；未合并 #294/#295，未新建第三个 PR。

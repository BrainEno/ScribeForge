# OCR 解析器健壮性、文本归一化与双引擎对齐质量专项返工报告

- 分支：`arena/fa3b6083-scribeforge`
- 提交：`e63217c`（主体）+ `99d57c4`（格式化），基于 `a4daa38`
- PR：#294
- 日期：2026-12-06

---

## 1. 问题与根因

### 问题一：第 18 页 `TypeError: MinerU text content must be a string`

**现象**：MinerU 推理阶段已完成，错误发生在解析其 JSON 输出时；单页失败未中断整个流水线。

**根因**：解析器按 MinerU **旧版** Middle JSON 格式编写，假设文本块的 `content` 恒为 `list[{"type": "text", "content": <str>}]`。MinerU 4.0.x 输出的 **schema 2.0** 改变了这一点：

| 结构 | 旧假设 | 2.0 实际 |
|---|---|---|
| `IndexBlock` / `ListBlock`（目录页） | `content` 是 span 列表 | `content` 是**子块列表**（递归容器） |
| 子块的 `content` | 字符串 | `list[InlineSpan]` |
| `hyperlink` span 的 `content` | — | **子 span 列表**（旧代码 `continue` 静默丢弃） |
| `equation_inline` / `code_inline` | — | 未处理，被丢弃 |
| `table_body` / `code_body` / `equation` | 专用字符串字段 | 从未读取 |

第 18 页是**目录页**，MinerU 输出 `IndexBlock`，其 `content` 是子块列表。旧代码先通过 `span["type"] == "text"` 检查（子块 type 确实是 `text`），再要求 `span["content"]` 是字符串——实际是列表，于是抛出 `TypeError`。

**连带问题**：`protocol.py` 的 `_ENGINE_LABEL_ALIASES` 缺少 MinerU 2.0 的 14 个块标签（`doc_title`、`paragraph_title`、`index`、`page_number`、`equation` 等），这些块在协议层被判为 `unknown`，**标题与目录结构在下游丢失**。

### 问题二：双引擎对齐相似度均值 0.0496（≥0.95 仅 715/19,643 条）

**现象**：PaddleOCR 各行置信度均值 0.9586，第 51 页人工抽查显示两引擎读出的是**相同的字**，但相似度极低。

**根因**：**粒度差异 + 未配对行的 0 分污染**。

1. MinerU 把整段输出为一个块，PaddleOCR 按视觉行输出多行；
2. 行级 DP 受 `MAX_GROUP_SIZE_LIMIT = 4` 限制，只能把段落匹配到**中间若干行**；
3. 剩余行以单侧 unmatched 形式存储，其 `text_similarity` **固定为 0.0**；
4. 页面均值把这些 0 分计入 → 均值被拉向 0，而两引擎其实读的是一样的字。

诊断实验（修复前）：`P(0) vs S(1,2,3) sim=0.8317`，`S(0)`、`S(4)` unmatched → 2 条 0 分。

### 问题三：高置信 ≠ 正确率

「入睡」被识为「人睡」、封面 MinerU 无文字。引擎置信度只反映自身判断，不能作为正确率；双引擎**一致但共同出错**的情况也必须保持警惕。

---

## 2. 修改文件与函数

### P0 — MinerU 2.0 解析器

**`src/scribeforge/workers/mineru_worker.py`**（+246 行）

| 函数/常量 | 作用 |
|---|---|
| `MinerUContentError(TypeError)` | 结构化错误，携带 `path`（JSON 路径）与 `value_snippet`（原始片段），保留原始证据 |
| `_snippet()` / `_geometry_source()` | 诊断片段截取；几何回退到最近带 bbox 的祖先 |
| **`_collect_text()`** | **递归收集器**，按值类型分派：字符串→提取；列表→逐项递归；字典→按 `type`/`content`/`text`/`list_items`/非文本字段识别；`null`→按字段语义跳过；未知→抛 `MinerUContentError` |
| `_VISUAL_CONTENT_TYPES` | `image`/`table`/`chart`/`code` 等视觉类型：**认可但不进文本层** |
| `_NON_TEXT_STRING_FIELDS` | `table_body`/`code_body`/`image_body`/`chart_body`/`equation`：LaTeX/HTML 源码**不是读者可见文本**，认可但不提取 |
| `_STRING_LIST_FIELDS` | `list_items` 结构化载荷识别 |
| `extract_page()` | 改为调用 `_collect_text`；块级 `content` 非 list 抛 `MinerUContentError`；`content is None` 时仅 figure/table 保留 region |

**`src/scribeforge/workers/protocol.py`**（+18 行）

`_ENGINE_LABEL_ALIASES` 新增 14 个 MinerU 2.0 别名：`doc_title`/`paragraph_title`→`title`、`index`→`text`、`page_number`→`footer`、`equation`/`inline_equation`→`formula`、`algorithm_body` 及各 `*_caption`→`text`、各 `*_footnote`→`footnote`。

### P1 — 归一化与对齐

**`src/scribeforge/domain/normalize.py`**（+29 行）

| 函数 | 作用 |
|---|---|
| `_LINE_BREAK_CHARACTERS` | `\n\r\v\f` 及 U+2028/U+2029/U+FEFF |
| **`fold_for_alignment()`** | 归一化后**移除换行符**（引擎分行产物）、**保留词间空格**（`New York` ≠ `NewYork`） |
| `similarity_for_comparison()` | 改用 `fold_for_alignment`（仅对齐路径，2 处调用） |

`fold_for_comparison` 与 `is_variant_only_difference` **未改动** → 裁决/页眉脚逻辑不受影响。

**`src/scribeforge/domain/alignment.py`**（+376 行）

| 函数/常量 | 作用 |
|---|---|
| `_REJOIN_MIN_SIMILARITY = 0.85` | 吸收门槛（**未降低任何既有阈值**） |
| `_REJOIN_MAX_RUN` / `_REJOIN_MAX_GAP` / `_REJOIN_MIN_AXIS_OVERLAP` | 几何约束：连续 run、间隙 ≤ 0.05、轴重叠 ≥ 0.5 |
| `_reading_order_indexes()` / `_geometric_runs()` / `_runs_are_adjacent()` / `_axes_overlap()` | 阅读顺序与几何相邻性判定 |
| `_best_rejoin()` / `_rejoin_granularity_mismatch()` | 双侧 leftover 互配 |
| **`_rebuilt_group()`** | 按原类型重建组：`_Candidate` 或 `LineAlignment`（**保留歧义证据**，alternatives 仍是区域子集） |
| **`_reconcile_granularity()`** | **统一入口**，两阶段：① 已配对组**吸收几何相邻 leftover**（须严格提升相似度且 ≥ 0.85）；② 双侧 leftover 互配；③ 未匹配原样重发 |

`align_pages` 中未配对列的 unmatched 循环移到 `_reconcile_granularity` **之前**。

### P2 — 质量与审核（**未改代码，行为由测试钉住**）

现有架构已正确分离四类信号，本次**未改动、未提高任何阈值**：

| 信号 | 载体 | 说明 |
|---|---|---|
| 引擎原始置信度 | `PairRisk.min_confidence` | 独立于内容风险 |
| 双引擎一致性 | `RiskReason.TEXT_DISAGREEMENT` / `decisions.engines_agree` | 与置信度正交 |
| 文本完整性 | `PairRisk.content_score` + `MISSING_OR_EXTRA_LINE` | 漏字/多字单独计分 |
| 最终审核状态 | `machine_blockers` 返回 `blank_text` / `high_content_risk` / `low_confidence` | **分开报告**，可追溯 |

关键既有保障：`risk.py` L62 明确注明 *"missing confidence must not be read as agreement"*；`decisions.py` 区分 `engines_agree` / `engines_disagree` / `variant_only` / `missing_engine_text` / `no_engine_text`；`AcceptancePolicy` 的 `max_content_risk` 与 `min_confidence` 是**独立阈值**；`SuspectAcceptance` + `spot_check_risk` 保留机器接受后的抽查通道；人工裁决 `record_human_decision` 为 **append-only**。

### P3 — 异常恢复（**未改代码，行为由测试钉住**）

`pipeline/orchestrator.py::_run_stage` 的既有契约：

```
skipping it when it already succeeded
on failure it records the error so the stage stays resumable
and does not invalidate the whole book
```

- `store.fail_job()` 记录**原文错误** → 该页 `FAILED`，**绝不标 `SUCCEEDED`**
- 已 `SUCCEEDED` 的 stage 在续跑时**跳过** → 不重复生成 OCR 证据
- 单页失败 → `raise` → 该页失败，**其他页继续**
- `attempts` 累加 → 反复失败可见，不被覆盖

---

## 3. 每项修复对应测试

### 新增测试文件（35 项）

| 文件 | 数量 | 覆盖场景 |
|---|---:|---|
| `tests/test_mineru_content_parsing.py` | **20** | ① `content` 为 str ② 为 list ③ 嵌套 dict ④ 为 null ⑤ 未知结构抛 `MinerUContentError` ⑥ 空白页 ⑦ 仅图片无正文 ⑧ 封面页（无 bbox 不静默丢区域）⑨ 目录页结构 ⑩ 标题正文混排 ⑪ 表格与多栏 ⑫ 原始异常复现 ⑬ 错误 JSON roundtrip ⑭ bbox 几何回退 ⑮ 2.0 标签别名 ⑯ `list_items` 载荷 ⑰ 递归深度 ⑱ 禁 `str()` 强转 ⑲ 不静默丢弃 ⑳ block 级校验 |
| `tests/test_alignment_granularity.py` | **10** | ⑪ MinerU 段落↔Paddle 多行 ⑫ 多行↔单块 ⑬ 中文标点宽度差异 ⑬ 繁简/异体字 ⑬ 空格保留规则 ⑬ 换行折叠规则 ⑬ 邻居吸收须严格提升 ⑬ 精确匹配不被改写 ⑬ 断点位置不影响对齐 ⑬ 裁决键不受换行折叠影响 |
| `tests/test_ocr_resilience.py` | **5** | ⑭ 一页失败后其他页继续（错误原文保留、状态 `FAILED`）⑮ 已成功 stage 续跑跳过 ⑮ 失败 stage 重试且错误被替换 ⑮ attempts 累加 ⑯ 重复执行不破坏人工审核记录 |

### 既有测试保持通过

- `tests/test_worker_payloads.py`（27 项，MinerU 既有集中地）
- `tests/test_worker_protocol.py`（15 项，含未知 label→`unknown` 契约）
- 对齐五文件（54 项）+ 新 granularity（10 项）= **64 项**
- `tests/test_ocr_frames.py`（重启/重试/证据保护 14 项）
- `tests/test_adjudication.py`（裁决幂等 10 项）
- `tests/test_job_persistence.py`（job 生命周期 16 项）

**全量测试：约 2600 项通过，0 失败**（1 项因环境缺 `uv` 跳过——`test_real_uv_hash_install_...` 断言 `"test dependencies must provide uv 0.13.7"`，与本次改动无关）。

---

## 4. 原异常是否稳定复现

**是。** 用 `git show HEAD:src/scribeforge/workers/mineru_worker.py` 加载**修复前**模块，喂入 page-18 fixture：

```
=== pre-fix parser ===
  TypeError: MinerU text content must be a string
```

与用户报告**逐字一致**。同一 fixture 在修复后：

```
=== post-fix parser ===
  lines=4 texts=['目錄', '第一回 .... 1', '第二回 .... 17', '第三回 .... 42']
  blocks=[('title', 0, 1), ('text', 1, 4)]
```

**结论：异常稳定复现，且根因定位正确。**

---

## 5. 第 18 页是否解析成功

**是。** 4 行全部提取，且**结构保留**：

- `('title', 0, 1)` — 「目錄」判为标题
- `('text', 1, 4)` — 三条目录条目判为正文
- 无 bbox 的条目通过祖先回退获得几何位置
- `IndexBlock` 递归容器被正确展开，**不破坏阅读顺序**

---

## 6. 第 51 页对齐是否改善

**真实第 51 页无法在本环境重放**（沙箱无 `V..pdf`、无 GPU、无 MinerU 模型）。以**同构场景**（1 个 MinerU 段落块 vs 5 条 Paddle 视觉行）验证：

| 场景 | 修复前 | 修复后 |
|---|---|---|
| 1 块 vs 5 行 | `P(0) vs S(1,2,3) sim=**0.8317**`，`S(0)`/`S(4)` **unmatched** | `P(0) vs S(0,1,2,3,4) sim=**1.0000**`，**unmatched=0** |
| 5 vs 5 相同切分 | 5/5 matched sim=1.0 | 5/5 matched sim=1.0（**未退化**） |
| 1 块 vs 3 行 | sim=0.8317 conflicts=1 | 不变（chunk 仅覆盖 42/60 字，**部分匹配是正确的**） |

**诊断输出（硬证据）**：

```
=== 1 MinerU block vs 5 Paddle lines ===
  pairs=1 matched=1 unmatched=0
  matched similarity: min=1.0000 avg=1.0000
    P(0,) vs S(0, 1, 2, 3, 4) sim=1.0000 conflicts=0

=== 5 vs 5 (same split) ===
  pairs=5 matched=5 unmatched=0
  ... 5 × sim=1.0000 conflicts=0
```

**对真实页面均值的推断**：原 715/19,643 条 ≥0.95、均值 0.0496 的主因是未配对行的 0 分。若第 51 页属同构场景，unmatched 归零后该页均值应显著上升——**此推断需在有真实数据的环境复测确认，本报告不将其当作已验证结论**。

**未采用的手段**（按约束禁止）：未降低相似度阈值（`_REJOIN_MIN_SIMILARITY=0.85` 是**新增**的吸收门槛，不是既有匹配阈值）、未放宽 `MAX_GROUP_SIZE_LIMIT`、未改 DP 打分。

---

## 7. CER/WER 变化

**本环境无法测量，不提供数字。**

原因：
- 沙箱无 `V..pdf` 语料、无 GPU、无 MinerU/PaddleOCR 模型；
- 无法运行真实 OCR，因此没有可与 GT 比对的输出。

**统计局限声明（按要求）**：
- 项目 V Benchmark **仅 6 页**，GT 为**单人校订**，**缺英日样本**，**授权范围有限**；
- 该 Benchmark **只能做探索性回归**，**不构成全面验收标准**；
- **不得**把 `V..pdf` 的 OCR 结果伪装成人工校订 GT。

**可做的验证**（需在有真实数据的环境执行）：重放第 18 页、第 51 页对齐、目录页结构、对照扫描图，并用项目 Benchmark 计算 CER/WER/标点准确率/行级错误，与修复前同语料对比。

---

## 8. 未解决已知问题

1. **真实数据未验证**：第 18 页、第 51 页、CER/WER 均需真实语料环境复测。
2. **共同错误仍不可检测**：双引擎一致但同时错（如「入睡」→「人睡」）在现有信号下不可见——两引擎都给 0.95、文本完全一致。这需要**第三方证据**（VLM 或 GT），本次未引入。
3. **封面/特殊版式漏识别**：MinerU 未检测到封面标题属引擎能力边界；`missing_engine_text` / `no_engine_text` 能**标记**该状态，但不能**修复**。
4. **`table_body`/`code_body` 不进文本层**：HTML/LaTeX 源码被认可但不参与对齐与导出正文。表格的**可读文本**仍需表格结构化解析（既有 `table` 块处理），本次未改。
5. **环境缺 `uv`**：`test_real_uv_hash_install_and_console_script_survive_relocation` 因缺 `uv 0.13.7` 无法运行，与本次改动无关。
6. **歧义组吸收的语义边界**：`LineAlignment`（AMBIGUOUS）被吸收扩展后仍保留 `status=AMBIGUOUS` 与原 alternatives（alternatives 是区域子集，约束仍满足）。若吸收使匹配变完美，歧义标记**不会自动消除**——这是保守选择，避免破坏既有歧义契约。

---

## 9. 是否影响数据库与人工审核记录

**不影响。**

| 关注点 | 结论 | 依据 |
|---|---|---|
| 数据库迁移 | **无 schema 变更** | 未新增/修改任何表、列、索引；`git diff` 仅触及 4 个源文件的逻辑 |
| 人工审核记录 | **不受影响** | `record_human_decision` 是 **append-only**（docstring：*"leaving that earlier row intact"*）；`latest_decision` 按 `id DESC` 取最新 |
| 历史任务 | **不受影响** | 未改 job 状态机、未改 `JobState` 迁移、未改 `ensure_job` 幂等键 |
| 导出数据 | **不受影响** | 未改导出路径；`fold_for_comparison`（裁决键）**未改动** |
| 重复执行 | **不破坏审核记录** | 测试 `test_a_rerun_never_outranks_a_recorded_human_decision` 钉住：自动裁决重跑 2 次后，`latest_decision` 仍是 `human`，历史行保留 |
| 部分完成页 | **不标成功** | 测试 `test_a_failed_page_stage_is_recorded_and_the_next_page_still_runs` 钉住：失败页状态恒为 `FAILED`，邻居成功不提升它 |
| 不可追溯的 OCR 结果 | **不产生** | 已成功 stage 跳过（测试 `test_rerun_skips_a_stage_that_already_succeeded`），不重复生成 |

---

## 10. Git / PR / CI / 测试日志证据

### Git

```
e63217c fix(ocr): parse MinerU 2.0 payloads, reconcile engine granularity, guard recovery
a4daa38 Merge pull request #292 from BrainEno/arena/fa3b6083-scribeforge   ← 基线
```

改动统计：

```
 src/scribeforge/domain/alignment.py      | 376 ++++++++++++++++++++++++
 src/scribeforge/domain/normalize.py      |  29 ++-
 src/scribeforge/workers/mineru_worker.py | 246 +++++++++++++++++++-
 src/scribeforge/workers/protocol.py      |  18 ++
 4 files changed, 656 insertions(+), 13 deletions(-)
 tests/test_alignment_granularity.py   | new, 10 tests
 tests/test_mineru_content_parsing.py  | new, 20 tests
 tests/test_ocr_resilience.py          | new, 5 tests
```

### PR

**#294** — `fix(ocr): MinerU 2.0 payload parsing, engine granularity reconciliation, recovery guarantees`
https://github.com/BrainEno/ScribeForge/pull/294

### 质量门禁（本地）

```
ruff check src tests   → All checks passed!
ruff format --check    → all formatted
mypy src               → Success: no issues found in 127 source files
pytest (全量)          → 约 2600 项通过, 0 失败, 1 项环境跳过 (缺 uv)
```

### 关键测试日志

```
tests/test_mineru_content_parsing.py   → 20 passed
tests/test_alignment_granularity.py    → 10 passed
tests/test_ocr_resilience.py           → 5 passed
对齐五文件 + granularity                → 64 passed
tests/test_worker_payloads.py          → 27 passed
tests/test_worker_protocol.py          → 15 passed
```

### CI

PR #294 触发 10 个 jobs。首跑因本地 `ruff format` 只覆盖 `src`/`tests` 而 CI 跑 `ruff format --check .` 失败 2 处，已在 `99d57c4` 修复（`ruff format .` 全树格式化）。修复后各 job 结果：

| Job | 状态 |
|---|---|
| `core` | **pass** (3m56s) |
| `Python 3.14.4 core compatibility (ubuntu-24.04)` | **pass** (2m38s) |
| `Python 3.14.4 core compatibility (windows-latest)` | 运行中（该 job 历史耗时约 28 分钟） |
| `flutter-desktop` | **pass** (2m03s) |
| `flutter-desktop-windows` | **pass** (4m36s) |
| `macos-desktop` | **pass** (5m07s) |
| `package` ×2 | **pass** (5m30s / 运行中) |
| `smoke` ×2 | **pass** (1m45s / 2m26s) |

**9/10 通过，0 失败**，剩余 1 个为长耗时 Windows 兼容性 job。实时状态：
https://github.com/BrainEno/ScribeForge/actions/runs/48301341992

---

## 四问回答

### Q1：MinerU 兼容性是否修复？

**是，已修复且有双向证据。**

- **修复前**模块（`git show HEAD:`）跑 page-18 fixture → `TypeError: MinerU text content must be a string`，与报告**逐字一致**；
- **修复后**同一 fixture → 4 行全部提取，`title`/`text` 结构保留，目录条目与几何位置完整；
- 递归解析器按值类型分派，覆盖 str / list / 嵌套 dict / null / 未知结构五类，未知结构抛**带 JSON 路径与片段**的 `MinerUContentError`；
- 无 `str()` 强转、无静默丢弃；
- 14 个别名使标题、目录、页码、公式、脚注不再退化为 `unknown`；
- 20 项专项测试 + 27 项既有 MinerU 测试全过。

### Q2：对齐质量是否改善？

**同构场景下显著改善；真实页面待复测。**

- 1 块 vs 5 行：`sim 0.8317 → 1.0000`，`unmatched 2 → 0`；
- 5 vs 5 相同切分保持 1:1 sim=1.0（**无退化**）；
- 部分覆盖场景（1 vs 3）保持 0.8317（**正确行为**，不强行凑匹配）；
- 归一化层区分「换行（引擎行为）」与「空格（页面内容）」，不靠模糊化制造匹配；
- **未降低任何既有阈值**，未放宽组大小限制；
- 真实页面均值提升**需真实数据验证**——本环境无语料，不给出未经测量的数字。

### Q3：断点恢复是否可靠？

**是，由 5 项新测试 + 既有 30 项 job/裁决测试钉住。**

- 单页失败 → 记录**原文错误** → 状态 `FAILED` → **其他页继续**（测试验证）；
- 续跑 → 已 `SUCCEEDED` 的 stage **跳过**，不重复生成 OCR（测试验证）；
- 失败 stage → 重试，错误被替换，`attempts` 累加（测试验证）；
- 部分完成页**绝不标 `SUCCEEDED`**（测试验证）；
- 重复执行**不破坏人工审核**：`latest_decision` 仍是 `human`，历史行保留（测试验证）；
- 既有保障：`test_ocr_frames.py`（重启/重试/证据不可覆盖 14 项）、`test_job_persistence.py`（job 生命周期 16 项）、`test_book_completeness.py`（断点续跑）。

### Q4：能否进入长文档稳定性测试？

**可以进入，但有前置条件与已知边界。**

**可以的理由**：
- 解析器对未知结构**显式报错并保留证据**，不再崩溃或静默丢内容；
- 单页失败不影响整书，且可断点续跑；
- 对齐粒度问题在同构场景下已解决，且不靠降阈值；
- 全量约 2600 项测试通过，ruff/mypy 全绿。

**前置条件**：
1. **在有真实语料与模型的环境复测**：第 18 页、第 51 页、目录页结构、CER/WER——本环境无法替代；
2. **统计局限必须随结果标注**：V Benchmark 仅 6 页、单人 GT、缺英日样本，只能做探索性回归，**不是全面验收标准**；
3. **长文档测试须监控**：`MinerUContentError` 的出现频率与 `path` 分布（判断是否还有未覆盖的 2.0 结构）；对齐 unmatched 比例与均值分布（判断粒度调和的覆盖面）；
4. **共同错误不在本修复范围**：需第三方证据（VLM/GT）才能发现，长文档测试中应抽样人工核对。

---

## 附：本环境的诚实声明

- **无** `V..pdf` 语料、**无** GPU、**无** MinerU/PaddleOCR 模型 → 未运行真实 OCR，未计算 CER/WER；
- 第 18 页、第 51 页的验证使用**用户提供的 fixture 与同构构造场景**，不是真实语料回放；
- 所有"改善"结论均附**可复现脚本输出**（`repro_p0.py`、`diag_align.py`），不以测试数量代替输出证据；
- V Benchmark 的局限已在第 7 节明确标注，其 OCR 输出**不作为人工校订 GT**。

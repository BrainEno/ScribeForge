# MinerU 4.0.12 第 18 物理页解析器返工验收

日期：2026-12-09  
范围：`page_index=17`（第 18 个物理页面）的 MinerU middle-JSON 解析、结构化诊断、证据持久化与回归测试。  
结论：**真实异常 JSON 已可离线解析，原有 `TypeError` 已消除；未伪造第 50/51 页输入，也未声称对齐或 CER/WER 已改善。**

## 1. 证据与根因

用户提供的真实文件：

- 原路径：`ScribeForge-Acceptance-20261209\mineru-raw-page-17\page-000017.json`
- 仓库回归夹具：`tests/fixtures/mineru-4.0.12-page-000017.json`
- 夹具 SHA-256：`99698eb4c191dfb1f48ee07dc815571f6e9e71a7a89af3d17ccdf7013cffc480`
- 生产者：MinerU `4.0.12`，`tier=basic`，`parse_mode=ocr`

失败页包含两个顶层 block：

1. `paragraph_title`，内容为普通字符串 span；
2. `index`，其 18 个 `type="text"` item 的 `content` 都是 `list[dict]`，最内层 `content` 才是字符串。

旧实现同时假设：

- block 的 `content` 必须是 list；
- text item 的 `content` 必须是 str。

因此第二个 block 的第 0 个 item 触发：

```text
TypeError: MinerU text content must be a string
```

## 2. 解析前后对照

| 项目 | 修复前 | 修复后 |
|---|---|---|
| 真实第 18 物理页 | 整页失败 | 解析成功 |
| 文本行 | 0，异常中止 | 19 行 |
| 字符数 | 0 | 333 |
| 顶层结构 | 未输出 | 2 个 block |
| 嵌套 `index` 文本 | 无法到达 | 18 行全部保留 |
| 诊断 | 只有异常堆栈 | 0 条诊断；合法嵌套结构被识别 |
| 原始 block 类型 | 未保留 | `paragraph_title`、`index` 均保留 |
| 原始 bbox / index / 阅读顺序 | 未保留 | 保留在 worker evidence 中 |
| 非文本/未知内容 | 可能静默跳过 | 保留 block、raw content 与结构化诊断 |

修复后 block 摘要：

```text
(title, source_type=paragraph_title, source_index=0, lines=0..1)
(text,  source_type=index,           source_index=1, lines=1..19)
```

## 3. 实际提取文本

以下文本直接来自真实 JSON，没有归一化、纠错或人工改写：

```text
目录
第一章 本尼·普鲁费恩，一个大傻瓜蛋，活人溜溜球，溜达到远手点
第 二 章 全病帮 41
第三章 速变艺术家斯坦西尔饰演了八个人 60
第四章 埃斯特做了鼻子整形手术 99
第 五 章 斯坦西尔险险乎与鳄鱼一起上西天 117
第六章 普鲁费恩回到了街面上 142
第 七章 她悬挂在西面的墙上 162
第八章 蕾切尔取回了溜溜球，鲁尼唱了一支歌曲，
斯坦西尔拜访了布拉迪·奇克立茨 227
第 九 章蒙多根的故事 245
第 十 章 各种组合的青年人相聚 300
第十一章 福斯托·马伊斯特罗尔忏悔录 328
第十二章 事情不很有趣 379
第十三章 溜溜球的拉线显示一种心态 403
第十四章 恋爱中的 V. 433
第十五章 沙哈 456
第十六章 瓦莱塔 466
尾声 1919 年 502
```

## 4. 异常结构覆盖

| 结构 / 场景 | 处理 | 回归测试 |
|---|---|---|
| `str` | 原文输出为一行 | `test_mineru_content_extractor_accepts_supported_shapes` |
| `list[str/dict]` | 按源顺序递归展开；inline span 直接拼接，不插入字符 | 同上 |
| 嵌套 `dict` | 递归读取受支持的 text/equation/code/hyperlink span | 同上 |
| 真实 `list[dict]` index item | 每个目录项输出一行 | `test_mineru_real_page_17_nested_index_content_is_preserved` |
| `null` block content | 文本 block 记录 `null_content`；figure/table 作为合法无文本区域保留 | `test_mineru_unsupported_content_is_diagnosed_without_losing_the_block` |
| 数字、布尔等未知 primitive | 记录 `unsupported_content_type`，保留 raw 值与 block | 同上 |
| 未知 item type | 记录 `unknown_item_type`，保留完整 raw item | `test_mineru_mixed_content_keeps_valid_text_and_reports_each_bad_item` |
| 未知 block type | canonical label 为 `unknown`，同时保留 `source_type` | `test_mineru_preserves_unknown_and_non_text_block_evidence` |
| figure/table/body | 保留结构区域和 raw content，不伪装成正文 | 同上 |
| table caption + table body | caption 保留为可读文本，table body 保留为结构证据 | `test_mineru_nested_table_caption_remains_readable_text` |
| 有效项与无效项混合 | 有效文本继续输出，每个无效项单独诊断 | `test_mineru_mixed_content_keeps_valid_text_and_reports_each_bad_item` |
| 非字符串 worker line/token/version | adapter 明确拒绝，不再 `str(value)` 强转 | `tests/test_subprocess_adapter.py` |
| 真实夹具全链路 | worker contract → adapter → SQLite → load 保留 19 行与 evidence | `test_mineru_real_page_17_contract_and_storage_round_trip` |

## 5. 主要代码变更

- `src/scribeforge/workers/mineru_worker.py`
  - 新增递归、类型安全的内容提取；
  - 支持 string/list/dict/null，并诊断未知结构；
  - 保留原始 block 类型、index、bbox、阅读顺序、source path；
  - 保留非文本 block 与 raw content；
  - 嵌套 caption 与 body 分离，避免 table parent 隐藏 caption。
- `src/scribeforge/workers/protocol.py`
  - 增加 MinerU 4 block label aliases；
  - contract v2 可携带结构化 `diagnostics`。
- `src/scribeforge/adapters/subprocess_ocr.py`
  - 严格校验 line/token/engine version 为字符串；
  - 将 diagnostics 与 source evidence 保留到 `PageOCRResult.raw_evidence`。
- `src/scribeforge/domain/ocr.py`
  - `PageOCRResult` 增加可选 `raw_evidence`。
- `src/scribeforge/storage/sqlite.py`
  - schema v21 新增可空 `engine_runs.raw_evidence_json`；
  - OCR run 保存/读取该 evidence；
  - v20 升级为 additive migration，不重写历史行。
- `src/scribeforge/storage/ocr_evidence.py`
  - page overview 返回 `raw_evidence_available` 与 `diagnostics`。
- `docs/ocr-worker-contract.md`
  - 更新 diagnostics、source evidence、MinerU 递归提取与 v21 持久化契约。

## 6. 测试结果

环境：Linux sandbox，Python 3.11.2，项目 `.venv`。

```text
.venv/bin/python -m pytest -m 'not gpu and not benchmark'
2299 passed, 17 deselected, 4 warnings in 196.83s
Total coverage: 92.17% (required: 90%)
```

静态检查：

```text
.venv/bin/ruff format --check .   # 343 files already formatted
.venv/bin/ruff check .            # All checks passed!
.venv/bin/mypy src                 # Success: no issues found in 127 source files
```

四个 warning 均来自既有测试：ZIP 重复成员警告与 `immutable=False` 弃用警告，不是本次失败。

## 7. 数据库与人工复核影响

- 新 schema 为 v21，只增加一个可空 JSON 列；历史 OCR run 的该列为 `NULL`，不会伪造旧证据。
- 人工决策、review candidate、verification、export 表结构未改。
- 现有 canonical OCR line/block 内容与导出语义不变。
- `ocr-evidence --section page` 现在可看到每个 OCR run 是否有 worker evidence 及其 diagnostics。
- 与现有 schema 门禁一致，旧版本程序不能打开 v21 store；升级前应备份数据库。数据迁移本身不删除历史记录。

## 8. 复现方式

直接回放真实夹具：

```sh
PYTHONPATH=src .venv/bin/python - <<'PY'
import json
from pathlib import Path
from scribeforge.workers.mineru_worker import extract_page

raw = json.loads(Path("tests/fixtures/mineru-4.0.12-page-000017.json").read_text())
diagnostics = []
lines, blocks = extract_page(raw, diagnostics=diagnostics)
print(len(lines), len(blocks), len(diagnostics))
print("\n".join(line["text"] for line in lines))
PY
```

预期输出：`19 2 0`，随后是本报告第 3 节的 19 行文本。

运行相关回归：

```sh
.venv/bin/python -m pytest \
  tests/test_worker_payloads.py \
  tests/test_worker_protocol.py \
  tests/test_subprocess_adapter.py \
  tests/test_sqlite_store.py \
  tests/test_layout_evidence.py \
  tests/test_alignment_multiline.py \
  tests/test_worker_alignment_contract.py \
  tests/test_new_backends.py \
  -q --no-cov
```

## 9. 未验证项与边界

- 第 50/51 页原始 JSON 尚未提供，因此没有第 51 页对齐改善结论。
- 没有重新运行 MinerU/PaddleOCR 模型；本次是对真实 MinerU 原始输出的离线解析回放。
- 没有计算 CER/WER、标点准确率或行指标，不把解析成功等同于识别准确率。
- 验收报告中提到的 crop/MFR `block.content` 非 list 变体仍缺少对应原始 JSON；本实现已覆盖 string/dict/null 类型分支，但该真实 crop 变体仍需原始样本验证。
- 本次没有修改双引擎归一化、对齐、置信度解释或 recovery 逻辑。
- 当前变更为工作区修改，未提交、未创建 PR、未运行远程 CI。

## 10. 就绪判断

**第 18 物理页的 MinerU 解析回归已就绪。** 建议下一步用同一份 `V..pdf` 和现有 replay store 重跑第 18 物理页，确认 adapter/orchestrator/数据库全链路后，再继续第 51 页对齐和长文档稳定性测试。

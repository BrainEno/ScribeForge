# ScribeForge

**本地优先、可追溯证据的扫描书籍数字化工具。**

ScribeForge 把扫描书变成高置信、可追溯的数字文本，并把通过验证的结果导出为 EPUB 3 与 DOCX。

本项目不重复造 OCR 引擎。它调度多个 OCR / 文档分析引擎，检出它们的分歧，保留页面级证据，把不确定的部分交给人工复核，并可选择让视觉语言模型查看指定裁切区域。**VLM 复核默认关闭；未显式启用并配置前不会发送任何页面图像。** 每一条被接受的决策都能追溯到原始扫描页。

**[English](./README.md)** · [文档](./docs/) · [发布版本](https://github.com/BrainEno/ScribeForge/releases) · [更新日志](./CHANGELOG.md)

---

## 目前真正能做什么

| 能力 | 状态 |
| --- | --- |
| 可断点续跑、按页粒度的整书处理（500–800 页） | 可用 |
| 双引擎 OCR（MinerU + PaddleOCR）与空间/文本对齐 | 可用 |
| 保留证据的人工复核队列 | 可用 |
| 通过验证的 EPUB 3 与 DOCX 导出 | 可用 |
| 章节树、印刷页码、页面角色、段落重排 | 可用 |
| 空白页 / 图版的确认与承载 | 可用 |
| 项目审计、备份、备份校验、还原 | 可用 |
| 古籍、复杂版式、低质量扫描 | **尚不支持** —— 见[古籍支持](./docs/ancient-book-support.md) |
| 实测的真实引擎 CER/WER | **尚无** —— 审查环境没有 GPU，也无法访问模型托管 |

有两件事从不靠推测。第一，**一致不等于接受**：每条自动路径仍要过一道验收闸门，拒绝任何机器不该认证的文本（`U+FFFD`、XML 非法控制字符、双方都低置信、证据质量风险超过策略上限）。第二，**空页不等于空白页**：一条对齐配对都没有的页面会阻止导出，直到有人记录该页确实没有文字。详见[验收闸门](./docs/acceptance-gate.md)。

---

## 安装

正式版本由 `main` 上的 `vX.Y.Z` 标签发布，且只会发布 CI 已经通过的提交。

| 平台 | 下载 | 说明 |
| --- | --- | --- |
| Windows 10/11 x64 | [`ScribeForge-Setup-x64.exe`](https://github.com/BrainEno/ScribeForge/releases/latest) | 每用户安装，无需管理员权限 |
| Windows 便携版 | `ScribeForge-windows-x64.zip` | 解压后运行 `scribeforge_desktop.exe` |
| macOS 11+（Apple 芯片与 Intel 通用） | `ScribeForge-macos-universal.dmg` | 打开镜像，把 `ScribeForge.app` 拖进「应用程序」 |

用同一发布页面的 `SHA256SUMS.txt` 校验下载文件：

```bash
sha256sum -c SHA256SUMS.txt        # Linux
shasum -a 256 -c SHA256SUMS.txt    # macOS
# Windows PowerShell：Get-FileHash <文件> -Algorithm SHA256
```

**这些构建是未签名的。** 仓库暂无代码签名证书，因此 Windows 的 SmartScreen 警告与 macOS 的「无法验证开发者」提示属预期行为。

- **Windows** —— 点击 *更多信息 → 仍要运行*，或先核对 SHA-256。
- **macOS** —— 在 Finder 中右键点按 `ScribeForge.app` 并选择**打开**，或在「系统设置 → 隐私与安全性」中允许。除非你已自行核对过校验和，否则不要用 `xattr -d com.apple.quarantine` 绕过。

安装器只复制程序文件，**不会**安装 Python、写入系统目录或在后台下载模型。下面所有事情都在应用内由你决定。

---

## 最初的五分钟

桌面端是唯一受支持的入口，全程无需终端。

| 步骤 | 你会看到 | 需要做什么 |
| --- | --- | --- |
| 1. 检查本机 | GPU / 内存 / 运行目录 / 磁盘预算 | 无；空间不足会直接告诉你还差多少 |
| 2. 准备引擎 | 私有 Python 3.12 环境、MinerU、PaddleOCR | 点击 **安装全部后端**（首次约 15–20 GB，这是估算值不是实测值） |
| 3. 准备模型 | 自动检测本机已有模型，标记「将跳过下载」 | 若模型已在别处：**查找本机已有模型 → 使用这些模型** |
| 4. 示例自检 | 用内置示例证明两个引擎真的能跑，并给出结果 | 无；失败时只需修复坏掉的那个引擎 |

向导结束时会直接给出**去导入书籍**，而不是把你送回设置页。

配置期间的保证：

- **只写自己的目录** —— 默认 `%LOCALAPPDATA%\ScribeForge\runtime`（Windows）、`~/Library/Application Support/ScribeForge`（macOS）、`~/.local/share/ScribeForge`（Linux）。可在向导或**设置 → 本地模型**中改到其它磁盘。
- **不重复下载** —— 已在本机的模型（托管的，或你指定的目录）在重装、修复、升级时都会复用，且先校验哈希。
- **可随时中断** —— 取消或失败都不留下半成品，已完成的部分保留，之后可断点续装。
- **默认隐私** —— VLM 复核关闭，未启用前不会有一张页面图像离开这台机器。

## 使用流程

1. **导入**扫描 PDF、JPG 或 PNG，然后 **处理 → 开始处理**。失败的页面可单独重试，不需要重建整本书。
2. **复核**把每对有分歧的配对照原页并排呈现。点选候选只会填入编辑框——点击**记录人工决策**才算接受文本。两个引擎的读数、VLM 读数（若有）、风险原因与裁切图都作为证据保留。
3. **导出**生成一个被重新读取并校验过的 EPUB 3 或 DOCX。导出前检查会先列出所有未解决项。

辅助界面：**候选比较**按页对比两个引擎的未验证 EPUB（只记录质量评价，绝不改动已接受文本）；**项目安全**做审计、备份、校验与还原，且不覆盖任何已有目录；**设置**管理运行时、模型与 VLM 配置。

点右上角**使用帮助**可看到四步向导、复核快捷键与证据规则。`scribeforge runtime-status --json` 与 `scribeforge runtime-discover-models --json` 暴露与界面相同的机器可读信息。

---

## 开发

### 从源码构建桌面端

需要：Git、Flutter 3.47.7 stable、平台对应的桌面构建工具（见 `flutter doctor`），以及能创建 venv 的系统 Python（3.11，或 CI 已验证的 3.14.4）。**不需要**预先创建 `.venv`、安装 CLI 或先下载模型。

```bash
git clone https://github.com/BrainEno/ScribeForge.git
cd ScribeForge/clients/flutter_desktop
./tool/bootstrap_desktop.sh          # Windows：.\tool\bootstrap_desktop.ps1
flutter run -d macos                 # 或 -d windows
```

仓库**故意不提交**任何平台目录（`macos/`、`windows/`、`linux/`）。引导脚本与每个 CI 任务都用 `flutter create --platforms=<os> --project-name scribeforge_desktop .` 现场生成，因此生成出来的 runner 代码不会在 Git 里腐烂。请**先**格式化、分析、测试，**再**生成脚手架：`flutter create` 会覆盖 `analysis_options.yaml`，并往工作树里塞模板的 `lib/main.dart`。

如果处理核心未连接，**设置 → 后端环境** 提供**自动创建后端环境**。这个开发用后端与应用托管的 Python 3.12 OCR 环境彼此独立。

### Python 核心与 CLI

Python 3.11 是参考运行时。包元数据允许 `>=3.10`；CI 还会在 **CPython 3.14.4（Windows 与 Linux）** 上跑核心与 CLI。3.10 是声明的最低版本，不是当前 CI 矩阵中的版本。

```bash
python -m venv .venv
source .venv/bin/activate      # Windows：.venv\Scripts\activate
python -m pip install -U pip
pip install -e ".[dev]"
pytest -m "not benchmark and not gpu"
```

CI 同样强制的本地闸门：

```bash
python -m ruff check .
python -m ruff format --check .
python -m mypy src
```

这个宿主机 Python 只服务于 ScribeForge 自身的核心。OCR 后端由 `scribeforge setup` 装进各自独立的托管环境，目前是 Python 3.12；3.14.4 兼容**不**意味着 MinerU 或 PaddleOCR 能被导入宿主机环境。见[模型环境](./docs/model-environments.md)。

### 仓库结构

```text
src/scribeforge/           Python 核心（管线、验证、导出）
tests/                     单元 / 集成 / 契约测试
clients/flutter_desktop/   Flutter 桌面工作台（唯一 UI 客户端）
benchmark/                 可复现的样例与报告
packaging/                 Windows（Inno Setup）与 macOS（.app/.dmg）打包
docs/                      架构、策略、使用指南
.github/workflows/         Python、Flutter、打包与发布自动化
```

---

## CLI

CLI 是应用的本地后端，也是自动化入口。执行 `scribeforge --help` 可看到全部 39 个子命令；核心路径是：

```bash
scribeforge setup --json                       # 首次运行时与模型配置
scribeforge process book.pdf                   # 导入并处理每一页
scribeforge status --store book.scribeforge    # 任务、复核队列、耗时
scribeforge review --store book.scribeforge    # 等待人工决策的配对
scribeforge resolve --store book.scribeforge --page 0 --pair 3 --text "鸦"
scribeforge export --store book.scribeforge --out book.epub
scribeforge export --store book.scribeforge --out book.docx
```

值得知道的保护性命令：

```bash
scribeforge audit --store book.scribeforge --json        # 只读完整性检查
scribeforge backup --store book.scribeforge --out Book.zip
scribeforge verify-backup --backup Book.zip
scribeforge restore --backup Book.zip --to Book-restored.scribeforge
scribeforge runtime-discover-models --json                # 复用已在本机的模型
```

退出码有语义：`0` 全部页面处理完成，`1` 部分页面失败（可重试），`2` 致命配置或用法错误，`130` 用户取消。

完整命令参考、处理报告格式、验收闸门与基准方法都在 [docs/](./docs/)：见[导出](./docs/export.md)、[书籍结构](./docs/book-structure.md)、[验收闸门](./docs/acceptance-gate.md)、[自比较与自校正](./docs/self-correction.md)。

---

## 语言支持

按现有语料如实说明：

| 语言 | 基准状态 |
| --- | --- |
| 中文（`zh`），含竖排 `zh-Hant` | 仅基线语料（6 页横排 + 3 页竖排，单遍转写） |
| 英文 | **待定** —— 闸门要求 ≥ 8 页且含双栏（`scribeforge benchmark --check-only`） |
| 日文（含竖排 縦書き） | **待定** —— 闸门要求 ≥ 8 页且含竖排 |

**没有任何真实引擎的端到端 CER 被测量过。** `--oracle-ceiling` 在当前样例上报告 0.0000 CER，只是因为把参考文本回放、强制识别错误为零；那衡量的是管线文本损失，**不是 OCR 准确率**。在[古籍支持](./docs/ancient-book-support.md)的 R4/R5 闸门通过前，古籍与多语言宣称始终保持关闭。

---

## 核心原则

- **忠实转录优先于流畅改写。** 没有任何一层会悄悄改写原文。
- **证据优先于置信度。** 每个验证过的片段都能追溯到页面坐标与原始图像。
- **多引擎分歧是信号。** 独立输出会被对齐并比较，而不是盲信某一个模型。
- **人工复核是异常驱动的。** 只复核未解决或高风险的区域，而不是重读整本书。
- **本地优先。** 原书留在你自己的机器上。
- **默认 TDD。** 每次行为变更都先写一个失败的测试。
- **基准驱动。** 由真实扫描页决定留下哪个模型或哪条管线。

## 首个里程碑的非目标

账号、云同步、支付、协作、移动端、装饰性动画、通用 PDF 工具。这个里程碑只为证明一件事：

> 一本难以处理的扫描文学书，可以被转成结构化文本，同时保留证据、并高效地把每一处未解决的不确定性呈现出来。

## 文档

- [发布流程](./docs/release-process.md) —— 不变量、发布前清单、回滚
- [开发计划](./docs/development-plan.md) —— 阶段与闸门
- [架构](./docs/architecture.md) —— 分层与边界
- [TDD 政策](./docs/tdd.md)
- [数据模型](./docs/data-model.md)
- [导出](./docs/export.md) · [段落](./docs/paragraphs.md) · [导出一致性规范化](./docs/export-normalization.md)
- [验收闸门](./docs/acceptance-gate.md) · [自比较与自校正](./docs/self-correction.md)
- [书籍结构](./docs/book-structure.md) · [字形变体](./docs/glyph-variants.md)
- [运行时管理](./docs/runtime-manager.md) · [模型环境](./docs/model-environments.md)
- [Windows 桌面分发](./docs/windows-desktop-distribution.md)
- [Flutter 桌面客户端](./clients/flutter_desktop/README.md) · [UI 设计规范](./design-pattern.md)
- [中文使用指南](./docs/user-guide-zh.md)
- [AGENTS.md](./AGENTS.md)

## 许可证

Apache License 2.0 —— 见 [LICENSE](LICENSE)。运行时下载的引擎各有自己的许可证（尤其是 Surya 权重使用 OpenRAIL-M）；完整清单见 [docs/licenses.md](docs/licenses.md)。

发布版本以 git 标签为准，记录在 [CHANGELOG.md](./CHANGELOG.md)（当前：v0.2.0）。

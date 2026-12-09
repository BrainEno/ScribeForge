# 迭代与发布流程 / Iteration and release process

本文是本仓库**唯一**的发布流程定义。任何人（包括自动化 agent）要发一个
`vX.Y.Z`，都必须按这里的顺序做；跳步意味着发布任务会失败，而不是发出一份
不完整的东西。

读者：维护者、reviewer、以及在本仓库上工作的 AI agent。

---

## 0. 不变量（Invariants）

这些约束由代码或 CI 强制，不靠自觉：

| 不变量 | 强制点 |
| --- | --- |
| 发布产物必须是**可安装的安装器**，不能只有源码包 | `release.yml` 的 `verify-assets` 步骤 + `PLATFORM_ASSETS` |
| 标签只能指向 `main` 上 CI 已全绿的提交 | `release.yml` 的 `validate` job（`git merge-base --is-ancestor`） |
| 每个平台的 manifest 必须出现在同一次发布里 | `release_gate.py verify-assets` |
| 六个版本号必须完全一致 | `release_gate.py check` |
| 冻结后端不需要用户装 Python | `macos-desktop.yml` / `windows-desktop.yml` 的清空 PATH 冒烟测试 |
| 未签名事实必须写在发布说明里 | `render_release_notes` 的固定段落（有测试守护） |

---

## 1. 日常迭代（feature / fix）

1. **开分支**：从 `main` 拉一个短分支（agent 工作分支由平台提供）。
2. **先写失败的测试**：本仓库按 [docs/tdd.md](./tdd.md) 工作。没有测试证明
   行为变了，改动会被 reviewer 打回。
3. **本地跑四道闸**（约 3–5 分钟）：

   ```bash
   python -m ruff check .
   python -m ruff format --check .
   python -m mypy src
   python -m pytest -m "not benchmark and not gpu" --no-cov -q
   ```

4. **Flutter 侧**（改了 `clients/flutter_desktop/` 时）：

   ```bash
   cd clients/flutter_desktop
   dart format --set-exit-if-changed .
   flutter analyze
   flutter test
   ```

   本仓库**不提交平台目录**（`macos/`、`windows/`、`linux/`）。它们是
   `flutter create --platforms=<os> --project-name scribeforge_desktop .`
   现场生成的，避免生成代码在 Git 里腐烂。CI 的每个平台 job 都自己生成。
5. **开 PR**，在 PR 描述里写清楚：改了什么、为什么、怎么验证的、
   **哪些没验证**（例如"未在 macOS 上本地运行"）。
6. **等所有检查绿**。合入 `main` 用 squash，保持 `main` 上每个提交都可发布。

### 判定"绿"的标准

- 必需门：`core`、`flutter-desktop`、`flutter-desktop-windows`、`macos-desktop`
- 条件门：`package`、所有 `Python 3.*`（来自 `pyproject.toml` 的 matrix）
- 任何一个 `cancelled` 不算绿——重跑，不要解释成"没关系"。

---

## 2. 发布前检查（Release readiness）

发布是**独立的一次提交**，不夹带功能改动。按顺序：

### 2.1 版本号同步（六处，必须一致）

`release_gate.py check --version X.Y.Z` 会逐一核对，缺一处就退出 1：

1. `pyproject.toml` → `[project] version`
2. `src/scribeforge/__init__.py` → `__version__`
3. `packaging/windows/ScribeForge.iss` → `#define MyAppVersion`
4. `clients/flutter_desktop/pubspec.yaml` → `version: X.Y.Z+N`
5. `CHANGELOG.md` → 存在 `## [X.Y.Z] - YYYY-MM-DD` 小节，且**有内容**
6. `README.md` → 含 `vX.Y.Z`（当前版本指针）

同时把 `CHANGELOG.md` 的 `## [Unreleased]` 提升为新版本小节，并留一个空的
`## [Unreleased]`；末尾的比较链接也要更新。

### 2.2 CHANGELOG 规则

- 用 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) 的
  `Added / Changed / Fixed / Removed`，不要自创分类。
- 每条写**用户能观察到的行为**，不是"重构了 X"。
- 破坏性变更必须单独标注，并给出迁移步骤。
- 一节里不要重复出现同名小节（`### Added` 出现两次是 bug）。

### 2.3 打包脚本自检

非 macOS / 非 Windows 机器至少做语法校验：

```bash
bash -n packaging/macos/build_app.sh packaging/macos/make_icns.sh \
        packaging/macos/make_dmg.sh packaging/macos/verify_dmg.sh
```

Windows 侧由 `packaging/windows/Test-*.ps1` 在 CI 里执行。**本地跑不了就如实说
"只在 CI 验证"，不要声称本地已产出 dmg。**

### 2.4 合并，等 main 全绿

标签必须打在 `main` 上的提交。检查项来自
`repos/{owner}/{repo}/commits/{sha}/check-runs`，`release_gate.py checks`
会拒绝：缺必需门、结论不是 `success`、或同名的多次尝试里最新一次不是绿。

---

## 3. 打标签与发布

```bash
git checkout main && git pull
git tag -a v0.2.0 -m "ScribeForge v0.2.0"
git push origin v0.2.0
```

`release.yml` 随即启动：

```
validate ──┬── build-windows  ──┐
           └── build-macos    ──┴── publish
```

- **validate**：解析标签 → 校验版本一致性 → 校验该提交的 CI 检查已绿。
- **build-\***：**复用** `windows-desktop.yml` / `macos-desktop.yml`,
  与 CI 完全同一套步骤。发布之所以可信，是因为它没有第二条构建路径。
- **publish**：分别校验两个平台各自的 `SHA256SUMS.txt` → `merge-sums` 合并
  → `verify-assets` 断言 `.exe` 与 `.dmg` 都在 → 渲染中英双语说明 →
  `gh release create`。

手动补发（例如某平台构建超时后重跑成功）用 `workflow_dispatch` 传已存在的
标签即可；`publish` 对已存在的 Release 走 `--clobber` 更新路径。

### 产物清单

| 平台 | 必需 | 可选 |
| --- | --- | --- |
| Windows | `ScribeForge-Setup-x64.exe` | `ScribeForge-windows-x64.zip` |
| macOS | `ScribeForge-macos-universal.dmg` | — |
| 通用 | `SHA256SUMS.txt` | — |

新增平台时，同时改 `PLATFORM_ASSETS`、对应 reusable workflow、
`release.yml` 的 build/download 步骤，以及 `REQUIRED_CHECKS`。四处缺一不可。

---

## 4. 发布后验证（Post-release）

发布任务自己已经做了大部分，但仍需人确认：

1. Release 页面有 3 个以上资产，且 `SHA256SUMS.txt` 能对上（重新下载后
   `shasum -a 256 -c SHA256SUMS.txt`）。
2. 在**真机**上装一次：Windows 双击安装器、macOS 挂载 dmg 拖入应用程序，
   确认首次启动能进向导。
3. macOS 未签名提示的措辞与实际一致；发布说明里的 Gatekeeper 步骤能走通。
4. 版本号在应用内「关于」与 `--version` 输出里都是 `X.Y.Z`。
5. 如果任一失败：**不要删 Release**。修问题、发 `X.Y.(Z+1)`，并在新版本
   CHANGELOG 里写明上个版本哪里坏了、影响谁、怎么迁移。已发布版本是历史记录。

---

## 5. 回滚策略

- **撤回**不能代替修复：`gh release edit --draft` 可以把版本转为草稿，
  但已下载的安装包仍在用户机器上，必须在下一版里修。
- 应用回滚：旧版安装器覆盖安装即可。用户数据（stores、模型）在用户目录，
  安装器不删除；卸载也保留（见 `packaging/windows/README.md` 的升级测试）。
- 数据格式变更必须向前兼容一个版本，否则 `scribeforge` 的
  `--strict-acceptance` 与迁移路径会失效。

---

## 6. 常见失败与处置

| 现象 | 原因 | 处置 |
| --- | --- | --- |
| `validate` 报"不在 main 上" | 标签打在分支提交 | 删标签，合并后重打 |
| `validate` 报缺 `macos-desktop` | 该提交的 CI 还没跑 macOS | 等 main 的 CI，或确认 workflow 是否被跳过 |
| `verify-assets` 报缺 `.dmg` | macOS 打包 job 失败/超时 | 重跑该 job，用同一标签重新发布 |
| `merge-sums` 报重名 | 两个平台产出了同名文件 | 让产物名带平台后缀 |
| macOS job 在 `flutter create` 后失败 | Runner 缓存了旧脚手架 | 该 job 不缓存 `build/`，检查 `flutter --version` |
| 安装后后端报 `ModuleNotFoundError` | 新依赖没进 PyInstaller | 用 `pyinstaller` 单装的干净环境复现，见 CHANGELOG 0.2.0 的 `typing_extensions` 案例 |
| 提交后 PR 上**没有任何检查** | 上一个提交由 `GITHUB_TOKEN` 推送（如自动化机器人），而 GitHub 不会为它触发其他 workflow | 推一个空提交重跑：`git commit --allow-empty -m "ci: re-run" && git push` |
| `dart format --set-exit-if-changed` 失败但本机无 Dart SDK | 只能在有 Flutter 的环境里产出真实格式 | 用 CI 跑 `dart format` 并把结果提交回分支，不要靠猜格式规则 |
| `The job was not acquired by Runner of type hosted even after multiple attempts` | macOS runner 容量不足 —— **基础设施问题，与代码无关**。重跑后通常立刻拿到机器 | `gh run rerun <run-id> --failed`。不要为了"修好它"去改代码 |
| macOS 打包失败但该 commit 在 main 上刚成功（如 `Install from the disk image`） | 打标签时的临时环境问题；release 复用与 CI 完全相同的 job，代码没有第二条路径 | 先 `gh run rerun <run-id> --failed` 确认；只有重跑仍失败才当成真实缺陷排查 |

---

## 7. Agent 工作约定

- 一切改动都在自己的工作分支上，**不要**直接推 `main`。
- 报告必须如实列出：本地能验证什么、只能在 CI 验证什么。macOS/Windows
  打包脚本在 Linux 上最多只能 `bash -n`。
- 不要为了让 CI 变绿而删测试或放宽断言；先找根因。
- 发布前请用户确认版本号与日期，不要自行决定 `1.0.0` 这类里程碑版本。

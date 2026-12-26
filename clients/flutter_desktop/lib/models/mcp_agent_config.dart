import 'dart:convert';

/// Supported MCP client configuration formats for local AI agent proofreading.
enum McpAgentClientPreset { opencode, claudeOrCursor, genericCli }

/// Prompt presets tailored to local coding / multimodal proofreading agents.
enum McpProofreadingPromptMode { fullVisualProofread, repeatedPatternsOnly }

/// Generates ready-to-paste MCP client configurations and universal agent
/// proofreading prompts for ScribeForge's `mcp-server` stdio interface.
abstract final class McpAgentConfigBuilder {
  static const String serverName = 'scribeforge-proofreader';

  /// Placeholder shown when no project store is currently open.
  static const String defaultStorePlaceholder =
      '<你的项目目录，例如 E:\\ScribeForge-bench\\V.scribeforge>';

  static String normalizedStorePath(String? storePath) {
    final trimmed = storePath?.trim() ?? '';
    return trimmed.isEmpty ? defaultStorePlaceholder : trimmed;
  }

  static String normalizedExecutable(String? executable) {
    final trimmed = executable?.trim() ?? '';
    return trimmed.isEmpty ? 'scribeforge' : trimmed;
  }

  static List<String> serverCommandArgs({
    required String? storePath,
    int? projectId,
  }) {
    final args = <String>[
      'mcp-server',
      '--store',
      normalizedStorePath(storePath),
    ];
    if (projectId != null) {
      args.addAll(<String>['--project-id', '$projectId']);
    }
    return args;
  }

  /// Generates the formatted configuration snippet for the chosen MCP client.
  static String buildClientConfig({
    required McpAgentClientPreset preset,
    required String? executable,
    required String? storePath,
    int? projectId,
  }) {
    final exe = normalizedExecutable(executable);
    final args = serverCommandArgs(storePath: storePath, projectId: projectId);
    const encoder = JsonEncoder.withIndent('  ');

    switch (preset) {
      case McpAgentClientPreset.opencode:
        return encoder.convert(<String, Object?>{
          'mcp': <String, Object?>{
            serverName: <String, Object?>{
              'type': 'local',
              'command': <String>[exe, ...args],
              'enabled': true,
            },
          },
        });
      case McpAgentClientPreset.claudeOrCursor:
        return encoder.convert(<String, Object?>{
          'mcpServers': <String, Object?>{
            serverName: <String, Object?>{'command': exe, 'args': args},
          },
        });
      case McpAgentClientPreset.genericCli:
        final quoted = <String>[
          exe,
          ...args,
        ].map((part) => part.contains(' ') ? '"$part"' : part).join(' ');
        return quoted;
    }
  }

  static String configFilenameHint(McpAgentClientPreset preset) =>
      switch (preset) {
        McpAgentClientPreset.opencode => 'opencode.json（项目根目录或全局配置）',
        McpAgentClientPreset.claudeOrCursor =>
          'mcp.json / claude_desktop_config.json',
        McpAgentClientPreset.genericCli => '任意支持 stdio MCP 的客户端启动命令',
      };

  /// Builds a universal, model-agnostic proofreading prompt suitable for
  /// OpenCode, Claude Code, Cursor, or local small/medium multimodal agents.
  static String buildUniversalPrompt({
    required McpProofreadingPromptMode mode,
    String? projectTitle,
    int? pendingReviewCount,
  }) {
    final bookLine = (projectTitle != null && projectTitle.trim().isNotEmpty)
        ? '当前待校对书籍：《${projectTitle.trim()}》'
              '${pendingReviewCount != null && pendingReviewCount > 0 ? '（待复核约 $pendingReviewCount 条）' : ''}。\n'
        : '';

    if (mode == McpProofreadingPromptMode.repeatedPatternsOnly) {
      return '''你现在是 ScribeForge 扫描书籍校对助手，负责通过 `$serverName` MCP 工具清理全书高频重复 OCR 分歧。
$bookLine请严格按以下步骤执行：
1. 调用 `scribeforge_project_summary` 查看当前未决分歧总数和风险分布。
2. 调用 `scribeforge_list_repeated_patterns`（建议 `min_occurrences=3`）列出全书反复出现的单一冲突（例如中英文标点差异 `:`/`：`、引号缺失、常见形近字误识）。
3. 对每个确认属于明显排版/标点统一规则或固定 OCR 误识的模式：
   - 先调用 `scribeforge_apply_pattern_decision` 并设 `dry_run=true` 抽检样本上下文；
   - 确认无误后设 `dry_run=false` 批量裁决，并在 `rationale` 中写明判断依据。
4. 遇到依赖语境、无法一刀切的模式（例如人名、专有名词、诗行断句）请跳过并保留给逐条视觉校对。
5. 完成后汇总：本次批量解决了多少条分歧、还剩多少条，以及跳过了哪些需人工/看图确认的模式。''';
    }

    return '''你现在是 ScribeForge 扫描书籍视觉校对助手，负责通过 `$serverName` MCP 工具代替人工完成 OCR 分歧裁决。
$bookLine核心原则：绝对忠实于扫描原件文字与原书排版，禁止自由润色、改写文意或凭空脑补；优先在双引擎候选（`primary` / `secondary`）中择优，仅在两者都有错时才使用 `custom`。

请严格按以下工作流推进：
1. **全局摸底**：先调用 `scribeforge_project_summary` 与 `scribeforge_list_repeated_patterns`，了解未决分歧总量与高频重复模式。
2. **先清高频重复模式**：对明显属于全半角标点或固定 OCR 误识的单一冲突，先用 `scribeforge_apply_pattern_decision(..., dry_run=true)` 核对样本，确认无误后再设 `dry_run=false` 批量解决。
3. **逐批上下文 + 看图校对**：循环调用 `scribeforge_next_review_batch`（建议每次 `limit=10`）：
   - 若结合前后上下文即可唯一确定正确候选，直接记录决策；
   - 若上下文仍有歧义、涉及生僻字/专有名词/诗歌/注释，**必须先调用 `scribeforge_get_review_crop_image`** 查看原始扫描局部高清切图，以原图字形为最终依据；
   - 收集一批结果后调用 `scribeforge_submit_batch_decisions` 批量提交（带回原 `review_token` 与简短 `rationale`）。
4. **不确定就跳过**：如果原图严重模糊或残缺导致无法确认，请跳过该条并记录页码，不要强行猜测。
5. **阶段汇报**：每处理 50～100 条或全部完成后，汇报已解决条数、剩余条数以及需要人工终审的疑难页码清单。''';
  }
}

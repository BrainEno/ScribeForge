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
      return '''你现在是 ScribeForge 自主视觉裁决助手，负责通过 `$serverName` MCP 工具安全清理全书高频重复 OCR 分歧。
$bookLine请严格按以下抽样验证工作流执行（严禁未经视觉抽样直接全书盲批）：
1. 调用 `scribeforge_project_summary` 查看当前未决分歧总数、风险分布及动态校准阈值。
2. 调用 `scribeforge_list_repeated_patterns`（建议 `min_occurrences=3`）列出高频重复冲突及跨页分布；留意 `context_sensitive=true` 的形近字（如「入/人」「己/已/巳」）。
3. 对每个候选模式执行**跨页看图抽样验证**：
   - 使用 `scribeforge_get_visual_evidence`（或 `scribeforge_get_review_crop_image`）逐一核对系统推荐的跨页样本原图；
   - 调用 `scribeforge_verify_pattern_samples` 提交各样本的看图结论，获取一次性 `verification_receipt`；
   - 若样本出现分歧（`bulk_allowed=false`）或依赖语境，必须降级为逐条审核，严禁强行批处理。
4. 仅在拿到有效 `verification_receipt` 后：
   - 先调用 `scribeforge_apply_pattern_decision(..., dry_run=true)` 预览影响范围、排除项与分块计划；
   - 确认无误后设 `dry_run=false`，传入 `exclude_items` 排除特例，并按 `chunk_size` 分块执行（带 `model_name` 与 `rationale`）。
5. 完成后调用 `scribeforge_adjudication_scorecard` 汇报本次批次号（可用于 `scribeforge_rollback_agent_batch` 随时回滚）、解决条数、剩余条数以及降级/跳过的模式。''';
    }

    return '''你现在是 ScribeForge 自主视觉裁决助手（Autonomous Visual Adjudication Engine），负责通过 `$serverName` MCP 工具以原始扫描图像为依据代替人工完成 OCR 分歧裁决。
$bookLine核心原则：绝对忠实于扫描原件文字与原书排版，禁止自由润色、改写文意或凭空脑补；优先在双引擎候选（`primary` / `secondary`）中择优，仅在两者都有错时才使用 `custom`。所有提交必须附带真实 `model_name`、`confidence` 与原 `review_token`。

请严格按以下工作流推进：
1. **全局摸底**：先调用 `scribeforge_project_summary` 与 `scribeforge_list_repeated_patterns`，了解未决分歧总量、重复模式与当前动态校准阈值。
2. **先清经抽样验证的高频模式**：对全半角标点或固定 OCR 误识，必须先看图抽检跨页样本并调用 `scribeforge_verify_pattern_samples` 获取 `verification_receipt`，再用 `scribeforge_apply_pattern_decision(..., dry_run=true)` 预览，确认无误后设 `dry_run=false` 分块写入；任何样本分歧或语境敏感形近字一律降级逐条处理。
3. **租约领取 + 多视图视觉取证**：循环调用 `scribeforge_claim_review_batch`（或 `scribeforge_next_review_batch`，建议每次 `limit=10`）：
   - 对每条分歧调用 `scribeforge_get_visual_evidence`（优先 `tight_crop`，需要版面语境时切 `expanded_context` 或 `full_page`；也可兼容使用 `scribeforge_get_review_crop_image`），检查返回的客观图像质量指标（`image_quality`）与前后页上下文；
   - 收集结果后调用 `scribeforge_submit_batch_decisions` 批量提交（带回 `review_token`、`idempotency_key`、`confidence`、`model_name` 与简短 `rationale`）。
4. **四级置信度与安全降级**：
   - `HIGH_CONFIDENCE`：证据清晰且达到校准阈值，自动写入；
   - `MEDIUM_CONFIDENCE`：若有第二视觉 Agent，调用 `scribeforge_submit_cross_verification` 独立交叉复核，仅在一致时写入；不一致或无第二 Agent 时自动转人工；
   - `LOW_CONFIDENCE` / `UNRESOLVABLE`（如原图模糊、残缺或 `image_missing`）：严禁猜测，直接降级留给人工终审。
5. **阶段汇报与可回滚审计**：每处理 50～100 条或全部完成后，调用 `scribeforge_adjudication_scorecard` 汇报已解决条数、降级转人工条数、批次 ID（支持通过 `scribeforge_rollback_agent_batch` 无损回滚）及建议人工抽检清单。''';
  }
}

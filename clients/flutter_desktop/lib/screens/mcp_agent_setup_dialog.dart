import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../models/mcp_agent_config.dart';
import '../theme/scribe_theme.dart';
import '../widgets/responsive_dialog_body.dart';

/// Visual setup dialog for connecting local AI agents (OpenCode, Claude Code,
/// Cursor, or any stdio MCP client) to ScribeForge's proofreading MCP server
/// without needing to hand-craft CLI commands or prompts.
class McpAgentSetupDialog extends StatefulWidget {
  const McpAgentSetupDialog({
    super.key,
    required this.executable,
    this.storePath,
    this.projectId,
    this.projectTitle,
    this.pendingReviewCount,
  });

  final String executable;
  final String? storePath;
  final int? projectId;
  final String? projectTitle;
  final int? pendingReviewCount;

  @override
  State<McpAgentSetupDialog> createState() => _McpAgentSetupDialogState();
}

class _McpAgentSetupDialogState extends State<McpAgentSetupDialog> {
  late final TextEditingController _storeController;
  McpAgentClientPreset _clientPreset = McpAgentClientPreset.opencode;
  McpProofreadingPromptMode _promptMode =
      McpProofreadingPromptMode.fullVisualProofread;
  String? _statusMessage;
  bool _statusIsError = false;

  @override
  void initState() {
    super.initState();
    _storeController = TextEditingController(text: widget.storePath ?? '');
  }

  @override
  void dispose() {
    _storeController.dispose();
    super.dispose();
  }

  String get _effectiveStorePath => _storeController.text.trim();

  String get _configText => McpAgentConfigBuilder.buildClientConfig(
    preset: _clientPreset,
    executable: widget.executable,
    storePath: _effectiveStorePath,
    projectId: widget.projectId,
  );

  String get _promptText => McpAgentConfigBuilder.buildUniversalPrompt(
    mode: _promptMode,
    projectTitle: widget.projectTitle,
    pendingReviewCount: widget.pendingReviewCount,
  );

  Future<void> _copyText(String value, String feedback) async {
    await Clipboard.setData(ClipboardData(text: value));
    if (!mounted) return;
    setState(() {
      _statusMessage = feedback;
      _statusIsError = false;
    });
  }

  Future<void> _writeOpenCodeConfigFile() async {
    final storePath = _effectiveStorePath;
    if (storePath.isEmpty) {
      setState(() {
        _statusMessage = '请先打开一个项目或填写项目目录路径，再写入 opencode.json。';
        _statusIsError = true;
      });
      return;
    }
    try {
      final dir = Directory(storePath);
      if (!dir.existsSync()) {
        setState(() {
          _statusMessage = '目录不存在：$storePath';
          _statusIsError = true;
        });
        return;
      }
      final target = File('${dir.path}${Platform.pathSeparator}opencode.json');
      final jsonText = McpAgentConfigBuilder.buildClientConfig(
        preset: McpAgentClientPreset.opencode,
        executable: widget.executable,
        storePath: storePath,
        projectId: widget.projectId,
      );
      target.writeAsStringSync('$jsonText\n');
      if (!mounted) return;
      setState(() {
        _statusMessage = '已写入：${target.path}（可在该目录直接启动 OpenCode）';
        _statusIsError = false;
      });
    } on Object catch (error) {
      if (!mounted) return;
      setState(() {
        _statusMessage = '写入 opencode.json 失败：$error';
        _statusIsError = true;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final hasStore = _effectiveStorePath.isNotEmpty;
    return AlertDialog(
      title: const Row(
        children: <Widget>[
          Icon(Icons.smart_toy_outlined, color: ScribePalette.forest),
          SizedBox(width: ScribeSpacing.x2),
          Expanded(child: Text('AI Agent 视觉校对接入 (MCP)')),
        ],
      ),
      content: ResponsiveDialogBody(
        maxWidth: ScribeBreakpoints.wideDialogMaxWidth,
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(ScribeSpacing.x3),
                decoration: BoxDecoration(
                  color: ScribePalette.successSurface,
                  borderRadius: BorderRadius.circular(ScribeRadii.card),
                  border: Border.all(
                    color: ScribePalette.success.withValues(alpha: 0.35),
                  ),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    const Text(
                      '三步把人工校对外包给本地 Agent（OpenCode / Claude Code / Cursor）',
                      style: TextStyle(
                        fontWeight: FontWeight.w600,
                        fontSize: ScribeType.body,
                        color: ScribePalette.ink,
                      ),
                    ),
                    const SizedBox(height: ScribeSpacing.x1),
                    const Text(
                      '1. 复制下方 MCP 配置（或一键写入 opencode.json）  →  '
                      '2. 复制通用校对提示词发给 Agent  →  '
                      '3. 回到 ScribeForge 复核队列点「刷新」验收结果。',
                      style: TextStyle(
                        fontSize: ScribeType.caption,
                        color: ScribePalette.mutedInk,
                      ),
                    ),
                    const SizedBox(height: ScribeSpacing.x15),
                    Text(
                      '安全护栏：重复模式需跨页视觉抽样验证后方可分块应用；四级置信度自动降级不确定项；'
                      '所有裁决以追加式写入（附模型/置信度/批次溯源），永不覆盖原始 OCR 证据且支持按批次无损回滚。',
                      style: const TextStyle(
                        fontSize: ScribeType.micro,
                        color: ScribePalette.success,
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: ScribeSpacing.x4),
              TextField(
                key: const ValueKey('mcp-store-path-field'),
                controller: _storeController,
                onChanged: (_) => setState(() {}),
                decoration: InputDecoration(
                  labelText: '目标书籍项目目录 (--store)',
                  hintText: McpAgentConfigBuilder.defaultStorePlaceholder,
                  helperText: hasStore
                      ? (widget.pendingReviewCount != null
                            ? '当前项目待复核队列：${widget.pendingReviewCount} 条'
                            : '已自动填入当前打开的项目目录')
                      : '当前未打开项目，可先打开一本书或直接粘贴 .scribeforge 目录路径',
                  border: const OutlineInputBorder(),
                  isDense: true,
                ),
              ),
              const SizedBox(height: ScribeSpacing.x4),
              const Text(
                '第一步：MCP 客户端接入配置',
                style: TextStyle(
                  fontWeight: FontWeight.w600,
                  fontSize: ScribeType.label,
                  color: ScribePalette.ink,
                ),
              ),
              const SizedBox(height: ScribeSpacing.x2),
              SegmentedButton<McpAgentClientPreset>(
                key: const ValueKey('mcp-client-preset-selector'),
                segments: const <ButtonSegment<McpAgentClientPreset>>[
                  ButtonSegment<McpAgentClientPreset>(
                    value: McpAgentClientPreset.opencode,
                    label: Text('OpenCode'),
                    icon: Icon(Icons.terminal, size: 16),
                  ),
                  ButtonSegment<McpAgentClientPreset>(
                    value: McpAgentClientPreset.claudeOrCursor,
                    label: Text('Claude / Cursor'),
                    icon: Icon(Icons.code, size: 16),
                  ),
                  ButtonSegment<McpAgentClientPreset>(
                    value: McpAgentClientPreset.genericCli,
                    label: Text('通用启动命令'),
                    icon: Icon(Icons.play_arrow_outlined, size: 16),
                  ),
                ],
                selected: <McpAgentClientPreset>{_clientPreset},
                onSelectionChanged: (selection) {
                  setState(() => _clientPreset = selection.first);
                },
              ),
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                '配置位置：${McpAgentConfigBuilder.configFilenameHint(_clientPreset)}',
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.mutedInk,
                ),
              ),
              const SizedBox(height: ScribeSpacing.x15),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(ScribeSpacing.x3),
                decoration: BoxDecoration(
                  color: ScribePalette.surfaceMuted,
                  borderRadius: BorderRadius.circular(ScribeRadii.control),
                  border: Border.all(color: ScribePalette.border),
                ),
                child: SelectableText(
                  _configText,
                  key: const ValueKey('mcp-config-preview'),
                  style: const TextStyle(
                    fontFamily: 'Consolas',
                    fontSize: ScribeType.caption,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
              const SizedBox(height: ScribeSpacing.x2),
              Wrap(
                spacing: ScribeSpacing.x2,
                runSpacing: ScribeSpacing.x2,
                children: <Widget>[
                  FilledButton.icon(
                    key: const ValueKey('mcp-copy-config-button'),
                    onPressed: () =>
                        _copyText(_configText, '已复制 MCP 接入配置到剪贴板。'),
                    icon: const Icon(Icons.copy_outlined, size: 16),
                    label: const Text('一键复制配置'),
                  ),
                  if (_clientPreset == McpAgentClientPreset.opencode)
                    OutlinedButton.icon(
                      key: const ValueKey('mcp-write-opencode-button'),
                      onPressed: hasStore ? _writeOpenCodeConfigFile : null,
                      icon: const Icon(Icons.save_alt_outlined, size: 16),
                      label: const Text('写入 opencode.json 到项目目录'),
                    ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x4),
              const Divider(),
              const SizedBox(height: ScribeSpacing.x3),
              const Text(
                '第二步：通用 Agent 校对提示词',
                style: TextStyle(
                  fontWeight: FontWeight.w600,
                  fontSize: ScribeType.label,
                  color: ScribePalette.ink,
                ),
              ),
              const SizedBox(height: ScribeSpacing.x2),
              SegmentedButton<McpProofreadingPromptMode>(
                key: const ValueKey('mcp-prompt-mode-selector'),
                segments: const <ButtonSegment<McpProofreadingPromptMode>>[
                  ButtonSegment<McpProofreadingPromptMode>(
                    value: McpProofreadingPromptMode.fullVisualProofread,
                    label: Text('完整视觉校对（推荐）'),
                  ),
                  ButtonSegment<McpProofreadingPromptMode>(
                    value: McpProofreadingPromptMode.repeatedPatternsOnly,
                    label: Text('仅清理高频重复模式'),
                  ),
                ],
                selected: <McpProofreadingPromptMode>{_promptMode},
                onSelectionChanged: (selection) {
                  setState(() => _promptMode = selection.first);
                },
              ),
              const SizedBox(height: ScribeSpacing.x2),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(ScribeSpacing.x3),
                decoration: BoxDecoration(
                  color: ScribePalette.surfaceRaised,
                  borderRadius: BorderRadius.circular(ScribeRadii.control),
                  border: Border.all(color: ScribePalette.border),
                ),
                child: SelectableText(
                  _promptText,
                  key: const ValueKey('mcp-prompt-preview'),
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.ink,
                    height: 1.5,
                  ),
                ),
              ),
              const SizedBox(height: ScribeSpacing.x2),
              FilledButton.tonalIcon(
                key: const ValueKey('mcp-copy-prompt-button'),
                onPressed: () => _copyText(
                  _promptText,
                  '已复制通用校对提示词，可直接粘贴给 OpenCode 或其他 Agent。',
                ),
                icon: const Icon(Icons.content_copy_outlined, size: 16),
                label: const Text('一键复制通用提示词'),
              ),
              const SizedBox(height: ScribeSpacing.x3),
              ExpansionTile(
                key: const ValueKey('mcp-advanced-policy-tile'),
                tilePadding: EdgeInsets.zero,
                initiallyExpanded: false,
                title: const Text(
                  '高级自主裁决策略、质量评分与无损回滚',
                  style: TextStyle(
                    fontSize: ScribeType.caption,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
                childrenPadding: const EdgeInsets.only(
                  bottom: ScribeSpacing.x2,
                ),
                children: <Widget>[
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(ScribeSpacing.x25),
                    decoration: BoxDecoration(
                      color: ScribePalette.surfaceMuted,
                      borderRadius: BorderRadius.circular(ScribeRadii.control),
                      border: Border.all(color: ScribePalette.border),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        const Text(
                          '• 抽样防误杀：高频重复模式（含形近字）默认禁止盲批，须先跨页抽样验证并签发回执。\n'
                          '• 四级置信度路由：高置信自动写入；中置信支持双 Agent 交叉复核；低置信/模糊原图自动转人工。\n'
                          '• 抽检校准：人工抽检纠错会自动收紧对应冲突类型的自动裁决阈值。\n'
                          '• 无损回滚：可在复核历史查看批次号，或执行下方 CLI 命令按批次撤销 Agent 裁决（保留全部历史审计）。',
                          style: TextStyle(
                            fontSize: ScribeType.micro,
                            color: ScribePalette.mutedInk,
                            height: 1.5,
                          ),
                        ),
                        const SizedBox(height: ScribeSpacing.x2),
                        Wrap(
                          spacing: ScribeSpacing.x2,
                          runSpacing: ScribeSpacing.x15,
                          children: <Widget>[
                            OutlinedButton.icon(
                              key: const ValueKey('mcp-copy-scorecard-cli'),
                              onPressed: () => _copyText(
                                '${McpAgentConfigBuilder.normalizedExecutable(widget.executable)} '
                                    'adjudication-audit --store "${McpAgentConfigBuilder.normalizedStorePath(_effectiveStorePath)}" '
                                    '--action scorecard',
                                '已复制质量评分卡 CLI 命令。',
                              ),
                              icon: const Icon(
                                Icons.analytics_outlined,
                                size: 15,
                              ),
                              label: const Text('复制质量评分命令'),
                            ),
                            OutlinedButton.icon(
                              key: const ValueKey('mcp-copy-rollback-cli'),
                              onPressed: () => _copyText(
                                '${McpAgentConfigBuilder.normalizedExecutable(widget.executable)} '
                                    'adjudication-audit --store "${McpAgentConfigBuilder.normalizedStorePath(_effectiveStorePath)}" '
                                    '--action rollback --batch-id <BATCH_ID>',
                                '已复制按批次无损回滚 CLI 命令（请替换 <BATCH_ID>）。',
                              ),
                              icon: const Icon(Icons.undo_outlined, size: 15),
                              label: const Text('复制批次回滚命令'),
                            ),
                          ],
                        ),
                      ],
                    ),
                  ),
                ],
              ),
              if (_statusMessage != null) ...<Widget>[
                const SizedBox(height: ScribeSpacing.x3),
                Container(
                  key: const ValueKey('mcp-setup-status-banner'),
                  width: double.infinity,
                  padding: const EdgeInsets.all(ScribeSpacing.x25),
                  decoration: BoxDecoration(
                    color: _statusIsError
                        ? ScribePalette.amberSurface
                        : ScribePalette.infoSurface,
                    borderRadius: BorderRadius.circular(ScribeRadii.control),
                  ),
                  child: Text(
                    _statusMessage!,
                    style: TextStyle(
                      fontSize: ScribeType.caption,
                      color: _statusIsError
                          ? ScribePalette.amber
                          : ScribePalette.info,
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('关闭'),
        ),
      ],
    );
  }
}

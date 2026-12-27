import 'dart:async';

import 'package:flutter/material.dart';

import '../../models/adjudication_audit.dart';
import '../../services/adjudication_audit_service.dart';
import '../../theme/scribe_theme.dart';

Future<void> showAdjudicationAuditConsole(
  BuildContext context, {
  required AdjudicationAuditService service,
  String? projectTitle,
}) => Navigator.of(context).push<void>(
  MaterialPageRoute<void>(
    builder: (_) =>
        AdjudicationAuditScreen(service: service, projectTitle: projectTitle),
  ),
);

/// Autonomous Visual Adjudication quality console: scorecard, stratified
/// spot-checking with live calibration feedback, and append-only rollback.
class AdjudicationAuditScreen extends StatefulWidget {
  const AdjudicationAuditScreen({
    super.key,
    required this.service,
    this.projectTitle,
  });

  final AdjudicationAuditService service;
  final String? projectTitle;

  @override
  State<AdjudicationAuditScreen> createState() =>
      _AdjudicationAuditScreenState();
}

class _AdjudicationAuditScreenState extends State<AdjudicationAuditScreen>
    with SingleTickerProviderStateMixin {
  late final TabController _tabs;
  AdjudicationScorecard? _scorecard;
  SpotCheckReport? _spotCheck;
  SpotCheckStrategy _strategy = SpotCheckStrategy.stratifiedAll;
  int _sampleSize = 15;
  bool _loadingScorecard = false;
  bool _loadingSpotCheck = false;
  bool _busyAction = false;
  String? _error;
  final Map<int, SpotCheckVerdict> _recordedVerdicts =
      <int, SpotCheckVerdict>{};

  @override
  void initState() {
    super.initState();
    _tabs = TabController(length: 3, vsync: this);
    unawaited(_loadAll());
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  Future<void> _loadAll() async {
    await Future.wait<void>(<Future<void>>[_loadScorecard(), _loadSpotCheck()]);
  }

  Future<void> _loadScorecard() async {
    setState(() {
      _loadingScorecard = true;
      _error = null;
    });
    try {
      final result = await widget.service.fetchScorecard();
      if (!mounted) return;
      setState(() => _scorecard = result);
    } on Object catch (error) {
      if (!mounted) return;
      setState(() => _error = '$error');
    } finally {
      if (mounted) setState(() => _loadingScorecard = false);
    }
  }

  Future<void> _loadSpotCheck() async {
    setState(() {
      _loadingSpotCheck = true;
      _error = null;
    });
    try {
      final result = await widget.service.fetchSpotCheck(
        strategy: _strategy,
        sampleSize: _sampleSize,
      );
      if (!mounted) return;
      setState(() => _spotCheck = result);
    } on Object catch (error) {
      if (!mounted) return;
      setState(() => _error = '$error');
    } finally {
      if (mounted) setState(() => _loadingSpotCheck = false);
    }
  }

  Future<void> _submitFeedback(
    SpotCheckSampleItem item,
    SpotCheckVerdict verdict, {
    String? correctedText,
    String notes = '',
  }) async {
    if (_busyAction) return;
    setState(() => _busyAction = true);
    try {
      final result = await widget.service.recordSpotCheckFeedback(
        decisionId: item.decisionId,
        verdict: verdict,
        correctedText: correctedText,
        notes: notes,
      );
      if (!mounted) return;
      setState(() {
        _recordedVerdicts[item.decisionId] = verdict;
      });
      final policy = result.updatedPolicy;
      final thresholdNote = policy == null
          ? ''
          : '（${policy.conflictKind} 校准阈值 ${(policy.calibratedThreshold * 100).toStringAsFixed(0)}%，'
                '${policy.autoAdjudicateAllowed ? '允许自动裁决' : '已暂停自动裁决'}）';
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('已记录人工抽检反馈：${verdict.label}$thresholdNote')),
      );
      unawaited(_loadScorecard());
    } on Object catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('反馈提交失败：$error')));
    } finally {
      if (mounted) setState(() => _busyAction = false);
    }
  }

  Future<void> _promptCorrection(SpotCheckSampleItem item) async {
    final textController = TextEditingController(text: item.selectedText);
    final notesController = TextEditingController();
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('修正第 ${item.pageIndex + 1} 页条目 #${item.pairIndex + 1}'),
        content: SizedBox(
          width: 460,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              const Text('输入人工确认后的正确文字。系统将追加一条人工裁决并自动重新校准该类冲突的阈值。'),
              const SizedBox(height: ScribeSpacing.x3),
              TextField(
                key: const ValueKey('audit-correction-text-field'),
                controller: textController,
                maxLines: 3,
                decoration: const InputDecoration(
                  labelText: '修正后的文字',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: ScribeSpacing.x2),
              TextField(
                controller: notesController,
                decoration: const InputDecoration(
                  labelText: '备注（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
            ],
          ),
        ),
        actions: <Widget>[
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('取消'),
          ),
          FilledButton(
            key: const ValueKey('audit-correction-submit-button'),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('保存修正并校准'),
          ),
        ],
      ),
    );
    final corrected = textController.text.trim();
    final notes = notesController.text.trim();
    textController.dispose();
    notesController.dispose();
    if (confirmed != true || corrected.isEmpty || !mounted) return;
    await _submitFeedback(
      item,
      SpotCheckVerdict.corrected,
      correctedText: corrected,
      notes: notes,
    );
  }

  Future<void> _previewAndRollback({String? batchId, String? ruleKey}) async {
    if (_busyAction) return;
    setState(() => _busyAction = true);
    RollbackActionResult preview;
    try {
      preview = await widget.service.rollback(
        batchId: batchId,
        ruleKey: ruleKey,
        reason: 'desktop preview',
        dryRun: true,
      );
    } on Object catch (error) {
      if (mounted) {
        setState(() => _busyAction = false);
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('回滚预览失败：$error')));
      }
      return;
    }
    if (!mounted) return;
    setState(() => _busyAction = false);

    final targetLabel = batchId != null ? '批次 $batchId' : '规则 $ruleKey';
    final reasonController = TextEditingController(
      text: '桌面端质检回滚：$targetLabel',
    );
    final proceed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('确认安全回滚（仅追加，零删除）'),
        content: SizedBox(
          width: 460,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text('目标：$targetLabel'),
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                '预计回滚条目数：${preview.rolledBackCount} 条',
                style: Theme.of(ctx).textTheme.titleSmall
                    ?.copyWith(fontWeight: FontWeight.w600),
              ),
              const SizedBox(height: ScribeSpacing.x15),
              const Text(
                '回滚操作仅向 decision_rollbacks 表追加记录，不会删除任何原始 OCR 证据或历史裁决；'
                '对应条目会立即重返待审队列。',
              ),
              const SizedBox(height: ScribeSpacing.x3),
              TextField(
                key: const ValueKey('audit-rollback-reason-field'),
                controller: reasonController,
                decoration: const InputDecoration(
                  labelText: '回滚原因',
                  border: OutlineInputBorder(),
                ),
              ),
            ],
          ),
        ),
        actions: <Widget>[
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('取消'),
          ),
          FilledButton(
            key: const ValueKey('audit-rollback-confirm-button'),
            onPressed: preview.rolledBackCount > 0
                ? () => Navigator.of(ctx).pop(true)
                : null,
            child: const Text('确认执行回滚'),
          ),
        ],
      ),
    );
    final reason = reasonController.text.trim();
    reasonController.dispose();
    if (proceed != true || !mounted) return;

    setState(() => _busyAction = true);
    try {
      final result = await widget.service.rollback(
        batchId: batchId,
        ruleKey: ruleKey,
        reason: reason,
        dryRun: false,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('已安全回滚 ${result.rolledBackCount} 条裁决，相关条目已返回待审队列。'),
        ),
      );
      await _loadAll();
    } on Object catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('回滚执行失败：$error')));
    } finally {
      if (mounted) setState(() => _busyAction = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final titleSuffix =
        widget.projectTitle != null && widget.projectTitle!.isNotEmpty
        ? ' · ${widget.projectTitle}'
        : '';
    return Scaffold(
      appBar: AppBar(
        title: Text('AI 裁决质检台$titleSuffix'),
        actions: <Widget>[
          IconButton(
            key: const ValueKey('audit-refresh-button'),
            tooltip: '刷新质检数据',
            onPressed: (_loadingScorecard || _loadingSpotCheck)
                ? null
                : () => unawaited(_loadAll()),
            icon: const Icon(Icons.refresh),
          ),
        ],
        bottom: TabBar(
          controller: _tabs,
          tabs: const <Widget>[
            Tab(
              key: ValueKey('audit-tab-scorecard'),
              icon: Icon(Icons.analytics_outlined),
              text: '质量计分卡',
            ),
            Tab(
              key: ValueKey('audit-tab-spotcheck'),
              icon: Icon(Icons.fact_check_outlined),
              text: '分层抽检与校准',
            ),
            Tab(
              key: ValueKey('audit-tab-rollback'),
              icon: Icon(Icons.restore_outlined),
              text: '批次与规则回滚',
            ),
          ],
        ),
      ),
      body: Column(
        children: <Widget>[
          if (_error != null)
            MaterialBanner(
              content: Text(_error!),
              actions: <Widget>[
                TextButton(
                  onPressed: () => unawaited(_loadAll()),
                  child: const Text('重试'),
                ),
              ],
            ),
          Expanded(
            child: TabBarView(
              controller: _tabs,
              children: <Widget>[
                _buildScorecardTab(context),
                _buildSpotCheckTab(context),
                _buildRollbackTab(context),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildScorecardTab(BuildContext context) {
    if (_loadingScorecard && _scorecard == null) {
      return const Center(child: CircularProgressIndicator());
    }
    final card = _scorecard;
    if (card == null) {
      return const Center(child: Text('暂无质检计分卡数据。'));
    }
    final scheme = Theme.of(context).colorScheme;
    final accuracyText = card.spotCheckAccuracy == null
        ? '待抽检'
        : '${(card.spotCheckAccuracy! * 100).toStringAsFixed(1)}%';
    final coverageText =
        '${(card.autoAdjudicationCoverage * 100).toStringAsFixed(1)}%';
    final overrideText =
        '${(card.humanOverrideRate * 100).toStringAsFixed(1)}%';

    return ListView(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      children: <Widget>[
        if (card.hasSuspendedPolicy)
          Card(
            color: scheme.errorContainer,
            child: Padding(
              padding: const EdgeInsets.all(ScribeSpacing.x3),
              child: Row(
                children: <Widget>[
                  Icon(Icons.warning_amber_rounded, color: scheme.error),
                  const SizedBox(width: ScribeSpacing.x2),
                  Expanded(
                    child: Text(
                      '检测到部分冲突类型因抽检推翻率偏高，系统已自动暂停该类冲突的自主写入或批量模式应用。请前往抽检或回滚页核查。',
                      style: TextStyle(color: scheme.onErrorContainer),
                    ),
                  ),
                ],
              ),
            ),
          ),
        Wrap(
          spacing: ScribeSpacing.x3,
          runSpacing: ScribeSpacing.x3,
          children: <Widget>[
            _metricTile(
              context,
              'Agent 自动裁决',
              '${card.autoAdjudicatedCount} 条',
            ),
            _metricTile(context, '剩余待人工复核', '${card.remainingHumanQueue} 条'),
            _metricTile(context, '自动覆盖率', coverageText),
            _metricTile(
              context,
              '抽检准确率',
              accuracyText,
              subtitle:
                  '已抽检 ${card.spotCheckCount} 条（确认 ${card.spotCheckConfirmed}）',
            ),
            _metricTile(
              context,
              '人工推翻率',
              overrideText,
              subtitle: '人工改判 ${card.humanOverrideCount} 条',
            ),
            _metricTile(
              context,
              '交叉验证',
              '${card.crossVerificationTotal} 次',
              subtitle:
                  '双模型 ${card.dualAgentVerifications} / 单模型降级 ${card.degradedSingleAgentVerifications}',
            ),
          ],
        ),
        const SizedBox(height: ScribeSpacing.x4),
        Text('动态校准阈值策略', style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: ScribeSpacing.x2),
        if (card.calibratedThresholds.isEmpty)
          const Text('当前尚无动态校准记录。')
        else
          ...card.calibratedThresholds.map(
            (policy) => Card(
              child: ListTile(
                title: Text(policy.conflictKind),
                subtitle: Text(
                  '校准阈值 ${(policy.calibratedThreshold * 100).toStringAsFixed(0)}% '
                  '（基础 ${(policy.baseThreshold * 100).toStringAsFixed(0)}%）· '
                  '抽检 ${policy.samples} 条（确认 ${policy.confirmed} / 修正 ${policy.corrected}）',
                ),
                trailing: Wrap(
                  spacing: ScribeSpacing.x15,
                  children: <Widget>[
                    Chip(
                      label: Text(
                        policy.autoAdjudicateAllowed ? '允许自动裁决' : '已暂停自动裁决',
                      ),
                      backgroundColor: policy.autoAdjudicateAllowed
                          ? scheme.secondaryContainer
                          : scheme.errorContainer,
                    ),
                    Chip(
                      label: Text(
                        policy.patternBulkAllowed ? '允许模式批处理' : '禁止模式批处理',
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        if (card.accuracyByModel.isNotEmpty) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          Text('按 Agent 模型准确率', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: ScribeSpacing.x2),
          ...card.accuracyByModel.map(
            (bucket) => Card(
              child: ListTile(
                leading: const Icon(Icons.smart_toy_outlined),
                title: Text(bucket.key),
                subtitle: Text(
                  '样本 ${bucket.samples} 条 · 确认 ${bucket.confirmed} / 修正 ${bucket.corrected}',
                ),
                trailing: Text(
                  '${(bucket.accuracy * 100).toStringAsFixed(1)}%',
                  style: Theme.of(context).textTheme.titleMedium,
                ),
              ),
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildSpotCheckTab(BuildContext context) {
    final report = _spotCheck;
    return Column(
      children: <Widget>[
        Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x3),
          child: Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x2,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: <Widget>[
              DropdownButton<SpotCheckStrategy>(
                key: const ValueKey('audit-strategy-dropdown'),
                value: _strategy,
                items: SpotCheckStrategy.values
                    .map(
                      (s) => DropdownMenuItem<SpotCheckStrategy>(
                        value: s,
                        child: Text(s.label),
                      ),
                    )
                    .toList(),
                onChanged: (next) {
                  if (next == null) return;
                  setState(() => _strategy = next);
                  unawaited(_loadSpotCheck());
                },
              ),
              DropdownButton<int>(
                key: const ValueKey('audit-sample-size-dropdown'),
                value: _sampleSize,
                items: const <int>[10, 15, 25, 50]
                    .map(
                      (n) => DropdownMenuItem<int>(
                        value: n,
                        child: Text('抽检 $n 条'),
                      ),
                    )
                    .toList(),
                onChanged: (next) {
                  if (next == null) return;
                  setState(() => _sampleSize = next);
                  unawaited(_loadSpotCheck());
                },
              ),
              FilledButton.icon(
                key: const ValueKey('audit-run-spotcheck-button'),
                onPressed: _loadingSpotCheck
                    ? null
                    : () => unawaited(_loadSpotCheck()),
                icon: const Icon(Icons.shuffle),
                label: const Text('重新抽检'),
              ),
              if (report != null)
                Text(
                  '抽检池 ${report.poolSize} 条，本次展示 ${report.sampleCount} 条',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
            ],
          ),
        ),
        const Divider(height: 1),
        Expanded(
          child: _loadingSpotCheck && report == null
              ? const Center(child: CircularProgressIndicator())
              : (report == null || report.samples.isEmpty)
              ? const Center(child: Text('当前没有可抽检的活跃 AI Agent 裁决。'))
              : ListView.builder(
                  padding: const EdgeInsets.all(ScribeSpacing.x3),
                  itemCount: report.samples.length,
                  itemBuilder: (ctx, index) =>
                      _buildSampleCard(ctx, report.samples[index]),
                ),
        ),
      ],
    );
  }

  Widget _buildSampleCard(BuildContext context, SpotCheckSampleItem item) {
    final recorded = _recordedVerdicts[item.decisionId];
    return Card(
      key: ValueKey('audit-sample-card-${item.decisionId}'),
      margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
      child: Padding(
        padding: const EdgeInsets.all(ScribeSpacing.x3),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Wrap(
              spacing: ScribeSpacing.x15,
              runSpacing: ScribeSpacing.x1,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: <Widget>[
                Text(
                  '第 ${item.pageIndex + 1} 页 · 条目 #${item.pairIndex + 1}',
                  style: Theme.of(context).textTheme.titleSmall,
                ),
                Chip(label: Text(item.confidenceTierLabel)),
                Chip(label: Text(item.conflictKind)),
                if (item.modelName.isNotEmpty)
                  Chip(label: Text('${item.agentName} / ${item.modelName}')),
                if (recorded != null)
                  Chip(
                    avatar: const Icon(Icons.check_circle_outline, size: 16),
                    label: Text('已反馈：${recorded.label}'),
                  ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x2),
            SelectableText(
              item.selectedText.isEmpty ? '（空文本）' : item.selectedText,
              style: Theme.of(context).textTheme.bodyMedium,
            ),
            const SizedBox(height: ScribeSpacing.x2),
            Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x1,
              children: <Widget>[
                FilledButton.tonalIcon(
                  key: ValueKey('audit-confirm-${item.decisionId}'),
                  onPressed: _busyAction
                      ? null
                      : () => unawaited(
                          _submitFeedback(item, SpotCheckVerdict.confirmed),
                        ),
                  icon: const Icon(Icons.check, size: 16),
                  label: const Text('确认正确'),
                ),
                OutlinedButton.icon(
                  key: ValueKey('audit-correct-${item.decisionId}'),
                  onPressed: _busyAction
                      ? null
                      : () => unawaited(_promptCorrection(item)),
                  icon: const Icon(Icons.edit_outlined, size: 16),
                  label: const Text('标为错误并修正'),
                ),
                TextButton.icon(
                  key: ValueKey('audit-unresolvable-${item.decisionId}'),
                  onPressed: _busyAction
                      ? null
                      : () => unawaited(
                          _submitFeedback(item, SpotCheckVerdict.unresolvable),
                        ),
                  icon: const Icon(Icons.help_outline, size: 16),
                  label: const Text('无法判读'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildRollbackTab(BuildContext context) {
    final card = _scorecard;
    if (_loadingScorecard && card == null) {
      return const Center(child: CircularProgressIndicator());
    }
    if (card == null) {
      return const Center(child: Text('暂无批次与规则数据。'));
    }
    final activeRules = card.activeRuleKeys;
    return ListView(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      children: <Widget>[
        Card(
          child: Padding(
            padding: const EdgeInsets.all(ScribeSpacing.x3),
            child: Row(
              children: const <Widget>[
                Icon(Icons.shield_outlined),
                SizedBox(width: ScribeSpacing.x2),
                Expanded(
                  child: Text(
                    '仅追加回滚保障：所有回滚先经 dry-run 预览影响条数，确认后仅记录回滚审计日志，'
                    '绝不删除原始 OCR 证据或历史决策记录。',
                  ),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: ScribeSpacing.x3),
        Text('按重复模式规则回滚', style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: ScribeSpacing.x2),
        if (activeRules.isEmpty)
          const Text('当前没有可回滚的活跃批量规则。')
        else
          ...activeRules.map(
            (ruleKey) => Card(
              child: ListTile(
                leading: const Icon(Icons.rule_outlined),
                title: Text(ruleKey),
                trailing: OutlinedButton.icon(
                  key: ValueKey('audit-rollback-rule-$ruleKey'),
                  onPressed: _busyAction
                      ? null
                      : () => unawaited(_previewAndRollback(ruleKey: ruleKey)),
                  icon: const Icon(Icons.restore, size: 16),
                  label: const Text('预览回滚'),
                ),
              ),
            ),
          ),
        const SizedBox(height: ScribeSpacing.x4),
        Text('最近 Agent 裁决批次', style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: ScribeSpacing.x2),
        if (card.recentBatches.isEmpty)
          const Text('当前尚无 Agent 批量裁决记录。')
        else
          ...card.recentBatches.map(
            (batch) => Card(
              child: ListTile(
                leading: Icon(
                  batch.isRolledBack
                      ? Icons.history_toggle_off
                      : Icons.layers_outlined,
                ),
                title: Text('${batch.batchId}（${batch.batchKind}）'),
                subtitle: Text(
                  'Agent：${batch.agentName}'
                  '${batch.modelName.isNotEmpty ? ' / ${batch.modelName}' : ''} · '
                  '生效 ${batch.acceptedCount} / 目标 ${batch.totalTargeted} · '
                  '状态：${batch.status}',
                ),
                trailing: batch.isRolledBack
                    ? const Chip(label: Text('已回滚'))
                    : OutlinedButton.icon(
                        key: ValueKey('audit-rollback-batch-${batch.batchId}'),
                        onPressed: _busyAction
                            ? null
                            : () => unawaited(
                                _previewAndRollback(batchId: batch.batchId),
                              ),
                        icon: const Icon(Icons.restore, size: 16),
                        label: const Text('预览回滚'),
                      ),
              ),
            ),
          ),
      ],
    );
  }

  Widget _metricTile(
    BuildContext context,
    String title,
    String value, {
    String? subtitle,
  }) {
    return SizedBox(
      width: 210,
      child: Card(
        child: Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x3),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(title, style: Theme.of(context).textTheme.labelMedium),
              const SizedBox(height: ScribeSpacing.x1),
              Text(
                value,
                style: Theme.of(context).textTheme.headlineSmall
                    ?.copyWith(fontWeight: FontWeight.w600),
              ),
              if (subtitle != null) ...<Widget>[
                const SizedBox(height: ScribeSpacing.x1),
                Text(subtitle, style: Theme.of(context).textTheme.bodySmall),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../models/adjudication_audit.dart';
import '../../models/export_readiness.dart';
import '../../services/adjudication_audit_service.dart';
import '../../services/export_readiness_service.dart';
import '../evidence/ocr_evidence_list.dart';
import '../review/adjudication_audit_screen.dart';
import '../../theme/scribe_theme.dart';

enum ExportReadinessDestination {
  processing,
  review,
  evidence,
  history,
  textless,
  safety,
}

class ExportReadinessLink {
  const ExportReadinessLink(this.destination, {this.page, this.pair});

  final ExportReadinessDestination destination;
  final int? page;
  final int? pair;
}

class ExportReadinessScreen extends StatefulWidget {
  const ExportReadinessScreen({
    super.key,
    required this.service,
    required this.options,
    this.auditService,
    this.sourceMatches = true,
  });

  final ExportReadinessService service;
  final ExportReadinessOptions options;
  final AdjudicationAuditService? auditService;
  final bool sourceMatches;

  @override
  State<ExportReadinessScreen> createState() => _ExportReadinessScreenState();
}

enum ExportAdjudicationHealth {
  criticalSuspended,
  cautionRestricted,
  unsampled,
  healthy,
  unavailable,
}

ExportAdjudicationHealth? classifyExportAdjudicationHealth({
  AdjudicationScorecard? scorecard,
  Object? error,
}) {
  if (error != null) {
    return ExportAdjudicationHealth.unavailable;
  }
  if (scorecard == null) {
    return null;
  }
  final hasRiskyPolicy =
      scorecard.hasSuspendedPolicy || scorecard.hasRestrictedPolicy;
  if (scorecard.autoAdjudicatedCount == 0 && !hasRiskyPolicy) {
    return null;
  }
  final effectiveAcc = scorecard.spotCheckAccuracy;
  final sufficient = scorecard.spotCheckSufficientData;

  if (scorecard.hasSuspendedPolicy ||
      (sufficient && effectiveAcc != null && effectiveAcc < 0.70)) {
    return ExportAdjudicationHealth.criticalSuspended;
  }
  if (scorecard.hasRestrictedPolicy ||
      (sufficient && effectiveAcc != null && effectiveAcc < 0.90)) {
    return ExportAdjudicationHealth.cautionRestricted;
  }
  if (scorecard.spotCheckEffectiveCount == 0 || !sufficient) {
    return ExportAdjudicationHealth.unsampled;
  }
  return ExportAdjudicationHealth.healthy;
}

class _ExportReadinessScreenState extends State<ExportReadinessScreen> {
  ExportReadinessReport? _report;
  AdjudicationScorecard? _scorecard;
  String? _scorecardError;
  bool _scorecardLoading = false;
  late ExportReadinessOptions _options;
  ExportIssueKind? _kind;
  bool _loading = false;
  String? _error;
  int _request = 0;
  int _scorecardRequest = 0;

  @override
  void initState() {
    super.initState();
    _options = widget.options;
    unawaited(_check());
  }

  Future<void> _check({ExportReadinessOptions? options}) async {
    final requested = options ?? _options;
    final request = ++_request;
    setState(() {
      _options = requested;
      _loading = true;
      _error = null;
      _report = null;
      if (options != null) _kind = null;
    });
    if (widget.auditService != null) {
      unawaited(_loadScorecard());
    }
    try {
      final report = await widget.service.check(requested);
      if (!mounted || request != _request) return;
      setState(() {
        _report = report;
      });
    } on Object catch (error) {
      if (mounted && request == _request) setState(() => _error = '$error');
    } finally {
      if (mounted && request == _request) setState(() => _loading = false);
    }
  }

  Future<void> _loadScorecard() async {
    final auditService = widget.auditService;
    if (auditService == null) return;
    final request = ++_scorecardRequest;
    setState(() {
      _scorecardLoading = true;
      _scorecardError = null;
    });
    try {
      final scorecard = await auditService.fetchScorecard();
      if (!mounted || request != _scorecardRequest) return;
      setState(() {
        _scorecard = scorecard;
        _scorecardError = null;
      });
    } on Object catch (error) {
      if (!mounted || request != _scorecardRequest) return;
      setState(() {
        _scorecard = null;
        _scorecardError = '$error';
      });
    } finally {
      if (mounted && request == _scorecardRequest) {
        setState(() => _scorecardLoading = false);
      }
    }
  }

  Future<void> _openAuditConsole() async {
    final auditService = widget.auditService;
    if (auditService == null) return;
    await showAdjudicationAuditConsole(
      context,
      service: auditService,
      projectTitle: _report?.title,
    );
    if (!mounted) return;
    await _check();
  }

  Future<void> _filterPage() async {
    final page = await showDialog<int>(
      context: context,
      builder: (_) => _PageFilter(page: _options.page),
    );
    if (!mounted || page == null) return;
    await _check(options: _options.forPage(page));
  }

  Future<void> _copy() async {
    final report = _report;
    if (report == null) return;
    var message = '已复制当前检查摘要。';
    try {
      await Clipboard.setData(ClipboardData(text: report.describe()));
    } on PlatformException {
      message = '剪贴板不可用。';
    }
    if (!mounted) return;
    final messenger = ScaffoldMessenger.of(context);
    messenger.showSnackBar(SnackBar(content: Text(message)));
  }

  Widget _header() {
    final report = _report;
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        if (report != null)
          Text(report.title, style: theme.textTheme.titleLarge),
        const Text('只检查当时的项目内容，不写出文件。正式导出会重新检查；路径、格式和写入错误不在本检查范围内。'),
        if (!widget.sourceMatches)
          Text(
            '当前来源文件未通过工作台检查。即使内容检查通过，也不能代替重新关联来源。',
            style: TextStyle(color: theme.colorScheme.error),
          ),
        const SizedBox(height: ScribeSpacing.x2),
        Wrap(
          spacing: 8,
          runSpacing: 4,
          children: <Widget>[
            Chip(label: Text('严格校验：${_options.strict ? '开启' : '关闭'}')),
            Chip(
              label: Text(_options.includePageFurniture ? '保留页边文字' : '不保留页边文字'),
            ),
            OutlinedButton.icon(
              key: const ValueKey('export-readiness-page-filter'),
              onPressed: _loading ? null : _filterPage,
              icon: const Icon(Icons.filter_alt_outlined),
              label: const Text('查看指定页的问题'),
            ),
            if (_options.page case final page?)
              InputChip(
                label: Text('第 ${page + 1} 页及项目级问题'),
                deleteButtonTooltipMessage: '清除物理页筛选',
                onDeleted: _loading
                    ? null
                    : () => _check(options: _options.forPage(null)),
              ),
          ],
        ),
        const SizedBox(height: ScribeSpacing.x2),
        if (_loading) const LinearProgressIndicator(),
        if (_error case final error?)
          OcrEvidenceError(message: error, onRetry: _check),
        if (report != null) ...<Widget>[
          _ReadinessVerdict(report: report),
          if (report.summary case final summary?)
            _SummaryMetrics(summary: summary),
          _buildAdjudicationAdvisory(),
          if (report.totalIssues > 0) _typeFilters(report),
        ],
      ],
    );
  }

  Widget _buildAdjudicationAdvisory() {
    if (widget.auditService == null) {
      return const SizedBox.shrink();
    }
    final health = classifyExportAdjudicationHealth(
      scorecard: _scorecard,
      error: _scorecardError,
    );
    if (health == null) {
      if (_scorecardLoading) {
        return Padding(
          padding: const EdgeInsets.only(top: ScribeSpacing.x2),
          child: Card(
            key: const ValueKey('export-readiness-adjudication-loading'),
            child: Padding(
              padding: const EdgeInsets.all(ScribeSpacing.x3),
              child: Row(
                children: <Widget>[
                  const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  const Expanded(
                    child: Text('正在后台读取 AI 裁决质量计分卡（非阻塞，核心导出检查已就绪）…'),
                  ),
                ],
              ),
            ),
          ),
        );
      }
      return const SizedBox.shrink();
    }
    return _AdjudicationReadinessCard(
      health: health,
      scorecard: _scorecard,
      errorMessage: _scorecardError,
      onOpenConsole: _openAuditConsole,
      onRetry: _loadScorecard,
    );
  }

  Widget _typeFilters(ExportReadinessReport report) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: <Widget>[
      const SizedBox(height: ScribeSpacing.x2),
      const Text('按类型筛选当前明细；下方计数为全书总数。'),
      Wrap(
        spacing: 6,
        runSpacing: 4,
        children: <Widget>[
          ChoiceChip(
            label: const Text('全部类型'),
            selected: _kind == null,
            onSelected: (_) => setState(() => _kind = null),
          ),
          for (final entry in report.counts.entries)
            ChoiceChip(
              label: Text('${entry.key.label} ${entry.value}'),
              selected: _kind == entry.key,
              onSelected: (selected) =>
                  setState(() => _kind = selected ? entry.key : null),
            ),
        ],
      ),
    ],
  );

  Widget _footer(ExportReadinessReport report, bool hasIssues) => Padding(
    padding: const EdgeInsets.symmetric(vertical: ScribeSpacing.x25),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        if (!hasIssues && report.totalIssues > 0)
          const Text('当前明细范围没有这类问题；请清除筛选或改查指定物理页。'),
        if (report.truncated)
          Text(
            '此范围共 ${report.matchingCount} 项，当前只显示前 ${report.issues.length} 项。可指定物理页缩小范围。',
          ),
      ],
    ),
  );

  @override
  Widget build(BuildContext context) {
    final report = _report;
    final items =
        report?.issues
            .where((issue) => _kind == null || issue.kind == _kind)
            .toList(growable: false) ??
        const <ExportReadinessIssue>[];
    return Scaffold(
      appBar: AppBar(
        title: const Text('导出前检查'),
        actions: <Widget>[
          IconButton(
            tooltip: '复制检查摘要',
            onPressed: report == null ? null : _copy,
            icon: const Icon(Icons.copy_outlined),
          ),
          IconButton(
            tooltip: '重新检查内容',
            onPressed: _loading ? null : _check,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: ListView.builder(
        padding: const EdgeInsets.all(ScribeSpacing.x3),
        itemCount: items.length + (report == null ? 1 : 2),
        itemBuilder: (context, index) {
          if (index == 0) return _header();
          if (index > items.length) return _footer(report!, items.isNotEmpty);
          final issue = items[index - 1];
          return _IssueCard(
            issue: issue,
            onAction: (link) => Navigator.of(context).pop(link),
          );
        },
      ),
    );
  }
}

class _ReadinessVerdict extends StatelessWidget {
  const _ReadinessVerdict({required this.report});

  final ExportReadinessReport report;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Card(
      color: report.ready ? colors.secondaryContainer : colors.errorContainer,
      child: Padding(
        padding: const EdgeInsets.all(ScribeSpacing.x3),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Icon(report.ready ? Icons.task_alt : Icons.report_problem_outlined),
            const SizedBox(width: ScribeSpacing.x25),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    report.ready
                        ? '本次内容检查未发现阻塞'
                        : '全书有 ${report.blockingCount} 项内容阻塞',
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                  const Text('图表检测可能漏报；没有提醒不代表图文完整。混排图表目前不会嵌入。'),
                  if (report.options.page != null)
                    const Text('指定页筛选只改变问题明细，不改变全书结果。'),
                  if (report.summary == null)
                    const Text('尚未组装完整内容，不能判定其余内容是否需要抽查。'),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _SummaryMetrics extends StatelessWidget {
  const _SummaryMetrics({required this.summary});

  final ExportContentSummary summary;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: ScribeSpacing.x2),
    child: Wrap(
      spacing: 6,
      runSpacing: 4,
      children: <Widget>[
        Chip(label: Text('组装 ${summary.pages} 页')),
        Chip(label: Text('${summary.chapters} 个章节 · ${summary.images} 张嵌入图')),
        Chip(
          label: Text(
            '人工接受 ${summary.humanAccepted} · 机器接受 ${summary.machineAccepted}',
          ),
        ),
        Chip(label: Text('机器最高风险 ${_percentage(summary.maxMachineRisk)}')),
        Chip(label: Text('已确认无文字 ${summary.textlessPages} 页')),
        Chip(label: Text('省略页边配对 ${summary.omittedFurniture} 组')),
      ],
    ),
  );
}

class _IssueCard extends StatelessWidget {
  const _IssueCard({required this.issue, required this.onAction});

  final ExportReadinessIssue issue;
  final ValueChanged<ExportReadinessLink> onAction;

  Widget _button(
    String label,
    IconData icon,
    ExportReadinessDestination destination,
  ) => TextButton.icon(
    icon: Icon(icon),
    label: Text(label),
    onPressed: () => onAction(
      ExportReadinessLink(destination, page: issue.page, pair: issue.pair),
    ),
  );

  Iterable<Widget> _actions() sync* {
    switch (issue.kind) {
      case ExportIssueKind.unresolvedPair:
        yield _button(
          '前往复核',
          Icons.fact_check_outlined,
          ExportReadinessDestination.review,
        );
      case ExportIssueKind.unverifiedPage:
      case ExportIssueKind.noPages:
        yield _button(
          '前往处理',
          Icons.auto_awesome,
          ExportReadinessDestination.processing,
        );
      case ExportIssueKind.spotCheck:
        yield _button(
          '查看决策历史',
          Icons.history,
          ExportReadinessDestination.history,
        );
      case ExportIssueKind.layoutRegion:
        break; // The shared OCR-evidence link below opens this physical page.
      case ExportIssueKind.pageImage:
      case ExportIssueKind.evidenceError:
        yield _button(
          '前往项目安全',
          Icons.shield_outlined,
          ExportReadinessDestination.safety,
        );
      case ExportIssueKind.unconfirmedPage:
        yield _button(
          '核对原页并确认',
          Icons.draw_outlined,
          ExportReadinessDestination.textless,
        );
        yield _button(
          '前往处理',
          Icons.auto_awesome,
          ExportReadinessDestination.processing,
        );
    }
    if (issue.page != null) {
      yield _button(
        '查看这页的 OCR 证据',
        Icons.manage_search,
        ExportReadinessDestination.evidence,
      );
    }
  }

  @override
  Widget build(BuildContext context) => Card(
    child: Padding(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(issue.synopsis, style: Theme.of(context).textTheme.titleMedium),
          Text(issue.kind.advice),
          if (issue.reasons.isNotEmpty) Text('原因：${issue.reasonDescription}'),
          if (issue.characters.isNotEmpty)
            SelectableText('涉及字符：${issue.characters.join('、')}'),
          if (issue.actorLabel case final label?) Text('已记录来源：$label'),
          if (issue.score case final score?) Text('配对风险：${_percentage(score)}'),
          if (issue.kind == ExportIssueKind.unconfirmedPage)
            Text(
              issue.ink == null
                  ? '没有墨迹测量；不能据此判定空白。'
                  : '保存的墨迹比例：${_percentage(issue.ink!)}（不等于无文字确认）',
            ),
          if (issue.detail.isNotEmpty) SelectableText(issue.detail),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            children: _actions().toList(growable: false),
          ),
        ],
      ),
    ),
  );
}

class _PageFilter extends StatefulWidget {
  const _PageFilter({required this.page});

  final int? page;

  @override
  State<_PageFilter> createState() => _PageFilterState();
}

class _PageFilterState extends State<_PageFilter> {
  final _form = GlobalKey<FormState>();
  late final TextEditingController _input;

  @override
  void initState() {
    super.initState();
    final page = widget.page;
    _input = TextEditingController(text: page == null ? '' : '${page + 1}');
  }

  @override
  void dispose() {
    _input.dispose();
    super.dispose();
  }

  int? _parse(String? value) => int.tryParse(value?.trim() ?? '');

  void _submit() {
    if (_form.currentState?.validate() != true) return;
    Navigator.of(context).pop(_parse(_input.text)! - 1);
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    scrollable: true,
    title: const Text('按物理页查看问题'),
    content: Form(
      key: _form,
      child: TextFormField(
        controller: _input,
        autofocus: true,
        keyboardType: TextInputType.number,
        decoration: const InputDecoration(labelText: '物理页码（从 1 开始）'),
        validator: (value) => (_parse(value) ?? 0) > 0 ? null : '请输入大于零的整数。',
        onFieldSubmitted: (_) => _submit(),
      ),
    ),
    actions: <Widget>[
      TextButton(
        onPressed: () => Navigator.of(context).pop(),
        child: const Text('取消'),
      ),
      FilledButton(onPressed: _submit, child: const Text('检查该页明细')),
    ],
  );
}

String _percentage(double value) => '${(value * 100).toStringAsFixed(1)}%';

class _AdjudicationReadinessCard extends StatelessWidget {
  const _AdjudicationReadinessCard({
    required this.health,
    required this.scorecard,
    required this.errorMessage,
    required this.onOpenConsole,
    required this.onRetry,
  });

  final ExportAdjudicationHealth health;
  final AdjudicationScorecard? scorecard;
  final String? errorMessage;
  final VoidCallback onOpenConsole;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final sc = scorecard;

    final Color bg;
    final Color fg;
    final IconData icon;
    final String statusLabel;
    final String summaryText;

    switch (health) {
      case ExportAdjudicationHealth.criticalSuspended:
        bg = scheme.errorContainer;
        fg = scheme.onErrorContainer;
        icon = Icons.gpp_bad_outlined;
        statusLabel = '高风险 · 已暂停自动裁决或抽检准确率过低';
        summaryText =
            '检测到存在已暂停自动裁决的冲突类型，或有效抽检准确率低于 70%。'
            '本提示不阻塞导出，但强烈建议先进入质检台复核原图或回滚异常批次。';
      case ExportAdjudicationHealth.cautionRestricted:
        bg = scheme.tertiaryContainer;
        fg = scheme.onTertiaryContainer;
        icon = Icons.warning_amber_rounded;
        statusLabel = '需关注 · 部分策略受限或准确率偏低';
        summaryText =
            '存在已禁用批量模式的冲突类型，或有效抽检准确率低于 90%。'
            '本提示不阻塞导出，建议在质检台补充抽检后再发布成书。';
      case ExportAdjudicationHealth.unsampled:
        bg = scheme.tertiaryContainer;
        fg = scheme.onTertiaryContainer;
        icon = Icons.fact_check_outlined;
        statusLabel = '抽检样本不足 · 尚未完成有效人工校准';
        summaryText =
            sc != null &&
                sc.spotCheckUnresolvable > 0 &&
                sc.spotCheckEffectiveCount == 0
            ? '当前仅有 ${sc.spotCheckUnresolvable} 条「无法判读」记录，有效抽检为 0 条（不计入正确或错误）。建议继续抽检至少 3 条可判读样本。'
            : '当前有效人工抽检不足 3 条，暂无法判定 AI 裁决稳定度。建议先抽检确认质量后再导出成书。';
      case ExportAdjudicationHealth.healthy:
        bg = scheme.secondaryContainer;
        fg = scheme.onSecondaryContainer;
        icon = Icons.verified_outlined;
        statusLabel = '质量健康 · 已通过有效人工抽检';
        summaryText = '有效人工抽检达到样本门槛且准确率 ≥ 90%，无暂停或受限冲突策略。';
      case ExportAdjudicationHealth.unavailable:
        bg = scheme.surfaceContainerHighest;
        fg = scheme.onSurface;
        icon = Icons.cloud_off_outlined;
        statusLabel = '质量计分卡暂不可用（非零裁决）';
        summaryText = '未能读取 AI 裁决质量计分卡，无法确认是否存在未抽检或受限的 AI 决策；这不代表项目没有 AI 裁决。';
    }

    final restrictedPolicies = <String>[
      if (sc != null)
        for (final policy in sc.calibratedThresholds)
          if (!policy.autoAdjudicateAllowed)
            '${policy.conflictKind}（已暂停自动裁决）'
          else if (!policy.patternBulkAllowed)
            '${policy.conflictKind}（已禁用批量模式）',
    ];

    final accLabel = sc == null
        ? '—'
        : (!sc.spotCheckSufficientData || sc.spotCheckAccuracy == null)
        ? '样本不足（需 ≥3 条有效抽检）'
        : _percentage(sc.spotCheckAccuracy!);

    return Padding(
      padding: const EdgeInsets.only(top: ScribeSpacing.x2),
      child: Card(
        key: ValueKey('export-readiness-adjudication-card-${health.name}'),
        color: bg,
        child: Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x3),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Icon(icon, color: fg),
                  const SizedBox(width: ScribeSpacing.x2),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          'AI 裁决质量风险提示（非阻塞参考） · $statusLabel',
                          style: Theme.of(context).textTheme.titleSmall
                              ?.copyWith(
                                color: fg,
                                fontWeight: FontWeight.w600,
                              ),
                        ),
                        const SizedBox(height: ScribeSpacing.x1),
                        Text(summaryText, style: TextStyle(color: fg)),
                        if (errorMessage != null &&
                            errorMessage!.isNotEmpty) ...<Widget>[
                          const SizedBox(height: ScribeSpacing.x1),
                          Text(
                            '读取失败详情：$errorMessage',
                            style: Theme.of(context).textTheme.bodySmall
                                ?.copyWith(color: fg),
                          ),
                        ],
                      ],
                    ),
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Wrap(
                    spacing: ScribeSpacing.x1,
                    runSpacing: ScribeSpacing.x1,
                    children: <Widget>[
                      if (health == ExportAdjudicationHealth.unavailable)
                        OutlinedButton.icon(
                          key: const ValueKey(
                            'export-readiness-retry-scorecard',
                          ),
                          onPressed: onRetry,
                          icon: const Icon(Icons.refresh, size: 16),
                          label: const Text('重试读取'),
                        ),
                      OutlinedButton.icon(
                        key: const ValueKey(
                          'export-readiness-open-audit-console',
                        ),
                        onPressed: onOpenConsole,
                        icon: const Icon(Icons.analytics_outlined, size: 16),
                        label: const Text('AI 裁决质检台'),
                      ),
                    ],
                  ),
                ],
              ),
              if (sc != null) ...<Widget>[
                const SizedBox(height: ScribeSpacing.x2),
                Wrap(
                  spacing: ScribeSpacing.x2,
                  runSpacing: ScribeSpacing.x1,
                  children: <Widget>[
                    Text(
                      'AI 自动裁决：${sc.autoAdjudicatedCount} 条（覆盖率 ${_percentage(sc.autoAdjudicationCoverage)}）',
                      style: Theme.of(context).textTheme.bodySmall
                          ?.copyWith(color: fg),
                    ),
                    Text(
                      '有效抽检：${sc.spotCheckEffectiveCount} 条'
                      '${sc.spotCheckUnresolvable > 0 ? ' · 无法判读 ${sc.spotCheckUnresolvable} 条' : ''}',
                      style: Theme.of(context).textTheme.bodySmall
                          ?.copyWith(color: fg),
                    ),
                    Text(
                      '有效准确率：$accLabel',
                      style: Theme.of(context).textTheme.bodySmall
                          ?.copyWith(color: fg),
                    ),
                    Text(
                      '策略状态：${sc.hasSuspendedPolicy ? '含暂停自动裁决' : (sc.hasRestrictedPolicy ? '含禁用批量模式' : '全部正常')}',
                      style: Theme.of(context).textTheme.bodySmall
                          ?.copyWith(color: fg),
                    ),
                  ],
                ),
                if (restrictedPolicies.isNotEmpty) ...<Widget>[
                  const SizedBox(height: ScribeSpacing.x1),
                  Text(
                    '受限/暂停冲突类型：${restrictedPolicies.join('、')}',
                    style: Theme.of(context).textTheme.bodySmall
                        ?.copyWith(color: fg, fontWeight: FontWeight.w600),
                  ),
                ],
              ],
            ],
          ),
        ),
      ),
    );
  }
}

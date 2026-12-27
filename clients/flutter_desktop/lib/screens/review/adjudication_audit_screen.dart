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

/// Autonomous Visual Adjudication quality console: evidence-first stratified
/// spot-checking, live calibration scorecard, and snapshot-locked append-only rollback.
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
  EscalationQueueReport? _escalations;
  LeaseManagementReport? _leases;
  SpotCheckStrategy _strategy = SpotCheckStrategy.stratifiedAll;
  String? _routingFilter;
  int _sampleSize = 15;
  bool _loadingScorecard = false;
  bool _loadingSpotCheck = false;
  bool _loadingEscalations = false;
  bool _loadingLeases = false;
  bool _busyRollback = false;
  bool _busyReleaseLeases = false;
  String? _error;
  String? _escalationsError;
  String? _leasesError;

  // Monotonic request tokens prevent out-of-order async responses overwriting newer state.
  int _scorecardReq = 0;
  int _spotCheckReq = 0;
  int _escalationsReq = 0;
  int _leasesReq = 0;
  final Map<int, int> _evidenceReq = <int, int>{};

  // Per-decision state: persisted feedback, visual evidence, view mode, and in-flight locks.
  final Map<int, ExistingSpotCheckFeedback> _recordedFeedback =
      <int, ExistingSpotCheckFeedback>{};
  final Set<int> _submittingIds = <int>{};
  final Set<int> _expandedEvidenceIds = <int>{};
  final Map<int, EvidenceViewMode> _evidenceModes = <int, EvidenceViewMode>{};
  final Map<int, SpotCheckEvidenceDetail> _evidenceCache =
      <int, SpotCheckEvidenceDetail>{};
  final Map<int, String> _evidenceErrors = <int, String>{};
  final Set<int> _loadingEvidenceIds = <int>{};

  @override
  void initState() {
    super.initState();
    _tabs = TabController(length: 4, vsync: this);
    unawaited(_loadAll());
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  Future<void> _loadAll() async {
    await Future.wait<void>(<Future<void>>[
      _loadScorecard(),
      _loadSpotCheck(),
      _loadEscalations(),
      _loadLeases(),
    ]);
  }

  Future<void> _loadScorecard() async {
    final reqId = ++_scorecardReq;
    setState(() {
      _loadingScorecard = true;
      _error = null;
    });
    try {
      final result = await widget.service.fetchScorecard();
      if (!mounted || reqId != _scorecardReq) return;
      setState(() => _scorecard = result);
    } on Object catch (error) {
      if (!mounted || reqId != _scorecardReq) return;
      setState(() => _error = '$error');
    } finally {
      if (mounted && reqId == _scorecardReq) {
        setState(() => _loadingScorecard = false);
      }
    }
  }

  Future<void> _loadSpotCheck() async {
    final reqId = ++_spotCheckReq;
    setState(() {
      _loadingSpotCheck = true;
      _error = null;
    });
    try {
      final result = await widget.service.fetchSpotCheck(
        strategy: _strategy,
        sampleSize: _sampleSize,
      );
      if (!mounted || reqId != _spotCheckReq) return;
      setState(() {
        _spotCheck = result;
        for (final item in result.samples) {
          if (item.existingFeedback != null) {
            _recordedFeedback[item.decisionId] = item.existingFeedback!;
          }
        }
      });
    } on Object catch (error) {
      if (!mounted || reqId != _spotCheckReq) return;
      setState(() => _error = '$error');
    } finally {
      if (mounted && reqId == _spotCheckReq) {
        setState(() => _loadingSpotCheck = false);
      }
    }
  }

  Future<void> _loadEscalations() async {
    final reqId = ++_escalationsReq;
    setState(() {
      _loadingEscalations = true;
      _escalationsError = null;
    });
    try {
      final result = await widget.service.fetchEscalations(
        routing: _routingFilter,
      );
      if (!mounted || reqId != _escalationsReq) return;
      setState(() => _escalations = result);
    } on Object catch (error) {
      if (!mounted || reqId != _escalationsReq) return;
      setState(() => _escalationsError = '$error');
    } finally {
      if (mounted && reqId == _escalationsReq) {
        setState(() => _loadingEscalations = false);
      }
    }
  }

  Future<void> _loadLeases() async {
    final reqId = ++_leasesReq;
    setState(() {
      _loadingLeases = true;
      _leasesError = null;
    });
    try {
      final result = await widget.service.fetchLeases();
      if (!mounted || reqId != _leasesReq) return;
      setState(() => _leases = result);
    } on Object catch (error) {
      if (!mounted || reqId != _leasesReq) return;
      setState(() => _leasesError = '$error');
    } finally {
      if (mounted && reqId == _leasesReq) {
        setState(() => _loadingLeases = false);
      }
    }
  }

  Future<void> _confirmAndReleaseLeases({
    String? ownerAgent,
    bool forceAll = false,
  }) async {
    if (_busyReleaseLeases) return;
    final targetLabel = ownerAgent != null && ownerAgent.isNotEmpty
        ? 'Agent「$ownerAgent」持有的活跃租约'
        : '当前项目全部活跃 Agent 租约';
    final activeCount = ownerAgent != null && ownerAgent.isNotEmpty
        ? (_leases?.byOwner[ownerAgent] ?? 0)
        : (_leases?.activeCount ?? 0);
    final proceed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('确认释放 Agent 租约（防卡死恢复）'),
        content: SizedBox(
          width: 440,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text('目标：$targetLabel（共 $activeCount 条）'),
              const SizedBox(height: ScribeSpacing.x2),
              const Text(
                '释放后，原本被挂起或崩溃的 Agent 占用的待审条目将立即恢复为可认领状态，'
                '不会删除或回滚任何已提交的裁决记录。',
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
            key: const ValueKey('audit-release-leases-confirm-button'),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('确认释放租约'),
          ),
        ],
      ),
    );
    if (proceed != true || !mounted) return;

    final reqId = ++_leasesReq;
    setState(() {
      _busyReleaseLeases = true;
      _leasesError = null;
    });
    try {
      final result = await widget.service.releaseLeases(
        ownerAgent: ownerAgent,
        forceAll: forceAll,
      );
      if (!mounted || reqId != _leasesReq) return;
      setState(() => _leases = result);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('已释放 ${result.releasedCount} 条活跃 Agent 租约，相关条目已恢复可认领。'),
        ),
      );
      unawaited(_loadScorecard());
    } on Object catch (error) {
      if (!mounted || reqId != _leasesReq) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('释放租约失败：$error')));
    } finally {
      if (mounted) {
        setState(() => _busyReleaseLeases = false);
      }
    }
  }

  Future<void> _loadSampleEvidence(
    int decisionId, {
    EvidenceViewMode? mode,
  }) async {
    final targetMode =
        mode ?? _evidenceModes[decisionId] ?? EvidenceViewMode.tightCrop;
    final reqId = (_evidenceReq[decisionId] ?? 0) + 1;
    _evidenceReq[decisionId] = reqId;
    setState(() {
      _expandedEvidenceIds.add(decisionId);
      _evidenceModes[decisionId] = targetMode;
      _loadingEvidenceIds.add(decisionId);
      _evidenceErrors.remove(decisionId);
    });
    try {
      final detail = await widget.service.fetchSampleEvidence(
        decisionId: decisionId,
        viewMode: targetMode,
      );
      if (!mounted || _evidenceReq[decisionId] != reqId) return;
      setState(() {
        _evidenceCache[decisionId] = detail;
        if (detail.existingFeedback != null) {
          _recordedFeedback[decisionId] = detail.existingFeedback!;
        }
      });
    } on Object catch (error) {
      if (!mounted || _evidenceReq[decisionId] != reqId) return;
      setState(() {
        _evidenceErrors[decisionId] = '$error';
      });
    } finally {
      if (mounted && _evidenceReq[decisionId] == reqId) {
        setState(() => _loadingEvidenceIds.remove(decisionId));
      }
    }
  }

  Future<void> _submitFeedback(
    SpotCheckSampleItem item,
    SpotCheckVerdict verdict, {
    String? correctedText,
    String notes = '',
  }) async {
    if (_submittingIds.contains(item.decisionId)) return;
    if (_recordedFeedback.containsKey(item.decisionId)) return;
    final cachedEvidence = _evidenceCache[item.decisionId];
    if (cachedEvidence != null && cachedEvidence.isStale) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('该裁决所属核验版本已过期，请刷新抽检列表后再复核。')),
      );
      return;
    }
    if (verdict == SpotCheckVerdict.confirmed &&
        cachedEvidence != null &&
        !cachedEvidence.hasVisualImage) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('原始扫描图加载失败，无法盲目确认正确，请改用「无法判读」或检查原图。')),
      );
      return;
    }

    setState(() => _submittingIds.add(item.decisionId));
    try {
      final result = await widget.service.recordSpotCheckFeedback(
        decisionId: item.decisionId,
        verdict: verdict,
        correctedText: correctedText,
        notes: notes,
      );
      if (!mounted) return;
      final effectiveVerdict = SpotCheckVerdict.fromWire(result.humanVerdict);
      setState(() {
        _recordedFeedback[item.decisionId] = ExistingSpotCheckFeedback(
          feedbackId: result.feedbackId,
          verdict: effectiveVerdict,
          correctedText: result.correctedText ?? correctedText,
          notes: result.notes.isNotEmpty ? result.notes : notes,
          createdAt: '',
        );
      });
      final policy = result.updatedPolicy;
      final thresholdNote = policy == null
          ? ''
          : '（${policy.conflictKind} 校准阈值 ${(policy.calibratedThreshold * 100).toStringAsFixed(0)}%，'
                '${policy.autoAdjudicateAllowed ? '允许自动裁决' : '已暂停自动裁决'}）';
      final prefix = result.duplicate ? '该条目此前已记录反馈（已幂等复用）：' : '已记录人工抽检反馈：';
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('$prefix${effectiveVerdict.label}$thresholdNote'),
        ),
      );
      unawaited(_loadScorecard());
    } on Object catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('反馈提交失败：$error')));
    } finally {
      if (mounted) {
        setState(() => _submittingIds.remove(item.decisionId));
      }
    }
  }

  Future<void> _promptCorrection(SpotCheckSampleItem item) async {
    if (_submittingIds.contains(item.decisionId) ||
        _recordedFeedback.containsKey(item.decisionId)) {
      return;
    }
    final result = await showDialog<({String correctedText, String notes})>(
      context: context,
      builder: (_) => _CorrectionDialog(item: item),
    );
    if (result == null ||
        result.correctedText.isEmpty ||
        result.correctedText == item.selectedText.trim() ||
        !mounted) {
      return;
    }
    await _submitFeedback(
      item,
      SpotCheckVerdict.corrected,
      correctedText: result.correctedText,
      notes: result.notes,
    );
  }

  Future<void> _previewAndRollback({String? batchId, String? ruleKey}) async {
    if (_busyRollback) return;
    setState(() => _busyRollback = true);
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
        setState(() => _busyRollback = false);
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('回滚预览失败：$error')));
      }
      return;
    }
    if (!mounted) return;
    setState(() => _busyRollback = false);

    final targetLabel = batchId != null ? '批次 $batchId' : '规则 $ruleKey';
    final reasonController = TextEditingController(
      text: '桌面端质检回滚：$targetLabel',
    );
    final proceed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('确认安全回滚（快照锁定 · 仅追加零删除）'),
        content: SizedBox(
          width: 480,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text('目标：$targetLabel'),
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                '预计回滚条目数：${preview.rolledBackCount} 条'
                '${preview.alreadyRolledBackCount > 0 ? '（另有 ${preview.alreadyRolledBackCount} 条此前已回滚）' : ''}',
                style: Theme.of(ctx).textTheme.titleSmall
                    ?.copyWith(fontWeight: FontWeight.w600),
              ),
              const SizedBox(height: ScribeSpacing.x15),
              const Text(
                '确认执行时将严格锁定本次预览匹配的决策 ID 快照，不会因并发新增裁决而扩大回滚范围；'
                '仅向 decision_rollbacks 表追加记录，绝不删除原始 OCR 证据或历史裁决。',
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

    setState(() => _busyRollback = true);
    try {
      final result = await widget.service.rollback(
        batchId: batchId,
        ruleKey: ruleKey,
        decisionIds: preview.matchedDecisionIds.isNotEmpty
            ? preview.matchedDecisionIds
            : null,
        reason: reason,
        dryRun: false,
      );
      if (!mounted) return;
      final driftNote = result.alreadyRolledBackCount > 0
          ? '（跳过 ${result.alreadyRolledBackCount} 条已回滚条目）'
          : '';
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            '已安全回滚 ${result.rolledBackCount} 条裁决$driftNote，相关条目已返回待审队列。',
          ),
        ),
      );
      await _loadAll();
    } on Object catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('回滚执行失败：$error')));
    } finally {
      if (mounted) setState(() => _busyRollback = false);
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
            onPressed:
                (_loadingScorecard ||
                    _loadingSpotCheck ||
                    _loadingEscalations ||
                    _loadingLeases)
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
            Tab(
              key: ValueKey('audit-tab-escalations'),
              icon: Icon(Icons.assignment_late_outlined),
              text: 'AI 升级队列',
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
                _buildEscalationsTab(context),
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
        ? '待有效抽检'
        : '${(card.spotCheckAccuracy! * 100).toStringAsFixed(1)}%';
    final coverageText =
        '${(card.autoAdjudicationCoverage * 100).toStringAsFixed(1)}%';
    final overrideText =
        '${(card.humanOverrideRate * 100).toStringAsFixed(1)}%';
    final unresSuffix = card.spotCheckUnresolvable > 0
        ? ' · 无法判读 ${card.spotCheckUnresolvable}（不计入分母）'
        : '';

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
          )
        else if (card.hasRestrictedPolicy)
          Card(
            color: scheme.tertiaryContainer,
            child: Padding(
              padding: const EdgeInsets.all(ScribeSpacing.x3),
              child: Row(
                children: <Widget>[
                  Icon(Icons.info_outline, color: scheme.onTertiaryContainer),
                  const SizedBox(width: ScribeSpacing.x2),
                  Expanded(
                    child: Text(
                      '部分冲突类型的批量模式应用已收紧禁用，建议继续抽检核查。',
                      style: TextStyle(color: scheme.onTertiaryContainer),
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
              '有效抽检准确率',
              accuracyText,
              subtitle:
                  '有效 ${card.spotCheckEffectiveCount} 条（确认 ${card.spotCheckConfirmed} / 修正 ${card.spotCheckCorrected}）$unresSuffix'
                  '${!card.spotCheckSufficientData ? ' · 样本不足（<3）' : ''}',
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
            _metricTile(
              context,
              'AI 升级待人工',
              '${card.activeEscalationsCount} 条',
              subtitle: card.activeEscalationsCount > 0
                  ? 'Agent 已暂停重复拉取，等待人工处理'
                  : '当前无活跃升级项',
            ),
            _metricTile(
              context,
              '活跃 Agent 租约',
              '${card.activeLeasesCount} 条',
              subtitle: card.activeLeasesCount > 0 ? '可在下方强制释放卡死租约' : '当前无阻塞租约',
            ),
          ],
        ),
        if (_leases != null && _leases!.activeCount > 0) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          _buildActiveLeasesCard(context, _leases!),
        ] else if (_leasesError != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          Text(
            '读取活跃租约失败：$_leasesError',
            key: const ValueKey('audit-leases-error-banner'),
            style: Theme.of(context).textTheme.bodySmall
                ?.copyWith(color: Theme.of(context).colorScheme.error),
          ),
        ],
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
                  '有效样本 ${policy.effectiveSamples} 条（确认 ${policy.confirmed} / 修正 ${policy.corrected}'
                  '${policy.unresolvable > 0 ? ' / 无法判读 ${policy.unresolvable}' : ''}）'
                  '${!policy.sufficientData ? ' · 样本不足' : ''}',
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
        if (card.accuracyByConflictType.isNotEmpty) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          Text(
            '按冲突类型准确率',
            key: const ValueKey('audit-conflict-accuracy-section'),
            style: Theme.of(context).textTheme.titleMedium,
          ),
          const SizedBox(height: ScribeSpacing.x2),
          ...card.accuracyByConflictType.map(
            (bucket) => _buildAccuracyBucketCard(
              context,
              bucket,
              icon: Icons.category_outlined,
            ),
          ),
        ],
        if (card.accuracyByModel.isNotEmpty) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          Text('按 Agent 模型准确率', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: ScribeSpacing.x2),
          ...card.accuracyByModel.map(
            (bucket) => _buildAccuracyBucketCard(
              context,
              bucket,
              icon: Icons.smart_toy_outlined,
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildAccuracyBucketCard(
    BuildContext context,
    AccuracyBucket bucket, {
    required IconData icon,
  }) {
    final accLabel = bucket.accuracy == null
        ? '无有效样本'
        : '${(bucket.accuracy! * 100).toStringAsFixed(1)}%';
    final unresText = bucket.unresolvable > 0
        ? ' · 无法判读 ${bucket.unresolvable}'
        : '';
    return Card(
      child: ListTile(
        leading: Icon(icon),
        title: Text(bucket.key),
        subtitle: Text(
          '有效 ${bucket.effectiveSamples} / 总计 ${bucket.samples} 条 · '
          '确认 ${bucket.confirmed} / 修正 ${bucket.corrected}$unresText'
          '${!bucket.sufficientData ? '（样本不足）' : ''}',
        ),
        trailing: Text(
          accLabel,
          style: Theme.of(context).textTheme.titleMedium,
        ),
      ),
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
    final recorded =
        _recordedFeedback[item.decisionId] ?? item.existingFeedback;
    final submitting = _submittingIds.contains(item.decisionId);
    final expanded = _expandedEvidenceIds.contains(item.decisionId);
    final evidence = _evidenceCache[item.decisionId];
    final evidenceError = _evidenceErrors[item.decisionId];
    final loadingEvidence = _loadingEvidenceIds.contains(item.decisionId);
    final isStale = evidence?.isStale ?? false;
    final hasImageFailure =
        (evidence != null && !evidence.hasVisualImage) || evidenceError != null;
    final actionsLocked = submitting || recorded != null || isStale;
    final scheme = Theme.of(context).colorScheme;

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
                if (item.riskScore != null)
                  Chip(
                    label: Text(
                      '风险 ${(item.riskScore! * 100).toStringAsFixed(0)}%',
                    ),
                  ),
                if (recorded != null)
                  Chip(
                    key: ValueKey('audit-recorded-badge-${item.decisionId}'),
                    avatar: const Icon(Icons.check_circle_outline, size: 16),
                    backgroundColor: scheme.secondaryContainer,
                    label: Text(
                      '已反馈：${recorded.verdict.label}'
                      '${recorded.correctedText != null && recorded.correctedText!.isNotEmpty ? ' → ${recorded.correctedText}' : ''}',
                    ),
                  ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x2),
            // Evidence-first text comparison: Primary OCR vs Secondary OCR vs Agent Selected.
            _buildTextComparisonBlock(context, item, evidence),
            const SizedBox(height: ScribeSpacing.x2),
            Row(
              children: <Widget>[
                TextButton.icon(
                  key: ValueKey('audit-evidence-toggle-${item.decisionId}'),
                  onPressed: () {
                    if (expanded) {
                      setState(
                        () => _expandedEvidenceIds.remove(item.decisionId),
                      );
                    } else {
                      unawaited(_loadSampleEvidence(item.decisionId));
                    }
                  },
                  icon: Icon(
                    expanded ? Icons.expand_less : Icons.image_search_outlined,
                    size: 18,
                  ),
                  label: Text(expanded ? '收起原始扫描证据' : '查看原始扫描证据'),
                ),
                if (expanded) ...<Widget>[
                  const SizedBox(width: ScribeSpacing.x2),
                  ...EvidenceViewMode.values.map(
                    (mode) => Padding(
                      padding: const EdgeInsets.only(right: ScribeSpacing.x1),
                      child: ChoiceChip(
                        key: ValueKey(
                          'audit-evidence-mode-${item.decisionId}-${mode.wireValue}',
                        ),
                        label: Text(mode.label),
                        selected:
                            (_evidenceModes[item.decisionId] ??
                                EvidenceViewMode.tightCrop) ==
                            mode,
                        onSelected: loadingEvidence
                            ? null
                            : (_) => unawaited(
                                _loadSampleEvidence(
                                  item.decisionId,
                                  mode: mode,
                                ),
                              ),
                      ),
                    ),
                  ),
                ],
              ],
            ),
            if (expanded)
              _buildVisualEvidencePanel(
                context,
                item.decisionId,
                evidence: evidence,
                loading: loadingEvidence,
                errorText: evidenceError,
              ),
            if (isStale)
              Padding(
                padding: const EdgeInsets.only(top: ScribeSpacing.x2),
                child: Container(
                  key: ValueKey('audit-stale-banner-${item.decisionId}'),
                  width: double.infinity,
                  padding: const EdgeInsets.all(ScribeSpacing.x2),
                  decoration: BoxDecoration(
                    color: scheme.errorContainer,
                    borderRadius: BorderRadius.circular(ScribeRadii.control),
                  ),
                  child: Text(
                    '该裁决属于过期核验版本（页面已重新核验），已禁止提交抽检反馈，请刷新列表。',
                    style: TextStyle(color: scheme.onErrorContainer),
                  ),
                ),
              ),
            const SizedBox(height: ScribeSpacing.x2),
            Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x1,
              children: <Widget>[
                FilledButton.tonalIcon(
                  key: ValueKey('audit-confirm-${item.decisionId}'),
                  onPressed: (actionsLocked || hasImageFailure)
                      ? null
                      : () => unawaited(
                          _submitFeedback(item, SpotCheckVerdict.confirmed),
                        ),
                  icon: const Icon(Icons.check, size: 16),
                  label: const Text('确认正确'),
                ),
                OutlinedButton.icon(
                  key: ValueKey('audit-correct-${item.decisionId}'),
                  onPressed: actionsLocked
                      ? null
                      : () => unawaited(_promptCorrection(item)),
                  icon: const Icon(Icons.edit_outlined, size: 16),
                  label: const Text('标为错误并修正'),
                ),
                TextButton.icon(
                  key: ValueKey('audit-unresolvable-${item.decisionId}'),
                  onPressed: actionsLocked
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

  Widget _buildTextComparisonBlock(
    BuildContext context,
    SpotCheckSampleItem item,
    SpotCheckEvidenceDetail? evidence,
  ) {
    final scheme = Theme.of(context).colorScheme;
    final primaryText = evidence?.primaryText.isNotEmpty == true
        ? evidence!.primaryText
        : item.primaryText;
    final secondaryText = evidence?.secondaryText.isNotEmpty == true
        ? evidence!.secondaryText
        : item.secondaryText;
    final pConf = evidence?.primaryOcrConfidence ?? item.primaryOcrConfidence;
    final sConf =
        evidence?.secondaryOcrConfidence ?? item.secondaryOcrConfidence;
    final ctxBefore = evidence?.contextBefore.isNotEmpty == true
        ? evidence!.contextBefore
        : item.contextBefore;
    final ctxAfter = evidence?.contextAfter.isNotEmpty == true
        ? evidence!.contextAfter
        : item.contextAfter;

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(ScribeSpacing.x2),
      decoration: BoxDecoration(
        color: scheme.surfaceContainerLowest,
        border: Border.all(color: scheme.outlineVariant),
        borderRadius: BorderRadius.circular(ScribeRadii.control),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          if (ctxBefore.isNotEmpty)
            Text(
              '上文：${ctxBefore.join(' / ')}',
              style: Theme.of(context).textTheme.bodySmall
                  ?.copyWith(color: scheme.onSurfaceVariant),
            ),
          if (primaryText.isNotEmpty || secondaryText.isNotEmpty) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x1),
            SelectableText(
              '主引擎 OCR${pConf != null ? ' (${(pConf * 100).toStringAsFixed(0)}%)' : ''}：'
              '${primaryText.isEmpty ? '（空）' : primaryText}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            SelectableText(
              '副引擎 OCR${sConf != null ? ' (${(sConf * 100).toStringAsFixed(0)}%)' : ''}：'
              '${secondaryText.isEmpty ? '（空）' : secondaryText}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            const SizedBox(height: ScribeSpacing.x1),
          ],
          SelectableText(
            'AI 最终采用：${item.selectedText.isEmpty ? '（空文本）' : item.selectedText}',
            style: Theme.of(context).textTheme.bodyMedium
                ?.copyWith(fontWeight: FontWeight.w600),
          ),
          if (ctxAfter.isNotEmpty) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x1),
            Text(
              '下文：${ctxAfter.join(' / ')}',
              style: Theme.of(context).textTheme.bodySmall
                  ?.copyWith(color: scheme.onSurfaceVariant),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildVisualEvidencePanel(
    BuildContext context,
    int decisionId, {
    required SpotCheckEvidenceDetail? evidence,
    required bool loading,
    required String? errorText,
  }) {
    final scheme = Theme.of(context).colorScheme;
    if (loading && evidence == null) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: ScribeSpacing.x3),
        child: Center(child: CircularProgressIndicator()),
      );
    }
    if (errorText != null) {
      return Container(
        key: ValueKey('audit-evidence-error-$decisionId'),
        margin: const EdgeInsets.only(top: ScribeSpacing.x15),
        padding: const EdgeInsets.all(ScribeSpacing.x2),
        decoration: BoxDecoration(
          color: scheme.errorContainer,
          borderRadius: BorderRadius.circular(ScribeRadii.control),
        ),
        child: Text(
          '原始扫描证据加载失败：$errorText',
          style: TextStyle(color: scheme.onErrorContainer),
        ),
      );
    }
    if (evidence == null) {
      return const SizedBox.shrink();
    }
    if (!evidence.hasVisualImage) {
      return Container(
        key: ValueKey('audit-evidence-error-$decisionId'),
        margin: const EdgeInsets.only(top: ScribeSpacing.x15),
        padding: const EdgeInsets.all(ScribeSpacing.x2),
        decoration: BoxDecoration(
          color: scheme.errorContainer,
          borderRadius: BorderRadius.circular(ScribeRadii.control),
        ),
        child: Text(
          '原始扫描证据不可用（${evidence.imageErrorCode ?? 'missing_image'}）：'
          '${evidence.imageErrorMessage ?? '无法读取原始扫描图像，已禁止盲目确认。'}',
          style: TextStyle(color: scheme.onErrorContainer),
        ),
      );
    }
    return Container(
      margin: const EdgeInsets.only(top: ScribeSpacing.x15),
      constraints: const BoxConstraints(maxHeight: 280),
      width: double.infinity,
      decoration: BoxDecoration(
        border: Border.all(color: scheme.outlineVariant),
        borderRadius: BorderRadius.circular(ScribeRadii.control),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        child: InteractiveViewer(
          minScale: 0.8,
          maxScale: 4.0,
          child: Image.memory(
            evidence.imageBytes!,
            key: ValueKey('audit-evidence-image-$decisionId'),
            fit: BoxFit.contain,
            errorBuilder: (ctx, err, _) => Padding(
              padding: const EdgeInsets.all(ScribeSpacing.x2),
              child: Text('图像解码失败：$err'),
            ),
          ),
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
                    '仅追加快照回滚保障：所有回滚先经 dry-run 预览并锁定匹配决策 ID，确认后仅记录回滚审计日志，'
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
                  onPressed: _busyRollback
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
                        onPressed: _busyRollback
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

  Widget _buildActiveLeasesCard(
    BuildContext context,
    LeaseManagementReport report,
  ) {
    final scheme = Theme.of(context).colorScheme;
    return Card(
      key: const ValueKey('audit-active-leases-card'),
      color: scheme.secondaryContainer,
      child: Padding(
        padding: const EdgeInsets.all(ScribeSpacing.x3),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                Icon(
                  Icons.lock_clock_outlined,
                  color: scheme.onSecondaryContainer,
                ),
                const SizedBox(width: ScribeSpacing.x2),
                Expanded(
                  child: Text(
                    '活跃 Agent 租约（防卡死恢复）· 共 ${report.activeCount} 条',
                    style: Theme.of(context).textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w600,
                      color: scheme.onSecondaryContainer,
                    ),
                  ),
                ),
                FilledButton.tonalIcon(
                  key: const ValueKey('audit-release-all-leases-button'),
                  onPressed: _busyReleaseLeases
                      ? null
                      : () =>
                            unawaited(_confirmAndReleaseLeases(forceAll: true)),
                  icon: const Icon(Icons.lock_open_outlined, size: 16),
                  label: const Text('释放全部租约'),
                ),
              ],
            ),
            if (report.byOwner.isNotEmpty) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x2),
              Wrap(
                spacing: ScribeSpacing.x2,
                runSpacing: ScribeSpacing.x15,
                children: report.byOwner.entries
                    .map(
                      (entry) => ActionChip(
                        key: ValueKey('audit-release-owner-${entry.key}'),
                        avatar: const Icon(Icons.smart_toy_outlined, size: 16),
                        label: Text('${entry.key}：${entry.value} 条（点击释放）'),
                        onPressed: _busyReleaseLeases
                            ? null
                            : () => unawaited(
                                _confirmAndReleaseLeases(ownerAgent: entry.key),
                              ),
                      ),
                    )
                    .toList(),
              ),
            ],
            if (_leasesError != null) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                _leasesError!,
                style: Theme.of(context).textTheme.bodySmall
                    ?.copyWith(color: scheme.error),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildEscalationsTab(BuildContext context) {
    final report = _escalations;
    final scheme = Theme.of(context).colorScheme;
    const baseRoutingCodes = <String>[
      'human_unresolvable',
      'defer_to_human',
      'cross_verify',
      'human_cross_verify_required',
      'human_cross_verify_disagreement',
    ];
    final extraCodes = <String>[
      if (report != null)
        for (final key in report.byRouting.keys)
          if (!baseRoutingCodes.contains(key)) key,
    ];
    final routingOptions = <(String?, String)>[
      (null, '全部'),
      for (final code in <String>[...baseRoutingCodes, ...extraCodes])
        (code, AgentEscalationItem.routingLabelFor(code)),
    ];

    return Column(
      children: <Widget>[
        Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x3),
          child: Align(
            alignment: Alignment.centerLeft,
            child: Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x15,
              children: routingOptions.map((opt) {
                final code = opt.$1;
                final label = opt.$2;
                final count = code == null
                    ? report?.totalActive
                    : report?.byRouting[code];
                final suffix = count != null ? ' ($count)' : '';
                return ChoiceChip(
                  key: ValueKey('audit-escalation-filter-${code ?? 'all'}'),
                  label: Text('$label$suffix'),
                  selected: _routingFilter == code,
                  onSelected: (selected) {
                    if (!selected) return;
                    setState(() => _routingFilter = code);
                    unawaited(_loadEscalations());
                  },
                );
              }).toList(),
            ),
          ),
        ),
        if (_loadingEscalations && report != null)
          const LinearProgressIndicator(minHeight: 2)
        else
          const Divider(height: 1),
        Expanded(
          child: _loadingEscalations && report == null
              ? const Center(child: CircularProgressIndicator())
              : _escalationsError != null
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(ScribeSpacing.x4),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        Text(_escalationsError!, textAlign: TextAlign.center),
                        const SizedBox(height: ScribeSpacing.x2),
                        OutlinedButton(
                          onPressed: () => unawaited(_loadEscalations()),
                          child: const Text('重试加载升级队列'),
                        ),
                      ],
                    ),
                  ),
                )
              : (report == null || report.items.isEmpty)
              ? const Center(child: Text('当前没有活跃的 AI 升级待人工条目。'))
              : ListView.builder(
                  padding: const EdgeInsets.all(ScribeSpacing.x4),
                  itemCount: report.items.length,
                  itemBuilder: (ctx, index) =>
                      _buildEscalationCard(ctx, report.items[index], scheme),
                ),
        ),
      ],
    );
  }

  Widget _buildEscalationCard(
    BuildContext context,
    AgentEscalationItem item,
    ColorScheme scheme,
  ) {
    final confText = item.reportedConfidence == null
        ? '未报告'
        : '${(item.reportedConfidence! * 100).toStringAsFixed(0)}%';
    final agentLabel = item.modelName.isNotEmpty
        ? '${item.agentName} / ${item.modelName}'
        : item.agentName;
    return Card(
      key: ValueKey('audit-escalation-card-${item.escalationId}'),
      margin: const EdgeInsets.only(bottom: ScribeSpacing.x3),
      child: Padding(
        padding: const EdgeInsets.all(ScribeSpacing.x3),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x15,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: <Widget>[
                Text(
                  '第 ${item.pageIndex + 1} 页 · 条目 #${item.pairIndex + 1}',
                  style: Theme.of(context).textTheme.titleSmall
                      ?.copyWith(fontWeight: FontWeight.w600),
                ),
                Chip(
                  label: Text(item.routingLabel),
                  backgroundColor: scheme.errorContainer,
                  labelStyle: TextStyle(color: scheme.onErrorContainer),
                ),
                if (item.conflictKind.isNotEmpty)
                  Chip(label: Text(item.conflictKind)),
                Chip(label: Text('置信度：$confText')),
                if (item.isStaleToken)
                  Chip(
                    key: ValueKey(
                      'audit-escalation-stale-${item.escalationId}',
                    ),
                    label: const Text('证据已更新（可重新认领）'),
                    backgroundColor: scheme.tertiaryContainer,
                    labelStyle: TextStyle(color: scheme.onTertiaryContainer),
                  ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x2),
            Text(
              '升级来源：$agentLabel · 建议动作：${item.suggestedChoice.isEmpty ? '无' : item.suggestedChoice}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            if ((item.primaryText != null && item.primaryText!.isNotEmpty) ||
                (item.secondaryText != null &&
                    item.secondaryText!.isNotEmpty)) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x2),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(ScribeSpacing.x2),
                decoration: BoxDecoration(
                  color: scheme.surfaceContainerHighest,
                  borderRadius: BorderRadius.circular(ScribeRadii.control),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      'Primary OCR：${item.primaryText ?? '（空）'}',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                    const SizedBox(height: ScribeSpacing.x1),
                    Text(
                      'Secondary OCR：${item.secondaryText ?? '（空）'}',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                    if (item.suggestedText != null &&
                        item.suggestedText!.isNotEmpty) ...<Widget>[
                      const SizedBox(height: ScribeSpacing.x1),
                      Text(
                        'AI 暂存建议：${item.suggestedText}',
                        style: Theme.of(context).textTheme.bodySmall
                            ?.copyWith(fontWeight: FontWeight.w600),
                      ),
                    ],
                  ],
                ),
              ),
            ],
            if (item.rationale.isNotEmpty) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x2),
              Text(
                '升级说明：${item.rationale}',
                style: Theme.of(context).textTheme.bodyMedium,
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _metricTile(
    BuildContext context,
    String title,
    String value, {
    String? subtitle,
  }) {
    return SizedBox(
      width: 215,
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

class _CorrectionDialog extends StatefulWidget {
  const _CorrectionDialog({required this.item});

  final SpotCheckSampleItem item;

  @override
  State<_CorrectionDialog> createState() => _CorrectionDialogState();
}

class _CorrectionDialogState extends State<_CorrectionDialog> {
  late final TextEditingController _textController;
  late final TextEditingController _notesController;

  @override
  void initState() {
    super.initState();
    _textController = TextEditingController(text: widget.item.selectedText);
    _notesController = TextEditingController();
  }

  @override
  void dispose() {
    _textController.dispose();
    _notesController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final originalTrimmed = widget.item.selectedText.trim();
    final current = _textController.text.trim();
    final isUnchanged = current == originalTrimmed;
    final canSubmit = current.isNotEmpty && !isUnchanged;

    return AlertDialog(
      title: Text(
        '修正第 ${widget.item.pageIndex + 1} 页条目 #${widget.item.pairIndex + 1}',
      ),
      content: SizedBox(
        width: 480,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              const Text('输入人工核对原图后的正确文字。系统将在同一事务内追加人工裁决并重新校准该类冲突阈值。'),
              const SizedBox(height: ScribeSpacing.x2),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(ScribeSpacing.x2),
                decoration: BoxDecoration(
                  color: Theme.of(context).colorScheme.surfaceContainerHighest,
                  borderRadius: BorderRadius.circular(ScribeRadii.control),
                ),
                child: Text(
                  'AI 原选文字：${widget.item.selectedText.isEmpty ? '（空文本）' : widget.item.selectedText}',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
              ),
              const SizedBox(height: ScribeSpacing.x3),
              TextField(
                key: const ValueKey('audit-correction-text-field'),
                controller: _textController,
                maxLines: 3,
                onChanged: (_) => setState(() {}),
                decoration: InputDecoration(
                  labelText: '修正后的文字',
                  border: const OutlineInputBorder(),
                  errorText: current.isEmpty
                      ? '修正文字不能为空'
                      : (isUnchanged ? '修正文字必须与 AI 原先选择的文字不同' : null),
                ),
              ),
              const SizedBox(height: ScribeSpacing.x2),
              TextField(
                controller: _notesController,
                decoration: const InputDecoration(
                  labelText: '备注（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
            ],
          ),
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('取消'),
        ),
        FilledButton(
          key: const ValueKey('audit-correction-submit-button'),
          onPressed: canSubmit
              ? () => Navigator.of(context).pop((
                  correctedText: _textController.text.trim(),
                  notes: _notesController.text.trim(),
                ))
              : null,
          child: const Text('保存修正并校准'),
        ),
      ],
    );
  }
}

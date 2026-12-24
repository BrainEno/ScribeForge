import 'package:flutter/material.dart';

import '../../models/commercial_maturity_models.dart';
import '../../services/pro_analysis_service.dart';
import '../../theme/scribe_theme.dart';

class LargeBookBatchOpsPanel extends StatefulWidget {
  const LargeBookBatchOpsPanel({
    super.key,
    required this.service,
    this.dbPath,
    this.projectId = 1,
    this.blocksJsonPath,
    this.onJumpToPage,
    this.initialTriage,
    this.initialVelocity,
  });

  final ProAnalysisService? service;
  final String? dbPath;
  final int projectId;
  final String? blocksJsonPath;
  final ValueChanged<int>? onJumpToPage;
  final BatchTriageReportModel? initialTriage;
  final ChapterVelocityReportModel? initialVelocity;

  @override
  State<LargeBookBatchOpsPanel> createState() => _LargeBookBatchOpsPanelState();
}

class _LargeBookBatchOpsPanelState extends State<LargeBookBatchOpsPanel> {
  final TextEditingController _blocksPathCtrl = TextEditingController();
  final TextEditingController _patternCtrl = TextEditingController();
  final TextEditingController _replaceCtrl = TextEditingController();
  final TextEditingController _pageStartCtrl = TextEditingController();
  final TextEditingController _pageEndCtrl = TextEditingController();
  final TextEditingController _elapsedCtrl = TextEditingController(text: '2.0');

  bool _useRegex = false;
  bool _caseInsensitive = false;
  bool _busy = false;
  String? _error;
  String? _statusNote;

  BatchTriageReportModel? _triage;
  BatchFindReplaceReportModel? _findReplace;
  ChapterVelocityReportModel? _velocity;

  @override
  void initState() {
    super.initState();
    _blocksPathCtrl.text = widget.blocksJsonPath ?? '';
    _triage = widget.initialTriage;
    _velocity = widget.initialVelocity;
  }

  @override
  void dispose() {
    _blocksPathCtrl.dispose();
    _patternCtrl.dispose();
    _replaceCtrl.dispose();
    _pageStartCtrl.dispose();
    _pageEndCtrl.dispose();
    _elapsedCtrl.dispose();
    super.dispose();
  }

  String? get _effectiveBlocksPath {
    final trimmed = _blocksPathCtrl.text.trim();
    return trimmed.isEmpty ? null : trimmed;
  }

  Future<void> _runTriageAndVelocity() async {
    final svc = widget.service;
    if (svc == null) {
      setState(() => _error = '未配置后端分析服务。');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _statusNote = null;
    });
    try {
      final elapsed = double.tryParse(_elapsedCtrl.text.trim()) ?? 1.0;
      final triage = await svc.runBatchTriage(
        blocksJsonPath: _effectiveBlocksPath,
        dbPath: widget.dbPath,
        projectId: widget.projectId,
      );
      final velocity = await svc.loadProofingVelocity(
        blocksJsonPath: _effectiveBlocksPath,
        dbPath: widget.dbPath,
        projectId: widget.projectId,
        elapsedHours: elapsed > 0 ? elapsed : 1.0,
      );
      if (!mounted) return;
      setState(() {
        _triage = triage;
        _velocity = velocity;
        _busy = false;
        _statusNote =
            '已完成分诊与速率统计：待复核 ${triage.unreviewedBlocks} 块，规划 ${triage.sprints.length} 个冲刺批次。';
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = '批量分诊或速率统计失败：$e';
      });
    }
  }

  Future<void> _runFindReplace({required bool apply}) async {
    final svc = widget.service;
    if (svc == null) {
      setState(() => _error = '未配置后端分析服务。');
      return;
    }
    final pattern = _patternCtrl.text;
    if (pattern.isEmpty) {
      setState(() {
        _error = '请输入查找内容或正则表达式。';
      });
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _statusNote = null;
    });
    try {
      final pageStart = int.tryParse(_pageStartCtrl.text.trim());
      final pageEnd = int.tryParse(_pageEndCtrl.text.trim());
      final result = await svc.runBatchFindReplace(
        pattern: pattern,
        replacement: _replaceCtrl.text,
        blocksJsonPath: _effectiveBlocksPath,
        dbPath: widget.dbPath,
        projectId: widget.projectId,
        useRegex: _useRegex,
        caseInsensitive: _caseInsensitive,
        pageStart: pageStart,
        pageEnd: pageEnd,
        apply: apply,
      );
      if (!mounted) return;
      setState(() {
        _findReplace = result;
        _busy = false;
        _statusNote = apply
            ? '已应用 ${result.totalReplacements} 处替换（${result.modifiedBlockCount} 块，已保留撤销快照）。'
            : '预演命中 ${result.totalReplacements} 处替换（涉及 ${result.pagesAffected.length} 页）。';
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = '批量查找替换失败：$e';
      });
    }
  }

  Color _tierColor(String tier) {
    switch (tier) {
      case 'critical':
        return ScribePalette.amber;
      case 'high':
        return ScribePalette.info;
      case 'medium':
        return ScribePalette.forest;
      default:
        return ScribePalette.mutedInk;
    }
  }

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      child: Container(
        padding: const EdgeInsets.all(ScribeSpacing.x4),
        decoration: BoxDecoration(
          color: ScribePalette.paper,
          borderRadius: BorderRadius.circular(ScribeRadii.panel),
          border: Border.all(color: ScribePalette.border),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                const Icon(
                  Icons.playlist_add_check,
                  color: ScribePalette.forest,
                ),
                const SizedBox(width: ScribeSpacing.x2),
                const Expanded(
                  child: Text(
                    '大部头批量校对工作台（300–600 页分诊 / 冲刺 / 安全批替换 / 速率 ETA）',
                    style: TextStyle(
                      fontSize: ScribeType.sectionTitle,
                      fontWeight: FontWeight.w700,
                      color: ScribePalette.ink,
                    ),
                  ),
                ),
                FilledButton.icon(
                  onPressed: _busy ? null : _runTriageAndVelocity,
                  icon: const Icon(Icons.bolt),
                  label: const Text('刷新分诊与速率'),
                ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x3),
            Row(
              children: <Widget>[
                Expanded(
                  flex: 3,
                  child: TextField(
                    controller: _blocksPathCtrl,
                    decoration: const InputDecoration(
                      labelText: '全书 Blocks JSON 路径（留空则直接读取项目 SQLite）',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                ),
                const SizedBox(width: ScribeSpacing.x2),
                Expanded(
                  child: TextField(
                    controller: _elapsedCtrl,
                    decoration: const InputDecoration(
                      labelText: '已校对耗时(小时)',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                ),
              ],
            ),
            if (_busy) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x3),
              const LinearProgressIndicator(),
            ],
            if (_error != null) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x3),
              Text(
                _error!,
                style: const TextStyle(
                  color: ScribePalette.amber,
                  fontSize: ScribeType.body,
                ),
              ),
            ],
            if (_statusNote != null) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x2),
              Text(
                _statusNote!,
                style: const TextStyle(
                  color: ScribePalette.forest,
                  fontSize: ScribeType.body,
                ),
              ),
            ],
            if (_velocity != null) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x4),
              _buildVelocitySummary(_velocity!),
            ],
            if (_triage != null) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x4),
              _buildTriageSummary(_triage!),
            ],
            const SizedBox(height: ScribeSpacing.x4),
            _buildFindReplaceSection(),
          ],
        ),
      ),
    );
  }

  Widget _buildVelocitySummary(ChapterVelocityReportModel report) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceMuted,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            '分章校对进度与 ETA · 完成率 ${report.overallCompletionPct.toStringAsFixed(1)}% '
            '(${report.reviewedBlocks}/${report.totalBlocks} 块 · '
            '${report.pagesPerHour.toStringAsFixed(1)} 页/时 · '
            '预计剩余 ${report.estimatedRemainingHours.toStringAsFixed(1)} 小时)',
            style: const TextStyle(
              fontSize: ScribeType.body,
              fontWeight: FontWeight.w700,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          for (final ch in report.chapters.take(6))
            Padding(
              padding: const EdgeInsets.only(bottom: ScribeSpacing.x15),
              child: Row(
                children: <Widget>[
                  Expanded(
                    flex: 3,
                    child: Text(
                      '${ch.chapterTitle} (P${ch.pageStart}–P${ch.pageEnd})',
                      style: const TextStyle(
                        fontSize: ScribeType.caption,
                        color: ScribePalette.ink,
                      ),
                    ),
                  ),
                  Expanded(
                    flex: 2,
                    child: LinearProgressIndicator(
                      value: (ch.completionPct / 100.0).clamp(0.0, 1.0),
                    ),
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Text(
                    '${ch.completionPct.toStringAsFixed(0)}% · 风险 ${ch.remainingFlags}',
                    style: const TextStyle(
                      fontSize: ScribeType.caption,
                      color: ScribePalette.mutedInk,
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildTriageSummary(BatchTriageReportModel triage) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.canvas,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x15,
            children: <Widget>[
              _metricPill('严重 ${triage.criticalCount}', ScribePalette.amber),
              _metricPill('高优 ${triage.highCount}', ScribePalette.info),
              _metricPill('中优 ${triage.mediumCount}', ScribePalette.forest),
              _metricPill('低优 ${triage.lowCount}', ScribePalette.mutedInk),
              _metricPill(
                '预计总时长 ${triage.totalEstimatedMinutes.toStringAsFixed(1)} 分钟',
                ScribePalette.ink,
              ),
            ],
          ),
          if (triage.sprints.isNotEmpty) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x2),
            Text(
              '冲刺批次计划（共 ${triage.sprints.length} 批）：'
              '${triage.sprints.take(4).map((s) => 'S${s.sprintIndex}: P${s.pageStart}-P${s.pageEnd}(${s.itemCount}项/${s.estimatedMinutes.toStringAsFixed(1)}m)').join(' · ')}',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.mutedInk,
              ),
            ),
          ],
          const SizedBox(height: ScribeSpacing.x2),
          for (final item in triage.items.take(8))
            Container(
              margin: const EdgeInsets.only(bottom: ScribeSpacing.x15),
              padding: const EdgeInsets.all(ScribeSpacing.x2),
              decoration: BoxDecoration(
                color: ScribePalette.paper,
                borderRadius: BorderRadius.circular(ScribeRadii.control),
                border: Border.all(color: ScribePalette.border),
              ),
              child: Row(
                children: <Widget>[
                  _metricPill(
                    item.priorityTier.toUpperCase(),
                    _tierColor(item.priorityTier),
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          'P${item.pageIndex} · ${item.chapterTitle} · ${item.reasons.join(" / ")}',
                          style: const TextStyle(
                            fontSize: ScribeType.caption,
                            fontWeight: FontWeight.w600,
                            color: ScribePalette.ink,
                          ),
                        ),
                        Text(
                          item.textExcerpt,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: ScribeType.caption,
                            color: ScribePalette.mutedInk,
                          ),
                        ),
                      ],
                    ),
                  ),
                  if (widget.onJumpToPage != null)
                    TextButton(
                      onPressed: () => widget.onJumpToPage!(item.pageIndex),
                      child: const Text('跳页'),
                    ),
                ],
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildFindReplaceSection() {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceMuted,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Text(
            '全书/页段安全批量查找替换（支持 Dry-Run 差异预演与撤销快照）',
            style: TextStyle(
              fontSize: ScribeType.body,
              fontWeight: FontWeight.w700,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          Row(
            children: <Widget>[
              Expanded(
                flex: 2,
                child: TextField(
                  controller: _patternCtrl,
                  decoration: const InputDecoration(
                    labelText: '查找内容 / 正则',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                flex: 2,
                child: TextField(
                  controller: _replaceCtrl,
                  decoration: const InputDecoration(
                    labelText: '替换为',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: TextField(
                  controller: _pageStartCtrl,
                  decoration: const InputDecoration(
                    labelText: '起始页',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: TextField(
                  controller: _pageEndCtrl,
                  decoration: const InputDecoration(
                    labelText: '结束页',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x2),
          Wrap(
            spacing: ScribeSpacing.x2,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: <Widget>[
              FilterChip(
                label: const Text('正则表达式'),
                selected: _useRegex,
                onSelected: (v) => setState(() => _useRegex = v),
              ),
              FilterChip(
                label: const Text('忽略大小写'),
                selected: _caseInsensitive,
                onSelected: (v) => setState(() => _caseInsensitive = v),
              ),
              OutlinedButton.icon(
                onPressed: _busy ? null : () => _runFindReplace(apply: false),
                icon: const Icon(Icons.preview),
                label: const Text('预演差异 (Dry-Run)'),
              ),
              FilledButton.icon(
                onPressed: _busy ? null : () => _runFindReplace(apply: true),
                icon: const Icon(Icons.find_replace),
                label: const Text('执行批替换'),
              ),
            ],
          ),
          if (_findReplace != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x2),
            Text(
              '操作 ${_findReplace!.operationId} · '
              '${_findReplace!.dryRun ? "预演" : "已执行"} · '
              '命中 ${_findReplace!.totalReplacements} 处 / ${_findReplace!.modifiedBlockCount} 块',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                fontWeight: FontWeight.w600,
                color: ScribePalette.forest,
              ),
            ),
            for (final diff in _findReplace!.diffs.take(5))
              Padding(
                padding: const EdgeInsets.only(top: ScribeSpacing.x1),
                child: Text(
                  'P${diff.pageIndex} [${diff.blockId}]: ${diff.beforeText}  ->  ${diff.afterText}',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
          ],
        ],
      ),
    );
  }

  Widget _metricPill(String label, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x2,
        vertical: ScribeSpacing.x1,
      ),
      decoration: BoxDecoration(
        color: ScribePalette.mist,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
      ),
      child: Text(
        label,
        style: TextStyle(
          fontSize: ScribeType.caption,
          fontWeight: FontWeight.w700,
          color: color,
        ),
      ),
    );
  }
}

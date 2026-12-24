import 'package:flutter/material.dart';

import '../../models/commercial_maturity_models.dart';
import '../../services/pro_analysis_service.dart';
import '../../theme/scribe_theme.dart';

/// Adaptive multi-page scan calibration workbench wired to `scan-calibrate`.
class ScanCalibrationPanel extends StatefulWidget {
  const ScanCalibrationPanel({
    super.key,
    required this.service,
    this.initialTargetPath = '',
    this.dbPath,
    this.projectId = 1,
    this.initialReport,
    this.onCalibrationSaved,
  });

  final ProAnalysisService? service;
  final String initialTargetPath;
  final String? dbPath;
  final int projectId;
  final ScanCalibrationReport? initialReport;
  final ValueChanged<ScanCalibrationReport>? onCalibrationSaved;

  @override
  State<ScanCalibrationPanel> createState() => _ScanCalibrationPanelState();
}

class _ScanCalibrationPanelState extends State<ScanCalibrationPanel> {
  late final TextEditingController _targetController;
  late final TextEditingController _profileNameController;
  int _maxSamples = 5;
  bool _running = false;
  String? _error;
  ScanCalibrationReport? _report;

  @override
  void initState() {
    super.initState();
    _targetController = TextEditingController(text: widget.initialTargetPath);
    _profileNameController = TextEditingController();
    _report = widget.initialReport;
  }

  @override
  void dispose() {
    _targetController.dispose();
    _profileNameController.dispose();
    super.dispose();
  }

  Future<void> _runCalibration() async {
    final target = _targetController.text.trim();
    if (target.isEmpty) {
      setState(() => _error = '请输入扫描图片、目录或 PDF 路径后再执行校准。');
      return;
    }
    final svc = widget.service;
    if (svc == null) {
      setState(() => _error = '当前未配置 Python 商业分析服务，无法执行实时校准。');
      return;
    }
    setState(() {
      _running = true;
      _error = null;
    });
    try {
      final result = await svc.runScanCalibration(
        targetPath: target,
        maxSamples: _maxSamples,
        dbPath: widget.dbPath,
        projectId: widget.projectId,
        profileName: _profileNameController.text.trim().isEmpty
            ? null
            : _profileNameController.text.trim(),
      );
      if (!mounted) return;
      setState(() {
        _report = result;
        _running = false;
      });
      widget.onCalibrationSaved?.call(result);
    } on ProAnalysisException catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = exc.message;
        _running = false;
      });
    } catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = '校准执行异常：$exc';
        _running = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      children: <Widget>[
        _buildControlCard(),
        if (_error != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          _buildErrorBanner(_error!),
        ],
        if (_report != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          _buildWinnerBanner(_report!),
          const SizedBox(height: ScribeSpacing.x4),
          _buildCandidateTable(_report!),
        ] else ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          _buildEmptyState(),
        ],
      ],
    );
  }

  Widget _buildControlCard() {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Text(
            '多页旧书扫描自适应校准',
            style: TextStyle(
              fontSize: ScribeType.sectionTitle,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x15),
          const Text(
            '从整书均匀抽样代表页面，实测各修复预设的对比度、光照均匀度、透墨风险与笔画保留率，自动选出最优参数并持久化到项目 SQLite。',
            style: TextStyle(
              fontSize: ScribeType.caption,
              color: ScribePalette.mutedInk,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Row(
            children: <Widget>[
              Expanded(
                flex: 3,
                child: TextField(
                  controller: _targetController,
                  decoration: const InputDecoration(
                    labelText: '扫描源路径（图片 / 目录 / PDF）',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: ScribeSpacing.x3),
              Expanded(
                flex: 2,
                child: TextField(
                  controller: _profileNameController,
                  decoration: const InputDecoration(
                    labelText: '校准方案名称（可选）',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Row(
            children: <Widget>[
              const Text(
                '抽样页数：',
                style: TextStyle(
                  fontSize: ScribeType.label,
                  color: ScribePalette.ink,
                ),
              ),
              const SizedBox(width: ScribeSpacing.x2),
              DropdownButton<int>(
                value: _maxSamples,
                items: const <int>[3, 5, 7, 10]
                    .map(
                      (n) =>
                          DropdownMenuItem<int>(value: n, child: Text('$n 页')),
                    )
                    .toList(growable: false),
                onChanged: _running
                    ? null
                    : (v) {
                        if (v != null) setState(() => _maxSamples = v);
                      },
              ),
              const Spacer(),
              FilledButton.icon(
                onPressed: _running ? null : _runCalibration,
                icon: _running
                    ? const SizedBox(
                        width: ScribeSpacing.x4,
                        height: ScribeSpacing.x4,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.tune),
                label: Text(_running ? '正在校准…' : '运行自适应校准'),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildErrorBanner(String message) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.amberSurface,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(color: ScribePalette.amber),
      ),
      child: Row(
        children: <Widget>[
          const Icon(Icons.warning_amber_rounded, color: ScribePalette.amber),
          const SizedBox(width: ScribeSpacing.x2),
          Expanded(
            child: Text(
              message,
              style: const TextStyle(
                fontSize: ScribeType.label,
                color: ScribePalette.ink,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildWinnerBanner(ScanCalibrationReport report) {
    final deltaPrefix = report.readinessDelta >= 0 ? '+' : '';
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.successSurface,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.success),
      ),
      child: Wrap(
        spacing: ScribeSpacing.x5,
        runSpacing: ScribeSpacing.x2,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: <Widget>[
          const Icon(Icons.verified_rounded, color: ScribePalette.success),
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                '推荐预设：${report.winningPresetId}',
                style: const TextStyle(
                  fontSize: ScribeType.subhead,
                  fontWeight: FontWeight.w600,
                  color: ScribePalette.ink,
                ),
              ),
              Text(
                '抽样页码：${report.samplePages.join(", ")}'
                '${report.persistedProfileId != null ? " · 已保存方案 #${report.persistedProfileId}" : ""}',
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.mutedInk,
                ),
              ),
            ],
          ),
          _MetricPill(
            label: '校准前就绪度',
            value: report.readinessBefore.toStringAsFixed(1),
          ),
          _MetricPill(
            label: '校准后就绪度',
            value: report.readinessAfter.toStringAsFixed(1),
          ),
          _MetricPill(
            label: '净提升',
            value: '$deltaPrefix${report.readinessDelta.toStringAsFixed(1)}',
          ),
        ],
      ),
    );
  }

  Widget _buildCandidateTable(ScanCalibrationReport report) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Text(
            '候选修复预设实测对比',
            style: TextStyle(
              fontSize: ScribeType.subhead,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x3),
          for (final item in report.candidates)
            Padding(
              padding: const EdgeInsets.only(bottom: ScribeSpacing.x2),
              child: _CandidateRow(
                item: item,
                isWinner: item.presetId == report.winningPresetId,
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildEmptyState() {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x6),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceMuted,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: const Center(
        child: Text(
          '尚未运行扫描校准。输入扫描目录或 PDF 路径并点击“运行自适应校准”以生成实测指标。',
          style: TextStyle(
            fontSize: ScribeType.body,
            color: ScribePalette.mutedInk,
          ),
        ),
      ),
    );
  }
}

class _MetricPill extends StatelessWidget {
  const _MetricPill({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x3,
        vertical: ScribeSpacing.x15,
      ),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            label,
            style: const TextStyle(
              fontSize: ScribeType.micro,
              color: ScribePalette.mutedInk,
            ),
          ),
          Text(
            value,
            style: const TextStyle(
              fontSize: ScribeType.subhead,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
        ],
      ),
    );
  }
}

class _CandidateRow extends StatelessWidget {
  const _CandidateRow({required this.item, required this.isWinner});

  final PresetEvaluationItem item;
  final bool isWinner;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: isWinner ? ScribePalette.mist : ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(
          color: isWinner ? ScribePalette.forest : ScribePalette.border,
        ),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            flex: 2,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  item.presetId,
                  style: const TextStyle(
                    fontSize: ScribeType.body,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
                Text(
                  '综合评分 ${item.compositeRankScore.toStringAsFixed(1)} · 去噪点 ${item.specksRemovedTotal}',
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.mutedInk,
                  ),
                ),
              ],
            ),
          ),
          Expanded(
            child: Text(
              '就绪度 ${item.readinessBefore.toStringAsFixed(1)} → ${item.readinessAfter.toStringAsFixed(1)}',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.ink,
              ),
            ),
          ),
          Expanded(
            child: Text(
              '笔画保留 ${(item.strokePreservationRatio * 100).toStringAsFixed(0)}%',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.ink,
              ),
            ),
          ),
          Expanded(
            child: Text(
              '透墨 ${item.bleedRiskBefore.toStringAsFixed(2)} → ${item.bleedRiskAfter.toStringAsFixed(2)}',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.mutedInk,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

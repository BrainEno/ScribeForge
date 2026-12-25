import 'package:flutter/material.dart';

import '../../models/commercial_maturity_models.dart';
import '../../services/pro_analysis_service.dart';
import '../../theme/scribe_theme.dart';

/// Unified live commercial maturity dashboard wired to `commercial-dashboard`.
class CommercialMaturityDashboardPanel extends StatefulWidget {
  const CommercialMaturityDashboardPanel({
    super.key,
    required this.service,
    this.dbPath,
    this.projectId = 1,
    this.blocksJsonPath,
    this.initialSnapshot,
    this.onNavigateTab,
  });

  final ProAnalysisService? service;
  final String? dbPath;
  final int projectId;
  final String? blocksJsonPath;
  final CommercialDashboardSnapshot? initialSnapshot;
  final ValueChanged<int>? onNavigateTab;

  @override
  State<CommercialMaturityDashboardPanel> createState() =>
      _CommercialMaturityDashboardPanelState();
}

class _CommercialMaturityDashboardPanelState
    extends State<CommercialMaturityDashboardPanel> {
  CommercialDashboardSnapshot? _snapshot;
  bool _loading = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _snapshot = widget.initialSnapshot;
  }

  Future<void> _refresh() async {
    final svc = widget.service;
    if (svc == null) {
      setState(() => _error = '当前未配置 Python 商业分析服务。');
      return;
    }
    if (widget.dbPath == null || widget.dbPath!.isEmpty) {
      setState(() => _error = '请先打开包含 SQLite 数据库的项目以加载实时成熟度指标。');
      return;
    }
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final snap = await svc.loadCommercialDashboard(
        dbPath: widget.dbPath!,
        projectId: widget.projectId,
        blocksJsonPath: widget.blocksJsonPath,
      );
      if (!mounted) return;
      setState(() {
        _snapshot = snap;
        _loading = false;
      });
    } on ProAnalysisException catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = exc.message;
        _loading = false;
      });
    } catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = '加载商业化成熟度看板失败：$exc';
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final snap = _snapshot;
    return ListView(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      children: <Widget>[
        _buildHeader(snap),
        if (_error != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          Container(
            padding: const EdgeInsets.all(ScribeSpacing.x3),
            decoration: BoxDecoration(
              color: ScribePalette.amberSurface,
              borderRadius: BorderRadius.circular(ScribeRadii.control),
              border: Border.all(color: ScribePalette.amber),
            ),
            child: Text(
              _error!,
              style: const TextStyle(
                fontSize: ScribeType.label,
                color: ScribePalette.ink,
              ),
            ),
          ),
        ],
        if (snap != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          _buildPillarGrid(snap),
          const SizedBox(height: ScribeSpacing.x4),
          _buildOperationalStats(snap),
          const SizedBox(height: ScribeSpacing.x4),
          _buildRecentReleasesCard(snap),
        ] else ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          Container(
            padding: const EdgeInsets.all(ScribeSpacing.x6),
            decoration: BoxDecoration(
              color: ScribePalette.surfaceMuted,
              borderRadius: BorderRadius.circular(ScribeRadii.card),
              border: Border.all(color: ScribePalette.border),
            ),
            child: const Center(
              child: Text(
                '点击“刷新成熟度看板”以实时聚合扫描校准、跨页连续性、SQLite 术语一致性与多格式发行包状态。',
                style: TextStyle(
                  fontSize: ScribeType.body,
                  color: ScribePalette.mutedInk,
                ),
              ),
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildHeader(CommercialDashboardSnapshot? snap) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                const Text(
                  '商业数字化成熟度总览',
                  style: TextStyle(
                    fontSize: ScribeType.sectionTitle,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
                const SizedBox(height: ScribeSpacing.x1),
                Text(
                  snap == null
                      ? '基于 SQLite 持久化记录与全书实时分析计算的商业交付就绪度。'
                      : '综合成熟度 ${snap.overallMaturityScore.toStringAsFixed(1)} / 100 · 已分析 ${snap.blocksAnalyzed} 个文本块',
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.mutedInk,
                  ),
                ),
              ],
            ),
          ),
          FilledButton.icon(
            onPressed: _loading ? null : _refresh,
            icon: _loading
                ? const SizedBox(
                    width: ScribeSpacing.x4,
                    height: ScribeSpacing.x4,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.dashboard_customize_outlined),
            label: Text(_loading ? '刷新中…' : '刷新成熟度看板'),
          ),
        ],
      ),
    );
  }

  Widget _buildPillarGrid(CommercialDashboardSnapshot snap) {
    final labels = <String, (String, int)>{
      'scan_calibration': ('扫描自适应校准', 4),
      'structural_continuity': ('跨页结构连续性', 5),
      'terminology_consistency': ('全书术语一致性', 6),
      'release_readiness': ('多格式商业发行', 7),
    };
    return Wrap(
      spacing: ScribeSpacing.x3,
      runSpacing: ScribeSpacing.x3,
      children: labels.entries
          .map((entry) {
            final score = snap.pillarScores[entry.key] ?? 0.0;
            final isStrong = score >= 85.0;
            return InkWell(
              onTap: widget.onNavigateTab == null
                  ? null
                  : () => widget.onNavigateTab!(entry.value.$2),
              borderRadius: BorderRadius.circular(ScribeRadii.card),
              child: Container(
                width: 220,
                padding: const EdgeInsets.all(ScribeSpacing.x35),
                decoration: BoxDecoration(
                  color: isStrong
                      ? ScribePalette.successSurface
                      : ScribePalette.surfaceRaised,
                  borderRadius: BorderRadius.circular(ScribeRadii.card),
                  border: Border.all(
                    color: isStrong
                        ? ScribePalette.success
                        : ScribePalette.border,
                  ),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      entry.value.$1,
                      style: const TextStyle(
                        fontSize: ScribeType.caption,
                        color: ScribePalette.mutedInk,
                      ),
                    ),
                    const SizedBox(height: ScribeSpacing.x15),
                    Text(
                      '${score.toStringAsFixed(1)}%',
                      style: const TextStyle(
                        fontSize: ScribeType.title,
                        fontWeight: FontWeight.w700,
                        color: ScribePalette.ink,
                      ),
                    ),
                    const SizedBox(height: ScribeSpacing.x2),
                    LinearProgressIndicator(
                      value: (score / 100.0).clamp(0.0, 1.0),
                      backgroundColor: ScribePalette.surfaceMuted,
                      color: isStrong
                          ? ScribePalette.success
                          : ScribePalette.forest,
                    ),
                  ],
                ),
              ),
            );
          })
          .toList(growable: false),
    );
  }

  Widget _buildOperationalStats(CommercialDashboardSnapshot snap) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Wrap(
        spacing: ScribeSpacing.x5,
        runSpacing: ScribeSpacing.x2,
        children: <Widget>[
          _KvItem(
            label: '当前生效校准方案',
            value: snap.activeCalibrationPreset ?? '未校准',
          ),
          _KvItem(label: '术语规则数', value: '${snap.glossaryTermCount}'),
          _KvItem(label: '待处理术语冲突', value: '${snap.pendingGlossaryCount}'),
          _KvItem(label: '已批量规范术语', value: '${snap.appliedGlossaryCount}'),
          _KvItem(
            label: '连续性健康分',
            value: snap.continuityScore.toStringAsFixed(1),
          ),
          _KvItem(label: '已验证发行包', value: '${snap.releaseBundleCount}'),
        ],
      ),
    );
  }

  Widget _buildRecentReleasesCard(CommercialDashboardSnapshot snap) {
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
          Text(
            '最近已校验发行包 (${snap.recentReleases.length})',
            style: const TextStyle(
              fontSize: ScribeType.subhead,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          if (snap.recentReleases.isEmpty)
            const Text(
              '尚无发行包导出记录。切换到“8. 多格式发行包”标签页即可一键生成。',
              style: TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.mutedInk,
              ),
            )
          else
            for (final rel in snap.recentReleases)
              ListTile(
                contentPadding: EdgeInsets.zero,
                leading: Icon(
                  rel.preflightPassed
                      ? Icons.verified_rounded
                      : Icons.warning_amber_rounded,
                  color: rel.preflightPassed
                      ? ScribePalette.success
                      : ScribePalette.amber,
                ),
                title: Text(
                  '${rel.bookTitle} · ${rel.formats.join(", ")}',
                  style: const TextStyle(
                    fontSize: ScribeType.body,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
                subtitle: Text(
                  '主题 ${rel.themeId} · ONIX ${rel.onixIncluded ? "已验证" : "无"} · ${rel.totalBytes} bytes',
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

class _KvItem extends StatelessWidget {
  const _KvItem({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Column(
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
    );
  }
}

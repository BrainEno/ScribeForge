import 'package:flutter/material.dart';

import '../../models/editorial_qa_models.dart';
import '../../theme/scribe_theme.dart';

/// Commercial Studio panel for large-volume scan batch triage, revision diff
/// audit, 4-role QA sign-off, and verifiable release bundle inspection.
class BatchTriageAndQaPanel extends StatefulWidget {
  const BatchTriageAndQaPanel({
    super.key,
    this.triageSummary,
    this.qaOverview,
    this.artifacts,
  });

  final ScanBatchTriageSummary? triageSummary;
  final EditorialQaOverview? qaOverview;
  final List<ReleaseBundleArtifactItem>? artifacts;

  @override
  State<BatchTriageAndQaPanel> createState() => _BatchTriageAndQaPanelState();
}

class _BatchTriageAndQaPanelState extends State<BatchTriageAndQaPanel> {
  int _activeSection = 0;
  String _selectedLaneFilter = 'all';
  late List<RoleSignoffItem> _signoffs;

  ScanBatchTriageSummary get _triage =>
      widget.triageSummary ?? ScanBatchTriageSummary.sample();

  EditorialQaOverview get _qa =>
      widget.qaOverview ?? EditorialQaOverview.sample();

  List<ReleaseBundleArtifactItem> get _artifacts =>
      widget.artifacts ?? ReleaseBundleArtifactItem.sampleArtifacts();

  @override
  void initState() {
    super.initState();
    _signoffs = List<RoleSignoffItem>.from(_qa.roleSignoffs);
  }

  bool get _allSigned =>
      _signoffs.isNotEmpty && _signoffs.every((item) => item.signedOff);

  String get _currentGateStatus =>
      _allSigned && _qa.preflightScore >= 80.0 ? 'APPROVED' : 'PENDING_SIGNOFF';

  void _toggleRoleSignoff(int index) {
    setState(() {
      final current = _signoffs[index];
      _signoffs[index] = current.copyWith(signedOff: !current.signedOff);
    });
  }

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      padding: const EdgeInsets.all(ScribeSpacing.x5),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _buildHeader(),
          const SizedBox(height: ScribeSpacing.x4),
          _buildSectionSwitcher(),
          const SizedBox(height: ScribeSpacing.x5),
          if (_activeSection == 0) _buildTriageView(),
          if (_activeSection == 1) _buildQaSignoffView(),
          if (_activeSection == 2) _buildReleaseBundleView(),
        ],
      ),
    );
  }

  Widget _buildHeader() {
    final approved = _currentGateStatus == 'APPROVED';
    return Row(
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                '批量分诊、编校审计与商业签发',
                style: TextStyle(
                  fontSize: ScribeType.title,
                  fontWeight: FontWeight.w600,
                  color: ScribePalette.ink,
                ),
              ),
              const SizedBox(height: ScribeSpacing.x1),
              Text(
                '${_qa.bookTitle} · ${_triage.totalPages} 页 · 预检 ${_qa.preflightScore.toStringAsFixed(1)} 分',
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.mutedInk,
                ),
              ),
            ],
          ),
        ),
        Container(
          padding: const EdgeInsets.symmetric(
            horizontal: ScribeSpacing.x3,
            vertical: ScribeSpacing.x15,
          ),
          decoration: BoxDecoration(
            color: approved
                ? ScribePalette.successSurface
                : ScribePalette.amberSurface,
            borderRadius: BorderRadius.circular(ScribeRadii.panel),
            border: Border.all(
              color: approved ? ScribePalette.success : ScribePalette.amber,
            ),
          ),
          child: Text(
            approved ? '签发状态: APPROVED' : '签发状态: 待会签',
            style: TextStyle(
              fontSize: ScribeType.label,
              fontWeight: FontWeight.w600,
              color: approved ? ScribePalette.success : ScribePalette.amber,
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildSectionSwitcher() {
    const labels = ['大部头扫描分诊', '编校差异与会签', '商业发行包与 ONIX'];
    return Wrap(
      spacing: ScribeSpacing.x2,
      runSpacing: ScribeSpacing.x2,
      children: List.generate(labels.length, (idx) {
        final selected = _activeSection == idx;
        return ChoiceChip(
          label: Text(
            labels[idx],
            style: const TextStyle(fontSize: ScribeType.label),
          ),
          selected: selected,
          onSelected: (_) => setState(() => _activeSection = idx),
        );
      }),
    );
  }

  Widget _buildTriageView() {
    final visibleLanes = _selectedLaneFilter == 'all'
        ? _triage.lanes
        : _triage.lanes
              .where((lane) => lane.laneId == _selectedLaneFilter)
              .toList();

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(
          spacing: ScribeSpacing.x3,
          runSpacing: ScribeSpacing.x3,
          children: [
            _MetricCard(
              title: '总扫描页数',
              value: '${_triage.totalPages} 页',
              subtitle: '建议并发 ${_triage.recommendedWorkers} Workers',
            ),
            _MetricCard(
              title: '预计墙钟耗时',
              value: '${_triage.estimatedWallSeconds.toStringAsFixed(0)} 秒',
              subtitle:
                  '总计算 ${_triage.estimatedTotalSeconds.toStringAsFixed(0)} 秒',
            ),
            _MetricCard(
              title: '序列/扫描异常',
              value: '${_triage.anomalies.length} 项',
              subtitle: '阻断级 ${_triage.criticalAnomalyCount} 项',
            ),
          ],
        ),
        const SizedBox(height: ScribeSpacing.x5),
        Wrap(
          spacing: ScribeSpacing.x2,
          runSpacing: ScribeSpacing.x2,
          children: [
            FilterChip(
              label: const Text('全部车道'),
              selected: _selectedLaneFilter == 'all',
              onSelected: (_) => setState(() => _selectedLaneFilter = 'all'),
            ),
            ..._triage.lanes.map(
              (lane) => FilterChip(
                label: Text('${lane.label} (${lane.pageCount})'),
                selected: _selectedLaneFilter == lane.laneId,
                onSelected: (_) =>
                    setState(() => _selectedLaneFilter = lane.laneId),
              ),
            ),
          ],
        ),
        const SizedBox(height: ScribeSpacing.x4),
        ...visibleLanes.map(
          (lane) => Container(
            width: double.infinity,
            margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
            padding: const EdgeInsets.all(ScribeSpacing.x4),
            decoration: BoxDecoration(
              color: ScribePalette.paper,
              borderRadius: BorderRadius.circular(ScribeRadii.card),
              border: Border.all(color: ScribePalette.border),
            ),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        lane.label,
                        style: const TextStyle(
                          fontSize: ScribeType.subhead,
                          fontWeight: FontWeight.w600,
                          color: ScribePalette.ink,
                        ),
                      ),
                      const SizedBox(height: ScribeSpacing.x1),
                      Text(
                        lane.description,
                        style: const TextStyle(
                          fontSize: ScribeType.caption,
                          color: ScribePalette.mutedInk,
                        ),
                      ),
                    ],
                  ),
                ),
                Text(
                  '${lane.pageCount} 页 · ${lane.estimatedSeconds.toStringAsFixed(1)}s',
                  style: const TextStyle(
                    fontSize: ScribeType.label,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: ScribeSpacing.x4),
        const Text(
          '页码序列与扫描仪漂移告警',
          style: TextStyle(
            fontSize: ScribeType.subhead,
            fontWeight: FontWeight.w600,
            color: ScribePalette.ink,
          ),
        ),
        const SizedBox(height: ScribeSpacing.x2),
        if (_triage.anomalies.isEmpty)
          const Text(
            '未检测到漏页、重页或 DPI 漂移异常。',
            style: TextStyle(
              fontSize: ScribeType.body,
              color: ScribePalette.success,
            ),
          )
        else
          ..._triage.anomalies.map(
            (anom) => Container(
              width: double.infinity,
              margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
              padding: const EdgeInsets.all(ScribeSpacing.x3),
              decoration: BoxDecoration(
                color: anom.isCritical
                    ? ScribePalette.amberSurface
                    : ScribePalette.infoSurface,
                borderRadius: BorderRadius.circular(ScribeRadii.control),
              ),
              child: Text(
                '扫描页 #${anom.scanIndex} · ${anom.message}',
                style: TextStyle(
                  fontSize: ScribeType.caption,
                  color: anom.isCritical
                      ? ScribePalette.amber
                      : ScribePalette.info,
                ),
              ),
            ),
          ),
      ],
    );
  }

  Widget _buildQaSignoffView() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(
          spacing: ScribeSpacing.x3,
          runSpacing: ScribeSpacing.x3,
          children: [
            _MetricCard(
              title: '整书字符修订率',
              value: '${(_qa.overallEditRate * 100).toStringAsFixed(2)}%',
              subtitle: '词典自动修正 ${_qa.lexiconAutoApplied} 处',
            ),
            _MetricCard(
              title: '引文关联率',
              value: '${(_qa.citationLinkRate * 100).toStringAsFixed(1)}%',
              subtitle:
                  '多引擎仲裁自动通过 ${(_qa.fusionAutomationRate * 100).toStringAsFixed(1)}%',
            ),
            _MetricCard(
              title: '定稿 SHA-256',
              value: _qa.manuscriptSha256.substring(0, 12),
              subtitle: '防篡改文稿指纹',
            ),
          ],
        ),
        const SizedBox(height: ScribeSpacing.x5),
        const Text(
          '四角色商业出版会签',
          style: TextStyle(
            fontSize: ScribeType.subhead,
            fontWeight: FontWeight.w600,
            color: ScribePalette.ink,
          ),
        ),
        const SizedBox(height: ScribeSpacing.x2),
        ...List.generate(_signoffs.length, (idx) {
          final item = _signoffs[idx];
          return Padding(
            padding: const EdgeInsets.only(bottom: ScribeSpacing.x2),
            child: Material(
              color: ScribePalette.paper,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(ScribeRadii.card),
                side: const BorderSide(color: ScribePalette.border),
              ),
              child: CheckboxListTile(
                value: item.signedOff,
                onChanged: (_) => _toggleRoleSignoff(idx),
                title: Text(
                  '${item.roleLabel} · ${item.reviewerName}',
                  style: const TextStyle(
                    fontSize: ScribeType.label,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
                subtitle: Text(
                  item.notes,
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.mutedInk,
                  ),
                ),
              ),
            ),
          );
        }),
        const SizedBox(height: ScribeSpacing.x4),
        const Text(
          '高修订热点页',
          style: TextStyle(
            fontSize: ScribeType.subhead,
            fontWeight: FontWeight.w600,
            color: ScribePalette.ink,
          ),
        ),
        const SizedBox(height: ScribeSpacing.x2),
        ..._qa.hotspots.map(
          (spot) => Container(
            width: double.infinity,
            margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
            padding: const EdgeInsets.all(ScribeSpacing.x3),
            decoration: BoxDecoration(
              color: ScribePalette.paper,
              borderRadius: BorderRadius.circular(ScribeRadii.control),
              border: Border.all(color: ScribePalette.border),
            ),
            child: Text(
              'P.${spot.pageNumber} · 修订率 ${(spot.editRate * 100).toStringAsFixed(1)}% · ${spot.changedLines} 行变动 · ${spot.summary}',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.ink,
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildReleaseBundleView() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          '多格式商业交付包与校验和清单',
          style: TextStyle(
            fontSize: ScribeType.subhead,
            fontWeight: FontWeight.w600,
            color: ScribePalette.ink,
          ),
        ),
        const SizedBox(height: ScribeSpacing.x2),
        ..._artifacts.map(
          (art) => Container(
            width: double.infinity,
            margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
            padding: const EdgeInsets.all(ScribeSpacing.x4),
            decoration: BoxDecoration(
              color: ScribePalette.paper,
              borderRadius: BorderRadius.circular(ScribeRadii.card),
              border: Border.all(color: ScribePalette.border),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        '${art.format} · ${art.filename}',
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: ScribeType.subhead,
                          fontWeight: FontWeight.w600,
                          color: ScribePalette.ink,
                        ),
                      ),
                    ),
                    const SizedBox(width: ScribeSpacing.x2),
                    Text(
                      'SHA-256: ${art.sha256Prefix}',
                      style: const TextStyle(
                        fontSize: ScribeType.micro,
                        color: ScribePalette.mutedInk,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: ScribeSpacing.x1),
                Text(
                  '体积 ${(art.byteSize / 1024).toStringAsFixed(1)} KB · 目标渠道: ${art.targetStores.join(' / ')}',
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.mutedInk,
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class _MetricCard extends StatelessWidget {
  const _MetricCard({
    required this.title,
    required this.value,
    required this.subtitle,
  });

  final String title;
  final String value;
  final String subtitle;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 220,
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            title,
            style: const TextStyle(
              fontSize: ScribeType.caption,
              color: ScribePalette.mutedInk,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x1),
          Text(
            value,
            style: const TextStyle(
              fontSize: ScribeType.headline,
              fontWeight: FontWeight.w700,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x1),
          Text(
            subtitle,
            style: const TextStyle(
              fontSize: ScribeType.caption,
              color: ScribePalette.mutedInk,
            ),
          ),
        ],
      ),
    );
  }
}

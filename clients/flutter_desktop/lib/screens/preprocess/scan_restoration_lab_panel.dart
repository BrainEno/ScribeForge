import 'package:flutter/material.dart';

import '../../models/scan_restoration_lab.dart';
import '../../theme/scribe_theme.dart';

/// Commercial Scan Restoration Lab panel: lets users pick book-era presets,
/// fine-tune spread split / dewarp / Sauvola / stamp suppression, and inspect
/// per-page scan audit scores.
class ScanRestorationLabPanel extends StatefulWidget {
  const ScanRestorationLabPanel({
    super.key,
    this.auditSummary,
    this.onApplyProfile,
  });

  final ScanAuditSummary? auditSummary;
  final ValueChanged<RestorationProfile>? onApplyProfile;

  @override
  State<ScanRestorationLabPanel> createState() =>
      _ScanRestorationLabPanelState();
}

class _ScanRestorationLabPanelState extends State<ScanRestorationLabPanel> {
  RestorationProfile _active = RestorationProfile.builtInPresets[1];

  void _selectPreset(RestorationProfile preset) {
    setState(() => _active = preset);
    widget.onApplyProfile?.call(preset);
  }

  void _updateProfile(RestorationProfile updated) {
    setState(() => _active = updated);
    widget.onApplyProfile?.call(updated);
  }

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.panel),
        border: Border.all(color: ScribePalette.border),
      ),
      padding: const EdgeInsets.all(ScribeSpacing.x5),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(
                Icons.auto_fix_high_outlined,
                color: ScribePalette.forest,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              const Expanded(
                child: Text(
                  '老旧扫描件修复实验室',
                  style: TextStyle(
                    fontSize: ScribeType.headline,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: ScribeSpacing.x25,
                  vertical: ScribeSpacing.x1,
                ),
                decoration: BoxDecoration(
                  color: ScribePalette.mist,
                  borderRadius: BorderRadius.circular(ScribeRadii.chip),
                ),
                child: Text(
                  _active.displayNameZh,
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.forest,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x2),
          Text(
            _active.description,
            style: const TextStyle(
              fontSize: ScribeType.label,
              color: ScribePalette.mutedInk,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x4),
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x2,
            children: RestorationProfile.builtInPresets
                .map((preset) {
                  final selected = preset.profileId == _active.profileId;
                  return ChoiceChip(
                    label: Text(preset.displayNameZh),
                    selected: selected,
                    selectedColor: ScribePalette.mist,
                    labelStyle: TextStyle(
                      fontSize: ScribeType.caption,
                      color: selected
                          ? ScribePalette.forest
                          : ScribePalette.ink,
                      fontWeight: selected ? FontWeight.w600 : FontWeight.w400,
                    ),
                    onSelected: (_) => _selectPreset(preset),
                  );
                })
                .toList(growable: false),
          ),
          const SizedBox(height: ScribeSpacing.x4),
          Wrap(
            spacing: ScribeSpacing.x3,
            runSpacing: ScribeSpacing.x2,
            children: <Widget>[
              _ToggleChip(
                label: '双页自动拆页',
                value: _active.enableSpreadSplit,
                onChanged: (v) =>
                    _updateProfile(_active.copyWith(enableSpreadSplit: v)),
              ),
              _ToggleChip(
                label: '右起古籍顺序 (RTL)',
                value: _active.spreadRtl,
                onChanged: (v) =>
                    _updateProfile(_active.copyWith(spreadRtl: v)),
              ),
              _ToggleChip(
                label: '书脊弯曲展平',
                value: _active.enableDewarp,
                onChanged: (v) =>
                    _updateProfile(_active.copyWith(enableDewarp: v)),
              ),
              _ToggleChip(
                label: '黑边自动裁切',
                value: _active.enableBorderCrop,
                onChanged: (v) =>
                    _updateProfile(_active.copyWith(enableBorderCrop: v)),
              ),
              _ToggleChip(
                label: '纸张泛黄中和',
                value: _active.enableYellowingNeutralize,
                onChanged: (v) => _updateProfile(
                  _active.copyWith(enableYellowingNeutralize: v),
                ),
              ),
              _ToggleChip(
                label: '红蓝印章抑制',
                value: _active.enableStampSuppression,
                onChanged: (v) =>
                    _updateProfile(_active.copyWith(enableStampSuppression: v)),
              ),
              _ToggleChip(
                label: '背透墨迹减淡',
                value: _active.enableBleedThroughReduction,
                onChanged: (v) => _updateProfile(
                  _active.copyWith(enableBleedThroughReduction: v),
                ),
              ),
              _ToggleChip(
                label: '霉斑去噪 (标点保护)',
                value: _active.enableDespeckle,
                onChanged: (v) =>
                    _updateProfile(_active.copyWith(enableDespeckle: v)),
              ),
            ],
          ),
          if (widget.auditSummary != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x4),
            _AuditMetricsBar(summary: widget.auditSummary!),
          ],
        ],
      ),
    );
  }
}

class _ToggleChip extends StatelessWidget {
  const _ToggleChip({
    required this.label,
    required this.value,
    required this.onChanged,
  });

  final String label;
  final bool value;
  final ValueChanged<bool> onChanged;

  @override
  Widget build(BuildContext context) {
    return FilterChip(
      label: Text(label),
      selected: value,
      selectedColor: ScribePalette.successSurface,
      checkmarkColor: ScribePalette.success,
      labelStyle: TextStyle(
        fontSize: ScribeType.caption,
        color: value ? ScribePalette.ink : ScribePalette.mutedInk,
      ),
      onSelected: onChanged,
    );
  }
}

class _AuditMetricsBar extends StatelessWidget {
  const _AuditMetricsBar({required this.summary});

  final ScanAuditSummary summary;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceMuted,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceAround,
        children: <Widget>[
          _MetricCell(label: '已体检页数', value: '${summary.auditedCount}'),
          _MetricCell(
            label: '平均扫描质量',
            value: '${summary.meanQualityScore.toStringAsFixed(1)} / 100',
          ),
          _MetricCell(label: '检出双页跨页', value: '${summary.spreadCount}'),
          _MetricCell(
            label: '建议书脊展平',
            value: '${summary.dewarpRecommendedCount}',
          ),
        ],
      ),
    );
  }
}

class _MetricCell extends StatelessWidget {
  const _MetricCell({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Text(
          value,
          style: const TextStyle(
            fontSize: ScribeType.subhead,
            fontWeight: FontWeight.w600,
            color: ScribePalette.ink,
          ),
        ),
        const SizedBox(height: ScribeSpacing.x05),
        Text(
          label,
          style: const TextStyle(
            fontSize: ScribeType.micro,
            color: ScribePalette.mutedInk,
          ),
        ),
      ],
    );
  }
}

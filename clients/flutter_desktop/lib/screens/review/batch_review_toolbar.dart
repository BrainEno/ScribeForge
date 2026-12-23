import 'package:flutter/material.dart';

import '../../models/batch_review_session.dart';
import '../../services/batch_review_controller.dart';
import '../../theme/scribe_theme.dart';

/// Compact, high-density batch proofreading toolbar designed for 300–600 page books.
///
/// Surfaces:
/// - Smart triage preset chips with live counts (High Risk, Punctuation-Only, etc.).
/// - Multi-select batch actions (Accept OCR 1 / OCR 2 / VLM) with dry-run confirmation.
/// - Undo / Redo buttons with action tooltips.
/// - Quick triggers for Batch Find & Replace and the Book Page Minimap.
/// - Session velocity & ETA HUD.
class BatchReviewToolbar extends StatelessWidget {
  const BatchReviewToolbar({
    super.key,
    required this.controller,
    required this.onOpenFindReplace,
    required this.onOpenMinimap,
    this.onCommitPlan,
  });

  final BatchReviewController controller;
  final VoidCallback onOpenFindReplace;
  final VoidCallback onOpenMinimap;
  final ValueChanged<BatchMutationPlan>? onCommitPlan;

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: controller,
      builder: (BuildContext context, Widget? child) {
        final counts = controller.triagePresetCounts;
        final telemetry = controller.computeTelemetry();
        final activePreset = controller.filter.preset;
        final selectedCount = controller.selectedCount;
        final percent = (telemetry.completionRatio * 100).toStringAsFixed(0);

        return Container(
          padding: const EdgeInsets.all(ScribeSpacing.x3),
          decoration: BoxDecoration(
            color: ScribePalette.surfaceRaised,
            borderRadius: BorderRadius.circular(ScribeRadii.card),
            border: Border.all(color: ScribePalette.border),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              Wrap(
                spacing: ScribeSpacing.x2,
                runSpacing: ScribeSpacing.x15,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: <Widget>[
                  _presetChip(
                    label: '全部',
                    count: counts[BatchTriagePreset.all] ?? 0,
                    selected: activePreset == BatchTriagePreset.all,
                    onTap: () => controller.selectPreset(BatchTriagePreset.all),
                  ),
                  _presetChip(
                    label: '高风险',
                    count: counts[BatchTriagePreset.highRisk] ?? 0,
                    selected: activePreset == BatchTriagePreset.highRisk,
                    accent: ScribePalette.amber,
                    onTap: () =>
                        controller.selectPreset(BatchTriagePreset.highRisk),
                  ),
                  _presetChip(
                    label: '仅标点差异',
                    count: counts[BatchTriagePreset.punctuationOnly] ?? 0,
                    selected: activePreset == BatchTriagePreset.punctuationOnly,
                    onTap: () => controller.selectPreset(
                      BatchTriagePreset.punctuationOnly,
                    ),
                  ),
                  _presetChip(
                    label: '多行重组',
                    count: counts[BatchTriagePreset.multilineMismatch] ?? 0,
                    selected:
                        activePreset == BatchTriagePreset.multilineMismatch,
                    onTap: () => controller.selectPreset(
                      BatchTriagePreset.multilineMismatch,
                    ),
                  ),
                  _presetChip(
                    label: '低置信度',
                    count: counts[BatchTriagePreset.lowConfidence] ?? 0,
                    selected: activePreset == BatchTriagePreset.lowConfidence,
                    onTap: () => controller.selectPreset(
                      BatchTriagePreset.lowConfidence,
                    ),
                  ),
                  _presetChip(
                    label: '书签页',
                    count: counts[BatchTriagePreset.bookmarked] ?? 0,
                    selected: activePreset == BatchTriagePreset.bookmarked,
                    onTap: () =>
                        controller.selectPreset(BatchTriagePreset.bookmarked),
                  ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x25),
              Wrap(
                spacing: ScribeSpacing.x2,
                runSpacing: ScribeSpacing.x2,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: <Widget>[
                  OutlinedButton.icon(
                    onPressed: controller.visibleItems.isEmpty
                        ? null
                        : controller.selectAllVisible,
                    icon: const Icon(Icons.select_all, size: 16),
                    label: Text('全选当前 (${controller.visibleItems.length})'),
                  ),
                  if (selectedCount > 0) ...[
                    Chip(
                      label: Text('已选 $selectedCount 项'),
                      backgroundColor: ScribePalette.mist,
                      onDeleted: controller.clearSelection,
                    ),
                    FilledButton.tonal(
                      onPressed: () => _triggerBatchAction(
                        context,
                        BatchDecisionAction.acceptOcr1,
                      ),
                      child: const Text('批量采纳 OCR 1'),
                    ),
                    FilledButton.tonal(
                      onPressed: () => _triggerBatchAction(
                        context,
                        BatchDecisionAction.acceptOcr2,
                      ),
                      child: const Text('批量采纳 OCR 2'),
                    ),
                    OutlinedButton(
                      onPressed: () => _triggerBatchAction(
                        context,
                        BatchDecisionAction.acceptVlm,
                      ),
                      child: const Text('批量采纳 VLM'),
                    ),
                  ],
                  OutlinedButton.icon(
                    onPressed: onOpenFindReplace,
                    icon: const Icon(Icons.find_replace, size: 16),
                    label: const Text('批量查找替换'),
                  ),
                  OutlinedButton.icon(
                    onPressed: onOpenMinimap,
                    icon: const Icon(Icons.grid_view_rounded, size: 16),
                    label: const Text('全书页码热力图'),
                  ),
                  Tooltip(
                    message: controller.nextUndoLabel != null
                        ? '撤销：${controller.nextUndoLabel}'
                        : '暂无可撤销的批量操作',
                    child: IconButton(
                      onPressed: controller.canUndo ? controller.undo : null,
                      icon: const Icon(Icons.undo, size: 18),
                    ),
                  ),
                  Tooltip(
                    message: controller.nextRedoLabel != null
                        ? '重做：${controller.nextRedoLabel}'
                        : '暂无可重做的批量操作',
                    child: IconButton(
                      onPressed: controller.canRedo ? controller.redo : null,
                      icon: const Icon(Icons.redo, size: 18),
                    ),
                  ),
                  _buildVelocityHud(telemetry, percent),
                ],
              ),
            ],
          ),
        );
      },
    );
  }

  Widget _presetChip({
    required String label,
    required int count,
    required bool selected,
    required VoidCallback onTap,
    Color? accent,
  }) {
    final fg = selected ? ScribePalette.paper : (accent ?? ScribePalette.ink);
    final bg = selected
        ? (accent ?? ScribePalette.forest)
        : ScribePalette.paper;
    return FilterChip(
      selected: selected,
      showCheckmark: false,
      backgroundColor: bg,
      selectedColor: bg,
      side: BorderSide(
        color: selected ? Colors.transparent : ScribePalette.border,
      ),
      label: Text(
        '$label ($count)',
        style: TextStyle(
          fontSize: ScribeType.caption,
          fontWeight: FontWeight.w600,
          color: fg,
        ),
      ),
      onSelected: (_) => onTap(),
    );
  }

  Widget _buildVelocityHud(BookProgressTelemetry telemetry, String percent) {
    final etaText = telemetry.estimatedRemainingMinutes != null
        ? ' · 预计剩余 ${telemetry.estimatedRemainingMinutes!.toStringAsFixed(1)} 分钟'
        : '';
    final speedText = telemetry.itemsPerMinute != null
        ? ' · ${telemetry.itemsPerMinute!.toStringAsFixed(1)} 项/分'
        : '';
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x25,
        vertical: ScribeSpacing.x15,
      ),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceMuted,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
      ),
      child: Text(
        '进度 $percent% (${telemetry.resolvedItems}/${telemetry.totalItems})$speedText$etaText',
        style: const TextStyle(
          fontSize: ScribeType.caption,
          color: ScribePalette.mutedInk,
          fontWeight: FontWeight.w500,
        ),
      ),
    );
  }

  Future<void> _triggerBatchAction(
    BuildContext context,
    BatchDecisionAction action,
  ) async {
    final plan = controller.buildPlan(action: action);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (BuildContext ctx) {
        return AlertDialog(
          title: Text('确认批量操作：${plan.label}'),
          content: SizedBox(
            width: 480,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  '将应用 ${plan.appliedCount} 项更改，跳过 ${plan.skippedCount} 项（可随时点击撤销按钮恢复）。',
                ),
                const SizedBox(height: ScribeSpacing.x3),
                if (plan.changes.isNotEmpty)
                  ConstrainedBox(
                    constraints: const BoxConstraints(maxHeight: 220),
                    child: ListView.separated(
                      shrinkWrap: true,
                      itemCount: plan.changes.length.clamp(0, 8),
                      separatorBuilder: (_, __) => const Divider(height: 1),
                      itemBuilder: (_, int idx) {
                        final c = plan.changes[idx];
                        return ListTile(
                          dense: true,
                          contentPadding: EdgeInsets.zero,
                          title: Text(
                            '第 ${c.pageNumber} 页 · ${c.itemKey}',
                            style: const TextStyle(
                              fontSize: ScribeType.caption,
                            ),
                          ),
                          subtitle: Text(
                            c.isSkipped
                                ? '跳过：${c.skippedReason}'
                                : (c.afterText ?? ''),
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: ScribeTheme.ocrReadingStyle(
                              fontSize: ScribeType.label,
                            ),
                          ),
                        );
                      },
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
              onPressed: plan.appliedCount == 0
                  ? null
                  : () => Navigator.of(ctx).pop(true),
              child: Text('应用 ${plan.appliedCount} 项'),
            ),
          ],
        );
      },
    );
    if (confirmed == true) {
      controller.applyPlan(plan);
      onCommitPlan?.call(plan);
    }
  }
}

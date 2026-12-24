import 'package:flutter/material.dart';

import '../../models/book_preflight_model.dart';
import '../../theme/scribe_theme.dart';

/// 6-Dimension Commercial Publishing Preflight Scorecard & Release Gate Panel.
class BookPreflightPanel extends StatelessWidget {
  const BookPreflightPanel({
    super.key,
    required this.scorecard,
    this.onJumpToPage,
  });

  final BookPreflightScorecard scorecard;
  final ValueChanged<int>? onJumpToPage;

  @override
  Widget build(BuildContext context) {
    final (gateLabel, gateBg, gateFg) = switch (scorecard.gate) {
      PreflightGate.pass => (
        '可商业发行 (PASS)',
        ScribePalette.successSurface,
        ScribePalette.success,
      ),
      PreflightGate.passWithWarnings => (
        '建议复核后导出 (WARN)',
        ScribePalette.amberSurface,
        ScribePalette.amber,
      ),
      PreflightGate.block => (
        '存在阻断项 (BLOCK)',
        ScribePalette.amberSurface,
        ScribePalette.amber,
      ),
    };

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
              const Icon(Icons.verified_outlined, color: ScribePalette.forest),
              const SizedBox(width: ScribeSpacing.x2),
              const Expanded(
                child: Text(
                  '商业出版级体检评分 (Preflight)',
                  style: TextStyle(
                    fontSize: ScribeType.headline,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: ScribeSpacing.x3,
                  vertical: ScribeSpacing.x15,
                ),
                decoration: BoxDecoration(
                  color: gateBg,
                  borderRadius: BorderRadius.circular(ScribeRadii.chip),
                ),
                child: Text(
                  '$gateLabel · ${scorecard.overallScore.toStringAsFixed(1)} (${scorecard.grade})',
                  style: TextStyle(
                    fontSize: ScribeType.caption,
                    fontWeight: FontWeight.w700,
                    color: gateFg,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x4),
          ...scorecard.dimensions.map((dim) {
            final ratio = (dim.score / 100.0).clamp(0.0, 1.0);
            return Padding(
              padding: const EdgeInsets.only(bottom: ScribeSpacing.x25),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Row(
                    children: <Widget>[
                      Expanded(
                        child: Text(
                          dim.dimension,
                          style: const TextStyle(
                            fontSize: ScribeType.label,
                            fontWeight: FontWeight.w600,
                            color: ScribePalette.ink,
                          ),
                        ),
                      ),
                      Text(
                        '${dim.score.toStringAsFixed(1)} / 100',
                        style: const TextStyle(
                          fontSize: ScribeType.caption,
                          color: ScribePalette.mutedInk,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: ScribeSpacing.x1),
                  LinearProgressIndicator(
                    value: ratio,
                    backgroundColor: ScribePalette.surfaceMuted,
                    color: ratio >= 0.80
                        ? ScribePalette.forest
                        : ScribePalette.amber,
                  ),
                  const SizedBox(height: ScribeSpacing.x05),
                  Text(
                    dim.summary,
                    style: const TextStyle(
                      fontSize: ScribeType.micro,
                      color: ScribePalette.mutedInk,
                    ),
                  ),
                ],
              ),
            );
          }),
          if (scorecard.priorityPages.isNotEmpty) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x3),
            const Text(
              '高风险优先复核页 (按风险降序)',
              style: TextStyle(
                fontSize: ScribeType.label,
                fontWeight: FontWeight.w600,
                color: ScribePalette.ink,
              ),
            ),
            const SizedBox(height: ScribeSpacing.x2),
            Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x2,
              children: scorecard.priorityPages
                  .map((pp) {
                    return ActionChip(
                      label: Text(
                        '第 ${pp.pageNumber} 页 · 风险 ${pp.riskScore.toStringAsFixed(0)}',
                      ),
                      backgroundColor: ScribePalette.amberSurface,
                      labelStyle: const TextStyle(
                        fontSize: ScribeType.caption,
                        color: ScribePalette.ink,
                      ),
                      onPressed: () => onJumpToPage?.call(pp.pageNumber),
                    );
                  })
                  .toList(growable: false),
            ),
          ],
        ],
      ),
    );
  }
}

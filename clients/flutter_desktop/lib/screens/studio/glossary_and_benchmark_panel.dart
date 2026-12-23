import 'package:flutter/material.dart';

import '../../models/commercial_workspace_models.dart';
import '../../theme/scribe_theme.dart';

/// Commercial Proper-Noun Spelling Drift & OCR Accuracy Benchmark Panel.
class GlossaryAndBenchmarkPanel extends StatelessWidget {
  const GlossaryAndBenchmarkPanel({
    super.key,
    required this.driftItems,
    this.benchmark,
    this.onJumpToPage,
  });

  final List<GlossaryDriftItem> driftItems;
  final BenchmarkScorecardModel? benchmark;
  final ValueChanged<int>? onJumpToPage;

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
          const Row(
            children: <Widget>[
              Icon(Icons.analytics_outlined, color: ScribePalette.forest),
              SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Text(
                  '专名一致性审计与准确率基准',
                  style: TextStyle(
                    fontSize: ScribeType.headline,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
            ],
          ),
          if (benchmark != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x3),
            Container(
              padding: const EdgeInsets.all(ScribeSpacing.x3),
              decoration: BoxDecoration(
                color: ScribePalette.surfaceMuted,
                borderRadius: BorderRadius.circular(ScribeRadii.card),
                border: Border.all(color: ScribePalette.border),
              ),
              child: Wrap(
                spacing: ScribeSpacing.x4,
                runSpacing: ScribeSpacing.x2,
                children: <Widget>[
                  _BenchStat(
                    label: '综合准确率',
                    value:
                        '${benchmark!.compositeScore.toStringAsFixed(1)} / 100',
                  ),
                  _BenchStat(
                    label: '字错误率 (CER)',
                    value: '${(benchmark!.meanCer * 100).toStringAsFixed(2)}%',
                  ),
                  _BenchStat(
                    label: '标点 F1',
                    value:
                        '${(benchmark!.meanPunctuationF1 * 100).toStringAsFixed(1)}%',
                  ),
                  _BenchStat(
                    label: '阅读顺序一致率',
                    value:
                        '${(benchmark!.meanReadingOrderAccuracy * 100).toStringAsFixed(1)}%',
                  ),
                  _BenchStat(
                    label: '脚注链接 F1',
                    value:
                        '${(benchmark!.footnoteLinkF1 * 100).toStringAsFixed(1)}%',
                  ),
                ],
              ),
            ),
          ],
          const SizedBox(height: ScribeSpacing.x4),
          Text(
            '疑似 OCR 专名拼写漂移 (${driftItems.length})',
            style: const TextStyle(
              fontSize: ScribeType.label,
              fontWeight: FontWeight.w600,
              color: ScribePalette.mutedInk,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          if (driftItems.isEmpty)
            const Text(
              '未检测到高频专名拼写漂移。',
              style: TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.mutedInk,
              ),
            )
          else
            ...driftItems.map((item) {
              final firstPage = item.variantPages.isNotEmpty
                  ? item.variantPages.first
                  : 1;
              return InkWell(
                onTap: () => onJumpToPage?.call(firstPage),
                borderRadius: BorderRadius.circular(ScribeRadii.control),
                child: Container(
                  margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
                  padding: const EdgeInsets.all(ScribeSpacing.x3),
                  decoration: BoxDecoration(
                    color: ScribePalette.amberSurface,
                    borderRadius: BorderRadius.circular(ScribeRadii.control),
                    border: Border.all(color: ScribePalette.border),
                  ),
                  child: Row(
                    children: <Widget>[
                      Expanded(
                        child: Text(
                          '${item.variantTerm} (${item.variantCount}次)  →  ${item.canonicalTerm} (${item.canonicalCount}次)',
                          style: const TextStyle(
                            fontSize: ScribeType.body,
                            fontWeight: FontWeight.w500,
                            color: ScribePalette.ink,
                          ),
                        ),
                      ),
                      Text(
                        'p.${item.variantPages.join(", ")}',
                        style: const TextStyle(
                          fontSize: ScribeType.caption,
                          color: ScribePalette.mutedInk,
                        ),
                      ),
                    ],
                  ),
                ),
              );
            }),
        ],
      ),
    );
  }
}

class _BenchStat extends StatelessWidget {
  const _BenchStat({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          value,
          style: const TextStyle(
            fontSize: ScribeType.subhead,
            fontWeight: FontWeight.w700,
            color: ScribePalette.forest,
          ),
        ),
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

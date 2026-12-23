import 'package:flutter/material.dart';

import '../../models/book_intake_planner.dart';
import '../../models/onboarding_wizard.dart';
import '../../theme/scribe_theme.dart';

/// Interactive pre-flight planning card shown before launching OCR on a
/// scanned book (especially helpful for 300–600 page aged books).
class BookIntakePlannerCard extends StatefulWidget {
  const BookIntakePlannerCard({
    super.key,
    required this.pageCount,
    this.hardwareReport,
    this.initialCondition = BookScanCondition.agedScan,
    this.onApplyPlan,
  });

  final int pageCount;
  final RuntimeAdvisorReport? hardwareReport;
  final BookScanCondition initialCondition;
  final ValueChanged<BookIntakePlan>? onApplyPlan;

  @override
  State<BookIntakePlannerCard> createState() => _BookIntakePlannerCardState();
}

class _BookIntakePlannerCardState extends State<BookIntakePlannerCard> {
  late BookScanCondition _condition;

  @override
  void initState() {
    super.initState();
    _condition = widget.initialCondition;
  }

  @override
  Widget build(BuildContext context) {
    final plan = BookIntakePlanner.buildPlan(
      pageCount: widget.pageCount,
      scanCondition: _condition,
      hardwareReport: widget.hardwareReport,
    );

    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(Icons.analytics_outlined, color: ScribePalette.forest),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Text(
                  '扫描书处理前预估与参数推荐',
                  style: Theme.of(context).textTheme.titleMedium,
                ),
              ),
              if (widget.onApplyPlan != null)
                FilledButton.tonalIcon(
                  onPressed: () => widget.onApplyPlan!(plan),
                  icon: const Icon(Icons.check_circle_outline, size: 16),
                  label: const Text('一键采用推荐参数'),
                ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x3),
          SegmentedButton<BookScanCondition>(
            segments: const <ButtonSegment<BookScanCondition>>[
              ButtonSegment<BookScanCondition>(
                value: BookScanCondition.agedScan,
                label: Text('老旧纸质扫描件'),
              ),
              ButtonSegment<BookScanCondition>(
                value: BookScanCondition.modernScan,
                label: Text('常规清晰扫描件'),
              ),
              ButtonSegment<BookScanCondition>(
                value: BookScanCondition.bornDigital,
                label: Text('高清电子原稿'),
              ),
            ],
            selected: <BookScanCondition>{_condition},
            onSelectionChanged: (sel) {
              if (sel.isEmpty) return;
              setState(() => _condition = sel.first);
            },
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Text(
            plan.summaryZh,
            style: ScribeTheme.ocrReadingStyle(fontSize: ScribeType.body),
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Wrap(
            spacing: ScribeSpacing.x3,
            runSpacing: ScribeSpacing.x2,
            children: <Widget>[
              _chipStat('预处理预设', plan.recommendedPreprocessPreset),
              _chipStat('推荐并发', '${plan.recommendedWorkers} 线程'),
              _chipStat(
                '预计临时占用',
                '${plan.estimatedTempDiskGb.toStringAsFixed(2)} GB',
              ),
              _chipStat(
                '分批策略',
                plan.shouldChunkByChapter
                    ? '每 ${plan.recommendedBatchPages} 页一批（共 ${plan.estimatedBatchCount} 批）'
                    : '整书连续运行',
              ),
            ],
          ),
          if (plan.warnings.isNotEmpty) ...[
            const SizedBox(height: ScribeSpacing.x3),
            for (final w in plan.warnings)
              Padding(
                padding: const EdgeInsets.only(bottom: ScribeSpacing.x15),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    const Icon(
                      Icons.info_outline,
                      size: 16,
                      color: ScribePalette.amber,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        w,
                        style: const TextStyle(
                          fontSize: ScribeType.caption,
                          color: ScribePalette.amber,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
          ],
        ],
      ),
    );
  }

  Widget _chipStat(String label, String value) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x25,
        vertical: ScribeSpacing.x15,
      ),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
        border: Border.all(color: ScribePalette.border),
      ),
      child: RichText(
        text: TextSpan(
          style: const TextStyle(
            fontSize: ScribeType.caption,
            color: ScribePalette.ink,
          ),
          children: <TextSpan>[
            TextSpan(
              text: '$label：',
              style: const TextStyle(color: ScribePalette.mutedInk),
            ),
            TextSpan(
              text: value,
              style: const TextStyle(fontWeight: FontWeight.w600),
            ),
          ],
        ),
      ),
    );
  }
}

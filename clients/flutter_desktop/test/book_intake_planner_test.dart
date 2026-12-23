import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/book_intake_planner.dart';
import 'package:scribeforge_desktop/models/onboarding_wizard.dart';
import 'package:scribeforge_desktop/screens/setup/book_intake_card.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';

RuntimeAdvisorReport _mockReport({
  required String backendMode,
  required String tier,
  required int ramMb,
  required int freeDiskMb,
  required int workers,
}) {
  return RuntimeAdvisorReport(
    hardware: HardwareSnapshot(
      osName: 'windows',
      arch: 'x86_64',
      cpuCores: 8,
      ramMb: ramMb,
      freeDiskMb: freeDiskMb,
    ),
    recommendation: AccelerationAdvice(
      backendMode: backendMode,
      tier: tier,
      recommendedEngines: const <String>['mineru', 'paddleocr'],
      workerConcurrency: workers,
      batchSize: 8,
      minFreeDiskMb: 6144,
      diskOk: freeDiskMb >= 6144,
      summaryZh: 'test',
      summaryEn: 'test',
    ),
  );
}

void main() {
  group('BookIntakePlanner', () {
    test(
      'recommends old-book preset and chunking for 500p aged scan on CPU',
      () {
        final plan = BookIntakePlanner.buildPlan(
          pageCount: 500,
          scanCondition: BookScanCondition.agedScan,
          hardwareReport: _mockReport(
            backendMode: 'cpu',
            tier: 'cpu_fallback',
            ramMb: 8192,
            freeDiskMb: 3500,
            workers: 4,
          ),
        );

        expect(plan.recommendedPreprocessPreset, 'old-book');
        expect(plan.recommendedWorkers, 2); // throttled on <12GB RAM aged scans
        expect(plan.shouldChunkByChapter, isTrue);
        expect(plan.recommendedBatchPages, 50);
        expect(plan.estimatedBatchCount, 10);
        expect(plan.warnings.any((w) => w.contains('临时渲染空间')), isTrue);
        expect(plan.warnings.any((w) => w.contains('分批处理')), isTrue);
      },
    );

    test(
      'recommends passthrough and fast run for born-digital PDF on CUDA',
      () {
        final plan = BookIntakePlanner.buildPlan(
          pageCount: 300,
          scanCondition: BookScanCondition.bornDigital,
          hardwareReport: _mockReport(
            backendMode: 'cuda',
            tier: 'high',
            ramMb: 32768,
            freeDiskMb: 120000,
            workers: 4,
          ),
        );

        expect(plan.recommendedPreprocessPreset, 'passthrough');
        expect(plan.shouldChunkByChapter, isFalse);
        expect(plan.estimatedMinutes, lessThan(20));
        expect(plan.warnings, isEmpty);
      },
    );
  });

  group('BookIntakePlannerCard widget', () {
    testWidgets('switches scan condition and emits recommended plan on apply', (
      WidgetTester tester,
    ) async {
      await tester.binding.setSurfaceSize(const Size(1280, 900));
      addTearDown(() => tester.binding.setSurfaceSize(null));

      BookIntakePlan? applied;
      await tester.pumpWidget(
        MaterialApp(
          theme: ScribeTheme.light,
          home: Scaffold(
            body: Padding(
              padding: const EdgeInsets.all(16),
              child: BookIntakePlannerCard(
                pageCount: 400,
                onApplyPlan: (p) => applied = p,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.textContaining('old-book'), findsAtLeastNWidgets(1));

      await tester.tap(find.text('高清电子原稿'));
      await tester.pumpAndSettle();
      expect(find.textContaining('passthrough'), findsAtLeastNWidgets(1));

      await tester.tap(find.text('一键采用推荐参数'));
      await tester.pumpAndSettle();
      expect(applied, isNotNull);
      expect(applied!.recommendedPreprocessPreset, 'passthrough');
      expect(applied!.pageCount, 400);
    });
  });
}

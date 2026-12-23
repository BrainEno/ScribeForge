import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/editorial_qa_models.dart';
import 'package:scribeforge_desktop/screens/studio/batch_triage_and_qa_panel.dart';

void main() {
  group('Editorial QA & Batch Triage models', () {
    test('ScanBatchTriageSummary JSON round-trip preserves counts', () {
      final sample = ScanBatchTriageSummary.sample();
      final decoded = ScanBatchTriageSummary.fromJson(sample.toJson());
      expect(decoded.totalPages, sample.totalPages);
      expect(decoded.recommendedWorkers, 8);
      expect(decoded.lanes.length, 4);
      expect(decoded.anomalies.length, 2);
      expect(decoded.criticalAnomalyCount, 1);
      expect(decoded.priorityEscalationPages.length, 6);
    });

    test('RoleSignoffItem JSON round-trip and copyWith work', () {
      final item = EditorialQaOverview.sample().roleSignoffs.last;
      final signed = item.copyWith(signedOff: true, notes: '已签发');
      final decoded = RoleSignoffItem.fromJson(signed.toJson());
      expect(decoded.signedOff, isTrue);
      expect(decoded.notes, '已签发');
    });
  });

  group('BatchTriageAndQaPanel widget', () {
    testWidgets(
      'renders triage lanes, filters lanes, toggles QA signoff, and views release bundle',
      (tester) async {
        await tester.pumpWidget(
          const MaterialApp(home: Scaffold(body: BatchTriageAndQaPanel())),
        );

        expect(find.text('批量分诊、编校审计与商业签发'), findsOneWidget);
        expect(find.text('签发状态: 待会签'), findsOneWidget);
        expect(find.text('快速通道'), findsOneWidget);
        expect(find.text('深度修复'), findsOneWidget);

        // Filter by heavy restoration lane
        await tester.tap(find.text('深度修复 (44)'));
        await tester.pumpAndSettle();
        expect(find.text('深度修复'), findsOneWidget);
        expect(find.text('快速通道'), findsNothing);

        // Switch to Revision Diff & QA Sign-Off view
        await tester.tap(find.text('编校差异与会签'));
        await tester.pumpAndSettle();
        expect(find.text('四角色商业出版会签'), findsOneWidget);

        // Sign off the remaining role (Publisher QA) -> status becomes APPROVED
        await tester.ensureVisible(find.text('出版总检签发 · 王总监'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('出版总检签发 · 王总监'));
        await tester.pumpAndSettle();
        expect(find.text('签发状态: APPROVED'), findsOneWidget);

        // Switch to Release Bundle & ONIX view
        await tester.ensureVisible(find.text('商业发行包与 ONIX'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('商业发行包与 ONIX'));
        await tester.pumpAndSettle();
        expect(find.text('多格式商业交付包与校验和清单'), findsOneWidget);
        expect(find.textContaining('ONIX 3.0 XML'), findsOneWidget);
      },
    );
  });
}

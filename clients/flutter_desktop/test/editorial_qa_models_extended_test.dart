import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/editorial_qa_models.dart';
import 'package:scribeforge_desktop/screens/studio/batch_triage_and_qa_panel.dart';

void main() {
  group('Editorial QA models resilience & serialization', () {
    test('handles empty JSON payloads with safe defaults', () {
      final lane = TriageLaneBucket.fromJson(const {});
      expect(lane.laneId, 'standard');
      expect(lane.pageCount, 0);

      final anomaly = PageSequenceAnomaly.fromJson(const {});
      expect(anomaly.isCritical, isFalse);

      final summary = ScanBatchTriageSummary.fromJson(const {});
      expect(summary.totalPages, 0);
      expect(summary.recommendedWorkers, 4);
      expect(summary.criticalAnomalyCount, 0);

      final hotspot = HotspotPageDiff.fromJson(const {});
      expect(hotspot.pageNumber, 0);
      expect(hotspot.toJson()['changed_lines'], 0);
    });

    test('EditorialQaOverview gateStatus reflects role signoffs and score', () {
      final sample = EditorialQaOverview.sample();
      expect(sample.allRolesSigned, isFalse);
      expect(sample.gateStatus, 'PENDING_SIGNOFF');

      final allSigned = EditorialQaOverview(
        bookTitle: sample.bookTitle,
        overallEditRate: sample.overallEditRate,
        lexiconAutoApplied: sample.lexiconAutoApplied,
        citationLinkRate: sample.citationLinkRate,
        fusionAutomationRate: sample.fusionAutomationRate,
        preflightScore: 95.0,
        manuscriptSha256: sample.manuscriptSha256,
        hotspots: sample.hotspots,
        roleSignoffs: sample.roleSignoffs
            .map((r) => r.copyWith(signedOff: true))
            .toList(),
      );
      expect(allSigned.allRolesSigned, isTrue);
      expect(allSigned.gateStatus, 'APPROVED');
    });
  });

  group('BatchTriageAndQaPanel custom states', () {
    testWidgets('shows clean message when zero anomalies exist', (
      tester,
    ) async {
      const cleanTriage = ScanBatchTriageSummary(
        totalPages: 50,
        recommendedWorkers: 4,
        estimatedTotalSeconds: 60.0,
        estimatedWallSeconds: 15.0,
        lanes: [
          TriageLaneBucket(
            laneId: 'fast_track',
            label: '快速通道',
            pageCount: 50,
            estimatedSeconds: 60.0,
            description: '全书清晰规范',
          ),
        ],
        anomalies: [],
        priorityEscalationPages: [],
      );

      await tester.pumpWidget(
        const MaterialApp(
          home: Scaffold(
            body: BatchTriageAndQaPanel(triageSummary: cleanTriage),
          ),
        ),
      );

      expect(find.text('未检测到漏页、重页或 DPI 漂移异常。'), findsOneWidget);
      expect(find.text('50 页'), findsOneWidget);
    });
  });
}

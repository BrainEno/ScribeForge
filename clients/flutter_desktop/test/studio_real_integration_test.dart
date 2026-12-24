import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/book_preflight_model.dart';
import 'package:scribeforge_desktop/models/commercial_workspace_models.dart';
import 'package:scribeforge_desktop/models/layout_structure_inspector.dart';
import 'package:scribeforge_desktop/screens/export/distribution_readiness_panel.dart';
import 'package:scribeforge_desktop/screens/proofing/batch_proofing_studio_panel.dart';
import 'package:scribeforge_desktop/screens/studio/commercial_publishing_studio_screen.dart';
import 'package:scribeforge_desktop/services/pro_analysis_service.dart';

class _FakeLiveProAnalysisService extends ProAnalysisService {
  _FakeLiveProAnalysisService(this.snapshot);

  final ProjectStudioSnapshot snapshot;
  int loadCalls = 0;

  @override
  Future<ProjectStudioSnapshot> loadProjectStudioSnapshot(
    String storePath, {
    int? projectId,
  }) async {
    loadCalls += 1;
    return snapshot;
  }
}

LayoutAnalysisSnapshot _emptyLayout() => const LayoutAnalysisSnapshot(
  pageNumber: 1,
  writingDirection: 'horizontal_lr',
  columnCount: 1,
  isMultiColumn: false,
  isBilingual: false,
  confidence: 1.0,
  quarantinedNoiseCount: 0,
  keptLineCount: 0,
  orderedBlockIds: <String>[],
  diagnostics: <String>[],
);

BookPreflightScorecard _scorecard(PreflightGate gate, double score) =>
    BookPreflightScorecard(
      overallScore: score,
      grade: score >= 90 ? 'A' : 'B',
      gate: gate,
      totalPages: 12,
      criticalCount: 0,
      warningCount: 0,
      dimensions: const <PreflightDimensionScore>[],
      issues: const <PreflightIssueItem>[],
      priorityPages: const <PriorityReviewPageItem>[],
      passedChecks: const <String>[],
    );

void main() {
  testWidgets(
    'CommercialPublishingStudioScreen live mode loads real SQLite snapshot and never fakes OCR',
    (WidgetTester tester) async {
      final fakeSvc = _FakeLiveProAnalysisService(
        const ProjectStudioSnapshot(
          hasProject: true,
          hasRealOcr: true,
          projectId: 7,
          bookTitle: '古籍真实联调项目',
          pageCount: 12,
          ocrBlockCount: 184,
          rawJson: <String, dynamic>{},
        ),
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: CommercialPublishingStudioScreen(
              bookTitle: '古籍真实联调项目',
              storePath: '/tmp/fake_real_store.sqlite',
              projectId: 7,
              analysisService: fakeSvc,
              isLiveProjectMode: true,
              layoutSnapshot: _emptyLayout(),
              overlayBlocks: const <LayoutOverlayBlock>[],
              tocNodes: const <TocNodeItem>[],
              footnotes: const <FootnoteLinkItem>[],
              proofingSuggestions: const <ProofingRuleSuggestionItem>[],
              driftItems: const <GlossaryDriftItem>[],
              preflightScorecard: _scorecard(PreflightGate.pass, 91),
              distributionChannels: const <StoreDistributionItem>[],
            ),
          ),
        ),
      );

      await tester.pumpAndSettle();
      expect(fakeSvc.loadCalls, 1);
      expect(find.textContaining('已连接真实项目「古籍真实联调项目」'), findsOneWidget);
      expect(find.text('刷新真实数据'), findsOneWidget);
    },
  );

  testWidgets(
    'CommercialPublishingStudioScreen live mode shows honest empty message when no OCR exists',
    (WidgetTester tester) async {
      final fakeSvc = _FakeLiveProAnalysisService(
        const ProjectStudioSnapshot(
          hasProject: true,
          hasRealOcr: false,
          projectId: 8,
          bookTitle: '未执行OCR项目',
          pageCount: 4,
          ocrBlockCount: 0,
          rawJson: <String, dynamic>{},
          message: 'Project has no persisted OCR runs yet; run OCR first.',
        ),
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: CommercialPublishingStudioScreen(
              bookTitle: '未执行OCR项目',
              storePath: '/tmp/empty_ocr_store.sqlite',
              projectId: 8,
              analysisService: fakeSvc,
              isLiveProjectMode: true,
              layoutSnapshot: _emptyLayout(),
              overlayBlocks: const <LayoutOverlayBlock>[],
              tocNodes: const <TocNodeItem>[],
              footnotes: const <FootnoteLinkItem>[],
              proofingSuggestions: const <ProofingRuleSuggestionItem>[],
              driftItems: const <GlossaryDriftItem>[],
              preflightScorecard: _scorecard(PreflightGate.passWithWarnings, 0),
              distributionChannels: const <StoreDistributionItem>[],
            ),
          ),
        ),
      );

      await tester.pumpAndSettle();
      expect(
        find.textContaining('Project has no persisted OCR runs yet'),
        findsOneWidget,
      );
    },
  );
}

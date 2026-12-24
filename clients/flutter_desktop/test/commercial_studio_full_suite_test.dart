import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/book_preflight_model.dart';
import 'package:scribeforge_desktop/models/commercial_workspace_models.dart';
import 'package:scribeforge_desktop/models/layout_structure_inspector.dart';
import 'package:scribeforge_desktop/screens/export/distribution_readiness_panel.dart';
import 'package:scribeforge_desktop/screens/proofing/batch_proofing_studio_panel.dart';
import 'package:scribeforge_desktop/screens/studio/commercial_publishing_studio_screen.dart';

void main() {
  test('BenchmarkScorecardModel and MultiFormatTargetSummary JSON parsing', () {
    final bench = BenchmarkScorecardModel.fromJson(<String, dynamic>{
      'book_id': 'demo_1934',
      'page_count': 24,
      'mean_cer': 0.012,
      'mean_wer': 0.025,
      'mean_punctuation_f1': 0.98,
      'mean_reading_order_accuracy': 0.99,
      'footnote_link_f1': 0.95,
      'table_cell_f1': 0.92,
      'composite_accuracy_score': 96.4,
    });
    expect(bench.bookId, 'demo_1934');
    expect(bench.compositeScore, 96.4);

    final target = MultiFormatTargetSummary.fromJson(<String, dynamic>{
      'format': 'epub3',
      'output_filename': 'book.epub',
      'theme_id': 'classic-cjk-vertical',
      'supports_vertical_rl': true,
      'warnings': <String>[],
    });
    expect(target.supportsVerticalRl, isTrue);
  });

  testWidgets(
    'CommercialPublishingStudioScreen switches across all 4 studio tabs',
    (tester) async {
      int? jumpedPage;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: CommercialPublishingStudioScreen(
              bookTitle: '江南旧事',
              layoutSnapshot: const LayoutAnalysisSnapshot(
                pageNumber: 1,
                writingDirection: 'horizontal_ltr',
                columnCount: 2,
                isMultiColumn: true,
                isBilingual: false,
                confidence: 0.95,
                quarantinedNoiseCount: 2,
                keptLineCount: 20,
                orderedBlockIds: <String>['b1', 'b2'],
                diagnostics: <String>[],
              ),
              overlayBlocks: const <LayoutOverlayBlock>[
                LayoutOverlayBlock(
                  blockId: 'b1',
                  orderIndex: 0,
                  x0: 80,
                  y0: 120,
                  x1: 450,
                  y1: 380,
                  zoneKind: 'body_column',
                  previewText: 'Left',
                ),
              ],
              tocNodes: const <TocNodeItem>[
                TocNodeItem(
                  entryId: 't1',
                  level: 1,
                  title: '第一章',
                  pageNumber: 3,
                ),
              ],
              footnotes: const <FootnoteLinkItem>[
                FootnoteLinkItem(
                  marker: '①',
                  pageNumber: 3,
                  bodyExcerpt: '注释内容',
                  isLinked: true,
                ),
              ],
              proofingSuggestions: const <ProofingRuleSuggestionItem>[
                ProofingRuleSuggestionItem(
                  pageNumber: 7,
                  ruleLabel: '形近字',
                  originalText: '自已',
                  suggestedText: '自己',
                  autoSafe: true,
                ),
              ],
              driftItems: const <GlossaryDriftItem>[
                GlossaryDriftItem(
                  canonicalTerm: 'Shakespeare',
                  canonicalCount: 8,
                  variantTerm: 'Shakespere',
                  variantCount: 1,
                  variantPages: <int>[14],
                ),
              ],
              benchmark: const BenchmarkScorecardModel(
                bookId: 'demo',
                pageCount: 10,
                meanCer: 0.01,
                meanWer: 0.02,
                meanPunctuationF1: 0.99,
                meanReadingOrderAccuracy: 1.0,
                footnoteLinkF1: 1.0,
                tableCellF1: 1.0,
                compositeScore: 98.2,
              ),
              preflightScorecard: const BookPreflightScorecard(
                overallScore: 94.0,
                grade: 'A',
                gate: PreflightGate.pass,
                totalPages: 10,
                criticalCount: 0,
                warningCount: 0,
                dimensions: <PreflightDimensionScore>[],
                issues: <PreflightIssueItem>[],
                priorityPages: <PriorityReviewPageItem>[],
                passedChecks: <String>[],
              ),
              distributionChannels: const <StoreDistributionItem>[
                StoreDistributionItem(
                  channelId: 'apple_books',
                  displayName: 'Apple Books',
                  isReady: true,
                ),
              ],
              onJumpToPage: (p) => jumpedPage = p,
            ),
          ),
        ),
      );

      expect(find.text('老旧扫描件修复实验室'), findsOneWidget);

      await tester.tap(find.text('2. 版面与结构'));
      await tester.pump();
      expect(find.text('版面阅读顺序与噪音隔离审查'), findsOneWidget);

      await tester.tap(find.text('3. 批量校对与专名'));
      await tester.pump();
      expect(find.text('专名一致性审计与准确率基准'), findsOneWidget);
      await tester.tap(find.textContaining('Shakespere'));
      expect(jumpedPage, 14);

      await tester.tap(find.text('4. 主题与商业发行'));
      await tester.pump();
      expect(find.text('多平台商业发行合规矩阵'), findsOneWidget);
    },
  );
}

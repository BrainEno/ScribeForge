import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/commercial_maturity_models.dart';
import 'package:scribeforge_desktop/services/pro_analysis_service.dart';
import 'package:scribeforge_desktop/screens/studio/commercial_maturity_dashboard_panel.dart';
import 'package:scribeforge_desktop/screens/studio/commercial_release_exporter_panel.dart';
import 'package:scribeforge_desktop/screens/studio/cross_page_continuity_panel.dart';
import 'package:scribeforge_desktop/screens/studio/glossary_manager_panel.dart';
import 'package:scribeforge_desktop/screens/studio/large_book_batch_ops_panel.dart';
import 'package:scribeforge_desktop/screens/studio/scan_calibration_panel.dart';

Widget _wrap(Widget child) {
  return MaterialApp(
    theme: ThemeData(useMaterial3: true),
    home: Scaffold(body: child),
  );
}

void main() {
  group('Commercial Studio 2.0 Panels', () {
    testWidgets('ScanCalibrationPanel renders initial calibration report', (
      WidgetTester tester,
    ) async {
      const report = ScanCalibrationReport(
        samplePages: <int>[0, 4, 8],
        samplePaths: <String>['p0.png', 'p4.png', 'p8.png'],
        winningPresetId: 'aged_yellowed',
        readinessBefore: 62.0,
        readinessAfter: 89.5,
        readinessDelta: 27.5,
        persistedProfileId: 3,
        candidates: <PresetEvaluationItem>[
          PresetEvaluationItem(
            presetId: 'aged_yellowed',
            sampleCount: 3,
            readinessBefore: 62.0,
            readinessAfter: 89.5,
            readinessDelta: 27.5,
            contrastBefore: 54.0,
            contrastAfter: 84.0,
            uniformityBefore: 58.0,
            uniformityAfter: 88.0,
            bleedRiskBefore: 0.45,
            bleedRiskAfter: 0.12,
            yellowingBefore: 0.60,
            yellowingAfter: 0.09,
            strokePreservationRatio: 0.95,
            specksRemovedTotal: 88,
            compositeRankScore: 95.2,
          ),
        ],
      );

      await tester.pumpWidget(
        _wrap(
          const ScanCalibrationPanel(
            service: null,
            initialTargetPath: '/tmp/scans',
            initialReport: report,
          ),
        ),
      );

      expect(find.text('多页旧书扫描自适应校准'), findsOneWidget);
      expect(find.text('推荐预设：aged_yellowed'), findsOneWidget);
      expect(find.textContaining('笔画保留 95%'), findsOneWidget);
    });

    testWidgets(
      'CrossPageContinuityPanel renders merges, tables, notes, anomalies',
      (WidgetTester tester) async {
        int? jumpedPage;
        const report = BookContinuityReport(
          totalPages: 24,
          continuityScore: 91.5,
          paragraphMerges: <ParagraphMergeCandidate>[
            ParagraphMergeCandidate(
              fromPage: 0,
              toPage: 1,
              fromBlockId: 'p0-b1',
              toBlockId: 'p1-b0',
              tailExcerpt: '运河之畔',
              headExcerpt: '静静伫立。',
              mergedPreview: '运河之畔静静伫立。',
              joinStyle: 'cjk_direct',
              confidence: 0.92,
              reasons: <String>['non_terminal_page_ending'],
            ),
          ],
          stitchedTables: <StitchedTableItem>[
            StitchedTableItem(
              tableId: 'stitched-table-p2-p3',
              pageIndices: <int>[2, 3],
              columnCount: 3,
              headerRow: <String>['朝代', '刻本', '册数'],
              repeatedHeadersRemoved: 1,
              totalDataRows: 10,
              confidence: 0.94,
              reasons: <String>['repeated_header_deduplicated'],
            ),
          ],
          footnoteLinks: <FootnoteLinkItem>[
            FootnoteLinkItem(
              marker: '1',
              calloutPage: 0,
              definitionPage: 1,
              definitionText: '参见《清代书林考》。',
              status: 'linked_cross_page',
              crossPageDistance: 1,
            ),
          ],
          paginationAnomalies: <PaginationAnomalyItem>[
            PaginationAnomalyItem(
              pageIndex: 5,
              kind: 'skipped_folio',
              severity: 'warning',
              expectedValue: '6',
              observedValue: '8',
              detail: 'Expected 6, observed 8',
            ),
          ],
          runningHeaderClusters: <String, int>{'第一章': 12},
        );

        await tester.pumpWidget(
          _wrap(
            CrossPageContinuityPanel(
              service: null,
              initialReport: report,
              onJumpToPage: (p) => jumpedPage = p,
            ),
          ),
        );

        expect(find.textContaining('已分析 24 页'), findsOneWidget);
        expect(find.textContaining('运河之畔静静伫立。'), findsOneWidget);
        await tester.tap(find.text('定位'));
        expect(jumpedPage, 0);
      },
    );

    testWidgets('GlossaryManagerPanel renders terms and occurrences', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(
          const GlossaryManagerPanel(
            service: null,
            initialTerms: <GlossaryTermItem>[
              GlossaryTermItem(
                termId: 1,
                projectId: 1,
                canonicalTerm: '辩证法',
                aliases: <String>['辨证法'],
                category: 'concept',
                matchMode: 'cjk_variant',
                caseSensitive: true,
                notes: '核心术语',
              ),
            ],
            initialOccurrences: <GlossaryOccurrenceItem>[
              GlossaryOccurrenceItem(
                occurrenceId: 5,
                termId: 1,
                pageIndex: 0,
                blockId: 'p0-b0',
                matchedText: '辨证法',
                suggestedText: '辩证法',
                contextSnippet: '黑格尔辨证法',
                status: 'pending',
                batchToken: null,
              ),
            ],
          ),
        ),
      );

      expect(find.text('全书术语库与 CJK 异形字一致性管理'), findsOneWidget);
      expect(find.textContaining('辩证法'), findsWidgets);
      expect(find.textContaining('一键规范全部待处理 (1)'), findsOneWidget);
    });

    testWidgets(
      'CommercialReleaseExporterPanel renders formats and verified result',
      (WidgetTester tester) async {
        const result = CommercialExportResult(
          outputDir: '/tmp/release',
          themeId: 'modern-cjk-literary',
          trimSize: 'A5',
          bundleSha256: 'abc123456789',
          verifiedValid: true,
          onixValid: true,
          verifiedFiles: <String>['book.epub', 'book_print.pdf'],
          errors: <String>[],
          artifacts: <ExportedArtifactRecord>[
            ExportedArtifactRecord(
              format: 'epub3',
              path: '/tmp/release/book.epub',
              filename: 'book.epub',
              byteSize: 8192,
              sha256: 'eee',
              pageCount: null,
            ),
            ExportedArtifactRecord(
              format: 'pdf_print',
              path: '/tmp/release/book_print.pdf',
              filename: 'book_print.pdf',
              byteSize: 32768,
              sha256: 'ppp',
              pageCount: 16,
            ),
          ],
        );

        await tester.pumpWidget(
          _wrap(
            const CommercialReleaseExporterPanel(
              service: null,
              initialTitle: '江南旧事',
              initialOutputDir: '/tmp/release',
              initialResult: result,
            ),
          ),
        );

        expect(find.textContaining('多格式商业发行包构建器'), findsOneWidget);
        expect(find.textContaining('发行包构建并校验通过'), findsOneWidget);
        expect(find.textContaining('book_print.pdf'), findsOneWidget);
      },
    );

    testWidgets(
      'CommercialMaturityDashboardPanel renders pillars and navigates',
      (WidgetTester tester) async {
        int? navigatedTab;
        const snap = CommercialDashboardSnapshot(
          projectId: 1,
          overallMaturityScore: 95.0,
          pillarScores: <String, double>{
            'scan_calibration': 100.0,
            'structural_continuity': 92.0,
            'terminology_consistency': 88.0,
            'release_readiness': 100.0,
          },
          glossaryTermCount: 8,
          pendingGlossaryCount: 1,
          appliedGlossaryCount: 14,
          releaseBundleCount: 2,
          continuityScore: 92.0,
          blocksAnalyzed: 320,
          activeCalibrationPreset: 'aged_yellowed',
          recentReleases: <ReleaseBundleHistoryItem>[],
        );

        await tester.pumpWidget(
          _wrap(
            CommercialMaturityDashboardPanel(
              service: null,
              initialSnapshot: snap,
              onNavigateTab: (idx) => navigatedTab = idx,
            ),
          ),
        );

        expect(find.text('商业数字化成熟度总览'), findsOneWidget);
        expect(find.textContaining('综合成熟度 95.0 / 100'), findsOneWidget);
        await tester.tap(find.text('扫描自适应校准'));
        expect(navigatedTab, 4);
      },
    );

    testWidgets('LargeBookBatchOpsPanel renders triage queue and velocity', (
      WidgetTester tester,
    ) async {
      int? jumpedPage;
      const triage = BatchTriageReportModel(
        totalBlocks: 120,
        unreviewedBlocks: 24,
        criticalCount: 3,
        highCount: 7,
        mediumCount: 9,
        lowCount: 5,
        totalEstimatedMinutes: 18.5,
        items: <TriageItemModel>[
          TriageItemModel(
            pageIndex: 42,
            blockId: 'p42_b1',
            chapterTitle: '第三章 江南',
            priorityScore: 88.0,
            priorityTier: 'critical',
            reasons: <String>['low_ocr_confidence', 'glossary_hit'],
            estimatedSeconds: 25.0,
            textExcerpt: '克尔凯廓尔手稿残页校对样本',
          ),
        ],
        sprints: <ReviewSprintModel>[
          ReviewSprintModel(
            sprintIndex: 1,
            itemCount: 12,
            pageStart: 1,
            pageEnd: 50,
            estimatedMinutes: 14.2,
            highestTier: 'critical',
          ),
        ],
      );
      const velocity = ChapterVelocityReportModel(
        totalPages: 320,
        reviewedPages: 160,
        totalBlocks: 1200,
        reviewedBlocks: 600,
        overallCompletionPct: 50.0,
        blocksPerHour: 120.0,
        pagesPerHour: 32.0,
        estimatedRemainingHours: 5.0,
        chapters: <ChapterProgressModel>[
          ChapterProgressModel(
            chapterTitle: '第一章 导论',
            pageStart: 1,
            pageEnd: 40,
            totalBlocks: 120,
            reviewedBlocks: 120,
            completionPct: 100.0,
            avgConfidence: 0.96,
            remainingFlags: 0,
          ),
        ],
      );

      await tester.pumpWidget(
        _wrap(
          LargeBookBatchOpsPanel(
            service: ProAnalysisService(),
            initialTriage: triage,
            initialVelocity: velocity,
            onJumpToPage: (p) => jumpedPage = p,
          ),
        ),
      );

      expect(find.textContaining('大部头批量校对工作台'), findsOneWidget);
      expect(find.text('严重 3'), findsOneWidget);
      expect(find.textContaining('完成率 50.0%'), findsOneWidget);
      await tester.tap(find.text('跳页'));
      expect(jumpedPage, 42);
    });
  });
}

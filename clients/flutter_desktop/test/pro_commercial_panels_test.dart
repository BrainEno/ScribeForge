import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/book_preflight_model.dart';
import 'package:scribeforge_desktop/models/layout_structure_inspector.dart';
import 'package:scribeforge_desktop/models/publishing_theme_catalog.dart';
import 'package:scribeforge_desktop/models/scan_restoration_lab.dart';
import 'package:scribeforge_desktop/screens/export/book_preflight_panel.dart';
import 'package:scribeforge_desktop/screens/export/publishing_theme_studio.dart';
import 'package:scribeforge_desktop/screens/preprocess/scan_restoration_lab_panel.dart';
import 'package:scribeforge_desktop/screens/structure/layout_structure_panel.dart';
import 'package:scribeforge_desktop/screens/structure/toc_and_footnote_inspector.dart';

void main() {
  group('Commercial Pro Models JSON Parsing', () {
    test('ScanAuditSummary parses CLI JSON payload', () {
      final summary = ScanAuditSummary.fromJson(<String, dynamic>{
        'audited_count': 2,
        'mean_quality_score': 82.5,
        'spread_count': 1,
        'dewarp_recommended_count': 1,
        'pages': <Map<String, dynamic>>[
          <String, dynamic>{
            'file': 'p001.png',
            'quality_score': 85.0,
            'is_two_page_spread': true,
            'spread_confidence': 'high',
            'gutter_x': 512,
            'needs_dewarp': true,
            'max_curve_shift_px': 14.2,
          },
        ],
      });
      expect(summary.auditedCount, 2);
      expect(summary.spreadCount, 1);
      expect(summary.pages.single.gutterX, 512);
    });

    test('LayoutAnalysisSnapshot parses CLI JSON payload', () {
      final snap = LayoutAnalysisSnapshot.fromCliJson(<String, dynamic>{
        'layout': <String, dynamic>{
          'page_number': 3,
          'writing_direction': 'vertical_rl',
          'column_count': 2,
          'is_multi_column': true,
          'is_bilingual': false,
          'confidence': 0.93,
          'ordered_block_ids': <String>['b1', 'b2'],
          'diagnostics': <String>['spanning_headers:1'],
        },
        'noise_audit': <String, dynamic>{
          'kept_count': 18,
          'quarantined_count': 2,
        },
      });
      expect(snap.pageNumber, 3);
      expect(snap.writingDirection, 'vertical_rl');
      expect(snap.quarantinedNoiseCount, 2);
    });

    test('BookPreflightScorecard parses gate and priority pages', () {
      final card = BookPreflightScorecard.fromJson(<String, dynamic>{
        'overall_score': 91.2,
        'grade': 'A',
        'gate_status': 'pass',
        'total_pages': 120,
        'critical_count': 0,
        'warning_count': 1,
        'dimension_scores': <Map<String, dynamic>>[
          <String, dynamic>{
            'dimension': 'ocr_confidence',
            'score': 95.0,
            'weight': 0.24,
            'summary': 'Mean OCR 96%',
          },
        ],
        'issues': <Map<String, dynamic>>[],
        'priority_pages': <Map<String, dynamic>>[
          <String, dynamic>{
            'page_number': 44,
            'risk_score': 38.5,
            'reasons': <String>['low_ocr_conf(0.79)'],
          },
        ],
        'passed_checks': <String>['review_queue_clear'],
      });
      expect(card.gate, PreflightGate.pass);
      expect(card.grade, 'A');
      expect(card.priorityPages.single.pageNumber, 44);
    });
  });

  group('Commercial Pro Panels Widget Tests', () {
    testWidgets(
      'ScanRestorationLabPanel renders presets and updates selection',
      (tester) async {
        RestorationProfile? applied;
        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SingleChildScrollView(
                child: ScanRestorationLabPanel(
                  onApplyProfile: (p) => applied = p,
                ),
              ),
            ),
          ),
        );
        expect(find.text('老旧扫描件修复实验室'), findsOneWidget);
        await tester.tap(find.text('古籍木刻雕版 / 线装书'));
        await tester.pump();
        expect(applied?.profileId, 'woodblock-classic-cjk');
        expect(applied?.spreadRtl, isTrue);
      },
    );

    testWidgets('LayoutStructurePanel renders overlay and noise toggle', (
      tester,
    ) async {
      const snap = LayoutAnalysisSnapshot(
        pageNumber: 1,
        writingDirection: 'horizontal_ltr',
        columnCount: 2,
        isMultiColumn: true,
        isBilingual: true,
        confidence: 0.94,
        quarantinedNoiseCount: 1,
        keptLineCount: 12,
        orderedBlockIds: <String>['b1', 'b2'],
        diagnostics: <String>[],
      );
      const blocks = <LayoutOverlayBlock>[
        LayoutOverlayBlock(
          blockId: 'b1',
          orderIndex: 0,
          x0: 80,
          y0: 120,
          x1: 450,
          y1: 400,
          zoneKind: 'body_column',
          previewText: 'Left column',
        ),
        LayoutOverlayBlock(
          blockId: 'wm',
          orderIndex: 1,
          x0: 80,
          y0: 1280,
          x1: 600,
          y1: 1330,
          zoneKind: 'noise',
          previewText: 'Digitized by Google',
          isQuarantinedNoise: true,
        ),
      ];
      await tester.pumpWidget(
        const MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(
              child: LayoutStructurePanel(snapshot: snap, blocks: blocks),
            ),
          ),
        ),
      );
      expect(find.text('版面阅读顺序与噪音隔离审查'), findsOneWidget);
      expect(find.text('噪'), findsOneWidget);
      await tester.tap(find.text('显示已隔离噪音框'));
      await tester.pump();
      expect(find.text('噪'), findsNothing);
    });

    testWidgets('TocAndFootnoteInspector jumps to selected TOC page', (
      tester,
    ) async {
      int? jumped;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(
              child: TocAndFootnoteInspector(
                tocNodes: const <TocNodeItem>[
                  TocNodeItem(
                    entryId: 't1',
                    level: 1,
                    title: '第一章 江南旧事',
                    pageNumber: 12,
                  ),
                ],
                footnotes: const <FootnoteLinkItem>[
                  FootnoteLinkItem(
                    marker: '①',
                    pageNumber: 12,
                    bodyExcerpt: '见《全集》第一卷',
                    isLinked: true,
                    stitchedAcrossPages: true,
                  ),
                ],
                onJumpToPage: (p) => jumped = p,
              ),
            ),
          ),
        ),
      );
      expect(find.text('跨页续接'), findsOneWidget);
      await tester.tap(find.text('第一章 江南旧事'));
      expect(jumped, 12);
    });

    testWidgets('BookPreflightPanel and PublishingThemeStudio render cleanly', (
      tester,
    ) async {
      const card = BookPreflightScorecard(
        overallScore: 92.5,
        grade: 'A',
        gate: PreflightGate.pass,
        totalPages: 40,
        criticalCount: 0,
        warningCount: 0,
        dimensions: <PreflightDimensionScore>[
          PreflightDimensionScore(
            dimension: 'scan_image_quality',
            score: 91.0,
            weight: 0.16,
            summary: 'Mean 91/100',
          ),
        ],
        issues: <PreflightIssueItem>[],
        priorityPages: <PriorityReviewPageItem>[
          PriorityReviewPageItem(
            pageNumber: 9,
            riskScore: 22.0,
            reasons: <String>['low_ocr_conf'],
          ),
        ],
        passedChecks: <String>['epub3_metadata_valid'],
      );
      PublishingThemeItem? chosen;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(
              child: Column(
                children: <Widget>[
                  const BookPreflightPanel(scorecard: card),
                  PublishingThemeStudio(onThemeSelected: (t) => chosen = t),
                ],
              ),
            ),
          ),
        ),
      );
      expect(find.textContaining('可商业发行 (PASS)'), findsOneWidget);
      await tester.tap(find.text('古籍竖排典藏版'));
      await tester.pump();
      expect(chosen?.themeId, 'classic-cjk-vertical');
    });
  });
}

import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/batch_review_session.dart';
import 'package:scribeforge_desktop/models/review_session_checkpoint.dart';
import 'package:scribeforge_desktop/screens/review/batch_review_toolbar.dart';
import 'package:scribeforge_desktop/screens/review/book_minimap_drawer.dart';
import 'package:scribeforge_desktop/screens/review/review_find_replace_dialog.dart';
import 'package:scribeforge_desktop/services/batch_review_controller.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';

List<BatchReviewEntry> _sampleEntries() => const <BatchReviewEntry>[
  BatchReviewEntry(
    itemKey: 'p1-0',
    pageIndex: 0,
    pairIndex: 0,
    ocr1Text: '1955年，北京出版社。',
    ocr2Text: '1955年, 北京出版社。',
    riskLevel: 'low',
    confidence: 0.94,
  ),
  BatchReviewEntry(
    itemKey: 'p1-1',
    pageIndex: 0,
    pairIndex: 1,
    ocr1Text: '巳经完成校对',
    ocr2Text: '已经完成校对',
    vlmText: '已经完成校对',
    riskLevel: 'high',
    confidence: 0.62,
    isMultilineGroup: true,
    isBookmarked: true,
    bookmarkNote: '注意“巳/已”字形',
  ),
  BatchReviewEntry(
    itemKey: 'p2-0',
    pageIndex: 1,
    pairIndex: 0,
    ocr1Text: '第二章 正文段落',
    ocr2Text: '',
    riskLevel: 'medium',
    confidence: 0.58,
  ),
  BatchReviewEntry(
    itemKey: 'p3-0',
    pageIndex: 2,
    pairIndex: 0,
    ocr1Text: '已确认的结尾句。',
    ocr2Text: '已确认的结尾句。',
    currentDraft: '已确认的结尾句。',
    riskLevel: 'low',
    confidence: 0.99,
    isResolved: true,
  ),
];

void main() {
  group('BatchReviewController domain logic', () {
    test('computes triage preset counts and filters cleanly', () {
      final controller = BatchReviewController(
        initialItems: _sampleEntries(),
        totalPages: 4,
      );

      final counts = controller.triagePresetCounts;
      expect(counts[BatchTriagePreset.all], 4);
      expect(counts[BatchTriagePreset.punctuationOnly], 1);
      expect(counts[BatchTriagePreset.highRisk], 1);
      expect(counts[BatchTriagePreset.multilineMismatch], 1);
      expect(counts[BatchTriagePreset.lowConfidence], 2);
      expect(counts[BatchTriagePreset.bookmarked], 1);

      controller.selectPreset(BatchTriagePreset.punctuationOnly);
      expect(controller.visibleItems.map((e) => e.itemKey), <String>['p1-0']);

      controller.selectPreset(BatchTriagePreset.all);
      controller.updateFilter(
        const BatchReviewFilter(pageStart: 2, pageEnd: 3, unresolvedOnly: true),
      );
      expect(controller.visibleItems.map((e) => e.itemKey), <String>['p2-0']);
    });

    test('builds dry-run plans, applies mutations, and supports multi-step undo/redo', () {
      var now = DateTime(2026, 12, 23, 10, 0, 0);
      final controller = BatchReviewController(
        initialItems: _sampleEntries(),
        totalPages: 4,
        clock: () => now,
      );

      controller.selectAllVisible();
      expect(controller.selectedCount, 4);

      final planOcr2 = controller.buildPlan(
        action: BatchDecisionAction.acceptOcr2,
      );
      // p2-0 has empty ocr2Text -> skipped safely
      expect(planOcr2.skippedCount, 1);
      expect(planOcr2.appliedCount, 3);

      now = now.add(const Duration(seconds: 60));
      final applied = controller.applyPlan(planOcr2);
      expect(applied, 3);
      expect(controller.canUndo, isTrue);
      expect(controller.canRedo, isFalse);

      final telemetry = controller.computeTelemetry();
      expect(telemetry.resolvedItems, 3);
      expect(telemetry.itemsPerMinute, isNotNull);
      expect(telemetry.pages.length, 4);
      expect(telemetry.pages[2].status, PageHeatmapStatus.done);
      expect(telemetry.pages[3].status, PageHeatmapStatus.done);

      final undone = controller.undo();
      expect(undone, isNotNull);
      expect(controller.canRedo, isTrue);
      expect(controller.computeTelemetry().resolvedItems, 1);

      final redone = controller.redo();
      expect(redone, isNotNull);
      expect(controller.computeTelemetry().resolvedItems, 3);
    });

    test('supports plain-text and regex batch find-and-replace', () {
      final controller = BatchReviewController(
        initialItems: _sampleEntries(),
        totalPages: 4,
      );

      final preview = controller.previewFindReplace(
        const BatchFindReplaceQuery(pattern: '巳经', replacement: '已经'),
      );
      expect(preview.matchedItemCount, 1);
      expect(preview.hits.first.afterText, '已经完成校对');

      final changed = controller.applyFindReplace(preview);
      expect(changed, 1);
      expect(
        controller.allItems.firstWhere((e) => e.itemKey == 'p1-1').currentDraft,
        '已经完成校对',
      );

      final regexPreview = controller.previewFindReplace(
        const BatchFindReplaceQuery(
          pattern: r'(\d{4})年',
          replacement: r'$1 年',
          useRegex: true,
        ),
      );
      expect(regexPreview.matchedItemCount, 1);
      expect(regexPreview.hits.first.afterText, '1955 年，北京出版社。');
    });
  });

  group('ReviewCheckpointStore persistence', () {
    test(
      'saves and loads UTF-8 checkpoints with bookmarks atomically',
      () async {
        final tempDir = await Directory.systemTemp.createTemp('sf_ckpt_test_');
        addTearDown(() async {
          if (await tempDir.exists()) {
            await tempDir.delete(recursive: true);
          }
        });

        final store = ReviewCheckpointStore(directory: tempDir);
        expect(await store.load('book-001'), isNull);

        const checkpoint = ReviewSessionCheckpoint(
          projectId: 'book-001',
          lastPageNumber: 248,
          lastItemKey: 'p248-3',
          activePreset: BatchTriagePreset.highRisk,
          unresolvedOnly: true,
          totalReviewedLifetime: 412,
          bookmarks: <PersistedBookmark>[
            PersistedBookmark(
              itemKey: 'p248-3',
              pageNumber: 248,
              note: '待核对古籍原版脚注',
              createdAtIso: '2026-12-23T12:00:00Z',
            ),
          ],
          updatedAtIso: '2026-12-23T12:05:00Z',
        );

        await store.save(checkpoint);
        final reloaded = await store.load('book-001');
        expect(reloaded, isNotNull);
        expect(reloaded!.lastPageNumber, 248);
        expect(reloaded.activePreset, BatchTriagePreset.highRisk);
        expect(reloaded.bookmarks.single.note, '待核对古籍原版脚注');
      },
    );
  });

  group('Batch review UI widgets', () {
    testWidgets(
      'BatchReviewToolbar, FindReplaceDialog, and BookMinimapDialog work end-to-end',
      (WidgetTester tester) async {
        await tester.binding.setSurfaceSize(const Size(1280, 900));
        addTearDown(() => tester.binding.setSurfaceSize(null));

        final controller = BatchReviewController(
          initialItems: _sampleEntries(),
          totalPages: 4,
        );
        int? jumpedPage;

        await tester.pumpWidget(
          MaterialApp(
            theme: ScribeTheme.light,
            home: Builder(
              builder: (BuildContext context) {
                return Scaffold(
                  body: Padding(
                    padding: const EdgeInsets.all(16),
                    child: BatchReviewToolbar(
                      controller: controller,
                      onOpenFindReplace: () {
                        showDialog<int>(
                          context: context,
                          builder: (_) =>
                              ReviewFindReplaceDialog(controller: controller),
                        );
                      },
                      onOpenMinimap: () {
                        showDialog<int>(
                          context: context,
                          builder: (_) => BookMinimapDialog(
                            controller: controller,
                            currentPageNumber: 1,
                            onJumpToPage: (p) => jumpedPage = p,
                          ),
                        );
                      },
                    ),
                  ),
                );
              },
            ),
          ),
        );

        // Select all & verify batch buttons appear
        await tester.tap(find.text('全选当前 (4)'));
        await tester.pumpAndSettle();
        expect(find.text('批量采纳 OCR 1'), findsOneWidget);

        // Open Find & Replace dialog, preview & apply
        await tester.tap(find.text('批量查找替换'));
        await tester.pumpAndSettle();
        await tester.enterText(find.byType(TextField).at(0), '巳经');
        await tester.enterText(find.byType(TextField).at(1), '已经');
        await tester.tap(find.text('预览命中结果'));
        await tester.pumpAndSettle();
        expect(find.textContaining('命中 1 条复核项'), findsOneWidget);
        await tester.tap(find.text('应用 1 项替换'));
        await tester.pumpAndSettle();
        expect(controller.canUndo, isTrue);

        // Open Book Minimap & jump to page 2
        await tester.tap(find.text('全书页码热力图'));
        await tester.pumpAndSettle();
        expect(find.textContaining('全书页码热力图（共 4 页）'), findsOneWidget);
        await tester.tap(find.text('2'));
        await tester.pumpAndSettle();
        expect(jumpedPage, 2);
      },
    );
  });
}

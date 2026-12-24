import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/services/settings_store.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';
import 'package:scribeforge_desktop/widgets/beginner_onboarding_overlay.dart';

void main() {
  testWidgets(
    'BeginnerOnboardingOverlay walks novice through Import -> Process -> Review -> Export EPUB',
    (tester) async {
      final navigatedTabs = <int>[];
      var importCalled = 0;
      var processCalled = 0;
      var exportCalled = 0;
      var finished = false;
      var skipped = false;

      var progress = const BeginnerOnboardingProgress(
        hasPdf: false,
        processing: false,
        pagesCompleted: 0,
        pagesTotal: 0,
        reviewQueued: 0,
        canExport: false,
        busy: false,
        selectedTabIndex: 0,
      );

      await tester.pumpWidget(
        MaterialApp(
          theme: ScribeTheme.light,
          home: StatefulBuilder(
            builder: (context, setState) => Scaffold(
              body: Stack(
                children: <Widget>[
                  const SizedBox.expand(),
                  BeginnerOnboardingOverlay(
                    progress: progress,
                    onNavigateTab: navigatedTabs.add,
                    onImportPdf: () async {
                      importCalled += 1;
                      setState(() {
                        progress = const BeginnerOnboardingProgress(
                          hasPdf: true,
                          pdfName: 'V.pdf',
                          processing: false,
                          pagesCompleted: 0,
                          pagesTotal: 562,
                          reviewQueued: 0,
                          canExport: false,
                          busy: false,
                          selectedTabIndex: 1,
                        );
                      });
                      return true;
                    },
                    onStartProcessing: () async {
                      processCalled += 1;
                      setState(() {
                        progress = const BeginnerOnboardingProgress(
                          hasPdf: true,
                          pdfName: 'V.pdf',
                          processing: false,
                          pagesCompleted: 562,
                          pagesTotal: 562,
                          reviewQueued: 0,
                          canExport: true,
                          busy: false,
                          selectedTabIndex: 1,
                        );
                      });
                    },
                    onExportEpub: () async {
                      exportCalled += 1;
                      return BeginnerActionOutcome.succeeded;
                    },
                    onFinish: () => finished = true,
                    onSkip: () => skipped = true,
                  ),
                ],
              ),
            ),
          ),
        ),
      );

      // Step 0: Welcome
      expect(
        find.byKey(const ValueKey('beginner-onboarding-overlay')),
        findsOneWidget,
      );
      expect(find.textContaining('4 步把扫描版 PDF 变成精美 EPUB'), findsOneWidget);

      // Click primary action -> Step 1 (Import PDF)
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('从电脑里挑一本扫描版 PDF'), findsOneWidget);

      // Click primary action -> invokes real onImportPdf & advances to Step 2
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(importCalled, 1);
      expect(find.textContaining('让显卡帮你把图片变成文字'), findsOneWidget);

      // Click primary action -> invokes onStartProcessing & minimizes to helper pill
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(processCalled, 1);
      expect(
        find.byKey(const ValueKey('beginner-tour-expand-pill')),
        findsOneWidget,
      );

      // Expand helper pill back to full card
      await tester.tap(find.byKey(const ValueKey('beginner-tour-expand-pill')));
      await tester.pumpAndSettle();
      expect(find.textContaining('全部 562 页均已识别完成'), findsOneWidget);

      // Next -> Step 3 (Review) -> Primary action -> Step 4 (Export EPUB)
      await tester.tap(find.byKey(const ValueKey('beginner-tour-next')));
      await tester.pumpAndSettle();
      expect(find.textContaining('只看软件帮你标出的'), findsOneWidget);

      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('把识别结果保存为 EPUB'), findsOneWidget);

      // Primary action -> invokes real onExportEpub & calls onFinish
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(exportCalled, 1);
      expect(finished, isTrue);
      expect(skipped, isFalse);
      expect(navigatedTabs, containsAll(<int>[0, 1, 2, 4]));
    },
  );

  testWidgets(
    'BeginnerOnboardingOverlay does not finish when EPUB export is cancelled, fails, or throws',
    (tester) async {
      var finished = false;
      var attempt = 0;

      await tester.pumpWidget(
        MaterialApp(
          theme: ScribeTheme.light,
          home: Scaffold(
            body: Stack(
              children: <Widget>[
                const SizedBox.expand(),
                BeginnerOnboardingOverlay(
                  initialStep: 4,
                  progress: const BeginnerOnboardingProgress(
                    hasPdf: true,
                    pdfName: 'V.pdf',
                    processing: false,
                    pagesCompleted: 10,
                    pagesTotal: 10,
                    reviewQueued: 0,
                    canExport: true,
                    busy: false,
                    selectedTabIndex: 4,
                  ),
                  onNavigateTab: (_) {},
                  onImportPdf: () async => false,
                  onStartProcessing: () async {},
                  onExportEpub: () async {
                    attempt += 1;
                    if (attempt == 1) return BeginnerActionOutcome.cancelled;
                    if (attempt == 2) return BeginnerActionOutcome.failed;
                    if (attempt == 3) throw StateError('disk full');
                    return BeginnerActionOutcome.succeeded;
                  },
                  onFinish: () => finished = true,
                  onSkip: () {},
                ),
              ],
            ),
          ),
        ),
      );

      // Attempt 1: cancelled -> stays on Step 4, does not finish
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(finished, isFalse);
      expect(find.textContaining('已取消选择保存位置'), findsOneWidget);

      // Attempt 2: failed -> stays on Step 4, does not finish
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(finished, isFalse);
      expect(find.textContaining('导出 EPUB 未成功'), findsOneWidget);

      // Attempt 3: exception -> stays on Step 4, does not finish
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(finished, isFalse);
      expect(find.textContaining('导出 EPUB 时发生异常'), findsOneWidget);

      // Attempt 4: succeeds -> finishes cleanly
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(finished, isTrue);
    },
  );

  testWidgets(
    'BeginnerOnboardingOverlay handles import cancel/error, missing PDF, interrupted OCR, pending review, skip and minimize',
    (tester) async {
      var skipped = false;
      var importThrows = false;
      var processThrows = true;

      await tester.pumpWidget(
        MaterialApp(
          theme: ScribeTheme.light,
          home: Scaffold(
            body: Stack(
              children: <Widget>[
                const SizedBox.expand(),
                BeginnerOnboardingOverlay(
                  initialStep: 1,
                  progress: const BeginnerOnboardingProgress(
                    hasPdf: false,
                    processing: false,
                    pagesCompleted: 0,
                    pagesTotal: 0,
                    reviewQueued: 0,
                    canExport: false,
                    busy: false,
                    selectedTabIndex: 0,
                  ),
                  onNavigateTab: (_) {},
                  onImportPdf: () async {
                    if (importThrows)
                      throw const FileSystemException('bad pdf');
                    return false;
                  },
                  onStartProcessing: () async {
                    if (processThrows) throw StateError('runtime missing');
                  },
                  onExportEpub: () async => BeginnerActionOutcome.failed,
                  onFinish: () {},
                  onSkip: () => skipped = true,
                ),
              ],
            ),
          ),
        ),
      );

      // Step 1: cancel picker -> stays on Step 1
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('未导入 PDF 文件'), findsOneWidget);
      expect(find.textContaining('从电脑里挑一本扫描版 PDF'), findsOneWidget);

      // Step 1: import exception -> stays on Step 1 with error feedback
      importThrows = true;
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('导入 PDF 失败'), findsOneWidget);

      // Step 2 without PDF -> stays un-minimized and warns user
      await tester.tap(find.byKey(const ValueKey('beginner-tour-next')));
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('请先返回第 1 步导入一本 PDF'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('beginner-tour-expand-pill')),
        findsNothing,
      );

      // Minimize & re-expand preserves Step 2
      await tester.tap(find.byKey(const ValueKey('beginner-tour-minimize')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('beginner-tour-expand-pill')),
        findsOneWidget,
      );
      await tester.tap(find.byKey(const ValueKey('beginner-tour-expand-pill')));
      await tester.pumpAndSettle();
      expect(find.textContaining('让显卡帮你把图片变成文字'), findsOneWidget);

      // Close/skip button triggers onSkip
      await tester.tap(find.byKey(const ValueKey('beginner-tour-close')));
      await tester.pumpAndSettle();
      expect(skipped, isTrue);
    },
  );

  testWidgets(
    'BeginnerOnboardingOverlay reflects interrupted OCR and pending review accurately',
    (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: ScribeTheme.light,
          home: Scaffold(
            body: Stack(
              children: <Widget>[
                const SizedBox.expand(),
                BeginnerOnboardingOverlay(
                  initialStep: 2,
                  progress: const BeginnerOnboardingProgress(
                    hasPdf: true,
                    pdfName: 'V.pdf',
                    processing: false,
                    pagesCompleted: 120,
                    pagesTotal: 562,
                    reviewQueued: 14,
                    canExport: false,
                    busy: false,
                    selectedTabIndex: 1,
                  ),
                  onNavigateTab: (_) {},
                  onImportPdf: () async => true,
                  onStartProcessing: () async => throw StateError('boom'),
                  onExportEpub: () async => BeginnerActionOutcome.failed,
                  onFinish: () {},
                  onSkip: () {},
                ),
              ],
            ),
          ),
        ),
      );

      expect(find.textContaining('识别已暂停：已完成 120 / 562 页'), findsOneWidget);

      // Starting OCR when callback throws restores overlay with error feedback
      await tester.tap(
        find.byKey(const ValueKey('beginner-tour-primary-action')),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('启动识别失败'), findsOneWidget);

      // Advance to Step 3 -> shows pending review count
      await tester.tap(find.byKey(const ValueKey('beginner-tour-next')));
      await tester.pumpAndSettle();
      expect(find.textContaining('当前有 14 处存疑文字待确认'), findsOneWidget);
    },
  );

  test('DesktopSettingsStore persists beginner_tour_completed safely across writes, errors, and other keys', () async {
    final tempDir = await Directory.systemTemp.createTemp('sf_tour_settings_');
    addTearDown(() => tempDir.delete(recursive: true));

    final store = DesktopSettingsStore(directory: tempDir);
    expect(await store.loadBeginnerTourCompleted(), isFalse);

    // Seed unrelated settings first.
    expect((await store.saveCliExecutable('custom-scribeforge')).ok, isTrue);
    expect(
      (await store.saveLastProjectStore('E:\\books\\demo.scribeforge')).ok,
      isTrue,
    );

    // Save tour completed & verify idempotency + zero impact on other keys.
    expect((await store.saveBeginnerTourCompleted(true)).ok, isTrue);
    expect((await store.saveBeginnerTourCompleted(true)).ok, isTrue);
    expect(await store.loadBeginnerTourCompleted(), isTrue);
    expect(await store.loadCliExecutable(), 'custom-scribeforge');
    expect(await store.loadLastProjectStore(), 'E:\\books\\demo.scribeforge');

    // Write failure returns ok=false without corrupting existing file.
    final failingStore = DesktopSettingsStore(
      directory: tempDir,
      beforeRename: (_, __) async {
        throw const FileSystemException('simulated disk write failure');
      },
    );
    final failed = await failingStore.saveBeginnerTourCompleted(false);
    expect(failed.ok, isFalse);
    expect(failed.error, isNotNull);
    expect(await store.loadBeginnerTourCompleted(), isTrue);

    // Rapid concurrent saves do not lose data or corrupt JSON.
    final results = await Future.wait<SettingsSaveResult>(
      <Future<SettingsSaveResult>>[
        store.saveBeginnerTourCompleted(true),
        store.saveLastProjectStore('E:\\books\\second.scribeforge'),
        store.saveBeginnerTourCompleted(true),
      ],
    );
    expect(results.every((r) => r.ok), isTrue);
    expect(await store.loadBeginnerTourCompleted(), isTrue);
    expect(await store.loadLastProjectStore(), 'E:\\books\\second.scribeforge');
  });
}

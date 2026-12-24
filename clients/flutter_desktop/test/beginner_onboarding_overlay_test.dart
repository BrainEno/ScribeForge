import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';
import 'package:scribeforge_desktop/widgets/beginner_onboarding_overlay.dart';
import 'package:scribeforge_desktop/services/settings_store.dart';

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

  test('DesktopSettingsStore persists beginner_tour_completed flag', () async {
    final tempDir = await Directory.systemTemp.createTemp('sf_tour_settings_');
    addTearDown(() => tempDir.delete(recursive: true));

    final store = DesktopSettingsStore(directory: tempDir);
    expect(await store.loadBeginnerTourCompleted(), isFalse);

    final saveResult = await store.saveBeginnerTourCompleted(true);
    expect(saveResult.ok, isTrue);
    expect(await store.loadBeginnerTourCompleted(), isTrue);
  });
}

import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:scribeforge_desktop/models/export_studio.dart';
import 'package:scribeforge_desktop/models/recent_projects.dart';
import 'package:scribeforge_desktop/screens/export/export_studio_panel.dart';
import 'package:scribeforge_desktop/screens/export/wireless_transfer_dialog.dart';
import 'package:scribeforge_desktop/widgets/personal_bookshelf_grid.dart';

void main() {
  test('ExportBatchRequest emits colophon CLI flags for EPUB only', () {
    const request = ExportBatchRequest(
      storePath: '/tmp/book.scribeforge',
      outputDirectory: '/tmp/out',
      baseFilename: 'poems',
      selectedFormats: <ExportFormatId>{
        ExportFormatId.epub,
        ExportFormatId.docx,
      },
      includeColophon: true,
      exLibrisOwner: '山居书屋',
      exLibrisMotto: '字句归真',
      exLibrisStyle: ExLibrisStyleId.editorialCrest,
    );

    final epubArgs = request.buildCliArgsFor(
      ExportFormatId.epub,
      separator: '/',
    );
    expect(epubArgs, contains('--colophon'));
    expect(epubArgs, contains('--ex-libris-owner'));
    expect(epubArgs, contains('山居书屋'));
    expect(epubArgs, contains('--ex-libris-motto'));
    expect(epubArgs, contains('字句归真'));
    expect(epubArgs, contains('--ex-libris-style'));
    expect(epubArgs, contains('editorial_crest'));

    final docxArgs = request.buildCliArgsFor(
      ExportFormatId.docx,
      separator: '/',
    );
    expect(docxArgs, isNot(contains('--colophon')));
  });

  testWidgets(
    'ExportStudioPanel toggles colophon customizer and invokes wireless share',
    (tester) async {
      tester.view.physicalSize = const Size(1400, 1400);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      List<String>? capturedArgs;
      ExportTaskRecord? sharedRecord;

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(
              child: ExportStudioPanel(
                storePath: '/tmp/store',
                initialOutputDir: '/tmp/out',
                initialBaseName: 'novel',
                onExportFormat: (fmt, args) async {
                  capturedArgs = args;
                  return '已导出校验通过';
                },
                onWirelessShare: (record) async {
                  sharedRecord = record;
                },
              ),
            ),
          ),
        ),
      );

      expect(
        find.byKey(const ValueKey('export-colophon-customizer')),
        findsNothing,
      );

      final colophonChip = find.byKey(
        const ValueKey('export-studio-colophon-chip'),
      );
      await tester.ensureVisible(colophonChip);
      await tester.tap(colophonChip);
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('export-colophon-customizer')),
        findsOneWidget,
      );
      await tester.enterText(
        find.byKey(const ValueKey('export-colophon-owner-field')),
        '林氏藏书',
      );
      await tester.enterText(
        find.byKey(const ValueKey('export-colophon-motto-field')),
        '纸墨长存',
      );
      final styleChip = find.byKey(
        const ValueKey('export-colophon-style-minimal_press'),
      );
      await tester.ensureVisible(styleChip);
      await tester.tap(styleChip);
      await tester.pumpAndSettle();

      expect(find.textContaining('林氏藏书'), findsWidgets);

      final exportBtn = find.text('导出所选 1 种格式');
      await tester.ensureVisible(exportBtn);
      await tester.tap(exportBtn);
      await tester.pumpAndSettle();

      expect(capturedArgs, isNotNull);
      expect(capturedArgs, contains('--colophon'));
      expect(capturedArgs, contains('林氏藏书'));
      expect(capturedArgs, contains('minimal_press'));

      final shareBtn = find.byKey(const ValueKey('export-studio-share-epub'));
      expect(shareBtn, findsOneWidget);
      await tester.ensureVisible(shareBtn);
      await tester.tap(shareBtn);
      await tester.pumpAndSettle();

      expect(sharedRecord, isNotNull);
      expect(sharedRecord!.format, ExportFormatId.epub);
      expect(sharedRecord!.outputPath, endsWith('novel.epub'));
    },
  );

  testWidgets('PersonalBookshelfGrid displays milestones and filters books', (
    tester,
  ) async {
    RecentProject? opened;
    final statuses = <RecentProjectStatus>[
      const RecentProjectStatus(
        project: RecentProject(
          storePath: '/tmp/book1.scribeforge',
          title: '围城',
          sourcePath: '/tmp/book1.pdf',
        ),
        available: true,
      ),
      const RecentProjectStatus(
        project: RecentProject(
          storePath: '/tmp/book2.scribeforge',
          title: '边城',
        ),
        available: false,
      ),
    ];

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: PersonalBookshelfGrid(
              statuses: statuses,
              currentStorePath: '/tmp/book1.scribeforge',
              busy: false,
              onOpen: (p) => opened = p,
              onForget: (_) {},
            ),
          ),
        ),
      ),
    );

    expect(
      find.byKey(const ValueKey('bookshelf-milestones-banner')),
      findsOneWidget,
    );
    expect(find.text('2 册'), findsOneWidget);
    expect(find.text('围城'), findsOneWidget);
    expect(find.text('边城'), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('bookshelf-filter-available')));
    await tester.pumpAndSettle();
    expect(find.text('围城'), findsOneWidget);
    expect(find.text('边城'), findsNothing);

    await tester.tap(
      find.byKey(const ValueKey('bookshelf-card-/tmp/book1.scribeforge')),
    );
    await tester.pumpAndSettle();
    expect(opened?.title, '围城');
  });

  testWidgets(
    'WirelessTransferDialog parses handshake, renders QR, and invokes onStop',
    (tester) async {
      final raw = jsonEncode(<String, Object?>{
        'status': 'listening',
        'host': '192.168.1.20',
        'port': 51234,
        'token': 'tok999',
        'url': 'http://192.168.1.20:51234/?token=tok999',
        'opds_url': 'http://192.168.1.20:51234/opds?token=tok999',
        'expires_at': '2026-12-28T12:00:00Z',
        'qr_matrix': <List<bool>>[
          <bool>[true, false, true],
          <bool>[false, true, false],
          <bool>[true, false, true],
        ],
        'books': <Map<String, Object?>>[
          <String, Object?>{'title': '古诗十九首'},
        ],
      });
      final session = WirelessShareSession.fromJsonText(raw);
      expect(session.bookTitle, '古诗十九首');
      expect(session.qrMatrix.length, 3);

      var stopped = false;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => ElevatedButton(
                onPressed: () => showDialog<void>(
                  context: context,
                  builder: (_) => WirelessTransferDialog(
                    session: session,
                    onStop: () => stopped = true,
                  ),
                ),
                child: const Text('open'),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('wireless-transfer-dialog')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('wireless-transfer-qr-box')),
        findsOneWidget,
      );
      expect(find.textContaining('古诗十九首'), findsOneWidget);
      expect(find.textContaining('opds?token=tok999'), findsOneWidget);

      await tester.tap(
        find.byKey(const ValueKey('wireless-stop-share-button')),
      );
      await tester.pumpAndSettle();
      expect(stopped, isTrue);
    },
  );
}

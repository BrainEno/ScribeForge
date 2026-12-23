import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/export_studio.dart';
import 'package:scribeforge_desktop/models/onboarding_wizard.dart';
import 'package:scribeforge_desktop/screens/export/export_studio_panel.dart';
import 'package:scribeforge_desktop/screens/setup/environment_diagnostics_panel.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';

void main() {
  group('ExportBatchRequest & ExportFormatCatalog', () {
    test('builds exact CLI arguments for EPUB 3, DOCX, MOBI6, and FB2 2.0', () {
      const request = ExportBatchRequest(
        storePath: '/tmp/book.scribeforge',
        outputDirectory: '/tmp/out',
        baseFilename: 'classic_novel',
        selectedFormats: <ExportFormatId>{
          ExportFormatId.epub,
          ExportFormatId.docx,
          ExportFormatId.mobi,
          ExportFormatId.fb2,
        },
        includePageFurniture: true,
        normalization: 'preserve',
      );

      for (final spec in kExportFormatCatalog) {
        final args = request.buildCliArgsFor(spec.id, separator: '/');
        expect(args[0], 'export');
        expect(
          args,
          containsAllInOrder(<String>['--store', '/tmp/book.scribeforge']),
        );
        expect(
          args,
          containsAllInOrder(<String>[
            '--out',
            '/tmp/out/classic_novel.${spec.extension}',
          ]),
        );
        expect(
          args,
          containsAllInOrder(<String>['--normalization', 'preserve']),
        );
        expect(args, contains('--include-page-furniture'));
      }
    });
  });

  group('ExportStudioPanel widget', () {
    testWidgets(
      'exports multiple selected formats and reports per-format outcomes',
      (WidgetTester tester) async {
        await tester.binding.setSurfaceSize(const Size(1280, 960));
        addTearDown(() => tester.binding.setSurfaceSize(null));

        final invoked = <ExportFormatId>[];

        await tester.pumpWidget(
          MaterialApp(
            theme: ScribeTheme.light,
            home: Scaffold(
              body: SingleChildScrollView(
                padding: const EdgeInsets.all(16),
                child: ExportStudioPanel(
                  storePath: '/tmp/demo.scribeforge',
                  initialOutputDir: '/tmp/out',
                  initialBaseName: 'demo_book',
                  onExportFormat:
                      (ExportFormatId format, List<String> args) async {
                        invoked.add(format);
                        if (format == ExportFormatId.mobi) {
                          throw StateError('mock mobi warning');
                        }
                        return '校验通过 (${format.name})';
                      },
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        await tester.tap(find.text('全选 4 种格式'));
        await tester.pumpAndSettle();
        expect(find.text('导出所选 4 种格式'), findsOneWidget);

        await tester.tap(find.text('导出所选 4 种格式'));
        await tester.pumpAndSettle();

        expect(invoked, <ExportFormatId>[
          ExportFormatId.epub,
          ExportFormatId.docx,
          ExportFormatId.mobi,
          ExportFormatId.fb2,
        ]);
        expect(find.textContaining('校验通过 (epub)'), findsOneWidget);
        expect(find.textContaining('mock mobi warning'), findsOneWidget);
      },
    );
  });

  group('EnvironmentDiagnosticsPanel widget', () {
    testWidgets(
      'renders UTF-8, CJK font stack, GPU summary and Markdown export',
      (WidgetTester tester) async {
        await tester.binding.setSurfaceSize(const Size(1280, 900));
        addTearDown(() => tester.binding.setSurfaceSize(null));

        const report = RuntimeAdvisorReport(
          hardware: HardwareSnapshot(
            osName: 'windows',
            arch: 'x86_64',
            cpuCores: 12,
            ramMb: 32768,
            freeDiskMb: 90000,
          ),
          recommendation: AccelerationAdvice(
            backendMode: 'cuda',
            tier: 'high',
            recommendedEngines: <String>['mineru', 'paddleocr'],
            workerConcurrency: 4,
            batchSize: 16,
            minFreeDiskMb: 6144,
            diskOk: true,
            summaryZh: 'RTX GPU 就绪',
            summaryEn: 'RTX GPU ready',
          ),
        );
        const panel = EnvironmentDiagnosticsPanel(advisorReport: report);
        final md = panel.buildDiagnosticMarkdown();
        expect(md, contains('PYTHONUTF8=1'));
        expect(md, contains('PYTHONIOENCODING=utf-8:replace'));
        expect(md, contains('NVIDIA CUDA 加速'));

        await tester.pumpWidget(
          MaterialApp(
            theme: ScribeTheme.light,
            home: const Scaffold(
              body: Padding(padding: EdgeInsets.all(16), child: panel),
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.textContaining('跨进程 UTF-8 编码保护'), findsOneWidget);
        expect(find.textContaining('简体中文（zh-Hans-CN）字体渲染链'), findsOneWidget);
        expect(find.textContaining('NVIDIA CUDA 加速'), findsOneWidget);
      },
    );
  });
}

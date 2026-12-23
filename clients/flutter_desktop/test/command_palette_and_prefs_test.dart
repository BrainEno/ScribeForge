import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/command_palette.dart';
import 'package:scribeforge_desktop/models/workspace_preferences.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';
import 'package:scribeforge_desktop/widgets/command_palette_dialog.dart';
import 'package:scribeforge_desktop/widgets/shortcut_cheatsheet_overlay.dart';

void main() {
  group('Command palette search & ranking', () {
    List<PaletteCommand> sampleCommands(List<String> executed) =>
        <PaletteCommand>[
          PaletteCommand(
            id: 'export-epub',
            title: '导出 EPUB 电子书',
            subtitle: '生成 EPUB 3 文件',
            category: PaletteCommandCategory.export,
            icon: Icons.ios_share,
            keywords: const <String>['epub', 'book', '导出'],
            onExecute: () => executed.add('export-epub'),
          ),
          PaletteCommand(
            id: 'find-replace',
            title: '批量查找与替换',
            subtitle: '跨页修正系统性 OCR 错字',
            category: PaletteCommandCategory.review,
            icon: Icons.find_replace,
            shortcutHint: 'Ctrl + H',
            keywords: const <String>['replace', 'regex', '替换'],
            onExecute: () => executed.add('find-replace'),
          ),
          PaletteCommand(
            id: 'disabled-cmd',
            title: '禁用命令',
            subtitle: '不应出现',
            category: PaletteCommandCategory.setup,
            icon: Icons.block,
            enabled: false,
            onExecute: () => executed.add('disabled-cmd'),
          ),
        ];

    test(
      'filters disabled commands, boosts recent commands, and matches keywords',
      () {
        final executed = <String>[];
        final cmds = sampleCommands(executed);

        final all = searchPaletteCommands(
          commands: cmds,
          query: '',
          recentCommandIds: const <String>{'find-replace'},
        );
        expect(all.length, 2);
        expect(all.first.command.id, 'find-replace');

        final byKeyword = searchPaletteCommands(commands: cmds, query: 'epub');
        expect(byKeyword.single.command.id, 'export-epub');

        final bySubsequence = searchPaletteCommands(
          commands: cmds,
          query: '批替',
        );
        expect(bySubsequence.single.command.id, 'find-replace');
      },
    );

    testWidgets('CommandPaletteDialog filters and executes selected command', (
      WidgetTester tester,
    ) async {
      final executed = <String>[];
      await tester.pumpWidget(
        MaterialApp(
          theme: ScribeTheme.light,
          home: Scaffold(
            body: CommandPaletteDialog(commands: sampleCommands(executed)),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.enterText(find.byType(TextField), '替换');
      await tester.pumpAndSettle();
      expect(find.text('批量查找与替换'), findsOneWidget);
      expect(find.text('导出 EPUB 电子书'), findsNothing);

      await tester.tap(find.text('批量查找与替换'));
      await tester.pumpAndSettle();
      expect(executed, <String>['find-replace']);
    });
  });

  group('WorkspacePreferences & ShortcutCheatsheetOverlay', () {
    test('clamps font size and round-trips JSON safely', () {
      const prefs = WorkspacePreferences();
      final oversized = prefs.copyWith(
        ocrReadingFontSize: 99,
        density: WorkspaceDensity.spacious,
        preferredMirrorId: 'aliyun',
      );
      expect(oversized.ocrReadingFontSize, WorkspacePreferences.maxFontSize);
      expect(oversized.cardPadding, 22);

      final decoded = WorkspacePreferences.decodeJson(oversized.encodeJson());
      expect(decoded.ocrReadingFontSize, WorkspacePreferences.maxFontSize);
      expect(decoded.density, WorkspaceDensity.spacious);
      expect(decoded.preferredMirrorId, 'aliyun');

      // Corrupted JSON falls back cleanly
      final fallback = WorkspacePreferences.decodeJson('{not valid json');
      expect(fallback.ocrReadingFontSize, 15.0);
    });

    testWidgets(
      'ShortcutCheatsheetOverlay adjusts font size and density live',
      (WidgetTester tester) async {
        await tester.binding.setSurfaceSize(const Size(1280, 900));
        addTearDown(() => tester.binding.setSurfaceSize(null));

        final prefsController = WorkspacePreferencesController();

        await tester.pumpWidget(
          MaterialApp(
            theme: ScribeTheme.light,
            home: Scaffold(
              body: ShortcutCheatsheetOverlay(
                preferencesController: prefsController,
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.text('快捷键速查与阅读排版设置'), findsOneWidget);
        expect(find.text('Ctrl + K / Cmd + K'), findsOneWidget);

        await tester.ensureVisible(find.text('舒展'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('舒展'));
        await tester.pumpAndSettle();
        expect(prefsController.value.density, WorkspaceDensity.spacious);

        prefsController.increaseFontSize();
        await tester.pumpAndSettle();
        expect(prefsController.value.ocrReadingFontSize, 16.0);
      },
    );
  });
}

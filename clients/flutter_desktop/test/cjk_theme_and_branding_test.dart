import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';
import 'package:scribeforge_desktop/widgets/workspace_shell.dart';

void main() {
  group('ScribeTheme CJK typography & Windows glyph safety', () {
    test('provides non-empty platform primary font and CJK fallback chain', () {
      expect(ScribeTheme.primaryFontFamily, isNotEmpty);
      expect(ScribeTheme.cjkFontFallback, isNotEmpty);
      expect(
        ScribeTheme.cjkFontFallback,
        containsAll(<String>['Microsoft YaHei UI', 'PingFang SC']),
      );
    });

    test(
      'builds ThemeData with CJK fallbacks across text, appbar, and nav rail',
      () {
        final theme = ScribeTheme.light;
        expect(theme.textTheme.bodyMedium?.fontFamilyFallback, isNotEmpty);
        expect(theme.textTheme.titleMedium?.fontFamilyFallback, isNotEmpty);
        expect(
          theme.appBarTheme.titleTextStyle?.fontFamilyFallback,
          isNotEmpty,
        );
        expect(
          theme.navigationRailTheme.selectedLabelTextStyle?.fontFamilyFallback,
          isNotEmpty,
        );
        expect(
          theme
              .navigationRailTheme
              .unselectedLabelTextStyle
              ?.fontFamilyFallback,
          isNotEmpty,
        );
      },
    );

    test(
      'ocrReadingStyle and monoStyle apply readable height and fallbacks',
      () {
        final reading = ScribeTheme.ocrReadingStyle(fontSize: 16);
        expect(reading.fontSize, 16);
        expect(reading.height, greaterThanOrEqualTo(1.5));
        expect(reading.fontFamilyFallback, isNotEmpty);

        final mono = ScribeTheme.monoStyle(fontSize: 13);
        expect(mono.fontSize, 13);
        expect(mono.fontFamilyFallback, isNotEmpty);
      },
    );
  });

  group('WorkspaceShell branding', () {
    testWidgets('renders ScribeForge brand title and navigation destinations', (
      WidgetTester tester,
    ) async {
      await tester.binding.setSurfaceSize(const Size(1280, 800));
      addTearDown(() => tester.binding.setSurfaceSize(null));

      await tester.pumpWidget(
        MaterialApp(
          theme: ScribeTheme.light,
          locale: const Locale.fromSubtags(
            languageCode: 'zh',
            scriptCode: 'Hans',
            countryCode: 'CN',
          ),
          home: WorkspaceShell(
            destinations: const <WorkspaceDestination>[
              WorkspaceDestination('书籍', Icons.menu_book_outlined),
              WorkspaceDestination('复核', Icons.fact_check_outlined),
            ],
            selectedIndex: 1,
            onSelect: (_) {},
            notices: const <Widget>[],
            actions: const <Widget>[],
            pages: const <Widget>[
              Center(child: Text('Library')),
              Center(child: Text('复核队列')),
            ],
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('ScribeForge'), findsOneWidget);
      expect(find.text('复核队列'), findsOneWidget);
      expect(find.byType(Image), findsOneWidget);
    });
  });
}

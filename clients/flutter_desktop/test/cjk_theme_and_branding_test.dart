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

    testWidgets(
      'gives AppBar right-side actions generous trailing margin without overflow',
      (WidgetTester tester) async {
        final viewports = <(Size, double, double)>[
          (const Size(1480, 920), 1.0, ScribeSpacing.x6),
          (const Size(1280, 800), 1.0, ScribeSpacing.x6),
          (const Size(800, 600), 1.5, ScribeSpacing.x6),
          (const Size(640, 520), 1.25, ScribeSpacing.x3),
        ];

        for (final (size, scale, minRightInset) in viewports) {
          tester.view.physicalSize = size;
          tester.view.devicePixelRatio = 1.0;
          addTearDown(tester.view.resetPhysicalSize);
          addTearDown(tester.view.resetDevicePixelRatio);

          await tester.pumpWidget(
            MaterialApp(
              theme: ScribeTheme.light,
              locale: const Locale.fromSubtags(
                languageCode: 'zh',
                scriptCode: 'Hans',
                countryCode: 'CN',
              ),
              builder: (context, child) => MediaQuery(
                data: MediaQuery.of(context)
                    .copyWith(textScaler: TextScaler.linear(scale)),
                child: child!,
              ),
              home: WorkspaceShell(
                destinations: const <WorkspaceDestination>[
                  WorkspaceDestination('书籍', Icons.menu_book_outlined),
                  WorkspaceDestination('复核', Icons.fact_check_outlined),
                ],
                selectedIndex: 0,
                onSelect: (_) {},
                notices: const <Widget>[],
                actions: <Widget>[
                  IconButton(
                    key: const ValueKey('trailing-action-button'),
                    icon: const Icon(Icons.translate),
                    onPressed: () {},
                  ),
                ],
                pages: const <Widget>[
                  Center(child: Text('Library')),
                  Center(child: Text('Review')),
                ],
              ),
            ),
          );
          await tester.pumpAndSettle();

          expect(
            tester.takeException(),
            isNull,
            reason: 'WorkspaceShell overflowed at $size @ ${scale}x',
          );
          final rect = tester.getRect(
            find.byKey(const ValueKey('trailing-action-button')),
          );
          expect(
            size.width - rect.right,
            greaterThanOrEqualTo(minRightInset),
            reason:
                'Trailing action at $size should keep at least '
                '$minRightInset px from the right border',
          );
        }
      },
    );
  });
}

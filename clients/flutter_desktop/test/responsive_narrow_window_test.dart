import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/l10n/desktop_strings.dart';
import 'package:scribeforge_desktop/models/superseded_review_drafts.dart';
import 'package:scribeforge_desktop/screens/jobs/scoped_retry_dialog.dart';
import 'package:scribeforge_desktop/screens/review/superseded_drafts_dialog.dart';
import 'package:scribeforge_desktop/screens/runtime_health_dialog.dart';
import 'package:scribeforge_desktop/screens/vlm_settings_dialog.dart';
import 'package:scribeforge_desktop/services/cli_executor.dart';
import 'package:scribeforge_desktop/services/settings_store.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';
import 'package:scribeforge_desktop/widgets/responsive_dialog_body.dart';
import 'package:scribeforge_desktop/widgets/workspace_help_dialog.dart';
import 'package:scribeforge_desktop/widgets/workspace_shell.dart';

class _NoopCliExecutor implements ScribeForgeCliExecutor {
  @override
  Future<int> run({
    required String executable,
    required List<String> arguments,
    required void Function(String chunk) onOutput,
    required void Function(String chunk) onError,
  }) async => 0;

  @override
  Future<void> cancel() async {}
}

Widget _wrapViewport({
  required Widget child,
  required double textScale,
  Locale locale = const Locale('en'),
}) => MaterialApp(
  locale: locale,
  theme: ScribeTheme.light,
  localizationsDelegates: const <LocalizationsDelegate<dynamic>>[
    GlobalMaterialLocalizations.delegate,
    GlobalWidgetsLocalizations.delegate,
    GlobalCupertinoLocalizations.delegate,
    DesktopStrings.delegate,
  ],
  supportedLocales: DesktopStrings.supportedLocales,
  builder: (context, inner) => MediaQuery(
    data: MediaQuery.of(context)
        .copyWith(textScaler: TextScaler.linear(textScale)),
    child: inner!,
  ),
  home: child,
);

void main() {
  group('Responsive narrow-window & accessibility layout contract (issue #223)', () {
    testWidgets(
      'WorkspaceShell renders without overflow at 800x600 and 640x520 with 1.5x text scale',
      (tester) async {
        final viewports = <(Size, double)>[
          (const Size(1280, 800), 1.0),
          (const Size(800, 600), 1.0),
          (const Size(800, 600), 1.25),
          (const Size(800, 600), 1.5),
          (const Size(640, 520), 1.25),
        ];

        for (final (size, scale) in viewports) {
          tester.view.physicalSize = size;
          tester.view.devicePixelRatio = 1.0;
          addTearDown(tester.view.resetPhysicalSize);
          addTearDown(tester.view.resetDevicePixelRatio);

          await tester.pumpWidget(
            _wrapViewport(
              textScale: scale,
              child: WorkspaceShell(
                destinations: const <WorkspaceDestination>[
                  WorkspaceDestination('Library', Icons.menu_book_outlined),
                  WorkspaceDestination('Process', Icons.play_circle_outline),
                  WorkspaceDestination('Review', Icons.rate_review_outlined),
                  WorkspaceDestination('Export', Icons.publish_outlined),
                  WorkspaceDestination('Settings', Icons.settings_outlined),
                ],
                selectedIndex: 0,
                onSelect: (_) {},
                pages: const <Widget>[
                  Center(child: Text('Library page')),
                  Center(child: Text('Process page')),
                  Center(child: Text('Review page')),
                  Center(child: Text('Export page')),
                  Center(child: Text('Settings page')),
                ],
                notices: const <Widget>[],
                actions: const <Widget>[],
              ),
            ),
          );
          await tester.pumpAndSettle();

          expect(
            tester.takeException(),
            isNull,
            reason: 'WorkspaceShell overflowed at $size @ ${scale}x',
          );
          if (WorkspaceShell.useCompactNavigation(size)) {
            expect(
              find.byKey(const ValueKey('workspace-destination-menu')),
              findsOneWidget,
            );
          } else {
            expect(find.byType(NavigationRail), findsOneWidget);
          }
        }
      },
    );

    testWidgets(
      'ResponsiveDialogBody clamps width and height on narrow viewports',
      (tester) async {
        tester.view.physicalSize = const Size(800, 600);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        await tester.pumpWidget(
          _wrapViewport(
            textScale: 1.5,
            child: const Scaffold(
              body: Center(
                child: ResponsiveDialogBody(
                  maxWidth: 720,
                  child: SizedBox(width: 1200, height: 1200),
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        final box = tester.renderObject<RenderBox>(
          find.byType(ResponsiveDialogBody),
        );
        expect(box.size.width, lessThanOrEqualTo(720));
        expect(
          box.size.height,
          lessThanOrEqualTo(600 * ScribeBreakpoints.dialogMaxHeightRatio + 1),
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'All localized dialogs render with zero overflow at 800x600 @ 1.5x text scale',
      (tester) async {
        tester.view.physicalSize = const Size(800, 600);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final dialogs = <(String, Widget)>[
          ('WorkspaceHelpDialog', const WorkspaceHelpDialog()),
          (
            'RuntimeHealthDialog',
            RuntimeHealthDialog(
              executor: _NoopCliExecutor(),
              executable: 'scribeforge',
            ),
          ),
          (
            'VlmSettingsDialog',
            VlmSettingsDialog(
              executable: 'scribeforge',
              initial: const DesktopVlmSettings(
                enabled: true,
                endpoint: 'https://vlm.example.com/v1',
                model: 'vision-test',
                apiKeyEnvironmentVariable: 'SCRIBE_VLM_TOKEN',
                allowRemote: true,
              ),
              cliExecutor: _NoopCliExecutor(),
            ),
          ),
          (
            'SupersededDraftsDialog',
            SupersededDraftsDialog(archive: SupersededReviewDrafts()),
          ),
          (
            'ScopedRetryDialog',
            const ScopedRetryDialog(
              initialPages: <int>[0, 17, 373],
              sourcePages: 420,
              remoteVlmEnabled: true,
            ),
          ),
        ];

        for (final (name, dialog) in dialogs) {
          for (final locale in DesktopStrings.supportedLocales) {
            await tester.pumpWidget(
              _wrapViewport(
                textScale: 1.5,
                locale: locale,
                child: Scaffold(body: dialog),
              ),
            );
            await tester.pumpAndSettle();
            expect(
              tester.takeException(),
              isNull,
              reason:
                  '$name overflowed at 800x600 @ 1.5x in ${locale.languageCode}',
            );
          }
        }
      },
    );
  });
}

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
import 'package:scribeforge_desktop/widgets/workspace_help_dialog.dart';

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

Widget _localizedApp(Locale locale, Widget child) => MaterialApp(
  locale: locale,
  theme: ScribeTheme.light,
  localizationsDelegates: const <LocalizationsDelegate<dynamic>>[
    GlobalMaterialLocalizations.delegate,
    GlobalWidgetsLocalizations.delegate,
    GlobalCupertinoLocalizations.delegate,
    DesktopStrings.delegate,
  ],
  supportedLocales: DesktopStrings.supportedLocales,
  home: Scaffold(body: child),
);

void main() {
  final cjkPattern = RegExp(r'[\u4e00-\u9fff]');

  group('DesktopStrings bilingual catalog (issue #223)', () {
    test('delegate supports zh and en and falls back cleanly', () async {
      expect(DesktopStrings.delegate.isSupported(const Locale('zh')), isTrue);
      expect(DesktopStrings.delegate.isSupported(const Locale('en')), isTrue);
      expect(DesktopStrings.delegate.isSupported(const Locale('fr')), isFalse);

      final zh = await DesktopStrings.delegate.load(const Locale('zh'));
      final en = await DesktopStrings.delegate.load(const Locale('en'));
      final fallback = await DesktopStrings.delegate.load(const Locale('ja'));
      expect(zh.isEnglish, isFalse);
      expect(en.isEnglish, isTrue);
      expect(fallback.isEnglish, isFalse);
    });

    test('all domain catalogs provide distinct zh and en copy without CJK leakage in en', () {
      const zh = DesktopStrings(Locale('zh'));
      const en = DesktopStrings(Locale('en'));

      final pairs = <(String, String, String)>[
        // Shell & common
        ('books', zh.books, en.books),
        ('process', zh.process, en.process),
        ('review', zh.review, en.review),
        ('candidates', zh.candidates, en.candidates),
        ('export', zh.export, en.export),
        ('safety', zh.safety, en.safety),
        ('settings', zh.settings, en.settings),
        ('workspaceSubtitle', zh.workspaceSubtitle, en.workspaceSubtitle),
        ('helpTitle', zh.helpTitle, en.helpTitle),
        ('helpFirstUseHeading', zh.helpFirstUseHeading, en.helpFirstUseHeading),
        ('helpFirstUseBody', zh.helpFirstUseBody, en.helpFirstUseBody),
        ('helpStep1', zh.helpStep1, en.helpStep1),
        ('helpStep2', zh.helpStep2, en.helpStep2),
        ('helpStep3', zh.helpStep3, en.helpStep3),
        ('helpStep4', zh.helpStep4, en.helpStep4),
        ('helpWorkflowHeading', zh.helpWorkflowHeading, en.helpWorkflowHeading),
        (
          'helpShortcutsHeading',
          zh.helpShortcutsHeading,
          en.helpShortcutsHeading,
        ),
        ('helpRulesHeading', zh.helpRulesHeading, en.helpRulesHeading),
        ('helpStorageHeading', zh.helpStorageHeading, en.helpStorageHeading),
        ('commonClose', zh.commonClose, en.commonClose),
        ('commonCancel', zh.commonCancel, en.commonCancel),
        ('commonSave', zh.commonSave, en.commonSave),
        ('commonGotIt', zh.commonGotIt, en.commonGotIt),
        // Project & safety
        ('projectPageTitle', zh.projectPageTitle, en.projectPageTitle),
        (
          'projectSafetyPageTitle',
          zh.projectSafetyPageTitle,
          en.projectSafetyPageTitle,
        ),
        // Processing & scoped retry
        ('processingPageTitle', zh.processingPageTitle, en.processingPageTitle),
        ('scopedRetryTitle', zh.scopedRetryTitle, en.scopedRetryTitle),
        (
          'scopedRetryConfirmButton',
          zh.scopedRetryConfirmButton,
          en.scopedRetryConfirmButton,
        ),
        // Review & superseded drafts
        (
          'reviewVersionChangedNotice',
          zh.reviewVersionChangedNotice,
          en.reviewVersionChangedNotice,
        ),
        (
          'supersededDraftsTitle',
          zh.supersededDraftsTitle,
          en.supersededDraftsTitle,
        ),
        (
          'supersededDraftsEmpty',
          zh.supersededDraftsEmpty,
          en.supersededDraftsEmpty,
        ),
        // Export
        ('exportPageTitle', zh.exportPageTitle, en.exportPageTitle),
        (
          'exportReadinessButton',
          zh.exportReadinessButton,
          en.exportReadinessButton,
        ),
        (
          'exportBookDiagnosisButton',
          zh.exportBookDiagnosisButton,
          en.exportBookDiagnosisButton,
        ),
        (
          'exportVerificationButton',
          zh.exportVerificationButton,
          en.exportVerificationButton,
        ),
        ('exportStartButton', zh.exportStartButton, en.exportStartButton),
        // Settings, Runtime Health & VLM
        ('runtimeHealthTitle', zh.runtimeHealthTitle, en.runtimeHealthTitle),
        (
          'runtimeHealthStartButton',
          zh.runtimeHealthStartButton,
          en.runtimeHealthStartButton,
        ),
        ('vlmTitle', zh.vlmTitle, en.vlmTitle),
        ('vlmEnableTitle', zh.vlmEnableTitle, en.vlmEnableTitle),
        ('vlmEndpointLabel', zh.vlmEndpointLabel, en.vlmEndpointLabel),
        ('vlmModelLabel', zh.vlmModelLabel, en.vlmModelLabel),
        (
          'vlmBuiltInSampleButton',
          zh.vlmBuiltInSampleButton,
          en.vlmBuiltInSampleButton,
        ),
      ];

      for (final (key, zhText, enText) in pairs) {
        expect(zhText.trim(), isNotEmpty, reason: '$key zh must not be empty');
        expect(enText.trim(), isNotEmpty, reason: '$key en must not be empty');
        expect(
          enText,
          isNot(equals(zhText)),
          reason: '$key en should differ from zh',
        );
        expect(
          cjkPattern.hasMatch(enText),
          isFalse,
          reason:
              '$key en must not contain untranslated CJK characters: "$enText"',
        );
      }
    });

    testWidgets('WorkspaceHelpDialog switches cleanly between zh and en', (
      tester,
    ) async {
      await tester.pumpWidget(
        _localizedApp(const Locale('en'), const WorkspaceHelpDialog()),
      );
      expect(find.text('Help'), findsOneWidget);
      expect(find.text('Getting Started'), findsOneWidget);
      expect(find.text('Got it'), findsOneWidget);

      await tester.pumpWidget(
        _localizedApp(const Locale('zh'), const WorkspaceHelpDialog()),
      );
      expect(find.text('使用帮助'), findsOneWidget);
      expect(find.text('第一次使用'), findsOneWidget);
      expect(find.text('知道了'), findsOneWidget);
    });

    testWidgets('RuntimeHealthDialog switches cleanly between zh and en', (
      tester,
    ) async {
      final dialog = RuntimeHealthDialog(
        executor: _NoopCliExecutor(),
        executable: 'scribeforge',
      );
      await tester.pumpWidget(_localizedApp(const Locale('en'), dialog));
      expect(find.text('Test OCR Environment'), findsOneWidget);
      expect(find.text('Run sample check'), findsOneWidget);

      await tester.pumpWidget(_localizedApp(const Locale('zh'), dialog));
      expect(find.text('测试 OCR 环境'), findsOneWidget);
      expect(find.text('开始示例检查'), findsOneWidget);
    });

    testWidgets('VlmSettingsDialog switches cleanly between zh and en', (
      tester,
    ) async {
      final dialog = VlmSettingsDialog(
        executable: 'scribeforge',
        initial: const DesktopVlmSettings(),
        cliExecutor: _NoopCliExecutor(),
      );
      await tester.pumpWidget(_localizedApp(const Locale('en'), dialog));
      expect(find.text('Vision Model (VLM) Review Settings'), findsOneWidget);
      expect(find.text('Built-in sample'), findsOneWidget);

      await tester.pumpWidget(_localizedApp(const Locale('zh'), dialog));
      expect(find.text('视觉模型（VLM）复核设置'), findsOneWidget);
      expect(find.text('内置示例'), findsOneWidget);
    });

    testWidgets(
      'SupersededDraftsDialog & ScopedRetryDialog render English cleanly',
      (tester) async {
        await tester.pumpWidget(
          _localizedApp(
            const Locale('en'),
            SupersededDraftsDialog(archive: SupersededReviewDrafts()),
          ),
        );
        expect(find.text('Superseded Review Drafts'), findsOneWidget);
        expect(find.text('No superseded drafts stored.'), findsOneWidget);

        await tester.pumpWidget(
          _localizedApp(
            const Locale('en'),
            const ScopedRetryDialog(
              initialPages: <int>[0, 2],
              sourcePages: 100,
              remoteVlmEnabled: true,
            ),
          ),
        );
        expect(find.text('Resume Selected Physical Pages'), findsOneWidget);
        expect(find.text('Confirm & Resume'), findsOneWidget);
      },
    );
  });
}

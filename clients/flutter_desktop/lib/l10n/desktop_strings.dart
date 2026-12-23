import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

part 'strings_export.dart';
part 'strings_processing.dart';
part 'strings_project.dart';
part 'strings_review.dart';
part 'strings_settings.dart';
part 'strings_shell.dart';

/// Layered bilingual localization catalog for ScribeForge Desktop (issue #223).
///
/// Keeps all UI strings deterministic and independent of mutable app state so
/// widgets and tests can switch between `Locale('zh')` and `Locale('en')`
/// cleanly. Domain-specific catalogs live in `strings_*.dart` part files.
@immutable
class DesktopStrings {
  const DesktopStrings(this.locale);

  static const supportedLocales = <Locale>[Locale('zh'), Locale('en')];
  static const delegate = DesktopStringsDelegate();

  final Locale locale;
  bool get isEnglish => locale.languageCode == 'en';

  /// Helper for selecting English vs. Simplified Chinese copy concisely.
  String tr(String zh, String en) => isEnglish ? en : zh;

  static DesktopStrings of(BuildContext context) =>
      Localizations.of<DesktopStrings>(context, DesktopStrings) ??
      const DesktopStrings(Locale('zh'));

  String get books => tr('书籍', 'Library');
  String get process => tr('处理', 'Process');
  String get review => tr('复核', 'Review');
  String get candidates => tr('候选比较', 'Candidates');
  String get export => tr('导出', 'Export');
  String get safety => tr('项目安全', 'Project safety');
  String get settings => tr('设置', 'Settings');
  String get helpTooltip => tr('使用帮助', 'Help');
  String get languageToggleTooltip => tr('切换界面语言', 'Switch interface language');
  String get closeErrorTooltip => tr('关闭错误提示', 'Dismiss error');
  String get compactNavigationTooltip => tr('切换工作台页面', 'Switch workspace page');
  String get nextStepPrefix => tr('下一步：', 'Next: ');

  String actionButton(String action) {
    if (!isEnglish) {
      return switch (action) {
        'configureBackend' => '去设置',
        'initEnvironment' => '下载并配置',
        'importBook' => '去导入',
        'resumeLastProject' => '继续上次项目',
        'relinkSource' => '去关联源文件',
        'goProcess' => '去处理',
        'goReview' => '去复核',
        'goExport' => '去导出',
        _ => '',
      };
    }
    return switch (action) {
      'configureBackend' => 'Settings',
      'initEnvironment' => 'Set up OCR',
      'importBook' => 'Import book',
      'resumeLastProject' => 'Resume project',
      'relinkSource' => 'Relink source',
      'goProcess' => 'Process pages',
      'goReview' => 'Review queue',
      'goExport' => 'Export book',
      _ => '',
    };
  }
}

class DesktopStringsDelegate extends LocalizationsDelegate<DesktopStrings> {
  const DesktopStringsDelegate();

  @override
  bool isSupported(Locale locale) => DesktopStrings.supportedLocales.any(
    (item) => item.languageCode == locale.languageCode,
  );

  @override
  Future<DesktopStrings> load(Locale locale) =>
      SynchronousFuture<DesktopStrings>(
        DesktopStrings(
          DesktopStrings.supportedLocales.firstWhere(
            (item) => item.languageCode == locale.languageCode,
            orElse: () => const Locale('zh'),
          ),
        ),
      );

  @override
  bool shouldReload(DesktopStringsDelegate old) => false;
}

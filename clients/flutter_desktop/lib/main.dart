import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:pdfrx/pdfrx.dart';

import 'l10n/desktop_strings.dart';
import 'screens/unified_workspace.dart';
import 'theme/scribe_theme.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await pdfrxFlutterInitialize();
  runApp(const ScribeForgeDesktopApp());
}

class ScribeForgeDesktopApp extends StatefulWidget {
  const ScribeForgeDesktopApp({super.key});

  @override
  State<ScribeForgeDesktopApp> createState() => _ScribeForgeDesktopAppState();
}

class _ScribeForgeDesktopAppState extends State<ScribeForgeDesktopApp> {
  Locale? _locale;

  @override
  Widget build(BuildContext context) => MaterialApp(
    locale: _locale,
    title: 'ScribeForge',
    debugShowCheckedModeBanner: false,
    theme: ScribeTheme.light,
    localizationsDelegates: const <LocalizationsDelegate<dynamic>>[
      GlobalMaterialLocalizations.delegate,
      GlobalWidgetsLocalizations.delegate,
      GlobalCupertinoLocalizations.delegate,
      DesktopStrings.delegate,
    ],
    supportedLocales: DesktopStrings.supportedLocales,
    localeResolutionCallback: (deviceLocale, supportedLocales) {
      final languageCode = deviceLocale?.languageCode;
      if (languageCode == 'en') {
        return supportedLocales.firstWhere(
          (locale) => locale.languageCode == 'en',
          orElse: () => const Locale('en'),
        );
      }
      // Explicitly attach scriptCode: 'Hans' / countryCode: 'CN' so Windows
      // DirectWrite / Skia resolves Simplified Chinese glyphs (e.g. 复, 直, 页)
      // instead of falling back to Japanese CJK glyph variants.
      return const Locale.fromSubtags(
        languageCode: 'zh',
        scriptCode: 'Hans',
        countryCode: 'CN',
      );
    },
    home: UnifiedWorkspace(
      enableFirstRunTourOverlay: true,
      onLocaleChanged: (locale) => setState(() => _locale = locale),
    ),
  );
}

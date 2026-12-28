import 'dart:io';

import 'package:flutter/material.dart';

/// Shared semantic palette for the ScribeForge desktop workbench.
abstract final class ScribePalette {
  static const Color forest = Color(0xFF23594B);
  static const Color mist = Color(0xFFE4EFE9);
  static const Color canvas = Color(0xFFF4F5F0);
  static const Color paper = Color(0xFFFFFFFF);
  static const Color ink = Color(0xFF202B27);
  static const Color mutedInk = Color(0xFF515F58);
  static const Color border = Color(0xFFDCE3DC);
  static const Color success = Color(0xFF28734D);
  static const Color successSurface = Color(0xFFEAF5ED);
  static const Color amber = Color(0xFF9B5C08);
  static const Color amberSurface = Color(0xFFFFF4DF);
  static const Color info = Color(0xFF315F8C);
  static const Color infoSurface = Color(0xFFEAF2FA);

  /// Quiet neutral surfaces (metadata rows, inline measurements, skeletons).
  /// Screens must use these instead of ad-hoc `Colors.grey.shadeNN` values so
  /// every neutral in the workbench stays on the same warm-paper ramp.
  static const Color surfaceMuted = Color(0xFFF0F2ED);
  static const Color surfaceRaised = Color(0xFFFAFBF8);

  /// Neutral foreground for secondary metadata that still needs AA contrast
  /// on [paper]. Darker than a typical `grey.shade600` on purpose.
  static const Color neutralInk = Color(0xFF5C6762);

  /// Backdrop behind page imagery. Near-black, never pure black, so crops and
  /// scan edges stay readable and the surrounding chrome remains calm.
  static const Color imageBackdrop = Color(0xFF20211F);

  /// Placeholder fill while an image is missing or still decoding.
  static const Color imagePlaceholder = Color(0xFFE7EAE5);

  /// Outline drawn around the selected region on a page raster.
  static const Color selectionOutline = Color(0xFFF0C86A);

  /// Text/labels rendered on top of [imageBackdrop].
  static const Color onImage = Color(0xFFF7F8F4);

  /// Traditional vermilion seal ink for Ex-Libris & colophon accents (#318).
  static const Color sealVermilion = Color(0xFFB43C2F);

  /// Subtle warm gold highlight for active clothbound book markers (#318).
  static const Color gildedAccent = Color(0xFFF5D78E);

  /// Tasteful clothbound book cover palette for the personal bookshelf (#318).
  static const List<Color> bookClothPalette = <Color>[
    Color(0xFF2F4858),
    Color(0xFF6B3E2E),
    Color(0xFF3E5641),
    Color(0xFF534059),
    Color(0xFF7A5638),
    Color(0xFF2D5150),
  ];
}

/// Type sizes that recur outside `Theme.textTheme` (badges, dense captions).
/// Named so a reader can tell "small on purpose" from a stray number.
abstract final class ScribeType {
  static const double micro = 11;
  static const double caption = 12;
  static const double label = 13;
  static const double body = 14;
  static const double subhead = 16;
  static const double sectionTitle = 17;
  static const double headline = 18;
  static const double title = 20;
}

/// Four-point spacing rhythm for workspace layout and shared components.
abstract final class ScribeSpacing {
  static const double x05 = 2;
  static const double x1 = 4;
  static const double x15 = 6;
  static const double x2 = 8;
  static const double x25 = 10;
  static const double x3 = 12;
  static const double x35 = 14;
  static const double x4 = 16;
  static const double x5 = 20;
  static const double x6 = 24;
  static const double x7 = 28;
  static const double x8 = 32;
  static const double x10 = 40;
  static const double x12 = 48;
}

/// Semantic corner radii used by controls, cards, and grouped panels.
abstract final class ScribeRadii {
  static const double chip = 6;
  static const double control = 8;
  static const double card = 12;
  static const double panel = 16;
}

/// Responsive layout breakpoints and dialog sizing contracts (issue #223).
abstract final class ScribeBreakpoints {
  static const double minWindowWidth = 800;
  static const double minWindowHeight = 600;
  static const double compactNavWidth = 960;
  static const double narrowDialogMaxWidth = 560;
  static const double wideDialogMaxWidth = 760;
  static const double dialogMaxHeightRatio = 0.85;
}

/// Material 3 theme shared by all desktop screens and dialogs.
abstract final class ScribeTheme {
  /// Platform-native primary CJK UI font. Using a CJK-capable primary family
  /// (instead of Latin-only `Segoe UI`) prevents Windows DirectWrite/Skia from
  /// mixing Japanese glyph variants (e.g. `复`, `直`, `页`) into Simplified
  /// Chinese UI labels and OCR review panes.
  static String primaryFontFamilyFor(String operatingSystem) =>
      switch (operatingSystem) {
        'windows' => 'Microsoft YaHei UI',
        'macos' => 'PingFang SC',
        _ => 'Noto Sans CJK SC',
      };

  static String get primaryFontFamily =>
      primaryFontFamilyFor(Platform.operatingSystem);

  /// System CJK fonts tried in order, so Chinese UI text never renders as
  /// tofu or Japanese glyph fallbacks on machines whose default font lacks
  /// Simplified Chinese glyphs (#184).
  static const List<String> cjkFontFallback = <String>[
    'Microsoft YaHei UI',
    'Microsoft YaHei',
    'PingFang SC',
    'Hiragino Sans GB',
    'Noto Sans CJK SC',
    'Noto Sans SC',
    'Source Han Sans SC',
    'WenQuanYi Micro Hei',
    'Segoe UI',
    'sans-serif',
  ];

  /// High-legibility text style tuned for OCR candidate proof-reading panes.
  static TextStyle ocrReadingStyle({
    double fontSize = 15,
    FontWeight fontWeight = FontWeight.w400,
    Color color = ScribePalette.ink,
  }) => TextStyle(
    fontFamily: primaryFontFamily,
    fontFamilyFallback: cjkFontFallback,
    fontSize: fontSize,
    height: 1.68,
    letterSpacing: 0.2,
    fontWeight: fontWeight,
    color: color,
  );

  /// Monospace-leaning style with full CJK fallback for diffs, paths, and logs.
  static TextStyle monoStyle({
    double fontSize = 13,
    Color color = ScribePalette.ink,
  }) => TextStyle(
    fontFamily: Platform.isWindows ? 'Cascadia Mono' : 'Menlo',
    fontFamilyFallback: cjkFontFallback,
    fontSize: fontSize,
    height: 1.5,
    color: color,
  );

  static final ThemeData light = _buildLightTheme();

  static ThemeData _buildLightTheme() {
    final fontFamily = primaryFontFamily;
    final colorScheme =
        ColorScheme.fromSeed(
          seedColor: ScribePalette.forest,
          brightness: Brightness.light,
          surface: ScribePalette.paper,
        ).copyWith(
          primary: ScribePalette.forest,
          onPrimary: ScribePalette.paper,
          primaryContainer: ScribePalette.mist,
          onPrimaryContainer: ScribePalette.ink,
          surface: ScribePalette.paper,
          onSurface: ScribePalette.ink,
          onSurfaceVariant: ScribePalette.mutedInk,
          outline: ScribePalette.border,
          error: const Color(0xFFB3261E),
        );

    return ThemeData(
      useMaterial3: true,
      fontFamily: fontFamily,
      fontFamilyFallback: cjkFontFallback,
      colorScheme: colorScheme,
      scaffoldBackgroundColor: ScribePalette.canvas,
      dividerColor: ScribePalette.border,
      textTheme: const TextTheme(
        headlineSmall: TextStyle(
          fontSize: 26,
          height: 1.32,
          fontWeight: FontWeight.w700,
        ),
        titleLarge: TextStyle(
          fontSize: 20,
          height: 1.38,
          fontWeight: FontWeight.w600,
        ),
        titleMedium: TextStyle(
          fontSize: 16,
          height: 1.44,
          fontWeight: FontWeight.w600,
        ),
        titleSmall: TextStyle(
          fontSize: 14,
          height: 1.44,
          fontWeight: FontWeight.w600,
        ),
        bodyLarge: TextStyle(fontSize: 15, height: 1.62),
        bodyMedium: TextStyle(fontSize: 14, height: 1.56),
        bodySmall: TextStyle(
          fontSize: 13,
          height: 1.52,
          color: ScribePalette.mutedInk,
        ),
        labelLarge: TextStyle(
          fontSize: 14,
          height: 1.38,
          fontWeight: FontWeight.w600,
        ),
        labelMedium: TextStyle(
          fontSize: 13,
          height: 1.38,
          fontWeight: FontWeight.w500,
        ),
        labelSmall: TextStyle(
          fontSize: 12,
          height: 1.38,
          fontWeight: FontWeight.w500,
        ),
      ).apply(fontFamily: fontFamily, fontFamilyFallback: cjkFontFallback),
      appBarTheme: AppBarThemeData(
        backgroundColor: ScribePalette.paper,
        foregroundColor: ScribePalette.ink,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
        titleTextStyle: TextStyle(
          fontFamily: fontFamily,
          fontFamilyFallback: cjkFontFallback,
          fontSize: 16,
          fontWeight: FontWeight.w600,
          color: ScribePalette.ink,
        ),
      ),
      navigationRailTheme: NavigationRailThemeData(
        backgroundColor: ScribePalette.paper,
        indicatorColor: ScribePalette.mist,
        selectedLabelTextStyle: TextStyle(
          fontFamily: fontFamily,
          fontFamilyFallback: cjkFontFallback,
          color: ScribePalette.forest,
          fontWeight: FontWeight.w700,
          fontSize: 13,
        ),
        unselectedLabelTextStyle: TextStyle(
          fontFamily: fontFamily,
          fontFamilyFallback: cjkFontFallback,
          color: ScribePalette.mutedInk,
          fontSize: 13,
        ),
        selectedIconTheme: const IconThemeData(
          color: ScribePalette.forest,
          size: 21,
        ),
        unselectedIconTheme: const IconThemeData(
          color: ScribePalette.mutedInk,
          size: 21,
        ),
      ),
      snackBarTheme: SnackBarThemeData(
        behavior: SnackBarBehavior.floating,
        backgroundColor: ScribePalette.ink,
        contentTextStyle: TextStyle(
          fontFamily: fontFamily,
          fontFamilyFallback: cjkFontFallback,
          color: ScribePalette.paper,
          fontSize: ScribeType.body,
        ),
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.all(Radius.circular(ScribeRadii.control)),
        ),
      ),
      tooltipTheme: const TooltipThemeData(
        waitDuration: Duration(milliseconds: 500),
      ),
      listTileTheme: const ListTileThemeData(
        iconColor: ScribePalette.mutedInk,
        textColor: ScribePalette.ink,
        contentPadding: EdgeInsets.symmetric(horizontal: ScribeSpacing.x4),
        minVerticalPadding: ScribeSpacing.x2,
      ),
      expansionTileTheme: const ExpansionTileThemeData(
        iconColor: ScribePalette.mutedInk,
        collapsedIconColor: ScribePalette.mutedInk,
        textColor: ScribePalette.ink,
        collapsedTextColor: ScribePalette.ink,
      ),
      progressIndicatorTheme: const ProgressIndicatorThemeData(
        linearMinHeight: 6,
      ),
      dividerTheme: const DividerThemeData(
        color: ScribePalette.border,
        thickness: 1,
      ),
      dialogTheme: const DialogThemeData(
        backgroundColor: ScribePalette.paper,
        surfaceTintColor: Colors.transparent,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.all(Radius.circular(ScribeRadii.panel)),
        ),
      ),
      elevatedButtonTheme: ElevatedButtonThemeData(
        style: ElevatedButton.styleFrom(
          elevation: 0,
          minimumSize: const Size(44, 42),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(ScribeRadii.control),
          ),
        ),
      ),
      cardTheme: const CardThemeData(
        color: ScribePalette.paper,
        elevation: 0,
        margin: EdgeInsets.zero,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.all(Radius.circular(ScribeRadii.card)),
          side: BorderSide(color: ScribePalette.border),
        ),
      ),
      chipTheme: const ChipThemeData(
        backgroundColor: ScribePalette.surfaceMuted,
        side: BorderSide(color: ScribePalette.border),
        labelStyle: TextStyle(
          color: ScribePalette.ink,
          fontSize: ScribeType.caption,
          fontWeight: FontWeight.w500,
        ),
        padding: EdgeInsets.symmetric(
          horizontal: ScribeSpacing.x2,
          vertical: ScribeSpacing.x1,
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: ScribePalette.paper,
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(ScribeRadii.control),
          borderSide: const BorderSide(color: ScribePalette.border),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(ScribeRadii.control),
          borderSide: const BorderSide(color: ScribePalette.forest, width: 2),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(ScribeRadii.control),
          borderSide: const BorderSide(color: ScribePalette.border),
        ),
        contentPadding: const EdgeInsets.symmetric(
          horizontal: ScribeSpacing.x4,
          vertical: ScribeSpacing.x3,
        ),
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          minimumSize: const Size(44, 44),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(ScribeRadii.control),
          ),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          minimumSize: const Size(44, 44),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(ScribeRadii.control),
          ),
        ),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(
          minimumSize: const Size(44, 44),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(ScribeRadii.control),
          ),
        ),
      ),
    );
  }
}

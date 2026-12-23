import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// Automated design-token compliance guard for issue #280.
///
/// Ensures all screens and shared widgets under `lib/screens/` and
/// `lib/widgets/` consume tokens from `ScribePalette`, `ScribeType`,
/// `ScribeSpacing`, and `ScribeRadii` instead of ad-hoc visual literals.
void main() {
  List<File> collectUiFiles() {
    final files = <File>[];
    for (final dirPath in <String>['lib/screens', 'lib/widgets']) {
      final dir = Directory(dirPath);
      if (!dir.existsSync()) {
        continue;
      }
      for (final entity in dir.listSync(recursive: true)) {
        if (entity is File && entity.path.endsWith('.dart')) {
          files.add(entity);
        }
      }
    }
    files.sort((a, b) => a.path.compareTo(b.path));
    return files;
  }

  test('screens and widgets contain no hardcoded palette colors', () {
    final colorLiteral = RegExp(r'\bColor\(\s*0x[0-9A-Fa-f]+\s*\)');
    final materialColor = RegExp(r'\bColors\.(?!transparent\b)[a-zA-Z0-9_]+');
    final violations = <String>[];

    for (final file in collectUiFiles()) {
      final lines = file.readAsLinesSync();
      for (var i = 0; i < lines.length; i++) {
        final line = lines[i];
        if (colorLiteral.hasMatch(line) || materialColor.hasMatch(line)) {
          violations.add('${file.path}:${i + 1}: ${line.trim()}');
        }
      }
    }

    expect(
      violations,
      isEmpty,
      reason:
          'Use ScribePalette tokens instead of raw colors:\n'
          '${violations.join('\n')}',
    );
  });

  test('screens and widgets contain no hardcoded fontSize literals', () {
    final rawFontSize = RegExp(r'fontSize:\s*[0-9]+(?:\.[0-9]+)?\b');
    final violations = <String>[];

    for (final file in collectUiFiles()) {
      final lines = file.readAsLinesSync();
      for (var i = 0; i < lines.length; i++) {
        final line = lines[i];
        if (rawFontSize.hasMatch(line)) {
          violations.add('${file.path}:${i + 1}: ${line.trim()}');
        }
      }
    }

    expect(
      violations,
      isEmpty,
      reason:
          'Use ScribeType tokens instead of raw fontSize values:\n'
          '${violations.join('\n')}',
    );
  });

  test('screens and widgets contain no hardcoded BorderRadius literals', () {
    final rawRadius = RegExp(
      r'BorderRadius\.circular\(\s*[0-9]+(?:\.[0-9]+)?\s*\)',
    );
    final violations = <String>[];

    for (final file in collectUiFiles()) {
      final lines = file.readAsLinesSync();
      for (var i = 0; i < lines.length; i++) {
        final line = lines[i];
        if (rawRadius.hasMatch(line)) {
          violations.add('${file.path}:${i + 1}: ${line.trim()}');
        }
      }
    }

    expect(
      violations,
      isEmpty,
      reason:
          'Use ScribeRadii tokens instead of raw BorderRadius values:\n'
          '${violations.join('\n')}',
    );
  });

  test(
    'screens and widgets contain no hardcoded non-zero EdgeInsets numbers',
    () {
      final edgeInsetsExpr = RegExp(
        r'EdgeInsets\.(?:all|symmetric|only|fromLTRB)\([^)]+\)',
      );
      final rawPositiveNumber = RegExp(
        r'(?<![A-Za-z0-9_.])[1-9][0-9]*(?![A-Za-z0-9_.])',
      );
      final violations = <String>[];

      for (final file in collectUiFiles()) {
        final lines = file.readAsLinesSync();
        for (var i = 0; i < lines.length; i++) {
          final line = lines[i];
          for (final match in edgeInsetsExpr.allMatches(line)) {
            if (rawPositiveNumber.hasMatch(match.group(0)!)) {
              violations.add('${file.path}:${i + 1}: ${match.group(0)}');
            }
          }
        }
      }

      expect(
        violations,
        isEmpty,
        reason:
            'Use ScribeSpacing tokens inside EdgeInsets:\n'
            '${violations.join('\n')}',
      );
    },
  );
}

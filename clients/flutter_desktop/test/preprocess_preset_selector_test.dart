import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/preprocess_preset_catalog.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';
import 'package:scribeforge_desktop/widgets/preprocess_preset_selector.dart';

void main() {
  group('PreprocessPresetCatalog & PreprocessPresetSelector', () {
    test('resolves known presets and falls back safely for unknown values', () {
      expect(preprocessPresetOf('old-book').recommended, isTrue);
      expect(preprocessPresetOf('default').cliValue, 'default');
      expect(preprocessPresetOf('passthrough').cliValue, 'passthrough');
      expect(preprocessPresetOf('nonexistent').cliValue, 'old-book');
    });

    testWidgets('expands selected preset steps and notifies on selection', (
      WidgetTester tester,
    ) async {
      await tester.binding.setSurfaceSize(const Size(1000, 800));
      addTearDown(() => tester.binding.setSurfaceSize(null));

      var selected = 'old-book';
      await tester.pumpWidget(
        MaterialApp(
          theme: ScribeTheme.light,
          home: StatefulBuilder(
            builder: (BuildContext context, StateSetter setState) {
              return Scaffold(
                body: SingleChildScrollView(
                  padding: const EdgeInsets.all(16),
                  child: PreprocessPresetSelector(
                    selectedPreset: selected,
                    onChanged: (v) => setState(() => selected = v),
                  ),
                ),
              );
            },
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.textContaining('两阶段倾斜检测'), findsOneWidget);
      await tester.tap(find.text('电子原稿直通（passthrough）'));
      await tester.pumpAndSettle();

      expect(selected, 'passthrough');
      expect(find.textContaining('不做旋转、缩放或锐化'), findsOneWidget);
    });
  });
}

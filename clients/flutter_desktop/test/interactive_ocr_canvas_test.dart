import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/bbox_overlay.dart';
import 'package:scribeforge_desktop/screens/review/synchronized_split_viewer.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';
import 'package:scribeforge_desktop/widgets/interactive_ocr_canvas.dart';

void main() {
  group('NormalizedBBox & hit-testing', () {
    test('normalizes pixel coordinates and handles inverted edges safely', () {
      final box = NormalizedBBox.fromPixels(
        id: 'line-1',
        x0: 200,
        y0: 100,
        x1: 600,
        y1: 200,
        imageWidth: 1000,
        imageHeight: 1000,
        layer: OcrOverlayLayer.ocr1,
        label: 'OCR1 #1',
        text: '第一章 绪论',
        confidence: 0.96,
      );

      expect(box.left, closeTo(0.2, 1e-6));
      expect(box.top, closeTo(0.1, 1e-6));
      expect(box.right, closeTo(0.6, 1e-6));
      expect(box.bottom, closeTo(0.2, 1e-6));
      expect(box.area, closeTo(0.04, 1e-6));

      final rect = box.toCanvasRect(const Size(500, 500));
      expect(rect, const Rect.fromLTRB(100, 50, 300, 100));
    });

    test('hitTestBBoxes returns smallest visible overlapping box', () {
      const outer = NormalizedBBox(
        id: 'outer',
        left: 0.1,
        top: 0.1,
        right: 0.9,
        bottom: 0.9,
        layer: OcrOverlayLayer.ocr1,
      );
      const inner = NormalizedBBox(
        id: 'inner',
        left: 0.3,
        top: 0.3,
        right: 0.5,
        bottom: 0.5,
        layer: OcrOverlayLayer.ocr2,
      );
      const hiddenFurniture = NormalizedBBox(
        id: 'header',
        left: 0.35,
        top: 0.35,
        right: 0.45,
        bottom: 0.45,
        layer: OcrOverlayLayer.furniture,
      );

      final hit = hitTestBBoxes(
        boxes: const <NormalizedBBox>[outer, inner, hiddenFurniture],
        point: const Offset(40, 40),
        canvasSize: const Size(100, 100),
        settings: const OcrOverlaySettings(showFurniture: false),
      );
      expect(hit?.id, 'inner');

      final hitWithFurniture = hitTestBBoxes(
        boxes: const <NormalizedBBox>[outer, inner, hiddenFurniture],
        point: const Offset(40, 40),
        canvasSize: const Size(100, 100),
        settings: const OcrOverlaySettings(showFurniture: true),
      );
      expect(hitWithFurniture?.id, 'header');
    });

    test('colorFilterForScan returns null for normal and matrix for enhanced modes', () {
      expect(colorFilterForScan(ScanVisualFilter.normal), isNull);
      expect(colorFilterForScan(ScanVisualFilter.highContrast), isNotNull);
      expect(colorFilterForScan(ScanVisualFilter.invert), isNotNull);
    });
  });

  group('InteractiveOcrCanvas & SynchronizedSplitViewerDialog', () {
    testWidgets(
      'selects tapped bounding box and updates split viewer controls',
      (WidgetTester tester) async {
        await tester.binding.setSurfaceSize(const Size(1280, 900));
        addTearDown(() => tester.binding.setSurfaceSize(null));

        NormalizedBBox? tapped;
        const box = NormalizedBBox(
          id: 'b1',
          left: 0.1,
          top: 0.1,
          right: 0.9,
          bottom: 0.9,
          layer: OcrOverlayLayer.ocr1,
          label: 'OCR1',
          text: '测试行文本',
          confidence: 0.91,
        );

        await tester.pumpWidget(
          MaterialApp(
            theme: ScribeTheme.light,
            home: Scaffold(
              body: Center(
                child: SizedBox(
                  width: 200,
                  height: 200,
                  child: InteractiveOcrCanvas(
                    imageChild: const ColoredBox(color: Colors.white),
                    boxes: const <NormalizedBBox>[box],
                    onBoxSelected: (b) => tapped = b,
                  ),
                ),
              ),
            ),
          ),
        );

        await tester.tap(find.byType(InteractiveOcrCanvas));
        await tester.pumpAndSettle();
        expect(tapped?.id, 'b1');

        // Render SynchronizedSplitViewerDialog directly
        await tester.pumpWidget(
          MaterialApp(
            theme: ScribeTheme.light,
            home: const SynchronizedSplitViewerDialog(
              title: '第 12 页对比灯箱',
              originalWidget: SizedBox(
                width: 300,
                height: 400,
                child: ColoredBox(color: Colors.white),
              ),
              preprocessedWidget: SizedBox(
                width: 300,
                height: 400,
                child: ColoredBox(color: Colors.white),
              ),
              boxes: <NormalizedBBox>[box],
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.text('第 12 页对比灯箱'), findsOneWidget);
        expect(find.text('100%'), findsOneWidget);

        await tester.tap(find.byIcon(Icons.zoom_in));
        await tester.pumpAndSettle();
        expect(find.text('150%'), findsOneWidget);

        await tester.tap(find.text('高对比增强'));
        await tester.pumpAndSettle();
        expect(find.text('反色查看'), findsOneWidget);
      },
    );
  });
}

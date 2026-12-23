import 'package:flutter/material.dart';

import '../models/bbox_overlay.dart';
import '../theme/scribe_theme.dart';

/// Interactive page-image canvas that renders toggleable OCR 1, OCR 2,
/// active-selection, and page-furniture bounding boxes on top of a scan widget.
class InteractiveOcrCanvas extends StatelessWidget {
  const InteractiveOcrCanvas({
    super.key,
    required this.imageChild,
    required this.boxes,
    this.settings = const OcrOverlaySettings(),
    this.selectedBoxId,
    this.onBoxSelected,
  });

  final Widget imageChild;
  final List<NormalizedBBox> boxes;
  final OcrOverlaySettings settings;
  final String? selectedBoxId;
  final ValueChanged<NormalizedBBox>? onBoxSelected;

  @override
  Widget build(BuildContext context) {
    final filter = colorFilterForScan(settings.visualFilter);
    final filteredImage = filter == null
        ? imageChild
        : ColorFiltered(colorFilter: filter, child: imageChild);

    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        return GestureDetector(
          behavior: HitTestBehavior.translucent,
          onTapUp: onBoxSelected == null
              ? null
              : (TapUpDetails details) {
                  final box = context.findRenderObject() as RenderBox?;
                  if (box == null) return;
                  final hit = hitTestBBoxes(
                    boxes: boxes,
                    point: details.localPosition,
                    canvasSize: box.size,
                    settings: settings,
                  );
                  if (hit != null) {
                    onBoxSelected!(hit);
                  }
                },
          child: Stack(
            fit: StackFit.passthrough,
            children: <Widget>[
              filteredImage,
              Positioned.fill(
                child: IgnorePointer(
                  child: CustomPaint(
                    painter: OcrBoundingBoxPainter(
                      boxes: boxes,
                      settings: settings,
                      selectedBoxId: selectedBoxId,
                    ),
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

/// CustomPainter rendering color-coded OCR bounding boxes and compact tags.
class OcrBoundingBoxPainter extends CustomPainter {
  const OcrBoundingBoxPainter({
    required this.boxes,
    required this.settings,
    this.selectedBoxId,
  });

  final List<NormalizedBBox> boxes;
  final OcrOverlaySettings settings;
  final String? selectedBoxId;

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) return;
    for (final box in boxes) {
      if (!settings.isLayerVisible(box.layer)) continue;
      final rect = box.toCanvasRect(size);
      if (rect.isEmpty) continue;
      final isSelected = selectedBoxId != null && selectedBoxId == box.id;
      final strokeColor = _colorForLayer(box.layer);

      final fillPaint = Paint()
        ..color = strokeColor.withValues(alpha: isSelected ? 0.24 : 0.10)
        ..style = PaintingStyle.fill;
      final strokePaint = Paint()
        ..color = strokeColor.withValues(alpha: isSelected ? 0.98 : 0.75)
        ..style = PaintingStyle.stroke
        ..strokeWidth = isSelected ? 2.5 : 1.4;

      canvas.drawRect(rect, fillPaint);
      canvas.drawRect(rect, strokePaint);

      if (settings.showLabels && box.label.isNotEmpty) {
        _paintBadge(canvas, rect, box.label, strokeColor);
      }
    }
  }

  void _paintBadge(Canvas canvas, Rect rect, String label, Color color) {
    final tp = TextPainter(
      text: TextSpan(
        text: label,
        style: const TextStyle(
          color: ScribePalette.paper,
          fontSize: ScribeType.micro,
          fontWeight: FontWeight.w600,
        ),
      ),
      textDirection: TextDirection.ltr,
      maxLines: 1,
    )..layout(maxWidth: 160);

    final badgeRect = Rect.fromLTWH(
      rect.left,
      (rect.top - tp.height - 4).clamp(0.0, double.infinity),
      tp.width + 8,
      tp.height + 3,
    );
    canvas.drawRRect(
      RRect.fromRectAndRadius(badgeRect, const Radius.circular(3)),
      Paint()..color = color.withValues(alpha: 0.9),
    );
    tp.paint(canvas, Offset(badgeRect.left + 4, badgeRect.top + 1.5));
  }

  static Color _colorForLayer(OcrOverlayLayer layer) {
    switch (layer) {
      case OcrOverlayLayer.ocr1:
        return ScribePalette.forest;
      case OcrOverlayLayer.ocr2:
        return ScribePalette.info;
      case OcrOverlayLayer.activeSelection:
        return ScribePalette.selectionOutline;
      case OcrOverlayLayer.furniture:
        return ScribePalette.amber;
    }
  }

  @override
  bool shouldRepaint(covariant OcrBoundingBoxPainter oldDelegate) {
    return oldDelegate.boxes != boxes ||
        oldDelegate.settings != settings ||
        oldDelegate.selectedBoxId != selectedBoxId;
  }
}

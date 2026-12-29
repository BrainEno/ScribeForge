import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../models/ignore_region_models.dart';
import '../theme/scribe_theme.dart';

/// Interactive Umi-OCR / MinerU style canvas for drawing, selecting, and
/// dragging normalized ignore regions directly over a book page scan.
class IgnoreRegionCanvas extends StatefulWidget {
  const IgnoreRegionCanvas({
    super.key,
    required this.regions,
    required this.selectedRegionId,
    required this.activeCategory,
    required this.pageNumber,
    this.pageImage,
    this.aspectRatio = 0.707,
    this.onDrawRegion,
    this.onSelectRegion,
    this.onMoveRegion,
  });

  final List<VisualIgnoreRegion> regions;
  final String? selectedRegionId;
  final IgnoreRegionCategory activeCategory;
  final int pageNumber;
  final ImageProvider? pageImage;
  final double aspectRatio;
  final ValueChanged<NormalizedIgnoreRect>? onDrawRegion;
  final ValueChanged<String?>? onSelectRegion;
  final void Function(String regionId, NormalizedIgnoreRect updatedRect)?
  onMoveRegion;

  @override
  State<IgnoreRegionCanvas> createState() => _IgnoreRegionCanvasState();
}

class _IgnoreRegionCanvasState extends State<IgnoreRegionCanvas> {
  Offset? _drawStartNorm;
  Offset? _drawCurrentNorm;
  String? _draggingRegionId;
  NormalizedIgnoreRect? _draggingOriginalRect;
  Offset? _dragStartNorm;
  NormalizedIgnoreRect? _draggingPreviewRect;

  Offset _toNormalized(Offset localPosition, Size size) {
    if (size.width <= 0 || size.height <= 0) {
      return Offset.zero;
    }
    return Offset(
      (localPosition.dx / size.width).clamp(0.0, 1.0),
      (localPosition.dy / size.height).clamp(0.0, 1.0),
    );
  }

  VisualIgnoreRegion? _hitTestRegion(Offset normPoint) {
    for (int i = widget.regions.length - 1; i >= 0; i--) {
      final VisualIgnoreRegion region = widget.regions[i];
      if (region.rect.containsPoint(normPoint)) {
        return region;
      }
    }
    return null;
  }

  void _handlePanStart(DragStartDetails details, Size size) {
    final Offset norm = _toNormalized(details.localPosition, size);
    final VisualIgnoreRegion? hit = _hitTestRegion(norm);
    if (hit != null) {
      widget.onSelectRegion?.call(hit.regionId);
      setState(() {
        _draggingRegionId = hit.regionId;
        _draggingOriginalRect = hit.rect;
        _draggingPreviewRect = hit.rect;
        _dragStartNorm = norm;
        _drawStartNorm = null;
        _drawCurrentNorm = null;
      });
      return;
    }
    widget.onSelectRegion?.call(null);
    setState(() {
      _drawStartNorm = norm;
      _drawCurrentNorm = norm;
      _draggingRegionId = null;
      _draggingOriginalRect = null;
      _draggingPreviewRect = null;
      _dragStartNorm = null;
    });
  }

  void _handlePanUpdate(DragUpdateDetails details, Size size) {
    final Offset norm = _toNormalized(details.localPosition, size);
    if (_draggingRegionId != null &&
        _draggingOriginalRect != null &&
        _dragStartNorm != null) {
      final Offset delta = norm - _dragStartNorm!;
      setState(() {
        _draggingPreviewRect = _draggingOriginalRect!.translated(
          delta.dx,
          delta.dy,
        );
      });
      return;
    }
    if (_drawStartNorm != null) {
      setState(() {
        _drawCurrentNorm = norm;
      });
    }
  }

  void _handlePanEnd(DragEndDetails details) {
    if (_draggingRegionId != null && _draggingPreviewRect != null) {
      final String id = _draggingRegionId!;
      final NormalizedIgnoreRect updated = _draggingPreviewRect!;
      setState(() {
        _draggingRegionId = null;
        _draggingOriginalRect = null;
        _draggingPreviewRect = null;
        _dragStartNorm = null;
      });
      widget.onMoveRegion?.call(id, updated);
      return;
    }

    if (_drawStartNorm != null && _drawCurrentNorm != null) {
      final NormalizedIgnoreRect? drawn = NormalizedIgnoreRect.fromDragPoints(
        _drawStartNorm!,
        _drawCurrentNorm!,
      );
      setState(() {
        _drawStartNorm = null;
        _drawCurrentNorm = null;
      });
      if (drawn != null) {
        widget.onDrawRegion?.call(drawn);
      }
    }
  }

  void _handleTapUp(TapUpDetails details, Size size) {
    final Offset norm = _toNormalized(details.localPosition, size);
    final VisualIgnoreRegion? hit = _hitTestRegion(norm);
    widget.onSelectRegion?.call(hit?.regionId);
  }

  @override
  Widget build(BuildContext context) {
    final NormalizedIgnoreRect? draftRect =
        (_drawStartNorm != null && _drawCurrentNorm != null)
        ? NormalizedIgnoreRect.fromDragPoints(
            _drawStartNorm!,
            _drawCurrentNorm!,
            minSpan: 0.005,
          )
        : null;

    return Container(
      decoration: BoxDecoration(
        color: ScribePalette.imageBackdrop,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      child: Center(
        child: AspectRatio(
          aspectRatio: widget.aspectRatio,
          child: LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) {
              final Size canvasSize = constraints.biggest;
              return GestureDetector(
                key: const Key('ignore_region_canvas_gesture'),
                behavior: HitTestBehavior.opaque,
                onTapUp: (TapUpDetails d) => _handleTapUp(d, canvasSize),
                onPanStart: (DragStartDetails d) =>
                    _handlePanStart(d, canvasSize),
                onPanUpdate: (DragUpdateDetails d) =>
                    _handlePanUpdate(d, canvasSize),
                onPanEnd: _handlePanEnd,
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(ScribeRadii.chip),
                  child: Stack(
                    fit: StackFit.expand,
                    children: <Widget>[
                      if (widget.pageImage != null)
                        Image(image: widget.pageImage!, fit: BoxFit.fill)
                      else
                        _SimulatedBookPageBackground(
                          pageNumber: widget.pageNumber,
                        ),
                      CustomPaint(
                        painter: _IgnoreRegionsOverlayPainter(
                          regions: widget.regions,
                          selectedRegionId: widget.selectedRegionId,
                          draggingRegionId: _draggingRegionId,
                          draggingPreviewRect: _draggingPreviewRect,
                          draftRect: draftRect,
                          draftCategory: widget.activeCategory,
                        ),
                      ),
                    ],
                  ),
                ),
              );
            },
          ),
        ),
      ),
    );
  }
}

class _SimulatedBookPageBackground extends StatelessWidget {
  const _SimulatedBookPageBackground({required this.pageNumber});

  final int pageNumber;

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: const BoxDecoration(color: ScribePalette.surfaceRaised),
      child: CustomPaint(
        painter: _SimulatedPageTextPainter(pageNumber: pageNumber),
      ),
    );
  }
}

class _SimulatedPageTextPainter extends CustomPainter {
  const _SimulatedPageTextPainter({required this.pageNumber});

  final int pageNumber;

  @override
  void paint(Canvas canvas, Size size) {
    final Paint headerPaint = Paint()
      ..color = ScribePalette.neutralInk.withValues(alpha: 0.35);
    final Paint bodyPaint = Paint()
      ..color = ScribePalette.ink.withValues(alpha: 0.16);

    // Simulated running header line
    final double headerLeft = pageNumber.isOdd
        ? size.width * 0.56
        : size.width * 0.10;
    canvas.drawRRect(
      RRect.fromRectAndRadius(
        Rect.fromLTWH(
          headerLeft,
          size.height * 0.04,
          size.width * 0.34,
          math.max(4, size.height * 0.012),
        ),
        const Radius.circular(2),
      ),
      headerPaint,
    );

    // Simulated body text lines
    for (int i = 0; i < 16; i++) {
      final double y = size.height * (0.14 + i * 0.044);
      final double widthFactor = (i % 5 == 4) ? 0.58 : 0.78;
      canvas.drawRRect(
        RRect.fromRectAndRadius(
          Rect.fromLTWH(
            size.width * 0.11,
            y,
            size.width * widthFactor,
            math.max(3, size.height * 0.011),
          ),
          const Radius.circular(2),
        ),
        bodyPaint,
      );
    }

    // Simulated centered page number
    canvas.drawRRect(
      RRect.fromRectAndRadius(
        Rect.fromLTWH(
          size.width * 0.45,
          size.height * 0.945,
          size.width * 0.10,
          math.max(4, size.height * 0.012),
        ),
        const Radius.circular(2),
      ),
      headerPaint,
    );
  }

  @override
  bool shouldRepaint(covariant _SimulatedPageTextPainter oldDelegate) =>
      oldDelegate.pageNumber != pageNumber;
}

class _IgnoreRegionsOverlayPainter extends CustomPainter {
  const _IgnoreRegionsOverlayPainter({
    required this.regions,
    required this.selectedRegionId,
    required this.draggingRegionId,
    required this.draggingPreviewRect,
    required this.draftRect,
    required this.draftCategory,
  });

  final List<VisualIgnoreRegion> regions;
  final String? selectedRegionId;
  final String? draggingRegionId;
  final NormalizedIgnoreRect? draggingPreviewRect;
  final NormalizedIgnoreRect? draftRect;
  final IgnoreRegionCategory draftCategory;

  @override
  void paint(Canvas canvas, Size size) {
    for (final VisualIgnoreRegion region in regions) {
      final NormalizedIgnoreRect norm =
          (region.regionId == draggingRegionId && draggingPreviewRect != null)
          ? draggingPreviewRect!
          : region.rect;
      final bool isSelected = region.regionId == selectedRegionId;
      _paintRegionBox(
        canvas,
        size,
        norm: norm,
        color: region.category.accentColor,
        label: '${region.name} (${region.scope.displayLabelZh})',
        isSelected: isSelected,
        isDraft: false,
      );
    }

    if (draftRect != null) {
      _paintRegionBox(
        canvas,
        size,
        norm: draftRect!,
        color: draftCategory.accentColor,
        label: draftCategory.labelZh,
        isSelected: true,
        isDraft: true,
      );
    }
  }

  void _paintRegionBox(
    Canvas canvas,
    Size size, {
    required NormalizedIgnoreRect norm,
    required Color color,
    required String label,
    required bool isSelected,
    required bool isDraft,
  }) {
    final Rect pixelRect = Rect.fromLTRB(
      norm.x0 * size.width,
      norm.y0 * size.height,
      norm.x1 * size.width,
      norm.y1 * size.height,
    );

    final Paint fillPaint = Paint()
      ..color = color.withValues(alpha: isDraft ? 0.24 : 0.18)
      ..style = PaintingStyle.fill;
    canvas.drawRect(pixelRect, fillPaint);

    // Diagonal hatching inside the masked rectangle
    canvas.save();
    canvas.clipRect(pixelRect);
    final Paint hatchPaint = Paint()
      ..color = color.withValues(alpha: 0.30)
      ..strokeWidth = 1.0;
    const double step = 10.0;
    final double diag = pixelRect.width + pixelRect.height;
    for (double d = -pixelRect.height; d < diag; d += step) {
      canvas.drawLine(
        Offset(pixelRect.left + d, pixelRect.top),
        Offset(pixelRect.left + d + pixelRect.height, pixelRect.bottom),
        hatchPaint,
      );
    }
    canvas.restore();

    final Paint borderPaint = Paint()
      ..color = isSelected ? ScribePalette.selectionOutline : color
      ..strokeWidth = isSelected ? 2.4 : 1.6
      ..style = PaintingStyle.stroke;
    canvas.drawRect(pixelRect, borderPaint);

    if (isSelected && !isDraft) {
      final Paint handlePaint = Paint()
        ..color = ScribePalette.selectionOutline
        ..style = PaintingStyle.fill;
      const double r = 4.0;
      for (final Offset corner in <Offset>[
        pixelRect.topLeft,
        pixelRect.topRight,
        pixelRect.bottomLeft,
        pixelRect.bottomRight,
      ]) {
        canvas.drawCircle(corner, r, handlePaint);
      }
    }

    // Compact label badge
    if (pixelRect.width >= 36 && pixelRect.height >= 16) {
      final TextPainter tp = TextPainter(
        text: TextSpan(
          text: label,
          style: const TextStyle(
            color: ScribePalette.onImage,
            fontSize: ScribeType.micro,
            fontWeight: FontWeight.w600,
          ),
        ),
        maxLines: 1,
        ellipsis: '…',
        textDirection: TextDirection.ltr,
      )..layout(maxWidth: math.max(24, pixelRect.width - 8));

      final Rect badgeRect = Rect.fromLTWH(
        pixelRect.left + 2,
        pixelRect.top + 2,
        tp.width + 8,
        tp.height + 4,
      );
      canvas.drawRRect(
        RRect.fromRectAndRadius(badgeRect, const Radius.circular(3)),
        Paint()..color = color.withValues(alpha: 0.88),
      );
      tp.paint(canvas, Offset(badgeRect.left + 4, badgeRect.top + 2));
    }
  }

  @override
  bool shouldRepaint(covariant _IgnoreRegionsOverlayPainter oldDelegate) {
    return oldDelegate.regions != regions ||
        oldDelegate.selectedRegionId != selectedRegionId ||
        oldDelegate.draggingRegionId != draggingRegionId ||
        oldDelegate.draggingPreviewRect != draggingPreviewRect ||
        oldDelegate.draftRect != draftRect ||
        oldDelegate.draftCategory != draftCategory;
  }
}

import 'dart:ui';

import 'package:flutter/foundation.dart';

/// Which OCR source or highlight layer produced a bounding box.
enum OcrOverlayLayer { ocr1, ocr2, activeSelection, furniture }

/// Visual enhancement filters for inspecting faded or low-contrast aged scans.
enum ScanVisualFilter { normal, highContrast, invert }

/// One normalized (0.0–1.0) bounding box on a scanned page raster.
@immutable
class NormalizedBBox {
  const NormalizedBBox({
    required this.id,
    required this.left,
    required this.top,
    required this.right,
    required this.bottom,
    required this.layer,
    this.label = '',
    this.text = '',
    this.confidence,
  });

  final String id;
  final double left;
  final double top;
  final double right;
  final double bottom;
  final OcrOverlayLayer layer;
  final String label;
  final String text;
  final double? confidence;

  /// Build from pixel coordinates `[x0, y0, x1, y1]` and image dimensions.
  factory NormalizedBBox.fromPixels({
    required String id,
    required double x0,
    required double y0,
    required double x1,
    required double y1,
    required double imageWidth,
    required double imageHeight,
    required OcrOverlayLayer layer,
    String label = '',
    String text = '',
    double? confidence,
  }) {
    final safeW = imageWidth > 0 ? imageWidth : 1.0;
    final safeH = imageHeight > 0 ? imageHeight : 1.0;
    final normL = (x0 / safeW).clamp(0.0, 1.0);
    final normT = (y0 / safeH).clamp(0.0, 1.0);
    final normR = (x1 / safeW).clamp(0.0, 1.0);
    final normB = (y1 / safeH).clamp(0.0, 1.0);
    return NormalizedBBox(
      id: id,
      left: normL < normR ? normL : normR,
      top: normT < normB ? normT : normB,
      right: normR > normL ? normR : normL,
      bottom: normB > normT ? normB : normT,
      layer: layer,
      label: label,
      text: text,
      confidence: confidence,
    );
  }

  /// Convert normalized coordinates into a [Rect] inside [canvasSize].
  Rect toCanvasRect(Size canvasSize) {
    return Rect.fromLTRB(
      left * canvasSize.width,
      top * canvasSize.height,
      right * canvasSize.width,
      bottom * canvasSize.height,
    );
  }

  double get area =>
      ((right - left).clamp(0.0, 1.0)) * ((bottom - top).clamp(0.0, 1.0));

  bool containsPoint(Offset point, Size canvasSize) {
    return toCanvasRect(canvasSize).contains(point);
  }
}

/// Overlay visibility & filter configuration for [InteractiveOcrCanvas].
@immutable
class OcrOverlaySettings {
  const OcrOverlaySettings({
    this.showOcr1 = true,
    this.showOcr2 = true,
    this.showActiveSelection = true,
    this.showFurniture = false,
    this.showLabels = true,
    this.visualFilter = ScanVisualFilter.normal,
  });

  final bool showOcr1;
  final bool showOcr2;
  final bool showActiveSelection;
  final bool showFurniture;
  final bool showLabels;
  final ScanVisualFilter visualFilter;

  bool isLayerVisible(OcrOverlayLayer layer) {
    switch (layer) {
      case OcrOverlayLayer.ocr1:
        return showOcr1;
      case OcrOverlayLayer.ocr2:
        return showOcr2;
      case OcrOverlayLayer.activeSelection:
        return showActiveSelection;
      case OcrOverlayLayer.furniture:
        return showFurniture;
    }
  }

  OcrOverlaySettings copyWith({
    bool? showOcr1,
    bool? showOcr2,
    bool? showActiveSelection,
    bool? showFurniture,
    bool? showLabels,
    ScanVisualFilter? visualFilter,
  }) {
    return OcrOverlaySettings(
      showOcr1: showOcr1 ?? this.showOcr1,
      showOcr2: showOcr2 ?? this.showOcr2,
      showActiveSelection: showActiveSelection ?? this.showActiveSelection,
      showFurniture: showFurniture ?? this.showFurniture,
      showLabels: showLabels ?? this.showLabels,
      visualFilter: visualFilter ?? this.visualFilter,
    );
  }
}

/// Hit-test helper selecting the smallest visible bounding box containing [point].
NormalizedBBox? hitTestBBoxes({
  required List<NormalizedBBox> boxes,
  required Offset point,
  required Size canvasSize,
  required OcrOverlaySettings settings,
}) {
  NormalizedBBox? best;
  for (final box in boxes) {
    if (!settings.isLayerVisible(box.layer)) continue;
    if (!box.containsPoint(point, canvasSize)) continue;
    if (best == null || box.area < best.area) {
      best = box;
    }
  }
  return best;
}

/// Color-matrix helper for [ScanVisualFilter] on aged/faded scans.
ColorFilter? colorFilterForScan(ScanVisualFilter filter) {
  switch (filter) {
    case ScanVisualFilter.normal:
      return null;
    case ScanVisualFilter.highContrast:
      // Boost contrast by 1.45x around mid-grey for faint pencil/aged ink.
      const double c = 1.45;
      const double t = 128.0 * (1.0 - c);
      return const ColorFilter.matrix(<double>[
        c,
        0,
        0,
        0,
        t,
        0,
        c,
        0,
        0,
        t,
        0,
        0,
        c,
        0,
        t,
        0,
        0,
        0,
        1,
        0,
      ]);
    case ScanVisualFilter.invert:
      return const ColorFilter.matrix(<double>[
        -1,
        0,
        0,
        0,
        255,
        0,
        -1,
        0,
        0,
        255,
        0,
        0,
        -1,
        0,
        255,
        0,
        0,
        0,
        1,
        0,
      ]);
  }
}

import 'dart:convert';

import 'package:flutter/foundation.dart';

/// UI density presets for desktop proofreading sessions.
enum WorkspaceDensity { compact, comfortable, spacious }

/// User-customizable reading typography & workbench ergonomics preferences.
@immutable
class WorkspacePreferences {
  const WorkspacePreferences({
    this.ocrReadingFontSize = 15.0,
    this.ocrLineHeight = 1.65,
    this.density = WorkspaceDensity.comfortable,
    this.preferredMirrorId = 'tsinghua',
    this.defaultPreprocessPreset = 'old-book',
    this.autoAdvanceAfterDecision = true,
    this.syncSplitViewerByDefault = true,
    this.showBBoxOverlayByDefault = true,
  });

  final double ocrReadingFontSize; // 13.0 .. 22.0
  final double ocrLineHeight; // 1.35 .. 2.0
  final WorkspaceDensity density;
  final String preferredMirrorId;
  final String defaultPreprocessPreset;
  final bool autoAdvanceAfterDecision;
  final bool syncSplitViewerByDefault;
  final bool showBBoxOverlayByDefault;

  static const double minFontSize = 13.0;
  static const double maxFontSize = 22.0;

  double get cardPadding {
    switch (density) {
      case WorkspaceDensity.compact:
        return 10;
      case WorkspaceDensity.comfortable:
        return 16;
      case WorkspaceDensity.spacious:
        return 22;
    }
  }

  WorkspacePreferences copyWith({
    double? ocrReadingFontSize,
    double? ocrLineHeight,
    WorkspaceDensity? density,
    String? preferredMirrorId,
    String? defaultPreprocessPreset,
    bool? autoAdvanceAfterDecision,
    bool? syncSplitViewerByDefault,
    bool? showBBoxOverlayByDefault,
  }) {
    return WorkspacePreferences(
      ocrReadingFontSize: (ocrReadingFontSize ?? this.ocrReadingFontSize).clamp(
        minFontSize,
        maxFontSize,
      ),
      ocrLineHeight: (ocrLineHeight ?? this.ocrLineHeight).clamp(1.35, 2.0),
      density: density ?? this.density,
      preferredMirrorId: preferredMirrorId ?? this.preferredMirrorId,
      defaultPreprocessPreset:
          defaultPreprocessPreset ?? this.defaultPreprocessPreset,
      autoAdvanceAfterDecision:
          autoAdvanceAfterDecision ?? this.autoAdvanceAfterDecision,
      syncSplitViewerByDefault:
          syncSplitViewerByDefault ?? this.syncSplitViewerByDefault,
      showBBoxOverlayByDefault:
          showBBoxOverlayByDefault ?? this.showBBoxOverlayByDefault,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    'ocr_reading_font_size': ocrReadingFontSize,
    'ocr_line_height': ocrLineHeight,
    'density': density.name,
    'preferred_mirror_id': preferredMirrorId,
    'default_preprocess_preset': defaultPreprocessPreset,
    'auto_advance_after_decision': autoAdvanceAfterDecision,
    'sync_split_viewer_by_default': syncSplitViewerByDefault,
    'show_bbox_overlay_by_default': showBBoxOverlayByDefault,
  };

  factory WorkspacePreferences.fromJson(Map<String, dynamic> json) {
    final rawDensity = json['density'] as String?;
    final density = WorkspaceDensity.values.firstWhere(
      (d) => d.name == rawDensity,
      orElse: () => WorkspaceDensity.comfortable,
    );
    return WorkspacePreferences(
      ocrReadingFontSize:
          ((json['ocr_reading_font_size'] as num?)?.toDouble() ?? 15.0).clamp(
            minFontSize,
            maxFontSize,
          ),
      ocrLineHeight: ((json['ocr_line_height'] as num?)?.toDouble() ?? 1.65)
          .clamp(1.35, 2.0),
      density: density,
      preferredMirrorId: (json['preferred_mirror_id'] as String?) ?? 'tsinghua',
      defaultPreprocessPreset:
          (json['default_preprocess_preset'] as String?) ?? 'old-book',
      autoAdvanceAfterDecision:
          (json['auto_advance_after_decision'] as bool?) ?? true,
      syncSplitViewerByDefault:
          (json['sync_split_viewer_by_default'] as bool?) ?? true,
      showBBoxOverlayByDefault:
          (json['show_bbox_overlay_by_default'] as bool?) ?? true,
    );
  }

  String encodeJson() => jsonEncode(toJson());

  static WorkspacePreferences decodeJson(String raw) {
    try {
      final decoded = jsonDecode(raw);
      if (decoded is Map<String, dynamic>) {
        return WorkspacePreferences.fromJson(decoded);
      }
      if (decoded is Map) {
        return WorkspacePreferences.fromJson(
          decoded.map((k, v) => MapEntry(k.toString(), v)),
        );
      }
    } catch (_) {
      // Fall back to defaults on corrupted preference JSON.
    }
    return const WorkspacePreferences();
  }
}

/// Reactive controller holding live [WorkspacePreferences].
class WorkspacePreferencesController extends ChangeNotifier {
  WorkspacePreferencesController([
    WorkspacePreferences initial = const WorkspacePreferences(),
  ]) : _value = initial;

  WorkspacePreferences _value;

  WorkspacePreferences get value => _value;

  void update(WorkspacePreferences next) {
    _value = next;
    notifyListeners();
  }

  void increaseFontSize() {
    update(_value.copyWith(ocrReadingFontSize: _value.ocrReadingFontSize + 1));
  }

  void decreaseFontSize() {
    update(_value.copyWith(ocrReadingFontSize: _value.ocrReadingFontSize - 1));
  }

  void resetDefaults() {
    update(const WorkspacePreferences());
  }
}

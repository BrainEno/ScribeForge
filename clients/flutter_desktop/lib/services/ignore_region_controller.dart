import 'dart:collection';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';

import '../models/ignore_region_models.dart';

/// Safety thresholds aligned with Python backend:
/// - Warning when masked area exceeds 35% of the page.
/// - Hard refusal ceiling when masked area exceeds 60% of the page.
const double kIgnoreAreaWarningRatio = 0.35;
const double kIgnoreAreaHardCeilingRatio = 0.60;

/// Stateful controller for the Visual Ignore Regions Studio (#321).
///
/// Manages normalized ignore regions, odd/even page navigation, preset
/// application, area safety checks, and full undo/redo history.
class IgnoreRegionController extends ChangeNotifier {
  IgnoreRegionController({
    List<VisualIgnoreRegion>? initialRegions,
    int totalPages = 10,
    int initialPageIndex = 0,
  }) : _regions = List<VisualIgnoreRegion>.from(
         initialRegions ?? const <VisualIgnoreRegion>[],
       ),
       _totalPages = math.max(1, totalPages),
       _currentPageIndex = initialPageIndex.clamp(
         0,
         math.max(1, totalPages) - 1,
       );

  final List<List<VisualIgnoreRegion>> _undoStack =
      <List<VisualIgnoreRegion>>[];
  final List<List<VisualIgnoreRegion>> _redoStack =
      <List<VisualIgnoreRegion>>[];

  List<VisualIgnoreRegion> _regions;
  String? _selectedRegionId;
  IgnoreRegionCategory _activeCategory = IgnoreRegionCategory.header;
  PageScopeKind _activeScopeKind = PageScopeKind.all;
  IgnoreMaskFillMode _activeFillMode = IgnoreMaskFillMode.paperTone;
  int _currentPageIndex;
  int _totalPages;
  int _idSequence = 1;

  UnmodifiableListView<VisualIgnoreRegion> get regions =>
      UnmodifiableListView<VisualIgnoreRegion>(_regions);

  String? get selectedRegionId => _selectedRegionId;
  IgnoreRegionCategory get activeCategory => _activeCategory;
  PageScopeKind get activeScopeKind => _activeScopeKind;
  IgnoreMaskFillMode get activeFillMode => _activeFillMode;
  int get currentPageIndex => _currentPageIndex;
  int get currentPageNumber => _currentPageIndex + 1;
  int get totalPages => _totalPages;
  bool get canUndo => _undoStack.isNotEmpty;
  bool get canRedo => _redoStack.isNotEmpty;

  VisualIgnoreRegion? get selectedRegion {
    if (_selectedRegionId == null) {
      return null;
    }
    for (final VisualIgnoreRegion region in _regions) {
      if (region.regionId == _selectedRegionId) {
        return region;
      }
    }
    return null;
  }

  /// Regions that apply to [currentPageIndex] (including disabled ones if
  /// [includeDisabled] is true so users can see them muted in the inspector).
  List<VisualIgnoreRegion> regionsForPage(
    int pageIndex, {
    bool includeDisabled = false,
  }) {
    return _regions
        .where(
          (VisualIgnoreRegion r) =>
              (includeDisabled || r.enabled) &&
              r.scope.matchesPage(pageIndex, totalPages: _totalPages),
        )
        .toList(growable: false);
  }

  List<VisualIgnoreRegion> get activeRegionsOnCurrentPage =>
      regionsForPage(_currentPageIndex);

  /// Conservative upper-bound estimate of masked area ratio on the current
  /// page (sum of enabled region areas clamped to `[0.0, 1.0]`).
  double get maskedAreaRatioOnCurrentPage {
    double sum = 0.0;
    for (final VisualIgnoreRegion region in activeRegionsOnCurrentPage) {
      sum += region.rect.area;
    }
    return sum.clamp(0.0, 1.0);
  }

  bool get isCurrentPageAreaWarning =>
      maskedAreaRatioOnCurrentPage > kIgnoreAreaWarningRatio;

  bool get isCurrentPageOverSafetyCeiling =>
      maskedAreaRatioOnCurrentPage > kIgnoreAreaHardCeilingRatio;

  void setTotalPages(int totalPages) {
    final int clamped = math.max(1, totalPages);
    if (clamped == _totalPages) {
      return;
    }
    _totalPages = clamped;
    _currentPageIndex = _currentPageIndex.clamp(0, _totalPages - 1);
    notifyListeners();
  }

  void setCurrentPageIndex(int pageIndex) {
    final int clamped = pageIndex.clamp(0, _totalPages - 1);
    if (clamped == _currentPageIndex) {
      return;
    }
    _currentPageIndex = clamped;
    notifyListeners();
  }

  void nextPage() => setCurrentPageIndex(_currentPageIndex + 1);

  void previousPage() => setCurrentPageIndex(_currentPageIndex - 1);

  void setActiveCategory(IgnoreRegionCategory category) {
    if (_activeCategory == category) {
      return;
    }
    _activeCategory = category;
    notifyListeners();
  }

  void setActiveScopeKind(PageScopeKind scopeKind) {
    if (_activeScopeKind == scopeKind) {
      return;
    }
    _activeScopeKind = scopeKind;
    notifyListeners();
  }

  void setActiveFillMode(IgnoreMaskFillMode fillMode) {
    if (_activeFillMode == fillMode) {
      return;
    }
    _activeFillMode = fillMode;
    notifyListeners();
  }

  void selectRegion(String? regionId) {
    if (_selectedRegionId == regionId) {
      return;
    }
    _selectedRegionId = regionId;
    notifyListeners();
  }

  void _pushUndoSnapshot() {
    _undoStack.add(List<VisualIgnoreRegion>.from(_regions));
    if (_undoStack.length > 50) {
      _undoStack.removeAt(0);
    }
    _redoStack.clear();
  }

  String _nextRegionId() {
    final String id = 'ui_reg_${_idSequence++}';
    return id;
  }

  /// Adds a newly drawn normalized rectangle using the current toolbar state.
  VisualIgnoreRegion addDrawnRect(
    NormalizedIgnoreRect rect, {
    String? customName,
  }) {
    _pushUndoSnapshot();
    final int existingOfKind = _regions
        .where((VisualIgnoreRegion r) => r.category == _activeCategory)
        .length;
    final String label =
        customName ?? '${_activeCategory.labelZh} #${existingOfKind + 1}';
    final VisualIgnoreRegion created = VisualIgnoreRegion(
      regionId: _nextRegionId(),
      name: label,
      category: _activeCategory,
      rect: rect,
      scope: IgnorePageScope(kind: _activeScopeKind),
      fillMode: _activeFillMode,
      source: 'manual',
    );
    _regions = <VisualIgnoreRegion>[..._regions, created];
    _selectedRegionId = created.regionId;
    notifyListeners();
    return created;
  }

  void upsertRegion(VisualIgnoreRegion region) {
    _pushUndoSnapshot();
    final int idx = _regions.indexWhere(
      (VisualIgnoreRegion r) => r.regionId == region.regionId,
    );
    final List<VisualIgnoreRegion> next = List<VisualIgnoreRegion>.from(
      _regions,
    );
    if (idx >= 0) {
      next[idx] = region;
    } else {
      next.add(region);
    }
    _regions = next;
    _selectedRegionId = region.regionId;
    notifyListeners();
  }

  void updateRegionRect(String regionId, NormalizedIgnoreRect rect) {
    final int idx = _regions.indexWhere(
      (VisualIgnoreRegion r) => r.regionId == regionId,
    );
    if (idx < 0 || _regions[idx].rect == rect) {
      return;
    }
    _pushUndoSnapshot();
    final List<VisualIgnoreRegion> next = List<VisualIgnoreRegion>.from(
      _regions,
    );
    next[idx] = next[idx].copyWith(rect: rect);
    _regions = next;
    notifyListeners();
  }

  void toggleRegionEnabled(String regionId) {
    final int idx = _regions.indexWhere(
      (VisualIgnoreRegion r) => r.regionId == regionId,
    );
    if (idx < 0) {
      return;
    }
    _pushUndoSnapshot();
    final List<VisualIgnoreRegion> next = List<VisualIgnoreRegion>.from(
      _regions,
    );
    next[idx] = next[idx].copyWith(enabled: !next[idx].enabled);
    _regions = next;
    notifyListeners();
  }

  void updateRegionScope(String regionId, IgnorePageScope scope) {
    final int idx = _regions.indexWhere(
      (VisualIgnoreRegion r) => r.regionId == regionId,
    );
    if (idx < 0) {
      return;
    }
    _pushUndoSnapshot();
    final List<VisualIgnoreRegion> next = List<VisualIgnoreRegion>.from(
      _regions,
    );
    next[idx] = next[idx].copyWith(scope: scope);
    _regions = next;
    notifyListeners();
  }

  void removeRegion(String regionId) {
    final bool exists = _regions.any(
      (VisualIgnoreRegion r) => r.regionId == regionId,
    );
    if (!exists) {
      return;
    }
    _pushUndoSnapshot();
    _regions = _regions
        .where((VisualIgnoreRegion r) => r.regionId != regionId)
        .toList();
    if (_selectedRegionId == regionId) {
      _selectedRegionId = _regions.isEmpty ? null : _regions.last.regionId;
    }
    notifyListeners();
  }

  void applyPreset(IgnoreRegionPreset preset, {bool replaceExisting = false}) {
    _pushUndoSnapshot();
    if (replaceExisting) {
      _regions = List<VisualIgnoreRegion>.from(preset.regions);
    } else {
      final Map<String, VisualIgnoreRegion> byId = <String, VisualIgnoreRegion>{
        for (final VisualIgnoreRegion r in _regions) r.regionId: r,
      };
      for (final VisualIgnoreRegion r in preset.regions) {
        byId[r.regionId] = r;
      }
      _regions = byId.values.toList();
    }
    if (preset.regions.isNotEmpty) {
      _selectedRegionId = preset.regions.first.regionId;
    }
    notifyListeners();
  }

  void clearAllRegions() {
    if (_regions.isEmpty) {
      return;
    }
    _pushUndoSnapshot();
    _regions = <VisualIgnoreRegion>[];
    _selectedRegionId = null;
    notifyListeners();
  }

  void undo() {
    if (_undoStack.isEmpty) {
      return;
    }
    _redoStack.add(List<VisualIgnoreRegion>.from(_regions));
    _regions = _undoStack.removeLast();
    if (_selectedRegionId != null &&
        !_regions.any(
          (VisualIgnoreRegion r) => r.regionId == _selectedRegionId,
        )) {
      _selectedRegionId = _regions.isEmpty ? null : _regions.last.regionId;
    }
    notifyListeners();
  }

  void redo() {
    if (_redoStack.isEmpty) {
      return;
    }
    _undoStack.add(List<VisualIgnoreRegion>.from(_regions));
    _regions = _redoStack.removeLast();
    notifyListeners();
  }

  List<Map<String, dynamic>> toJsonList() =>
      _regions.map((VisualIgnoreRegion r) => r.toJson()).toList();

  void loadFromJsonList(List<dynamic> rawList) {
    _pushUndoSnapshot();
    _regions = rawList
        .map(
          (dynamic item) =>
              VisualIgnoreRegion.fromJson(item as Map<String, dynamic>),
        )
        .toList();
    _selectedRegionId = _regions.isEmpty ? null : _regions.first.regionId;
    notifyListeners();
  }

  void replaceRegions(List<VisualIgnoreRegion> nextRegions) {
    _pushUndoSnapshot();
    _regions = List<VisualIgnoreRegion>.from(nextRegions);
    _selectedRegionId = _regions.isEmpty ? null : _regions.first.regionId;
    notifyListeners();
  }
}

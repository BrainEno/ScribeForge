import 'package:flutter/foundation.dart';

import '../models/batch_review_session.dart';

/// Stateful controller powering the 300–600 page batch proofreading workbench.
///
/// Manages:
/// - Multi-select item sets (toggle, select visible, select range, clear).
/// - Smart triage preset filters & live preset counts.
/// - Auditable dry-run batch decision plans (accept OCR 1 / OCR 2 / VLM / custom).
/// - Plain-text & regex batch find-and-replace with selective apply.
/// - Multi-step bounded undo/redo stack.
/// - Page bookmarks with optional notes.
/// - Session velocity & ETA telemetry + page-level heatmap buckets.
class BatchReviewController extends ChangeNotifier {
  BatchReviewController({
    List<BatchReviewEntry> initialItems = const <BatchReviewEntry>[],
    int totalPages = 0,
    int maxUndoDepth = 50,
    DateTime Function()? clock,
  }) : _items = List<BatchReviewEntry>.of(initialItems),
       _totalPages = totalPages,
       _maxUndoDepth = maxUndoDepth < 1 ? 1 : maxUndoDepth,
       _clock = clock ?? DateTime.now {
    _sessionStartedAt = _clock();
  }

  final int _maxUndoDepth;
  final DateTime Function() _clock;
  late DateTime _sessionStartedAt;

  List<BatchReviewEntry> _items;
  int _totalPages;
  BatchReviewFilter _filter = const BatchReviewFilter();
  final Set<String> _selectedKeys = <String>{};
  final List<BatchMutationPlan> _undoStack = <BatchMutationPlan>[];
  final List<BatchMutationPlan> _redoStack = <BatchMutationPlan>[];
  int _sessionResolvedDelta = 0;

  List<BatchReviewEntry> get allItems =>
      List<BatchReviewEntry>.unmodifiable(_items);
  int get totalPages => _totalPages;
  BatchReviewFilter get filter => _filter;
  Set<String> get selectedKeys => Set<String>.unmodifiable(_selectedKeys);
  int get selectedCount => _selectedKeys.length;
  bool get canUndo => _undoStack.isNotEmpty;
  bool get canRedo => _redoStack.isNotEmpty;
  int get undoDepth => _undoStack.length;
  int get redoDepth => _redoStack.length;
  String? get nextUndoLabel =>
      _undoStack.isEmpty ? null : _undoStack.last.label;
  String? get nextRedoLabel =>
      _redoStack.isEmpty ? null : _redoStack.last.label;

  /// Replace the loaded queue items (e.g. after refreshing from backend).
  void replaceItems(List<BatchReviewEntry> items, {int? totalPages}) {
    _items = List<BatchReviewEntry>.of(items);
    if (totalPages != null) {
      _totalPages = totalPages;
    }
    final validKeys = _items.map((e) => e.itemKey).toSet();
    _selectedKeys.removeWhere((key) => !validKeys.contains(key));
    notifyListeners();
  }

  /// Items matching the active filter criteria in reading order.
  List<BatchReviewEntry> get visibleItems =>
      _items.where(_filter.matches).toList(growable: false);

  /// Live counts for every triage preset chip.
  Map<BatchTriagePreset, int> get triagePresetCounts {
    final counts = <BatchTriagePreset, int>{
      for (final p in BatchTriagePreset.values) p: 0,
    };
    counts[BatchTriagePreset.all] = _items.length;
    for (final item in _items) {
      if (item.riskLevel == 'high') {
        counts[BatchTriagePreset.highRisk] =
            counts[BatchTriagePreset.highRisk]! + 1;
      }
      if (item.isMultilineGroup) {
        counts[BatchTriagePreset.multilineMismatch] =
            counts[BatchTriagePreset.multilineMismatch]! + 1;
      }
      if (item.isPunctuationOnlyDiff) {
        counts[BatchTriagePreset.punctuationOnly] =
            counts[BatchTriagePreset.punctuationOnly]! + 1;
      }
      if (item.confidence < 0.75) {
        counts[BatchTriagePreset.lowConfidence] =
            counts[BatchTriagePreset.lowConfidence]! + 1;
      }
      if (item.isBookmarked) {
        counts[BatchTriagePreset.bookmarked] =
            counts[BatchTriagePreset.bookmarked]! + 1;
      }
    }
    return counts;
  }

  void updateFilter(BatchReviewFilter next) {
    _filter = next;
    notifyListeners();
  }

  void selectPreset(BatchTriagePreset preset) {
    _filter = _filter.copyWith(preset: preset);
    notifyListeners();
  }

  void toggleSelection(String itemKey) {
    if (_selectedKeys.contains(itemKey)) {
      _selectedKeys.remove(itemKey);
    } else {
      _selectedKeys.add(itemKey);
    }
    notifyListeners();
  }

  void selectAllVisible() {
    for (final item in visibleItems) {
      _selectedKeys.add(item.itemKey);
    }
    notifyListeners();
  }

  void clearSelection() {
    if (_selectedKeys.isEmpty) return;
    _selectedKeys.clear();
    notifyListeners();
  }

  void toggleBookmark(String itemKey, {String? note}) {
    final idx = _items.indexWhere((e) => e.itemKey == itemKey);
    if (idx < 0) return;
    final current = _items[idx];
    final nextBookmarked = !current.isBookmarked;
    _items[idx] = current.copyWith(
      isBookmarked: nextBookmarked,
      bookmarkNote: nextBookmarked ? (note ?? current.bookmarkNote) : '',
    );
    notifyListeners();
  }

  /// Build an auditable dry-run plan for [action] across [targetKeys]
  /// (defaults to the current selection).
  BatchMutationPlan buildPlan({
    required BatchDecisionAction action,
    Set<String>? targetKeys,
    String? customText,
    String? label,
  }) {
    final keys = targetKeys ?? _selectedKeys;
    final changes = <BatchMutationChange>[];
    for (final item in _items) {
      if (!keys.contains(item.itemKey)) continue;
      switch (action) {
        case BatchDecisionAction.acceptOcr1:
          if (item.ocr1Text == null || item.ocr1Text!.trim().isEmpty) {
            changes.add(
              BatchMutationChange(
                itemKey: item.itemKey,
                pageNumber: item.pageNumber,
                beforeText: item.currentDraft,
                afterText: item.currentDraft,
                beforeResolved: item.isResolved,
                afterResolved: item.isResolved,
                skippedReason: 'OCR 1 候选为空',
              ),
            );
          } else {
            changes.add(
              BatchMutationChange(
                itemKey: item.itemKey,
                pageNumber: item.pageNumber,
                beforeText: item.currentDraft,
                afterText: item.ocr1Text,
                beforeResolved: item.isResolved,
                afterResolved: true,
              ),
            );
          }
        case BatchDecisionAction.acceptOcr2:
          if (item.ocr2Text == null || item.ocr2Text!.trim().isEmpty) {
            changes.add(
              BatchMutationChange(
                itemKey: item.itemKey,
                pageNumber: item.pageNumber,
                beforeText: item.currentDraft,
                afterText: item.currentDraft,
                beforeResolved: item.isResolved,
                afterResolved: item.isResolved,
                skippedReason: 'OCR 2 候选为空',
              ),
            );
          } else {
            changes.add(
              BatchMutationChange(
                itemKey: item.itemKey,
                pageNumber: item.pageNumber,
                beforeText: item.currentDraft,
                afterText: item.ocr2Text,
                beforeResolved: item.isResolved,
                afterResolved: true,
              ),
            );
          }
        case BatchDecisionAction.acceptVlm:
          if (item.vlmText == null || item.vlmText!.trim().isEmpty) {
            changes.add(
              BatchMutationChange(
                itemKey: item.itemKey,
                pageNumber: item.pageNumber,
                beforeText: item.currentDraft,
                afterText: item.currentDraft,
                beforeResolved: item.isResolved,
                afterResolved: item.isResolved,
                skippedReason: '无 VLM 建议文本',
              ),
            );
          } else {
            changes.add(
              BatchMutationChange(
                itemKey: item.itemKey,
                pageNumber: item.pageNumber,
                beforeText: item.currentDraft,
                afterText: item.vlmText,
                beforeResolved: item.isResolved,
                afterResolved: true,
              ),
            );
          }
        case BatchDecisionAction.setCustomText:
          changes.add(
            BatchMutationChange(
              itemKey: item.itemKey,
              pageNumber: item.pageNumber,
              beforeText: item.currentDraft,
              afterText: customText ?? '',
              beforeResolved: item.isResolved,
              afterResolved: true,
            ),
          );
        case BatchDecisionAction.defer:
          changes.add(
            BatchMutationChange(
              itemKey: item.itemKey,
              pageNumber: item.pageNumber,
              beforeText: item.currentDraft,
              afterText: item.currentDraft,
              beforeResolved: item.isResolved,
              afterResolved: false,
            ),
          );
      }
    }
    return BatchMutationPlan(
      action: action,
      label: label ?? _defaultLabel(action, changes.length),
      changes: List<BatchMutationChange>.unmodifiable(changes),
    );
  }

  /// Apply a previously previewed [plan] and push it onto the undo stack.
  int applyPlan(BatchMutationPlan plan) {
    if (plan.appliedCount == 0) return 0;
    final byKey = <String, BatchMutationChange>{
      for (final c in plan.changes)
        if (!c.isSkipped) c.itemKey: c,
    };
    var newlyResolved = 0;
    for (var i = 0; i < _items.length; i++) {
      final change = byKey[_items[i].itemKey];
      if (change == null) continue;
      if (!_items[i].isResolved && change.afterResolved) {
        newlyResolved++;
      }
      _items[i] = _items[i].copyWith(
        currentDraft: change.afterText,
        clearCurrentDraft: change.afterText == null,
        isResolved: change.afterResolved,
      );
    }
    _sessionResolvedDelta += newlyResolved;
    _undoStack.add(plan);
    if (_undoStack.length > _maxUndoDepth) {
      _undoStack.removeAt(0);
    }
    _redoStack.clear();
    notifyListeners();
    return byKey.length;
  }

  /// Preview plain-text or regex find-and-replace across items.
  BatchFindReplacePreview previewFindReplace(BatchFindReplaceQuery query) {
    final regex = query.compile();
    final hits = <BatchFindReplaceHit>[];
    for (final item in _items) {
      if (query.unresolvedOnly && item.isResolved) continue;
      final source = item.effectiveText;
      if (source.isEmpty) continue;
      final matches = regex.allMatches(source).toList(growable: false);
      if (matches.isEmpty) continue;
      final after = query.useRegex
          ? source.replaceAllMapped(
              regex,
              (m) => _expandReplacement(query.replacement, m),
            )
          : source.replaceAll(regex, query.replacement);
      if (after != source) {
        hits.add(
          BatchFindReplaceHit(
            itemKey: item.itemKey,
            pageNumber: item.pageNumber,
            beforeText: source,
            afterText: after,
            matchCount: matches.length,
          ),
        );
      }
    }
    return BatchFindReplacePreview(
      query: query,
      hits: List<BatchFindReplaceHit>.unmodifiable(hits),
    );
  }

  /// Convert a [BatchFindReplacePreview] into an undoable plan and apply it.
  int applyFindReplace(
    BatchFindReplacePreview preview, {
    Set<String>? includeKeys,
  }) {
    final itemMap = <String, BatchReviewEntry>{
      for (final item in _items) item.itemKey: item,
    };
    final changes = <BatchMutationChange>[];
    for (final hit in preview.hits) {
      if (includeKeys != null && !includeKeys.contains(hit.itemKey)) continue;
      final item = itemMap[hit.itemKey];
      if (item == null) continue;
      changes.add(
        BatchMutationChange(
          itemKey: hit.itemKey,
          pageNumber: hit.pageNumber,
          beforeText: item.currentDraft,
          afterText: hit.afterText,
          beforeResolved: item.isResolved,
          afterResolved: true,
        ),
      );
    }
    final plan = BatchMutationPlan(
      action: BatchDecisionAction.setCustomText,
      label: '批量替换 "${preview.query.pattern}" → "${preview.query.replacement}"',
      changes: changes,
    );
    return applyPlan(plan);
  }

  /// Undo the most recent batch mutation.
  BatchMutationPlan? undo() {
    if (_undoStack.isEmpty) return null;
    final plan = _undoStack.removeLast();
    final byKey = <String, BatchMutationChange>{
      for (final c in plan.changes)
        if (!c.isSkipped) c.itemKey: c,
    };
    for (var i = 0; i < _items.length; i++) {
      final change = byKey[_items[i].itemKey];
      if (change == null) continue;
      _items[i] = _items[i].copyWith(
        currentDraft: change.beforeText,
        clearCurrentDraft: change.beforeText == null,
        isResolved: change.beforeResolved,
      );
    }
    _redoStack.add(plan);
    notifyListeners();
    return plan;
  }

  /// Redo the most recently undone batch mutation.
  BatchMutationPlan? redo() {
    if (_redoStack.isEmpty) return null;
    final plan = _redoStack.removeLast();
    final byKey = <String, BatchMutationChange>{
      for (final c in plan.changes)
        if (!c.isSkipped) c.itemKey: c,
    };
    for (var i = 0; i < _items.length; i++) {
      final change = byKey[_items[i].itemKey];
      if (change == null) continue;
      _items[i] = _items[i].copyWith(
        currentDraft: change.afterText,
        clearCurrentDraft: change.afterText == null,
        isResolved: change.afterResolved,
      );
    }
    _undoStack.add(plan);
    notifyListeners();
    return plan;
  }

  /// Compute page-level heatmap buckets, completion rate, and ETA telemetry.
  BookProgressTelemetry computeTelemetry() {
    final byPage = <int, List<BatchReviewEntry>>{};
    var maxPage = _totalPages;
    for (final item in _items) {
      byPage.putIfAbsent(item.pageNumber, () => <BatchReviewEntry>[]).add(item);
      if (item.pageNumber > maxPage) {
        maxPage = item.pageNumber;
      }
    }
    final cells = <PageHeatmapCell>[];
    for (var page = 1; page <= maxPage; page++) {
      final pageItems = byPage[page] ?? const <BatchReviewEntry>[];
      cells.add(
        PageHeatmapCell(
          pageNumber: page,
          totalItems: pageItems.length,
          resolvedItems: pageItems.where((e) => e.isResolved).length,
          highRiskItems: pageItems
              .where((e) => !e.isResolved && e.riskLevel == 'high')
              .length,
          bookmarkedItems: pageItems.where((e) => e.isBookmarked).length,
        ),
      );
    }
    final resolved = _items.where((e) => e.isResolved).length;
    final remaining = (_items.length - resolved).clamp(0, _items.length);
    final highRiskRem = _items
        .where((e) => !e.isResolved && e.riskLevel == 'high')
        .length;
    final bookmarked = _items.where((e) => e.isBookmarked).length;

    double? itemsPerMin;
    double? etaMin;
    final elapsedSec =
        _clock().difference(_sessionStartedAt).inMilliseconds / 1000.0;
    if (_sessionResolvedDelta > 0 && elapsedSec >= 5.0) {
      itemsPerMin = _sessionResolvedDelta / (elapsedSec / 60.0);
      etaMin = itemsPerMin > 0 ? remaining / itemsPerMin : null;
    }

    return BookProgressTelemetry(
      totalPages: maxPage,
      totalItems: _items.length,
      resolvedItems: resolved,
      highRiskRemaining: highRiskRem,
      bookmarkedCount: bookmarked,
      pages: List<PageHeatmapCell>.unmodifiable(cells),
      itemsPerMinute: itemsPerMin,
      estimatedRemainingMinutes: etaMin,
    );
  }

  static String _expandReplacement(String template, Match match) {
    return template.replaceAllMapped(RegExp(r'\$(\d+)'), (m) {
      final groupIndex = int.tryParse(m.group(1) ?? '');
      if (groupIndex == null || groupIndex > match.groupCount) {
        return m.group(0) ?? '';
      }
      return match.group(groupIndex) ?? '';
    });
  }

  static String _defaultLabel(BatchDecisionAction action, int count) {
    switch (action) {
      case BatchDecisionAction.acceptOcr1:
        return '批量采纳 OCR 1（$count 项）';
      case BatchDecisionAction.acceptOcr2:
        return '批量采纳 OCR 2（$count 项）';
      case BatchDecisionAction.acceptVlm:
        return '批量采纳 VLM 建议（$count 项）';
      case BatchDecisionAction.setCustomText:
        return '批量写入自定义文本（$count 项）';
      case BatchDecisionAction.defer:
        return '批量暂缓复核（$count 项）';
    }
  }
}

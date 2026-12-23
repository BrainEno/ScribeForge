import 'package:flutter/foundation.dart';

/// Supported bulk decision actions across selected review items.
enum BatchDecisionAction {
  acceptOcr1,
  acceptOcr2,
  acceptVlm,
  setCustomText,
  defer,
}

/// Smart triage presets tailored for 300–600 page scanned book proofreading.
enum BatchTriagePreset {
  all,
  highRisk,
  multilineMismatch,
  punctuationOnly,
  lowConfidence,
  bookmarked,
}

final RegExp _punctuationPattern = RegExp(
  r'[\s,.;:!?，。；：！？、（）()《》〈〉「」『』“”"'
  "'"
  r'—…\-·]+',
);

/// Lightweight immutable projection of a review item for batch operations.
@immutable
class BatchReviewEntry {
  const BatchReviewEntry({
    required this.itemKey,
    required this.pageIndex,
    required this.pairIndex,
    this.ocr1Text,
    this.ocr2Text,
    this.vlmText,
    this.currentDraft,
    this.riskLevel = 'medium',
    this.confidence = 0.85,
    this.isMultilineGroup = false,
    this.isBookmarked = false,
    this.isResolved = false,
    this.bookmarkNote = '',
  });

  final String itemKey;
  final int pageIndex; // 0-based
  final int pairIndex;
  final String? ocr1Text;
  final String? ocr2Text;
  final String? vlmText;
  final String? currentDraft;
  final String riskLevel; // low | medium | high
  final double confidence;
  final bool isMultilineGroup;
  final bool isBookmarked;
  final bool isResolved;
  final String bookmarkNote;

  int get pageNumber => pageIndex + 1;

  String get effectiveText {
    if (currentDraft != null) return currentDraft!;
    return ocr1Text ?? ocr2Text ?? '';
  }

  bool get isPunctuationOnlyDiff {
    final left = ocr1Text;
    final right = ocr2Text;
    if (left == null || right == null || left.isEmpty || right.isEmpty) {
      return false;
    }
    if (left == right) return false;
    final normLeft = left.replaceAll(_punctuationPattern, '');
    final normRight = right.replaceAll(_punctuationPattern, '');
    return normLeft.isNotEmpty && normLeft == normRight;
  }

  BatchReviewEntry copyWith({
    String? currentDraft,
    bool clearCurrentDraft = false,
    bool? isBookmarked,
    bool? isResolved,
    String? bookmarkNote,
  }) {
    return BatchReviewEntry(
      itemKey: itemKey,
      pageIndex: pageIndex,
      pairIndex: pairIndex,
      ocr1Text: ocr1Text,
      ocr2Text: ocr2Text,
      vlmText: vlmText,
      currentDraft: clearCurrentDraft
          ? null
          : (currentDraft ?? this.currentDraft),
      riskLevel: riskLevel,
      confidence: confidence,
      isMultilineGroup: isMultilineGroup,
      isBookmarked: isBookmarked ?? this.isBookmarked,
      isResolved: isResolved ?? this.isResolved,
      bookmarkNote: bookmarkNote ?? this.bookmarkNote,
    );
  }
}

/// Composable filter criteria for large-book batch review queues.
@immutable
class BatchReviewFilter {
  const BatchReviewFilter({
    this.preset = BatchTriagePreset.all,
    this.pageStart,
    this.pageEnd,
    this.searchQuery = '',
    this.unresolvedOnly = false,
  });

  final BatchTriagePreset preset;
  final int? pageStart; // 1-based inclusive
  final int? pageEnd; // 1-based inclusive
  final String searchQuery;
  final bool unresolvedOnly;

  bool matches(BatchReviewEntry item) {
    if (unresolvedOnly && item.isResolved) return false;
    if (pageStart != null && item.pageNumber < pageStart!) return false;
    if (pageEnd != null && item.pageNumber > pageEnd!) return false;
    switch (preset) {
      case BatchTriagePreset.all:
        break;
      case BatchTriagePreset.highRisk:
        if (item.riskLevel != 'high') return false;
      case BatchTriagePreset.multilineMismatch:
        if (!item.isMultilineGroup) return false;
      case BatchTriagePreset.punctuationOnly:
        if (!item.isPunctuationOnlyDiff) return false;
      case BatchTriagePreset.lowConfidence:
        if (item.confidence >= 0.75) return false;
      case BatchTriagePreset.bookmarked:
        if (!item.isBookmarked) return false;
    }
    final q = searchQuery.trim().toLowerCase();
    if (q.isNotEmpty) {
      final haystack = <String>[
        item.ocr1Text ?? '',
        item.ocr2Text ?? '',
        item.vlmText ?? '',
        item.currentDraft ?? '',
        item.bookmarkNote,
      ].join(' ').toLowerCase();
      if (!haystack.contains(q)) return false;
    }
    return true;
  }

  BatchReviewFilter copyWith({
    BatchTriagePreset? preset,
    int? pageStart,
    bool clearPageStart = false,
    int? pageEnd,
    bool clearPageEnd = false,
    String? searchQuery,
    bool? unresolvedOnly,
  }) {
    return BatchReviewFilter(
      preset: preset ?? this.preset,
      pageStart: clearPageStart ? null : (pageStart ?? this.pageStart),
      pageEnd: clearPageEnd ? null : (pageEnd ?? this.pageEnd),
      searchQuery: searchQuery ?? this.searchQuery,
      unresolvedOnly: unresolvedOnly ?? this.unresolvedOnly,
    );
  }
}

/// One planned change inside a batch dry-run plan.
@immutable
class BatchMutationChange {
  const BatchMutationChange({
    required this.itemKey,
    required this.pageNumber,
    required this.beforeText,
    required this.afterText,
    required this.beforeResolved,
    required this.afterResolved,
    this.skippedReason,
  });

  final String itemKey;
  final int pageNumber;
  final String? beforeText;
  final String? afterText;
  final bool beforeResolved;
  final bool afterResolved;
  final String? skippedReason;

  bool get isSkipped => skippedReason != null;
}

/// Auditable dry-run plan and undoable transaction unit.
@immutable
class BatchMutationPlan {
  const BatchMutationPlan({
    required this.action,
    required this.label,
    required this.changes,
  });

  final BatchDecisionAction action;
  final String label;
  final List<BatchMutationChange> changes;

  int get appliedCount => changes.where((c) => !c.isSkipped).length;
  int get skippedCount => changes.where((c) => c.isSkipped).length;
}

/// Parameters for batch plain-text or regular-expression find and replace.
@immutable
class BatchFindReplaceQuery {
  const BatchFindReplaceQuery({
    required this.pattern,
    required this.replacement,
    this.useRegex = false,
    this.caseSensitive = true,
    this.unresolvedOnly = false,
  });

  final String pattern;
  final String replacement;
  final bool useRegex;
  final bool caseSensitive;
  final bool unresolvedOnly;

  RegExp compile() {
    if (pattern.isEmpty) {
      throw const FormatException('查找内容不能为空');
    }
    final raw = useRegex ? pattern : RegExp.escape(pattern);
    return RegExp(raw, caseSensitive: caseSensitive);
  }
}

/// Single matched item in a batch find-and-replace preview.
@immutable
class BatchFindReplaceHit {
  const BatchFindReplaceHit({
    required this.itemKey,
    required this.pageNumber,
    required this.beforeText,
    required this.afterText,
    required this.matchCount,
  });

  final String itemKey;
  final int pageNumber;
  final String beforeText;
  final String afterText;
  final int matchCount;
}

/// Dry-run preview of a batch find-and-replace query.
@immutable
class BatchFindReplacePreview {
  const BatchFindReplacePreview({required this.query, required this.hits});

  final BatchFindReplaceQuery query;
  final List<BatchFindReplaceHit> hits;

  int get matchedItemCount => hits.length;
  int get totalReplacementCount =>
      hits.fold<int>(0, (sum, hit) => sum + hit.matchCount);
}

/// Aggregated status for one physical page in the 300–600 page book minimap.
enum PageHeatmapStatus { done, highRisk, inProgress, pending }

@immutable
class PageHeatmapCell {
  const PageHeatmapCell({
    required this.pageNumber,
    required this.totalItems,
    required this.resolvedItems,
    required this.highRiskItems,
    required this.bookmarkedItems,
  });

  final int pageNumber;
  final int totalItems;
  final int resolvedItems;
  final int highRiskItems;
  final int bookmarkedItems;

  PageHeatmapStatus get status {
    if (totalItems == 0 || resolvedItems >= totalItems) {
      return PageHeatmapStatus.done;
    }
    if (highRiskItems > 0) return PageHeatmapStatus.highRisk;
    if (resolvedItems > 0) return PageHeatmapStatus.inProgress;
    return PageHeatmapStatus.pending;
  }
}

/// Book-wide proofreading progress, velocity, and ETA telemetry.
@immutable
class BookProgressTelemetry {
  const BookProgressTelemetry({
    required this.totalPages,
    required this.totalItems,
    required this.resolvedItems,
    required this.highRiskRemaining,
    required this.bookmarkedCount,
    required this.pages,
    this.itemsPerMinute,
    this.estimatedRemainingMinutes,
  });

  final int totalPages;
  final int totalItems;
  final int resolvedItems;
  final int highRiskRemaining;
  final int bookmarkedCount;
  final List<PageHeatmapCell> pages;
  final double? itemsPerMinute;
  final double? estimatedRemainingMinutes;

  int get remainingItems => (totalItems - resolvedItems).clamp(0, totalItems);
  double get completionRatio =>
      totalItems == 0 ? 1.0 : (resolvedItems / totalItems).clamp(0.0, 1.0);
}

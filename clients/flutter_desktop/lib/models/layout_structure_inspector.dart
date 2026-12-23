/// Models for Layout Reading-Order Overlay, Noise Quarantine Audit, TOC Tree,
/// and Footnote Linker Inspector.
library;

class LayoutOverlayBlock {
  const LayoutOverlayBlock({
    required this.blockId,
    required this.orderIndex,
    required this.x0,
    required this.y0,
    required this.x1,
    required this.y1,
    required this.zoneKind,
    required this.previewText,
    this.isQuarantinedNoise = false,
  });

  final String blockId;
  final int orderIndex;
  final double x0;
  final double y0;
  final double x1;
  final double y1;
  final String zoneKind;
  final String previewText;
  final bool isQuarantinedNoise;
}

class LayoutAnalysisSnapshot {
  const LayoutAnalysisSnapshot({
    required this.pageNumber,
    required this.writingDirection,
    required this.columnCount,
    required this.isMultiColumn,
    required this.isBilingual,
    required this.confidence,
    required this.quarantinedNoiseCount,
    required this.keptLineCount,
    required this.orderedBlockIds,
    required this.diagnostics,
  });

  final int pageNumber;
  final String writingDirection;
  final int columnCount;
  final bool isMultiColumn;
  final bool isBilingual;
  final double confidence;
  final int quarantinedNoiseCount;
  final int keptLineCount;
  final List<String> orderedBlockIds;
  final List<String> diagnostics;

  factory LayoutAnalysisSnapshot.fromCliJson(Map<String, dynamic> json) {
    final layout = (json['layout'] as Map<String, dynamic>?) ?? const {};
    final noise = (json['noise_audit'] as Map<String, dynamic>?) ?? const {};
    return LayoutAnalysisSnapshot(
      pageNumber: (layout['page_number'] as num?)?.toInt() ?? 1,
      writingDirection: (layout['writing_direction'] ?? 'horizontal_ltr')
          .toString(),
      columnCount: (layout['column_count'] as num?)?.toInt() ?? 1,
      isMultiColumn: layout['is_multi_column'] == true,
      isBilingual: layout['is_bilingual'] == true,
      confidence: (layout['confidence'] as num?)?.toDouble() ?? 1.0,
      quarantinedNoiseCount: (noise['quarantined_count'] as num?)?.toInt() ?? 0,
      keptLineCount: (noise['kept_count'] as num?)?.toInt() ?? 0,
      orderedBlockIds:
          (layout['ordered_block_ids'] as List<dynamic>? ?? const [])
              .map((e) => e.toString())
              .toList(growable: false),
      diagnostics: (layout['diagnostics'] as List<dynamic>? ?? const [])
          .map((e) => e.toString())
          .toList(growable: false),
    );
  }
}

class TocNodeItem {
  const TocNodeItem({
    required this.entryId,
    required this.level,
    required this.title,
    required this.pageNumber,
    this.anomalyNote,
  });

  final String entryId;
  final int level;
  final String title;
  final int pageNumber;
  final String? anomalyNote;
}

class FootnoteLinkItem {
  const FootnoteLinkItem({
    required this.marker,
    required this.pageNumber,
    required this.bodyExcerpt,
    required this.isLinked,
    this.stitchedAcrossPages = false,
  });

  final String marker;
  final int pageNumber;
  final String bodyExcerpt;
  final bool isLinked;
  final bool stitchedAcrossPages;
}

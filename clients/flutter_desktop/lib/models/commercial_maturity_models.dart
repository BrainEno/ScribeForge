/// Strongly typed data models for ScribeForge Commercial Maturity v2.
///
/// Mirrors the `"schema_version": "1.0"` JSON contracts returned by:
/// - `scribeforge scan-calibrate --json`
/// - `scribeforge book-continuity --json`
/// - `scribeforge glossary-manage --json`
/// - `scribeforge commercial-export --json`
/// - `scribeforge commercial-dashboard --json`
library;

double _asDouble(Object? raw, [double fallback = 0.0]) {
  if (raw is num) return raw.toDouble();
  if (raw is String) return double.tryParse(raw) ?? fallback;
  return fallback;
}

int _asInt(Object? raw, [int fallback = 0]) {
  if (raw is int) return raw;
  if (raw is num) return raw.toInt();
  if (raw is String) return int.tryParse(raw) ?? fallback;
  return fallback;
}

bool _asBool(Object? raw, [bool fallback = false]) {
  if (raw is bool) return raw;
  if (raw is num) return raw != 0;
  if (raw is String) {
    final lower = raw.trim().toLowerCase();
    if (lower == 'true' || lower == '1') return true;
    if (lower == 'false' || lower == '0') return false;
  }
  return fallback;
}

List<String> _asStringList(Object? raw) {
  if (raw is List) {
    return raw.map((e) => e.toString()).toList(growable: false);
  }
  return const <String>[];
}

List<int> _asIntList(Object? raw) {
  if (raw is List) {
    return raw.map((e) => _asInt(e)).toList(growable: false);
  }
  return const <int>[];
}

Map<String, dynamic> _asMap(Object? raw) {
  if (raw is Map<String, dynamic>) return raw;
  if (raw is Map) {
    return raw.map((k, v) => MapEntry(k.toString(), v));
  }
  return const <String, dynamic>{};
}

// ---------------------------------------------------------------------------
// 1. Scan Calibration Models
// ---------------------------------------------------------------------------

class PresetEvaluationItem {
  const PresetEvaluationItem({
    required this.presetId,
    required this.sampleCount,
    required this.readinessBefore,
    required this.readinessAfter,
    required this.readinessDelta,
    required this.contrastBefore,
    required this.contrastAfter,
    required this.uniformityBefore,
    required this.uniformityAfter,
    required this.bleedRiskBefore,
    required this.bleedRiskAfter,
    required this.yellowingBefore,
    required this.yellowingAfter,
    required this.strokePreservationRatio,
    required this.specksRemovedTotal,
    required this.compositeRankScore,
  });

  final String presetId;
  final int sampleCount;
  final double readinessBefore;
  final double readinessAfter;
  final double readinessDelta;
  final double contrastBefore;
  final double contrastAfter;
  final double uniformityBefore;
  final double uniformityAfter;
  final double bleedRiskBefore;
  final double bleedRiskAfter;
  final double yellowingBefore;
  final double yellowingAfter;
  final double strokePreservationRatio;
  final int specksRemovedTotal;
  final double compositeRankScore;

  factory PresetEvaluationItem.fromJson(Map<String, dynamic> json) {
    return PresetEvaluationItem(
      presetId: json['preset_id']?.toString() ?? '',
      sampleCount: _asInt(json['sample_count']),
      readinessBefore: _asDouble(json['readiness_before']),
      readinessAfter: _asDouble(json['readiness_after']),
      readinessDelta: _asDouble(json['readiness_delta']),
      contrastBefore: _asDouble(json['contrast_before']),
      contrastAfter: _asDouble(json['contrast_after']),
      uniformityBefore: _asDouble(json['uniformity_before']),
      uniformityAfter: _asDouble(json['uniformity_after']),
      bleedRiskBefore: _asDouble(json['bleed_risk_before']),
      bleedRiskAfter: _asDouble(json['bleed_risk_after']),
      yellowingBefore: _asDouble(json['yellowing_before']),
      yellowingAfter: _asDouble(json['yellowing_after']),
      strokePreservationRatio: _asDouble(
        json['stroke_preservation_ratio'],
        1.0,
      ),
      specksRemovedTotal: _asInt(json['specks_removed_total']),
      compositeRankScore: _asDouble(json['composite_rank_score']),
    );
  }
}

class ScanCalibrationReport {
  const ScanCalibrationReport({
    required this.samplePages,
    required this.samplePaths,
    required this.winningPresetId,
    required this.readinessBefore,
    required this.readinessAfter,
    required this.readinessDelta,
    required this.candidates,
    required this.persistedProfileId,
  });

  final List<int> samplePages;
  final List<String> samplePaths;
  final String winningPresetId;
  final double readinessBefore;
  final double readinessAfter;
  final double readinessDelta;
  final List<PresetEvaluationItem> candidates;
  final int? persistedProfileId;

  factory ScanCalibrationReport.fromJson(Map<String, dynamic> json) {
    final rawCandidates = json['candidates'];
    final items = rawCandidates is List
        ? rawCandidates
              .map((e) => PresetEvaluationItem.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <PresetEvaluationItem>[];
    final persisted = _asMap(json['persisted_profile']);
    return ScanCalibrationReport(
      samplePages: _asIntList(json['sample_pages']),
      samplePaths: _asStringList(json['sample_paths']),
      winningPresetId: json['winning_preset_id']?.toString() ?? '',
      readinessBefore: _asDouble(json['readiness_before']),
      readinessAfter: _asDouble(json['readiness_after']),
      readinessDelta: _asDouble(json['readiness_delta']),
      candidates: items,
      persistedProfileId: persisted.isEmpty
          ? null
          : _asInt(persisted['profile_id']),
    );
  }
}

// ---------------------------------------------------------------------------
// 2. Cross-Page Continuity Models
// ---------------------------------------------------------------------------

class ParagraphMergeCandidate {
  const ParagraphMergeCandidate({
    required this.fromPage,
    required this.toPage,
    required this.fromBlockId,
    required this.toBlockId,
    required this.tailExcerpt,
    required this.headExcerpt,
    required this.mergedPreview,
    required this.joinStyle,
    required this.confidence,
    required this.reasons,
  });

  final int fromPage;
  final int toPage;
  final String fromBlockId;
  final String toBlockId;
  final String tailExcerpt;
  final String headExcerpt;
  final String mergedPreview;
  final String joinStyle;
  final double confidence;
  final List<String> reasons;

  factory ParagraphMergeCandidate.fromJson(Map<String, dynamic> json) {
    return ParagraphMergeCandidate(
      fromPage: _asInt(json['from_page']),
      toPage: _asInt(json['to_page']),
      fromBlockId: json['from_block_id']?.toString() ?? '',
      toBlockId: json['to_block_id']?.toString() ?? '',
      tailExcerpt: json['tail_excerpt']?.toString() ?? '',
      headExcerpt: json['head_excerpt']?.toString() ?? '',
      mergedPreview: json['merged_preview']?.toString() ?? '',
      joinStyle: json['join_style']?.toString() ?? 'cjk_direct',
      confidence: _asDouble(json['confidence']),
      reasons: _asStringList(json['reasons']),
    );
  }
}

class StitchedTableItem {
  const StitchedTableItem({
    required this.tableId,
    required this.pageIndices,
    required this.columnCount,
    required this.headerRow,
    required this.repeatedHeadersRemoved,
    required this.totalDataRows,
    required this.confidence,
    required this.reasons,
  });

  final String tableId;
  final List<int> pageIndices;
  final int columnCount;
  final List<String> headerRow;
  final int repeatedHeadersRemoved;
  final int totalDataRows;
  final double confidence;
  final List<String> reasons;

  factory StitchedTableItem.fromJson(Map<String, dynamic> json) {
    return StitchedTableItem(
      tableId: json['table_id']?.toString() ?? '',
      pageIndices: _asIntList(json['page_indices']),
      columnCount: _asInt(json['column_count']),
      headerRow: _asStringList(json['header_row']),
      repeatedHeadersRemoved: _asInt(json['repeated_headers_removed']),
      totalDataRows: _asInt(json['total_data_rows']),
      confidence: _asDouble(json['confidence']),
      reasons: _asStringList(json['reasons']),
    );
  }
}

class FootnoteLinkItem {
  const FootnoteLinkItem({
    required this.marker,
    required this.calloutPage,
    required this.definitionPage,
    required this.definitionText,
    required this.status,
    required this.crossPageDistance,
  });

  final String marker;
  final int? calloutPage;
  final int? definitionPage;
  final String definitionText;
  final String status;
  final int crossPageDistance;

  bool get isIssue =>
      status == 'orphan_callout' || status == 'unreferenced_note';

  factory FootnoteLinkItem.fromJson(Map<String, dynamic> json) {
    return FootnoteLinkItem(
      marker: json['marker']?.toString() ?? '',
      calloutPage: json['callout_page'] == null
          ? null
          : _asInt(json['callout_page']),
      definitionPage: json['definition_page'] == null
          ? null
          : _asInt(json['definition_page']),
      definitionText: json['definition_text']?.toString() ?? '',
      status: json['status']?.toString() ?? 'linked_same_page',
      crossPageDistance: _asInt(json['cross_page_distance']),
    );
  }
}

class PaginationAnomalyItem {
  const PaginationAnomalyItem({
    required this.pageIndex,
    required this.kind,
    required this.severity,
    required this.expectedValue,
    required this.observedValue,
    required this.detail,
  });

  final int pageIndex;
  final String kind;
  final String severity;
  final String expectedValue;
  final String observedValue;
  final String detail;

  factory PaginationAnomalyItem.fromJson(Map<String, dynamic> json) {
    return PaginationAnomalyItem(
      pageIndex: _asInt(json['page_index']),
      kind: json['kind']?.toString() ?? '',
      severity: json['severity']?.toString() ?? 'warning',
      expectedValue: json['expected_value']?.toString() ?? '',
      observedValue: json['observed_value']?.toString() ?? '',
      detail: json['detail']?.toString() ?? '',
    );
  }
}

class BookContinuityReport {
  const BookContinuityReport({
    required this.totalPages,
    required this.continuityScore,
    required this.paragraphMerges,
    required this.stitchedTables,
    required this.footnoteLinks,
    required this.paginationAnomalies,
    required this.runningHeaderClusters,
  });

  final int totalPages;
  final double continuityScore;
  final List<ParagraphMergeCandidate> paragraphMerges;
  final List<StitchedTableItem> stitchedTables;
  final List<FootnoteLinkItem> footnoteLinks;
  final List<PaginationAnomalyItem> paginationAnomalies;
  final Map<String, int> runningHeaderClusters;

  factory BookContinuityReport.fromJson(Map<String, dynamic> json) {
    final merges = json['paragraph_merges'] is List
        ? (json['paragraph_merges'] as List)
              .map((e) => ParagraphMergeCandidate.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <ParagraphMergeCandidate>[];
    final tables = json['stitched_tables'] is List
        ? (json['stitched_tables'] as List)
              .map((e) => StitchedTableItem.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <StitchedTableItem>[];
    final notes = json['footnote_links'] is List
        ? (json['footnote_links'] as List)
              .map((e) => FootnoteLinkItem.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <FootnoteLinkItem>[];
    final anomalies = json['pagination_anomalies'] is List
        ? (json['pagination_anomalies'] as List)
              .map((e) => PaginationAnomalyItem.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <PaginationAnomalyItem>[];
    final rawHeaders = _asMap(json['running_header_clusters']);
    final headers = rawHeaders.map((k, v) => MapEntry(k, _asInt(v)));

    return BookContinuityReport(
      totalPages: _asInt(json['total_pages']),
      continuityScore: _asDouble(json['continuity_score'], 100.0),
      paragraphMerges: merges,
      stitchedTables: tables,
      footnoteLinks: notes,
      paginationAnomalies: anomalies,
      runningHeaderClusters: headers,
    );
  }
}

// ---------------------------------------------------------------------------
// 3. Glossary & Terminology Consistency Models
// ---------------------------------------------------------------------------

class GlossaryTermItem {
  const GlossaryTermItem({
    required this.termId,
    required this.projectId,
    required this.canonicalTerm,
    required this.aliases,
    required this.category,
    required this.matchMode,
    required this.caseSensitive,
    required this.notes,
  });

  final int termId;
  final int projectId;
  final String canonicalTerm;
  final List<String> aliases;
  final String category;
  final String matchMode;
  final bool caseSensitive;
  final String notes;

  factory GlossaryTermItem.fromJson(Map<String, dynamic> json) {
    return GlossaryTermItem(
      termId: _asInt(json['term_id']),
      projectId: _asInt(json['project_id']),
      canonicalTerm: json['canonical_term']?.toString() ?? '',
      aliases: _asStringList(json['aliases']),
      category: json['category']?.toString() ?? 'general',
      matchMode: json['match_mode']?.toString() ?? 'exact',
      caseSensitive: _asBool(json['case_sensitive'], true),
      notes: json['notes']?.toString() ?? '',
    );
  }
}

class GlossaryOccurrenceItem {
  const GlossaryOccurrenceItem({
    required this.occurrenceId,
    required this.termId,
    required this.pageIndex,
    required this.blockId,
    required this.matchedText,
    required this.suggestedText,
    required this.contextSnippet,
    required this.status,
    required this.batchToken,
  });

  final int occurrenceId;
  final int termId;
  final int pageIndex;
  final String blockId;
  final String matchedText;
  final String suggestedText;
  final String contextSnippet;
  final String status;
  final String? batchToken;

  factory GlossaryOccurrenceItem.fromJson(Map<String, dynamic> json) {
    return GlossaryOccurrenceItem(
      occurrenceId: _asInt(json['occurrence_id']),
      termId: _asInt(json['term_id']),
      pageIndex: _asInt(json['page_index']),
      blockId: json['block_id']?.toString() ?? '',
      matchedText: json['matched_text']?.toString() ?? '',
      suggestedText: json['suggested_text']?.toString() ?? '',
      contextSnippet: json['context_snippet']?.toString() ?? '',
      status: json['status']?.toString() ?? 'pending',
      batchToken: json['batch_token']?.toString(),
    );
  }
}

class GlossaryListPayload {
  const GlossaryListPayload({
    required this.projectId,
    required this.terms,
    required this.occurrences,
  });

  final int projectId;
  final List<GlossaryTermItem> terms;
  final List<GlossaryOccurrenceItem> occurrences;

  factory GlossaryListPayload.fromJson(Map<String, dynamic> json) {
    final terms = json['terms'] is List
        ? (json['terms'] as List)
              .map((e) => GlossaryTermItem.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <GlossaryTermItem>[];
    final occs = json['occurrences'] is List
        ? (json['occurrences'] as List)
              .map((e) => GlossaryOccurrenceItem.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <GlossaryOccurrenceItem>[];
    return GlossaryListPayload(
      projectId: _asInt(json['project_id']),
      terms: terms,
      occurrences: occs,
    );
  }
}

class GlossaryScanResult {
  const GlossaryScanResult({
    required this.projectId,
    required this.termsChecked,
    required this.blocksScanned,
    required this.hitsFound,
    required this.pagesAffected,
    required this.occurrences,
  });

  final int projectId;
  final int termsChecked;
  final int blocksScanned;
  final int hitsFound;
  final List<int> pagesAffected;
  final List<GlossaryOccurrenceItem> occurrences;

  factory GlossaryScanResult.fromJson(Map<String, dynamic> json) {
    final occs = json['occurrences'] is List
        ? (json['occurrences'] as List)
              .map((e) => GlossaryOccurrenceItem.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <GlossaryOccurrenceItem>[];
    return GlossaryScanResult(
      projectId: _asInt(json['project_id']),
      termsChecked: _asInt(json['terms_checked']),
      blocksScanned: _asInt(json['blocks_scanned']),
      hitsFound: _asInt(json['hits_found']),
      pagesAffected: _asIntList(json['pages_affected']),
      occurrences: occs,
    );
  }
}

class GlossaryBatchApplyResult {
  const GlossaryBatchApplyResult({
    required this.projectId,
    required this.batchToken,
    required this.appliedOccurrenceCount,
    required this.modifiedBlockCount,
  });

  final int projectId;
  final String batchToken;
  final int appliedOccurrenceCount;
  final int modifiedBlockCount;

  factory GlossaryBatchApplyResult.fromJson(Map<String, dynamic> json) {
    return GlossaryBatchApplyResult(
      projectId: _asInt(json['project_id']),
      batchToken: json['batch_token']?.toString() ?? '',
      appliedOccurrenceCount: _asInt(json['applied_occurrence_count']),
      modifiedBlockCount: _asInt(json['modified_block_count']),
    );
  }
}

// ---------------------------------------------------------------------------
// 4. Commercial Multi-Format Export & Dashboard Models
// ---------------------------------------------------------------------------

class ExportedArtifactRecord {
  const ExportedArtifactRecord({
    required this.format,
    required this.path,
    required this.filename,
    required this.byteSize,
    required this.sha256,
    required this.pageCount,
  });

  final String format;
  final String path;
  final String filename;
  final int byteSize;
  final String sha256;
  final int? pageCount;

  factory ExportedArtifactRecord.fromJson(Map<String, dynamic> json) {
    return ExportedArtifactRecord(
      format: json['format']?.toString() ?? '',
      path: json['path']?.toString() ?? '',
      filename: json['filename']?.toString() ?? '',
      byteSize: _asInt(json['byte_size']),
      sha256: json['sha256']?.toString() ?? '',
      pageCount: json['page_count'] == null ? null : _asInt(json['page_count']),
    );
  }
}

class CommercialExportResult {
  const CommercialExportResult({
    required this.outputDir,
    required this.themeId,
    required this.trimSize,
    required this.bundleSha256,
    required this.verifiedValid,
    required this.onixValid,
    required this.verifiedFiles,
    required this.errors,
    required this.artifacts,
  });

  final String outputDir;
  final String themeId;
  final String trimSize;
  final String bundleSha256;
  final bool verifiedValid;
  final bool onixValid;
  final List<String> verifiedFiles;
  final List<String> errors;
  final List<ExportedArtifactRecord> artifacts;

  factory CommercialExportResult.fromJson(Map<String, dynamic> json) {
    final ver = _asMap(json['verification']);
    final arts = json['artifacts'] is List
        ? (json['artifacts'] as List)
              .map((e) => ExportedArtifactRecord.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <ExportedArtifactRecord>[];
    return CommercialExportResult(
      outputDir: json['output_dir']?.toString() ?? '',
      themeId: json['theme_id']?.toString() ?? '',
      trimSize: json['trim_size']?.toString() ?? 'A5',
      bundleSha256: json['bundle_sha256']?.toString() ?? '',
      verifiedValid: _asBool(ver['valid']),
      onixValid: _asBool(ver['onix_valid']),
      verifiedFiles: _asStringList(ver['verified_files']),
      errors: _asStringList(ver['errors']),
      artifacts: arts,
    );
  }
}

class ReleaseBundleHistoryItem {
  const ReleaseBundleHistoryItem({
    required this.releaseUid,
    required this.bookTitle,
    required this.themeId,
    required this.formats,
    required this.manifestSha256,
    required this.preflightScore,
    required this.preflightPassed,
    required this.onixIncluded,
    required this.totalBytes,
    required this.createdAt,
  });

  final String releaseUid;
  final String bookTitle;
  final String themeId;
  final List<String> formats;
  final String manifestSha256;
  final double preflightScore;
  final bool preflightPassed;
  final bool onixIncluded;
  final int totalBytes;
  final String createdAt;

  factory ReleaseBundleHistoryItem.fromJson(Map<String, dynamic> json) {
    return ReleaseBundleHistoryItem(
      releaseUid: json['release_uid']?.toString() ?? '',
      bookTitle: json['book_title']?.toString() ?? '',
      themeId: json['theme_id']?.toString() ?? '',
      formats: _asStringList(json['formats']),
      manifestSha256: json['manifest_sha256']?.toString() ?? '',
      preflightScore: _asDouble(json['preflight_score']),
      preflightPassed: _asBool(json['preflight_passed']),
      onixIncluded: _asBool(json['onix_included']),
      totalBytes: _asInt(json['total_bytes']),
      createdAt: json['created_at']?.toString() ?? '',
    );
  }
}

class CommercialDashboardSnapshot {
  const CommercialDashboardSnapshot({
    required this.projectId,
    required this.overallMaturityScore,
    required this.pillarScores,
    required this.glossaryTermCount,
    required this.pendingGlossaryCount,
    required this.appliedGlossaryCount,
    required this.releaseBundleCount,
    required this.continuityScore,
    required this.blocksAnalyzed,
    required this.activeCalibrationPreset,
    required this.recentReleases,
  });

  final int projectId;
  final double overallMaturityScore;
  final Map<String, double> pillarScores;
  final int glossaryTermCount;
  final int pendingGlossaryCount;
  final int appliedGlossaryCount;
  final int releaseBundleCount;
  final double continuityScore;
  final int blocksAnalyzed;
  final String? activeCalibrationPreset;
  final List<ReleaseBundleHistoryItem> recentReleases;

  factory CommercialDashboardSnapshot.fromJson(Map<String, dynamic> json) {
    final state = _asMap(json['commercial_state']);
    final occs = _asMap(state['glossary_occurrences']);
    final rawPillars = _asMap(json['pillar_scores']);
    final pillars = rawPillars.map((k, v) => MapEntry(k, _asDouble(v)));
    final activeCal = _asMap(state['active_calibration']);
    final rawReleases = state['recent_releases'];
    final releases = rawReleases is List
        ? rawReleases
              .map((e) => ReleaseBundleHistoryItem.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <ReleaseBundleHistoryItem>[];
    return CommercialDashboardSnapshot(
      projectId: _asInt(json['project_id']),
      overallMaturityScore: _asDouble(json['overall_maturity_score']),
      pillarScores: pillars,
      glossaryTermCount: _asInt(state['glossary_term_count']),
      pendingGlossaryCount: _asInt(occs['pending']),
      appliedGlossaryCount: _asInt(occs['applied']),
      releaseBundleCount: _asInt(state['release_bundle_count']),
      continuityScore: _asDouble(json['continuity_score'], 100.0),
      blocksAnalyzed: _asInt(json['blocks_analyzed']),
      activeCalibrationPreset: activeCal['preset_id']?.toString(),
      recentReleases: releases,
    );
  }
}

class TriageItemModel {
  const TriageItemModel({
    required this.pageIndex,
    required this.blockId,
    required this.chapterTitle,
    required this.priorityScore,
    required this.priorityTier,
    required this.reasons,
    required this.estimatedSeconds,
    required this.textExcerpt,
  });

  final int pageIndex;
  final String blockId;
  final String chapterTitle;
  final double priorityScore;
  final String priorityTier;
  final List<String> reasons;
  final double estimatedSeconds;
  final String textExcerpt;

  factory TriageItemModel.fromJson(Map<String, dynamic> json) {
    final rawReasons = json['reasons'];
    final reasons = rawReasons is List
        ? rawReasons.map((e) => e.toString()).toList(growable: false)
        : const <String>[];
    return TriageItemModel(
      pageIndex: _asInt(json['page_index']),
      blockId: json['block_id']?.toString() ?? '',
      chapterTitle: json['chapter_title']?.toString() ?? '',
      priorityScore: _asDouble(json['risk_score'] ?? json['priority_score']),
      priorityTier:
          json['severity']?.toString() ??
          json['priority_tier']?.toString() ??
          'low',
      reasons: reasons,
      estimatedSeconds: _asDouble(json['estimated_seconds']),
      textExcerpt:
          json['excerpt']?.toString() ?? json['text_excerpt']?.toString() ?? '',
    );
  }
}

class ReviewSprintModel {
  const ReviewSprintModel({
    required this.sprintIndex,
    required this.itemCount,
    required this.pageStart,
    required this.pageEnd,
    required this.estimatedMinutes,
    required this.highestTier,
  });

  final int sprintIndex;
  final int itemCount;
  final int pageStart;
  final int pageEnd;
  final double estimatedMinutes;
  final String highestTier;

  factory ReviewSprintModel.fromJson(Map<String, dynamic> json) {
    final range = json['page_range'];
    final pageStart = range is List && range.isNotEmpty
        ? _asInt(range[0])
        : _asInt(json['page_start']);
    final pageEnd = range is List && range.length > 1
        ? _asInt(range[1])
        : _asInt(json['page_end']);
    final crit = _asInt(json['critical_count']);
    final high = _asInt(json['high_count']);
    final inferredTier = crit > 0
        ? 'critical'
        : high > 0
        ? 'high'
        : 'medium';
    return ReviewSprintModel(
      sprintIndex: _asInt(json['sprint_index']),
      itemCount: _asInt(json['item_count']),
      pageStart: pageStart,
      pageEnd: pageEnd,
      estimatedMinutes: _asDouble(json['estimated_minutes']),
      highestTier: json['highest_tier']?.toString() ?? inferredTier,
    );
  }
}

class BatchTriageReportModel {
  const BatchTriageReportModel({
    required this.totalBlocks,
    required this.unreviewedBlocks,
    required this.criticalCount,
    required this.highCount,
    required this.mediumCount,
    required this.lowCount,
    required this.totalEstimatedMinutes,
    required this.items,
    required this.sprints,
  });

  final int totalBlocks;
  final int unreviewedBlocks;
  final int criticalCount;
  final int highCount;
  final int mediumCount;
  final int lowCount;
  final double totalEstimatedMinutes;
  final List<TriageItemModel> items;
  final List<ReviewSprintModel> sprints;

  factory BatchTriageReportModel.fromJson(Map<String, dynamic> json) {
    final counts = _asMap(json['severity_counts'] ?? json['tier_counts']);
    final rawSprints = json['sprints'];
    final sprints = rawSprints is List
        ? rawSprints
              .map((e) => ReviewSprintModel.fromJson(_asMap(e)))
              .toList(growable: false)
        : const <ReviewSprintModel>[];
    final items = <TriageItemModel>[];
    final rawItems = json['items'];
    if (rawItems is List) {
      for (final e in rawItems) {
        items.add(TriageItemModel.fromJson(_asMap(e)));
      }
    } else if (rawSprints is List) {
      for (final sp in rawSprints) {
        final spItems = _asMap(sp)['items'];
        if (spItems is List) {
          for (final e in spItems) {
            items.add(TriageItemModel.fromJson(_asMap(e)));
          }
        }
      }
    }
    return BatchTriageReportModel(
      totalBlocks: _asInt(json['total_blocks']),
      unreviewedBlocks: _asInt(json['unreviewed_blocks']),
      criticalCount: _asInt(counts['critical']),
      highCount: _asInt(counts['high']),
      mediumCount: _asInt(counts['medium']),
      lowCount: _asInt(counts['low']),
      totalEstimatedMinutes: _asDouble(
        json['estimated_total_minutes'] ?? json['total_estimated_minutes'],
      ),
      items: items,
      sprints: sprints,
    );
  }
}

class BulkReplaceDiffModel {
  const BulkReplaceDiffModel({
    required this.pageIndex,
    required this.blockId,
    required this.beforeText,
    required this.afterText,
    required this.replacementsInBlock,
  });

  final int pageIndex;
  final String blockId;
  final String beforeText;
  final String afterText;
  final int replacementsInBlock;

  factory BulkReplaceDiffModel.fromJson(Map<String, dynamic> json) {
    return BulkReplaceDiffModel(
      pageIndex: _asInt(json['page_index']),
      blockId: json['block_id']?.toString() ?? '',
      beforeText: json['before_text']?.toString() ?? '',
      afterText: json['after_text']?.toString() ?? '',
      replacementsInBlock: _asInt(json['replacements_in_block']),
    );
  }
}

class BatchFindReplaceReportModel {
  const BatchFindReplaceReportModel({
    required this.operationId,
    required this.pattern,
    required this.replacement,
    required this.useRegex,
    required this.dryRun,
    required this.totalReplacements,
    required this.modifiedBlockCount,
    required this.pagesAffected,
    required this.undoEntryCount,
    required this.diffs,
    this.updatedBlocksOut,
  });

  final String operationId;
  final String pattern;
  final String replacement;
  final bool useRegex;
  final bool dryRun;
  final int totalReplacements;
  final int modifiedBlockCount;
  final List<int> pagesAffected;
  final int undoEntryCount;
  final List<BulkReplaceDiffModel> diffs;
  final String? updatedBlocksOut;

  factory BatchFindReplaceReportModel.fromJson(Map<String, dynamic> json) {
    final rawPages = json['pages_affected'];
    final rawDiffs = json['diffs'];
    return BatchFindReplaceReportModel(
      operationId: json['operation_id']?.toString() ?? '',
      pattern: json['pattern']?.toString() ?? '',
      replacement: json['replacement']?.toString() ?? '',
      useRegex: json['use_regex'] == true,
      dryRun: json['dry_run'] != false,
      totalReplacements: _asInt(json['total_replacements']),
      modifiedBlockCount: _asInt(json['modified_block_count']),
      pagesAffected: rawPages is List
          ? rawPages.map((e) => _asInt(e)).toList(growable: false)
          : const <int>[],
      undoEntryCount: _asInt(json['undo_entry_count']),
      diffs: rawDiffs is List
          ? rawDiffs
                .map((e) => BulkReplaceDiffModel.fromJson(_asMap(e)))
                .toList(growable: false)
          : const <BulkReplaceDiffModel>[],
      updatedBlocksOut: json['updated_blocks_out']?.toString(),
    );
  }
}

class ChapterProgressModel {
  const ChapterProgressModel({
    required this.chapterTitle,
    required this.pageStart,
    required this.pageEnd,
    required this.totalBlocks,
    required this.reviewedBlocks,
    required this.completionPct,
    required this.avgConfidence,
    required this.remainingFlags,
  });

  final String chapterTitle;
  final int pageStart;
  final int pageEnd;
  final int totalBlocks;
  final int reviewedBlocks;
  final double completionPct;
  final double avgConfidence;
  final int remainingFlags;

  factory ChapterProgressModel.fromJson(Map<String, dynamic> json) {
    return ChapterProgressModel(
      chapterTitle: json['chapter_title']?.toString() ?? '',
      pageStart: _asInt(json['page_start']),
      pageEnd: _asInt(json['page_end']),
      totalBlocks: _asInt(json['total_blocks']),
      reviewedBlocks: _asInt(json['reviewed_blocks']),
      completionPct: _asDouble(json['completion_pct']),
      avgConfidence: _asDouble(json['avg_confidence']),
      remainingFlags: _asInt(json['remaining_flags']),
    );
  }
}

class ChapterVelocityReportModel {
  const ChapterVelocityReportModel({
    required this.totalPages,
    required this.reviewedPages,
    required this.totalBlocks,
    required this.reviewedBlocks,
    required this.overallCompletionPct,
    required this.blocksPerHour,
    required this.pagesPerHour,
    required this.estimatedRemainingHours,
    required this.chapters,
  });

  final int totalPages;
  final int reviewedPages;
  final int totalBlocks;
  final int reviewedBlocks;
  final double overallCompletionPct;
  final double blocksPerHour;
  final double pagesPerHour;
  final double estimatedRemainingHours;
  final List<ChapterProgressModel> chapters;

  factory ChapterVelocityReportModel.fromJson(Map<String, dynamic> json) {
    final rawChapters = json['chapters'];
    return ChapterVelocityReportModel(
      totalPages: _asInt(json['total_pages']),
      reviewedPages: _asInt(json['reviewed_pages']),
      totalBlocks: _asInt(json['total_blocks']),
      reviewedBlocks: _asInt(json['reviewed_blocks']),
      overallCompletionPct: _asDouble(json['overall_completion_pct']),
      blocksPerHour: _asDouble(json['blocks_per_hour']),
      pagesPerHour: _asDouble(json['pages_per_hour']),
      estimatedRemainingHours: _asDouble(json['estimated_remaining_hours']),
      chapters: rawChapters is List
          ? rawChapters
                .map((e) => ChapterProgressModel.fromJson(_asMap(e)))
                .toList(growable: false)
          : const <ChapterProgressModel>[],
    );
  }
}

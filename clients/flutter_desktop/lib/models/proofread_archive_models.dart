/// Typed data models for the Sigil-style Proofreading Workbench (`scribeforge proofread`)
/// and Portable `.sfbundle` Archive Studio (`scribeforge archive`).

class CharacterFrequencyItem {
  const CharacterFrequencyItem({
    required this.char,
    required this.codepoint,
    required this.count,
    required this.samplePages,
  });

  final String char;
  final String codepoint;
  final int count;
  final List<int> samplePages;

  factory CharacterFrequencyItem.fromJson(Map<String, dynamic> json) {
    final pagesRaw = json['sample_pages'];
    return CharacterFrequencyItem(
      char: (json['char'] ?? '').toString(),
      codepoint: (json['codepoint'] ?? '').toString(),
      count: (json['count'] as num?)?.toInt() ?? 0,
      samplePages: pagesRaw is List
          ? pagesRaw.map((e) => (e as num).toInt()).toList(growable: false)
          : const <int>[],
    );
  }
}

class ScannoSuspicionItem {
  const ScannoSuspicionItem({
    required this.kind,
    required this.pageIndex,
    required this.lineIndex,
    required this.token,
    required this.context,
    required this.reason,
  });

  final String kind;
  final int pageIndex;
  final int lineIndex;
  final String token;
  final String context;
  final String reason;

  int get pageNumber => pageIndex + 1;

  factory ScannoSuspicionItem.fromJson(Map<String, dynamic> json) {
    return ScannoSuspicionItem(
      kind: (json['kind'] ?? '').toString(),
      pageIndex: (json['page_index'] as num?)?.toInt() ?? 0,
      lineIndex: (json['line_index'] as num?)?.toInt() ?? 0,
      token: (json['token'] ?? json['snippet'] ?? '').toString(),
      context: (json['context'] ?? '').toString(),
      reason: (json['reason'] ?? '').toString(),
    );
  }
}

class TypographyFindingItem {
  const TypographyFindingItem({
    required this.ruleId,
    required this.severity,
    required this.pageIndex,
    required this.lineIndex,
    required this.message,
    required this.snippet,
    this.suggestion = '',
  });

  final String ruleId;
  final String severity;
  final int pageIndex;
  final int lineIndex;
  final String message;
  final String snippet;
  final String suggestion;

  int get pageNumber => pageIndex + 1;

  factory TypographyFindingItem.fromJson(Map<String, dynamic> json) {
    return TypographyFindingItem(
      ruleId: (json['rule_id'] ?? '').toString(),
      severity: (json['severity'] ?? 'info').toString(),
      pageIndex: (json['page_index'] as num?)?.toInt() ?? 0,
      lineIndex: (json['line_index'] as num?)?.toInt() ?? 0,
      message: (json['message'] ?? '').toString(),
      snippet: (json['snippet'] ?? json['context'] ?? '').toString(),
      suggestion: (json['suggestion'] ?? '').toString(),
    );
  }
}

class ProofreadScanReport {
  const ProofreadScanReport({
    required this.bookTitle,
    required this.bookDigest,
    required this.totalPages,
    required this.totalLines,
    required this.totalChars,
    required this.uniqueChars,
    required this.scriptCounts,
    required this.topCharacters,
    required this.rareCharacters,
    required this.scannoSuspicions,
    required this.typographyFindings,
    required this.typographyTotalFindings,
  });

  final String bookTitle;
  final String bookDigest;
  final int totalPages;
  final int totalLines;
  final int totalChars;
  final int uniqueChars;
  final Map<String, int> scriptCounts;
  final List<CharacterFrequencyItem> topCharacters;
  final List<CharacterFrequencyItem> rareCharacters;
  final List<ScannoSuspicionItem> scannoSuspicions;
  final List<TypographyFindingItem> typographyFindings;
  final int typographyTotalFindings;

  factory ProofreadScanReport.fromJson(Map<String, dynamic> json) {
    final scriptRaw = json['script_counts'];
    final scriptMap = <String, int>{};
    if (scriptRaw is Map) {
      for (final entry in scriptRaw.entries) {
        scriptMap[entry.key.toString()] = (entry.value as num?)?.toInt() ?? 0;
      }
    }

    final topRaw =
        json['top_characters'] as List<dynamic>? ?? const <dynamic>[];
    final rareRaw =
        json['rare_characters'] as List<dynamic>? ?? const <dynamic>[];
    final scannoRaw =
        json['scanno_suspicions'] as List<dynamic>? ?? const <dynamic>[];
    final typoMap =
        json['typography_audit'] as Map<String, dynamic>? ??
        const <String, dynamic>{};
    final typoSummary =
        typoMap['summary'] as Map<String, dynamic>? ??
        const <String, dynamic>{};
    final typoFindingsRaw =
        typoMap['findings'] as List<dynamic>? ?? const <dynamic>[];

    final findings = typoFindingsRaw
        .whereType<Map<String, dynamic>>()
        .map(TypographyFindingItem.fromJson)
        .toList(growable: false);

    return ProofreadScanReport(
      bookTitle: (json['book_title'] ?? '').toString(),
      bookDigest: (json['book_digest'] ?? '').toString(),
      totalPages: (json['total_pages'] as num?)?.toInt() ?? 0,
      totalLines: (json['total_lines'] as num?)?.toInt() ?? 0,
      totalChars: (json['total_chars'] as num?)?.toInt() ?? 0,
      uniqueChars: (json['unique_chars'] as num?)?.toInt() ?? 0,
      scriptCounts: scriptMap,
      topCharacters: topRaw
          .whereType<Map<String, dynamic>>()
          .map(CharacterFrequencyItem.fromJson)
          .toList(growable: false),
      rareCharacters: rareRaw
          .whereType<Map<String, dynamic>>()
          .map(CharacterFrequencyItem.fromJson)
          .toList(growable: false),
      scannoSuspicions: scannoRaw
          .whereType<Map<String, dynamic>>()
          .map(ScannoSuspicionItem.fromJson)
          .toList(growable: false),
      typographyFindings: findings,
      typographyTotalFindings:
          (typoSummary['total_findings'] as num?)?.toInt() ?? findings.length,
    );
  }
}

class ReplacePreviewMatch {
  const ReplacePreviewMatch({
    required this.matchId,
    required this.pageIndex,
    required this.lineIndex,
    required this.role,
    required this.matchedText,
    required this.replacementText,
    required this.contextBefore,
    required this.contextAfter,
    required this.lineBefore,
    required this.lineAfter,
  });

  final String matchId;
  final int pageIndex;
  final int lineIndex;
  final String role;
  final String matchedText;
  final String replacementText;
  final String contextBefore;
  final String contextAfter;
  final String lineBefore;
  final String lineAfter;

  int get pageNumber => pageIndex + 1;

  factory ReplacePreviewMatch.fromJson(Map<String, dynamic> json) {
    return ReplacePreviewMatch(
      matchId: (json['match_id'] ?? '').toString(),
      pageIndex: (json['page_index'] as num?)?.toInt() ?? 0,
      lineIndex: (json['line_index'] as num?)?.toInt() ?? 0,
      role: (json['role'] ?? 'body').toString(),
      matchedText: (json['matched_text'] ?? '').toString(),
      replacementText: (json['replacement_text'] ?? '').toString(),
      contextBefore: (json['context_before'] ?? '').toString(),
      contextAfter: (json['context_after'] ?? '').toString(),
      lineBefore: (json['line_before'] ?? '').toString(),
      lineAfter: (json['line_after'] ?? '').toString(),
    );
  }
}

class ReplacePreviewPlan {
  const ReplacePreviewPlan({
    required this.planId,
    required this.bookTitle,
    required this.sourceDigest,
    required this.pattern,
    required this.replacement,
    required this.isRegex,
    required this.caseSensitive,
    required this.scopes,
    required this.matchCount,
    required this.affectedPageCount,
    required this.truncated,
    required this.matches,
  });

  final String planId;
  final String bookTitle;
  final String sourceDigest;
  final String pattern;
  final String replacement;
  final bool isRegex;
  final bool caseSensitive;
  final List<String> scopes;
  final int matchCount;
  final int affectedPageCount;
  final bool truncated;
  final List<ReplacePreviewMatch> matches;

  factory ReplacePreviewPlan.fromJson(Map<String, dynamic> json) {
    final matchesRaw = json['matches'] as List<dynamic>? ?? const <dynamic>[];
    final scopesRaw = json['scopes'] as List<dynamic>? ?? const <dynamic>[];
    final parsedMatches = matchesRaw
        .whereType<Map<String, dynamic>>()
        .map(ReplacePreviewMatch.fromJson)
        .toList(growable: false);
    return ReplacePreviewPlan(
      planId: (json['plan_id'] ?? '').toString(),
      bookTitle: (json['book_title'] ?? '').toString(),
      sourceDigest: (json['source_digest'] ?? '').toString(),
      pattern: (json['pattern'] ?? '').toString(),
      replacement: (json['replacement'] ?? '').toString(),
      isRegex: json['is_regex'] == true,
      caseSensitive: json['case_sensitive'] != false,
      scopes: scopesRaw.map((e) => e.toString()).toList(growable: false),
      matchCount:
          (json['match_count'] as num?)?.toInt() ?? parsedMatches.length,
      affectedPageCount: (json['affected_page_count'] as num?)?.toInt() ?? 0,
      truncated: json['truncated'] == true,
      matches: parsedMatches,
    );
  }
}

class ReplaceApplyResult {
  const ReplaceApplyResult({
    required this.status,
    required this.batchId,
    required this.appliedCount,
    required this.skippedCount,
    required this.beforeDigest,
    required this.afterDigest,
  });

  final String status;
  final String batchId;
  final int appliedCount;
  final int skippedCount;
  final String beforeDigest;
  final String afterDigest;

  factory ReplaceApplyResult.fromJson(Map<String, dynamic> json) {
    return ReplaceApplyResult(
      status: (json['status'] ?? 'applied').toString(),
      batchId: (json['batch_id'] ?? '').toString(),
      appliedCount: (json['applied_count'] as num?)?.toInt() ?? 0,
      skippedCount: (json['skipped_count'] as num?)?.toInt() ?? 0,
      beforeDigest: (json['before_digest'] ?? '').toString(),
      afterDigest: (json['after_digest'] ?? '').toString(),
    );
  }
}

class ReplaceRollbackResult {
  const ReplaceRollbackResult({
    required this.status,
    required this.batchId,
    required this.restoredDigest,
    required this.revertedLines,
  });

  final String status;
  final String batchId;
  final String restoredDigest;
  final int revertedLines;

  factory ReplaceRollbackResult.fromJson(Map<String, dynamic> json) {
    return ReplaceRollbackResult(
      status: (json['status'] ?? 'reverted').toString(),
      batchId: (json['batch_id'] ?? '').toString(),
      restoredDigest: (json['restored_digest'] ?? '').toString(),
      revertedLines: (json['reverted_lines'] as num?)?.toInt() ?? 0,
    );
  }
}

class HeadingNormalizeResult {
  const HeadingNormalizeResult({
    required this.plan,
    required this.applied,
    this.batchId,
  });

  final ReplacePreviewPlan plan;
  final bool applied;
  final String? batchId;

  factory HeadingNormalizeResult.fromJson(Map<String, dynamic> json) {
    final planMap =
        json['plan'] as Map<String, dynamic>? ?? const <String, dynamic>{};
    return HeadingNormalizeResult(
      plan: ReplacePreviewPlan.fromJson(planMap),
      applied: json['applied'] == true,
      batchId: json['batch_id']?.toString(),
    );
  }
}

class ProofreadHistoryItem {
  const ProofreadHistoryItem({
    required this.batchId,
    required this.appliedAt,
    required this.reverted,
    required this.revertedAt,
    required this.pattern,
    required this.replacement,
    required this.isRegex,
    required this.appliedCount,
    required this.deltaCount,
  });

  final String batchId;
  final String appliedAt;
  final bool reverted;
  final String? revertedAt;
  final String pattern;
  final String replacement;
  final bool isRegex;
  final int appliedCount;
  final int deltaCount;

  factory ProofreadHistoryItem.fromJson(Map<String, dynamic> json) {
    final record =
        json['record'] as Map<String, dynamic>? ?? const <String, dynamic>{};
    final deltas = record['deltas'] as List<dynamic>? ?? const <dynamic>[];
    return ProofreadHistoryItem(
      batchId: (record['batch_id'] ?? '').toString(),
      appliedAt: (json['applied_at'] ?? '').toString(),
      reverted: json['reverted'] == true,
      revertedAt: json['reverted_at']?.toString(),
      pattern: (record['pattern'] ?? '').toString(),
      replacement: (record['replacement'] ?? '').toString(),
      isRegex: record['is_regex'] == true,
      appliedCount: (record['applied_count'] as num?)?.toInt() ?? 0,
      deltaCount: deltas.length,
    );
  }
}

class SfBundleExportReport {
  const SfBundleExportReport({
    required this.outputPath,
    required this.pageCount,
    required this.chapterCount,
    required this.archiveBytes,
    required this.archiveSha256,
  });

  final String outputPath;
  final int pageCount;
  final int chapterCount;
  final int archiveBytes;
  final String archiveSha256;

  factory SfBundleExportReport.fromJson(Map<String, dynamic> json) {
    return SfBundleExportReport(
      outputPath: (json['output_path'] ?? '').toString(),
      pageCount: (json['page_count'] as num?)?.toInt() ?? 0,
      chapterCount: (json['chapter_count'] as num?)?.toInt() ?? 0,
      archiveBytes: (json['archive_bytes'] as num?)?.toInt() ?? 0,
      archiveSha256: (json['archive_sha256'] ?? '').toString(),
    );
  }
}

class SfBundleVerifyReport {
  const SfBundleVerifyReport({
    required this.valid,
    required this.verifiedEntries,
    required this.errors,
  });

  final bool valid;
  final int verifiedEntries;
  final List<String> errors;

  factory SfBundleVerifyReport.fromJson(Map<String, dynamic> json) {
    final errRaw = json['errors'] as List<dynamic>? ?? const <dynamic>[];
    return SfBundleVerifyReport(
      valid: json['valid'] == true,
      verifiedEntries: (json['verified_entries'] as num?)?.toInt() ?? 0,
      errors: errRaw.map((e) => e.toString()).toList(growable: false),
    );
  }
}

class SfBundleRestoreReport {
  const SfBundleRestoreReport({
    required this.status,
    required this.schemaVersion,
    required this.title,
    required this.author,
    required this.language,
    required this.pageCount,
    required this.chapterCount,
    required this.imageCount,
    required this.hasColophon,
    this.reexportedEpub,
    this.reexportedEpubBytes = 0,
  });

  final String status;
  final String schemaVersion;
  final String title;
  final String author;
  final String language;
  final int pageCount;
  final int chapterCount;
  final int imageCount;
  final bool hasColophon;
  final String? reexportedEpub;
  final int reexportedEpubBytes;

  factory SfBundleRestoreReport.fromJson(Map<String, dynamic> json) {
    final meta =
        json['metadata'] as Map<String, dynamic>? ?? const <String, dynamic>{};
    return SfBundleRestoreReport(
      status: (json['status'] ?? 'restored').toString(),
      schemaVersion: (json['schema_version'] ?? '').toString(),
      title: (meta['title'] ?? '').toString(),
      author: (meta['author'] ?? '').toString(),
      language: (meta['language'] ?? '').toString(),
      pageCount: (json['page_count'] as num?)?.toInt() ?? 0,
      chapterCount: (json['chapter_count'] as num?)?.toInt() ?? 0,
      imageCount: (json['image_count'] as num?)?.toInt() ?? 0,
      hasColophon: json['has_colophon'] == true,
      reexportedEpub: json['reexported_epub']?.toString(),
      reexportedEpubBytes:
          (json['reexported_epub_bytes'] as num?)?.toInt() ?? 0,
    );
  }
}

import 'dart:convert';

import '../models/proofread_archive_models.dart';
import 'cli_executor.dart';

typedef ProofreadJsonRunner = Future<Map<String, dynamic>> Function(
  List<String> arguments,
);

class ProofreadArchiveFailure implements Exception {
  const ProofreadArchiveFailure(this.exitCode, this.diagnostic);

  final int exitCode;
  final String diagnostic;

  @override
  String toString() => diagnostic.isEmpty
      ? '校对/归档命令执行失败（退出码 $exitCode）。'
      : '校对/归档命令执行失败（退出码 $exitCode）：$diagnostic';
}

/// Live CLI bridge for `scribeforge proofread` (Sigil-style CJK lint, Dry-Run
/// ReplaceAll, heading normalization, atomic rollback) and `scribeforge archive`
/// (portable `.sfbundle` export, SHA-256 verification, and EPUB 3 re-export).
class ProofreadArchiveService {
  const ProofreadArchiveService({
    this.executor,
    this.executable = 'scribeforge',
    this.jsonRunner,
  });

  final ScribeForgeCliExecutor? executor;
  final String executable;
  final ProofreadJsonRunner? jsonRunner;

  Future<Map<String, dynamic>> _runJson(
    List<String> arguments, {
    bool allowNonZeroJson = false,
  }) async {
    final override = jsonRunner;
    if (override != null) {
      return override(arguments);
    }
    final runner = executor;
    if (runner == null) {
      throw const ProofreadArchiveFailure(-1, '未配置 CLI 执行器。');
    }
    final output = StringBuffer();
    final diagnostics = StringBuffer();
    const responseLimit = 8 * 1024 * 1024;
    var oversized = false;
    final exitCode = await runner.run(
      executable: executable,
      arguments: arguments,
      onOutput: (chunk) {
        if (oversized || output.length + chunk.length > responseLimit) {
          oversized = true;
          return;
        }
        output.write(chunk);
      },
      onError: (chunk) {
        final remaining = 4500 - diagnostics.length;
        if (remaining > 0) {
          diagnostics.write(
            chunk.length > remaining ? chunk.substring(0, remaining) : chunk,
          );
        }
      },
    );
    if (oversized) {
      throw const FormatException('CLI 返回的 JSON 数据超过安全读取上限。');
    }
    final raw = output.toString().trim();
    if (exitCode != 0) {
      if (allowNonZeroJson && raw.isNotEmpty) {
        try {
          final parsed = jsonDecode(raw);
          if (parsed is Map<String, dynamic>) {
            return parsed;
          }
        } catch (_) {
          // Fall through to failure.
        }
      }
      throw ProofreadArchiveFailure(exitCode, diagnostics.toString().trim());
    }
    if (raw.isEmpty) {
      throw const FormatException('CLI 未返回任何 JSON 输出。');
    }
    final decoded = jsonDecode(raw);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('CLI 返回的 JSON 根结构不是对象。');
    }
    return decoded;
  }

  List<String> _sourceArgs({
    String? storePath,
    String? bundlePath,
    int? projectId,
  }) {
    final trimmedBundle = bundlePath?.trim() ?? '';
    final trimmedStore = storePath?.trim() ?? '';
    if (trimmedBundle.isNotEmpty) {
      return <String>['--bundle', trimmedBundle];
    }
    if (trimmedStore.isNotEmpty) {
      return <String>[
        '--store',
        trimmedStore,
        if (projectId != null) ...<String>['--project-id', '$projectId'],
      ];
    }
    throw ArgumentError('必须提供 storePath 或 bundlePath。');
  }

  Future<ProofreadScanReport> scan({
    String? storePath,
    String? bundlePath,
    int? projectId,
    int topLimit = 50,
    int rareMaxCount = 1,
  }) async {
    final json = await _runJson(<String>[
      'proofread',
      'scan',
      ..._sourceArgs(
        storePath: storePath,
        bundlePath: bundlePath,
        projectId: projectId,
      ),
      '--top-limit',
      '$topLimit',
      '--rare-max-count',
      '$rareMaxCount',
      '--json',
    ]);
    return ProofreadScanReport.fromJson(json);
  }

  Future<ReplacePreviewPlan> previewReplace({
    String? storePath,
    String? bundlePath,
    int? projectId,
    required String pattern,
    required String replacement,
    bool isRegex = false,
    bool ignoreCase = false,
    List<String> scopes = const <String>[],
    int maxMatches = 2000,
  }) async {
    final args = <String>[
      'proofread',
      'replace-preview',
      ..._sourceArgs(
        storePath: storePath,
        bundlePath: bundlePath,
        projectId: projectId,
      ),
      '--pattern',
      pattern,
      '--replacement',
      replacement,
      if (isRegex) '--regex',
      if (ignoreCase) '--ignore-case',
      for (final scope in scopes) ...<String>['--scope', scope],
      '--max-matches',
      '$maxMatches',
      '--json',
    ];
    final json = await _runJson(args);
    return ReplacePreviewPlan.fromJson(json);
  }

  Future<ReplaceApplyResult> applyReplace({
    required String bundlePath,
    required String pattern,
    required String replacement,
    bool isRegex = false,
    bool ignoreCase = false,
    List<String> scopes = const <String>[],
    List<String> includeIds = const <String>[],
    List<String> excludeIds = const <String>[],
    String? expectedDigest,
    String? outPath,
  }) async {
    final args = <String>[
      'proofread',
      'replace-apply',
      '--bundle',
      bundlePath.trim(),
      '--pattern',
      pattern,
      '--replacement',
      replacement,
      if (isRegex) '--regex',
      if (ignoreCase) '--ignore-case',
      for (final scope in scopes) ...<String>['--scope', scope],
      for (final id in includeIds) ...<String>['--include-id', id],
      for (final id in excludeIds) ...<String>['--exclude-id', id],
      if (expectedDigest != null &&
          expectedDigest.trim().isNotEmpty) ...<String>[
        '--expected-digest',
        expectedDigest.trim(),
      ],
      if (outPath != null && outPath.trim().isNotEmpty) ...<String>[
        '--out',
        outPath.trim(),
      ],
      '--json',
    ];
    final json = await _runJson(args);
    return ReplaceApplyResult.fromJson(json);
  }

  Future<List<ProofreadHistoryItem>> listHistory({
    required String bundlePath,
  }) async {
    final json = await _runJson(<String>[
      'proofread',
      'history',
      '--bundle',
      bundlePath.trim(),
      '--json',
    ]);
    final entries = json['entries'] as List<dynamic>? ?? const <dynamic>[];
    return entries
        .whereType<Map<String, dynamic>>()
        .map(ProofreadHistoryItem.fromJson)
        .toList(growable: false);
  }

  Future<ReplaceRollbackResult> rollbackBatch({
    required String bundlePath,
    required String batchId,
  }) async {
    final json = await _runJson(<String>[
      'proofread',
      'replace-rollback',
      '--bundle',
      bundlePath.trim(),
      '--batch-id',
      batchId.trim(),
      '--json',
    ]);
    return ReplaceRollbackResult.fromJson(json);
  }

  Future<HeadingNormalizeResult> normalizeHeadings({
    required String bundlePath,
    bool apply = false,
    List<String> includeIds = const <String>[],
    List<String> excludeIds = const <String>[],
    String? outPath,
  }) async {
    final args = <String>[
      'proofread',
      'normalize-headings',
      '--bundle',
      bundlePath.trim(),
      if (apply) '--apply',
      for (final id in includeIds) ...<String>['--include-id', id],
      for (final id in excludeIds) ...<String>['--exclude-id', id],
      if (outPath != null && outPath.trim().isNotEmpty) ...<String>[
        '--out',
        outPath.trim(),
      ],
      '--json',
    ];
    final json = await _runJson(args);
    return HeadingNormalizeResult.fromJson(json);
  }

  Future<SfBundleExportReport> exportBundle({
    required String storePath,
    required String outPath,
    int? projectId,
    String author = '',
    String language = 'zh-CN',
    String subtitle = '',
    String publisher = '',
    String isbn = '',
  }) async {
    final args = <String>[
      'archive',
      'export',
      '--store',
      storePath.trim(),
      '--out',
      outPath.trim(),
      if (projectId != null) ...<String>['--project-id', '$projectId'],
      if (author.trim().isNotEmpty) ...<String>['--author', author.trim()],
      if (language.trim().isNotEmpty) ...<String>[
        '--language',
        language.trim(),
      ],
      if (subtitle.trim().isNotEmpty) ...<String>[
        '--subtitle',
        subtitle.trim(),
      ],
      if (publisher.trim().isNotEmpty) ...<String>[
        '--publisher',
        publisher.trim(),
      ],
      if (isbn.trim().isNotEmpty) ...<String>['--isbn', isbn.trim()],
      '--json',
    ];
    final json = await _runJson(args);
    return SfBundleExportReport.fromJson(json);
  }

  Future<SfBundleVerifyReport> verifyBundle({
    required String bundlePath,
  }) async {
    // `archive verify` returns exit code 1 when `valid` is false while still
    // emitting the structured JSON report on stdout.
    final json = await _runJson(<String>[
      'archive',
      'verify',
      bundlePath.trim(),
      '--json',
    ], allowNonZeroJson: true);
    return SfBundleVerifyReport.fromJson(json);
  }

  Future<SfBundleRestoreReport> restoreBundle({
    required String bundlePath,
    String? reexportEpubPath,
    String layout = 'chapter',
  }) async {
    final args = <String>[
      'archive',
      'restore',
      bundlePath.trim(),
      if (reexportEpubPath != null &&
          reexportEpubPath.trim().isNotEmpty) ...<String>[
        '--reexport-epub',
        reexportEpubPath.trim(),
      ],
      '--layout',
      layout,
      '--json',
    ];
    final json = await _runJson(args);
    return SfBundleRestoreReport.fromJson(json);
  }
}

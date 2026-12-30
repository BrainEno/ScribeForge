/// UTF-8 safe, concurrency-safe, timeout- and cancellation-aware bridge calling
/// ScribeForge commercial analysis and SQLite project CLI subcommands.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import '../models/book_preflight_model.dart';
import '../models/commercial_maturity_models.dart';
import '../models/ignore_region_models.dart';
import '../models/layout_structure_inspector.dart';
import '../models/publishing_theme_catalog.dart';
import '../models/scan_restoration_lab.dart';

class ProAnalysisException implements Exception {
  const ProAnalysisException({
    required this.message,
    required this.command,
    this.exitCode,
    this.stderr = '',
    this.isTimeout = false,
    this.isCancelled = false,
  });

  final String message;
  final List<String> command;
  final int? exitCode;
  final String stderr;
  final bool isTimeout;
  final bool isCancelled;

  @override
  String toString() {
    final codeText = exitCode != null ? ' (exit=$exitCode)' : '';
    final errText = stderr.trim().isNotEmpty ? ': ${stderr.trim()}' : '';
    return 'ProAnalysisException$codeText: $message$errText';
  }
}

class ProjectStudioSnapshot {
  const ProjectStudioSnapshot({
    required this.hasProject,
    required this.hasRealOcr,
    required this.projectId,
    required this.bookTitle,
    required this.pageCount,
    required this.ocrBlockCount,
    required this.rawJson,
    this.message = '',
    this.schemaVersion = '1.0',
  });

  final bool hasProject;
  final bool hasRealOcr;
  final int? projectId;
  final String bookTitle;
  final int pageCount;
  final int ocrBlockCount;
  final Map<String, dynamic> rawJson;
  final String message;
  final String schemaVersion;

  factory ProjectStudioSnapshot.fromJson(Map<String, dynamic> json) {
    return ProjectStudioSnapshot(
      hasProject: json['has_project'] as bool? ?? false,
      hasRealOcr: json['has_real_ocr'] as bool? ?? false,
      projectId: (json['project_id'] as num?)?.toInt(),
      bookTitle: json['book_title'] as String? ?? '',
      pageCount: (json['page_count'] as num?)?.toInt() ?? 0,
      ocrBlockCount: (json['ocr_block_count'] as num?)?.toInt() ?? 0,
      rawJson: json,
      message: json['message'] as String? ?? '',
      schemaVersion: json['schema_version'] as String? ?? '1.0',
    );
  }
}

class ScanRestorePreviewResult {
  const ScanRestorePreviewResult({
    required this.beforeImagePath,
    required this.afterImagePath,
    required this.profile,
    required this.qualityBefore,
    required this.qualityAfter,
    required this.qualityDelta,
    required this.dewarpApplied,
    required this.dewarpFallbackReason,
    this.schemaVersion = '1.0',
  });

  final String beforeImagePath;
  final String afterImagePath;
  final String profile;
  final double qualityBefore;
  final double qualityAfter;
  final double qualityDelta;
  final bool dewarpApplied;
  final String dewarpFallbackReason;
  final String schemaVersion;

  factory ScanRestorePreviewResult.fromJson(Map<String, dynamic> json) {
    return ScanRestorePreviewResult(
      beforeImagePath: json['before_image'] as String? ?? '',
      afterImagePath: json['after_image'] as String? ?? '',
      profile: json['profile'] as String? ?? 'balanced',
      qualityBefore: (json['quality_before'] as num?)?.toDouble() ?? 0.0,
      qualityAfter: (json['quality_after'] as num?)?.toDouble() ?? 0.0,
      qualityDelta: (json['quality_delta'] as num?)?.toDouble() ?? 0.0,
      dewarpApplied: json['dewarp_applied'] as bool? ?? false,
      dewarpFallbackReason: json['dewarp_fallback_reason'] as String? ?? '',
      schemaVersion: json['schema_version'] as String? ?? '1.0',
    );
  }
}

class _InFlightRequest {
  Process? process;
  bool cancelled = false;

  void cancel() {
    cancelled = true;
    final proc = process;
    if (proc != null) {
      proc.kill();
    }
  }
}

class ProAnalysisService {
  ProAnalysisService({
    String? pythonExecutable,
    this.workingDirectory,
    this.timeout = const Duration(seconds: 120),
    this.onProgress,
    this.serializeRequests = false,
  }) : pythonExecutable = pythonExecutable ?? _resolveDefaultPython();

  final String pythonExecutable;
  final String? workingDirectory;
  final Duration timeout;
  final void Function(String stageMessage)? onProgress;
  final bool serializeRequests;

  int _nextRequestId = 0;
  final Map<int, _InFlightRequest> _inFlight = <int, _InFlightRequest>{};
  Future<void> _serialTail = Future<void>.value();

  int get activeRequestCount => _inFlight.length;

  static String _resolveDefaultPython() {
    final envOverride = Platform.environment['SCRIBEFORGE_PYTHON']?.trim();
    if (envOverride != null && envOverride.isNotEmpty) {
      return envOverride;
    }
    if (Platform.isWindows) {
      return 'python';
    }
    return 'python3';
  }

  void cancelActive() {
    for (final handle in _inFlight.values.toList(growable: false)) {
      handle.cancel();
    }
  }

  Map<String, String> _utf8Env() {
    return <String, String>{
      ...Platform.environment,
      'PYTHONUTF8': '1',
      'PYTHONIOENCODING': 'utf-8',
    };
  }

  Future<Map<String, dynamic>> _runJsonCommand(
    List<String> subcommandArgs, {
    Set<int> acceptedExitCodes = const <int>{0},
    String? progressLabel,
    bool allowList = false,
  }) {
    if (!serializeRequests) {
      return _executeJsonCommand(
        subcommandArgs,
        acceptedExitCodes: acceptedExitCodes,
        progressLabel: progressLabel,
        allowList: allowList,
      );
    }
    final completer = Completer<Map<String, dynamic>>();
    _serialTail = _serialTail.then((_) async {
      try {
        final result = await _executeJsonCommand(
          subcommandArgs,
          acceptedExitCodes: acceptedExitCodes,
          progressLabel: progressLabel,
          allowList: allowList,
        );
        completer.complete(result);
      } catch (e, st) {
        completer.completeError(e, st);
      }
    });
    return completer.future;
  }

  Future<Map<String, dynamic>> _executeJsonCommand(
    List<String> subcommandArgs, {
    Set<int> acceptedExitCodes = const <int>{0},
    String? progressLabel,
    bool allowList = false,
  }) async {
    final args = <String>['-m', 'scribeforge', ...subcommandArgs];
    final fullCommand = <String>[pythonExecutable, ...args];

    final wd = workingDirectory;
    if (wd != null && wd.isNotEmpty && !Directory(wd).existsSync()) {
      throw ProAnalysisException(
        message: 'Working directory does not exist: $wd',
        command: fullCommand,
      );
    }

    if (progressLabel != null) {
      onProgress?.call(progressLabel);
    }

    final reqId = ++_nextRequestId;
    final handle = _InFlightRequest();
    _inFlight[reqId] = handle;

    Process process;
    try {
      process = await Process.start(
        pythonExecutable,
        args,
        workingDirectory: wd,
        environment: _utf8Env(),
      );
    } on ProcessException catch (e) {
      _inFlight.remove(reqId);
      throw ProAnalysisException(
        message: 'Failed to launch Python backend: ${e.message}',
        command: fullCommand,
        exitCode: e.errorCode,
      );
    } on OSError catch (e) {
      _inFlight.remove(reqId);
      throw ProAnalysisException(
        message: 'OS error launching Python backend: ${e.message}',
        command: fullCommand,
        exitCode: e.errorCode,
      );
    }

    handle.process = process;
    if (handle.cancelled) {
      process.kill();
    }

    final stdoutFuture = process.stdout
        .transform(utf8.decoder)
        .join()
        .catchError((_) => '');
    final stderrFuture = process.stderr
        .transform(utf8.decoder)
        .join()
        .catchError((_) => '');

    int exitCode;
    try {
      exitCode = await process.exitCode.timeout(timeout);
    } on TimeoutException {
      process.kill();
      await Future.wait<void>(<Future<void>>[
        stdoutFuture.timeout(const Duration(seconds: 2), onTimeout: () => ''),
        stderrFuture.timeout(const Duration(seconds: 2), onTimeout: () => ''),
      ]);
      _inFlight.remove(reqId);
      throw ProAnalysisException(
        message: 'Backend analysis timed out after ${timeout.inSeconds}s',
        command: fullCommand,
        isTimeout: true,
      );
    } finally {
      _inFlight.remove(reqId);
    }

    final stdoutText = await stdoutFuture;
    final stderrText = await stderrFuture;

    if (handle.cancelled) {
      throw ProAnalysisException(
        message: 'Backend analysis was cancelled by user',
        command: fullCommand,
        exitCode: exitCode,
        stderr: stderrText,
        isCancelled: true,
      );
    }

    if (!acceptedExitCodes.contains(exitCode)) {
      throw ProAnalysisException(
        message: 'Backend command failed',
        command: fullCommand,
        exitCode: exitCode,
        stderr: stderrText,
      );
    }

    try {
      final decoded = jsonDecode(stdoutText);
      if (decoded is Map<String, dynamic>) {
        return decoded;
      }
      if (allowList && decoded is List<dynamic>) {
        return <String, dynamic>{'items': decoded};
      }
      throw const FormatException('Expected JSON object from backend');
    } on FormatException catch (e) {
      throw ProAnalysisException(
        message: 'Invalid JSON returned by backend: ${e.message}',
        command: fullCommand,
        exitCode: exitCode,
        stderr: stderrText,
      );
    }
  }

  Future<ScanAuditSummary> runScanAudit(String targetPath) async {
    final decoded = await _runJsonCommand(<String>[
      'scan-audit',
      targetPath,
      '--json',
    ], progressLabel: '正在执行扫描质量诊断…');
    return ScanAuditSummary.fromJson(decoded);
  }

  Future<LayoutAnalysisSnapshot> runLayoutAnalyze(
    String inputJsonPath, {
    bool interleaveBilingual = false,
  }) async {
    final args = <String>[
      'layout-analyze',
      inputJsonPath,
      '--json',
      if (interleaveBilingual) '--interleave-bilingual',
    ];
    final decoded = await _runJsonCommand(args, progressLabel: '正在分析版面与阅读顺序…');
    return LayoutAnalysisSnapshot.fromCliJson(decoded);
  }

  Future<BookPreflightScorecard> runBookPreflight(String inputJsonPath) async {
    final decoded = await _runJsonCommand(
      <String>['preflight-book', inputJsonPath, '--format', 'json'],
      acceptedExitCodes: const <int>{0, 2},
      progressLabel: '正在执行六维出版预检…',
    );
    return BookPreflightScorecard.fromJson(decoded);
  }

  Future<List<PublishingThemeItem>> listPublishingThemes() async {
    final decoded = await _runJsonCommand(<String>[
      'themes-list',
      '--json',
    ], progressLabel: '正在加载出版主题目录…');
    final raw = (decoded['themes'] as List<dynamic>? ?? const <dynamic>[])
        .whereType<Map<String, dynamic>>();
    return raw.map(PublishingThemeItem.fromJson).toList(growable: false);
  }

  Future<ProjectStudioSnapshot> loadProjectStudioSnapshot(
    String storePath, {
    int? projectId,
  }) async {
    final args = <String>[
      'project-studio-snapshot',
      storePath,
      '--json',
      if (projectId != null) ...<String>['--project-id', '$projectId'],
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: '正在读取 SQLite 项目真实数据…',
    );
    return ProjectStudioSnapshot.fromJson(decoded);
  }

  Future<Map<String, dynamic>> applyProofingDecision({
    required String storePath,
    required int projectId,
    required int pageIndex,
    required int blockIndex,
    required String finalText,
    String ruleId = '',
    String action = 'apply',
  }) async {
    return _runJsonCommand(<String>[
      'apply-proofing-decision',
      storePath,
      '--project-id',
      '$projectId',
      '--page-index',
      '$pageIndex',
      '--block-index',
      '$blockIndex',
      '--final-text',
      finalText,
      '--rule-id',
      ruleId,
      '--action',
      action,
      '--json',
    ], progressLabel: '正在写入校对决策到项目证据链…');
  }

  Future<ScanRestorePreviewResult> runScanRestorePreview({
    required String imagePath,
    required String outputDir,
    String profile = 'balanced',
  }) async {
    final decoded = await _runJsonCommand(<String>[
      'scan-restore-preview',
      imagePath,
      '--output-dir',
      outputDir,
      '--profile',
      profile,
      '--json',
    ], progressLabel: '正在生成真实扫描修复前后对比图…');
    return ScanRestorePreviewResult.fromJson(decoded);
  }

  Future<Map<String, dynamic>> runCommercialPipeline({
    required String scanTarget,
    required String workDir,
    required String title,
    String author = '',
    String publisher = '',
    String isbn13 = '',
    String language = 'zh-Hans',
    String publicationDate = '',
    String? storePath,
    int? projectId,
    String themeId = 'modern-cjk-literary',
    bool resume = false,
  }) async {
    final args = <String>[
      'commercial-pipeline',
      scanTarget,
      '--work-dir',
      workDir,
      '--title',
      title,
      if (author.isNotEmpty) ...<String>['--author', author],
      if (publisher.isNotEmpty) ...<String>['--publisher', publisher],
      if (isbn13.isNotEmpty) ...<String>['--isbn13', isbn13],
      '--language',
      language,
      if (publicationDate.isNotEmpty) ...<String>[
        '--publication-date',
        publicationDate,
      ],
      if (storePath != null && storePath.isNotEmpty) ...<String>[
        '--store',
        storePath,
      ],
      if (projectId != null) ...<String>['--project-id', '$projectId'],
      '--theme',
      themeId,
      if (resume) '--resume',
      '--json',
    ];
    return _runJsonCommand(
      args,
      acceptedExitCodes: const <int>{0, 2},
      progressLabel: '正在执行 12 阶段商业数字化流水线…',
    );
  }

  Future<ScanCalibrationReport> runScanCalibration({
    required String targetPath,
    int maxSamples = 5,
    List<String> presets = const <String>[],
    String? dbPath,
    int projectId = 1,
    String? profileName,
  }) async {
    final args = <String>[
      'scan-calibrate',
      targetPath,
      '--max-samples',
      '$maxSamples',
      if (presets.isNotEmpty) ...<String>['--presets', presets.join(',')],
      if (dbPath != null && dbPath.isNotEmpty) ...<String>['--db-path', dbPath],
      '--project-id',
      '$projectId',
      if (profileName != null && profileName.isNotEmpty) ...<String>[
        '--profile-name',
        profileName,
      ],
      '--json',
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: '正在执行多页扫描自适应校准…',
    );
    return ScanCalibrationReport.fromJson(decoded);
  }

  Future<BookContinuityReport> runBookContinuity({
    String? blocksJsonPath,
    String? dbPath,
    int projectId = 1,
    int maxFootnoteDistance = 3,
  }) async {
    final args = <String>[
      'book-continuity',
      if (blocksJsonPath != null && blocksJsonPath.isNotEmpty) ...<String>[
        '--blocks-json',
        blocksJsonPath,
      ],
      if (dbPath != null && dbPath.isNotEmpty) ...<String>['--db-path', dbPath],
      '--project-id',
      '$projectId',
      '--max-footnote-distance',
      '$maxFootnoteDistance',
      '--json',
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: '正在分析跨页段落、表格、脚注与页码连续性…',
    );
    return BookContinuityReport.fromJson(decoded);
  }

  Future<GlossaryListPayload> listGlossary({
    required String dbPath,
    int projectId = 1,
    String? search,
  }) async {
    final args = <String>[
      'glossary-manage',
      dbPath,
      '--project-id',
      '$projectId',
      '--action',
      'list',
      if (search != null && search.trim().isNotEmpty) ...<String>[
        '--search',
        search.trim(),
      ],
      '--json',
    ];
    final decoded = await _runJsonCommand(args, progressLabel: '正在读取项目术语库…');
    return GlossaryListPayload.fromJson(decoded);
  }

  Future<GlossaryTermItem> upsertGlossaryTerm({
    required String dbPath,
    int projectId = 1,
    required String canonicalTerm,
    List<String> aliases = const <String>[],
    String category = 'general',
    String matchMode = 'exact',
    bool caseSensitive = true,
    String notes = '',
  }) async {
    final args = <String>[
      'glossary-manage',
      dbPath,
      '--project-id',
      '$projectId',
      '--action',
      'upsert',
      '--term',
      canonicalTerm,
      if (aliases.isNotEmpty) ...<String>['--aliases', aliases.join('|')],
      '--category',
      category,
      '--match-mode',
      matchMode,
      if (!caseSensitive) '--case-insensitive',
      if (notes.isNotEmpty) ...<String>['--notes', notes],
      '--json',
    ];
    final decoded = await _runJsonCommand(args, progressLabel: '正在保存术语规则…');
    final rawTerm = decoded['term'];
    return GlossaryTermItem.fromJson(
      rawTerm is Map<String, dynamic>
          ? rawTerm
          : Map<String, dynamic>.from(rawTerm as Map),
    );
  }

  Future<bool> deleteGlossaryTerm({
    required String dbPath,
    int projectId = 1,
    required int termId,
  }) async {
    final decoded = await _runJsonCommand(<String>[
      'glossary-manage',
      dbPath,
      '--project-id',
      '$projectId',
      '--action',
      'delete',
      '--term-id',
      '$termId',
      '--json',
    ], progressLabel: '正在删除术语规则…');
    return decoded['deleted'] == true;
  }

  Future<GlossaryScanResult> scanGlossaryConsistency({
    required String dbPath,
    int projectId = 1,
    String? blocksJsonPath,
  }) async {
    final args = <String>[
      'glossary-manage',
      dbPath,
      '--project-id',
      '$projectId',
      '--action',
      'scan',
      if (blocksJsonPath != null && blocksJsonPath.isNotEmpty) ...<String>[
        '--blocks-json',
        blocksJsonPath,
      ],
      '--json',
    ];
    final decoded = await _runJsonCommand(args, progressLabel: '正在扫描全书术语一致性…');
    return GlossaryScanResult.fromJson(decoded);
  }

  Future<GlossaryBatchApplyResult> applyGlossaryFixes({
    required String dbPath,
    int projectId = 1,
    String? blocksJsonPath,
    List<int> occurrenceIds = const <int>[],
    String? updatedBlocksOutPath,
  }) async {
    final args = <String>[
      'glossary-manage',
      dbPath,
      '--project-id',
      '$projectId',
      '--action',
      'apply',
      if (blocksJsonPath != null && blocksJsonPath.isNotEmpty) ...<String>[
        '--blocks-json',
        blocksJsonPath,
      ],
      if (occurrenceIds.isNotEmpty) ...<String>[
        '--occurrence-ids',
        occurrenceIds.join(','),
      ],
      if (updatedBlocksOutPath != null &&
          updatedBlocksOutPath.isNotEmpty) ...<String>[
        '--updated-blocks-out',
        updatedBlocksOutPath,
      ],
      '--json',
    ];
    final decoded = await _runJsonCommand(args, progressLabel: '正在批量应用术语替换…');
    return GlossaryBatchApplyResult.fromJson(decoded);
  }

  Future<int> rollbackGlossaryBatch({
    required String dbPath,
    int projectId = 1,
    required String batchToken,
  }) async {
    final decoded = await _runJsonCommand(<String>[
      'glossary-manage',
      dbPath,
      '--project-id',
      '$projectId',
      '--action',
      'rollback',
      '--batch-token',
      batchToken,
      '--json',
    ], progressLabel: '正在回滚术语批量替换…');
    return (decoded['reverted_count'] as num?)?.toInt() ?? 0;
  }

  Future<CommercialExportResult> runCommercialExport({
    required String outputDir,
    required String title,
    List<String> authors = const <String>['Unknown Author'],
    String subtitle = '',
    String publisher = 'ScribeForge Press',
    String language = 'zh-CN',
    String isbn13 = '',
    String themeId = 'modern-cjk-literary',
    String trimSize = 'A5',
    List<String> formats = const <String>[
      'epub3',
      'pdf_print',
      'html5',
      'docx',
      'mobi',
      'markdown',
    ],
    String? blocksJsonPath,
    String? dbPath,
    int projectId = 1,
    double preflightScore = 96.0,
    String preflightGate = 'PASS',
  }) async {
    final args = <String>[
      'commercial-export',
      '--output-dir',
      outputDir,
      '--title',
      title,
      '--authors',
      authors.join(','),
      if (subtitle.isNotEmpty) ...<String>['--subtitle', subtitle],
      '--publisher',
      publisher,
      '--language',
      language,
      if (isbn13.isNotEmpty) ...<String>['--isbn13', isbn13],
      '--theme',
      themeId,
      '--trim-size',
      trimSize,
      '--formats',
      formats.join(','),
      if (blocksJsonPath != null && blocksJsonPath.isNotEmpty) ...<String>[
        '--blocks-json',
        blocksJsonPath,
      ],
      if (dbPath != null && dbPath.isNotEmpty) ...<String>['--db-path', dbPath],
      '--project-id',
      '$projectId',
      '--preflight-score',
      '$preflightScore',
      '--preflight-gate',
      preflightGate,
      '--json',
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: '正在构建多格式商业发行包并校验 SHA-256…',
    );
    return CommercialExportResult.fromJson(decoded);
  }

  Future<CommercialDashboardSnapshot> loadCommercialDashboard({
    required String dbPath,
    int projectId = 1,
    String? blocksJsonPath,
  }) async {
    final args = <String>[
      'commercial-dashboard',
      dbPath,
      '--project-id',
      '$projectId',
      if (blocksJsonPath != null && blocksJsonPath.isNotEmpty) ...<String>[
        '--blocks-json',
        blocksJsonPath,
      ],
      '--json',
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: '正在加载商业化成熟度实时看板…',
    );
    return CommercialDashboardSnapshot.fromJson(decoded);
  }

  Future<BatchTriageReportModel> runBatchTriage({
    String? blocksJsonPath,
    String? dbPath,
    int projectId = 1,
    double confidenceThreshold = 0.85,
    double sprintMinutes = 15.0,
  }) async {
    final args = <String>[
      'batch-ops',
      '--action',
      'triage',
      '--project-id',
      '$projectId',
      '--confidence-threshold',
      '$confidenceThreshold',
      '--sprint-minutes',
      '$sprintMinutes',
      if (blocksJsonPath != null && blocksJsonPath.isNotEmpty) ...<String>[
        '--blocks-json',
        blocksJsonPath,
      ],
      if (dbPath != null && dbPath.isNotEmpty) ...<String>['--db-path', dbPath],
      '--json',
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: '正在生成大部头优先级分诊与冲刺队列…',
    );
    return BatchTriageReportModel.fromJson(decoded);
  }

  Future<BatchFindReplaceReportModel> runBatchFindReplace({
    required String pattern,
    required String replacement,
    String? blocksJsonPath,
    String? dbPath,
    int projectId = 1,
    bool useRegex = false,
    bool caseInsensitive = false,
    int? pageStart,
    int? pageEnd,
    bool apply = false,
    String? updatedBlocksOutPath,
  }) async {
    final args = <String>[
      'batch-ops',
      '--action',
      'find-replace',
      '--project-id',
      '$projectId',
      '--pattern',
      pattern,
      '--replacement',
      replacement,
      if (useRegex) '--regex',
      if (caseInsensitive) '--case-insensitive',
      if (pageStart != null) ...<String>['--page-start', '$pageStart'],
      if (pageEnd != null) ...<String>['--page-end', '$pageEnd'],
      if (apply) '--apply',
      if (updatedBlocksOutPath != null &&
          updatedBlocksOutPath.isNotEmpty) ...<String>[
        '--updated-blocks-out',
        updatedBlocksOutPath,
      ],
      if (blocksJsonPath != null && blocksJsonPath.isNotEmpty) ...<String>[
        '--blocks-json',
        blocksJsonPath,
      ],
      if (dbPath != null && dbPath.isNotEmpty) ...<String>['--db-path', dbPath],
      '--json',
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: apply ? '正在执行全书安全批量替换…' : '正在预演批量查找替换差异…',
    );
    return BatchFindReplaceReportModel.fromJson(decoded);
  }

  Future<ChapterVelocityReportModel> loadProofingVelocity({
    String? blocksJsonPath,
    String? dbPath,
    int projectId = 1,
    double elapsedHours = 1.0,
  }) async {
    final args = <String>[
      'batch-ops',
      '--action',
      'velocity',
      '--project-id',
      '$projectId',
      '--elapsed-hours',
      '$elapsedHours',
      if (blocksJsonPath != null && blocksJsonPath.isNotEmpty) ...<String>[
        '--blocks-json',
        blocksJsonPath,
      ],
      if (dbPath != null && dbPath.isNotEmpty) ...<String>['--db-path', dbPath],
      '--json',
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: '正在计算分章校对速率与剩余 ETA…',
    );
    return ChapterVelocityReportModel.fromJson(decoded);
  }

  Future<List<VisualIgnoreRegion>> loadIgnoreRegions({
    required String storePath,
    int? projectId,
    bool enabledOnly = false,
  }) async {
    final args = <String>[
      'ignore-regions',
      'list',
      '--store',
      storePath,
      if (projectId != null) ...<String>['--project-id', '$projectId'],
      if (enabledOnly) '--enabled-only',
      '--json',
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: '正在读取项目忽略区域遮罩配置…',
      allowList: true,
    );
    final rawItems = (decoded['items'] as List<dynamic>?) ?? const <dynamic>[];
    return rawItems
        .whereType<Map<String, dynamic>>()
        .map(VisualIgnoreRegion.fromJson)
        .toList(growable: false);
  }

  Future<List<VisualIgnoreRegion>> syncIgnoreRegions({
    required String storePath,
    int? projectId,
    required List<VisualIgnoreRegion> regions,
  }) async {
    final tempDir = await Directory.systemTemp.createTemp(
      'scribeforge_ignore_sync_',
    );
    final payloadFile = File('${tempDir.path}/regions.json');
    try {
      final encoded = jsonEncode(
        regions.map((VisualIgnoreRegion r) => r.toJson()).toList(),
      );
      await payloadFile.writeAsString(encoded, flush: true);
      final args = <String>[
        'ignore-regions',
        'sync',
        '--store',
        storePath,
        if (projectId != null) ...<String>['--project-id', '$projectId'],
        '--regions-json',
        payloadFile.path,
        '--json',
      ];
      final decoded = await _runJsonCommand(
        args,
        progressLabel: '正在原子保存忽略区域遮罩至项目库…',
      );
      final rawItems =
          (decoded['regions'] as List<dynamic>?) ?? const <dynamic>[];
      return rawItems
          .whereType<Map<String, dynamic>>()
          .map(VisualIgnoreRegion.fromJson)
          .toList(growable: false);
    } finally {
      if (tempDir.existsSync()) {
        await tempDir.delete(recursive: true);
      }
    }
  }

  Future<IgnoreImpactPreviewSummary> previewIgnoreRegionsImpact({
    required String storePath,
    int? projectId,
  }) async {
    final args = <String>[
      'ignore-regions',
      'preview',
      '--store',
      storePath,
      if (projectId != null) ...<String>['--project-id', '$projectId'],
      '--json',
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: '正在预演忽略区域对全书 OCR 行的影响…',
    );
    return IgnoreImpactPreviewSummary.fromJson(decoded);
  }

  Future<List<VisualIgnoreRegion>> suggestIgnoreRegions({
    required String storePath,
    int? projectId,
  }) async {
    final args = <String>[
      'ignore-regions',
      'suggest',
      '--store',
      storePath,
      if (projectId != null) ...<String>['--project-id', '$projectId'],
      '--json',
    ];
    final decoded = await _runJsonCommand(
      args,
      progressLabel: '正在自动聚类页眉/页脚/装订区候选遮罩…',
      allowList: true,
    );
    final rawCandidates =
        (decoded['items'] as List<dynamic>?) ??
        (decoded['candidates'] as List<dynamic>?) ??
        const <dynamic>[];
    final results = <VisualIgnoreRegion>[];
    for (final dynamic item in rawCandidates) {
      if (item is Map<String, dynamic> &&
          item['region'] is Map<String, dynamic>) {
        results.add(
          VisualIgnoreRegion.fromJson(item['region'] as Map<String, dynamic>),
        );
      }
    }
    return results;
  }
}

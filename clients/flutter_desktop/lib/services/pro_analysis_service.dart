/// UTF-8 safe, timeout- and cancellation-aware bridge calling ScribeForge
/// commercial analysis and SQLite project CLI subcommands.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import '../models/book_preflight_model.dart';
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
  });

  final bool hasProject;
  final bool hasRealOcr;
  final int? projectId;
  final String bookTitle;
  final int pageCount;
  final int ocrBlockCount;
  final Map<String, dynamic> rawJson;
  final String message;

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
  });

  final String beforeImagePath;
  final String afterImagePath;
  final String profile;
  final double qualityBefore;
  final double qualityAfter;
  final double qualityDelta;
  final bool dewarpApplied;
  final String dewarpFallbackReason;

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
    );
  }
}

class ProAnalysisService {
  ProAnalysisService({
    String? pythonExecutable,
    this.workingDirectory,
    this.timeout = const Duration(seconds: 120),
    this.onProgress,
  }) : pythonExecutable = pythonExecutable ?? _resolveDefaultPython();

  final String pythonExecutable;
  final String? workingDirectory;
  final Duration timeout;
  final void Function(String stageMessage)? onProgress;

  Process? _activeProcess;
  bool _cancelled = false;

  static String _resolveDefaultPython() {
    if (Platform.isWindows) {
      return 'python';
    }
    return 'python3';
  }

  void cancelActive() {
    _cancelled = true;
    _activeProcess?.kill();
    _activeProcess = null;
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
  }) async {
    _cancelled = false;
    if (progressLabel != null) {
      onProgress?.call(progressLabel);
    }
    final args = <String>['-m', 'scribeforge', ...subcommandArgs];
    final process = await Process.start(
      pythonExecutable,
      args,
      workingDirectory: workingDirectory,
      environment: _utf8Env(),
    );
    _activeProcess = process;

    final stdoutFuture = process.stdout.transform(utf8.decoder).join();
    final stderrFuture = process.stderr.transform(utf8.decoder).join();

    int exitCode;
    try {
      exitCode = await process.exitCode.timeout(timeout);
    } on TimeoutException {
      process.kill();
      _activeProcess = null;
      throw ProAnalysisException(
        message: 'Backend analysis timed out after ${timeout.inSeconds}s',
        command: <String>[pythonExecutable, ...args],
        isTimeout: true,
      );
    } finally {
      _activeProcess = null;
    }

    final stdoutText = await stdoutFuture;
    final stderrText = await stderrFuture;

    if (_cancelled) {
      throw ProAnalysisException(
        message: 'Backend analysis was cancelled by user',
        command: <String>[pythonExecutable, ...args],
        exitCode: exitCode,
        stderr: stderrText,
        isCancelled: true,
      );
    }

    if (!acceptedExitCodes.contains(exitCode)) {
      throw ProAnalysisException(
        message: 'Backend command failed',
        command: <String>[pythonExecutable, ...args],
        exitCode: exitCode,
        stderr: stderrText,
      );
    }

    try {
      final decoded = jsonDecode(stdoutText);
      if (decoded is Map<String, dynamic>) {
        return decoded;
      }
      throw const FormatException('Expected JSON object from backend');
    } on FormatException catch (e) {
      throw ProAnalysisException(
        message: 'Invalid JSON returned by backend: ${e.message}',
        command: <String>[pythonExecutable, ...args],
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
        .cast<Map<String, dynamic>>();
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
}

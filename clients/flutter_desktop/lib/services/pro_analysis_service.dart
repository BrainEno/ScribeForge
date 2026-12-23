/// UTF-8 safe bridge calling ScribeForge commercial analysis CLI subcommands.
library;

import 'dart:convert';
import 'dart:io';

import '../models/book_preflight_model.dart';
import '../models/layout_structure_inspector.dart';
import '../models/publishing_theme_catalog.dart';
import '../models/scan_restoration_lab.dart';

class ProAnalysisService {
  ProAnalysisService({this.pythonExecutable = 'python3'});

  final String pythonExecutable;

  Map<String, String> _utf8Env() {
    return <String, String>{
      ...Platform.environment,
      'PYTHONUTF8': '1',
      'PYTHONIOENCODING': 'utf-8',
    };
  }

  Future<ScanAuditSummary> runScanAudit(String targetPath) async {
    final result = await Process.run(
      pythonExecutable,
      <String>['-m', 'scribeforge', 'scan-audit', targetPath, '--json'],
      environment: _utf8Env(),
      stdoutEncoding: utf8,
      stderrEncoding: utf8,
    );
    if (result.exitCode != 0) {
      throw ProcessException(
        pythonExecutable,
        <String>['scan-audit', targetPath],
        (result.stderr ?? '').toString(),
        result.exitCode,
      );
    }
    final decoded =
        jsonDecode(result.stdout.toString()) as Map<String, dynamic>;
    return ScanAuditSummary.fromJson(decoded);
  }

  Future<LayoutAnalysisSnapshot> runLayoutAnalyze(
    String inputJsonPath, {
    bool interleaveBilingual = false,
  }) async {
    final args = <String>[
      '-m',
      'scribeforge',
      'layout-analyze',
      inputJsonPath,
      '--json',
      if (interleaveBilingual) '--interleave-bilingual',
    ];
    final result = await Process.run(
      pythonExecutable,
      args,
      environment: _utf8Env(),
      stdoutEncoding: utf8,
      stderrEncoding: utf8,
    );
    if (result.exitCode != 0) {
      throw ProcessException(
        pythonExecutable,
        args,
        (result.stderr ?? '').toString(),
        result.exitCode,
      );
    }
    final decoded =
        jsonDecode(result.stdout.toString()) as Map<String, dynamic>;
    return LayoutAnalysisSnapshot.fromCliJson(decoded);
  }

  Future<BookPreflightScorecard> runBookPreflight(String inputJsonPath) async {
    final result = await Process.run(
      pythonExecutable,
      <String>[
        '-m',
        'scribeforge',
        'preflight-book',
        inputJsonPath,
        '--format',
        'json',
      ],
      environment: _utf8Env(),
      stdoutEncoding: utf8,
      stderrEncoding: utf8,
    );
    if (result.exitCode != 0 && result.exitCode != 2) {
      throw ProcessException(
        pythonExecutable,
        <String>['preflight-book', inputJsonPath],
        (result.stderr ?? '').toString(),
        result.exitCode,
      );
    }
    final decoded =
        jsonDecode(result.stdout.toString()) as Map<String, dynamic>;
    return BookPreflightScorecard.fromJson(decoded);
  }

  Future<List<PublishingThemeItem>> fetchPublishingThemes() async {
    final result = await Process.run(
      pythonExecutable,
      <String>['-m', 'scribeforge', 'themes-list', '--json'],
      environment: _utf8Env(),
      stdoutEncoding: utf8,
      stderrEncoding: utf8,
    );
    if (result.exitCode != 0) {
      return PublishingThemeItem.builtInThemes;
    }
    final decoded = jsonDecode(result.stdout.toString()) as List<dynamic>;
    return decoded
        .whereType<Map<String, dynamic>>()
        .map(PublishingThemeItem.fromJson)
        .toList(growable: false);
  }
}

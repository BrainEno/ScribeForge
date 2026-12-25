import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/services/pro_analysis_service.dart';

String? _findRepoRoot() {
  var dir = Directory.current;
  for (var i = 0; i < 6; i++) {
    final pyproject = File(
      '${dir.path}${Platform.pathSeparator}pyproject.toml',
    );
    if (pyproject.existsSync()) {
      return dir.path;
    }
    dir = dir.parent;
  }
  return null;
}

String? _findPythonWithScribeforge(String repoRoot) {
  final sep = Platform.pathSeparator;
  final candidates = <String>[
    '$repoRoot$sep.venv${sep}Scripts${sep}python.exe',
    '$repoRoot$sep.venv${sep}bin${sep}python',
    'python3',
    'python',
  ];
  for (final cand in candidates) {
    try {
      final probe = Process.runSync(cand, const <String>[
        '-c',
        'import scribeforge; print("ok")',
      ], workingDirectory: repoRoot);
      if (probe.exitCode == 0 && probe.stdout.toString().contains('ok')) {
        return cand;
      }
    } catch (_) {
      continue;
    }
  }
  return null;
}

void main() {
  final repoRoot = _findRepoRoot();
  final pythonExe = repoRoot == null
      ? null
      : _findPythonWithScribeforge(repoRoot);

  test(
    'ProAnalysisService real Python CLI round-trip for Commercial Maturity v2',
    () async {
      final root = repoRoot!;
      final exe = pythonExe!;
      final tmpDir = await Directory.systemTemp.createTemp('sf_maturity_v2_');
      addTearDown(() async {
        if (tmpDir.existsSync()) {
          await tmpDir.delete(recursive: true);
        }
      });

      final sep = Platform.pathSeparator;
      final dbPath = '${tmpDir.path}${sep}studio_rt.db';
      final blocksPath = '${tmpDir.path}${sep}blocks.json';
      final releaseDir = '${tmpDir.path}${sep}release';

      await File(blocksPath).writeAsString(
        jsonEncode(<String, dynamic>{
          'blocks': <Map<String, dynamic>>[
            <String, dynamic>{
              'page_index': 0,
              'block_id': 'p0-h',
              'block_type': 'heading',
              'text': '第一章 江南书肆',
            },
            <String, dynamic>{
              'page_index': 0,
              'block_id': 'p0-b0',
              'block_type': 'body',
              'text': '黑格尔的辨证法与古籍刻本[1]在运河畔延续',
              'bbox': <double>[0.1, 0.78, 0.9, 0.92],
            },
            <String, dynamic>{
              'page_index': 1,
              'block_id': 'p1-b0',
              'block_type': 'body',
              'text': '至今仍被藏书家广泛研读。',
              'bbox': <double>[0.1, 0.10, 0.9, 0.22],
              'indent_ratio': 0.0,
            },
            <String, dynamic>{
              'page_index': 1,
              'block_id': 'p1-fn',
              'block_type': 'footnote',
              'text': '[1] 见《江南书林考》卷一。',
            },
          ],
        }),
        encoding: utf8,
      );

      final service = ProAnalysisService(
        pythonExecutable: exe,
        workingDirectory: root,
        timeout: const Duration(seconds: 45),
      );

      // 1. Cross-page continuity
      final continuity = await service.runBookContinuity(
        blocksJsonPath: blocksPath,
      );
      expect(continuity.totalPages, 2);
      expect(continuity.paragraphMerges.length, 1);
      expect(continuity.footnoteLinks.length, 1);

      // 2. Glossary upsert -> scan -> apply
      final term = await service.upsertGlossaryTerm(
        dbPath: dbPath,
        projectId: 1,
        canonicalTerm: '辩证法',
        aliases: const <String>['辨证法'],
        category: 'concept',
        matchMode: 'cjk_variant',
      );
      expect(term.canonicalTerm, '辩证法');

      final scan = await service.scanGlossaryConsistency(
        dbPath: dbPath,
        projectId: 1,
        blocksJsonPath: blocksPath,
      );
      expect(scan.hitsFound, 1);

      final applied = await service.applyGlossaryFixes(
        dbPath: dbPath,
        projectId: 1,
        blocksJsonPath: blocksPath,
      );
      expect(applied.appliedOccurrenceCount, 1);
      expect(applied.batchToken, isNotEmpty);

      // 3. Commercial multi-format export (EPUB3 + HTML5 + Markdown + DOCX)
      final exported = await service.runCommercialExport(
        outputDir: releaseDir,
        title: '江南书肆・实测版',
        authors: const <String>['周作人'],
        formats: const <String>['epub3', 'html5', 'markdown', 'docx'],
        blocksJsonPath: blocksPath,
        dbPath: dbPath,
        projectId: 1,
      );
      expect(exported.verifiedValid, isTrue);
      expect(exported.onixValid, isTrue);
      expect(exported.artifacts.length, 4);

      // 4. Unified commercial dashboard
      final dashboard = await service.loadCommercialDashboard(
        dbPath: dbPath,
        projectId: 1,
        blocksJsonPath: blocksPath,
      );
      expect(dashboard.glossaryTermCount, 1);
      expect(dashboard.releaseBundleCount, 1);
      expect(dashboard.overallMaturityScore, greaterThan(70.0));

      // 5. Large-book batch-ops round-trip (triage + find-replace + velocity)
      final triage = await service.runBatchTriage(blocksJsonPath: blocksPath);
      expect(triage.totalBlocks, greaterThan(0));
      final dryReplace = await service.runBatchFindReplace(
        pattern: '江南',
        replacement: '姑苏',
        blocksJsonPath: blocksPath,
        apply: false,
      );
      expect(dryReplace.dryRun, isTrue);
      final velocity = await service.loadProofingVelocity(
        blocksJsonPath: blocksPath,
        elapsedHours: 1.0,
      );
      expect(velocity.totalBlocks, greaterThan(0));
    },
    skip: repoRoot == null || pythonExe == null
        ? 'Python environment with scribeforge not available in this test runner'
        : false,
  );
}

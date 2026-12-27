import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/adjudication_audit.dart';
import 'package:scribeforge_desktop/models/export_readiness.dart';
import 'package:scribeforge_desktop/screens/export/export_readiness_screen.dart';
import 'package:scribeforge_desktop/services/adjudication_audit_service.dart';
import 'package:scribeforge_desktop/services/cli_executor.dart';
import 'package:scribeforge_desktop/services/export_readiness_service.dart';

AdjudicationScorecard _makeScorecard({
  int autoCount = 12,
  int spotCount = 0,
  int effectiveCount = 0,
  int unresolvableCount = 0,
  bool? sufficientData,
  double? accuracy,
  List<CalibratedPolicySummary>? thresholds,
}) {
  final confirmed = accuracy == null ? 0 : (effectiveCount * accuracy).round();
  final corrected = accuracy == null ? 0 : effectiveCount - confirmed;
  return AdjudicationScorecard(
    projectId: 7,
    autoAdjudicatedCount: autoCount,
    remainingHumanQueue: 0,
    autoAdjudicationCoverage: autoCount / 20.0,
    spotCheckCount: spotCount,
    spotCheckConfirmed: confirmed,
    spotCheckCorrected: corrected,
    spotCheckUnresolvable: unresolvableCount,
    spotCheckEffectiveCount: effectiveCount,
    spotCheckSufficientData: sufficientData ?? (effectiveCount >= 3),
    spotCheckAccuracy: accuracy,
    crossVerificationTotal: 0,
    dualAgentVerifications: 0,
    degradedSingleAgentVerifications: 0,
    interAgentDisagreementRate: 0,
    humanOverrideCount: corrected,
    humanOverrideRate: autoCount == 0 ? 0 : corrected / autoCount,
    calibratedThresholds: thresholds ?? const <CalibratedPolicySummary>[],
    accuracyByConflictType: const <AccuracyBucket>[],
    accuracyByModel: const <AccuracyBucket>[],
    recentBatches: const <AgentBatchSummary>[],
  );
}

String _readinessJson({String title = '导出测试书稿'}) =>
    jsonEncode(<String, Object?>{
      'schema_version': 1,
      'project_id': 7,
      'project_title': title,
      'ready': true,
      'blocking_count': 0,
      'matching_count': 0,
      'truncated': false,
      'issue_counts': const <String, int>{},
      'options': const <String, Object?>{
        'strict_acceptance': true,
        'include_page_furniture': false,
        'page_index': null,
      },
      'issues': const <Object?>[],
      'summary': null,
    });

String _scorecardJson({
  int autoCount = 12,
  int spotCount = 5,
  int effectiveCount = 5,
  int unresolvableCount = 0,
  bool sufficientData = true,
  double? accuracy = 0.95,
  bool autoAllowed = true,
  bool patternBulkAllowed = true,
  String conflictKind = 'punctuation',
}) {
  final confirmed = accuracy == null ? 0 : (effectiveCount * accuracy).round();
  final corrected = accuracy == null ? 0 : effectiveCount - confirmed;
  return jsonEncode(<String, Object?>{
    'project_id': 7,
    'auto_adjudicated_count': autoCount,
    'remaining_human_queue': 0,
    'auto_adjudication_coverage': autoCount / 20.0,
    'spot_check_count': spotCount,
    'spot_check_effective_count': effectiveCount,
    'spot_check_confirmed': confirmed,
    'spot_check_corrected': corrected,
    'spot_check_unresolvable': unresolvableCount,
    'spot_check_sufficient_data': sufficientData,
    'spot_check_accuracy': accuracy,
    'cross_verification_total': 0,
    'dual_agent_verifications': 0,
    'degraded_single_agent_verifications': 0,
    'inter_agent_disagreement_rate': 0.0,
    'human_override_count': corrected,
    'human_override_rate': autoCount == 0 ? 0.0 : corrected / autoCount,
    'calibrated_thresholds': <String, Object?>{
      conflictKind: <String, Object?>{
        'conflict_kind': conflictKind,
        'base_threshold': 0.9,
        'calibrated_threshold': 0.9,
        'medium_floor': 0.75,
        'samples': spotCount,
        'effective_samples': effectiveCount,
        'confirmed': confirmed,
        'corrected': corrected,
        'unresolvable': unresolvableCount,
        'sufficient_data': sufficientData,
        'accuracy': accuracy,
        'pattern_bulk_allowed': patternBulkAllowed,
        'auto_adjudicate_allowed': autoAllowed,
      },
    },
    'accuracy_by_conflict_type': const <String, Object?>{},
    'accuracy_by_model': const <String, Object?>{},
    'recent_batches': const <Object?>[],
  });
}

class _ScriptedExportAndAuditExecutor implements ScribeForgeCliExecutor {
  _ScriptedExportAndAuditExecutor({required this.onScorecard});

  final Future<({int exitCode, String stdout, String stderr})> Function(
    int callIndex,
  )
  onScorecard;

  int readinessCalls = 0;
  int scorecardCalls = 0;

  @override
  Future<void> cancel() async {}

  @override
  Future<int> run({
    required String executable,
    required List<String> arguments,
    required void Function(String chunk) onOutput,
    required void Function(String chunk) onError,
  }) async {
    if (arguments.contains('export-readiness')) {
      readinessCalls++;
      onOutput(_readinessJson());
      return 0;
    }
    if (arguments.contains('adjudication-audit')) {
      final actionIdx = arguments.indexOf('--action');
      final action = actionIdx >= 0 && actionIdx + 1 < arguments.length
          ? arguments[actionIdx + 1]
          : 'scorecard';
      if (action == 'scorecard') {
        final idx = scorecardCalls++;
        final res = await onScorecard(idx);
        if (res.stdout.isNotEmpty) onOutput(res.stdout);
        if (res.stderr.isNotEmpty) onError(res.stderr);
        return res.exitCode;
      }
      if (action == 'spot-check') {
        onOutput(
          jsonEncode(<String, Object?>{
            'project_id': 7,
            'strategy': 'stratified',
            'pool_size': 0,
            'sample_count': 0,
            'samples': const <Object?>[],
          }),
        );
        return 0;
      }
    }
    onError('unexpected command: $arguments');
    return 2;
  }
}

void main() {
  const defaultOptions = ExportReadinessOptions(
    strict: true,
    includePageFurniture: false,
  );

  group('classifyExportAdjudicationHealth', () {
    test('returns null on true zero-adjudication without risky policies', () {
      final sc = _makeScorecard(autoCount: 0, spotCount: 0, effectiveCount: 0);
      expect(classifyExportAdjudicationHealth(scorecard: sc), isNull);
    });

    test('returns unavailable when fetch error is present', () {
      expect(
        classifyExportAdjudicationHealth(error: Exception('cli failed')),
        ExportAdjudicationHealth.unavailable,
      );
    });

    test('classifies suspended auto-adjudicate or <70% accuracy as criticalSuspended', () {
      final suspended = _makeScorecard(
        autoCount: 10,
        spotCount: 4,
        effectiveCount: 4,
        accuracy: 0.85,
        thresholds: const <CalibratedPolicySummary>[
          CalibratedPolicySummary(
            conflictKind: 'punctuation',
            baseThreshold: 0.9,
            calibratedThreshold: 1.0,
            mediumFloor: 0.75,
            autoAdjudicateAllowed: false,
            patternBulkAllowed: false,
            samples: 4,
            confirmed: 2,
            corrected: 2,
            unresolvable: 0,
            accuracy: 0.5,
          ),
        ],
      );
      expect(
        classifyExportAdjudicationHealth(scorecard: suspended),
        ExportAdjudicationHealth.criticalSuspended,
      );

      final lowAcc = _makeScorecard(
        autoCount: 10,
        spotCount: 4,
        effectiveCount: 4,
        accuracy: 0.65,
      );
      expect(
        classifyExportAdjudicationHealth(scorecard: lowAcc),
        ExportAdjudicationHealth.criticalSuspended,
      );
    });

    test('classifies restricted bulk policy or 70%-89% accuracy as cautionRestricted', () {
      final restricted = _makeScorecard(
        autoCount: 10,
        spotCount: 5,
        effectiveCount: 5,
        accuracy: 0.95,
        thresholds: const <CalibratedPolicySummary>[
          CalibratedPolicySummary(
            conflictKind: 'substitution',
            baseThreshold: 0.9,
            calibratedThreshold: 0.95,
            mediumFloor: 0.75,
            autoAdjudicateAllowed: true,
            patternBulkAllowed: false,
            samples: 5,
            confirmed: 4,
            corrected: 1,
            unresolvable: 0,
            accuracy: 0.8,
          ),
        ],
      );
      expect(
        classifyExportAdjudicationHealth(scorecard: restricted),
        ExportAdjudicationHealth.cautionRestricted,
      );

      final midAcc = _makeScorecard(
        autoCount: 10,
        spotCount: 5,
        effectiveCount: 5,
        accuracy: 0.82,
      );
      expect(
        classifyExportAdjudicationHealth(scorecard: midAcc),
        ExportAdjudicationHealth.cautionRestricted,
      );
    });

    test('classifies only-unresolvable or <3 effective samples as unsampled (never healthy)', () {
      final onlyUnresolvable = _makeScorecard(
        autoCount: 10,
        spotCount: 4,
        effectiveCount: 0,
        unresolvableCount: 4,
        sufficientData: false,
        accuracy: null,
      );
      expect(
        classifyExportAdjudicationHealth(scorecard: onlyUnresolvable),
        ExportAdjudicationHealth.unsampled,
      );

      final tooFew = _makeScorecard(
        autoCount: 10,
        spotCount: 2,
        effectiveCount: 2,
        sufficientData: false,
        accuracy: 1.0,
      );
      expect(
        classifyExportAdjudicationHealth(scorecard: tooFew),
        ExportAdjudicationHealth.unsampled,
      );
    });

    test('classifies >=3 effective samples and >=90% accuracy without restrictions as healthy', () {
      final healthy = _makeScorecard(
        autoCount: 10,
        spotCount: 5,
        effectiveCount: 5,
        sufficientData: true,
        accuracy: 0.92,
      );
      expect(
        classifyExportAdjudicationHealth(scorecard: healthy),
        ExportAdjudicationHealth.healthy,
      );
    });
  });

  testWidgets(
    'ExportReadinessScreen renders core readiness immediately while scorecard loads asynchronously',
    (tester) async {
      final slowScorecard =
          Completer<({int exitCode, String stdout, String stderr})>();
      final executor = _ScriptedExportAndAuditExecutor(
        onScorecard: (_) => slowScorecard.future,
      );
      final readinessService = ExportReadinessService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );
      final auditService = AdjudicationAuditService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );

      await tester.pumpWidget(
        MaterialApp(
          home: ExportReadinessScreen(
            service: readinessService,
            options: defaultOptions,
            auditService: auditService,
          ),
        ),
      );
      await tester.pump();
      await tester.pump();

      // Core readiness is ALREADY rendered without waiting for auditService.
      expect(find.text('本次内容检查未发现阻塞'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('export-readiness-adjudication-loading')),
        findsOneWidget,
      );

      // Complete scorecard with cautionRestricted + unresolvable disclosure.
      slowScorecard.complete((
        exitCode: 0,
        stdout: _scorecardJson(
          autoCount: 14,
          spotCount: 6,
          effectiveCount: 4,
          unresolvableCount: 2,
          sufficientData: true,
          accuracy: 0.80,
          autoAllowed: true,
          patternBulkAllowed: false,
          conflictKind: 'substitution',
        ),
        stderr: '',
      ));
      await tester.pumpAndSettle();

      expect(
        find.byKey(
          const ValueKey(
            'export-readiness-adjudication-card-cautionRestricted',
          ),
        ),
        findsOneWidget,
      );
      expect(find.textContaining('AI 裁决质量风险提示（非阻塞参考）'), findsOneWidget);
      expect(find.textContaining('无法判读 2 条'), findsOneWidget);
      expect(find.textContaining('substitution（已禁用批量模式）'), findsOneWidget);
    },
  );

  testWidgets(
    'ExportReadinessScreen distinguishes scorecard fetch failure (unavailable) from zero-adjudication and retries cleanly',
    (tester) async {
      final executor = _ScriptedExportAndAuditExecutor(
        onScorecard: (callIndex) async {
          if (callIndex == 0) {
            return (
              exitCode: 1,
              stdout: '',
              stderr: 'sqlite busy: database locked',
            );
          }
          return (
            exitCode: 0,
            stdout: _scorecardJson(
              autoCount: 10,
              spotCount: 5,
              effectiveCount: 5,
              sufficientData: true,
              accuracy: 0.96,
            ),
            stderr: '',
          );
        },
      );
      final readinessService = ExportReadinessService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );
      final auditService = AdjudicationAuditService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );

      await tester.pumpWidget(
        MaterialApp(
          home: ExportReadinessScreen(
            service: readinessService,
            options: defaultOptions,
            auditService: auditService,
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Core readiness still visible; scorecard failure surfaced as unavailable.
      expect(find.text('本次内容检查未发现阻塞'), findsOneWidget);
      expect(
        find.byKey(
          const ValueKey('export-readiness-adjudication-card-unavailable'),
        ),
        findsOneWidget,
      );
      expect(find.textContaining('非零裁决'), findsOneWidget);

      // Retry transitions cleanly to healthy.
      await tester.tap(
        find.byKey(const ValueKey('export-readiness-retry-scorecard')),
      );
      await tester.pumpAndSettle();
      expect(
        find.byKey(
          const ValueKey('export-readiness-adjudication-card-healthy'),
        ),
        findsOneWidget,
      );
    },
  );

  testWidgets(
    'ExportReadinessScreen ignores out-of-order stale scorecard responses and refreshes after closing audit console',
    (tester) async {
      final firstSlow =
          Completer<({int exitCode, String stdout, String stderr})>();
      final secondFast =
          Completer<({int exitCode, String stdout, String stderr})>();
      final executor = _ScriptedExportAndAuditExecutor(
        onScorecard: (callIndex) {
          if (callIndex == 0) return firstSlow.future;
          if (callIndex == 1) return secondFast.future;
          return Future<({int exitCode, String stdout, String stderr})>.value((
            exitCode: 0,
            stdout: _scorecardJson(
              autoCount: 15,
              spotCount: 6,
              effectiveCount: 6,
              sufficientData: true,
              accuracy: 0.95,
            ),
            stderr: '',
          ));
        },
      );
      final readinessService = ExportReadinessService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );
      final auditService = AdjudicationAuditService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );

      await tester.pumpWidget(
        MaterialApp(
          home: ExportReadinessScreen(
            service: readinessService,
            options: defaultOptions,
            auditService: auditService,
          ),
        ),
      );
      await tester.pump();
      await tester.pump();

      // Trigger refresh before firstSlow completes.
      await tester.tap(find.byTooltip('重新检查内容'));
      await tester.pump();
      await tester.pump();

      // Newer scorecard (criticalSuspended) resolves first.
      secondFast.complete((
        exitCode: 0,
        stdout: _scorecardJson(
          autoCount: 15,
          spotCount: 4,
          effectiveCount: 4,
          sufficientData: true,
          accuracy: 0.50,
          autoAllowed: false,
          patternBulkAllowed: false,
        ),
        stderr: '',
      ));
      await tester.pumpAndSettle();
      expect(
        find.byKey(
          const ValueKey(
            'export-readiness-adjudication-card-criticalSuspended',
          ),
        ),
        findsOneWidget,
      );

      // Stale firstSlow resolves later with healthy — must be ignored.
      firstSlow.complete((
        exitCode: 0,
        stdout: _scorecardJson(
          autoCount: 15,
          spotCount: 5,
          effectiveCount: 5,
          sufficientData: true,
          accuracy: 1.0,
        ),
        stderr: '',
      ));
      await tester.pumpAndSettle();
      expect(
        find.byKey(
          const ValueKey(
            'export-readiness-adjudication-card-criticalSuspended',
          ),
        ),
        findsOneWidget,
      );

      // Open Audit Console and close it -> triggers refresh to healthy (callIndex >= 2).
      await tester.tap(
        find.byKey(const ValueKey('export-readiness-open-audit-console')),
      );
      await tester.pumpAndSettle();
      await tester.pageBack();
      await tester.pumpAndSettle();

      expect(
        find.byKey(
          const ValueKey('export-readiness-adjudication-card-healthy'),
        ),
        findsOneWidget,
      );
    },
  );
}

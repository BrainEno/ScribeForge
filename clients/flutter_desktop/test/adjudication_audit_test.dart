import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/adjudication_audit.dart';
import 'package:scribeforge_desktop/screens/review/adjudication_audit_screen.dart';
import 'package:scribeforge_desktop/services/adjudication_audit_service.dart';
import 'package:scribeforge_desktop/services/cli_executor.dart';

class _FakeAuditCliExecutor implements ScribeForgeCliExecutor {
  final List<List<String>> calls = <List<String>>[];
  bool rolledBack = false;

  @override
  Future<void> cancel() async {}

  @override
  Future<int> run({
    required String executable,
    required List<String> arguments,
    required void Function(String chunk) onOutput,
    required void Function(String chunk) onError,
  }) async {
    calls.add(List<String>.from(arguments));
    final actionIdx = arguments.indexOf('--action');
    final action = actionIdx >= 0 && actionIdx + 1 < arguments.length
        ? arguments[actionIdx + 1]
        : 'scorecard';

    if (action == 'scorecard') {
      onOutput(
        jsonEncode(<String, Object?>{
          'project_id': 7,
          'auto_adjudicated_count': rolledBack ? 10 : 15,
          'remaining_human_queue': rolledBack ? 8 : 3,
          'auto_adjudication_coverage': rolledBack ? 0.5556 : 0.8333,
          'spot_check_count': 4,
          'spot_check_confirmed': 3,
          'spot_check_accuracy': 0.75,
          'cross_verification_total': 2,
          'dual_agent_verifications': 1,
          'degraded_single_agent_verifications': 1,
          'inter_agent_disagreement_rate': 0.0,
          'human_override_count': 1,
          'human_override_rate': 0.0625,
          'calibrated_thresholds': <String, Object?>{
            'punctuation': <String, Object?>{
              'conflict_kind': 'punctuation',
              'base_threshold': 0.88,
              'calibrated_threshold': 0.92,
              'medium_floor': 0.70,
              'auto_adjudicate_allowed': true,
              'pattern_bulk_allowed': true,
              'samples': 4,
              'confirmed': 4,
              'corrected': 0,
              'unresolvable': 0,
              'accuracy': 1.0,
            },
            'character_substitution': <String, Object?>{
              'conflict_kind': 'character_substitution',
              'base_threshold': 0.92,
              'calibrated_threshold': 0.98,
              'medium_floor': 0.75,
              'auto_adjudicate_allowed': false,
              'pattern_bulk_allowed': false,
              'samples': 5,
              'confirmed': 3,
              'corrected': 2,
              'unresolvable': 0,
              'accuracy': 0.60,
            },
          },
          'accuracy_by_conflict_type': <String, Object?>{},
          'accuracy_by_model': <String, Object?>{
            'opencode:qwen2.5-vl-7b': <String, Object?>{
              'samples': 4,
              'confirmed': 3,
              'corrected': 1,
              'accuracy': 0.75,
            },
          },
          'recent_batches': <Object?>[
            <String, Object?>{
              'batch_id': 'batch-punct-001',
              'batch_kind': 'pattern',
              'rule_key': 'punctuation::->：',
              'agent_name': 'opencode',
              'model_name': 'qwen2.5-vl-7b',
              'status': rolledBack ? 'rolled_back' : 'completed',
              'total_targeted': 5,
              'accepted_count': 5,
              'rejected_count': 0,
              'skipped_count': 0,
              'created_at': '2026-12-27T01:00:00Z',
            },
          ],
        }),
      );
      return 0;
    }

    if (action == 'spot-check') {
      final strategyIdx = arguments.indexOf('--strategy');
      final strategy = strategyIdx >= 0
          ? arguments[strategyIdx + 1]
          : 'stratified_all';
      onOutput(
        jsonEncode(<String, Object?>{
          'project_id': 7,
          'strategy': strategy,
          'pool_size': 15,
          'sample_count': 1,
          'samples': <Object?>[
            <String, Object?>{
              'decision_id': 101,
              'page_index': 2,
              'pair_index': 0,
              'selected_text': '她说：“今晚月色很好。”',
              'agent_name': 'opencode',
              'model_name': 'qwen2.5-vl-7b',
              'confidence_tier': 'HIGH_CONFIDENCE',
              'conflict_kind': 'punctuation',
              'batch_id': 'batch-punct-001',
              'rule_key': 'punctuation::->：',
              'risk_score': 0.72,
              'created_at': '2026-12-27T01:00:00Z',
            },
          ],
        }),
      );
      return 0;
    }

    if (action == 'record-spot-check') {
      final verdictIdx = arguments.indexOf('--verdict');
      final verdict = verdictIdx >= 0 ? arguments[verdictIdx + 1] : 'confirmed';
      onOutput(
        jsonEncode(<String, Object?>{
          'feedback_id': 9,
          'decision_id': 101,
          'human_verdict': verdict,
          'override_decision_id': verdict == 'corrected' ? 202 : null,
          'conflict_kind': 'punctuation',
          'updated_calibrated_policy': <String, Object?>{
            'conflict_kind': 'punctuation',
            'base_threshold': 0.88,
            'calibrated_threshold': 0.90,
            'medium_floor': 0.70,
            'auto_adjudicate_allowed': true,
            'pattern_bulk_allowed': true,
            'samples': 5,
            'confirmed': 5,
            'corrected': 0,
            'unresolvable': 0,
            'accuracy': 1.0,
          },
        }),
      );
      return 0;
    }

    if (action == 'rollback') {
      final isDryRun = arguments.contains('--dry-run');
      if (!isDryRun) {
        rolledBack = true;
      }
      onOutput(
        jsonEncode(<String, Object?>{
          'dry_run': isDryRun,
          'rolled_back_count': 5,
          'rolled_back_decision_ids': <int>[101, 102, 103, 104, 105],
          'batch_id': 'batch-punct-001',
          'rule_key': null,
          'reason': 'desktop rollback',
        }),
      );
      return 0;
    }

    onError('unknown action: $action');
    return 1;
  }
}

void main() {
  test('AdjudicationAuditService parses scorecard, spot-check, feedback, and rollback', () async {
    final executor = _FakeAuditCliExecutor();
    final service = AdjudicationAuditService(
      executor: executor,
      executable: 'scribeforge',
      storePath: '/tmp/store',
      projectId: 7,
    );

    final scorecard = await service.fetchScorecard();
    expect(scorecard.autoAdjudicatedCount, 15);
    expect(scorecard.hasSuspendedPolicy, isTrue);
    expect(scorecard.activeRuleKeys, <String>['punctuation::->：']);

    final report = await service.fetchSpotCheck(
      strategy: SpotCheckStrategy.highRiskPages,
      sampleSize: 10,
    );
    expect(report.strategy, 'high_risk_pages');
    expect(report.samples, hasLength(1));
    expect(report.samples.first.confidenceTierLabel, '高置信度');

    final fb = await service.recordSpotCheckFeedback(
      decisionId: 101,
      verdict: SpotCheckVerdict.corrected,
      correctedText: '她说：“今晚月色真好。”',
      notes: '手工校正',
    );
    expect(fb.overrideDecisionId, 202);
    expect(fb.updatedPolicy?.calibratedThreshold, 0.90);

    final preview = await service.rollback(
      batchId: 'batch-punct-001',
      reason: 'preview',
      dryRun: true,
    );
    expect(preview.dryRun, isTrue);
    expect(preview.rolledBackCount, 5);
  });

  testWidgets(
    'AdjudicationAuditScreen renders scorecard, records spot-check feedback, and runs dry-run + confirmed rollback',
    (tester) async {
      final executor = _FakeAuditCliExecutor();
      final service = AdjudicationAuditService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );

      await tester.pumpWidget(
        MaterialApp(
          home: AdjudicationAuditScreen(
            service: service,
            projectTitle: '旧版文学扫描测试',
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Tab 1: Scorecard KPIs and suspended policy warning.
      expect(find.text('15 条'), findsOneWidget);
      expect(find.text('83.3%'), findsOneWidget);
      expect(find.textContaining('已暂停自动裁决'), findsWidgets);

      // Tab 2: Stratified spot-check & live human feedback calibration.
      await tester.tap(find.byKey(const ValueKey('audit-tab-spotcheck')));
      await tester.pumpAndSettle();
      expect(find.text('她说：“今晚月色很好。”'), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('audit-confirm-101')));
      await tester.pumpAndSettle();
      expect(find.text('已反馈：确认正确'), findsOneWidget);
      expect(
        executor.calls.any(
          (args) =>
              args.contains('record-spot-check') && args.contains('confirmed'),
        ),
        isTrue,
      );

      // Tab 3: Rollback tab with dry-run preview dialog then confirmed rollback.
      await tester.tap(find.byKey(const ValueKey('audit-tab-rollback')));
      await tester.pumpAndSettle();

      final rollbackBtn = find.byKey(
        const ValueKey('audit-rollback-batch-batch-punct-001'),
      );
      await tester.ensureVisible(rollbackBtn);
      await tester.tap(rollbackBtn);
      await tester.pumpAndSettle();

      expect(find.text('预计回滚条目数：5 条'), findsOneWidget);
      await tester.tap(
        find.byKey(const ValueKey('audit-rollback-confirm-button')),
      );
      await tester.pumpAndSettle();

      expect(find.text('已回滚'), findsOneWidget);
      expect(
        executor.calls.any(
          (args) => args.contains('rollback') && args.contains('--dry-run'),
        ),
        isTrue,
      );
      expect(
        executor.calls.any(
          (args) => args.contains('rollback') && !args.contains('--dry-run'),
        ),
        isTrue,
      );
    },
  );
}

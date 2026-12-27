import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/adjudication_audit.dart';
import 'package:scribeforge_desktop/screens/review/adjudication_audit_screen.dart';
import 'package:scribeforge_desktop/services/adjudication_audit_service.dart';
import 'package:scribeforge_desktop/services/cli_executor.dart';

/// Valid 1x1 transparent PNG encoded as base64 for deterministic Image.memory tests.
const String _kTinyPngBase64 =
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=';

class _FakeAuditCliExecutor implements ScribeForgeCliExecutor {
  _FakeAuditCliExecutor({
    this.imageErrorCode,
    this.imageErrorMessage,
    this.spotCheckCompleters,
    this.releaseLeasesGate,
  });

  final List<List<String>> calls = <List<String>>[];
  bool rolledBack = false;
  bool leasesReleased = false;
  final String? imageErrorCode;
  final String? imageErrorMessage;
  final List<Completer<String>>? spotCheckCompleters;
  final Completer<void>? releaseLeasesGate;
  int _spotCheckCallIndex = 0;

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
          'spot_check_count': 6,
          'spot_check_effective_count': 4,
          'spot_check_confirmed': 3,
          'spot_check_corrected': 1,
          'spot_check_unresolvable': 2,
          'spot_check_sufficient_data': true,
          'spot_check_accuracy': 0.75,
          'cross_verification_total': 2,
          'dual_agent_verifications': 1,
          'degraded_single_agent_verifications': 1,
          'inter_agent_disagreement_rate': 0.0,
          'human_override_count': 1,
          'human_override_rate': 0.0625,
          'active_escalations_count': 2,
          'escalations_by_routing': <String, int>{
            'human_unresolvable': 1,
            'defer_to_human': 1,
          },
          'active_leases_count': leasesReleased ? 0 : 2,
          'calibrated_thresholds': <String, Object?>{
            'punctuation': <String, Object?>{
              'conflict_kind': 'punctuation',
              'base_threshold': 0.88,
              'calibrated_threshold': 0.92,
              'medium_floor': 0.70,
              'auto_adjudicate_allowed': true,
              'pattern_bulk_allowed': true,
              'samples': 6,
              'effective_samples': 4,
              'confirmed': 4,
              'corrected': 0,
              'unresolvable': 2,
              'sufficient_data': true,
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
              'effective_samples': 5,
              'confirmed': 3,
              'corrected': 2,
              'unresolvable': 0,
              'sufficient_data': true,
              'accuracy': 0.60,
            },
          },
          'accuracy_by_conflict_type': <String, Object?>{
            'punctuation': <String, Object?>{
              'samples': 6,
              'effective_samples': 4,
              'confirmed': 4,
              'corrected': 0,
              'unresolvable': 2,
              'sufficient_data': true,
              'accuracy': 1.0,
            },
          },
          'accuracy_by_model': <String, Object?>{
            'opencode:qwen2.5-vl-7b': <String, Object?>{
              'samples': 6,
              'effective_samples': 4,
              'confirmed': 3,
              'corrected': 1,
              'unresolvable': 2,
              'sufficient_data': true,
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
      if (spotCheckCompleters != null &&
          _spotCheckCallIndex < spotCheckCompleters!.length) {
        final payload =
            await spotCheckCompleters![_spotCheckCallIndex++].future;
        onOutput(payload);
        return 0;
      }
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
              'verification_id': 12,
              'page_index': 2,
              'pair_index': 0,
              'selected_text': '她说：“今晚月色很好。”',
              'primary_text': '她说:"今晚月色很好。"',
              'secondary_text': '她说：“今晚月色很好。”',
              'primary_ocr_confidence': 0.89,
              'secondary_ocr_confidence': 0.96,
              'context_before': <String>['窗外起风了。'],
              'context_after': <String>['我点了点头。'],
              'agent_name': 'opencode',
              'model_name': 'qwen2.5-vl-7b',
              'confidence_tier': 'HIGH_CONFIDENCE',
              'conflict_kind': 'punctuation',
              'batch_id': 'batch-punct-001',
              'rule_key': 'punctuation::->：',
              'risk_score': 0.72,
              'created_at': '2026-12-27T01:00:00Z',
              'existing_feedback': null,
            },
          ],
        }),
      );
      return 0;
    }

    if (action == 'sample-evidence') {
      final modeIdx = arguments.indexOf('--view-mode');
      final mode = modeIdx >= 0 ? arguments[modeIdx + 1] : 'tight_crop';
      onOutput(
        jsonEncode(<String, Object?>{
          'decision_id': 101,
          'project_id': 7,
          'page_index': 2,
          'pair_index': 0,
          'view_mode': mode,
          'selected_text': '她说：“今晚月色很好。”',
          'primary_text': '她说:"今晚月色很好。"',
          'secondary_text': '她说：“今晚月色很好。”',
          'vlm_text': '她说：“今晚月色很好。”',
          'primary_ocr_confidence': 0.89,
          'secondary_ocr_confidence': 0.96,
          'context': <String, Object?>{
            'before': <String>['窗外起风了。'],
            'after': <String>['我点了点头。'],
          },
          'image_base64': imageErrorCode == null ? _kTinyPngBase64 : null,
          'mime_type': imageErrorCode == null ? 'image/png' : null,
          'image_error_code': imageErrorCode,
          'image_error_message': imageErrorMessage,
          'is_stale': false,
          'is_active': true,
          'existing_feedback': null,
          'source_image_unmodified': true,
        }),
      );
      return 0;
    }

    if (action == 'record-spot-check') {
      final verdictIdx = arguments.indexOf('--verdict');
      final verdict = verdictIdx >= 0 ? arguments[verdictIdx + 1] : 'confirmed';
      final corrIdx = arguments.indexOf('--corrected-text');
      final corrText = corrIdx >= 0 ? arguments[corrIdx + 1] : null;
      onOutput(
        jsonEncode(<String, Object?>{
          'feedback_id': 9,
          'decision_id': 101,
          'human_verdict': verdict,
          'corrected_text': corrText,
          'override_decision_id': verdict == 'corrected' ? 202 : null,
          'conflict_kind': 'punctuation',
          'duplicate': false,
          'already_recorded': false,
          'updated_calibrated_policy': <String, Object?>{
            'conflict_kind': 'punctuation',
            'base_threshold': 0.88,
            'calibrated_threshold': 0.90,
            'medium_floor': 0.70,
            'auto_adjudicate_allowed': true,
            'pattern_bulk_allowed': true,
            'samples': 7,
            'effective_samples': 5,
            'confirmed': 5,
            'corrected': 0,
            'unresolvable': 2,
            'sufficient_data': true,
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
          'already_rolled_back_count': 0,
          'matched_decision_ids': <int>[101, 102, 103, 104, 105],
          'already_rolled_back_ids': <int>[],
          'missing_decision_ids': <int>[],
          'batch_id': 'batch-punct-001',
          'rule_key': null,
          'reason': 'desktop rollback',
        }),
      );
      return 0;
    }

    if (action == 'escalations') {
      final routingIdx = arguments.indexOf('--routing');
      final routingFilter = routingIdx >= 0 && routingIdx + 1 < arguments.length
          ? arguments[routingIdx + 1]
          : null;
      final allItems = <Map<String, Object?>>[
        <String, Object?>{
          'escalation_id': 301,
          'page_index': 3,
          'pair_index': 1,
          'verification_id': 12,
          'review_token': 'tok-301',
          'conflict_kind': 'character_substitution',
          'routing': 'human_unresolvable',
          'tier': 'UNRESOLVABLE',
          'agent_name': 'opencode',
          'model_name': 'qwen2.5-vl-7b',
          'suggested_choice': 'unresolvable',
          'suggested_text': null,
          'reported_confidence': 0.22,
          'rationale': '扫描墨迹遮挡，无法分辨「入」或「人」。',
          'created_at': '2026-12-27T02:00:00Z',
          'primary_text': '入夜后风势渐紧',
          'secondary_text': '人夜后风势渐紧',
          'score': 0.65,
          'is_stale_token': false,
        },
        <String, Object?>{
          'escalation_id': 302,
          'page_index': 5,
          'pair_index': 0,
          'verification_id': 12,
          'review_token': 'tok-302',
          'conflict_kind': 'proper_noun',
          'routing': 'defer_to_human',
          'tier': 'LOW_CONFIDENCE',
          'agent_name': 'opencode',
          'model_name': 'qwen2.5-vl-7b',
          'suggested_choice': 'primary',
          'suggested_text': '顾维钧',
          'reported_confidence': 0.58,
          'rationale': '人名生僻字置信度不足，转人工确认。',
          'created_at': '2026-12-27T02:05:00Z',
          'primary_text': '顾维钧',
          'secondary_text': '顾维均',
          'score': 0.71,
          'is_stale_token': true,
        },
      ];
      final filtered = routingFilter == null
          ? allItems
          : allItems.where((e) => e['routing'] == routingFilter).toList();
      onOutput(
        jsonEncode(<String, Object?>{
          'project_id': 7,
          'total_active': allItems.length,
          'by_routing': <String, int>{
            'human_unresolvable': 1,
            'defer_to_human': 1,
          },
          'items': filtered,
        }),
      );
      return 0;
    }

    if (action == 'leases') {
      onOutput(
        jsonEncode(<String, Object?>{
          'project_id': 7,
          'action': 'list',
          'active_count': leasesReleased ? 0 : 2,
          'released_count': 0,
          'by_owner': leasesReleased
              ? <String, int>{}
              : <String, int>{'worker-stuck': 2},
          'leases': leasesReleased
              ? <Object?>[]
              : <Object?>[
                  <String, Object?>{
                    'page_index': 2,
                    'pair_index': 0,
                    'owner_agent': 'worker-stuck',
                    'lease_token': 'lease-001',
                    'remaining_seconds': 240.0,
                  },
                  <String, Object?>{
                    'page_index': 2,
                    'pair_index': 1,
                    'owner_agent': 'worker-stuck',
                    'lease_token': 'lease-002',
                    'remaining_seconds': 240.0,
                  },
                ],
        }),
      );
      return 0;
    }

    if (action == 'release-leases') {
      if (releaseLeasesGate != null) {
        await releaseLeasesGate!.future;
      }
      leasesReleased = true;
      onOutput(
        jsonEncode(<String, Object?>{
          'project_id': 7,
          'action': 'release',
          'active_count': 0,
          'released_count': 2,
          'by_owner': <String, int>{},
          'leases': <Object?>[],
        }),
      );
      return 0;
    }

    onError('unknown action: $action');
    return 1;
  }
}

void main() {
  test('AdjudicationAuditService parses scorecard, spot-check, evidence, feedback, and rollback', () async {
    final executor = _FakeAuditCliExecutor();
    final service = AdjudicationAuditService(
      executor: executor,
      executable: 'scribeforge',
      storePath: '/tmp/store',
      projectId: 7,
    );

    final scorecard = await service.fetchScorecard();
    expect(scorecard.autoAdjudicatedCount, 15);
    expect(scorecard.spotCheckEffectiveCount, 4);
    expect(scorecard.spotCheckUnresolvable, 2);
    expect(scorecard.hasSuspendedPolicy, isTrue);
    expect(scorecard.accuracyByConflictType, hasLength(1));
    expect(scorecard.activeRuleKeys, <String>['punctuation::->：']);

    final report = await service.fetchSpotCheck(
      strategy: SpotCheckStrategy.highRiskPages,
      sampleSize: 10,
    );
    expect(report.strategy, 'high_risk_pages');
    expect(report.samples, hasLength(1));
    expect(report.samples.first.primaryText, '她说:"今晚月色很好。"');
    expect(report.samples.first.confidenceTierLabel, '高置信度');

    final evidence = await service.fetchSampleEvidence(
      decisionId: 101,
      viewMode: EvidenceViewMode.expandedContext,
    );
    expect(evidence.hasVisualImage, isTrue);
    expect(evidence.viewMode, EvidenceViewMode.expandedContext);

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
    expect(preview.matchedDecisionIds, <int>[101, 102, 103, 104, 105]);
  });

  testWidgets(
    'AdjudicationAuditScreen renders evidence-first scorecard, visual evidence, feedback, and snapshot-locked rollback',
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

      // Tab 1: Scorecard KPIs, conflict-type accuracy, unresolvable disclosure, suspended warning.
      expect(find.text('15 条'), findsOneWidget);
      expect(find.text('83.3%'), findsOneWidget);
      expect(find.textContaining('无法判读 2'), findsWidgets);
      final scorecardScrollable = find
          .descendant(
            of: find.byType(ListView),
            matching: find.byType(Scrollable),
          )
          .first;
      await tester.scrollUntilVisible(
        find.textContaining('已暂停自动裁决'),
        200,
        scrollable: scorecardScrollable,
      );
      expect(find.textContaining('已暂停自动裁决'), findsWidgets);
      final conflictSection = find.byKey(
        const ValueKey('audit-conflict-accuracy-section'),
      );
      await tester.scrollUntilVisible(
        conflictSection,
        200,
        scrollable: scorecardScrollable,
      );
      expect(conflictSection, findsOneWidget);

      // Tab 2: Stratified spot-check shows Primary/Secondary OCR + Agent text + visual evidence.
      await tester.tap(find.byKey(const ValueKey('audit-tab-spotcheck')));
      await tester.pumpAndSettle();
      expect(find.textContaining('她说:"今晚月色很好。"'), findsOneWidget);
      expect(find.textContaining('AI 最终采用：她说：“今晚月色很好。”'), findsOneWidget);

      // Expand visual evidence and switch to expanded_context mode.
      await tester.tap(find.byKey(const ValueKey('audit-evidence-toggle-101')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('audit-evidence-image-101')),
        findsOneWidget,
      );
      await tester.tap(
        find.byKey(const ValueKey('audit-evidence-mode-101-expanded_context')),
      );
      await tester.pumpAndSettle();
      expect(
        executor.calls.any(
          (args) =>
              args.contains('sample-evidence') &&
              args.contains('expanded_context'),
        ),
        isTrue,
      );

      // Confirm disables buttons after recording.
      await tester.tap(find.byKey(const ValueKey('audit-confirm-101')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('audit-recorded-badge-101')),
        findsOneWidget,
      );
      final confirmBtn = tester.widget<FilledButton>(
        find.byKey(const ValueKey('audit-confirm-101')),
      );
      expect(confirmBtn.onPressed, isNull);

      // Tab 3: Rollback tab sends exact previewed decision_ids snapshot on confirm.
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
          (args) =>
              args.contains('rollback') &&
              !args.contains('--dry-run') &&
              args.contains('--decision-ids') &&
              args.contains('101,102,103,104,105'),
        ),
        isTrue,
      );
    },
  );

  testWidgets(
    'AdjudicationAuditScreen blocks blind confirm on missing image and blocks unchanged correction text',
    (tester) async {
      final executor = _FakeAuditCliExecutor(
        imageErrorCode: 'missing_image',
        imageErrorMessage: 'scan file deleted',
      );
      final service = AdjudicationAuditService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );

      await tester.pumpWidget(
        MaterialApp(home: AdjudicationAuditScreen(service: service)),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('audit-tab-spotcheck')));
      await tester.pumpAndSettle();

      // Expanding evidence reveals explicit image error and disables blind Confirm.
      await tester.tap(find.byKey(const ValueKey('audit-evidence-toggle-101')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('audit-evidence-error-101')),
        findsOneWidget,
      );
      final confirmBtn = tester.widget<FilledButton>(
        find.byKey(const ValueKey('audit-confirm-101')),
      );
      expect(confirmBtn.onPressed, isNull);

      // Opening correction dialog disables submit until text differs from AI selection.
      await tester.tap(find.byKey(const ValueKey('audit-correct-101')));
      await tester.pumpAndSettle();
      final submitInitial = tester.widget<FilledButton>(
        find.byKey(const ValueKey('audit-correction-submit-button')),
      );
      expect(submitInitial.onPressed, isNull);

      await tester.enterText(
        find.byKey(const ValueKey('audit-correction-text-field')),
        '她说：“今晚月色真好。”',
      );
      await tester.pumpAndSettle();
      final submitChanged = tester.widget<FilledButton>(
        find.byKey(const ValueKey('audit-correction-submit-button')),
      );
      expect(submitChanged.onPressed, isNotNull);
      await tester.tap(
        find.byKey(const ValueKey('audit-correction-submit-button')),
      );
      await tester.pumpAndSettle();
      expect(
        executor.calls.any(
          (args) =>
              args.contains('record-spot-check') &&
              args.contains('corrected') &&
              args.contains('她说：“今晚月色真好。”'),
        ),
        isTrue,
      );
    },
  );

  testWidgets(
    'AdjudicationAuditScreen restores persisted feedback and ignores out-of-order stale spot-check responses',
    (tester) async {
      final slowFirst = Completer<String>();
      final fastSecond = Completer<String>();
      final executor = _FakeAuditCliExecutor(
        spotCheckCompleters: <Completer<String>>[slowFirst, fastSecond],
      );
      final service = AdjudicationAuditService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );

      await tester.pumpWidget(
        MaterialApp(home: AdjudicationAuditScreen(service: service)),
      );
      await tester.pump();

      await tester.tap(find.byKey(const ValueKey('audit-tab-spotcheck')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));

      // Trigger a second newer spot-check request before the first resolves.
      await tester.tap(find.byKey(const ValueKey('audit-strategy-dropdown')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      await tester.tap(find.text('高风险页优先').last);
      await tester.pump();

      // Newer response resolves first with persisted feedback on decision 202.
      fastSecond.complete(
        jsonEncode(<String, Object?>{
          'project_id': 7,
          'strategy': 'high_risk_pages',
          'pool_size': 1,
          'sample_count': 1,
          'samples': <Object?>[
            <String, Object?>{
              'decision_id': 202,
              'page_index': 4,
              'pair_index': 1,
              'selected_text': '最新请求返回的文字',
              'agent_name': 'opencode',
              'model_name': 'qwen2.5-vl-7b',
              'confidence_tier': 'HIGH_CONFIDENCE',
              'conflict_kind': 'substitution',
              'created_at': '2026-12-27T01:00:00Z',
              'existing_feedback': <String, Object?>{
                'feedback_id': 55,
                'human_verdict': 'confirmed',
                'corrected_text': null,
                'notes': '已持久化',
                'created_at': '2026-12-27T01:05:00Z',
              },
            },
          ],
        }),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('最新请求返回的文字'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('audit-recorded-badge-202')),
        findsOneWidget,
      );
      final persistedBtn = tester.widget<FilledButton>(
        find.byKey(const ValueKey('audit-confirm-202')),
      );
      expect(persistedBtn.onPressed, isNull);

      // Older response resolves late -> MUST NOT overwrite newer response!
      slowFirst.complete(
        jsonEncode(<String, Object?>{
          'project_id': 7,
          'strategy': 'stratified_all',
          'pool_size': 1,
          'sample_count': 1,
          'samples': <Object?>[
            <String, Object?>{
              'decision_id': 101,
              'page_index': 0,
              'pair_index': 0,
              'selected_text': '过期旧请求文字',
              'agent_name': 'opencode',
              'model_name': 'qwen2.5-vl-7b',
              'confidence_tier': 'HIGH_CONFIDENCE',
              'conflict_kind': 'punctuation',
              'created_at': '2026-12-27T01:00:00Z',
            },
          ],
        }),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('最新请求返回的文字'), findsOneWidget);
      expect(find.textContaining('过期旧请求文字'), findsNothing);
    },
  );

  test('AdjudicationAuditService fetches escalations, active leases, and releases stuck leases', () async {
    final executor = _FakeAuditCliExecutor();
    final service = AdjudicationAuditService(
      executor: executor,
      executable: 'scribeforge',
      storePath: '/tmp/store',
      projectId: 7,
    );

    final escAll = await service.fetchEscalations();
    expect(escAll.totalActive, 2);
    expect(escAll.byRouting['human_unresolvable'], 1);
    expect(escAll.items, hasLength(2));
    expect(escAll.items.first.routingLabel, '无法辨认');

    final escFiltered = await service.fetchEscalations(
      routing: 'defer_to_human',
    );
    expect(escFiltered.items, hasLength(1));
    expect(escFiltered.items.single.escalationId, 302);
    expect(escFiltered.items.single.routingLabel, '低置信度 / 人工复核');
    expect(escFiltered.items.single.suggestedText, '顾维钧');
    expect(escFiltered.items.single.isStaleToken, isTrue);
    expect(escAll.items.first.isStaleToken, isFalse);

    final leases = await service.fetchLeases();
    expect(leases.activeCount, 2);
    expect(leases.byOwner['worker-stuck'], 2);

    expect(() => service.releaseLeases(), throwsArgumentError);

    final released = await service.releaseLeases(forceAll: true);
    expect(released.releasedCount, 2);
    expect(released.activeCount, 0);
    expect(
      executor.calls.any(
        (args) =>
            args.contains('release-leases') && args.contains('--force-all'),
      ),
      isTrue,
    );
  });

  testWidgets(
    'AdjudicationAuditScreen renders AI escalation queue with routing filters and confirmation-guarded lease release',
    (tester) async {
      final executor = _FakeAuditCliExecutor();
      final service = AdjudicationAuditService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );

      await tester.pumpWidget(
        MaterialApp(home: AdjudicationAuditScreen(service: service)),
      );
      await tester.pumpAndSettle();

      // Scorecard tab shows active escalations KPI, active leases KPI, and recovery card.
      expect(find.text('AI 升级待人工'), findsOneWidget);
      expect(find.text('活跃 Agent 租约'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('audit-active-leases-card')),
        findsOneWidget,
      );
      expect(find.textContaining('worker-stuck：2 条'), findsOneWidget);

      // Confirmation-guarded release of all active leases.
      final releaseAllBtn = find.byKey(
        const ValueKey('audit-release-all-leases-button'),
      );
      await tester.ensureVisible(releaseAllBtn);
      await tester.pumpAndSettle();
      await tester.tap(releaseAllBtn);
      await tester.pumpAndSettle();
      expect(find.text('确认释放 Agent 租约（防卡死恢复）'), findsOneWidget);

      await tester.tap(
        find.byKey(const ValueKey('audit-release-leases-confirm-button')),
      );
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('audit-active-leases-card')),
        findsNothing,
      );
      expect(
        executor.calls.any(
          (args) =>
              args.contains('release-leases') && args.contains('--force-all'),
        ),
        isTrue,
      );

      // Switch to 4th tab: AI Escalation Queue.
      await tester.tap(find.byKey(const ValueKey('audit-tab-escalations')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('audit-escalation-card-301')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('audit-escalation-card-302')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('audit-escalation-stale-301')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('audit-escalation-stale-302')),
        findsOneWidget,
      );
      expect(find.textContaining('入夜后风势渐紧'), findsOneWidget);
      expect(find.textContaining('顾维钧'), findsWidgets);

      // Filter by routing = human_unresolvable.
      await tester.tap(
        find.byKey(
          const ValueKey('audit-escalation-filter-human_unresolvable'),
        ),
      );
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('audit-escalation-card-301')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('audit-escalation-card-302')),
        findsNothing,
      );
      expect(
        executor.calls.any(
          (args) =>
              args.contains('escalations') &&
              args.contains('--routing') &&
              args.contains('human_unresolvable'),
        ),
        isTrue,
      );
    },
  );

  testWidgets(
    'AdjudicationAuditScreen resets _busyReleaseLeases even when a concurrent refresh supersedes _leasesReq',
    (tester) async {
      final gate = Completer<void>();
      final executor = _FakeAuditCliExecutor(releaseLeasesGate: gate);
      final service = AdjudicationAuditService(
        executor: executor,
        executable: 'scribeforge',
        storePath: '/tmp/store',
        projectId: 7,
      );

      await tester.pumpWidget(
        MaterialApp(home: AdjudicationAuditScreen(service: service)),
      );
      await tester.pumpAndSettle();

      // Start releasing leases (held open by gate).
      final releaseAllBtn = find.byKey(
        const ValueKey('audit-release-all-leases-button'),
      );
      await tester.ensureVisible(releaseAllBtn);
      await tester.pumpAndSettle();
      await tester.tap(releaseAllBtn);
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('audit-release-leases-confirm-button')),
      );
      await tester.pump();

      // While release-leases is still in-flight, trigger a full refresh so _leasesReq increments.
      await tester.tap(find.byKey(const ValueKey('audit-refresh-button')));
      await tester.pumpAndSettle();

      // Now complete the in-flight release-leases call.
      gate.complete();
      await tester.pumpAndSettle();

      // Because the concurrent refresh kept leases visible (before gate completed),
      // verify the release button is re-enabled and NOT permanently locked.
      final btnWidget = tester.widget<FilledButton>(releaseAllBtn);
      expect(btnWidget.onPressed, isNotNull);
    },
  );
}

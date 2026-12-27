import 'dart:convert';

/// Supported stratified spot-check strategies for autonomous MCP adjudication.
enum SpotCheckStrategy {
  stratifiedAll('stratified_all', '全维度分层抽检'),
  highRiskPages('high_risk_pages', '高风险页优先'),
  confidenceTier('confidence_tier', '按置信度分层'),
  conflictType('conflict_type', '按冲突类型分层'),
  agentModel('agent_model', '按 Agent 模型分层'),
  batchRule('batch_rule', '按批量规则分层'),
  random('random', '全量随机抽检');

  const SpotCheckStrategy(this.wireValue, this.label);

  final String wireValue;
  final String label;
}

/// Human spot-check feedback verdict that drives dynamic threshold calibration.
enum SpotCheckVerdict {
  confirmed('confirmed', '确认正确'),
  corrected('corrected', '标为错误并修正'),
  unresolvable('unresolvable', '无法判读');

  const SpotCheckVerdict(this.wireValue, this.label);

  final String wireValue;
  final String label;
}

/// Calibrated auto-adjudication threshold policy for a single conflict kind.
class CalibratedPolicySummary {
  const CalibratedPolicySummary({
    required this.conflictKind,
    required this.baseThreshold,
    required this.calibratedThreshold,
    required this.mediumFloor,
    required this.autoAdjudicateAllowed,
    required this.patternBulkAllowed,
    required this.samples,
    required this.confirmed,
    required this.corrected,
    required this.unresolvable,
    required this.accuracy,
  });

  factory CalibratedPolicySummary.fromJson(Map<String, dynamic> json) {
    return CalibratedPolicySummary(
      conflictKind: (json['conflict_kind'] as String?) ?? 'default',
      baseThreshold: _asDouble(json['base_threshold']),
      calibratedThreshold: _asDouble(json['calibrated_threshold']),
      mediumFloor: _asDouble(json['medium_floor']),
      autoAdjudicateAllowed: (json['auto_adjudicate_allowed'] as bool?) ?? true,
      patternBulkAllowed: (json['pattern_bulk_allowed'] as bool?) ?? true,
      samples: _asInt(json['samples']),
      confirmed: _asInt(json['confirmed']),
      corrected: _asInt(json['corrected']),
      unresolvable: _asInt(json['unresolvable']),
      accuracy: json['accuracy'] == null ? null : _asDouble(json['accuracy']),
    );
  }

  final String conflictKind;
  final double baseThreshold;
  final double calibratedThreshold;
  final double mediumFloor;
  final bool autoAdjudicateAllowed;
  final bool patternBulkAllowed;
  final int samples;
  final int confirmed;
  final int corrected;
  final int unresolvable;
  final double? accuracy;
}

/// Grouped spot-check accuracy bucket (by conflict type, model, or rule).
class AccuracyBucket {
  const AccuracyBucket({
    required this.key,
    required this.samples,
    required this.confirmed,
    required this.corrected,
    required this.accuracy,
  });

  factory AccuracyBucket.fromEntry(String key, Map<String, dynamic> json) {
    return AccuracyBucket(
      key: key,
      samples: _asInt(json['samples']),
      confirmed: _asInt(json['confirmed']),
      corrected: _asInt(json['corrected']),
      accuracy: _asDouble(json['accuracy']),
    );
  }

  final String key;
  final int samples;
  final int confirmed;
  final int corrected;
  final double accuracy;
}

/// Recent autonomous agent adjudication batch summary.
class AgentBatchSummary {
  const AgentBatchSummary({
    required this.batchId,
    required this.batchKind,
    required this.ruleKey,
    required this.agentName,
    required this.modelName,
    required this.status,
    required this.totalTargeted,
    required this.acceptedCount,
    required this.rejectedCount,
    required this.skippedCount,
    required this.createdAt,
  });

  factory AgentBatchSummary.fromJson(Map<String, dynamic> json) {
    return AgentBatchSummary(
      batchId: (json['batch_id'] as String?) ?? '',
      batchKind: (json['batch_kind'] as String?) ?? 'single',
      ruleKey: json['rule_key'] as String?,
      agentName: (json['agent_name'] as String?) ?? 'mcp-agent',
      modelName: (json['model_name'] as String?) ?? '',
      status: (json['status'] as String?) ?? 'completed',
      totalTargeted: _asInt(json['total_targeted']),
      acceptedCount: _asInt(json['accepted_count']),
      rejectedCount: _asInt(json['rejected_count']),
      skippedCount: _asInt(json['skipped_count']),
      createdAt: (json['created_at'] as String?) ?? '',
    );
  }

  final String batchId;
  final String batchKind;
  final String? ruleKey;
  final String agentName;
  final String modelName;
  final String status;
  final int totalTargeted;
  final int acceptedCount;
  final int rejectedCount;
  final int skippedCount;
  final String createdAt;

  bool get isRolledBack => status == 'rolled_back';
}

/// Full quality scorecard returned by `scribeforge adjudication-audit --action scorecard`.
class AdjudicationScorecard {
  const AdjudicationScorecard({
    required this.projectId,
    required this.autoAdjudicatedCount,
    required this.remainingHumanQueue,
    required this.autoAdjudicationCoverage,
    required this.spotCheckCount,
    required this.spotCheckConfirmed,
    required this.spotCheckAccuracy,
    required this.crossVerificationTotal,
    required this.dualAgentVerifications,
    required this.degradedSingleAgentVerifications,
    required this.interAgentDisagreementRate,
    required this.humanOverrideCount,
    required this.humanOverrideRate,
    required this.calibratedThresholds,
    required this.accuracyByConflictType,
    required this.accuracyByModel,
    required this.recentBatches,
  });

  factory AdjudicationScorecard.fromJsonString(String raw) {
    final decoded = jsonDecode(raw);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('质检计分卡返回的不是有效 JSON 对象。');
    }
    return AdjudicationScorecard.fromJson(decoded);
  }

  factory AdjudicationScorecard.fromJson(Map<String, dynamic> json) {
    final rawCal = json['calibrated_thresholds'];
    final thresholds = <CalibratedPolicySummary>[];
    if (rawCal is Map<String, dynamic>) {
      for (final entry in rawCal.entries) {
        if (entry.value is Map<String, dynamic>) {
          thresholds.add(
            CalibratedPolicySummary.fromJson(
              entry.value as Map<String, dynamic>,
            ),
          );
        }
      }
    }
    final rawBatches = json['recent_batches'];
    final batches = <AgentBatchSummary>[];
    if (rawBatches is List<dynamic>) {
      for (final item in rawBatches) {
        if (item is Map<String, dynamic>) {
          batches.add(AgentBatchSummary.fromJson(item));
        }
      }
    }
    return AdjudicationScorecard(
      projectId: _asInt(json['project_id']),
      autoAdjudicatedCount: _asInt(json['auto_adjudicated_count']),
      remainingHumanQueue: _asInt(json['remaining_human_queue']),
      autoAdjudicationCoverage: _asDouble(json['auto_adjudication_coverage']),
      spotCheckCount: _asInt(json['spot_check_count']),
      spotCheckConfirmed: _asInt(json['spot_check_confirmed']),
      spotCheckAccuracy: json['spot_check_accuracy'] == null
          ? null
          : _asDouble(json['spot_check_accuracy']),
      crossVerificationTotal: _asInt(json['cross_verification_total']),
      dualAgentVerifications: _asInt(json['dual_agent_verifications']),
      degradedSingleAgentVerifications: _asInt(
        json['degraded_single_agent_verifications'],
      ),
      interAgentDisagreementRate: json['inter_agent_disagreement_rate'] == null
          ? null
          : _asDouble(json['inter_agent_disagreement_rate']),
      humanOverrideCount: _asInt(json['human_override_count']),
      humanOverrideRate: _asDouble(json['human_override_rate']),
      calibratedThresholds: List<CalibratedPolicySummary>.unmodifiable(
        thresholds,
      ),
      accuracyByConflictType: _parseBuckets(json['accuracy_by_conflict_type']),
      accuracyByModel: _parseBuckets(json['accuracy_by_model']),
      recentBatches: List<AgentBatchSummary>.unmodifiable(batches),
    );
  }

  final int projectId;
  final int autoAdjudicatedCount;
  final int remainingHumanQueue;
  final double autoAdjudicationCoverage;
  final int spotCheckCount;
  final int spotCheckConfirmed;
  final double? spotCheckAccuracy;
  final int crossVerificationTotal;
  final int dualAgentVerifications;
  final int degradedSingleAgentVerifications;
  final double? interAgentDisagreementRate;
  final int humanOverrideCount;
  final double humanOverrideRate;
  final List<CalibratedPolicySummary> calibratedThresholds;
  final List<AccuracyBucket> accuracyByConflictType;
  final List<AccuracyBucket> accuracyByModel;
  final List<AgentBatchSummary> recentBatches;

  /// Distinct non-empty rule keys present in recent batches for one-click rule rollback.
  List<String> get activeRuleKeys {
    final seen = <String>{};
    final rules = <String>[];
    for (final batch in recentBatches) {
      final key = batch.ruleKey;
      if (!batch.isRolledBack &&
          key != null &&
          key.isNotEmpty &&
          seen.add(key)) {
        rules.add(key);
      }
    }
    return rules;
  }

  bool get hasSuspendedPolicy =>
      calibratedThresholds.any((p) => !p.autoAdjudicateAllowed);
}

/// One sampled MCP Agent decision returned by `adjudication-audit --action spot-check`.
class SpotCheckSampleItem {
  const SpotCheckSampleItem({
    required this.decisionId,
    required this.pageIndex,
    required this.pairIndex,
    required this.selectedText,
    required this.agentName,
    required this.modelName,
    required this.confidenceTier,
    required this.conflictKind,
    required this.batchId,
    required this.ruleKey,
    required this.riskScore,
    required this.createdAt,
  });

  factory SpotCheckSampleItem.fromJson(Map<String, dynamic> json) {
    return SpotCheckSampleItem(
      decisionId: _asInt(json['decision_id']),
      pageIndex: _asInt(json['page_index']),
      pairIndex: _asInt(json['pair_index']),
      selectedText: (json['selected_text'] as String?) ?? '',
      agentName: (json['agent_name'] as String?) ?? 'mcp-agent',
      modelName: (json['model_name'] as String?) ?? '',
      confidenceTier: (json['confidence_tier'] as String?) ?? 'UNSPECIFIED',
      conflictKind: (json['conflict_kind'] as String?) ?? 'unknown',
      batchId: json['batch_id'] as String?,
      ruleKey: json['rule_key'] as String?,
      riskScore: json['risk_score'] == null
          ? null
          : _asDouble(json['risk_score']),
      createdAt: (json['created_at'] as String?) ?? '',
    );
  }

  final int decisionId;
  final int pageIndex;
  final int pairIndex;
  final String selectedText;
  final String agentName;
  final String modelName;
  final String confidenceTier;
  final String conflictKind;
  final String? batchId;
  final String? ruleKey;
  final double? riskScore;
  final String createdAt;

  String get confidenceTierLabel => switch (confidenceTier) {
    'HIGH_CONFIDENCE' => '高置信度',
    'MEDIUM_CONFIDENCE' => '中置信度',
    'LOW_CONFIDENCE' => '低置信度',
    'UNRESOLVABLE' => '无法判读',
    _ => confidenceTier,
  };
}

/// Stratified spot-check payload returned by `adjudication-audit --action spot-check`.
class SpotCheckReport {
  const SpotCheckReport({
    required this.projectId,
    required this.strategy,
    required this.poolSize,
    required this.sampleCount,
    required this.samples,
  });

  factory SpotCheckReport.fromJsonString(String raw) {
    final decoded = jsonDecode(raw);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('分层抽检返回的不是有效 JSON 对象。');
    }
    final rawSamples = decoded['samples'];
    final samples = <SpotCheckSampleItem>[];
    if (rawSamples is List<dynamic>) {
      for (final item in rawSamples) {
        if (item is Map<String, dynamic>) {
          samples.add(SpotCheckSampleItem.fromJson(item));
        }
      }
    }
    return SpotCheckReport(
      projectId: _asInt(decoded['project_id']),
      strategy: (decoded['strategy'] as String?) ?? 'stratified_all',
      poolSize: _asInt(decoded['pool_size']),
      sampleCount: _asInt(decoded['sample_count']),
      samples: List<SpotCheckSampleItem>.unmodifiable(samples),
    );
  }

  final int projectId;
  final String strategy;
  final int poolSize;
  final int sampleCount;
  final List<SpotCheckSampleItem> samples;
}

/// Response returned after recording human spot-check feedback.
class SpotCheckFeedbackResult {
  const SpotCheckFeedbackResult({
    required this.feedbackId,
    required this.decisionId,
    required this.humanVerdict,
    required this.overrideDecisionId,
    required this.conflictKind,
    required this.updatedPolicy,
  });

  factory SpotCheckFeedbackResult.fromJsonString(String raw) {
    final decoded = jsonDecode(raw);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('抽检反馈返回的不是有效 JSON 对象。');
    }
    final rawPolicy = decoded['updated_calibrated_policy'];
    return SpotCheckFeedbackResult(
      feedbackId: _asInt(decoded['feedback_id']),
      decisionId: _asInt(decoded['decision_id']),
      humanVerdict: (decoded['human_verdict'] as String?) ?? 'confirmed',
      overrideDecisionId: decoded['override_decision_id'] == null
          ? null
          : _asInt(decoded['override_decision_id']),
      conflictKind: (decoded['conflict_kind'] as String?) ?? 'default',
      updatedPolicy: rawPolicy is Map<String, dynamic>
          ? CalibratedPolicySummary.fromJson(rawPolicy)
          : null,
    );
  }

  final int feedbackId;
  final int decisionId;
  final String humanVerdict;
  final int? overrideDecisionId;
  final String conflictKind;
  final CalibratedPolicySummary? updatedPolicy;
}

/// Dry-run preview or executed result from `adjudication-audit --action rollback`.
class RollbackActionResult {
  const RollbackActionResult({
    required this.dryRun,
    required this.rolledBackCount,
    required this.matchedDecisionIds,
    required this.batchId,
    required this.ruleKey,
    required this.reason,
  });

  factory RollbackActionResult.fromJsonString(String raw) {
    final decoded = jsonDecode(raw);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('回滚结果返回的不是有效 JSON 对象。');
    }
    final rawIds =
        decoded['rolled_back_decision_ids'] ??
        decoded['would_rollback_decision_ids'] ??
        decoded['decision_ids'];
    final ids = <int>[];
    if (rawIds is List<dynamic>) {
      for (final item in rawIds) {
        ids.add(_asInt(item));
      }
    }
    return RollbackActionResult(
      dryRun: (decoded['dry_run'] as bool?) ?? false,
      rolledBackCount: _asInt(
        decoded['rolled_back_count'] ??
            decoded['would_rollback_count'] ??
            ids.length,
      ),
      matchedDecisionIds: List<int>.unmodifiable(ids),
      batchId: decoded['batch_id'] as String?,
      ruleKey: decoded['rule_key'] as String?,
      reason: (decoded['reason'] as String?) ?? '',
    );
  }

  final bool dryRun;
  final int rolledBackCount;
  final List<int> matchedDecisionIds;
  final String? batchId;
  final String? ruleKey;
  final String reason;
}

List<AccuracyBucket> _parseBuckets(Object? raw) {
  if (raw is! Map<String, dynamic>) return const <AccuracyBucket>[];
  final out = <AccuracyBucket>[];
  for (final entry in raw.entries) {
    if (entry.value is Map<String, dynamic>) {
      out.add(
        AccuracyBucket.fromEntry(
          entry.key,
          entry.value as Map<String, dynamic>,
        ),
      );
    }
  }
  return List<AccuracyBucket>.unmodifiable(out);
}

int _asInt(Object? value) {
  if (value is int) return value;
  if (value is num) return value.toInt();
  if (value is String) return int.tryParse(value) ?? 0;
  return 0;
}

double _asDouble(Object? value) {
  if (value is double) return value;
  if (value is num) return value.toDouble();
  if (value is String) return double.tryParse(value) ?? 0.0;
  return 0.0;
}

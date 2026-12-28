import 'dart:convert';
import 'dart:typed_data';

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

  static SpotCheckVerdict fromWire(String raw) => switch (raw) {
    'corrected' => SpotCheckVerdict.corrected,
    'unresolvable' => SpotCheckVerdict.unresolvable,
    _ => SpotCheckVerdict.confirmed,
  };
}

/// Visual evidence crop granularity backed by `build_visual_evidence()`.
enum EvidenceViewMode {
  tightCrop('tight_crop', '局部裁剪'),
  expandedContext('expanded_context', '扩展上下文'),
  fullPage('full_page', '整页预览');

  const EvidenceViewMode(this.wireValue, this.label);

  final String wireValue;
  final String label;
}

/// Persisted active spot-check feedback attached to a decision.
class ExistingSpotCheckFeedback {
  const ExistingSpotCheckFeedback({
    required this.feedbackId,
    required this.verdict,
    required this.correctedText,
    required this.notes,
    required this.createdAt,
  });

  factory ExistingSpotCheckFeedback.fromJson(Map<String, dynamic> json) {
    return ExistingSpotCheckFeedback(
      feedbackId: _asInt(json['feedback_id']),
      verdict: SpotCheckVerdict.fromWire(
        (json['human_verdict'] as String?) ?? 'confirmed',
      ),
      correctedText: json['corrected_text'] as String?,
      notes: (json['notes'] as String?) ?? '',
      createdAt: (json['created_at'] as String?) ?? '',
    );
  }

  final int feedbackId;
  final SpotCheckVerdict verdict;
  final String? correctedText;
  final String notes;
  final String createdAt;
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
    int? effectiveSamples,
    bool? sufficientData,
  }) : effectiveSamples = effectiveSamples ?? (confirmed + corrected),
       sufficientData =
           sufficientData ??
           ((effectiveSamples ?? (confirmed + corrected)) >= 3);

  factory CalibratedPolicySummary.fromJson(Map<String, dynamic> json) {
    final confirmed = _asInt(json['confirmed']);
    final corrected = _asInt(json['corrected']);
    final eff = json['effective_samples'] == null
        ? confirmed + corrected
        : _asInt(json['effective_samples']);
    final suff = json['sufficient_data'] == null
        ? eff >= 3
        : (json['sufficient_data'] as bool);
    return CalibratedPolicySummary(
      conflictKind: (json['conflict_kind'] as String?) ?? 'default',
      baseThreshold: _asDouble(json['base_threshold']),
      calibratedThreshold: _asDouble(json['calibrated_threshold']),
      mediumFloor: _asDouble(json['medium_floor']),
      autoAdjudicateAllowed: (json['auto_adjudicate_allowed'] as bool?) ?? true,
      patternBulkAllowed: (json['pattern_bulk_allowed'] as bool?) ?? true,
      samples: _asInt(json['samples']),
      confirmed: confirmed,
      corrected: corrected,
      unresolvable: _asInt(json['unresolvable']),
      accuracy: json['accuracy'] == null ? null : _asDouble(json['accuracy']),
      effectiveSamples: eff,
      sufficientData: suff,
    );
  }

  final String conflictKind;
  final double baseThreshold;
  final double calibratedThreshold;
  final double mediumFloor;
  final bool autoAdjudicateAllowed;
  final bool patternBulkAllowed;
  final int samples;
  final int effectiveSamples;
  final int confirmed;
  final int corrected;
  final int unresolvable;
  final bool sufficientData;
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
    this.unresolvable = 0,
    int? effectiveSamples,
    bool? sufficientData,
  }) : effectiveSamples = effectiveSamples ?? (confirmed + corrected),
       sufficientData =
           sufficientData ??
           ((effectiveSamples ?? (confirmed + corrected)) >= 3);

  factory AccuracyBucket.fromEntry(String key, Map<String, dynamic> json) {
    final confirmed = _asInt(json['confirmed']);
    final corrected = _asInt(json['corrected']);
    final eff = json['effective_samples'] == null
        ? confirmed + corrected
        : _asInt(json['effective_samples']);
    final suff = json['sufficient_data'] == null
        ? eff >= 3
        : (json['sufficient_data'] as bool);
    return AccuracyBucket(
      key: key,
      samples: _asInt(json['samples']),
      effectiveSamples: eff,
      confirmed: confirmed,
      corrected: corrected,
      unresolvable: _asInt(json['unresolvable']),
      sufficientData: suff,
      accuracy: json['accuracy'] == null ? null : _asDouble(json['accuracy']),
    );
  }

  final String key;
  final int samples;
  final int effectiveSamples;
  final int confirmed;
  final int corrected;
  final int unresolvable;
  final bool sufficientData;
  final double? accuracy;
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
    this.spotCheckCorrected = 0,
    this.spotCheckUnresolvable = 0,
    this.activeEscalationsCount = 0,
    this.escalationsByRouting = const <String, int>{},
    this.activeLeasesCount = 0,
    int? spotCheckEffectiveCount,
    bool? spotCheckSufficientData,
  }) : spotCheckEffectiveCount =
           spotCheckEffectiveCount ?? (spotCheckCount - spotCheckUnresolvable),
       spotCheckSufficientData =
           spotCheckSufficientData ??
           ((spotCheckEffectiveCount ??
                   (spotCheckCount - spotCheckUnresolvable)) >=
               3);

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
    final spotCount = _asInt(json['spot_check_count']);
    final spotConfirmed = _asInt(json['spot_check_confirmed']);
    final spotCorrected = _asInt(json['spot_check_corrected']);
    final spotUnresolvable = _asInt(json['spot_check_unresolvable']);
    final spotEffective = json['spot_check_effective_count'] == null
        ? (spotCorrected > 0
              ? spotConfirmed + spotCorrected
              : (spotCount - spotUnresolvable).clamp(0, spotCount))
        : _asInt(json['spot_check_effective_count']);
    final spotSufficient = json['spot_check_sufficient_data'] == null
        ? spotEffective >= 3
        : (json['spot_check_sufficient_data'] as bool);

    return AdjudicationScorecard(
      projectId: _asInt(json['project_id']),
      autoAdjudicatedCount: _asInt(json['auto_adjudicated_count']),
      remainingHumanQueue: _asInt(json['remaining_human_queue']),
      activeEscalationsCount: _asInt(json['active_escalations_count']),
      escalationsByRouting: _asIntMap(json['escalations_by_routing']),
      activeLeasesCount: _asInt(json['active_leases_count']),
      autoAdjudicationCoverage: _asDouble(json['auto_adjudication_coverage']),
      spotCheckCount: spotCount,
      spotCheckEffectiveCount: spotEffective,
      spotCheckConfirmed: spotConfirmed,
      spotCheckCorrected: spotCorrected,
      spotCheckUnresolvable: spotUnresolvable,
      spotCheckSufficientData: spotSufficient,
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
  final int activeEscalationsCount;
  final Map<String, int> escalationsByRouting;
  final int activeLeasesCount;
  final double autoAdjudicationCoverage;
  final int spotCheckCount;
  final int spotCheckEffectiveCount;
  final int spotCheckConfirmed;
  final int spotCheckCorrected;
  final int spotCheckUnresolvable;
  final bool spotCheckSufficientData;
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

  bool get hasRestrictedPolicy => calibratedThresholds.any(
    (p) => !p.autoAdjudicateAllowed || !p.patternBulkAllowed,
  );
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
    this.verificationId,
    this.primaryText = '',
    this.secondaryText = '',
    this.primaryOcrConfidence,
    this.secondaryOcrConfidence,
    this.reportedConfidence,
    this.contextBefore = const <String>[],
    this.contextAfter = const <String>[],
    this.existingFeedback,
  });

  factory SpotCheckSampleItem.fromJson(Map<String, dynamic> json) {
    final rawFb = json['existing_feedback'];
    return SpotCheckSampleItem(
      decisionId: _asInt(json['decision_id']),
      verificationId: json['verification_id'] == null
          ? null
          : _asInt(json['verification_id']),
      pageIndex: _asInt(json['page_index']),
      pairIndex: _asInt(json['pair_index']),
      selectedText: (json['selected_text'] as String?) ?? '',
      primaryText: (json['primary_text'] as String?) ?? '',
      secondaryText: (json['secondary_text'] as String?) ?? '',
      primaryOcrConfidence: json['primary_ocr_confidence'] == null
          ? null
          : _asDouble(json['primary_ocr_confidence']),
      secondaryOcrConfidence: json['secondary_ocr_confidence'] == null
          ? null
          : _asDouble(json['secondary_ocr_confidence']),
      reportedConfidence: json['reported_confidence'] == null
          ? null
          : _asDouble(json['reported_confidence']),
      contextBefore: _asStringList(json['context_before']),
      contextAfter: _asStringList(json['context_after']),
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
      existingFeedback: rawFb is Map<String, dynamic>
          ? ExistingSpotCheckFeedback.fromJson(rawFb)
          : null,
    );
  }

  final int decisionId;
  final int? verificationId;
  final int pageIndex;
  final int pairIndex;
  final String selectedText;
  final String primaryText;
  final String secondaryText;
  final double? primaryOcrConfidence;
  final double? secondaryOcrConfidence;
  final double? reportedConfidence;
  final List<String> contextBefore;
  final List<String> contextAfter;
  final String agentName;
  final String modelName;
  final String confidenceTier;
  final String conflictKind;
  final String? batchId;
  final String? ruleKey;
  final double? riskScore;
  final String createdAt;
  final ExistingSpotCheckFeedback? existingFeedback;

  String get confidenceTierLabel => switch (confidenceTier) {
    'HIGH_CONFIDENCE' => '高置信度',
    'MEDIUM_CONFIDENCE' => '中置信度',
    'LOW_CONFIDENCE' => '低置信度',
    'UNRESOLVABLE' => '无法判读',
    _ => confidenceTier,
  };
}

/// Visual & textual evidence for one spot-check decision from `sample-evidence`.
class SpotCheckEvidenceDetail {
  const SpotCheckEvidenceDetail({
    required this.decisionId,
    required this.pageIndex,
    required this.pairIndex,
    required this.viewMode,
    required this.selectedText,
    required this.primaryText,
    required this.secondaryText,
    required this.vlmText,
    required this.primaryOcrConfidence,
    required this.secondaryOcrConfidence,
    required this.contextBefore,
    required this.contextAfter,
    required this.imageBytes,
    required this.imageErrorCode,
    required this.imageErrorMessage,
    required this.isStale,
    required this.isActive,
    required this.existingFeedback,
    required this.sourceImageUnmodified,
  });

  factory SpotCheckEvidenceDetail.fromJsonString(String raw) {
    final decoded = jsonDecode(raw);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('抽检证据返回的不是有效 JSON 对象。');
    }
    Uint8List? bytes;
    final b64 = decoded['image_base64'] as String?;
    if (b64 != null && b64.isNotEmpty) {
      bytes = base64Decode(b64);
    }
    final ctx = decoded['context'];
    final ctxMap = ctx is Map<String, dynamic>
        ? ctx
        : const <String, dynamic>{};
    final rawFb = decoded['existing_feedback'];
    final modeWire = (decoded['view_mode'] as String?) ?? 'tight_crop';
    final viewMode = EvidenceViewMode.values.firstWhere(
      (m) => m.wireValue == modeWire,
      orElse: () => EvidenceViewMode.tightCrop,
    );
    return SpotCheckEvidenceDetail(
      decisionId: _asInt(decoded['decision_id']),
      pageIndex: _asInt(decoded['page_index']),
      pairIndex: _asInt(decoded['pair_index']),
      viewMode: viewMode,
      selectedText: (decoded['selected_text'] as String?) ?? '',
      primaryText: (decoded['primary_text'] as String?) ?? '',
      secondaryText: (decoded['secondary_text'] as String?) ?? '',
      vlmText: decoded['vlm_text'] as String?,
      primaryOcrConfidence: decoded['primary_ocr_confidence'] == null
          ? null
          : _asDouble(decoded['primary_ocr_confidence']),
      secondaryOcrConfidence: decoded['secondary_ocr_confidence'] == null
          ? null
          : _asDouble(decoded['secondary_ocr_confidence']),
      contextBefore: _asStringList(ctxMap['before']),
      contextAfter: _asStringList(ctxMap['after']),
      imageBytes: bytes,
      imageErrorCode: decoded['image_error_code'] as String?,
      imageErrorMessage: decoded['image_error_message'] as String?,
      isStale: (decoded['is_stale'] as bool?) ?? false,
      isActive: (decoded['is_active'] as bool?) ?? true,
      existingFeedback: rawFb is Map<String, dynamic>
          ? ExistingSpotCheckFeedback.fromJson(rawFb)
          : null,
      sourceImageUnmodified:
          (decoded['source_image_unmodified'] as bool?) ?? true,
    );
  }

  final int decisionId;
  final int pageIndex;
  final int pairIndex;
  final EvidenceViewMode viewMode;
  final String selectedText;
  final String primaryText;
  final String secondaryText;
  final String? vlmText;
  final double? primaryOcrConfidence;
  final double? secondaryOcrConfidence;
  final List<String> contextBefore;
  final List<String> contextAfter;
  final Uint8List? imageBytes;
  final String? imageErrorCode;
  final String? imageErrorMessage;
  final bool isStale;
  final bool isActive;
  final ExistingSpotCheckFeedback? existingFeedback;
  final bool sourceImageUnmodified;

  bool get hasVisualImage =>
      imageBytes != null && imageBytes!.isNotEmpty && imageErrorCode == null;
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
    this.duplicate = false,
    this.alreadyRecorded = false,
    this.correctedText,
    this.notes = '',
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
      duplicate: (decoded['duplicate'] as bool?) ?? false,
      alreadyRecorded: (decoded['already_recorded'] as bool?) ?? false,
      correctedText: decoded['corrected_text'] as String?,
      notes: (decoded['notes'] as String?) ?? '',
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
  final bool duplicate;
  final bool alreadyRecorded;
  final String? correctedText;
  final String notes;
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
    this.alreadyRolledBackCount = 0,
    this.alreadyRolledBackIds = const <int>[],
    this.missingDecisionIds = const <int>[],
  });

  factory RollbackActionResult.fromJsonString(String raw) {
    final decoded = jsonDecode(raw);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('回滚结果返回的不是有效 JSON 对象。');
    }
    final rawIds =
        decoded['matched_decision_ids'] ??
        decoded['rolled_back_decision_ids'] ??
        decoded['would_rollback_decision_ids'] ??
        decoded['decision_ids'];
    final ids = _asIntList(rawIds);
    final alreadyIds = _asIntList(decoded['already_rolled_back_ids']);
    final missingIds = _asIntList(decoded['missing_decision_ids']);
    return RollbackActionResult(
      dryRun: (decoded['dry_run'] as bool?) ?? false,
      rolledBackCount: _asInt(
        decoded['rolled_back_count'] ??
            decoded['would_rollback_count'] ??
            ids.length,
      ),
      alreadyRolledBackCount: _asInt(decoded['already_rolled_back_count']),
      matchedDecisionIds: ids,
      alreadyRolledBackIds: alreadyIds,
      missingDecisionIds: missingIds,
      batchId: decoded['batch_id'] as String?,
      ruleKey: decoded['rule_key'] as String?,
      reason: (decoded['reason'] as String?) ?? '',
    );
  }

  final bool dryRun;
  final int rolledBackCount;
  final int alreadyRolledBackCount;
  final List<int> matchedDecisionIds;
  final List<int> alreadyRolledBackIds;
  final List<int> missingDecisionIds;
  final String? batchId;
  final String? ruleKey;
  final String reason;
}

/// One active AI-escalated item awaiting human review.
class AgentEscalationItem {
  const AgentEscalationItem({
    required this.escalationId,
    required this.pageIndex,
    required this.pairIndex,
    required this.verificationId,
    required this.reviewToken,
    required this.conflictKind,
    required this.routing,
    required this.tier,
    required this.agentName,
    required this.modelName,
    required this.suggestedChoice,
    required this.suggestedText,
    required this.reportedConfidence,
    required this.rationale,
    required this.createdAt,
    this.primaryText,
    this.secondaryText,
    this.score,
    this.isStaleToken = false,
  });

  factory AgentEscalationItem.fromJson(Map<String, dynamic> json) {
    return AgentEscalationItem(
      escalationId: _asInt(json['escalation_id']),
      pageIndex: _asInt(json['page_index']),
      pairIndex: _asInt(json['pair_index']),
      verificationId: _asInt(json['verification_id']),
      reviewToken: (json['review_token'] as String?) ?? '',
      conflictKind: (json['conflict_kind'] as String?) ?? '',
      routing: (json['routing'] as String?) ?? 'human_review',
      tier: (json['tier'] as String?) ?? '',
      agentName: (json['agent_name'] as String?) ?? '',
      modelName: (json['model_name'] as String?) ?? '',
      suggestedChoice: (json['suggested_choice'] as String?) ?? '',
      suggestedText: json['suggested_text'] as String?,
      reportedConfidence: json['reported_confidence'] == null
          ? null
          : _asDouble(json['reported_confidence']),
      rationale: (json['rationale'] as String?) ?? '',
      createdAt: (json['created_at'] as String?) ?? '',
      primaryText: json['primary_text'] as String?,
      secondaryText: json['secondary_text'] as String?,
      score: json['score'] == null ? null : _asDouble(json['score']),
      isStaleToken: json['is_stale_token'] == true,
    );
  }

  final int escalationId;
  final int pageIndex;
  final int pairIndex;
  final int verificationId;
  final String reviewToken;
  final String conflictKind;
  final String routing;
  final String tier;
  final String agentName;
  final String modelName;
  final String suggestedChoice;
  final String? suggestedText;
  final double? reportedConfidence;
  final String rationale;
  final String createdAt;
  final String? primaryText;
  final String? secondaryText;
  final double? score;
  final bool isStaleToken;

  String get routingLabel => routingLabelFor(routing);

  static String routingLabelFor(String code) => switch (code) {
    'human_unresolvable' => '无法辨认',
    'defer_to_human' => '低置信度 / 人工复核',
    'cross_verify' => '待交叉复核',
    'human_cross_verify_required' => '无副模型降级',
    'human_cross_verify_disagreement' => '交叉复核分歧',
    'human_low_confidence' => '置信度过低',
    'human_policy_suspended' => '策略已暂停',
    _ => code,
  };
}

/// Active AI escalation queue returned by `adjudication-audit --action escalations`.
class EscalationQueueReport {
  const EscalationQueueReport({
    required this.projectId,
    required this.totalActive,
    required this.byRouting,
    required this.items,
  });

  factory EscalationQueueReport.fromJsonString(String raw) {
    final decoded = jsonDecode(raw);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('升级队列返回的不是有效 JSON 对象。');
    }
    final rawItems = decoded['items'];
    final items = <AgentEscalationItem>[];
    if (rawItems is List<dynamic>) {
      for (final item in rawItems) {
        if (item is Map<String, dynamic>) {
          items.add(AgentEscalationItem.fromJson(item));
        }
      }
    }
    return EscalationQueueReport(
      projectId: _asInt(decoded['project_id']),
      totalActive: _asInt(decoded['total_active']),
      byRouting: _asIntMap(decoded['by_routing']),
      items: List<AgentEscalationItem>.unmodifiable(items),
    );
  }

  final int projectId;
  final int totalActive;
  final Map<String, int> byRouting;
  final List<AgentEscalationItem> items;
}

/// One active multi-agent claim lease.
class ActiveAgentLease {
  const ActiveAgentLease({
    required this.pageIndex,
    required this.pairIndex,
    required this.ownerAgent,
    required this.leaseToken,
    required this.remainingSeconds,
  });

  factory ActiveAgentLease.fromJson(Map<String, dynamic> json) {
    return ActiveAgentLease(
      pageIndex: _asInt(json['page_index']),
      pairIndex: _asInt(json['pair_index']),
      ownerAgent: (json['owner_agent'] as String?) ?? '',
      leaseToken: (json['lease_token'] as String?) ?? '',
      remainingSeconds: _asDouble(json['remaining_seconds']),
    );
  }

  final int pageIndex;
  final int pairIndex;
  final String ownerAgent;
  final String leaseToken;
  final double remainingSeconds;
}

/// Active lease telemetry & release result from `adjudication-audit --action leases/release-leases`.
class LeaseManagementReport {
  const LeaseManagementReport({
    required this.projectId,
    required this.action,
    required this.activeCount,
    required this.releasedCount,
    required this.byOwner,
    required this.leases,
  });

  factory LeaseManagementReport.fromJsonString(String raw) {
    final decoded = jsonDecode(raw);
    if (decoded is! Map<String, dynamic>) {
      throw const FormatException('租约信息返回的不是有效 JSON 对象。');
    }
    final rawLeases = decoded['leases'];
    final leases = <ActiveAgentLease>[];
    if (rawLeases is List<dynamic>) {
      for (final item in rawLeases) {
        if (item is Map<String, dynamic>) {
          leases.add(ActiveAgentLease.fromJson(item));
        }
      }
    }
    return LeaseManagementReport(
      projectId: _asInt(decoded['project_id']),
      action: (decoded['action'] as String?) ?? 'list',
      activeCount: _asInt(decoded['active_count']),
      releasedCount: _asInt(decoded['released_count']),
      byOwner: _asIntMap(decoded['by_owner']),
      leases: List<ActiveAgentLease>.unmodifiable(leases),
    );
  }

  final int projectId;
  final String action;
  final int activeCount;
  final int releasedCount;
  final Map<String, int> byOwner;
  final List<ActiveAgentLease> leases;
}

Map<String, int> _asIntMap(Object? raw) {
  if (raw is! Map<String, dynamic>) return const <String, int>{};
  return Map<String, int>.unmodifiable(<String, int>{
    for (final entry in raw.entries) entry.key: _asInt(entry.value),
  });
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

List<String> _asStringList(Object? raw) {
  if (raw is! List<dynamic>) return const <String>[];
  return List<String>.unmodifiable(raw.map((e) => '$e'));
}

List<int> _asIntList(Object? raw) {
  if (raw is! List<dynamic>) return const <int>[];
  return List<int>.unmodifiable(raw.map(_asInt));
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

import '../models/adjudication_audit.dart';
import 'cli_executor.dart';

/// Invokes `scribeforge adjudication-audit` for quality scorecards, stratified
/// spot-checking, visual evidence loading, human calibration feedback, and
/// append-only batch/rule rollback.
class AdjudicationAuditService {
  const AdjudicationAuditService({
    required this.executor,
    required this.executable,
    required this.storePath,
    required this.projectId,
  });

  final ScribeForgeCliExecutor executor;
  final String executable;
  final String storePath;
  final int projectId;

  Future<AdjudicationScorecard> fetchScorecard() async {
    final raw = await _runAudit(<String>['--action', 'scorecard']);
    return AdjudicationScorecard.fromJsonString(raw);
  }

  Future<SpotCheckReport> fetchSpotCheck({
    SpotCheckStrategy strategy = SpotCheckStrategy.stratifiedAll,
    int sampleSize = 15,
  }) async {
    final raw = await _runAudit(<String>[
      '--action',
      'spot-check',
      '--strategy',
      strategy.wireValue,
      '--sample-size',
      '$sampleSize',
    ]);
    return SpotCheckReport.fromJsonString(raw);
  }

  Future<SpotCheckEvidenceDetail> fetchSampleEvidence({
    required int decisionId,
    EvidenceViewMode viewMode = EvidenceViewMode.tightCrop,
  }) async {
    final raw = await _runAudit(<String>[
      '--action',
      'sample-evidence',
      '--decision-id',
      '$decisionId',
      '--view-mode',
      viewMode.wireValue,
    ]);
    return SpotCheckEvidenceDetail.fromJsonString(raw);
  }

  Future<SpotCheckFeedbackResult> recordSpotCheckFeedback({
    required int decisionId,
    required SpotCheckVerdict verdict,
    String? correctedText,
    String notes = '',
  }) async {
    final raw = await _runAudit(<String>[
      '--action',
      'record-spot-check',
      '--decision-id',
      '$decisionId',
      '--verdict',
      verdict.wireValue,
      if (correctedText != null && correctedText.trim().isNotEmpty) ...<String>[
        '--corrected-text',
        correctedText.trim(),
      ],
      if (notes.trim().isNotEmpty) ...<String>['--notes', notes.trim()],
    ]);
    return SpotCheckFeedbackResult.fromJsonString(raw);
  }

  Future<RollbackActionResult> rollback({
    String? batchId,
    String? ruleKey,
    List<int>? decisionIds,
    required String reason,
    bool dryRun = true,
  }) async {
    final raw = await _runAudit(<String>[
      '--action',
      'rollback',
      if (batchId != null && batchId.isNotEmpty) ...<String>[
        '--batch-id',
        batchId,
      ],
      if (ruleKey != null && ruleKey.isNotEmpty) ...<String>[
        '--rule-key',
        ruleKey,
      ],
      if (decisionIds != null && decisionIds.isNotEmpty) ...<String>[
        '--decision-ids',
        decisionIds.join(','),
      ],
      '--reason',
      reason.trim().isEmpty ? 'desktop user rollback' : reason.trim(),
      if (dryRun) '--dry-run',
    ]);
    return RollbackActionResult.fromJsonString(raw);
  }

  Future<EscalationQueueReport> fetchEscalations({
    String? routing,
    int limit = 100,
  }) async {
    final raw = await _runAudit(<String>[
      '--action',
      'escalations',
      if (routing != null && routing.trim().isNotEmpty) ...<String>[
        '--routing',
        routing.trim(),
      ],
      '--limit',
      '$limit',
    ]);
    return EscalationQueueReport.fromJsonString(raw);
  }

  Future<LeaseManagementReport> fetchLeases() async {
    final raw = await _runAudit(<String>['--action', 'leases']);
    return LeaseManagementReport.fromJsonString(raw);
  }

  Future<LeaseManagementReport> releaseLeases({
    String? ownerAgent,
    String? leaseToken,
    bool forceAll = false,
  }) async {
    final cleanOwner = ownerAgent?.trim() ?? '';
    final cleanToken = leaseToken?.trim() ?? '';
    if (!forceAll && cleanOwner.isEmpty && cleanToken.isEmpty) {
      throw ArgumentError('释放租约时必须指定 ownerAgent、leaseToken 或 forceAll=true。');
    }
    final raw = await _runAudit(<String>[
      '--action',
      'release-leases',
      if (cleanOwner.isNotEmpty) ...<String>['--owner-agent', cleanOwner],
      if (cleanToken.isNotEmpty) ...<String>['--lease-token', cleanToken],
      if (forceAll) '--force-all',
    ]);
    return LeaseManagementReport.fromJsonString(raw);
  }

  Future<String> _runAudit(List<String> extraArgs) async {
    final stdout = StringBuffer();
    final stderr = StringBuffer();
    final code = await executor.run(
      executable: executable,
      arguments: <String>[
        'adjudication-audit',
        '--store',
        storePath,
        '--project-id',
        '$projectId',
        ...extraArgs,
      ],
      onOutput: stdout.write,
      onError: stderr.write,
    );
    final payload = stdout.toString().trim();
    if (code != 0) {
      final errText = stderr.toString().trim();
      final detail = errText.isNotEmpty
          ? errText
          : (payload.isNotEmpty ? payload : '退出码 $code');
      throw StateError('AI 裁决质检命令执行失败：$detail');
    }
    if (payload.isEmpty) {
      throw const FormatException('AI 裁决质检命令未返回任何 JSON 输出。');
    }
    return payload;
  }
}

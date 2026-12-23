/// Models for the 6-Dimension Commercial Publishing Preflight Scorecard.
library;

enum PreflightGate { pass, passWithWarnings, block }

class PreflightDimensionScore {
  const PreflightDimensionScore({
    required this.dimension,
    required this.score,
    required this.weight,
    required this.summary,
  });

  final String dimension;
  final double score;
  final double weight;
  final String summary;

  factory PreflightDimensionScore.fromJson(Map<String, dynamic> json) {
    return PreflightDimensionScore(
      dimension: (json['dimension'] ?? '').toString(),
      score: (json['score'] as num?)?.toDouble() ?? 0.0,
      weight: (json['weight'] as num?)?.toDouble() ?? 0.0,
      summary: (json['summary'] ?? '').toString(),
    );
  }
}

class PreflightIssueItem {
  const PreflightIssueItem({
    required this.code,
    required this.severity,
    required this.dimension,
    required this.message,
    required this.remediation,
    this.pageNumber,
  });

  final String code;
  final String severity;
  final String dimension;
  final String message;
  final String remediation;
  final int? pageNumber;

  factory PreflightIssueItem.fromJson(Map<String, dynamic> json) {
    return PreflightIssueItem(
      code: (json['code'] ?? '').toString(),
      severity: (json['severity'] ?? 'info').toString(),
      dimension: (json['dimension'] ?? '').toString(),
      message: (json['message'] ?? '').toString(),
      remediation: (json['remediation'] ?? '').toString(),
      pageNumber: (json['page_number'] as num?)?.toInt(),
    );
  }
}

class PriorityReviewPageItem {
  const PriorityReviewPageItem({
    required this.pageNumber,
    required this.riskScore,
    required this.reasons,
  });

  final int pageNumber;
  final double riskScore;
  final List<String> reasons;

  factory PriorityReviewPageItem.fromJson(Map<String, dynamic> json) {
    return PriorityReviewPageItem(
      pageNumber: (json['page_number'] as num?)?.toInt() ?? 1,
      riskScore: (json['risk_score'] as num?)?.toDouble() ?? 0.0,
      reasons: (json['reasons'] as List<dynamic>? ?? const [])
          .map((e) => e.toString())
          .toList(growable: false),
    );
  }
}

class BookPreflightScorecard {
  const BookPreflightScorecard({
    required this.overallScore,
    required this.grade,
    required this.gate,
    required this.totalPages,
    required this.criticalCount,
    required this.warningCount,
    required this.dimensions,
    required this.issues,
    required this.priorityPages,
    required this.passedChecks,
  });

  final double overallScore;
  final String grade;
  final PreflightGate gate;
  final int totalPages;
  final int criticalCount;
  final int warningCount;
  final List<PreflightDimensionScore> dimensions;
  final List<PreflightIssueItem> issues;
  final List<PriorityReviewPageItem> priorityPages;
  final List<String> passedChecks;

  factory BookPreflightScorecard.fromJson(Map<String, dynamic> json) {
    final gateStr = (json['gate_status'] ?? 'block').toString();
    final gate = switch (gateStr) {
      'pass' => PreflightGate.pass,
      'pass_with_warnings' => PreflightGate.passWithWarnings,
      _ => PreflightGate.block,
    };
    return BookPreflightScorecard(
      overallScore: (json['overall_score'] as num?)?.toDouble() ?? 0.0,
      grade: (json['grade'] ?? 'F').toString(),
      gate: gate,
      totalPages: (json['total_pages'] as num?)?.toInt() ?? 0,
      criticalCount: (json['critical_count'] as num?)?.toInt() ?? 0,
      warningCount: (json['warning_count'] as num?)?.toInt() ?? 0,
      dimensions: (json['dimension_scores'] as List<dynamic>? ?? const [])
          .whereType<Map<String, dynamic>>()
          .map(PreflightDimensionScore.fromJson)
          .toList(growable: false),
      issues: (json['issues'] as List<dynamic>? ?? const [])
          .whereType<Map<String, dynamic>>()
          .map(PreflightIssueItem.fromJson)
          .toList(growable: false),
      priorityPages: (json['priority_pages'] as List<dynamic>? ?? const [])
          .whereType<Map<String, dynamic>>()
          .map(PriorityReviewPageItem.fromJson)
          .toList(growable: false),
      passedChecks: (json['passed_checks'] as List<dynamic>? ?? const [])
          .map((e) => e.toString())
          .toList(growable: false),
    );
  }
}

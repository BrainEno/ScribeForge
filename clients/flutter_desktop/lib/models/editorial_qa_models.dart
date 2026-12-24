/// Typed commercial batch-triage, revision diff, QA sign-off, and release bundle models.

class TriageLaneBucket {
  const TriageLaneBucket({
    required this.laneId,
    required this.label,
    required this.pageCount,
    required this.estimatedSeconds,
    required this.description,
  });

  final String laneId;
  final String label;
  final int pageCount;
  final double estimatedSeconds;
  final String description;

  factory TriageLaneBucket.fromJson(Map<String, dynamic> json) {
    return TriageLaneBucket(
      laneId: json['lane_id'] as String? ?? 'standard',
      label: json['label'] as String? ?? '',
      pageCount: (json['page_count'] as num?)?.toInt() ?? 0,
      estimatedSeconds: (json['estimated_seconds'] as num?)?.toDouble() ?? 0.0,
      description: json['description'] as String? ?? '',
    );
  }

  Map<String, dynamic> toJson() => {
    'lane_id': laneId,
    'label': label,
    'page_count': pageCount,
    'estimated_seconds': estimatedSeconds,
    'description': description,
  };
}

class PageSequenceAnomaly {
  const PageSequenceAnomaly({
    required this.kind,
    required this.scanIndex,
    required this.severity,
    required this.message,
  });

  final String kind;
  final int scanIndex;
  final String severity;
  final String message;

  bool get isCritical => severity == 'critical';

  factory PageSequenceAnomaly.fromJson(Map<String, dynamic> json) {
    return PageSequenceAnomaly(
      kind: json['kind'] as String? ?? 'unknown',
      scanIndex: (json['scan_index'] as num?)?.toInt() ?? 0,
      severity: json['severity'] as String? ?? 'warning',
      message: json['message'] as String? ?? '',
    );
  }

  Map<String, dynamic> toJson() => {
    'kind': kind,
    'scan_index': scanIndex,
    'severity': severity,
    'message': message,
  };
}

class ScanBatchTriageSummary {
  const ScanBatchTriageSummary({
    required this.totalPages,
    required this.recommendedWorkers,
    required this.estimatedTotalSeconds,
    required this.estimatedWallSeconds,
    required this.lanes,
    required this.anomalies,
    required this.priorityEscalationPages,
  });

  final int totalPages;
  final int recommendedWorkers;
  final double estimatedTotalSeconds;
  final double estimatedWallSeconds;
  final List<TriageLaneBucket> lanes;
  final List<PageSequenceAnomaly> anomalies;
  final List<int> priorityEscalationPages;

  int get criticalAnomalyCount =>
      anomalies.where((item) => item.isCritical).length;

  factory ScanBatchTriageSummary.fromJson(Map<String, dynamic> json) {
    return ScanBatchTriageSummary(
      totalPages: (json['total_pages'] as num?)?.toInt() ?? 0,
      recommendedWorkers: (json['recommended_workers'] as num?)?.toInt() ?? 4,
      estimatedTotalSeconds:
          (json['estimated_total_seconds'] as num?)?.toDouble() ?? 0.0,
      estimatedWallSeconds:
          (json['estimated_wall_seconds'] as num?)?.toDouble() ?? 0.0,
      lanes: ((json['lanes'] as List<dynamic>?) ?? const [])
          .whereType<Map<String, dynamic>>()
          .map(TriageLaneBucket.fromJson)
          .toList(),
      anomalies: ((json['anomalies'] as List<dynamic>?) ?? const [])
          .whereType<Map<String, dynamic>>()
          .map(PageSequenceAnomaly.fromJson)
          .toList(),
      priorityEscalationPages:
          ((json['priority_escalation_pages'] as List<dynamic>?) ?? const [])
              .whereType<num>()
              .map((n) => n.toInt())
              .toList(),
    );
  }

  Map<String, dynamic> toJson() => {
    'total_pages': totalPages,
    'recommended_workers': recommendedWorkers,
    'estimated_total_seconds': estimatedTotalSeconds,
    'estimated_wall_seconds': estimatedWallSeconds,
    'lanes': lanes.map((l) => l.toJson()).toList(),
    'anomalies': anomalies.map((a) => a.toJson()).toList(),
    'priority_escalation_pages': priorityEscalationPages,
  };

  static ScanBatchTriageSummary sample() {
    return const ScanBatchTriageSummary(
      totalPages: 420,
      recommendedWorkers: 8,
      estimatedTotalSeconds: 1120.0,
      estimatedWallSeconds: 140.0,
      lanes: [
        TriageLaneBucket(
          laneId: 'fast_track',
          label: '快速通道',
          pageCount: 268,
          estimatedSeconds: 321.6,
          description: '高清晰度规范页面，跳过重度修复',
        ),
        TriageLaneBucket(
          laneId: 'standard',
          label: '标准修复',
          pageCount: 102,
          estimatedSeconds: 285.6,
          description: '轻微倾斜与自适应对比度增强',
        ),
        TriageLaneBucket(
          laneId: 'heavy_restoration',
          label: '深度修复',
          pageCount: 44,
          estimatedSeconds: 286.0,
          description: '跨页中缝拆分、透印抑制与曲面展平',
        ),
        TriageLaneBucket(
          laneId: 'manual_escalation',
          label: '人工介入',
          pageCount: 6,
          estimatedSeconds: 72.0,
          description: '严重失焦或残损页，需人工复扫/精校',
        ),
      ],
      anomalies: [
        PageSequenceAnomaly(
          kind: 'missing_page_numbers',
          scanIndex: 148,
          severity: 'critical',
          message: '疑似漏扫页码: 第 145–146 页',
        ),
        PageSequenceAnomaly(
          kind: 'dpi_drift',
          scanIndex: 281,
          severity: 'warning',
          message: 'DPI 漂移: 当前 150 DPI，全书中位数 300 DPI',
        ),
      ],
      priorityEscalationPages: [42, 148, 219, 305, 388, 412],
    );
  }
}

class HotspotPageDiff {
  const HotspotPageDiff({
    required this.pageNumber,
    required this.editRate,
    required this.changedLines,
    required this.summary,
  });

  final int pageNumber;
  final double editRate;
  final int changedLines;
  final String summary;

  factory HotspotPageDiff.fromJson(Map<String, dynamic> json) {
    return HotspotPageDiff(
      pageNumber: (json['page_number'] as num?)?.toInt() ?? 0,
      editRate: (json['edit_rate'] as num?)?.toDouble() ?? 0.0,
      changedLines: (json['changed_lines'] as num?)?.toInt() ?? 0,
      summary: json['summary'] as String? ?? '',
    );
  }

  Map<String, dynamic> toJson() => {
    'page_number': pageNumber,
    'edit_rate': editRate,
    'changed_lines': changedLines,
    'summary': summary,
  };
}

class RoleSignoffItem {
  const RoleSignoffItem({
    required this.roleId,
    required this.roleLabel,
    required this.reviewerName,
    required this.signedOff,
    required this.notes,
  });

  final String roleId;
  final String roleLabel;
  final String reviewerName;
  final bool signedOff;
  final String notes;

  RoleSignoffItem copyWith({bool? signedOff, String? notes}) {
    return RoleSignoffItem(
      roleId: roleId,
      roleLabel: roleLabel,
      reviewerName: reviewerName,
      signedOff: signedOff ?? this.signedOff,
      notes: notes ?? this.notes,
    );
  }

  factory RoleSignoffItem.fromJson(Map<String, dynamic> json) {
    return RoleSignoffItem(
      roleId: json['role_id'] as String? ?? '',
      roleLabel: json['role_label'] as String? ?? '',
      reviewerName: json['reviewer_name'] as String? ?? '',
      signedOff: json['signed_off'] as bool? ?? false,
      notes: json['notes'] as String? ?? '',
    );
  }

  Map<String, dynamic> toJson() => {
    'role_id': roleId,
    'role_label': roleLabel,
    'reviewer_name': reviewerName,
    'signed_off': signedOff,
    'notes': notes,
  };
}

class EditorialQaOverview {
  const EditorialQaOverview({
    required this.bookTitle,
    required this.overallEditRate,
    required this.lexiconAutoApplied,
    required this.citationLinkRate,
    required this.fusionAutomationRate,
    required this.preflightScore,
    required this.manuscriptSha256,
    required this.hotspots,
    required this.roleSignoffs,
  });

  final String bookTitle;
  final double overallEditRate;
  final int lexiconAutoApplied;
  final double citationLinkRate;
  final double fusionAutomationRate;
  final double preflightScore;
  final String manuscriptSha256;
  final List<HotspotPageDiff> hotspots;
  final List<RoleSignoffItem> roleSignoffs;

  bool get allRolesSigned =>
      roleSignoffs.isNotEmpty && roleSignoffs.every((r) => r.signedOff);

  String get gateStatus =>
      allRolesSigned && preflightScore >= 80.0 ? 'APPROVED' : 'PENDING_SIGNOFF';

  static EditorialQaOverview sample() {
    return const EditorialQaOverview(
      bookTitle: '民国古典诗话校注本',
      overallEditRate: 0.034,
      lexiconAutoApplied: 184,
      citationLinkRate: 0.965,
      fusionAutomationRate: 0.912,
      preflightScore: 94.5,
      manuscriptSha256: '8f3e2c1a9b7d4e5f0a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d',
      hotspots: [
        HotspotPageDiff(
          pageNumber: 42,
          editRate: 0.142,
          changedLines: 11,
          summary: '双栏注释与形近字集中修订',
        ),
        HotspotPageDiff(
          pageNumber: 148,
          editRate: 0.118,
          changedLines: 9,
          summary: '透印区域人工精校复原',
        ),
      ],
      roleSignoffs: [
        RoleSignoffItem(
          roleId: 'scan_operator',
          roleLabel: '扫描质检员',
          reviewerName: '张敏',
          signedOff: true,
          notes: '420 页分诊与版心裁切已复核',
        ),
        RoleSignoffItem(
          roleId: 'copy_editor',
          roleLabel: '文字校对编辑',
          reviewerName: '陈静',
          signedOff: true,
          notes: '词典校对与学术引文交叉核验完成',
        ),
        RoleSignoffItem(
          roleId: 'typesetter',
          roleLabel: '版式排版师',
          reviewerName: '林峰',
          signedOff: true,
          notes: 'EPUB3 与 Print CSS 样式合规通过',
        ),
        RoleSignoffItem(
          roleId: 'publisher_qa',
          roleLabel: '出版总检签发',
          reviewerName: '王总监',
          signedOff: false,
          notes: '待最终确认发行包摘要后签发',
        ),
      ],
    );
  }
}

class ReleaseBundleArtifactItem {
  const ReleaseBundleArtifactItem({
    required this.format,
    required this.filename,
    required this.byteSize,
    required this.sha256Prefix,
    required this.targetStores,
  });

  final String format;
  final String filename;
  final int byteSize;
  final String sha256Prefix;
  final List<String> targetStores;

  static List<ReleaseBundleArtifactItem> sampleArtifacts() {
    return const [
      ReleaseBundleArtifactItem(
        format: 'EPUB 3',
        filename: 'poetics_annotated_v1.epub',
        byteSize: 4820190,
        sha256Prefix: 'a91f4c28e0b3',
        targetStores: ['Apple Books', 'Kobo', '微信读书'],
      ),
      ReleaseBundleArtifactItem(
        format: 'Print PDF',
        filename: 'poetics_annotated_a5_print.pdf',
        byteSize: 18420912,
        sha256Prefix: '7d2b9e41c50a',
        targetStores: ['按需印刷 (POD)', '馆藏归档'],
      ),
      ReleaseBundleArtifactItem(
        format: 'ONIX 3.0 XML',
        filename: 'poetics_annotated_onix3.xml',
        byteSize: 6420,
        sha256Prefix: '3c8e1f72b944',
        targetStores: ['书店分发元数据'],
      ),
    ];
  }
}

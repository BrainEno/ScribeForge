/// Models for the Commercial Scan Restoration Lab (spread split, Sauvola/Wolf,
/// spine dewarping, library stamp suppression, and book-era presets).
library;

enum BinarizationMode { none, sauvola, wolfJolion }

class RestorationProfile {
  const RestorationProfile({
    required this.profileId,
    required this.displayName,
    required this.displayNameZh,
    required this.description,
    required this.enableSpreadSplit,
    required this.spreadRtl,
    required this.enableDewarp,
    required this.enableBorderCrop,
    required this.enableYellowingNeutralize,
    required this.enableStampSuppression,
    required this.enableBleedThroughReduction,
    required this.enableDespeckle,
    required this.binarization,
    required this.sauvolaWindow,
    required this.sauvolaK,
    required this.recommendedThemeId,
  });

  final String profileId;
  final String displayName;
  final String displayNameZh;
  final String description;
  final bool enableSpreadSplit;
  final bool spreadRtl;
  final bool enableDewarp;
  final bool enableBorderCrop;
  final bool enableYellowingNeutralize;
  final bool enableStampSuppression;
  final bool enableBleedThroughReduction;
  final bool enableDespeckle;
  final BinarizationMode binarization;
  final int sauvolaWindow;
  final double sauvolaK;
  final String recommendedThemeId;

  RestorationProfile copyWith({
    bool? enableSpreadSplit,
    bool? spreadRtl,
    bool? enableDewarp,
    bool? enableBorderCrop,
    bool? enableYellowingNeutralize,
    bool? enableStampSuppression,
    bool? enableBleedThroughReduction,
    bool? enableDespeckle,
    BinarizationMode? binarization,
    int? sauvolaWindow,
    double? sauvolaK,
  }) {
    return RestorationProfile(
      profileId: profileId,
      displayName: displayName,
      displayNameZh: displayNameZh,
      description: description,
      enableSpreadSplit: enableSpreadSplit ?? this.enableSpreadSplit,
      spreadRtl: spreadRtl ?? this.spreadRtl,
      enableDewarp: enableDewarp ?? this.enableDewarp,
      enableBorderCrop: enableBorderCrop ?? this.enableBorderCrop,
      enableYellowingNeutralize:
          enableYellowingNeutralize ?? this.enableYellowingNeutralize,
      enableStampSuppression:
          enableStampSuppression ?? this.enableStampSuppression,
      enableBleedThroughReduction:
          enableBleedThroughReduction ?? this.enableBleedThroughReduction,
      enableDespeckle: enableDespeckle ?? this.enableDespeckle,
      binarization: binarization ?? this.binarization,
      sauvolaWindow: sauvolaWindow ?? this.sauvolaWindow,
      sauvolaK: sauvolaK ?? this.sauvolaK,
      recommendedThemeId: recommendedThemeId,
    );
  }

  static const List<RestorationProfile> builtInPresets = <RestorationProfile>[
    RestorationProfile(
      profileId: 'woodblock-classic-cjk',
      displayName: 'Classical CJK Woodblock',
      displayNameZh: '古籍木刻雕版 / 线装书',
      description: '针对竖排右起线装古籍：自动双页拆页、红色藏书印抑制、泛黄宣纸漂白与 Wolf-Jolion 局部二值化。',
      enableSpreadSplit: true,
      spreadRtl: true,
      enableDewarp: true,
      enableBorderCrop: true,
      enableYellowingNeutralize: true,
      enableStampSuppression: true,
      enableBleedThroughReduction: true,
      enableDespeckle: true,
      binarization: BinarizationMode.wolfJolion,
      sauvolaWindow: 31,
      sauvolaK: 0.22,
      recommendedThemeId: 'classic-cjk-vertical',
    ),
    RestorationProfile(
      profileId: 'republic-lead-type',
      displayName: 'Republic-Era Lead Type',
      displayNameZh: '民国铅印 / 早期平装旧书',
      description: '针对 1910–1950 年代铅印本：去霉斑噪点、背透抑制、书脊弯曲校正与 Sauvola 自适应增强。',
      enableSpreadSplit: true,
      spreadRtl: false,
      enableDewarp: true,
      enableBorderCrop: true,
      enableYellowingNeutralize: true,
      enableStampSuppression: true,
      enableBleedThroughReduction: true,
      enableDespeckle: true,
      binarization: BinarizationMode.sauvola,
      sauvolaWindow: 25,
      sauvolaK: 0.26,
      recommendedThemeId: 'modern-cjk-literary',
    ),
    RestorationProfile(
      profileId: 'yellowed-paperback-1970s',
      displayName: 'Aged Yellowed Paperback',
      displayNameZh: '泛黄平装旧书 (1960–1990s)',
      description: '消除纸张氧化泛黄、中缝阴影渐变与轻微透字，同时完整保留细字体笔画。',
      enableSpreadSplit: false,
      spreadRtl: false,
      enableDewarp: true,
      enableBorderCrop: true,
      enableYellowingNeutralize: true,
      enableStampSuppression: false,
      enableBleedThroughReduction: true,
      enableDespeckle: true,
      binarization: BinarizationMode.sauvola,
      sauvolaWindow: 21,
      sauvolaK: 0.28,
      recommendedThemeId: 'modern-cjk-literary',
    ),
    RestorationProfile(
      profileId: 'academic-two-column',
      displayName: 'Academic Multi-Column Scan',
      displayNameZh: '学术专著 / 双栏论文扫描件',
      description: '保护数学上下标与细微公式，仅裁切黑边并抑制图书馆印章，跳过激进二值化。',
      enableSpreadSplit: false,
      spreadRtl: false,
      enableDewarp: false,
      enableBorderCrop: true,
      enableYellowingNeutralize: false,
      enableStampSuppression: true,
      enableBleedThroughReduction: false,
      enableDespeckle: false,
      binarization: BinarizationMode.none,
      sauvolaWindow: 21,
      sauvolaK: 0.25,
      recommendedThemeId: 'academic-monograph',
    ),
    RestorationProfile(
      profileId: 'clean-modern-print',
      displayName: 'Clean Modern Print',
      displayNameZh: '现代清晰印刷版 (无损直通)',
      description: '适用于高分辨率清晰扫描件，避免不必要的锐化或二值化损伤。',
      enableSpreadSplit: false,
      spreadRtl: false,
      enableDewarp: false,
      enableBorderCrop: true,
      enableYellowingNeutralize: false,
      enableStampSuppression: false,
      enableBleedThroughReduction: false,
      enableDespeckle: false,
      binarization: BinarizationMode.none,
      sauvolaWindow: 21,
      sauvolaK: 0.25,
      recommendedThemeId: 'classic-western-serif',
    ),
  ];
}

class PageScanAuditItem {
  const PageScanAuditItem({
    required this.fileName,
    required this.qualityScore,
    required this.isTwoPageSpread,
    required this.spreadConfidence,
    required this.gutterX,
    required this.needsDewarp,
    required this.maxCurveShiftPx,
  });

  final String fileName;
  final double qualityScore;
  final bool isTwoPageSpread;
  final String spreadConfidence;
  final int? gutterX;
  final bool needsDewarp;
  final double maxCurveShiftPx;

  factory PageScanAuditItem.fromJson(Map<String, dynamic> json) {
    return PageScanAuditItem(
      fileName: (json['file'] ?? '').toString(),
      qualityScore: (json['quality_score'] as num?)?.toDouble() ?? 0.0,
      isTwoPageSpread: json['is_two_page_spread'] == true,
      spreadConfidence: (json['spread_confidence'] ?? 'none').toString(),
      gutterX: (json['gutter_x'] as num?)?.toInt(),
      needsDewarp: json['needs_dewarp'] == true,
      maxCurveShiftPx: (json['max_curve_shift_px'] as num?)?.toDouble() ?? 0.0,
    );
  }
}

class ScanAuditSummary {
  const ScanAuditSummary({
    required this.auditedCount,
    required this.meanQualityScore,
    required this.spreadCount,
    required this.dewarpRecommendedCount,
    required this.pages,
  });

  final int auditedCount;
  final double meanQualityScore;
  final int spreadCount;
  final int dewarpRecommendedCount;
  final List<PageScanAuditItem> pages;

  factory ScanAuditSummary.fromJson(Map<String, dynamic> json) {
    final rawPages = (json['pages'] as List<dynamic>? ?? const <dynamic>[]);
    return ScanAuditSummary(
      auditedCount: (json['audited_count'] as num?)?.toInt() ?? rawPages.length,
      meanQualityScore: (json['mean_quality_score'] as num?)?.toDouble() ?? 0.0,
      spreadCount: (json['spread_count'] as num?)?.toInt() ?? 0,
      dewarpRecommendedCount:
          (json['dewarp_recommended_count'] as num?)?.toInt() ?? 0,
      pages: rawPages
          .whereType<Map<String, dynamic>>()
          .map(PageScanAuditItem.fromJson)
          .toList(growable: false),
    );
  }
}

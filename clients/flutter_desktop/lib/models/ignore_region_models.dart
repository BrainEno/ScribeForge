import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../theme/scribe_theme.dart';

/// Semantic category for a visual ignore region, aligned with Python backend
/// `IgnoreRegionCategory` wire values.
enum IgnoreRegionCategory {
  header('header', '页眉', ScribePalette.info),
  footer('footer', '页脚', ScribePalette.forest),
  pageNumber('page_number', '页码', ScribePalette.amber),
  stamp('stamp', '藏书章', ScribePalette.sealVermilion),
  watermark('watermark', '水印', Color(0xFF6B4C9A)),
  gutterShadow('binding_shadow', '中缝阴影', Color(0xFF5D534A)),
  scanBorder('binding_shadow', '扫描黑边', Color(0xFF3E4A47)),
  marginNote('margin_note', '边注', Color(0xFF2B6F6B)),
  custom('custom', '自定义', ScribePalette.mutedInk);

  const IgnoreRegionCategory(this.wireValue, this.labelZh, this.accentColor);

  final String wireValue;
  final String labelZh;
  final Color accentColor;

  static IgnoreRegionCategory fromWire(String value) {
    for (final IgnoreRegionCategory item in IgnoreRegionCategory.values) {
      if (item.wireValue == value) {
        return item;
      }
    }
    return IgnoreRegionCategory.custom;
  }
}

/// Page parity / range selector matching Python `PageScopeKind`.
///
/// Uses 1-based human page numbering (`pageNumber = pageIndex + 1`):
/// - `odd`: pages 1, 3, 5, ...
/// - `even`: pages 2, 4, 6, ...
enum PageScopeKind {
  all('all', '全部页'),
  odd('odd', '奇数页'),
  even('even', '偶数页'),
  first('first', '首页'),
  last('last', '末页'),
  ranges('ranges', '指定页段');

  const PageScopeKind(this.wireValue, this.labelZh);

  final String wireValue;
  final String labelZh;

  static PageScopeKind fromWire(String value) {
    for (final PageScopeKind item in PageScopeKind.values) {
      if (item.wireValue == value) {
        return item;
      }
    }
    return PageScopeKind.all;
  }
}

/// Geometry matching strategy for OCR line filtering.
enum IgnoreMatchStrategy {
  coverage('line_coverage', '面积覆盖率'),
  centerInside('center_inside', '中心落点'),
  anyOverlap('any_touch', '任意重叠');

  const IgnoreMatchStrategy(this.wireValue, this.labelZh);

  final String wireValue;
  final String labelZh;

  static IgnoreMatchStrategy fromWire(String value) {
    for (final IgnoreMatchStrategy item in IgnoreMatchStrategy.values) {
      if (item.wireValue == value) {
        return item;
      }
    }
    return IgnoreMatchStrategy.coverage;
  }
}

/// Pre-OCR pixel masking fill mode.
enum IgnoreMaskFillMode {
  paperTone('paper_tone', '自适应纸色'),
  white('white', '纯白填充'),
  black('black', '纯黑填充'),
  blur('blur', '高斯模糊');

  const IgnoreMaskFillMode(this.wireValue, this.labelZh);

  final String wireValue;
  final String labelZh;

  static IgnoreMaskFillMode fromWire(String value) {
    for (final IgnoreMaskFillMode item in IgnoreMaskFillMode.values) {
      if (item.wireValue == value) {
        return item;
      }
    }
    return IgnoreMaskFillMode.paperTone;
  }
}

/// Normalized rectangle in `[0.0, 1.0]` page-space coordinates.
@immutable
class NormalizedIgnoreRect {
  const NormalizedIgnoreRect({
    required this.x0,
    required this.y0,
    required this.x1,
    required this.y1,
  }) : assert(x0 >= 0.0 && x0 <= 1.0),
       assert(y0 >= 0.0 && y0 <= 1.0),
       assert(x1 >= 0.0 && x1 <= 1.0),
       assert(y1 >= 0.0 && y1 <= 1.0),
       assert(x1 > x0),
       assert(y1 > y0);

  final double x0;
  final double y0;
  final double x1;
  final double y1;

  double get width => x1 - x0;
  double get height => y1 - y0;
  double get area => width * height;
  Offset get center => Offset((x0 + x1) / 2.0, (y0 + y1) / 2.0);

  /// Creates a valid normalized rect from two arbitrary drag endpoints,
  /// clamping to `[0.0, 1.0]` and returning `null` if smaller than [minSpan].
  static NormalizedIgnoreRect? fromDragPoints(
    Offset start,
    Offset end, {
    double minSpan = 0.015,
  }) {
    final double left = math.min(start.dx, end.dx).clamp(0.0, 1.0);
    final double top = math.min(start.dy, end.dy).clamp(0.0, 1.0);
    final double right = math.max(start.dx, end.dx).clamp(0.0, 1.0);
    final double bottom = math.max(start.dy, end.dy).clamp(0.0, 1.0);
    if ((right - left) < minSpan || (bottom - top) < minSpan) {
      return null;
    }
    return NormalizedIgnoreRect(x0: left, y0: top, x1: right, y1: bottom);
  }

  /// Parses `"x0,y0,x1,y1"` CLI format into a [NormalizedIgnoreRect].
  static NormalizedIgnoreRect? tryParseCliRect(String raw) {
    final List<String> parts = raw.split(',');
    if (parts.length != 4) {
      return null;
    }
    final double? x0 = double.tryParse(parts[0].trim());
    final double? y0 = double.tryParse(parts[1].trim());
    final double? x1 = double.tryParse(parts[2].trim());
    final double? y1 = double.tryParse(parts[3].trim());
    if (x0 == null || y0 == null || x1 == null || y1 == null) {
      return null;
    }
    if (x0 < 0.0 || y0 < 0.0 || x1 > 1.0 || y1 > 1.0 || x1 <= x0 || y1 <= y0) {
      return null;
    }
    return NormalizedIgnoreRect(x0: x0, y0: y0, x1: x1, y1: y1);
  }

  bool containsPoint(Offset normalizedPoint) {
    return normalizedPoint.dx >= x0 &&
        normalizedPoint.dx <= x1 &&
        normalizedPoint.dy >= y0 &&
        normalizedPoint.dy <= y1;
  }

  /// Returns the fraction of [other]'s area covered by this rectangle.
  double coverageOf(NormalizedIgnoreRect other) {
    final double otherArea = other.area;
    if (otherArea <= 0.0) {
      return 0.0;
    }
    final double ix0 = math.max(x0, other.x0);
    final double iy0 = math.max(y0, other.y0);
    final double ix1 = math.min(x1, other.x1);
    final double iy1 = math.min(y1, other.y1);
    if (ix1 <= ix0 || iy1 <= iy0) {
      return 0.0;
    }
    return ((ix1 - ix0) * (iy1 - iy0)) / otherArea;
  }

  NormalizedIgnoreRect translated(double dx, double dy) {
    final double w = width;
    final double h = height;
    final double nx0 = (x0 + dx).clamp(0.0, 1.0 - w);
    final double ny0 = (y0 + dy).clamp(0.0, 1.0 - h);
    return NormalizedIgnoreRect(
      x0: nx0,
      y0: ny0,
      x1: (nx0 + w).clamp(0.0, 1.0),
      y1: (ny0 + h).clamp(0.0, 1.0),
    );
  }

  String toCliRectString() {
    return '${x0.toStringAsFixed(4)},${y0.toStringAsFixed(4)},'
        '${x1.toStringAsFixed(4)},${y1.toStringAsFixed(4)}';
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    'x0': double.parse(x0.toStringAsFixed(6)),
    'y0': double.parse(y0.toStringAsFixed(6)),
    'x1': double.parse(x1.toStringAsFixed(6)),
    'y1': double.parse(y1.toStringAsFixed(6)),
  };

  factory NormalizedIgnoreRect.fromJson(Map<String, dynamic> json) {
    return NormalizedIgnoreRect(
      x0: (json['x0'] as num).toDouble(),
      y0: (json['y0'] as num).toDouble(),
      x1: (json['x1'] as num).toDouble(),
      y1: (json['y1'] as num).toDouble(),
    );
  }

  @override
  bool operator ==(Object other) {
    return identical(this, other) ||
        other is NormalizedIgnoreRect &&
            (x0 - other.x0).abs() < 1e-6 &&
            (y0 - other.y0).abs() < 1e-6 &&
            (x1 - other.x1).abs() < 1e-6 &&
            (y1 - other.y1).abs() < 1e-6;
  }

  @override
  int get hashCode => Object.hash(
    x0.toStringAsFixed(5),
    y0.toStringAsFixed(5),
    x1.toStringAsFixed(5),
    y1.toStringAsFixed(5),
  );
}

/// Inclusive 1-based page range.
@immutable
class IgnorePageRange {
  const IgnorePageRange({required this.startPage, required this.endPage})
    : assert(startPage >= 1),
      assert(endPage >= startPage);

  final int startPage;
  final int endPage;

  bool containsOneBasedPage(int pageNumber) =>
      pageNumber >= startPage && pageNumber <= endPage;

  String toSpec() =>
      startPage == endPage ? '$startPage' : '$startPage-$endPage';

  Map<String, dynamic> toJson() => <String, dynamic>{
    'start_page': startPage,
    'end_page': endPage,
  };

  factory IgnorePageRange.fromJson(Map<String, dynamic> json) {
    return IgnorePageRange(
      startPage: (json['start_page'] as num).toInt(),
      endPage: (json['end_page'] as num).toInt(),
    );
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is IgnorePageRange &&
          startPage == other.startPage &&
          endPage == other.endPage;

  @override
  int get hashCode => Object.hash(startPage, endPage);
}

/// Page scope specification matching Python `PageScope`.
@immutable
class IgnorePageScope {
  const IgnorePageScope({
    this.kind = PageScopeKind.all,
    this.ranges = const <IgnorePageRange>[],
  });

  final PageScopeKind kind;
  final List<IgnorePageRange> ranges;

  /// Evaluates whether this scope applies to zero-based [pageIndex].
  bool matchesPage(int pageIndex, {int? totalPages}) {
    if (pageIndex < 0) {
      return false;
    }
    final int pageNumber = pageIndex + 1;
    return switch (kind) {
      PageScopeKind.all => true,
      PageScopeKind.odd => pageNumber.isOdd,
      PageScopeKind.even => pageNumber.isEven,
      PageScopeKind.first => pageIndex == 0,
      PageScopeKind.last => totalPages != null && pageIndex == totalPages - 1,
      PageScopeKind.ranges => ranges.any(
        (IgnorePageRange r) => r.containsOneBasedPage(pageNumber),
      ),
    };
  }

  String toSpec() {
    if (kind == PageScopeKind.ranges) {
      return ranges.map((IgnorePageRange r) => r.toSpec()).join(',');
    }
    return kind.wireValue;
  }

  String get displayLabelZh {
    if (kind == PageScopeKind.ranges && ranges.isNotEmpty) {
      return '第 ${toSpec()} 页';
    }
    return kind.labelZh;
  }

  /// Parses CLI scope strings such as `"all"`, `"odd"`, `"even"`, `"1, 3-5"`.
  static IgnorePageScope fromSpec(String raw) {
    final String trimmed = raw.trim().toLowerCase();
    for (final PageScopeKind kind in PageScopeKind.values) {
      if (kind != PageScopeKind.ranges && kind.wireValue == trimmed) {
        return IgnorePageScope(kind: kind);
      }
    }
    final List<IgnorePageRange> parsed = <IgnorePageRange>[];
    for (final String token in trimmed.split(',')) {
      final String item = token.trim();
      if (item.isEmpty) {
        continue;
      }
      if (item.contains('-')) {
        final List<String> bounds = item.split('-');
        if (bounds.length != 2) {
          throw FormatException('Invalid page range: $item');
        }
        final int start = int.parse(bounds[0].trim());
        final int end = int.parse(bounds[1].trim());
        if (start < 1 || end < start) {
          throw FormatException('Invalid page range bounds: $item');
        }
        parsed.add(IgnorePageRange(startPage: start, endPage: end));
      } else {
        final int page = int.parse(item);
        if (page < 1) {
          throw FormatException('Page number must be >= 1: $item');
        }
        parsed.add(IgnorePageRange(startPage: page, endPage: page));
      }
    }
    if (parsed.isEmpty) {
      throw FormatException('Empty page scope: $raw');
    }
    return IgnorePageScope(kind: PageScopeKind.ranges, ranges: parsed);
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    'kind': kind.wireValue,
    'ranges': ranges.map((IgnorePageRange r) => r.toJson()).toList(),
  };

  factory IgnorePageScope.fromJson(Map<String, dynamic> json) {
    final PageScopeKind kind = PageScopeKind.fromWire(
      (json['kind'] ?? 'all') as String,
    );
    final List<dynamic> rawRanges =
        (json['ranges'] as List<dynamic>?) ?? const <dynamic>[];
    return IgnorePageScope(
      kind: kind,
      ranges: rawRanges
          .map(
            (dynamic e) => IgnorePageRange.fromJson(e as Map<String, dynamic>),
          )
          .toList(),
    );
  }
}

/// Complete visual ignore region model mirroring Python `IgnoreRegion`.
@immutable
class VisualIgnoreRegion {
  const VisualIgnoreRegion({
    required this.regionId,
    required this.name,
    required this.category,
    required this.rect,
    this.scope = const IgnorePageScope(),
    this.enabled = true,
    this.strategy = IgnoreMatchStrategy.coverage,
    this.minCoverage = 0.50,
    this.marginTolerance = 0.005,
    this.fillMode = IgnoreMaskFillMode.paperTone,
    this.source = 'manual',
    this.notes = '',
  });

  final String regionId;
  final String name;
  final IgnoreRegionCategory category;
  final NormalizedIgnoreRect rect;
  final IgnorePageScope scope;
  final bool enabled;
  final IgnoreMatchStrategy strategy;
  final double minCoverage;
  final double marginTolerance;
  final IgnoreMaskFillMode fillMode;
  final String source;
  final String notes;

  VisualIgnoreRegion copyWith({
    String? regionId,
    String? name,
    IgnoreRegionCategory? category,
    NormalizedIgnoreRect? rect,
    IgnorePageScope? scope,
    bool? enabled,
    IgnoreMatchStrategy? strategy,
    double? minCoverage,
    double? marginTolerance,
    IgnoreMaskFillMode? fillMode,
    String? source,
    String? notes,
  }) {
    return VisualIgnoreRegion(
      regionId: regionId ?? this.regionId,
      name: name ?? this.name,
      category: category ?? this.category,
      rect: rect ?? this.rect,
      scope: scope ?? this.scope,
      enabled: enabled ?? this.enabled,
      strategy: strategy ?? this.strategy,
      minCoverage: minCoverage ?? this.minCoverage,
      marginTolerance: marginTolerance ?? this.marginTolerance,
      fillMode: fillMode ?? this.fillMode,
      source: source ?? this.source,
      notes: notes ?? this.notes,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    'region_id': regionId,
    'name': name,
    'category': category.wireValue,
    'rect': rect.toJson(),
    'scope': scope.toJson(),
    'enabled': enabled,
    'match_strategy': strategy.wireValue,
    'min_coverage': minCoverage,
    'margin_tolerance': marginTolerance,
    'fill_mode': fillMode.wireValue,
    'source': source,
    'notes': notes,
  };

  factory VisualIgnoreRegion.fromJson(Map<String, dynamic> json) {
    return VisualIgnoreRegion(
      regionId: json['region_id'] as String,
      name: json['name'] as String,
      category: IgnoreRegionCategory.fromWire(
        (json['category'] ?? 'custom') as String,
      ),
      rect: NormalizedIgnoreRect.fromJson(json['rect'] as Map<String, dynamic>),
      scope: IgnorePageScope.fromJson(
        (json['scope'] as Map<String, dynamic>?) ?? const <String, dynamic>{},
      ),
      enabled: (json['enabled'] as bool?) ?? true,
      strategy: IgnoreMatchStrategy.fromWire(
        (json['match_strategy'] ?? json['strategy'] ?? 'line_coverage')
            as String,
      ),
      minCoverage: ((json['min_coverage'] as num?) ?? 0.50).toDouble(),
      marginTolerance: ((json['margin_tolerance'] as num?) ?? 0.005).toDouble(),
      fillMode: IgnoreMaskFillMode.fromWire(
        (json['fill_mode'] ?? 'paper_tone') as String,
      ),
      source: (json['source'] as String?) ?? 'manual',
      notes: (json['notes'] as String?) ?? '',
    );
  }
}

/// Built-in scan preset matching the Python backend preset catalog.
@immutable
class IgnoreRegionPreset {
  const IgnoreRegionPreset({
    required this.presetId,
    required this.nameZh,
    required this.nameEn,
    required this.descriptionZh,
    required this.regions,
  });

  final String presetId;
  final String nameZh;
  final String nameEn;
  final String descriptionZh;
  final List<VisualIgnoreRegion> regions;

  static const List<IgnoreRegionPreset> builtInPresets = <IgnoreRegionPreset>[
    IgnoreRegionPreset(
      presetId: 'cjk_running_headers',
      nameZh: '中文文学标准页眉页脚',
      nameEn: 'CJK Literature Standard Header & Footer',
      descriptionZh: '屏蔽顶部 8.5% 书名/章节页眉与底部 7.5% 页码区，适用于绝大多数实体文学平装书。',
      regions: <VisualIgnoreRegion>[
        VisualIgnoreRegion(
          regionId: 'preset_cjk_header',
          name: '顶部页眉',
          category: IgnoreRegionCategory.header,
          rect: NormalizedIgnoreRect(x0: 0.0, y0: 0.0, x1: 1.0, y1: 0.085),
          source: 'preset:cjk_literature_standard',
        ),
        VisualIgnoreRegion(
          regionId: 'preset_cjk_footer',
          name: '底部页码',
          category: IgnoreRegionCategory.pageNumber,
          rect: NormalizedIgnoreRect(x0: 0.0, y0: 0.925, x1: 1.0, y1: 1.0),
          source: 'preset:cjk_literature_standard',
        ),
      ],
    ),
    IgnoreRegionPreset(
      presetId: 'odd_even_asymmetric_headers',
      nameZh: '奇偶页非对称页眉',
      nameEn: 'Asymmetric Odd/Even Running Headers',
      descriptionZh: '奇数页（右页）屏蔽右上角章节页眉，偶数页（左页）屏蔽左上角书名页眉。',
      regions: <VisualIgnoreRegion>[
        VisualIgnoreRegion(
          regionId: 'preset_odd_header',
          name: '奇数页右上页眉',
          category: IgnoreRegionCategory.header,
          rect: NormalizedIgnoreRect(x0: 0.45, y0: 0.0, x1: 1.0, y1: 0.09),
          scope: IgnorePageScope(kind: PageScopeKind.odd),
          source: 'preset:asymmetric_odd_even_headers',
        ),
        VisualIgnoreRegion(
          regionId: 'preset_even_header',
          name: '偶数页左上页眉',
          category: IgnoreRegionCategory.header,
          rect: NormalizedIgnoreRect(x0: 0.0, y0: 0.0, x1: 0.55, y1: 0.09),
          scope: IgnorePageScope(kind: PageScopeKind.even),
          source: 'preset:asymmetric_odd_even_headers',
        ),
      ],
    ),
    IgnoreRegionPreset(
      presetId: 'dual_page_gutter_shadow',
      nameZh: '双页中缝阴影',
      nameEn: 'Dual-Page Binding Gutter Shadow',
      descriptionZh: '屏蔽奇数页左侧装订阴影与偶数页右侧装订阴影，减少 OCR 中缝乱码。',
      regions: <VisualIgnoreRegion>[
        VisualIgnoreRegion(
          regionId: 'preset_odd_gutter',
          name: '奇数页左中缝',
          category: IgnoreRegionCategory.gutterShadow,
          rect: NormalizedIgnoreRect(x0: 0.0, y0: 0.0, x1: 0.05, y1: 1.0),
          scope: IgnorePageScope(kind: PageScopeKind.odd),
          source: 'preset:dual_page_gutter_shadow',
        ),
        VisualIgnoreRegion(
          regionId: 'preset_even_gutter',
          name: '偶数页右中缝',
          category: IgnoreRegionCategory.gutterShadow,
          rect: NormalizedIgnoreRect(x0: 0.95, y0: 0.0, x1: 1.0, y1: 1.0),
          scope: IgnorePageScope(kind: PageScopeKind.even),
          source: 'preset:dual_page_gutter_shadow',
        ),
      ],
    ),
    IgnoreRegionPreset(
      presetId: 'library_corner_stamps',
      nameZh: '图书馆藏书章',
      nameEn: 'Library Stamp Corners',
      descriptionZh: '屏蔽首页右下角常见图书馆红章与借阅条码区。',
      regions: <VisualIgnoreRegion>[
        VisualIgnoreRegion(
          regionId: 'preset_library_stamp',
          name: '首页右下藏书章',
          category: IgnoreRegionCategory.stamp,
          rect: NormalizedIgnoreRect(x0: 0.72, y0: 0.78, x1: 0.98, y1: 0.97),
          scope: IgnorePageScope(kind: PageScopeKind.first),
          source: 'preset:library_stamp_corners',
        ),
      ],
    ),
    IgnoreRegionPreset(
      presetId: 'scan_outer_borders',
      nameZh: '扫描黑边裁切',
      nameEn: 'Scan Dark Border Trim',
      descriptionZh: '用自适应纸色覆盖页面四周 2.5% 的扫描仪黑边。',
      regions: <VisualIgnoreRegion>[
        VisualIgnoreRegion(
          regionId: 'preset_border_top',
          name: '顶部黑边',
          category: IgnoreRegionCategory.scanBorder,
          rect: NormalizedIgnoreRect(x0: 0.0, y0: 0.0, x1: 1.0, y1: 0.025),
          source: 'preset:scan_dark_border_trim',
        ),
        VisualIgnoreRegion(
          regionId: 'preset_border_bottom',
          name: '底部黑边',
          category: IgnoreRegionCategory.scanBorder,
          rect: NormalizedIgnoreRect(x0: 0.0, y0: 0.975, x1: 1.0, y1: 1.0),
          source: 'preset:scan_dark_border_trim',
        ),
        VisualIgnoreRegion(
          regionId: 'preset_border_left',
          name: '左侧黑边',
          category: IgnoreRegionCategory.scanBorder,
          rect: NormalizedIgnoreRect(x0: 0.0, y0: 0.0, x1: 0.025, y1: 1.0),
          source: 'preset:scan_dark_border_trim',
        ),
        VisualIgnoreRegion(
          regionId: 'preset_border_right',
          name: '右侧黑边',
          category: IgnoreRegionCategory.scanBorder,
          rect: NormalizedIgnoreRect(x0: 0.975, y0: 0.0, x1: 1.0, y1: 1.0),
          source: 'preset:scan_dark_border_trim',
        ),
      ],
    ),
    IgnoreRegionPreset(
      presetId: 'bottom_page_numbers',
      nameZh: '仅页脚页码',
      nameEn: 'Footer Page Number Only',
      descriptionZh: '仅屏蔽页面底部居中页码区（不影响无页眉书稿的正文顶部）。',
      regions: <VisualIgnoreRegion>[
        VisualIgnoreRegion(
          regionId: 'preset_footer_center_num',
          name: '底部居中页码',
          category: IgnoreRegionCategory.pageNumber,
          rect: NormalizedIgnoreRect(x0: 0.35, y0: 0.92, x1: 0.65, y1: 1.0),
          source: 'preset:footer_page_number_only',
        ),
      ],
    ),
  ];
}

/// Dry-run impact summary returned by `scribeforge ignore-regions preview --json`.
@immutable
class IgnoreImpactPreviewSummary {
  const IgnoreImpactPreviewSummary({
    required this.totalPages,
    required this.totalLinesBefore,
    required this.totalLinesAfter,
    required this.totalExcludedLines,
    required this.warningCount,
    required this.highSeverityWarningCount,
  });

  final int totalPages;
  final int totalLinesBefore;
  final int totalLinesAfter;
  final int totalExcludedLines;
  final int warningCount;
  final int highSeverityWarningCount;

  factory IgnoreImpactPreviewSummary.fromJson(Map<String, dynamic> json) {
    final List<dynamic> warnings =
        (json['warnings'] as List<dynamic>?) ?? const <dynamic>[];
    final int highCount = warnings.where((dynamic item) {
      return item is Map<String, dynamic> && item['severity'] == 'high';
    }).length;
    return IgnoreImpactPreviewSummary(
      totalPages: ((json['total_pages'] as num?) ?? 0).toInt(),
      totalLinesBefore:
          ((json['total_original_lines'] ?? json['total_lines_before'] ?? 0)
                  as num)
              .toInt(),
      totalLinesAfter:
          ((json['total_kept_lines'] ?? json['total_lines_after'] ?? 0) as num)
              .toInt(),
      totalExcludedLines: ((json['total_excluded_lines'] as num?) ?? 0).toInt(),
      warningCount: warnings.length,
      highSeverityWarningCount: highCount,
    );
  }
}

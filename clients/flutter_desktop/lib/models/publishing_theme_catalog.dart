/// Commercial EPUB 3 / HTML5 Publishing Theme catalog model for Desktop Studio.
library;

class PublishingThemeItem {
  const PublishingThemeItem({
    required this.themeId,
    required this.displayName,
    required this.displayNameZh,
    required this.category,
    required this.description,
    required this.writingMode,
    required this.recommendedFor,
  });

  final String themeId;
  final String displayName;
  final String displayNameZh;
  final String category;
  final String description;
  final String writingMode;
  final List<String> recommendedFor;

  factory PublishingThemeItem.fromJson(Map<String, dynamic> json) {
    return PublishingThemeItem(
      themeId: (json['theme_id'] ?? '').toString(),
      displayName: (json['display_name'] ?? '').toString(),
      displayNameZh: (json['display_name_zh'] ?? '').toString(),
      category: (json['category'] ?? '').toString(),
      description: (json['description'] ?? '').toString(),
      writingMode: (json['writing_mode'] ?? 'horizontal-tb').toString(),
      recommendedFor: (json['recommended_for'] as List<dynamic>? ?? const [])
          .map((e) => e.toString())
          .toList(growable: false),
    );
  }

  static const List<PublishingThemeItem> builtInThemes = <PublishingThemeItem>[
    PublishingThemeItem(
      themeId: 'classic-cjk-vertical',
      displayName: 'Classic CJK Vertical',
      displayNameZh: '古籍竖排典藏版',
      category: 'cjk_classic',
      description: '传统右起竖排宋体，朱砂色章节眉批强调，保留古籍韵律与竖排脚注。',
      writingMode: 'vertical-rl',
      recommendedFor: <String>['古籍影印', '线装书', '民国竖排'],
    ),
    PublishingThemeItem(
      themeId: 'modern-cjk-literary',
      displayName: 'Modern CJK Literary',
      displayNameZh: '现代文学精装版',
      category: 'literary',
      description: '1.85 倍舒适行距、2em 首行缩进、暖色纸底与诗歌/题词精排版式。',
      writingMode: 'horizontal-tb',
      recommendedFor: <String>['小说', '散文集', '诗集'],
    ),
    PublishingThemeItem(
      themeId: 'academic-monograph',
      displayName: 'Academic Monograph',
      displayNameZh: '学术专著标准版',
      category: 'academic',
      description: '等宽数字表格、清晰层级标题与 EPUB 3 双向交互脚注。',
      writingMode: 'horizontal-tb',
      recommendedFor: <String>['学术专著', '论文集', '双语评注本'],
    ),
    PublishingThemeItem(
      themeId: 'classic-western-serif',
      displayName: 'Classic Western Serif',
      displayNameZh: '经典西文衬线版',
      category: 'western_classic',
      description: 'Garamond / Georgia 经典衬线，支持章节首字下沉与戏剧对白排版。',
      writingMode: 'horizontal-tb',
      recommendedFor: <String>['English Fiction', 'Biography', 'Essays'],
    ),
    PublishingThemeItem(
      themeId: 'eink-minimal',
      displayName: 'E-Ink Minimal High-Contrast',
      displayNameZh: '墨水屏极简高对比版',
      category: 'eink',
      description: '纯白无底纹与纯黑高对比墨色，专为 Kindle / Kobo / Boox 墨水屏优化。',
      writingMode: 'horizontal-tb',
      recommendedFor: <String>['Kindle', 'Kobo', 'Boox 墨水屏'],
    ),
  ];
}

import 'package:flutter/foundation.dart';

/// All four verified e-book / document export formats supported by ScribeForge.
enum ExportFormatId { epub, docx, mobi, fb2 }

/// Capability descriptor for one export format in the Export Studio matrix.
@immutable
class ExportFormatSpec {
  const ExportFormatSpec({
    required this.id,
    required this.cliFlag,
    required this.extension,
    required this.displayName,
    required this.tagline,
    required this.bestFor,
    required this.supportsPoetry,
    required this.supportsFootnotes,
    required this.supportsSmallCapsAndItalics,
    required this.supportsEmbeddedImages,
    required this.supportsChapterReflow,
    required this.supportsNavigableToc,
    required this.supportsClickableFootnotes,
  });

  final ExportFormatId id;
  final String cliFlag;
  final String extension;
  final String displayName;
  final String tagline;
  final String bestFor;
  final bool supportsPoetry;
  final bool supportsFootnotes;
  final bool supportsSmallCapsAndItalics;
  final bool supportsEmbeddedImages;

  /// True when `--layout chapter` merges cross-page paragraphs in this format.
  final bool supportsChapterReflow;

  /// True when the exporter emits a navigable table of contents / heading outline.
  final bool supportsNavigableToc;

  /// True when footnotes are emitted as clickable jump/back links rather than plain text.
  final bool supportsClickableFootnotes;

  String defaultFilename(String baseStem) => '$baseStem.$extension';
}

/// Canonical catalog of the four ScribeForge verified export formats.
const List<ExportFormatSpec> kExportFormatCatalog = <ExportFormatSpec>[
  ExportFormatSpec(
    id: ExportFormatId.epub,
    cliFlag: 'epub',
    extension: 'epub',
    displayName: 'EPUB 3',
    tagline: '现代电子书标准 · 完整保留诗歌、脚注与斜体排版',
    bestFor: 'Apple Books / KOReader / 微信读书 / Calibre',
    supportsPoetry: true,
    supportsFootnotes: true,
    supportsSmallCapsAndItalics: true,
    supportsEmbeddedImages: true,
    supportsChapterReflow: true,
    supportsNavigableToc: true,
    supportsClickableFootnotes: true,
  ),
  ExportFormatSpec(
    id: ExportFormatId.docx,
    cliFlag: 'docx',
    extension: 'docx',
    displayName: 'Word (DOCX)',
    tagline: '可编辑文稿 · 适合出版社二校与学术批注',
    bestFor: 'Microsoft Word / WPS / LibreOffice',
    supportsPoetry: true,
    supportsFootnotes: true,
    supportsSmallCapsAndItalics: true,
    supportsEmbeddedImages: true,
    supportsChapterReflow: true,
    supportsNavigableToc: true,
    // docx.py renders footnotes as subscript paragraphs without hyperlink backrefs.
    supportsClickableFootnotes: false,
  ),
  ExportFormatSpec(
    id: ExportFormatId.mobi,
    cliFlag: 'mobi',
    extension: 'mobi',
    displayName: 'MOBI 6 (Kindle)',
    tagline: '纯 Python PalmDOC/MOBI6 封装 · 无需外部 kindlegen',
    bestFor: 'Kindle 墨水屏设备 / 旧版电子书阅读器',
    supportsPoetry: true,
    supportsFootnotes: true,
    supportsSmallCapsAndItalics: true,
    supportsEmbeddedImages: false,
    supportsChapterReflow: true,
    supportsNavigableToc: true,
    supportsClickableFootnotes: true,
  ),
  ExportFormatSpec(
    id: ExportFormatId.fb2,
    cliFlag: 'fb2',
    extension: 'fb2',
    displayName: 'FictionBook 2.0 (FB2)',
    tagline: '结构化 XML 语义书稿 · 含 epigraph / poem / cite 标签',
    bestFor: 'FBReader / PocketBook / 开源数字图书馆归档',
    supportsPoetry: true,
    supportsFootnotes: true,
    supportsSmallCapsAndItalics: true,
    supportsEmbeddedImages: true,
    supportsChapterReflow: true,
    // fb2.py emits section titles/subtitles without a standalone navigable TOC page.
    supportsNavigableToc: false,
    supportsClickableFootnotes: true,
  ),
];

ExportFormatSpec exportFormatSpecOf(ExportFormatId id) {
  return kExportFormatCatalog.firstWhere((spec) => spec.id == id);
}

/// Three-state readiness distinguishing misconfiguration, configured-pending-export,
/// and verified-after-export.
enum LiteraryHealthStatus { notReady, configuredPendingVerification, verified }

@immutable
class LiteraryHealthCheck {
  const LiteraryHealthCheck({
    required this.id,
    required this.title,
    required this.status,
    required this.detail,
  });

  final String id;
  final String title;
  final LiteraryHealthStatus status;
  final String detail;

  bool get isConfigured => status != LiteraryHealthStatus.notReady;
  bool get isVerified => status == LiteraryHealthStatus.verified;
}

@immutable
class LiteraryReadingHealthReport {
  const LiteraryReadingHealthReport({
    required this.reflow,
    required this.furniture,
    required this.toc,
    required this.verseAndFootnotes,
    required this.poetrySupported,
    required this.clickableFootnotesSupported,
  });

  final LiteraryHealthCheck reflow;
  final LiteraryHealthCheck furniture;
  final LiteraryHealthCheck toc;
  final LiteraryHealthCheck verseAndFootnotes;
  final bool poetrySupported;
  final bool clickableFootnotesSupported;

  List<LiteraryHealthCheck> get checks => <LiteraryHealthCheck>[
    reflow,
    furniture,
    toc,
    verseAndFootnotes,
  ];

  int get configuredCount => checks.where((c) => c.isConfigured).length;
  int get verifiedCount => checks.where((c) => c.isVerified).length;
  bool get allConfigured => configuredCount == checks.length;
  bool get allVerified => verifiedCount == checks.length;
  bool get needsAutofix => !allConfigured;
}

/// Evaluates pre-export literary reading readiness from actual export settings,
/// per-format backend capabilities, and formats verified under the current config.
LiteraryReadingHealthReport evaluateLiteraryReadingHealth({
  required Set<ExportFormatId> selectedFormats,
  required bool literatureReflow,
  required bool includePageFurniture,
  Set<ExportFormatId> verifiedFormatsForCurrentConfig =
      const <ExportFormatId>{},
}) {
  final hasSelection = selectedFormats.isNotEmpty;
  final verifiedSelected = verifiedFormatsForCurrentConfig.intersection(
    selectedFormats,
  );

  // 1. Cross-page continuous reflow (--layout chapter)
  final reflowFormats = selectedFormats
      .where((f) => exportFormatSpecOf(f).supportsChapterReflow)
      .toSet();
  final reflowConfigured = literatureReflow && reflowFormats.isNotEmpty;
  final reflowVerified =
      reflowConfigured && verifiedSelected.any(reflowFormats.contains);
  final reflowCheck = LiteraryHealthCheck(
    id: 'reflow',
    title: '跨页连贯重排',
    status: !reflowConfigured
        ? LiteraryHealthStatus.notReady
        : (reflowVerified
              ? LiteraryHealthStatus.verified
              : LiteraryHealthStatus.configuredPendingVerification),
    detail: !hasSelection
        ? '跨页连贯重排：未选择导出格式'
        : (!literatureReflow
              ? '跨页连贯重排：未开启（按原书逐页断行）'
              : (reflowVerified ? '跨页连贯重排：已导出验证' : '跨页连贯重排：已配置（待导出验证）')),
  );

  // 2. Page header/footer/number stripping (no --include-page-furniture)
  final furnitureConfigured = hasSelection && !includePageFurniture;
  final furnitureVerified = furnitureConfigured && verifiedSelected.isNotEmpty;
  final furnitureCheck = LiteraryHealthCheck(
    id: 'furniture',
    title: '页眉页脚剔除',
    status: !furnitureConfigured
        ? LiteraryHealthStatus.notReady
        : (furnitureVerified
              ? LiteraryHealthStatus.verified
              : LiteraryHealthStatus.configuredPendingVerification),
    detail: !hasSelection
        ? '页眉页脚剔除：未选择导出格式'
        : (includePageFurniture
              ? '页眉页脚剔除：未启用（将保留页眉/页脚/页码）'
              : (furnitureVerified ? '页眉页脚剔除：已导出验证' : '页眉页脚剔除：已配置剔除（待导出验证）')),
  );

  // 3. Navigable TOC capability per selected format
  final tocFormats = selectedFormats
      .where((f) => exportFormatSpecOf(f).supportsNavigableToc)
      .toSet();
  final nonTocFormats = selectedFormats
      .where((f) => !exportFormatSpecOf(f).supportsNavigableToc)
      .toList();
  final tocConfigured = tocFormats.isNotEmpty;
  final tocVerified =
      tocConfigured && verifiedSelected.any(tocFormats.contains);
  final tocCheck = LiteraryHealthCheck(
    id: 'toc',
    title: '可跳转目录',
    status: !tocConfigured
        ? LiteraryHealthStatus.notReady
        : (tocVerified
              ? LiteraryHealthStatus.verified
              : LiteraryHealthStatus.configuredPendingVerification),
    detail: !hasSelection
        ? '可跳转目录：未选择导出格式'
        : (!tocConfigured
              ? '可跳转目录：所选格式不支持独立目录（建议增加 EPUB）'
              : (tocVerified
                    ? '可跳转目录：已导出验证'
                    : (nonTocFormats.isEmpty
                          ? '可跳转目录：已选支持格式（待导出验证）'
                          : '可跳转目录：部分格式支持（待导出验证）'))),
  );

  // 4. Poetry & clickable footnotes — checked independently from reflow toggle.
  final poetryFormats = selectedFormats
      .where((f) => exportFormatSpecOf(f).supportsPoetry)
      .toSet();
  final clickableFootnoteFormats = selectedFormats
      .where((f) => exportFormatSpecOf(f).supportsClickableFootnotes)
      .toSet();
  final poetrySupported = poetryFormats.isNotEmpty;
  final clickableFootnotesSupported = clickableFootnoteFormats.isNotEmpty;
  final bothFormats = poetryFormats.intersection(clickableFootnoteFormats);
  final verseFootnoteConfigured =
      poetrySupported && clickableFootnotesSupported && bothFormats.isNotEmpty;
  final verseFootnoteVerified =
      verseFootnoteConfigured && verifiedSelected.any(bothFormats.contains);

  final String verseFootnoteDetail;
  if (!hasSelection) {
    verseFootnoteDetail = '诗歌与脚注：未选择导出格式';
  } else if (!poetrySupported) {
    verseFootnoteDetail = '诗歌与脚注：所选格式不支持诗歌排版';
  } else if (!clickableFootnotesSupported) {
    verseFootnoteDetail = '诗歌与脚注：诗歌已支持，但所选格式不含可点击脚注回链（建议增加 EPUB）';
  } else if (verseFootnoteVerified) {
    verseFootnoteDetail = '诗歌与脚注：已导出验证';
  } else {
    verseFootnoteDetail = '诗歌与脚注：格式支持诗歌与可点击脚注（待导出验证）';
  }

  final verseAndFootnotesCheck = LiteraryHealthCheck(
    id: 'verse_and_footnotes',
    title: '诗歌与脚注',
    status: !verseFootnoteConfigured
        ? LiteraryHealthStatus.notReady
        : (verseFootnoteVerified
              ? LiteraryHealthStatus.verified
              : LiteraryHealthStatus.configuredPendingVerification),
    detail: verseFootnoteDetail,
  );

  return LiteraryReadingHealthReport(
    reflow: reflowCheck,
    furniture: furnitureCheck,
    toc: tocCheck,
    verseAndFootnotes: verseAndFootnotesCheck,
    poetrySupported: poetrySupported,
    clickableFootnotesSupported: clickableFootnotesSupported,
  );
}

/// Lifecycle state for a single format inside a multi-format batch export run.
enum ExportTaskStatus { idle, running, succeeded, failed }

@immutable
class ExportTaskRecord {
  const ExportTaskRecord({
    required this.format,
    required this.outputPath,
    this.status = ExportTaskStatus.idle,
    this.message = '',
  });

  final ExportFormatId format;
  final String outputPath;
  final ExportTaskStatus status;
  final String message;

  ExportTaskRecord copyWith({
    String? outputPath,
    ExportTaskStatus? status,
    String? message,
  }) {
    return ExportTaskRecord(
      format: format,
      outputPath: outputPath ?? this.outputPath,
      status: status ?? this.status,
      message: message ?? this.message,
    );
  }
}

/// Curated vector Ex-Libris bookplate styles embedded in personal EPUB editions (#318).
enum ExLibrisStyleId { classicSeal, minimalPress, editorialCrest }

extension ExLibrisStyleIdMeta on ExLibrisStyleId {
  String get cliValue {
    switch (this) {
      case ExLibrisStyleId.classicSeal:
        return 'classic_seal';
      case ExLibrisStyleId.minimalPress:
        return 'minimal_press';
      case ExLibrisStyleId.editorialCrest:
        return 'editorial_crest';
    }
  }

  String get label {
    switch (this) {
      case ExLibrisStyleId.classicSeal:
        return '篆印藏书票';
      case ExLibrisStyleId.minimalPress:
        return '现代铅字牌记';
      case ExLibrisStyleId.editorialCrest:
        return '古典藏书徽记';
    }
  }
}

/// Configuration for a multi-format verified export batch.
@immutable
class ExportBatchRequest {
  const ExportBatchRequest({
    required this.storePath,
    required this.outputDirectory,
    required this.baseFilename,
    required this.selectedFormats,
    this.includePageFurniture = false,
    this.normalization = 'preserve',
    this.literatureReflow = true,
    this.includeColophon = false,
    this.exLibrisOwner = '',
    this.exLibrisMotto = '',
    this.exLibrisStyle = ExLibrisStyleId.classicSeal,
  });

  final String storePath;
  final String outputDirectory;
  final String baseFilename;
  final Set<ExportFormatId> selectedFormats;
  final bool includePageFurniture;
  final String normalization;
  final bool literatureReflow;
  final bool includeColophon;
  final String exLibrisOwner;
  final String exLibrisMotto;
  final ExLibrisStyleId exLibrisStyle;

  /// Build exact CLI arguments for exporting one [format].
  List<String> buildCliArgsFor(
    ExportFormatId format, {
    required String separator,
  }) {
    final spec = exportFormatSpecOf(format);
    final stem = baseFilename.trim().isEmpty
        ? 'scribeforge-book'
        : baseFilename.trim();
    final dir = outputDirectory.endsWith(separator)
        ? outputDirectory.substring(0, outputDirectory.length - 1)
        : outputDirectory;
    final outPath = '$dir$separator${spec.defaultFilename(stem)}';
    final owner = exLibrisOwner.trim();
    final motto = exLibrisMotto.trim();
    final emitColophon =
        format == ExportFormatId.epub && (includeColophon || owner.isNotEmpty);
    return <String>[
      'export',
      '--store',
      storePath,
      '--out',
      outPath,
      '--normalization',
      normalization,
      '--layout',
      literatureReflow ? 'chapter' : 'page',
      if (includePageFurniture) '--include-page-furniture',
      if (emitColophon) '--colophon',
      if (emitColophon && owner.isNotEmpty) ...<String>[
        '--ex-libris-owner',
        owner,
      ],
      if (emitColophon && motto.isNotEmpty) ...<String>[
        '--ex-libris-motto',
        motto,
      ],
      if (emitColophon) ...<String>[
        '--ex-libris-style',
        exLibrisStyle.cliValue,
      ],
    ];
  }
}

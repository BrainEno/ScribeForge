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
  ),
];

ExportFormatSpec exportFormatSpecOf(ExportFormatId id) {
  return kExportFormatCatalog.firstWhere((spec) => spec.id == id);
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
  });

  final String storePath;
  final String outputDirectory;
  final String baseFilename;
  final Set<ExportFormatId> selectedFormats;
  final bool includePageFurniture;
  final String normalization;
  final bool literatureReflow;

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
    ];
  }
}

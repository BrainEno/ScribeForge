/// Unified commercial workspace models: OCR Benchmark Scorecard, Incremental
/// Pipeline Stage Manifest, Glossary/Spelling Drift, and Multi-Format Export Plan.
library;

class BenchmarkScorecardModel {
  const BenchmarkScorecardModel({
    required this.bookId,
    required this.pageCount,
    required this.meanCer,
    required this.meanWer,
    required this.meanPunctuationF1,
    required this.meanReadingOrderAccuracy,
    required this.footnoteLinkF1,
    required this.tableCellF1,
    required this.compositeScore,
  });

  final String bookId;
  final int pageCount;
  final double meanCer;
  final double meanWer;
  final double meanPunctuationF1;
  final double meanReadingOrderAccuracy;
  final double footnoteLinkF1;
  final double tableCellF1;
  final double compositeScore;

  factory BenchmarkScorecardModel.fromJson(Map<String, dynamic> json) {
    return BenchmarkScorecardModel(
      bookId: (json['book_id'] ?? '').toString(),
      pageCount: (json['page_count'] as num?)?.toInt() ?? 0,
      meanCer: (json['mean_cer'] as num?)?.toDouble() ?? 0.0,
      meanWer: (json['mean_wer'] as num?)?.toDouble() ?? 0.0,
      meanPunctuationF1:
          (json['mean_punctuation_f1'] as num?)?.toDouble() ?? 1.0,
      meanReadingOrderAccuracy:
          (json['mean_reading_order_accuracy'] as num?)?.toDouble() ?? 1.0,
      footnoteLinkF1: (json['footnote_link_f1'] as num?)?.toDouble() ?? 1.0,
      tableCellF1: (json['table_cell_f1'] as num?)?.toDouble() ?? 1.0,
      compositeScore:
          (json['composite_accuracy_score'] as num?)?.toDouble() ?? 0.0,
    );
  }
}

class GlossaryDriftItem {
  const GlossaryDriftItem({
    required this.canonicalTerm,
    required this.canonicalCount,
    required this.variantTerm,
    required this.variantCount,
    required this.variantPages,
  });

  final String canonicalTerm;
  final int canonicalCount;
  final String variantTerm;
  final int variantCount;
  final List<int> variantPages;
}

class PipelineStageStatusItem {
  const PipelineStageStatusItem({
    required this.stageId,
    required this.labelZh,
    required this.isCompleted,
    required this.isStale,
  });

  final String stageId;
  final String labelZh;
  final bool isCompleted;
  final bool isStale;
}

class MultiFormatTargetSummary {
  const MultiFormatTargetSummary({
    required this.format,
    required this.outputFilename,
    required this.themeId,
    required this.supportsVerticalRl,
    this.warnings = const <String>[],
  });

  final String format;
  final String outputFilename;
  final String themeId;
  final bool supportsVerticalRl;
  final List<String> warnings;

  factory MultiFormatTargetSummary.fromJson(Map<String, dynamic> json) {
    return MultiFormatTargetSummary(
      format: (json['format'] ?? '').toString(),
      outputFilename: (json['output_filename'] ?? '').toString(),
      themeId: (json['theme_id'] ?? '').toString(),
      supportsVerticalRl: json['supports_vertical_rl'] == true,
      warnings: (json['warnings'] as List<dynamic>? ?? const <dynamic>[])
          .map((e) => e.toString())
          .toList(growable: false),
    );
  }
}

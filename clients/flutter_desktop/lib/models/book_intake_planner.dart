import 'package:flutter/foundation.dart';

import 'onboarding_wizard.dart';

/// Recommended scan-type preset when importing a new PDF book.
enum BookScanCondition { agedScan, modernScan, bornDigital }

/// Chunking & resource plan for processing a multi-hundred-page scanned book.
@immutable
class BookIntakePlan {
  const BookIntakePlan({
    required this.pageCount,
    required this.scanCondition,
    required this.recommendedPreprocessPreset,
    required this.recommendedWorkers,
    required this.recommendedBatchPages,
    required this.estimatedMinutes,
    required this.estimatedTempDiskMb,
    required this.estimatedPeakRamMb,
    required this.shouldChunkByChapter,
    required this.warnings,
    required this.summaryZh,
  });

  final int pageCount;
  final BookScanCondition scanCondition;
  final String recommendedPreprocessPreset;
  final int recommendedWorkers;
  final int recommendedBatchPages;
  final double estimatedMinutes;
  final int estimatedTempDiskMb;
  final int estimatedPeakRamMb;
  final bool shouldChunkByChapter;
  final List<String> warnings;
  final String summaryZh;

  int get estimatedBatchCount => pageCount <= 0
      ? 0
      : ((pageCount + recommendedBatchPages - 1) ~/ recommendedBatchPages);

  double get estimatedTempDiskGb => estimatedTempDiskMb / 1024.0;
}

/// Pure planner estimating resource budgets, preprocessing preset, and batch
/// chunking for 50–800 page scanned books on the user's current hardware.
abstract final class BookIntakePlanner {
  static BookIntakePlan buildPlan({
    required int pageCount,
    required BookScanCondition scanCondition,
    RuntimeAdvisorReport? hardwareReport,
  }) {
    final safePages = pageCount < 0 ? 0 : pageCount;
    final rec = hardwareReport?.recommendation;
    final hw = hardwareReport?.hardware;

    final preset = switch (scanCondition) {
      BookScanCondition.agedScan => 'old-book',
      BookScanCondition.modernScan => 'default',
      BookScanCondition.bornDigital => 'passthrough',
    };

    final backendMode = rec?.backendMode ?? 'cpu';
    final baseWorkers = rec?.workerConcurrency ?? 2;

    // Older scans use heavier deskew/deshadow/sharpen, so trim peak concurrency
    // slightly on low-RAM machines to avoid OOM.
    final int workers;
    if (hw != null &&
        hw.ramMb < 12288 &&
        scanCondition == BookScanCondition.agedScan) {
      workers = baseWorkers > 2 ? 2 : baseWorkers;
    } else {
      workers = baseWorkers;
    }

    // Per-page estimated temporary artifacts (raw PNG + preprocessed PNG + JSON).
    final mbPerPage = switch (scanCondition) {
      BookScanCondition.agedScan => 6,
      BookScanCondition.modernScan => 4,
      BookScanCondition.bornDigital => 2,
    };
    final tempDiskMb = safePages * mbPerPage;

    final peakRamMb = switch (backendMode) {
      'cuda' => 4200 + workers * 450,
      'mps' => 4800 + workers * 500,
      'directml' => 4500 + workers * 450,
      _ => 2800 + workers * 600,
    };

    final double pagesPerMinute = switch (backendMode) {
      'cuda' =>
        (rec?.tier == 'high' ? 18.0 : 10.0) *
            (scanCondition == BookScanCondition.agedScan ? 0.85 : 1.0),
      'mps' =>
        12.0 * (scanCondition == BookScanCondition.agedScan ? 0.88 : 1.0),
      'directml' =>
        7.5 * (scanCondition == BookScanCondition.agedScan ? 0.85 : 1.0),
      _ => 2.5 * (scanCondition == BookScanCondition.agedScan ? 0.8 : 1.0),
    };
    final estimatedMinutes = safePages == 0 ? 0.0 : safePages / pagesPerMinute;

    final shouldChunk =
        safePages >= 250 &&
        (backendMode == 'cpu' || (hw != null && hw.ramMb < 16384));
    final batchPages = shouldChunk
        ? 50
        : (safePages >= 200 ? 100 : safePages.clamp(1, 100));

    final warnings = <String>[];
    if (hw != null && hw.freeDiskMb > 0 && tempDiskMb > hw.freeDiskMb * 0.7) {
      warnings.add(
        '本书预计需要约 ${(tempDiskMb / 1024).toStringAsFixed(1)} GB 临时渲染空间，'
        '当前剩余磁盘 ${(hw.freeDiskGb).toStringAsFixed(1)} GB，建议清理缓存或更换项目目录。',
      );
    }
    if (shouldChunk) {
      warnings.add(
        '检测到 $safePages 页大部头扫描书，建议按每 $batchPages 页分批处理并随时断点续跑，降低内存压力。',
      );
    }
    if (scanCondition == BookScanCondition.agedScan) {
      warnings.add('已自动推荐 old-book 预设：启用小角度纠偏、防误锐化增强与去阴影预处理。');
    }

    final summaryZh = safePages == 0
        ? '请选择待导入的 PDF 扫描书以生成预处理与耗时估算。'
        : '共 $safePages 页 · 推荐预设 `$preset` · $workers 线程并发 · '
              '预计耗时约 ${estimatedMinutes.toStringAsFixed(estimatedMinutes >= 10 ? 0 : 1)} 分钟。';

    return BookIntakePlan(
      pageCount: safePages,
      scanCondition: scanCondition,
      recommendedPreprocessPreset: preset,
      recommendedWorkers: workers,
      recommendedBatchPages: batchPages,
      estimatedMinutes: estimatedMinutes,
      estimatedTempDiskMb: tempDiskMb,
      estimatedPeakRamMb: peakRamMb,
      shouldChunkByChapter: shouldChunk,
      warnings: List<String>.unmodifiable(warnings),
      summaryZh: summaryZh,
    );
  }
}

part of 'desktop_strings.dart';

/// Processing workflow, scoped retry, and job history strings.
extension DesktopProcessingStrings on DesktopStrings {
  String get processingPageTitle => tr('处理页面', 'Process Pages');
  String get processingPageSubtitle => tr(
    '运行双引擎 OCR、自动对齐与核验。处理可随时取消，已完成阶段与人工决策均会保留。',
    'Run dual-engine OCR, alignment, and verification. Cancel anytime without '
        'losing completed stages or human decisions.',
  );

  // Scoped retry dialog
  String get scopedRetryTitle =>
      tr('选择物理页续跑', 'Resume Selected Physical Pages');
  String get scopedRetryPageExplanation => tr(
    '输入 PDF 从第一页开始计算的物理页码，不是书上印刷页码或 EPUB 阅读器页码。'
        '例如物理第 18、374 页输入 18, 374；请先确认对应关系。',
    'Enter 1-based physical PDF page numbers (not printed book page numbers or '
        'EPUB reader pages). Example: 18, 374. Verify page mapping first.',
  );
  String get scopedRetryInputLabel =>
      tr('物理页码（逗号或空格分隔）', 'Physical page numbers (comma or space separated)');
  String get scopedRetryUnknownTotalHelper => tr(
    '原书总页数未知；处理核心仍会检查已导入页。',
    'Source page count unknown; core will still validate imported pages.',
  );
  String scopedRetryKnownTotalHelper(int total) =>
      tr('已记录原书 $total 页', 'Recorded source length: $total pages');
  String get scopedRetryScopeNote => tr(
    '仅继续所选页未完成的阶段，已完成阶段与人工决定不会主动重跑；可能产生新的 OCR 或复核证据。'
        '不会重建整书结构或运行整书修复。操作前请备份项目及现有日志，并使用原文件和相同预处理设置。',
    'Resumes only incomplete stages on the selected pages. Completed stages '
        'and human decisions are preserved; new OCR or review evidence may be '
        'added. Back up your project before running.',
  );
  String get scopedRetryVlmWarning => tr(
    '当前已启用 VLM；处理时可能按配置发送复核裁切图。',
    'VLM review is enabled; crop images may be sent to your configured '
        'endpoint during processing.',
  );
  String get scopedRetryConfirmButton => tr('确认并续跑', 'Confirm & Resume');
}

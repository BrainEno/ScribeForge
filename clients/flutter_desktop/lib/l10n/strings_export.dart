part of 'desktop_strings.dart';

/// Export page, readiness check, diagnosis, and verification strings.
extension DesktopExportStrings on DesktopStrings {
  String get exportPageTitle => tr('导出成品', 'Export Book');
  String get exportPageSubtitle => tr(
    '把已验证的文字写出为 EPUB 3 或 DOCX。先检查阻塞项，再生成文件。',
    'Write verified text to EPUB 3 or DOCX. Check blockers before generating '
        'the final file.',
  );
  String get exportReadinessButton => tr('导出前检查', 'Pre-export check');
  String get exportBookDiagnosisButton =>
      tr('检查 EPUB 与原书页数', 'Compare EPUB & source pages');
  String get exportVerificationButton => tr('校验已导出的文件', 'Verify exported file');
  String get exportFileSectionTitle => tr('文件与书籍信息', 'File & Book Metadata');
  String get exportFormatLabel => tr('导出格式', 'Export format');
  String get exportOutputFileLabel => tr('输出文件', 'Output file');
  String get exportOutputFileHint => tr(
    '选择导出文件夹，文件名按书名和格式生成',
    'Choose an output folder; filename derives from title and format',
  );
  String get exportPickFolderTitle => tr('选择导出文件夹', 'Choose export folder');
  String get exportLanguageLabel =>
      tr('语言（BCP 47，如 zh）', 'Language (BCP 47, e.g. zh, en)');
  String get exportBookTitleLabel => tr('书名（可选）', 'Book title (optional)');
  String get exportAuthorLabel => tr('作者（可选）', 'Author (optional)');
  String get exportLayoutSectionTitle => tr('版式与校验', 'Layout & Validation');
  String get exportLayoutChapterTitle => tr(
    '文学纯文字流式重排（EPUB / MOBI / DOCX）',
    'Literature pure-text reflow (EPUB / MOBI / DOCX)',
  );
  String get exportLayoutChapterSubtitle => tr(
    '自动跨页接续段落、保留可点击目录与脚注；关闭后按原 PDF 逐页分页',
    'Merge cross-page paragraphs with clickable TOC & footnotes; turn off '
        'for page-by-page scan comparison',
  );
  String get exportLiteraturePresetButton =>
      tr('一键应用文学纯文字重排预设', 'Apply literature pure-text reflow preset');
  String get exportLiteraturePresetAppliedNotice => tr(
    '已启用文学纯文字重排：开启跨页流式重排、自动过滤页眉页脚，并选用现代文学排版主题。',
    'Literature pure-text reflow enabled: continuous chapter reflow on, '
        'running headers/footers filtered, and literary theme selected.',
  );
  String get exportStrictAcceptanceTitle =>
      tr('严格接受校验', 'Strict acceptance gate');
  String get exportStrictAcceptanceSubtitle => tr(
    '有待抽查的配对时拒绝导出（退出码 2）',
    'Block export when uninspected pairs remain (exit code 2)',
  );
  String get exportIncludeFurnitureTitle =>
      tr('保留页眉、页脚与页码', 'Include headers, footers & page numbers');
  String get exportIncludeFurnitureSubtitle => tr(
    '包含已识别的页边行；未裁决分歧仍会阻止可信导出。',
    'Include detected running headers/footers; unresolved conflicts still '
        'block trusted export.',
  );
  String get exportStartButton => tr('开始导出', 'Start export');
  String get exportInProgressButton => tr('导出中…', 'Exporting…');
  String exportSuccessNotice(String outputPath) =>
      tr('导出成功：$outputPath', 'Export succeeded: $outputPath');
  String exportFailureError(Object error) =>
      tr('导出失败：$error', 'Export failed: $error');
  String get exportPairNotInQueueNotice => tr(
    '此配对不在最新待复核队列中。请重新运行导出前检查。',
    'This pair is no longer in the active review queue. Re-run the pre-export '
        'check.',
  );
  String exportTextlessConfirmedNotice(int oneBasedPage) => tr(
    '已记录第 $oneBasedPage 页的无文字确认，可重新执行导出前检查。',
    'Recorded textless confirmation for page $oneBasedPage. You can re-run '
        'the pre-export check.',
  );
}

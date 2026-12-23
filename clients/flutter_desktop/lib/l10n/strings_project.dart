part of 'desktop_strings.dart';

/// Library/Books workspace and project safety strings.
extension DesktopProjectStrings on DesktopStrings {
  String get projectPageTitle => tr('书籍与项目', 'Library & Projects');
  String get projectPageSubtitle => tr(
    '导入 PDF 扫描件或打开已有工作区，所有处理记录与人工决策都会安全保存在本地数据库。',
    'Import a scanned PDF or open an existing workspace. Progress and human '
        'decisions are stored locally in the project database.',
  );
  String get projectImportButton => tr('导入新书籍', 'Import book');
  String get projectOpenExistingButton => tr('打开已有项目', 'Open project');
  String get projectRelinkSourceButton => tr('重新关联源文件', 'Relink source PDF');
  String get projectRecentHeading => tr('最近项目', 'Recent Projects');
  String get projectSafetyPageTitle =>
      tr('项目安全与备份', 'Project Safety & Backups');
  String get projectSafetyPageSubtitle => tr(
    '创建完整性备份、验证数据库状态，并在需要时安全恢复历史快照。',
    'Create verified backups, inspect database integrity, and restore '
        'snapshots safely when needed.',
  );
}

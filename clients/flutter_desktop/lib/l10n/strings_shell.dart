part of 'desktop_strings.dart';

/// Workspace shell, common actions, and Help dialog strings.
extension DesktopShellStrings on DesktopStrings {
  // Shell & navigation
  String get workspaceSubtitle => tr('数字化工作台', 'Digitization Workbench');
  String get semanticNavigationRail => tr('主导航栏', 'Primary navigation');
  String get semanticLanguageToggle =>
      tr('切换界面语言（中文或英文）', 'Switch interface language (Chinese or English)');
  String get semanticHelpButton => tr('打开使用帮助', 'Open workspace help');
  String get semanticDismissError => tr('关闭错误横幅', 'Dismiss error banner');
  String get semanticDismissNotice => tr('关闭提示横幅', 'Dismiss notice banner');

  // Common buttons & labels
  String get commonClose => tr('关闭', 'Close');
  String get commonCancel => tr('取消', 'Cancel');
  String get commonConfirm => tr('确认', 'Confirm');
  String get commonSave => tr('保存', 'Save');
  String get commonGotIt => tr('知道了', 'Got it');
  String get commonCopy => tr('复制', 'Copy');
  String get commonCopyResult => tr('复制结果', 'Copy output');
  String get commonRefresh => tr('刷新', 'Refresh');
  String get commonRetry => tr('重试', 'Retry');
  String get commonBrowseFile => tr('选择文件', 'Choose file');
  String get commonBrowseFolder => tr('选择文件夹', 'Choose folder');
  String get commonNotProvided => tr('未提供', 'Not provided');
  String get commonNotSelected => tr('（未选择）', '(Not selected)');
  String get commonNotFilled => tr('（未填写）', '(Not set)');

  // Help dialog
  String get helpTitle => tr('使用帮助', 'Help');
  String get helpFirstUseHeading => tr('第一次使用', 'Getting Started');
  String get helpFirstUseBody => tr(
    '打开客户端 → 点击「下载并配置」→ 向导会完成下面四步，然后直接导入第一本书。',
    'Open the app, click "Set up OCR", and the wizard completes four steps '
        'before you import your first book.',
  );
  String get helpStep1 =>
      tr('检查本机硬件与磁盘空间', 'Check local hardware and available disk space');
  String get helpStep2 =>
      tr('准备私有 OCR 引擎环境', 'Prepare isolated local OCR engine environment');
  String get helpStep3 => tr(
    '准备模型（已下载过的会自动复用）',
    'Prepare models (previously downloaded files are reused automatically)',
  );
  String get helpStep4 => tr(
    '用内置示例确认引擎可以运行',
    'Verify both engines using the built-in sample image',
  );
  String get helpIsolationNote => tr(
    '整个过程不需要安装 Python 或运行命令行。环境与模型都在专属目录中，不会改动系统。',
    'No separate Python setup or terminal commands required. Environments and '
        'models stay in dedicated directories without modifying your system.',
  );
  String get helpWorkflowHeading => tr('标准流程', 'Standard Workflow');
  String get helpWorkflowBody => tr(
    '导入书籍 → 开始处理 → 复核决策 →（可选）候选比较 → 导出 EPUB/DOCX。',
    'Import book -> Process pages -> Review decisions -> '
        '(Optional) Compare candidates -> Export EPUB/DOCX.',
  );
  String get helpShortcutsHeading => tr('复核快捷键', 'Review Shortcuts');
  String get helpShortcutsBody => tr(
    'Alt+←/→ 上一项/下一项；Ctrl+J 聚焦决策输入；Ctrl+G 聚焦跳页；'
        'Alt+1/2/3 填入候选；Ctrl+Enter 记录人工决策。',
    'Alt+Left/Right: previous/next item; Ctrl+J: focus decision field; '
        'Ctrl+G: jump to page; Alt+1/2/3: fill candidate; '
        'Ctrl+Enter: record human decision.',
  );
  String get helpRulesHeading => tr('重要规则', 'Important Rules');
  String get helpRulesBody => tr(
    '填入候选只是填空，不会记录决策；只有「记录人工决策」（Ctrl+Enter）'
        '才会写入证据链。处理可随时取消，进度与人工决策都会保留，可继续或重试。',
    'Filling a candidate only populates the text box; only "Record decision" '
        '(Ctrl+Enter) writes to the evidence ledger. Processing can be '
        'cancelled anytime while preserving progress and decisions.',
  );
  String get helpStorageHeading => tr('模型与磁盘', 'Models & Storage');
  String get helpStorageBody => tr(
    '已下载的模型会保留在本机，之后重新安装、修复或升级都会直接复用，不会重复下载。'
        '空间不足时可在「设置 → 本地模型」切换到另一块磁盘，或指向旧模型目录。',
    'Downloaded models stay on disk and are reused across repairs or upgrades. '
        'If space runs low, switch drives or point to an existing model folder '
        'under Settings -> Local Models.',
  );
}

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../l10n/desktop_strings.dart';
import '../models/command_palette.dart';
import '../models/export_readiness.dart';
import '../models/model_discovery.dart';
import '../models/next_step_guidance.dart';
import '../models/workspace_preferences.dart';
import '../models/processing_report.dart';
import '../models/project_status.dart';
import '../models/review_history.dart';
import '../models/review_queue.dart';
import '../models/review_queue_navigation.dart';
import '../models/review_triage.dart';
import '../models/superseded_review_drafts.dart';
import '../models/runtime_health.dart';
import '../models/recent_projects.dart';
import '../models/runtime_location.dart';
import '../models/runtime_setup.dart';
import '../models/runtime_status.dart';
import '../services/backend_diagnostics.dart';
import '../services/backend_environment.dart';
import '../services/backend_resolver.dart';
import '../services/book_diagnosis_service.dart';
import '../services/candidate_comparison_store.dart';
import '../services/cli_executor.dart';
import '../services/cli_path_validator.dart';
import '../services/cli_runner.dart';
import '../services/desktop_file_picker.dart';
import '../services/export_readiness_service.dart';
import '../services/export_verification_service.dart';
import '../services/job_history_service.dart';
import '../services/mirror_and_gpu_advisor.dart';
import '../services/ocr_evidence_service.dart';
import '../services/processing_report_loader.dart';
import '../services/python_locator.dart';
import '../services/report_comparison_service.dart';
import '../services/review_history_service.dart';
import '../services/runtime_location_service.dart';
import '../services/settings_store.dart';
import '../services/textless_confirmation_service.dart';
import '../services/workspace_file_system.dart';
import '../theme/scribe_theme.dart';
import '../widgets/beginner_onboarding_overlay.dart';
import '../widgets/command_palette_dialog.dart';
import '../widgets/personal_bookshelf_grid.dart';
import '../widgets/shortcut_cheatsheet_overlay.dart';
import '../widgets/workspace_components.dart';
import '../widgets/workspace_help_dialog.dart';
import '../widgets/workspace_shell.dart';
import '../models/book_preflight_model.dart';
import '../models/commercial_workspace_models.dart';
import '../models/layout_structure_inspector.dart';
import '../services/pro_analysis_service.dart';
import '../services/proofread_archive_service.dart';
import 'export/sfbundle_archive_dialog.dart';
import 'export/distribution_readiness_panel.dart';
import 'proofing/batch_proofing_studio_panel.dart';
import 'studio/commercial_publishing_studio_screen.dart';

import 'candidate_comparison_screen.dart';
import 'evidence/ocr_evidence_browser.dart';
import 'export/book_diagnosis_screen.dart';
import 'export/export_readiness_screen.dart';
import 'export/export_verification_screen.dart';
import 'jobs/job_history_screen.dart';
import 'jobs/scoped_retry_dialog.dart';
import 'processing_report_sheet.dart';
import 'project_safety_screen.dart';
import 'reports/report_comparison_screen.dart';
import 'review/review_history_screen.dart';
import 'review/review_workspace_page.dart';
import 'setup/first_run_onboarding_wizard.dart';
import 'review/superseded_drafts_dialog.dart';
import 'review/textless_confirmation_screen.dart';
import 'runtime_health_dialog.dart';
import 'mcp_agent_setup_dialog.dart';
import 'runtime_location_dialog.dart';
import 'runtime_setup_dialog.dart';
import 'vlm_settings_dialog.dart';

part 'unified_workspace_output.dart';
part 'unified_workspace_processing.dart';
part 'unified_workspace_project.dart';
part 'unified_workspace_review.dart';
part 'unified_workspace_settings.dart';

/// 一体化书籍数字化工作台。
///
/// 面向新手使用者：把「导入书籍 → 运行处理 → 复核决策 → 导出 EPUB/DOCX」
/// 全流程聚合在一个窗口里，无需接触命令行。首次启动会引导完成运行时
/// 配置（setup），之后所有操作都通过界面按钮完成。
///
/// 与 Python CLI 保持一致的语义：
/// - `process`：导入并运行整条管线（OCR / 对齐 / 风险 / 复核 / 决策）
/// - `review`：列出尚需人工决定的配对
/// - `resolve`：记录一条人工决策
/// - `confirm`：标记空白页 / 非文本页
/// - `export`：写出 EPUB 3 或 DOCX
/// - `runtime-status` / `setup`：运行时与首次配置
class UnifiedWorkspace extends StatefulWidget {
  const UnifiedWorkspace({
    super.key,
    this.cliExecutor,
    this.filePicker,
    this.settingsStore,
    this.fileSystem,
    this.backendResolver,
    this.backendProvisioner,
    this.pythonLocator,
    this.cliPathValidator,
    this.reportLoader,
    this.onLocaleChanged,
    this.enableFirstRunTourOverlay = false,
  });

  final ScribeForgeCliExecutor? cliExecutor;
  final DesktopBackendResolver? backendResolver;
  final CliPathValidator? cliPathValidator;
  final ProcessingReportLoader? reportLoader;
  final DesktopFilePicker? filePicker;
  final DesktopSettingsStore? settingsStore;
  final WorkspaceFileSystem? fileSystem;
  final BackendEnvironmentProvisioner? backendProvisioner;
  final PythonLocator? pythonLocator;
  final ValueChanged<Locale>? onLocaleChanged;
  final bool enableFirstRunTourOverlay;

  @override
  State<UnifiedWorkspace> createState() => _UnifiedWorkspaceState();
}

class _UnifiedWorkspaceState extends State<UnifiedWorkspace> {
  int _selectedIndex = 0;

  String? _pdfPath;
  String? _projectStorePath;
  bool _projectSourceMatches = true;
  bool _projectCanExport = true;
  String? _projectSourceMismatchMessage;

  late final DesktopSettingsStore _settingsStore;
  late final ScribeForgeCliExecutor _cliExecutor;
  late final ScribeForgeCliExecutor _rawCliExecutor;
  RuntimeLocationPreferences _runtimeLocations =
      const RuntimeLocationPreferences();
  late final DesktopBackendResolver _backendResolver;
  late final DesktopFilePicker _filePicker;
  late final WorkspaceFileSystem _fileSystem;
  late final BackendEnvironmentProvisioner _provisioner;
  late final PythonLocator _pythonLocator;
  late final CliPathValidator _cliPathValidator;
  late final ProcessingReportLoader _reportLoader;
  String _cliExecutable = ScribeForgeCli.defaultExecutable;
  String _backendPython = '';
  String _backendSourcePath = '';
  bool _backendBusy = false;
  DesktopBackendResolution? _backendResolution;
  bool _backendConnected = false;
  bool _runtimeChecked = false;
  String? _lastProjectStorePath;
  RecentProjects _recentProjects = RecentProjects.empty;
  // Starts false: a settings store that never answers the library read must
  // not leave a spinner animating forever, which would also make every
  // `pumpAndSettle` in the widget tests time out.
  bool _recentProjectsLoading = false;
  bool _recentProjectsShelfMode = false;
  Object? _backendLaunchError;
  bool _runtimeSetupActionRequired = false;
  DesktopVlmSettings _vlmSettings = const DesktopVlmSettings();
  bool _busy = false;
  bool _processing = false;
  int _pageWorkers = 1;
  bool _cancelRequested = false;
  String? _notice;
  String? _error;
  bool _cliProbing = false;
  String? _cliProbeMessage;
  SettingsCorruption? _settingsCorruption;
  bool _settingsLoading = true;
  FileSystemException? _settingsReadError;
  bool _beginnerTourVisible = false;
  int _beginnerTourSession = 0;

  ProjectStatusSnapshot? _projectStatus;
  bool _statusLoading = false;
  int _statusRequestVersion = 0;
  Timer? _processStatusTimer;
  String? _sourceHashCachePath;
  int? _sourceHashCacheSize;
  int? _sourceHashCacheModifiedMillis;
  String? _sourceHashCacheValue;

  RuntimeStatusSnapshot? _runtimeStatus;
  RuntimeHealthReport? _runtimeHealthReport;
  String? _runtimeStatusError;
  bool _runtimeLoading = true;
  bool _runtimeCleaning = false;
  bool _discoveringModels = false;
  ModelDiscoveryReport? _discoveryReport;
  final ExpansibleController _developerOptionsController =
      ExpansibleController();
  bool _developerOptionsExpanded = false;
  bool _developerOptionsUserOverride = false;

  // 复核队列（来自 `scribeforge review --json` 的稳定契约）
  final List<ReviewQueueItem> _reviewQueue = [];
  bool _reviewLoading = false;
  int _reviewRequestVersion = 0;
  bool _includePageFurnitureInReview = false;
  int _selectedReviewIndex = 0;
  final _reviewDecisionFocusNode = FocusNode(
    debugLabel: 'review-decision-input',
  );

  // 导出表单控制器（需在 dispose 中释放）
  final _exportOutputController = TextEditingController();
  String? _exportOutputDirectory;
  final _exportLanguageController = TextEditingController(text: 'zh');
  final _exportTitleController = TextEditingController();
  final _exportAuthorController = TextEditingController();
  var _exportFormat = 'epub';
  var _exportTheme = 'default';
  var _exportLayoutChapter = true;
  var _exportStrictAcceptance = false;
  var _exportIncludePageFurniture = false;

  final Map<(ReviewItemKey, String?), TextEditingController>
  _reviewControllers = {};
  final _supersededDrafts = SupersededReviewDrafts();

  List<WorkspaceDestination> _destinations(DesktopStrings strings) =>
      <WorkspaceDestination>[
        WorkspaceDestination(strings.books, Icons.library_books),
        WorkspaceDestination(strings.process, Icons.auto_awesome),
        WorkspaceDestination(strings.review, Icons.fact_check_outlined),
        WorkspaceDestination(strings.candidates, Icons.compare_arrows),
        WorkspaceDestination(strings.export, Icons.output),
        WorkspaceDestination(strings.safety, Icons.shield_outlined),
        WorkspaceDestination(strings.settings, Icons.settings),
        const WorkspaceDestination('商业出版', Icons.auto_stories_outlined),
      ];

  @override
  void initState() {
    super.initState();
    _settingsStore = widget.settingsStore ?? DesktopSettingsStore();
    _rawCliExecutor = widget.cliExecutor ?? ProcessScribeForgeCliExecutor();
    _cliExecutor = RuntimeLocationExecutor(
      _rawCliExecutor,
      () => _runtimeLocations.active,
    );
    _backendResolver = widget.backendResolver ?? const DesktopBackendResolver();
    _filePicker = widget.filePicker ?? const PluginDesktopFilePicker();
    _fileSystem = widget.fileSystem ?? const IoWorkspaceFileSystem();
    _provisioner =
        widget.backendProvisioner ?? const BackendEnvironmentProvisioner();
    _pythonLocator =
        widget.pythonLocator ??
        PythonLocator(environment: Platform.environment);
    _cliPathValidator = widget.cliPathValidator ?? const CliPathValidator();
    _reportLoader = widget.reportLoader ?? const ProcessingReportLoader();
    _loadSettings();
  }

  @override
  void dispose() {
    _processStatusTimer?.cancel();
    if (_processing) unawaited(_cliExecutor.cancel());
    _exportOutputController.dispose();
    _exportLanguageController.dispose();
    _exportTitleController.dispose();
    _exportAuthorController.dispose();
    _reviewDecisionFocusNode.dispose();
    _developerOptionsController.dispose();
    _workspacePreferences.dispose();
    for (final controller in _reviewControllers.values) {
      controller.dispose();
    }
    super.dispose();
  }

  Future<void> _loadSettings() async {
    late final String executable;
    late final DesktopVlmSettings vlmSettings;
    late final RuntimeLocationPreferences locations;
    late final String backendPython;
    late final String backendSourcePath;
    late final String? lastProjectStore;
    late final RecentProjects recentProjects;
    var beginnerTourCompleted = true;
    try {
      executable = await _settingsStore.loadCliExecutable();
      vlmSettings = await _settingsStore.loadVlmSettings();
      locations = await _settingsStore.loadRuntimeLocations();
      backendPython = await _settingsStore.loadBackendPython();
      backendSourcePath = await _settingsStore.loadBackendSourcePath();
      lastProjectStore = await _settingsStore.loadLastProjectStore();
      if (widget.enableFirstRunTourOverlay) {
        try {
          beginnerTourCompleted = await _settingsStore
              .loadBeginnerTourCompleted();
        } catch (_) {
          beginnerTourCompleted = false;
        }
      }
      // A library read must never block the workspace from opening: if it
      // throws, the page degrades to "no remembered projects" and the user can
      // still import or pick a folder. Anything else would make one corrupt
      // settings key a startup failure.
      try {
        recentProjects = await _settingsStore.loadRecentProjects();
      } catch (_) {
        recentProjects = RecentProjects.empty;
      }
    } on FileSystemException catch (error) {
      if (!mounted) return;
      setState(() {
        _settingsLoading = false;
        _settingsReadError = error;
        _runtimeLoading = false;
      });
      return;
    }
    final venvCliPath = BackendVenvPaths(this._backendVenvDirectory)
        .cliExecutable;
    final resolution = await _backendResolver.resolve(
      executable,
      venvCliPath: venvCliPath,
    );
    if (!mounted) return;
    final corruption = _settingsStore.pendingCorruption;
    setState(() {
      _settingsLoading = false;
      _settingsReadError = null;
      _cliExecutable = resolution.executable;
      _backendResolution = resolution;
      _vlmSettings = vlmSettings;
      _runtimeLocations = locations;
      _backendPython = backendPython;
      _backendSourcePath = backendSourcePath;
      _lastProjectStorePath = lastProjectStore;
      _recentProjects = recentProjects;
      _recentProjectsLoading = false;
      _beginnerTourVisible =
          widget.enableFirstRunTourOverlay && !beginnerTourCompleted;
      if (corruption != null) {
        _settingsCorruption = corruption;
        _notice = corruption.message;
      }
    });
    await _refreshRuntimeStatus();
    await _refreshStatus();
    await _refreshReviewQueue();
  }

  bool get _ocrRuntimeReady {
    final status = _runtimeStatus;
    if (status == null) return false;
    return const <String>['mineru', 'paddleocr'].every((name) {
      final backend = status.backends[name];
      return backend != null &&
          backend.state == 'ready' &&
          backend.environmentExists;
    });
  }

  final WorkspacePreferencesController _workspacePreferences =
      WorkspacePreferencesController();
  final Set<String> _recentCommandIds = <String>{};

  Future<void> _openOnboardingWizard() async {
    final result = await showDialog<OnboardingCompletionResult>(
      context: context,
      builder: (_) => FirstRunOnboardingWizard(
        advisorService: MirrorAndGpuAdvisorService(
          executor: _cliExecutor,
          executable: _cliExecutable,
        ),
        runtimeRoot: _runtimeStatus?.runtimeRoot,
        onPickOfflineBundleDir: () =>
            _filePicker.getDirectoryPath(dialogTitle: '选择离线 OCR 模型目录'),
      ),
    );
    if (!mounted || result == null) return;
    _workspacePreferences.update(
      _workspacePreferences.value.copyWith(
        preferredMirrorId: result.selectedMirrorId,
        defaultPreprocessPreset: result.selectedPreprocessPreset,
      ),
    );
    setState(() {
      _notice =
          '已应用首装配置（镜像：${result.selectedMirrorId}，预处理：${result.selectedPreprocessPreset}）。';
    });
    if (result.startInstallNow && _backendConnected) {
      unawaited(_openRuntimeSetup());
    }
  }

  Future<void> _openShortcutCheatsheet() async {
    await showDialog<void>(
      context: context,
      builder: (_) => ShortcutCheatsheetOverlay(
        preferencesController: _workspacePreferences,
      ),
    );
  }

  Future<void> _openCommandPalette() async {
    final commands = <PaletteCommand>[
      PaletteCommand(
        id: 'nav-library',
        title: '切换到书籍项目页',
        subtitle: '打开或导入待处理的扫描 PDF',
        category: PaletteCommandCategory.navigation,
        icon: Icons.menu_book_outlined,
        keywords: const <String>['library', 'book', 'import', '项目', '书籍'],
        onExecute: () => setState(() => _selectedIndex = 0),
      ),
      PaletteCommand(
        id: 'nav-processing',
        title: '切换到 OCR 处理页',
        subtitle: '运行双引擎 OCR 识别与老书预处理',
        category: PaletteCommandCategory.processing,
        icon: Icons.auto_awesome_outlined,
        keywords: const <String>['ocr', 'process', '预处理', '识别'],
        onExecute: () => setState(() => _selectedIndex = 1),
      ),
      PaletteCommand(
        id: 'nav-review',
        title: '切换到复核队列页',
        subtitle: '人工核对双引擎分歧并写入证据链',
        category: PaletteCommandCategory.review,
        icon: Icons.fact_check_outlined,
        keywords: const <String>['review', 'queue', '校对', '复核'],
        onExecute: () => setState(() => _selectedIndex = 2),
      ),
      PaletteCommand(
        id: 'nav-export',
        title: '切换到电子书导出页',
        subtitle: '导出 EPUB 3 / DOCX / MOBI / FB2',
        category: PaletteCommandCategory.export,
        icon: Icons.ios_share_outlined,
        keywords: const <String>['export', 'epub', 'mobi', 'fb2', 'docx', '导出'],
        onExecute: () => setState(() => _selectedIndex = 4),
      ),
      PaletteCommand(
        id: 'setup-onboarding',
        title: '打开首次配置与镜像加速向导',
        subtitle: '检测 GPU 加速、切换国内镜像源与校验离线模型包',
        category: PaletteCommandCategory.setup,
        icon: Icons.auto_fix_high_outlined,
        keywords: const <String>['setup', 'gpu', 'mirror', '镜像', '向导', '加速'],
        onExecute: () => unawaited(_openOnboardingWizard()),
      ),
      PaletteCommand(
        id: 'ui-shortcuts',
        title: '快捷键速查与阅读字号设置',
        subtitle: '查看校对快捷键并调节 OCR 候选阅读字号与界面密度',
        category: PaletteCommandCategory.review,
        icon: Icons.keyboard_alt_outlined,
        shortcutHint: 'Ctrl + /',
        keywords: const <String>['shortcut', 'font', '快捷键', '字号', '排版'],
        onExecute: () => unawaited(_openShortcutCheatsheet()),
      ),
    ];

    await showDialog<String>(
      context: context,
      builder: (_) => CommandPaletteDialog(
        commands: commands,
        recentCommandIds: _recentCommandIds,
        onCommandExecuted: (id) => _recentCommandIds.add(id),
      ),
    );
  }

  // ----------------------------------------------------------------- status

  @override
  Widget build(BuildContext context) {
    final strings = DesktopStrings.of(context);
    return _settingsLoading || _settingsReadError != null
        ? _buildSettingsRecovery()
        : CallbackShortcuts(
            bindings: <ShortcutActivator, VoidCallback>{
              const SingleActivator(LogicalKeyboardKey.keyK, control: true):
                  _openCommandPalette,
              const SingleActivator(LogicalKeyboardKey.keyK, meta: true):
                  _openCommandPalette,
              const SingleActivator(LogicalKeyboardKey.slash, control: true):
                  _openShortcutCheatsheet,
              const SingleActivator(LogicalKeyboardKey.slash, meta: true):
                  _openShortcutCheatsheet,
            },
            child: Stack(
              children: <Widget>[
                WorkspaceShell(
                  destinations: _destinations(strings),
                  selectedIndex: _selectedIndex,
                  onSelect: (index) => setState(() => _selectedIndex = index),
                  actions: _buildToolbarActions(context, strings),
                  notices: <Widget>[_buildNoticeBar(), _buildNextStepBar()],
                  pages: <Widget>[
                    _buildLibraryPage(),
                    _buildProcessPage(),
                    _buildReviewPage(),
                    _buildCandidateComparisonPage(),
                    _buildExportPage(),
                    _buildProjectSafetyPage(),
                    this._buildSettingsPage(),

                    CommercialPublishingStudioScreen(
                      bookTitle: '商业出版工作室',
                      storePath: _projectStorePath,
                      analysisService: ProAnalysisService(),
                      isLiveProjectMode: true,
                      layoutSnapshot: const LayoutAnalysisSnapshot(
                        pageNumber: 1,
                        writingDirection: 'horizontal_lr',
                        columnCount: 1,
                        isMultiColumn: false,
                        isBilingual: false,
                        confidence: 1.0,
                        quarantinedNoiseCount: 0,
                        keptLineCount: 0,
                        orderedBlockIds: <String>[],
                        diagnostics: <String>[],
                      ),
                      overlayBlocks: const <LayoutOverlayBlock>[],
                      tocNodes: const <TocNodeItem>[],
                      footnotes: const <FootnoteLinkItem>[],
                      proofingSuggestions: const <ProofingRuleSuggestionItem>[],
                      driftItems: const <GlossaryDriftItem>[],
                      preflightScorecard: const BookPreflightScorecard(
                        overallScore: 0,
                        grade: 'N/A',
                        gate: PreflightGate.passWithWarnings,
                        totalPages: 0,
                        criticalCount: 0,
                        warningCount: 0,
                        dimensions: <PreflightDimensionScore>[],
                        issues: <PreflightIssueItem>[],
                        priorityPages: <PriorityReviewPageItem>[],
                        passedChecks: <String>[],
                      ),
                      distributionChannels: const <StoreDistributionItem>[],
                      onJumpToPage: (page) {
                        setState(() => _selectedIndex = 2);
                      },
                    ),
                  ],
                ),
                if (_beginnerTourVisible)
                  BeginnerOnboardingOverlay(
                    key: ValueKey('beginner-tour-$_beginnerTourSession'),
                    progress: BeginnerOnboardingProgress(
                      hasPdf: _pdfPath != null,
                      pdfName: _pdfPath == null
                          ? null
                          : _pdfPath!.split(RegExp(r'[/\\]')).last,
                      processing: _processing,
                      pagesCompleted:
                          _projectStatus?.pagesWithBothOcrSuccess ?? 0,
                      pagesTotal:
                          _projectStatus?.sourcePagesTotal ??
                          _projectStatus?.pagesTotal ??
                          0,
                      reviewQueued: _projectStatus?.reviewQueued ?? 0,
                      canExport:
                          _projectCanExport &&
                          (_projectStatus?.pagesWithBothOcrSuccess ?? 0) > 0,
                      busy: _busy,
                      selectedTabIndex: _selectedIndex,
                    ),
                    onNavigateTab: (index) =>
                        setState(() => _selectedIndex = index),
                    onImportPdf: () async {
                      final previousPdf = _pdfPath;
                      await _pickPdf();
                      return _pdfPath != null && _pdfPath != previousPdf;
                    },
                    onStartProcessing: _runProcess,
                    onExportEpub: () async {
                      setState(() => _exportFormat = 'epub');
                      if (_projectStorePath == null ||
                          _projectStatus == null ||
                          !_projectCanExport) {
                        return BeginnerActionOutcome.failed;
                      }
                      if (_exportOutputController.text.trim().isEmpty) {
                        await _pickExportOutput();
                      }
                      final outputPath = _exportOutputController.text.trim();
                      if (outputPath.isEmpty) {
                        return BeginnerActionOutcome.cancelled;
                      }
                      final title = _exportTitleController.text.trim().isEmpty
                          ? (_projectStatus?.title ?? 'ScribeForge Book')
                          : _exportTitleController.text.trim();
                      final language =
                          _exportLanguageController.text.trim().isEmpty
                          ? 'zh'
                          : _exportLanguageController.text.trim();
                      final exported = await _runExport(
                        outputPath: outputPath,
                        title: title,
                        language: language,
                      );
                      return exported
                          ? BeginnerActionOutcome.succeeded
                          : BeginnerActionOutcome.failed;
                    },
                    onFinish: _completeBeginnerTour,
                    onSkip: _completeBeginnerTour,
                  ),
              ],
            ),
          );
  }

  Widget _buildSettingsRecovery() {
    final error = _settingsLoading ? null : _settingsReadError;
    final path =
        '${_settingsStore.settingsDirectory.path}'
        '${Platform.pathSeparator}${DesktopSettingsStore.settingsFileName}';
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(ScribeSpacing.x6),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 560),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  if (error == null) ...<Widget>[
                    const CircularProgressIndicator(),
                    const SizedBox(height: ScribeSpacing.x4),
                    const Text('正在读取桌面设置…'),
                  ] else ...<Widget>[
                    Text(
                      '无法读取桌面设置',
                      style: Theme.of(context).textTheme.headlineSmall,
                    ),
                    const SizedBox(height: ScribeSpacing.x3),
                    const Text('为保护已有设置，工作台暂未初始化，也不会自动重置或覆盖文件。'),
                    const SizedBox(height: ScribeSpacing.x3),
                    SelectableText('配置文件：$path'),
                    const SizedBox(height: ScribeSpacing.x2),
                    SelectableText('系统错误：$error'),
                    const SizedBox(height: ScribeSpacing.x3),
                    const Text('请检查目录和文件权限、磁盘连接或其他程序占用，然后重试。'),
                    const SizedBox(height: ScribeSpacing.x4),
                    FilledButton.icon(
                      key: const ValueKey('retry-settings-read'),
                      onPressed: () {
                        setState(() => _settingsLoading = true);
                        unawaited(_loadSettings());
                      },
                      icon: const Icon(Icons.refresh),
                      label: const Text('重试读取设置'),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  void _completeBeginnerTour() {
    setState(() => _beginnerTourVisible = false);
    unawaited(_persistBeginnerTourCompleted());
  }

  Future<void> _persistBeginnerTourCompleted() async {
    final result = await _settingsStore.saveBeginnerTourCompleted(true);
    if (!result.ok && mounted) {
      setState(() {
        _notice = '未能保存新手引导完成状态：${result.error ?? "未知写入错误"}';
      });
    }
  }

  void _reopenBeginnerTour() {
    setState(() {
      _beginnerTourSession += 1;
      _beginnerTourVisible = true;
    });
  }

  void _showInitialization() {
    setState(() => _selectedIndex = 6);
    if (_backendConnected) {
      unawaited(_openRuntimeSetup());
    }
  }

  NextStepGuidance _nextStep() {
    final status = _projectStatus;
    return nextStepGuidance(
      backendChecked: _runtimeChecked,
      backendLaunchFailed: _backendLaunchError != null,
      runtimeSetupRequired: _runtimeSetupActionRequired,
      hasProject: status != null,
      hasSource: _pdfPath != null,
      sourceMismatch: _projectSourceMismatchMessage != null,
      pagesWithBothOcr: status?.pagesWithBothOcrSuccess ?? 0,
      pagesTotal: status?.sourcePagesTotal ?? status?.pagesTotal ?? 0,
      importIncomplete:
          (status?.importState != null && status?.importState != 'succeeded') ||
          (status?.importState == null && status?.sourcePagesTotal != null),
      sourceExtentMismatch:
          status?.importState == 'succeeded' &&
          status?.sourcePagesTotal != null &&
          status?.pagesTotal != status?.sourcePagesTotal,
      sourceExtentUnknown: status != null && status.sourcePagesTotal == null,
      reviewQueued: status?.reviewQueued ?? 0,
      lastProjectStore: _lastProjectStorePath,
    );
  }

  Future<void> _runNextStepAction(NextStepAction action) async {
    switch (action) {
      case NextStepAction.none:
        return;
      case NextStepAction.configureBackend:
        setState(() => _selectedIndex = 6);
      case NextStepAction.initEnvironment:
        _showInitialization();
      case NextStepAction.importBook:
        await _pickPdf();
        if (mounted && _pdfPath != null) {
          setState(() => _selectedIndex = 1);
        }
      case NextStepAction.resumeLastProject:
        final lastStore = _lastProjectStorePath;
        if (lastStore == null) return;
        await _openProjectAt(lastStore, resumeWorkflow: true);
        if (mounted && _error != null) {
          // The remembered store is gone; forget it so the banner falls
          // back to the plain import guidance while preserving _error so the
          // user sees why the previous project could not be reopened.
          setState(() {
            _lastProjectStorePath = null;
            _recentProjects = _recentProjects.remove(lastStore);
          });
          unawaited(_settingsStore.forgetProject(lastStore));
        }
      case NextStepAction.relinkSource:
        await _relinkSource();
      case NextStepAction.goProcess:
        setState(() => _selectedIndex = 1);
      case NextStepAction.goReview:
        setState(() => _selectedIndex = 2);
      case NextStepAction.goExport:
        setState(() => _selectedIndex = 4);
    }
  }

  Widget _buildNextStepBar() {
    final guidance = _nextStep();
    final strings = DesktopStrings.of(context);
    if (guidance.action == NextStepAction.none) return const SizedBox.shrink();
    return _workspaceStrip(
      icon: Icons.arrow_forward_rounded,
      background: ScribePalette.mist,
      foreground: ScribePalette.forest,
      message: Text(
        '${strings.nextStepPrefix}${guidance.message}',
        key: const ValueKey('next-step-message'),
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
      action: TextButton(
        key: const ValueKey('next-step-action'),
        style: TextButton.styleFrom(
          padding: const EdgeInsets.symmetric(
            horizontal: ScribeSpacing.x4,
            vertical: ScribeSpacing.x2,
          ),
          backgroundColor: ScribePalette.paper.withValues(alpha: 0.72),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(ScribeRadii.control),
            side: BorderSide(
              color: ScribePalette.forest.withValues(alpha: 0.16),
            ),
          ),
        ),
        onPressed: _busy || _backendBusy
            ? null
            : () => unawaited(_runNextStepAction(guidance.action)),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            if (_busy) ...<Widget>[
              const SizedBox(
                width: 14,
                height: 14,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
              const SizedBox(width: ScribeSpacing.x2),
            ],
            Text(strings.actionButton(guidance.action.name)),
          ],
        ),
      ),
    );
  }

  Widget _buildNoticeBar() {
    final message = _error ?? _notice;
    if (message == null) return const SizedBox.shrink();
    final isError = _error != null;
    return _workspaceStrip(
      icon: isError ? Icons.error_outline : Icons.info_outline,
      background: isError
          ? ScribePalette.amberSurface
          : ScribePalette.infoSurface,
      foreground: isError ? ScribePalette.amber : ScribePalette.info,
      message: Tooltip(
        message: message,
        child: Text(message, maxLines: 2, overflow: TextOverflow.ellipsis),
      ),
      action: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          if (_runtimeSetupActionRequired &&
              _backendConnected &&
              _nextStep().action != NextStepAction.initEnvironment)
            TextButton(
              onPressed: _busy ? null : _showInitialization,
              child: const Text('初始化环境'),
            ),
          IconButton(
            tooltip: '查看完整消息',
            icon: const Icon(Icons.open_in_full, size: 16),
            onPressed: () => showDialog<void>(
              context: context,
              builder: (context) => AlertDialog(
                title: Text(isError ? '需要处理的问题' : '操作消息'),
                content: SingleChildScrollView(child: SelectableText(message)),
                actions: <Widget>[
                  TextButton(
                    onPressed: () => Navigator.pop(context),
                    child: const Text('关闭'),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }

  List<Widget> _buildToolbarActions(
    BuildContext context,
    DesktopStrings strings,
  ) {
    final width = MediaQuery.sizeOf(context).width;
    final showSearchPill = width >= 960;
    final showDivider = width >= 720;
    final iconStyle = IconButton.styleFrom(
      fixedSize: const Size(40, 40),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(ScribeRadii.control),
      ),
    );
    return <Widget>[
      if (showSearchPill)
        OutlinedButton(
          key: const ValueKey('command-palette-button'),
          onPressed: _openCommandPalette,
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(0, 38),
            padding: const EdgeInsets.symmetric(
              horizontal: ScribeSpacing.x35,
              vertical: ScribeSpacing.x2,
            ),
            backgroundColor: ScribePalette.surfaceRaised,
            foregroundColor: ScribePalette.mutedInk,
            side: const BorderSide(color: ScribePalette.border),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(ScribeRadii.control),
            ),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              const Icon(Icons.search, size: 16),
              const SizedBox(width: ScribeSpacing.x2),
              const Text('命令面板', style: TextStyle(fontSize: ScribeType.label)),
              const SizedBox(width: ScribeSpacing.x3),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: ScribeSpacing.x15,
                  vertical: ScribeSpacing.x05,
                ),
                decoration: BoxDecoration(
                  color: ScribePalette.paper,
                  borderRadius: BorderRadius.circular(ScribeRadii.chip),
                  border: Border.all(color: ScribePalette.border),
                ),
                child: const Text(
                  'Ctrl+K',
                  style: TextStyle(
                    fontSize: ScribeType.micro,
                    color: ScribePalette.neutralInk,
                  ),
                ),
              ),
            ],
          ),
        )
      else
        IconButton(
          key: const ValueKey('command-palette-button'),
          style: iconStyle,
          icon: const Icon(Icons.search, size: 20),
          tooltip: '快速命令面板 (Ctrl+K)',
          onPressed: _openCommandPalette,
        ),
      if (showDivider)
        const Padding(
          padding: EdgeInsets.symmetric(horizontal: ScribeSpacing.x25),
          child: SizedBox(height: 20, child: VerticalDivider(width: 1)),
        )
      else
        const SizedBox(width: ScribeSpacing.x15),
      IconButton(
        key: const ValueKey('beginner-tour-button'),
        style: iconStyle,
        icon: const Icon(Icons.tips_and_updates_outlined, size: 20),
        tooltip: '新手引导：从导入 PDF 到导出 EPUB',
        onPressed: _reopenBeginnerTour,
      ),
      const SizedBox(width: ScribeSpacing.x15),
      IconButton(
        key: const ValueKey('onboarding-wizard-button'),
        style: iconStyle,
        icon: const Icon(Icons.auto_fix_high_outlined, size: 20),
        tooltip: '首次配置与镜像加速向导',
        onPressed: _openOnboardingWizard,
      ),
      const SizedBox(width: ScribeSpacing.x15),
      IconButton(
        key: const ValueKey('shortcuts-button'),
        style: iconStyle,
        icon: const Icon(Icons.keyboard_alt_outlined, size: 20),
        tooltip: '快捷键速查与阅读排版设置',
        onPressed: _openShortcutCheatsheet,
      ),
      const SizedBox(width: ScribeSpacing.x15),
      IconButton(
        key: const ValueKey('help-button'),
        style: iconStyle,
        icon: const Icon(Icons.help_outline, size: 20),
        tooltip: strings.helpTooltip,
        onPressed: () => showWorkspaceHelpDialog(context),
      ),
      const SizedBox(width: ScribeSpacing.x15),
      IconButton(
        key: const ValueKey('language-toggle-button'),
        style: iconStyle,
        icon: const Icon(Icons.translate, size: 20),
        tooltip: strings.languageToggleTooltip,
        onPressed: widget.onLocaleChanged == null
            ? null
            : () => widget.onLocaleChanged!(
                strings.isEnglish
                    ? const Locale.fromSubtags(
                        languageCode: 'zh',
                        scriptCode: 'Hans',
                        countryCode: 'CN',
                      )
                    : const Locale('en'),
              ),
      ),
      if (_busy) ...<Widget>[
        const SizedBox(width: ScribeSpacing.x2),
        const SizedBox(
          width: 18,
          height: 18,
          child: CircularProgressIndicator(strokeWidth: 2),
        ),
      ],
      if (_error != null) ...<Widget>[
        const SizedBox(width: ScribeSpacing.x15),
        IconButton(
          style: iconStyle,
          icon: const Icon(Icons.close, size: 20),
          tooltip: strings.closeErrorTooltip,
          onPressed: () => setState(() => _error = null),
        ),
      ],
    ];
  }

  Widget _workspaceStrip({
    required IconData icon,
    required Color background,
    required Color foreground,
    required Widget message,
    required Widget action,
  }) {
    final style = Theme.of(context).textTheme.bodySmall;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: background,
        border: const Border(bottom: BorderSide(color: ScribePalette.border)),
      ),
      child: Padding(
        padding: const EdgeInsets.symmetric(
          horizontal: ScribeSpacing.x6,
          vertical: ScribeSpacing.x15,
        ),
        child: Row(
          children: <Widget>[
            Icon(icon, color: foreground, size: 18),
            const SizedBox(width: ScribeSpacing.x3),
            Expanded(
              child: DefaultTextStyle(
                style: (style ?? const TextStyle()).copyWith(color: foreground),
                child: message,
              ),
            ),
            const SizedBox(width: ScribeSpacing.x4),
            action,
          ],
        ),
      ),
    );
  }

  // ============================================================ 书籍页面

  void _updateWorkspace(VoidCallback mutation) {
    if (mounted) setState(mutation);
  }

  Future<String?> _promptString(String title, String initialValue) async {
    final controller = TextEditingController(text: initialValue);
    return showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(title),
        content: TextField(controller: controller, autofocus: true),
        actions: <Widget>[
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('取消'),
          ),
          TextButton(
            onPressed: () => Navigator.pop(context, controller.text),
            child: const Text('确定'),
          ),
        ],
      ),
    );
  }
}

import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/runtime_location.dart';
import 'package:scribeforge_desktop/screens/unified_workspace.dart';
import 'package:scribeforge_desktop/services/backend_resolver.dart';
import 'package:scribeforge_desktop/services/cli_executor.dart';
import 'package:scribeforge_desktop/models/recent_projects.dart';
import 'package:scribeforge_desktop/services/settings_store.dart';

void main() {
  Future<void> showDesktopWorkspace(WidgetTester tester) async {
    tester.view.physicalSize = const Size(1440, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(
      MaterialApp(
        home: UnifiedWorkspace(
          cliExecutor: _FakeCliExecutor(),
          settingsStore: _MemorySettingsStore(),
          backendResolver: DesktopBackendResolver(
            fileExists: (_) async => false,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  Future<void> openTab(WidgetTester tester, String label) async {
    final navigationRail = find.byType(NavigationRail);
    await tester.tap(
      find.descendant(of: navigationRail, matching: find.text(label)),
    );
    await tester.pumpAndSettle();
  }

  testWidgets(
    'settings read failure blocks startup and retry restores settings',
    (tester) async {
      tester.view.physicalSize = const Size(900, 700);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final settings = _FailingSettingsStore();
      await tester.pumpWidget(
        MaterialApp(
          home: UnifiedWorkspace(
            cliExecutor: _FakeCliExecutor(),
            settingsStore: settings,
            backendResolver: DesktopBackendResolver(
              fileExists: (_) async => false,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('无法读取桌面设置'), findsOneWidget);
      expect(find.textContaining('access denied'), findsOneWidget);
      expect(find.textContaining('settings.json'), findsWidgets);
      expect(find.byType(NavigationRail), findsNothing);
      expect(settings.readCount, 1);
      expect(tester.takeException(), isNull);

      await tester.tap(find.byKey(const ValueKey('retry-settings-read')));
      await tester.pumpAndSettle();
      expect(find.text('无法读取桌面设置'), findsOneWidget);
      expect(settings.readCount, 2);
      expect(tester.takeException(), isNull);

      settings.denied = false;
      await tester.tap(find.byKey(const ValueKey('retry-settings-read')));
      await tester.pumpAndSettle();
      expect(find.byType(NavigationRail), findsOneWidget);
      expect(find.text('无法读取桌面设置'), findsNothing);
      expect(await settings.loadBackendPython(), '/saved/python');
      expect(await settings.loadLastProjectStore(), '/saved/book');
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('shows the library and seven workflow destinations', (
    tester,
  ) async {
    await showDesktopWorkspace(tester);

    final navigationRail = find.byType(NavigationRail);
    for (final label in <String>[
      '书籍',
      '处理',
      '复核',
      '候选比较',
      '导出',
      '项目安全',
      '设置',
    ]) {
      expect(
        find.descendant(of: navigationRail, matching: find.text(label)),
        findsOneWidget,
      );
    }
    expect(find.text('已导入的书籍'), findsOneWidget);
    expect(
      find.byKey(const ValueKey('home-environment-overview')),
      findsOneWidget,
    );
    expect(find.text('基本就绪：可开始处理'), findsOneWidget);
    expect(find.byKey(const ValueKey('getting-started-guide')), findsOneWidget);
    expect(find.text('导入书籍'), findsOneWidget);
    expect(find.text('打开项目文件夹'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('shows file import and resumable process controls', (
    tester,
  ) async {
    await showDesktopWorkspace(tester);
    await openTab(tester, '处理');

    expect(find.text('导入并处理书籍'), findsOneWidget);
    expect(find.text('选择文件'), findsOneWidget);
    expect(find.text('开始处理'), findsOneWidget);
    expect(find.text('请先选择 PDF、JPG 或 PNG 文件。'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('shows evidence review controls and keyboard shortcuts', (
    tester,
  ) async {
    await showDesktopWorkspace(tester);
    await openTab(tester, '复核');

    expect(find.text('复核队列'), findsOneWidget);
    expect(find.text('刷新队列'), findsOneWidget);
    final furnitureFilter = find.byKey(
      const ValueKey('review-include-page-furniture'),
    );
    expect(tester.widget<FilterChip>(furnitureFilter).selected, isFalse);
    await tester.tap(furnitureFilter);
    await tester.pumpAndSettle();
    expect(tester.widget<FilterChip>(furnitureFilter).selected, isTrue);
    expect(find.text('请先导入书籍或打开一个项目。'), findsOneWidget);
    expect(
      find.text(
        '快捷键：Alt+←/→ 上一项/下一项；Ctrl+J 聚焦决策输入；Ctrl+G 聚焦跳页；Alt+1/2/3 填入候选；Ctrl+Enter 明确记录。',
      ),
      findsOneWidget,
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets('opens candidate comparison from the unified workspace', (
    tester,
  ) async {
    await showDesktopWorkspace(tester);
    await openTab(tester, '候选比较');

    expect(find.text('OCR 候选比较'), findsOneWidget);
    expect(find.text('请先导入书籍或打开项目，再比较 OCR 候选。'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('shows EPUB/DOCX metadata and output folder controls', (
    tester,
  ) async {
    await showDesktopWorkspace(tester);
    await openTab(tester, '导出');

    expect(find.text('导出格式'), findsOneWidget);
    expect(find.text('EPUB 3'), findsOneWidget);
    expect(find.text('输出文件'), findsOneWidget);
    expect(find.text('选择导出文件夹，文件名按书名和格式生成'), findsOneWidget);
    expect(find.text('语言（BCP 47，如 zh）'), findsOneWidget);
    expect(find.text('书名（可选）'), findsOneWidget);
    expect(find.text('作者（可选）'), findsOneWidget);
    expect(find.text('文学纯文字流式重排（EPUB / MOBI / DOCX）'), findsOneWidget);
    expect(
      find.byKey(const ValueKey('apply-literature-reflow-preset')),
      findsOneWidget,
    );
    expect(find.text('严格接受校验'), findsOneWidget);
    expect(find.text('保留页眉、页脚与页码'), findsOneWidget);
    expect(find.text('开始导出'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  Future<void> expandDeveloperOptions(WidgetTester tester) async {
    final tile = find.byKey(const ValueKey('settings-developer-advanced-tile'));
    await tester.ensureVisible(tile);
    await tester.pumpAndSettle();
    await tester.tap(tile);
    await tester.pumpAndSettle();
  }

  testWidgets('provides runtime inspection and setup in settings', (
    tester,
  ) async {
    await showDesktopWorkspace(tester);
    await openTab(tester, '设置');

    // Developer options start collapsed when the backend is connected.
    expect(find.text('AI Agent 视觉校对接入 (MCP)'), findsOneWidget);
    expect(find.text('命令行工具'), findsNothing);
    await expandDeveloperOptions(tester);

    expect(find.text('命令行工具'), findsOneWidget);
    expect(
      find.byKey(const ValueKey('environment-detail-mineru')),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('environment-detail-paddleocr')),
      findsOneWidget,
    );
    expect(find.textContaining('当前无法判断可升级版本或增量大小'), findsOneWidget);
    expect(find.text('视觉模型复核'), findsOneWidget);
    expect(find.textContaining('默认关闭；未明确启用时不会发送复核裁切图。'), findsOneWidget);
    expect(find.text('配置 VLM 复核'), findsOneWidget);
    expect(find.text('运行时配置 (setup)'), findsOneWidget);
    expect(find.text('查看后端、阶段与步骤进度，或修复单个后端'), findsOneWidget);
    expect(find.text('刷新状态'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('settings offers a validated reuse entry for existing models', (
    tester,
  ) async {
    await showDesktopWorkspace(tester);
    await openTab(tester, '设置');

    final reuse = find.byKey(const ValueKey('settings-reuse-models'));
    await tester.ensureVisible(reuse);
    await tester.pumpAndSettle();
    expect(reuse, findsOneWidget);
    expect(
      tester.widget<OutlinedButton>(reuse).onPressed,
      isNotNull,
      reason: 'Reusing a folder must be possible before a download is started.',
    );
    // The entry opens the existing location dialog, which validates with the
    // CLI before anything is activated.
    await tester.tap(reuse);
    await tester.pumpAndSettle();
    // The settings tile and the dialog it opens share this title.
    expect(find.text('运行环境与模型位置'), findsWidgets);
    expect(find.text('检查目录'), findsOneWidget);
    expect(find.textContaining('先检查、再配置、最后切换'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('the library page offers one first-run action before any book', (
    tester,
  ) async {
    await showDesktopWorkspace(tester);

    expect(find.byKey(const ValueKey('first-run-onboarding')), findsOneWidget);
    // The fake runtime is ready here, so the onboarding states that and points
    // straight at the first book instead of at a setup download.
    expect(find.text('环境已就绪，导入第一本书开始'), findsOneWidget);
    expect(find.textContaining('处理可以在任何时刻中断'), findsOneWidget);
    expect(find.byKey(const ValueKey('first-run-action')), findsOneWidget);
    // The runtime is ready, so the action is already the import step.
    expect(
      tester
          .widget<FilledButton>(find.byKey(const ValueKey('first-run-action')))
          .onPressed,
      isNotNull,
    );
    // Past the journey there is still exactly one call to action.
    expect(find.byKey(const ValueKey('next-step-action')), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('settings exposes one-click backend environment provisioning', (
    tester,
  ) async {
    await showDesktopWorkspace(tester);
    await openTab(tester, '设置');
    await expandDeveloperOptions(tester);

    expect(find.text('后端环境（Python 虚拟环境）'), findsOneWidget);
    expect(find.text('选择 Python 解释器'), findsOneWidget);
    expect(find.text('选择源码目录'), findsOneWidget);
    expect(
      find.byKey(const ValueKey('provision-backend-button')),
      findsOneWidget,
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets('opens the Flutter-native runtime setup guide', (tester) async {
    await showDesktopWorkspace(tester);
    await openTab(tester, '设置');
    await expandDeveloperOptions(tester);
    await tester.ensureVisible(find.text('运行时配置 (setup)'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('运行时配置 (setup)'));
    await tester.pumpAndSettle();

    expect(find.text('首次 OCR 运行时配置'), findsOneWidget);
    expect(find.text('开始安装全部后端'), findsOneWidget);
    // Per-engine repair lives below the journey, under its own heading.
    expect(find.text('引擎状态与单独修复'), findsOneWidget);
    expect(find.text('只修复 MinerU'), findsOneWidget);
    expect(find.text('只修复 PaddleOCR'), findsOneWidget);
    expect(tester.takeException(), isNull);

    await tester.tap(find.text('稍后配置'));
    await tester.pumpAndSettle();
    expect(find.text('首次 OCR 运行时配置'), findsNothing);
  });
}

class _MemorySettingsStore extends DesktopSettingsStore {
  @override
  Future<RuntimeLocationPreferences> loadRuntimeLocations() async =>
      const RuntimeLocationPreferences();

  DesktopVlmSettings _vlmSettings = const DesktopVlmSettings();
  String _backendPython = '';
  String _backendSourcePath = '';
  String? _lastProjectStore;

  @override
  Future<String> loadCliExecutable() async =>
      DesktopSettingsStore.defaultCliExecutable;

  @override
  Future<String> loadBackendPython() async => _backendPython;

  @override
  Future<SettingsSaveResult> saveBackendPython(String pythonExecutable) async {
    _backendPython = pythonExecutable;
    return SettingsSaveResult.ok();
  }

  @override
  Future<String> loadBackendSourcePath() async => _backendSourcePath;

  @override
  Future<SettingsSaveResult> saveBackendSourcePath(String sourcePath) async {
    _backendSourcePath = sourcePath;
    return SettingsSaveResult.ok();
  }

  @override
  Future<String?> loadLastProjectStore() async => _lastProjectStore;

  @override
  Future<SettingsSaveResult> saveLastProjectStore(String storePath) async {
    final value = storePath.trim();
    _lastProjectStore = value.isEmpty ? null : value;
    return SettingsSaveResult.ok();
  }

  RecentProjects _recentProjects = RecentProjects.empty;

  @override
  Future<RecentProjects> loadRecentProjects() async => _recentProjects;

  @override
  Future<SettingsSaveResult> rememberProject(RecentProject project) async {
    _recentProjects = _recentProjects.upsert(project);
    _lastProjectStore = project.storePath;
    return SettingsSaveResult.ok();
  }

  @override
  Future<SettingsSaveResult> forgetProject(String storePath) async {
    _recentProjects = _recentProjects.remove(storePath);
    if (_lastProjectStore != null &&
        RecentProject.samePath(_lastProjectStore!, storePath)) {
      _lastProjectStore = null;
    }
    return SettingsSaveResult.ok();
  }

  @override
  Future<SettingsSaveResult> saveRecentProjects(RecentProjects recent) async {
    _recentProjects = recent;
    return SettingsSaveResult.ok();
  }

  @override
  Future<DesktopVlmSettings> loadVlmSettings() async => _vlmSettings;

  @override
  Future<SettingsSaveResult> saveVlmSettings(
    DesktopVlmSettings settings,
  ) async {
    _vlmSettings = settings;
    return SettingsSaveResult.ok();
  }
}

class _FailingSettingsStore extends _MemorySettingsStore {
  bool denied = true;
  int readCount = 0;

  @override
  Future<String> loadCliExecutable() async {
    readCount++;
    if (denied) {
      throw const FileSystemException(
        'access denied',
        '/protected/settings.json',
      );
    }
    return '/saved/scribeforge';
  }

  @override
  Future<String> loadBackendPython() async => '/saved/python';

  @override
  Future<String?> loadLastProjectStore() async => '/saved/book';
}

class _FakeCliExecutor implements ScribeForgeCliExecutor {
  @override
  Future<void> cancel() async {}

  @override
  Future<int> run({
    required String executable,
    required List<String> arguments,
    required void Function(String chunk) onOutput,
    required void Function(String chunk) onError,
  }) async {
    if (arguments.first == 'runtime-status') {
      onOutput(
        '{"schema_version":1,"runtime_root":"/fake/runtime",'
        '"runtime_root_exists":true,"uv_available":true,'
        '"hardware":{},"paths":{},"backends":{'
        '"mineru":{"state":"ready","failed_step":null,'
        '"environment_path":"/fake/mineru","environment_exists":true},'
        '"paddleocr":{"state":"ready","failed_step":null,'
        '"environment_path":"/fake/paddle","environment_exists":true}}}',
      );
      return 0;
    }
    if (arguments.first == 'runtime-discover-models') {
      onOutput(
        '{"schema_version":1,"type":"model-discovery",'
        '"searched_roots":["/fake/runtime"],"skipped":[],'
        '"candidates":[{"root":"/fake/runtime/models","kind":"managed",'
        '"sources":["runtime-layout"],"reusable":true,'
        '"backends":["mineru","paddleocr"],"mineru_path":"/fake/runtime/models/mineru",'
        '"mineru_present":true,"paddle_path":"/fake/runtime/models/paddleocr/verified",'
        '"paddle_present":true,"paddle_verified":true,"model_bytes":12884901888,'
        '"problems":[],"huggingface_cache":null,"huggingface_repositories":[]}]}',
      );
      return 0;
    }
    onError('Unexpected UI-only fake command: ${arguments.first}');
    return 2;
  }
}

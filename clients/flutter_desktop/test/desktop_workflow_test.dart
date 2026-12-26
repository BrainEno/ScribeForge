import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/recent_projects.dart';
import 'package:scribeforge_desktop/models/runtime_location.dart';
import 'package:scribeforge_desktop/screens/unified_workspace.dart';
import 'package:scribeforge_desktop/services/backend_environment.dart';
import 'package:scribeforge_desktop/services/backend_resolver.dart';
import 'package:scribeforge_desktop/services/cli_executor.dart';
import 'package:scribeforge_desktop/services/cli_runner.dart';
import 'package:scribeforge_desktop/services/desktop_file_picker.dart';
import 'package:scribeforge_desktop/services/python_locator.dart';
import 'package:scribeforge_desktop/services/settings_store.dart';
import 'package:scribeforge_desktop/services/workspace_file_system.dart';

void main() {
  Future<void> pumpUntil(
    WidgetTester tester,
    bool Function() condition, {
    required String description,
  }) async {
    for (var attempt = 0; attempt < 200; attempt++) {
      await tester.pump(const Duration(milliseconds: 50));
      if (condition()) return;
    }
    fail('Timed out waiting for $description.');
  }

  Future<_Harness> createHarness(
    WidgetTester tester, {
    List<int> processResults = const <int>[0],
    List<int> exportResults = const <int>[0],
    List<Map<String, Object?>>? reviewItems,
    bool holdProcess = false,
    bool runtimeReady = true,
    bool modelWeightsReady = false,
    Object? runtimeError,
    String processError = 'simulated fatal processing failure',
    PythonLocator? pythonLocator,
    BackendEnvironmentProvisioner? backendProvisioner,
    DesktopSettingsStore? settingsStore,
  }) async {
    late Directory root;
    await tester.runAsync(() async {
      root = await Directory.systemTemp.createTemp('scribeforge-workflow-');
    });
    addTearDown(() {
      if (root.existsSync()) root.deleteSync(recursive: true);
    });
    final source = File('${root.path}${Platform.pathSeparator}Sample.pdf');
    final exportDirectory = Directory(
      '${root.path}${Platform.pathSeparator}exports',
    );
    final sourceBytes = <int>[37, 80, 68, 70, 45, 49, 46, 55];
    source.writeAsBytesSync(sourceBytes);
    exportDirectory.createSync();
    final sourceHash = sha256.convert(sourceBytes).toString();
    final fileSystem = _FakeWorkspaceFileSystem(
      sourcePath: source.path,
      sourceBytes: sourceBytes,
    );
    final picker = _FakeDesktopFilePicker(
      files: <String?>[source.path],
      directories: <String?>[exportDirectory.path],
    );
    final cli = _FakeCliExecutor(
      sourcePath: source.path,
      sourceHash: sourceHash,
      fileSystem: fileSystem,
      processResults: processResults,
      exportResults: exportResults,
      reviewItems:
          reviewItems ?? <Map<String, Object?>>[_reviewItem(0, '鸦', '雅')],
      holdProcess: holdProcess,
      runtimeReady: runtimeReady,
      modelWeightsReady: modelWeightsReady,
      runtimeError: runtimeError,
      processError: processError,
    );

    final settings = settingsStore ?? _MemorySettingsStore();
    tester.view.physicalSize = const Size(1440, 1100);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(
      MaterialApp(
        home: UnifiedWorkspace(
          cliExecutor: cli,
          backendResolver: DesktopBackendResolver(
            fileExists: (_) async => false,
          ),
          filePicker: picker,
          settingsStore: settings,
          fileSystem: fileSystem,
          pythonLocator: pythonLocator,
          backendProvisioner: backendProvisioner,
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
    await pumpUntil(
      tester,
      () => cli.calls.any((arguments) => arguments.first == 'runtime-status'),
      description: 'the initial backend health check',
    );
    await tester.pump();
    return _Harness(
      source: source,
      picker: picker,
      cli: cli,
      settingsStore: settings,
    );
  }

  Future<void> openTab(WidgetTester tester, String title) async {
    final rail = find.byType(NavigationRail);
    await tester.tap(find.descendant(of: rail, matching: find.text(title)));
    await tester.pump();
  }

  /// Pages are long scroll views: scroll a control into view before tapping.
  Future<void> tapVisible(WidgetTester tester, Finder finder) async {
    await tester.ensureVisible(finder);
    await tester.pumpAndSettle();
    await tester.tap(finder);
    await tester.pumpAndSettle();
  }

  /// Expands the collapsed developer-options tile in Settings before
  /// interacting with low-frequency backend provisioning controls.
  Future<void> expandDeveloperOptions(WidgetTester tester) async {
    final tile = find.byKey(const ValueKey('settings-developer-advanced-tile'));
    await tester.ensureVisible(tile);
    await tester.pumpAndSettle();
    if (find
        .byKey(const ValueKey('provision-backend-button'))
        .evaluate()
        .isEmpty) {
      await tester.tap(find.text('展开环境诊断、命令行与后端源码配置'));
      await tester.pumpAndSettle();
    }
  }

  Future<void> importBook(WidgetTester tester) async {
    await openTab(tester, '书籍');
    await tester.tap(find.text('导入书籍'));
    await pumpUntil(
      tester,
      () => find.textContaining('Sample.pdf').evaluate().isNotEmpty,
      description: 'the selected source file after import',
    );
  }

  Future<void> waitForWorkflowIdle(WidgetTester tester) async {
    for (var attempt = 0; attempt < 200; attempt++) {
      await tester.pump(const Duration(milliseconds: 50));
      if (find.byType(CircularProgressIndicator).evaluate().isEmpty) {
        await tester.pump();
        return;
      }
    }
    fail('The fake-CLI workflow did not become idle within ten seconds.');
  }

  testWidgets(
    'first-run setup, import, review and EPUB export use only the desktop',
    (tester) async {
      final harness = await createHarness(tester, runtimeReady: false);
      final next = find.byKey(const ValueKey('next-step-action'));
      await tester.tap(next);
      await pumpUntil(
        tester,
        () => find.text('开始安装全部后端').evaluate().isNotEmpty,
        description: 'setup download confirmation',
      );
      expect(harness.cli.calls.where((args) => args.first == 'setup'), isEmpty);
      await tester.tap(find.text('开始安装全部后端'));
      await pumpUntil(
        tester,
        () => find.text('返回工作台').evaluate().isNotEmpty,
        description: 'the setup wizard finishes',
      );
      await tester.tap(find.text('返回工作台'));
      // A successful setup ends with a direct import offer, not a hint in the
      // queue: the client must not send a new user back to the settings page.
      await pumpUntil(
        tester,
        () => find.text('环境已就绪').evaluate().isNotEmpty,
        description: 'the post-setup import offer',
      );
      expect(find.text('去导入书籍'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('import-after-setup')));
      await pumpUntil(
        tester,
        () => find.text('开始处理').evaluate().isNotEmpty,
        description: 'import hands off to processing',
      );
      expect(
        harness.cli.calls.where((args) => args.first == 'setup'),
        hasLength(1),
      );
      expect(
        harness.cli.calls.where((args) => args.first == 'process'),
        isEmpty,
      );
      expect(find.textContaining('Sample.pdf'), findsWidgets);
      await tester.tap(find.text('开始处理'));
      await waitForWorkflowIdle(tester);

      final processCall = harness.cli.calls.singleWhere(
        (arguments) => arguments.first == 'process',
      );
      expect(processCall, contains(harness.source.path));
      expect(processCall, isNot(contains('--vlm-endpoint')));

      await openTab(tester, '复核');
      expect(find.text('第 1 页 · 第 1 组'), findsOneWidget);
      await tester.ensureVisible(find.text('填入 OCR 1'));
      await tester.tap(find.text('填入 OCR 1'));
      await tester.pump();
      expect(
        harness.cli.calls.where((arguments) => arguments.first == 'resolve'),
        isEmpty,
        reason: 'Choosing a candidate fills the editor but is not a decision.',
      );
      await tester.ensureVisible(find.text('记录人工决策'));
      await tester.tap(find.text('记录人工决策'));
      await waitForWorkflowIdle(tester);
      expect(
        harness.cli.calls.where((arguments) => arguments.first == 'resolve'),
        hasLength(1),
      );
      expect(harness.cli.lastHumanDecisionText, '鸦');
      expect(find.text('暂无待处理配对。'), findsOneWidget);
      final resolveCall = harness.cli.calls.singleWhere(
        (arguments) => arguments.first == 'resolve',
      );
      expect(resolveCall[resolveCall.indexOf('--review-token') + 1], 'v1:r0');

      // Accepted rows remain discoverable after leaving the pending queue.
      await tester.tap(find.byKey(const ValueKey('open-review-history')));
      await tester.pumpAndSettle();
      expect(find.text('复核决策历史'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('history-decision-1')));
      await tester.pumpAndSettle();
      expect(find.text('决策 #1'), findsOneWidget);
      expect(find.text('verification_run:1'), findsOneWidget);
      expect(find.text('鸦'), findsOneWidget);
      await tester.pageBack();
      await tester.pumpAndSettle();
      await tester.pageBack();
      await tester.pumpAndSettle();

      await openTab(tester, '导出');
      await tester.tap(
        find.byWidgetPredicate(
          (widget) => widget is TextField && widget.readOnly,
        ),
      );
      await tester.pump();
      await tester.tap(find.text('开始导出'));
      await waitForWorkflowIdle(tester);

      expect(
        harness.cli.calls.where((arguments) => arguments.first == 'export'),
        hasLength(1),
      );
      expect(harness.cli.lastExportPath, contains('Sample.epub'));
      expect(File(harness.cli.lastExportPath!).existsSync(), isTrue);
    },
  );

  group('project library', () {
    testWidgets('lists remembered projects newest first', (tester) async {
      final root = Directory.systemTemp.createTempSync('scribeforge-library-');
      addTearDown(() => root.deleteSync(recursive: true));
      String makeProject(String name) {
        final directory = Directory('${root.path}/$name')
          ..createSync(recursive: true);
        File('${directory.path}/project.sqlite3').writeAsBytesSync(<int>[1]);
        return directory.path;
      }

      final store = _MemorySettingsStore();
      await store.rememberProject(
        RecentProject(
          storePath: makeProject('甲.scribeforge'),
          title: '甲書',
          lastOpened: DateTime(2026, 12, 1, 9, 0),
        ),
      );
      await store.rememberProject(
        RecentProject(
          storePath: makeProject('乙.scribeforge'),
          title: '乙書',
          lastOpened: DateTime(2026, 12, 6, 9, 0),
        ),
      );

      await createHarness(tester, settingsStore: store);
      await openTab(tester, '书籍');
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('recent-projects')), findsOneWidget);
      expect(find.text('最近项目（2）'), findsOneWidget);
      expect(
        tester.getTopLeft(find.text('乙書')).dy,
        lessThan(tester.getTopLeft(find.text('甲書')).dy),
      );
    });

    testWidgets('marks a project whose folder is gone without hiding it', (
      tester,
    ) async {
      final root = Directory.systemTemp.createTempSync('scribeforge-library-');
      addTearDown(() => root.deleteSync(recursive: true));
      final live = Directory('${root.path}/live.scribeforge')
        ..createSync(recursive: true);
      File('${live.path}/project.sqlite3').writeAsBytesSync(<int>[1]);
      final vanished = Directory('${root.path}/gone.scribeforge')
        ..createSync(recursive: true);
      File('${vanished.path}/project.sqlite3').writeAsBytesSync(<int>[1]);
      vanished.deleteSync(recursive: true);

      final store = _MemorySettingsStore();
      await store.rememberProject(
        RecentProject(storePath: live.path, title: '在架'),
      );
      await store.rememberProject(
        RecentProject(storePath: vanished.path, title: '已搬走'),
      );

      await createHarness(tester, settingsStore: store);
      await openTab(tester, '书籍');
      await tester.pumpAndSettle();

      expect(find.text('已搬走'), findsOneWidget);
      expect(
        find.textContaining('项目文件夹已不存在或不是 ScribeForge 项目'),
        findsOneWidget,
      );
      // The dead row offers no working "open" action.
      final buttons = tester.widgetList<TextButton>(
        find.widgetWithText(TextButton, '打开'),
      );
      expect(buttons.where((button) => button.onPressed == null).length, 1);
    });

    testWidgets('removing an entry keeps the project on disk', (tester) async {
      final root = Directory.systemTemp.createTempSync('scribeforge-library-');
      addTearDown(() => root.deleteSync(recursive: true));
      final project = Directory('${root.path}/kept.scribeforge')
        ..createSync(recursive: true);
      File('${project.path}/project.sqlite3').writeAsBytesSync(<int>[1]);

      final store = _MemorySettingsStore();
      await store.rememberProject(
        RecentProject(storePath: project.path, title: '保留'),
      );

      await createHarness(tester, settingsStore: store);
      await openTab(tester, '书籍');
      await tester.pumpAndSettle();

      await tester.tap(find.byTooltip('从最近项目移除（不删除磁盘上的项目）'));
      await tester.pumpAndSettle();

      expect(find.text('保留'), findsNothing);
      expect((await store.loadRecentProjects()).isEmpty, isTrue);
      expect(project.existsSync(), isTrue);
      expect(File('${project.path}/project.sqlite3').existsSync(), isTrue);
    });

    testWidgets('pruning drops only entries that no longer resolve', (
      tester,
    ) async {
      final root = Directory.systemTemp.createTempSync('scribeforge-library-');
      addTearDown(() => root.deleteSync(recursive: true));
      final live = Directory('${root.path}/live.scribeforge')
        ..createSync(recursive: true);
      File('${live.path}/project.sqlite3').writeAsBytesSync(<int>[1]);
      final gone = Directory('${root.path}/gone.scribeforge')
        ..createSync(recursive: true);
      File('${gone.path}/project.sqlite3').writeAsBytesSync(<int>[1]);
      gone.deleteSync(recursive: true);

      final store = _MemorySettingsStore();
      await store.rememberProject(
        RecentProject(storePath: live.path, title: '在架'),
      );
      await store.rememberProject(
        RecentProject(storePath: gone.path, title: '已删'),
      );

      await createHarness(tester, settingsStore: store);
      await openTab(tester, '书籍');
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('prune-recent-projects')));
      await tester.pumpAndSettle();

      expect(find.text('在架'), findsOneWidget);
      expect(find.text('已删'), findsNothing);
      expect(
        (await store.loadRecentProjects()).entries.map((e) => e.title),
        <String>['在架'],
      );
    });

    testWidgets('an empty library keeps the import empty state', (
      tester,
    ) async {
      await createHarness(tester, settingsStore: _MemorySettingsStore());
      await openTab(tester, '书籍');
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('recent-projects')), findsNothing);
      expect(find.text('尚未选择书籍或打开项目。'), findsOneWidget);
    });
  });

  testWidgets(
    'a cancelled import does not invoke processing or create a project',
    (tester) async {
      final harness = await createHarness(tester);
      harness.picker.files.addFirst(null);

      await openTab(tester, '书籍');
      await tester.tap(find.text('导入书籍'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));

      expect(
        harness.cli.calls.where((args) => args.first == 'process'),
        isEmpty,
      );
      expect(harness.cli.projectCreated, isFalse);
      expect(find.text('尚未选择书籍或打开项目。'), findsOneWidget);
    },
  );

  testWidgets('a failed page run is visible and can be retried', (
    tester,
  ) async {
    final harness = await createHarness(tester, processResults: <int>[1, 0]);
    await importBook(tester);

    await tester.tap(find.text('开始处理'));
    await waitForWorkflowIdle(tester);
    expect(find.text('重试失败页面'), findsOneWidget);
    expect(find.textContaining('simulated worker failure'), findsOneWidget);

    await tester.tap(find.text('重试失败页面'));
    await waitForWorkflowIdle(tester);
    expect(find.text('开始处理'), findsOneWidget);
    expect(
      harness.cli.calls.where((args) => args.first == 'process'),
      hasLength(2),
    );
  });

  testWidgets('running processing can be cancelled and retried', (
    tester,
  ) async {
    final harness = await createHarness(tester, holdProcess: true);
    await importBook(tester);

    await tester.tap(find.text('开始处理'));
    await tester.pump();
    expect(find.text('取消处理'), findsOneWidget);
    expect(
      harness.cli.calls.where((args) => args.first == 'process').single,
      contains('--cancelable'),
    );

    await tester.tap(find.text('取消处理'));
    await pumpUntil(
      tester,
      () =>
          find.text('取消处理').evaluate().isEmpty &&
          find.text('正在取消…').evaluate().isEmpty,
      description: 'the cancelled process to exit',
    );

    expect(harness.cli.cancelRequests, 1);
    expect(find.textContaining('处理已取消'), findsOneWidget);
    expect(find.textContaining('确认任务不再运行后再重试'), findsOneWidget);
    expect(find.text('重试失败页面'), findsOneWidget);

    await tester.tap(find.text('重试失败页面'));
    await waitForWorkflowIdle(tester);
    expect(find.text('开始处理'), findsOneWidget);
    expect(
      harness.cli.calls.where((args) => args.first == 'process'),
      hasLength(2),
    );
  });

  testWidgets(
    'an export failure can be retried without reprocessing the source',
    (tester) async {
      final harness = await createHarness(tester, exportResults: <int>[2, 0]);
      await importBook(tester);
      await tester.tap(find.text('开始处理'));
      await waitForWorkflowIdle(tester);
      await openTab(tester, '复核');
      await tester.ensureVisible(find.text('填入 OCR 1'));
      await tester.tap(find.text('填入 OCR 1'));
      await tester.ensureVisible(find.text('记录人工决策'));
      await tester.tap(find.text('记录人工决策'));
      await waitForWorkflowIdle(tester);
      await openTab(tester, '导出');
      await tester.tap(
        find.byWidgetPredicate(
          (widget) => widget is TextField && widget.readOnly,
        ),
      );
      await tester.pump();

      await tester.tap(find.text('开始导出'));
      await waitForWorkflowIdle(tester);
      expect(find.textContaining('simulated export failure'), findsOneWidget);

      await tester.tap(find.text('开始导出'));
      await waitForWorkflowIdle(tester);
      expect(
        harness.cli.calls.where((args) => args.first == 'process'),
        hasLength(1),
      );
      expect(
        harness.cli.calls.where((args) => args.first == 'export'),
        hasLength(2),
      );
    },
  );

  testWidgets(
    'queue navigation, page jump and focus shortcuts do not decide items',
    (tester) async {
      final harness = await createHarness(
        tester,
        reviewItems: <Map<String, Object?>>[
          _reviewItem(0, '第一项', '候选一'),
          _reviewItem(4, '第二项', '候选二'),
        ],
      );
      await importBook(tester);
      await tester.tap(find.text('开始处理'));
      await waitForWorkflowIdle(tester);
      await openTab(tester, '复核');

      expect(find.text('第 1 页 · 第 1 组'), findsOneWidget);
      await tester.tap(find.byTooltip('下一项'));
      await tester.pump();
      expect(find.text('第 5 页 · 第 1 组'), findsOneWidget);
      await tester.tap(find.byTooltip('上一项'));
      await tester.pump();
      expect(find.text('第 1 页 · 第 1 组'), findsOneWidget);

      final pageJump = find.byKey(const ValueKey('review-page-jump'));
      await tester.enterText(pageJump, '5');
      await tester.tap(find.text('跳转'));
      await tester.pump();
      expect(find.text('第 5 页 · 第 1 组'), findsOneWidget);

      await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
      await tester.sendKeyDownEvent(LogicalKeyboardKey.keyJ);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.keyJ);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
      await tester.pump();
      expect(
        tester
            .widget<TextField>(
              find.byKey(const ValueKey('review-decision-input')),
            )
            .focusNode!
            .hasFocus,
        isTrue,
      );

      await tester.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
      await tester.sendKeyDownEvent(LogicalKeyboardKey.keyG);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.keyG);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
      await tester.pump();
      expect(tester.widget<TextField>(pageJump).focusNode!.hasFocus, isTrue);

      await tester.sendKeyDownEvent(LogicalKeyboardKey.altLeft);
      await tester.sendKeyDownEvent(LogicalKeyboardKey.arrowLeft);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.arrowLeft);
      await tester.sendKeyUpEvent(LogicalKeyboardKey.altLeft);
      await tester.pump();
      expect(find.text('第 1 页 · 第 1 组'), findsOneWidget);
      expect(
        harness.cli.calls.where((args) => args.first == 'resolve'),
        isEmpty,
      );
    },
  );

  testWidgets(
    'opens project audit and backup tools from the integrated workspace',
    (tester) async {
      await createHarness(tester);
      await openTab(tester, '项目安全');

      expect(find.byKey(const ValueKey('project-safety-page')), findsOneWidget);
      expect(find.text('项目安全中心'), findsOneWidget);
      expect(find.text('请先打开项目'), findsOneWidget);
      expect(
        tester
            .widget<FilledButton>(find.widgetWithText(FilledButton, '创建项目备份'))
            .onPressed,
        isNull,
      );
      expect(find.text('选择备份文件'), findsOneWidget);
    },
  );

  testWidgets('VLM remains off until the user enables it in settings', (
    tester,
  ) async {
    final harness = await createHarness(tester);
    await openTab(tester, '设置');
    // Both the section description and the VLM row say it stays off; pick the
    // row's own sentence so a second mention cannot make this ambiguous.
    expect(find.textContaining('未明确启用时不会发送复核裁切图'), findsOneWidget);
    await tester.ensureVisible(find.text('配置 VLM 复核'));
    await tester.pump();
    await tester.tap(find.text('配置 VLM 复核'));
    await pumpUntil(
      tester,
      () => find.text('在 OCR 时启用 VLM 复核').evaluate().isNotEmpty,
      description: 'the VLM settings dialog',
    );

    final enabledSwitch = find.ancestor(
      of: find.text('在 OCR 时启用 VLM 复核'),
      matching: find.byType(SwitchListTile),
    );
    expect(tester.widget<SwitchListTile>(enabledSwitch).value, isFalse);
    await tester.tap(find.text('在 OCR 时启用 VLM 复核'));
    await tester.enterText(
      find.widgetWithText(TextFormField, 'OpenAI 兼容接口地址'),
      'http://127.0.0.1:1234/v1',
    );
    await tester.enterText(
      find.widgetWithText(TextFormField, '视觉模型名称'),
      'fixture-vision',
    );
    await tester.tap(find.text('保存'));
    await pumpUntil(
      tester,
      () => find.text('保存').evaluate().isEmpty,
      description: 'the VLM settings dialog to close',
    );

    await importBook(tester);
    await tester.tap(find.text('开始处理'));
    await waitForWorkflowIdle(tester);
    final processCall = harness.cli.calls.singleWhere(
      (arguments) => arguments.first == 'process',
    );
    expect(processCall, contains('--vlm-endpoint'));
    expect(processCall, contains('http://127.0.0.1:1234/v1'));
    expect(processCall, contains('--vlm-model'));
    expect(processCall, contains('fixture-vision'));
  });

  testWidgets('an uninitialized runtime opens setup instead of running OCR', (
    tester,
  ) async {
    final harness = await createHarness(tester, runtimeReady: false);
    await importBook(tester);

    await openTab(tester, '处理');
    await tester.tap(find.text('开始处理'));
    await pumpUntil(
      tester,
      () => find.text('开始安装全部后端').evaluate().isNotEmpty,
      description: 'setup download confirmation',
    );
    expect(harness.cli.calls.where((args) => args.first == 'setup'), isEmpty);
    await tester.tap(find.text('开始安装全部后端'));
    await pumpUntil(
      tester,
      () => find.text('配置完成，可以开始处理书籍了').evaluate().isNotEmpty,
      description: 'explicit initialization instead of a module error',
    );

    expect(
      harness.cli.calls.where((arguments) => arguments.first == 'process'),
      isEmpty,
    );
    expect(
      harness.cli.calls.where((arguments) => arguments.first == 'setup'),
      hasLength(1),
    );
    expect(find.text('配置完成，可以开始处理书籍了'), findsOneWidget);
  });

  testWidgets(
    'source mismatch explains disabled processing and offers recovery',
    (tester) async {
      final harness = await createHarness(tester);
      harness.cli.fileSystem.addProjectStore(
        ScribeForgeCli.defaultStorePath(harness.source.path),
      );
      harness.cli.overrideSourceHash = 'different';
      await importBook(tester);
      await pumpUntil(
        tester,
        () => find.textContaining('SHA-256 不一致').evaluate().isNotEmpty,
        description: 'source mismatch explanation',
      );
      final button = tester.widget<FilledButton>(
        find.widgetWithText(FilledButton, '开始处理'),
      );
      expect(button.onPressed, isNull);
      expect(find.text('重试项目检查'), findsOneWidget);
      expect(find.text('重新关联原文件'), findsOneWidget);
      expect(
        harness.cli.calls.where((args) => args.first == 'process'),
        isEmpty,
      );
      harness.cli.overrideSourceHash = null;
      await tester.tap(find.text('重试项目检查'));
      await pumpUntil(
        tester,
        () =>
            tester
                .widget<FilledButton>(find.widgetWithText(FilledButton, '开始处理'))
                .onPressed !=
            null,
        description: 'successful source recheck',
      );
    },
  );

  testWidgets('status read failure blocks processing and can be retried', (
    tester,
  ) async {
    final harness = await createHarness(tester);
    harness.cli.fileSystem.addProjectStore(
      ScribeForgeCli.defaultStorePath(harness.source.path),
    );
    harness.cli.failStatus = true;
    await importBook(tester);
    await pumpUntil(
      tester,
      () => find.text('重试项目检查').evaluate().isNotEmpty,
      description: 'failed status guidance',
    );
    expect(find.textContaining('无法核对项目和源文件'), findsWidgets);
    expect(
      tester
          .widget<FilledButton>(find.widgetWithText(FilledButton, '开始处理'))
          .onPressed,
      isNull,
    );
    expect(harness.cli.calls.where((args) => args.first == 'process'), isEmpty);
    harness.cli.failStatus = false;
    await tester.tap(find.text('重试项目检查'));
    await pumpUntil(
      tester,
      () =>
          tester
              .widget<FilledButton>(find.widgetWithText(FilledButton, '开始处理'))
              .onPressed !=
          null,
      description: 'recovered status check',
    );
  });

  testWidgets('home sample check reports failure and clears it after refresh', (
    tester,
  ) async {
    final harness = await createHarness(tester);
    expect(find.text('尚未进行本次示例识别检查。'), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('home-runtime-health')));
    await tester.pumpAndSettle();
    expect(
      harness.cli.calls.where((args) => args.first == 'runtime-check'),
      isEmpty,
    );
    await tester.tap(find.text('开始示例检查'));
    await tester.pumpAndSettle();
    expect(find.text('MinerU：示例识别失败'), findsOneWidget);
    expect(harness.cli.calls.where((args) => args.first == 'process'), isEmpty);
    await tester.tap(find.text('关闭'));
    await tester.pumpAndSettle();
    expect(find.text('示例检查未通过：请检查或修复环境'), findsOneWidget);
    expect(find.text('本次示例检查未全部通过，请到设置查看或重新检查。'), findsOneWidget);
    await tester.tap(find.text('重新检测环境'));
    await tester.pumpAndSettle();
    expect(find.text('尚未进行本次示例识别检查。'), findsOneWidget);
  });

  testWidgets(
    'page-scoped retry needs confirmation and passes physical index',
    (tester) async {
      final harness = await createHarness(tester, processResults: [1, 0]);
      await importBook(tester);
      await tester.tap(find.text('开始处理'));
      await waitForWorkflowIdle(tester);
      final initial = harness.cli.calls
          .where((args) => args.first == 'process')
          .length;
      expect(initial, 1);
      final retry = find.byKey(const ValueKey('scoped-retry-button'));
      await tester.ensureVisible(retry);
      await tester.tap(retry);
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const ValueKey('scoped-retry-pages')),
        '1',
      );
      await tester.tap(find.text('取消'));
      await tester.pumpAndSettle();
      expect(
        harness.cli.calls.where((args) => args.first == 'process'),
        hasLength(1),
      );
      await tester.tap(retry);
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const ValueKey('scoped-retry-pages')),
        '1',
      );
      await tester.tap(find.byKey(const ValueKey('confirm-scoped-retry')));
      await waitForWorkflowIdle(tester);
      final scoped = harness.cli.calls
          .where((args) => args.first == 'process')
          .last;
      expect(scoped, containsAllInOrder(['--page-index', '0']));
      expect(find.textContaining('所选物理页续跑完成；不代表全书已完成'), findsWidgets);
    },
  );

  testWidgets(
    'project status failure after confirmation prevents scoped retry',
    (tester) async {
      final harness = await createHarness(tester, processResults: [1, 0]);
      await importBook(tester);
      await tester.tap(find.text('开始处理'));
      await waitForWorkflowIdle(tester);
      final retry = find.byKey(const ValueKey('scoped-retry-button'));
      await tester.ensureVisible(retry);
      await tester.tap(retry);
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const ValueKey('scoped-retry-pages')),
        '1',
      );
      harness.cli.failStatus = true;
      await tester.tap(find.byKey(const ValueKey('confirm-scoped-retry')));
      await tester.pumpAndSettle();
      expect(
        harness.cli.calls.where((args) => args.first == 'process'),
        hasLength(1),
      );
      expect(find.textContaining('项目或原文件状态已变化，未开始续跑'), findsWidgets);
    },
  );

  testWidgets('a missing core guides to settings without invoking process', (
    tester,
  ) async {
    final harness = await createHarness(
      tester,
      runtimeError: const ProcessException('scribeforge', <String>[]),
    );
    await importBook(tester);

    await openTab(tester, '处理');
    await tester.tap(find.text('开始处理'));
    await tester.pump();

    expect(
      harness.cli.calls.where((arguments) => arguments.first == 'process'),
      isEmpty,
    );
    expect(find.textContaining('处理核心'), findsWidgets);
    expect(find.text('设置'), findsWidgets);
  });

  testWidgets('a worker module failure offers environment repair', (
    tester,
  ) async {
    final harness = await createHarness(
      tester,
      processResults: <int>[2],
      processError:
          "ModuleNotFoundError: No module named 'scribeforge.workers'",
    );
    await importBook(tester);

    await tester.tap(find.text('开始处理'));
    await waitForWorkflowIdle(tester);

    expect(find.textContaining('OCR 运行环境'), findsWidgets);
    expect(find.textContaining('初始化环境'), findsWidgets);
    expect(
      harness.cli.calls.where((arguments) => arguments.first == 'process'),
      hasLength(1),
    );
  });

  testWidgets(
    'a recorded decision survives an app restart and export stays unblocked',
    (tester) async {
      final harness = await createHarness(tester);
      await importBook(tester);
      await tester.tap(find.text('开始处理'));
      await waitForWorkflowIdle(tester);

      // Adjudicate the only queued pair from inside the main workspace.
      await openTab(tester, '复核');
      expect(find.text('第 1 页 · 第 1 组'), findsOneWidget);
      await tester.ensureVisible(find.text('填入 OCR 1'));
      await tester.tap(find.text('填入 OCR 1'));
      await tester.ensureVisible(find.text('记录人工决策'));
      await tester.tap(find.text('记录人工决策'));
      await waitForWorkflowIdle(tester);
      expect(
        harness.cli.calls.where((arguments) => arguments.first == 'resolve'),
        hasLength(1),
      );
      expect(find.text('暂无待处理配对。'), findsOneWidget);

      // Simulate an application restart: drop the widget tree and rebuild the
      // workspace against the same on-disk project store.
      final processCall = harness.cli.calls.singleWhere(
        (arguments) => arguments.first == 'process',
      );
      final storePath = processCall[processCall.indexOf('--store') + 1];
      harness.picker.directories.addFirst(storePath);
      await tester.pumpWidget(const MaterialApp(home: SizedBox.shrink()));
      await tester.pump();
      await tester.pumpWidget(
        MaterialApp(
          home: UnifiedWorkspace(
            cliExecutor: harness.cli,
            backendResolver: DesktopBackendResolver(
              fileExists: (_) async => false,
            ),
            filePicker: harness.picker,
            settingsStore: _MemorySettingsStore(),
            fileSystem: harness.cli.fileSystem,
          ),
        ),
      );
      bool runtimeCheckedTwice() {
        return harness.cli.calls
                .where((arguments) => arguments.first == 'runtime-status')
                .length >=
            2;
      }

      var statusCallsBeforeRestart = 0;

      bool projectReopened() {
        return harness.cli.calls
                .where(
                  (arguments) =>
                      arguments.first == 'status' &&
                      arguments.contains(storePath),
                )
                .length >
            statusCallsBeforeRestart;
      }

      await pumpUntil(
        tester,
        runtimeCheckedTwice,
        description: 'the restarted app backend health check',
      );
      statusCallsBeforeRestart = harness.cli.calls
          .where((arguments) => arguments.first == 'status')
          .length;

      await openTab(tester, '书籍');
      await tester.tap(find.text('打开项目文件夹'));
      await pumpUntil(
        tester,
        projectReopened,
        description: 'the restarted app to reopen the project store',
      );
      await waitForWorkflowIdle(tester);

      // The persisted decision keeps the queue empty after the restart.
      await openTab(tester, '复核');
      await pumpUntil(
        tester,
        () => find.text('暂无待处理配对。').evaluate().isNotEmpty,
        description: 'the restarted review queue to settle',
      );
      expect(
        harness.cli.calls.where((arguments) => arguments.first == 'resolve'),
        hasLength(1),
        reason: 'a restart must neither lose nor re-record the decision',
      );
    },
  );

  testWidgets(
    'one-click backend setup auto-detects Python and shows Chinese guidance '
    'when none is installed',
    (tester) async {
      final harness = await createHarness(
        tester,
        pythonLocator: PythonLocator(
          operatingSystem: 'linux',
          probe: (executable, arguments) async => null,
        ),
      );
      await openTab(tester, '设置');
      await expandDeveloperOptions(tester);
      await tapVisible(
        tester,
        find.byKey(const ValueKey('provision-backend-button')),
      );
      await pumpUntil(
        tester,
        () => find.text('未检测到 Python 3').evaluate().isNotEmpty,
        description: 'the Chinese no-Python guidance dialog',
      );
      expect(find.textContaining('请安装 Python 3.10'), findsOneWidget);
      // Nothing was provisioned or invoked behind the user's back.
      expect(
        harness.cli.calls.where((arguments) => arguments.first == 'setup'),
        isEmpty,
      );
      await tester.tap(find.text('知道了'));
      await tester.pumpAndSettle();
      expect(find.text('未检测到 Python 3'), findsNothing);
    },
  );

  testWidgets('source provisioning hands off to the native OCR wizard', (
    tester,
  ) async {
    final commands = <List<String>>[];
    final harness = await createHarness(
      tester,
      runtimeReady: false,
      pythonLocator: PythonLocator(
        operatingSystem: 'windows',
        probe: (_, arguments) async =>
            arguments.contains('--version') ? 'Python 3.12.0' : 'ok',
      ),
      backendProvisioner: BackendEnvironmentProvisioner(
        fileExists: (_) async => true,
        readFile: (_) async => 'name = "scribeforge"',
        runProcess: (executable, arguments, {onOutput}) async {
          commands.add([executable, ...arguments]);
          return 0;
        },
      ),
    );
    await openTab(tester, '设置');
    await expandDeveloperOptions(tester);
    await tapVisible(
      tester,
      find.byKey(const ValueKey('provision-backend-button')),
    );
    await pumpUntil(
      tester,
      () => find.text('开始安装全部后端').evaluate().isNotEmpty,
      description: 'native OCR setup after Python provisioning',
    );
    expect(harness.cli.calls.where((args) => args.first == 'setup'), isEmpty);
    await tester.tap(find.text('开始安装全部后端'));
    await pumpUntil(
      tester,
      () => find.text('返回工作台').evaluate().isNotEmpty,
      description: 'native OCR setup after Python provisioning',
    );
    final setup = harness.cli.calls.singleWhere(
      (args) => args.first == 'setup',
    );
    expect(setup, containsAll(['--json', '--cancelable']));
    expect(commands.first.take(3), ['py', '-3', '-c']);
    expect(commands.last.last, '--help');
    expect(await harness.settingsStore.loadBackendPython(), isEmpty);
    await tester.tap(find.text('返回工作台'));
    await pumpUntil(
      tester,
      () => find.text('环境已就绪').evaluate().isNotEmpty,
      description: 'the post-setup import offer',
    );
    await tester.tap(find.text('稍后再说'));
    await tester.pump();
    await pumpUntil(
      tester,
      () =>
          find.byKey(const ValueKey('first-run-action')).evaluate().isNotEmpty,
      description: 'the library keeps one clear first action',
    );
  });

  testWidgets(
    'models already on disk turn the wizard into a no-download setup',
    (tester) async {
      final harness = await createHarness(
        tester,
        runtimeReady: false,
        modelWeightsReady: true,
      );
      await tester.tap(find.byKey(const ValueKey('next-step-action')));
      await pumpUntil(
        tester,
        () => find.text('开始安装全部后端').evaluate().isNotEmpty,
        description: 'setup confirmation',
      );

      // The journey says it up front, before anything is downloaded.
      expect(find.textContaining('已在本机，可复用'), findsOneWidget);
      expect(find.byKey(const ValueKey('model-reuse-card')), findsOneWidget);
      expect(find.text('MinerU 模型已在本机'), findsOneWidget);
      expect(find.text('PaddleOCR 模型已在本机'), findsOneWidget);
      // The disk budget still applies to dependencies, but the user is not
      // asked to download weights they already have.
      expect(find.textContaining('不会再次下载'), findsWidgets);
      expect(harness.cli.calls.where((args) => args.first == 'setup'), isEmpty);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('the next-step banner walks review then export after import', (
    tester,
  ) async {
    await createHarness(tester);
    String banner() {
      final key = find.byKey(const ValueKey('next-step-message'));
      return tester.widget<Text>(key).data!;
    }

    // Fresh app: nothing imported yet.
    expect(banner(), contains('导入一本'));

    await importBook(tester);
    await waitForWorkflowIdle(tester);

    // A source is selected but no project status yet: go process first.
    expect(banner(), contains('去处理'));
    await tester.tap(find.byKey(const ValueKey('next-step-action')));
    await tester.pump();
    expect(find.text('开始处理'), findsOneWidget);
    await tester.tap(find.text('开始处理'));
    await waitForWorkflowIdle(tester);

    // The fake backend now reports OCR done with one queued review.
    expect(banner(), contains('1 项'));
    await tester.tap(find.byKey(const ValueKey('next-step-action')));
    await tester.pump();
    expect(find.text('记录人工决策'), findsOneWidget);

    await tester.ensureVisible(find.text('填入 OCR 1'));
    await tester.tap(find.text('填入 OCR 1'));
    await tester.ensureVisible(find.text('记录人工决策'));
    await tester.tap(find.text('记录人工决策'));
    await waitForWorkflowIdle(tester);
    expect(banner(), contains('导出'));
    await tester.tap(find.byKey(const ValueKey('next-step-action')));
    await tester.pump();
    expect(find.text('导出格式'), findsOneWidget);
  });

  testWidgets(
    'the next-step banner offers one-click init when the runtime is missing',
    (tester) async {
      await createHarness(tester, runtimeReady: false);
      String banner() {
        final key = find.byKey(const ValueKey('next-step-message'));
        return tester.widget<Text>(key).data!;
      }

      expect(banner(), contains('初始化'));
      await tester.tap(find.byKey(const ValueKey('next-step-action')));
      await pumpUntil(
        tester,
        () => find.text('首次 OCR 运行时配置').evaluate().isNotEmpty,
        description: 'the runtime setup dialog opened from the banner',
      );
    },
  );

  testWidgets('a remembered project offers one-click resume on a cold start', (
    tester,
  ) async {
    final settings = _MemorySettingsStore();
    await settings.saveLastProjectStore('/fake/store');
    final harness = await createHarness(tester, settingsStore: settings);
    harness.cli.fileSystem.addProjectStore('/fake/store');
    String banner() {
      final key = find.byKey(const ValueKey('next-step-message'));
      return tester.widget<Text>(key).data!;
    }

    await pumpUntil(
      tester,
      () =>
          find.byKey(const ValueKey('next-step-message')).evaluate().isNotEmpty,
      description: 'the next-step banner to appear',
    );
    expect(banner(), contains('一键继续'));

    await tester.tap(find.byKey(const ValueKey('next-step-action')));
    await pumpUntil(
      tester,
      () => harness.cli.calls.any(
        (arguments) =>
            arguments.first == 'status' &&
            arguments
                .map((argument) => argument.replaceAll('\\', '/'))
                .contains('/fake/store'),
      ),
      description: 'the remembered project store to be reopened',
    );
    await waitForWorkflowIdle(tester);
    // The project is open now, routed straight to the review queue (no process).
    expect(banner(), contains('1 项'));
    expect(find.text('记录人工决策'), findsOneWidget);
    expect(
      harness.cli.calls.where((arguments) => arguments.first == 'process'),
      isEmpty,
    );
    expect(
      harness.cli.calls.where((arguments) => arguments.first == 'status'),
      hasLength(1),
    );
  });

  testWidgets(
    'resuming an unfinished project opens Process and auto-runs checkpoint',
    (tester) async {
      final settings = _MemorySettingsStore();
      await settings.saveLastProjectStore('/fake/store');
      final harness = await createHarness(tester, settingsStore: settings);
      harness.cli.fileSystem.addProjectStore('/fake/store');
      harness.cli._partialFailure = true;

      await pumpUntil(
        tester,
        () => find
            .byKey(const ValueKey('next-step-message'))
            .evaluate()
            .isNotEmpty,
        description: 'the next-step banner to appear',
      );
      await tester.tap(find.byKey(const ValueKey('next-step-action')));
      await pumpUntil(
        tester,
        () =>
            harness.cli.calls.any((arguments) => arguments.first == 'process'),
        description: 'resume to auto-start unfinished checkpoint processing',
      );
      await waitForWorkflowIdle(tester);
      expect(find.text('导入并处理书籍'), findsOneWidget);
    },
  );

  testWidgets(
    'resuming a missing project store surfaces an error and forgets it',
    (tester) async {
      final settings = _MemorySettingsStore();
      await settings.saveLastProjectStore('/fake/missing-store');
      await createHarness(tester, settingsStore: settings);

      await pumpUntil(
        tester,
        () => find
            .byKey(const ValueKey('next-step-message'))
            .evaluate()
            .isNotEmpty,
        description: 'the next-step banner to appear',
      );
      await tester.tap(find.byKey(const ValueKey('next-step-action')));
      await waitForWorkflowIdle(tester);

      expect(find.textContaining('找不到上次的项目数据库'), findsOneWidget);
      expect(await settings.loadLastProjectStore(), isNull);
    },
  );

  testWidgets(
    'importing a book remembers its project store for the next launch',
    (tester) async {
      final settings = _MemorySettingsStore();
      final harness = await createHarness(tester, settingsStore: settings);
      expect(await settings.loadLastProjectStore(), isNull);

      await importBook(tester);
      await waitForWorkflowIdle(tester);
      expect(
        await settings.loadLastProjectStore(),
        ScribeForgeCli.defaultStorePath(harness.source.path),
      );
    },
  );

  testWidgets('the app bar help button opens the Chinese help dialog', (
    tester,
  ) async {
    await createHarness(tester);
    await tester.tap(find.byKey(const ValueKey('help-button')));
    await tester.pumpAndSettle();
    expect(find.text('使用帮助'), findsOneWidget);
    expect(find.textContaining('Alt+←/→'), findsOneWidget);
    expect(find.textContaining('Ctrl+Enter 记录人工决策'), findsOneWidget);
    await tester.tap(find.text('知道了'));
    await tester.pumpAndSettle();
    expect(find.text('使用帮助'), findsNothing);
  });
}

Map<String, Object?> _reviewItem(
  int pageIndex,
  String primary,
  String secondary,
) => <String, Object?>{
  'page_index': pageIndex,
  'pair_index': 0,
  'review_token': 'v${pageIndex + 1}:r0',
  'score': 0.8,
  'reasons': <String>['text_disagreement'],
  'primary_text': primary,
  'secondary_text': secondary,
  'vlm_text': null,
  'vlm_uncertain': false,
  'crop_path': null,
  'source_image_path': '',
};

class _Harness {
  const _Harness({
    required this.source,
    required this.picker,
    required this.cli,
    required this.settingsStore,
  });

  final File source;
  final _FakeDesktopFilePicker picker;
  final _FakeCliExecutor cli;
  final DesktopSettingsStore settingsStore;
}

class _MemorySettingsStore extends DesktopSettingsStore {
  _MemorySettingsStore() : super();

  @override
  Future<RuntimeLocationPreferences> loadRuntimeLocations() async =>
      const RuntimeLocationPreferences();

  String _cliExecutable = DesktopSettingsStore.defaultCliExecutable;
  DesktopVlmSettings _vlmSettings = const DesktopVlmSettings();
  String _backendPython = '';
  String _backendSourcePath = '';
  String? _lastProjectStore;

  @override
  Future<String> loadCliExecutable() async => _cliExecutable;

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
  Future<SettingsSaveResult> saveCliExecutable(String executable) async {
    _cliExecutable = executable;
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

class _FakeWorkspaceFileSystem implements WorkspaceFileSystem {
  _FakeWorkspaceFileSystem({
    required this.sourcePath,
    required List<int> sourceBytes,
  }) : sourceBytes = List<int>.unmodifiable(sourceBytes),
       _existingFiles = <String>{sourcePath};

  final String sourcePath;
  final List<int> sourceBytes;
  final Set<String> _existingFiles;

  void addProjectStore(String storePath) {
    // Mirror the app's joinPath so the fake matches on every platform.
    _existingFiles.add(ScribeForgeCli.joinPath(storePath, 'project.sqlite3'));
  }

  @override
  Future<bool> fileExists(String path) async => _existingFiles.contains(path);

  @override
  Future<bool> directoryExists(String path) async => false;

  @override
  Future<WorkspaceFileMetadata?> stat(String path) async {
    if (path != sourcePath) return null;
    return WorkspaceFileMetadata(
      size: sourceBytes.length,
      modifiedMilliseconds: 1,
    );
  }

  @override
  Stream<List<int>> openRead(String path) {
    if (path != sourcePath) {
      return Stream<List<int>>.error(
        FileSystemException('Unknown fake file', path),
      );
    }
    return Stream<List<int>>.value(sourceBytes);
  }
}

class _FakeDesktopFilePicker implements DesktopFilePicker {
  _FakeDesktopFilePicker({
    required List<String?> files,
    required List<String?> directories,
  }) : files = Queue<String?>.from(files),
       directories = Queue<String?>.from(directories);

  final Queue<String?> files;
  final Queue<String?> directories;

  @override
  Future<String?> pickFile({
    String? dialogTitle,
    required List<String> allowedExtensions,
  }) async => files.isEmpty ? null : files.removeFirst();

  @override
  Future<String?> getDirectoryPath({String? dialogTitle}) async =>
      directories.isEmpty ? null : directories.removeFirst();
}

class _FakeCliExecutor implements ScribeForgeCliExecutor {
  _FakeCliExecutor({
    required this.sourcePath,
    required this.sourceHash,
    required this.fileSystem,
    required List<int> processResults,
    required List<int> exportResults,
    required this.reviewItems,
    required bool holdProcess,
    required this.runtimeReady,
    required this.runtimeError,
    required this.processError,
    this.modelWeightsReady = false,
  }) : _processResults = Queue<int>.from(processResults),
       _exportResults = Queue<int>.from(exportResults),
       _holdNextProcess = holdProcess;

  final String sourcePath;
  final String sourceHash;
  final _FakeWorkspaceFileSystem fileSystem;
  final Queue<int> _processResults;
  final Queue<int> _exportResults;
  final List<Map<String, Object?>> reviewItems;
  bool runtimeReady;

  /// Weights already on disk while the environments are still missing: the
  /// state a user lands in when they decline a second download.
  bool modelWeightsReady;
  final Object? runtimeError;
  final String processError;
  bool _holdNextProcess;
  Completer<int>? _pendingProcess;
  int cancelRequests = 0;
  final List<List<String>> calls = <List<String>>[];
  final Set<String> _resolved = <String>{};
  bool projectCreated = false;
  bool failStatus = false;
  String? overrideSourceHash;
  bool _partialFailure = false;
  String? lastHumanDecisionText;
  String? lastExportPath;

  @override
  Future<void> cancel() async {
    cancelRequests++;
    final pending = _pendingProcess;
    if (pending != null && !pending.isCompleted) pending.complete(130);
  }

  @override
  Future<int> run({
    required String executable,
    required List<String> arguments,
    required void Function(String chunk) onOutput,
    required void Function(String chunk) onError,
  }) async {
    final args = List<String>.unmodifiable(arguments);
    calls.add(args);
    switch (args.first) {
      case 'runtime-status':
        final error = runtimeError;
        if (error != null) throw error;
        // Mirrors the real command: the `models` block only appears when the
        // runtime has a managed model directory, so the UI's reuse logic sees
        // the same shape as production.
        final modelsPresent = runtimeReady || modelWeightsReady;
        onOutput(
          jsonEncode(<String, Object?>{
            'schema_version': 1,
            'runtime_root': '/tmp/scribeforge-runtime',
            'runtime_root_exists': true,
            'uv_available': true,
            'hardware': <String, Object?>{},
            'paths': <String, Object?>{},
            'backends': <String, Object?>{
              for (final name in const <String>['mineru', 'paddleocr'])
                name: <String, Object?>{
                  'state': runtimeReady ? 'ready' : 'missing',
                  'failed_step': null,
                  'environment_path': '/tmp/scribeforge-runtime/$name',
                  'environment_exists': runtimeReady,
                },
            },
            if (modelsPresent)
              'models': <String, Object?>{
                'models_root': '/tmp/scribeforge-runtime/models',
                'models_root_exists': true,
                'mineru': <String, Object?>{
                  'present': true,
                  'path': '/tmp/scribeforge-runtime/models/mineru',
                  'bytes': 4294967296,
                },
                'paddleocr': <String, Object?>{
                  'present': true,
                  'verified': true,
                  'path': '/tmp/scribeforge-runtime/models/paddleocr/verified',
                  'bytes': 15461882,
                  'problems': <String>[],
                },
                'huggingface_cache': <String, Object?>{
                  'present': false,
                  'path': null,
                  'repositories': <String>[],
                },
                'downloaded_backends': modelsPresent
                    ? <String>['mineru', 'paddleocr']
                    : <String>[],
              },
          }),
        );
        return 0;
      case 'runtime-discover-models':
        onOutput(
          jsonEncode(<String, Object?>{
            'schema_version': 1,
            'type': 'model-discovery',
            'searched_roots': <String>['/tmp/scribeforge-runtime'],
            'candidates': <Object?>[],
            'skipped': <Object?>[],
          }),
        );
        return 0;
      case 'runtime-check':
        onOutput('{"schema_version":1,"type":"progress","backend":"mineru"}\n');
        onOutput(
          '{"schema_version":1,"type":"result","success":false,"cancelled":false,"results":['
          '{"backend":"mineru","state":"failed","detail":"fixture failure"},'
          '{"backend":"paddleocr","state":"passed","detail":null}]}\n',
        );
        return 1;
      case 'setup':
        runtimeReady = true;
        modelWeightsReady = true;
        onOutput(
          '{"schema_version":1,"type":"result","action":"install",'
          '"success":true,"message":null,"backends":{'
          '"mineru":{"state":"ready","failed_step":null},'
          '"paddleocr":{"state":"ready","failed_step":null}}}',
        );
        return 0;
      case 'process':
        final storePath = args[args.indexOf('--store') + 1];
        if (_holdNextProcess) {
          _holdNextProcess = false;
          fileSystem.addProjectStore(storePath);
          projectCreated = true;
          _pendingProcess = Completer<int>();
          onOutput('processing started');
          final result = await _pendingProcess!.future;
          _partialFailure = result == 1 || result == 130;
          onOutput(result == 130 ? 'processing cancelled' : 'processed');
          return result;
        }
        final result = _processResults.isEmpty
            ? 0
            : _processResults.removeFirst();
        if (result == 2) {
          onError(processError);
          return result;
        }
        fileSystem.addProjectStore(storePath);
        projectCreated = true;
        _partialFailure = result == 1 || result == 130;
        onOutput(result == 130 ? 'processing cancelled' : 'processed');
        return result;
      case 'status':
        if (failStatus) {
          onError('fixture status error');
          return 2;
        }
        onOutput(jsonEncode(_statusPayload()));
        return 0;
      case 'review':
        onOutput(jsonEncode(_reviewPayload()));
        return 0;
      case 'review-history':
        onOutput(
          jsonEncode(<String, Object?>{
            'schema_version': 1,
            'project_id': 1,
            'project_title': 'Sample',
            'snapshot_id': 1,
            'next_before_id': null,
            'decisions': <Map<String, Object?>>[
              <String, Object?>{
                'id': 1,
                'page_index': 0,
                'pair_index': 0,
                'actor': 'human',
                'created_at': '2026-11-20 00:00:00',
                'text': lastHumanDecisionText,
                'text_truncated': false,
                'evidence_refs': <String>['verification_run:1'],
                'citation_invalid': false,
                'verification_id': 1,
                'current_verification_id': 1,
                'binding': 'current',
                'latest_for_pair': true,
                'previous_decision_id': null,
                'risk_score': 0.8,
                'risk_reasons': <String>['text_disagreement'],
              },
            ],
          }),
        );
        return 0;
      case 'resolve':
        final page = args[args.indexOf('--page') + 1];
        final pair = args[args.indexOf('--pair') + 1];
        _resolved.add('$page-$pair');
        lastHumanDecisionText = args[args.indexOf('--text') + 1];
        onOutput('human decision recorded');
        return 0;
      case 'export':
        final result = _exportResults.isEmpty
            ? 0
            : _exportResults.removeFirst();
        final outputPath = args[args.indexOf('--out') + 1];
        lastExportPath = outputPath;
        if (result != 0) {
          onError('simulated export failure');
          return result;
        }
        File(outputPath).parent.createSync(recursive: true);
        File(outputPath).writeAsStringSync('fake exported book');
        onOutput('exported');
        return 0;
      default:
        onError('unexpected fake CLI command: ${args.first}');
        return 2;
    }
  }

  Map<String, Object?> _statusPayload() => <String, Object?>{
    'schema_version': 1,
    'store': '/fake/store',
    'projects': <Map<String, Object?>>[
      <String, Object?>{
        'id': 1,
        'title': 'Sample',
        'source_uri': sourcePath,
        'source_sha256': overrideSourceHash ?? sourceHash,
        'pages_total': 1,
        'source_pages_total': 1,
        'import_state': 'succeeded',
        'pages_with_both_ocr_success': _partialFailure ? 0 : 1,
        'review_queued': _pendingReviewItems.length,
        'job_counts': <String, int>{
          'pending': _partialFailure ? 1 : 0,
          'running': 0,
          'succeeded': _partialFailure ? 4 : 5,
          'failed': _partialFailure ? 1 : 0,
        },
        'failed_jobs': _partialFailure
            ? <Map<String, Object?>>[
                <String, Object?>{
                  'stage': 'primary_ocr',
                  'page_index': 0,
                  'attempts': 1,
                  'last_error': 'simulated worker failure',
                },
              ]
            : <Map<String, Object?>>[],
        'active_jobs': <Map<String, Object?>>[],
      },
    ],
  };

  Map<String, Object?> _reviewPayload() => <String, Object?>{
    'schema_version': 1,
    'store': '/fake/store',
    'projects': <Map<String, Object?>>[
      <String, Object?>{
        'id': 1,
        'title': 'Sample',
        'source_uri': sourcePath,
        'items': _pendingReviewItems
            .map(
              (item) => <String, Object?>{
                ...item,
                'source_image_path': sourcePath,
              },
            )
            .toList(growable: false),
      },
    ],
  };

  List<Map<String, Object?>> get _pendingReviewItems => reviewItems
      .where(
        (item) =>
            !_resolved.contains('${item['page_index']}-${item['pair_index']}'),
      )
      .toList(growable: false);
}

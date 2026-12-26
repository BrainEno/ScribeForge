import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:scribeforge_desktop/models/export_studio.dart';
import 'package:scribeforge_desktop/models/recent_projects.dart';
import 'package:scribeforge_desktop/models/review_history.dart';
import 'package:scribeforge_desktop/models/review_queue.dart';
import 'package:scribeforge_desktop/models/runtime_location.dart';
import 'package:scribeforge_desktop/screens/export/export_studio_panel.dart';
import 'package:scribeforge_desktop/screens/review/review_history_screen.dart';
import 'package:scribeforge_desktop/screens/review/review_workspace_page.dart';
import 'package:scribeforge_desktop/screens/unified_workspace.dart';
import 'package:scribeforge_desktop/services/backend_resolver.dart';
import 'package:scribeforge_desktop/services/cli_executor.dart';
import 'package:scribeforge_desktop/services/review_history_service.dart';
import 'package:scribeforge_desktop/services/settings_store.dart';

class _PaginatedFakeHistoryService extends ReviewHistoryService {
  _PaginatedFakeHistoryService(this._allRecords, {this.pageSize = 10})
    : super(
        executor: _NoopExecutor(),
        executable: 'scribeforge',
        storePath: '/tmp/book.scribeforge',
        projectId: 1,
      );

  final List<ReviewHistoryRecord> _allRecords;
  final int pageSize;
  static const int _defaultSnapshotId = 1000;
  int listCalls = 0;

  @override
  Future<ReviewHistoryBatch> list({
    ReviewHistoryFilter filter = const ReviewHistoryFilter(),
    int? snapshotId,
    int? beforeId,
  }) async {
    listCalls++;
    final ordered = List<ReviewHistoryRecord>.of(_allRecords)
      ..sort((a, b) => b.id.compareTo(a.id));
    final filtered = ordered.where((r) {
      if (filter.actor != null && r.actor != filter.actor!.value) return false;
      if (filter.pageIndex != null && r.pageIndex != filter.pageIndex) {
        return false;
      }
      if (filter.pairIndex != null && r.pairIndex != filter.pairIndex) {
        return false;
      }
      if (beforeId != null && r.id >= beforeId) return false;
      return true;
    }).toList();

    final page = filtered.take(pageSize).toList();
    final hasMore = filtered.length > pageSize;
    return ReviewHistoryBatch(
      projectId: 1,
      projectTitle: 'V.',
      snapshotId: snapshotId ?? _defaultSnapshotId,
      nextBeforeId: hasMore ? page.last.id : null,
      records: page,
    );
  }
}

class _NoopExecutor implements ScribeForgeCliExecutor {
  @override
  Future<int> run({
    required String executable,
    required List<String> arguments,
    required void Function(String chunk) onOutput,
    required void Function(String chunk) onError,
  }) async => 0;

  @override
  Future<void> cancel() async {}
}

class _DynamicRuntimeExecutor implements ScribeForgeCliExecutor {
  bool failRuntimeStatus = false;

  static const String _healthyJson = '''
{
  "schema_version": 1,
  "runtime_root": "/fake/runtime",
  "runtime_root_exists": true,
  "uv_available": true,
  "hardware": {"os": "linux", "architecture": "x86_64"},
  "paths": {},
  "backends": {
    "mineru": {"state": "ready", "failed_step": null, "environment_path": "/fake/mineru", "environment_exists": true, "optional": false},
    "paddleocr": {"state": "ready", "failed_step": null, "environment_path": "/fake/paddle", "environment_exists": true, "optional": false}
  }
}
''';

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
      if (failRuntimeStatus) {
        onError('backend disconnected simulated');
        return 1;
      }
      onOutput(_healthyJson);
      return 0;
    }
    return 0;
  }
}

class _MemorySettingsStore extends DesktopSettingsStore {
  @override
  Future<RuntimeLocationPreferences> loadRuntimeLocations() async =>
      const RuntimeLocationPreferences();

  @override
  Future<String> loadCliExecutable() async =>
      DesktopSettingsStore.defaultCliExecutable;

  @override
  Future<SettingsSaveResult> saveCliExecutable(String executable) async =>
      SettingsSaveResult.ok();

  @override
  Future<String> loadBackendPython() async => '';

  @override
  Future<SettingsSaveResult> saveBackendPython(String python) async =>
      SettingsSaveResult.ok();

  @override
  Future<String> loadBackendSourcePath() async => '';

  @override
  Future<SettingsSaveResult> saveBackendSourcePath(String sourcePath) async =>
      SettingsSaveResult.ok();

  @override
  Future<String?> loadLastProjectStore() async => null;

  @override
  Future<SettingsSaveResult> saveLastProjectStore(String storePath) async =>
      SettingsSaveResult.ok();

  @override
  Future<RecentProjects> loadRecentProjects() async => RecentProjects.empty;

  @override
  Future<SettingsSaveResult> rememberProject(RecentProject project) async =>
      SettingsSaveResult.ok();

  @override
  Future<SettingsSaveResult> forgetProject(String storePath) async =>
      SettingsSaveResult.ok();

  @override
  Future<SettingsSaveResult> saveRecentProjects(RecentProjects recent) async =>
      SettingsSaveResult.ok();

  @override
  Future<DesktopVlmSettings> loadVlmSettings() async =>
      const DesktopVlmSettings();

  @override
  Future<SettingsSaveResult> saveVlmSettings(
    DesktopVlmSettings settings,
  ) async => SettingsSaveResult.ok();
}

ReviewHistoryRecord _makeRecord({
  required int id,
  required String actor,
  required List<String> refs,
}) => ReviewHistoryRecord(
  id: id,
  pageIndex: id,
  pairIndex: 0,
  actor: actor,
  createdAt: '2026-12-26T10:00:00Z',
  text: '校对正文第 $id 行。',
  textTruncated: false,
  evidenceRefs: refs,
  citationInvalid: false,
  verificationId: 1,
  currentVerificationId: 1,
  binding: ReviewHistoryBinding.current,
  latestForPair: true,
  previousDecisionId: null,
  riskScore: 0.4,
  riskReasons: const <String>['text_disagreement'],
);

ReviewQueueItem _makeQueueItem(int pageIndex, int pairIndex) => ReviewQueueItem(
  projectId: 1,
  projectTitle: 'V.',
  pageIndex: pageIndex,
  pairIndex: pairIndex,
  score: 0.6,
  reasons: const <String>['text_disagreement'],
  primaryText: '原文 $pageIndex-$pairIndex',
  secondaryText: '候选 $pageIndex-$pairIndex',
  vlmText: null,
  vlmUncertain: false,
  cropPath: null,
  sourceImagePath: '',
  furnitureReason: null,
  reviewToken: 'tok-$pageIndex-$pairIndex',
);

void main() {
  // =========================================================================
  // Section 1: Agent Real-Time Progress Watch (Concurrency & Lifecycle)
  // =========================================================================
  group('ReviewWorkspacePage agent progress watch', () {
    testWidgets('polls every 5s, stops when toggled off, and tracks delta', (
      tester,
    ) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      var refreshCount = 0;
      final focusNode = FocusNode();
      addTearDown(focusNode.dispose);
      final controllers = <TextEditingController>[];
      addTearDown(() {
        for (final c in controllers) {
          c.dispose();
        }
      });

      final queueNotifier = ValueNotifier<List<ReviewQueueItem>>(
        <ReviewQueueItem>[_makeQueueItem(0, 1), _makeQueueItem(0, 2)],
      );
      addTearDown(queueNotifier.dispose);

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: ValueListenableBuilder<List<ReviewQueueItem>>(
              valueListenable: queueNotifier,
              builder: (_, queue, _) => ReviewWorkspacePage(
                storePath: '/tmp/v.scribeforge',
                projectId: 1,
                queue: queue,
                selectedIndex: 0,
                busy: false,
                loading: false,
                includePageFurniture: false,
                decisionFocusNode: focusNode,
                controllerFor: (_) {
                  final c = TextEditingController();
                  controllers.add(c);
                  return c;
                },
                onRecord: (_, _) async {},
                onRefresh: () async {
                  refreshCount++;
                },
                onSelect: (_) {},
                onIncludePageFurniture: (_) {},
                onOpenMcpSetup: () {},
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(
        find.byKey(const ValueKey('review-watch-agent-progress')),
      );
      await tester.pump();
      expect(
        find.byKey(const ValueKey('review-agent-watch-banner')),
        findsOneWidget,
      );

      await tester.pump(const Duration(seconds: 5));
      expect(refreshCount, 1);

      // Simultaneous removal of item (0,1) and addition of items (1,0) & (1,1):
      // must report 1 resolved, 2 added, 3 remaining (never miscount additions).
      queueNotifier.value = <ReviewQueueItem>[
        _makeQueueItem(0, 2),
        _makeQueueItem(1, 0),
        _makeQueueItem(1, 1),
      ];
      await tester.pump();
      expect(find.textContaining('已处理 1 条，新增 2 条，剩余 3 条'), findsOneWidget);

      // Toggle off -> cancels timer, no further refreshes after 10s.
      await tester.tap(
        find.byKey(const ValueKey('review-watch-agent-progress')),
      );
      await tester.pump();
      expect(
        find.byKey(const ValueKey('review-agent-watch-banner')),
        findsNothing,
      );
      await tester.pump(const Duration(seconds: 10));
      expect(refreshCount, 1);
    });

    testWidgets(
      'prevents overlapping requests when refresh exceeds 5s and blocks concurrent manual refresh',
      (tester) async {
        tester.view.physicalSize = const Size(1280, 900);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final focusNode = FocusNode();
        addTearDown(focusNode.dispose);
        final controllers = <TextEditingController>[];
        addTearDown(() {
          for (final c in controllers) {
            c.dispose();
          }
        });

        var refreshCount = 0;
        Completer<void>? inFlight;

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: ReviewWorkspacePage(
                storePath: '/tmp/v.scribeforge',
                projectId: 1,
                queue: <ReviewQueueItem>[_makeQueueItem(0, 1)],
                selectedIndex: 0,
                busy: false,
                loading: false,
                includePageFurniture: false,
                decisionFocusNode: focusNode,
                controllerFor: (_) {
                  final c = TextEditingController();
                  controllers.add(c);
                  return c;
                },
                onRecord: (_, _) async {},
                onRefresh: () {
                  refreshCount++;
                  inFlight = Completer<void>();
                  return inFlight!.future;
                },
                onSelect: (_) {},
                onIncludePageFurniture: (_) {},
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        // Start manual refresh first.
        await tester.tap(find.byKey(const ValueKey('review-manual-refresh')));
        await tester.pump();
        expect(refreshCount, 1);

        // Enable watch while manual refresh is still running, advance 12s:
        // must NOT overlap!
        await tester.tap(
          find.byKey(const ValueKey('review-watch-agent-progress')),
        );
        await tester.pump();
        await tester.pump(const Duration(seconds: 12));
        expect(refreshCount, 1);

        // Complete the slow refresh, then advance 5s -> next tick runs cleanly.
        inFlight!.complete();
        await tester.pump();
        await tester.pump(const Duration(seconds: 5));
        expect(refreshCount, 2);

        // Complete second refresh before teardown.
        inFlight!.complete();
        await tester.pump();
      },
    );

    testWidgets(
      'stops polling on project switch and handles dispose during in-flight refresh safely',
      (tester) async {
        tester.view.physicalSize = const Size(1280, 900);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final focusNode = FocusNode();
        addTearDown(focusNode.dispose);
        final controllers = <TextEditingController>[];
        addTearDown(() {
          for (final c in controllers) {
            c.dispose();
          }
        });

        var refreshCount = 0;
        Completer<void>? pending;
        final storeNotifier = ValueNotifier<String>('/tmp/bookA.scribeforge');
        addTearDown(storeNotifier.dispose);

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: ValueListenableBuilder<String>(
                valueListenable: storeNotifier,
                builder: (_, store, _) => ReviewWorkspacePage(
                  storePath: store,
                  projectId: 1,
                  queue: <ReviewQueueItem>[_makeQueueItem(0, 1)],
                  selectedIndex: 0,
                  busy: false,
                  loading: false,
                  includePageFurniture: false,
                  decisionFocusNode: focusNode,
                  controllerFor: (_) {
                    final c = TextEditingController();
                    controllers.add(c);
                    return c;
                  },
                  onRecord: (_, _) async {},
                  onRefresh: () {
                    refreshCount++;
                    pending = Completer<void>();
                    return pending!.future;
                  },
                  onSelect: (_) {},
                  onIncludePageFurniture: (_) {},
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        await tester.tap(
          find.byKey(const ValueKey('review-watch-agent-progress')),
        );
        await tester.pump();
        await tester.pump(const Duration(seconds: 5));
        expect(refreshCount, 1);

        // Switch project -> stops watching immediately.
        storeNotifier.value = '/tmp/bookB.scribeforge';
        await tester.pump();
        pending!.complete();
        await tester.pump();
        expect(
          find.byKey(const ValueKey('review-agent-watch-banner')),
          findsNothing,
        );
        await tester.pump(const Duration(seconds: 10));
        expect(refreshCount, 1);

        // Re-enable, trigger in-flight refresh, then dispose widget before completion.
        await tester.tap(
          find.byKey(const ValueKey('review-watch-agent-progress')),
        );
        await tester.pump();
        await tester.pump(const Duration(seconds: 5));
        expect(refreshCount, 2);

        await tester.pumpWidget(const MaterialApp(home: SizedBox.shrink()));
        pending!.complete();
        await tester.pump();
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'surfaces refresh failure feedback and recovers automatically on next tick',
      (tester) async {
        tester.view.physicalSize = const Size(1280, 900);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final focusNode = FocusNode();
        addTearDown(focusNode.dispose);
        final controllers = <TextEditingController>[];
        addTearDown(() {
          for (final c in controllers) {
            c.dispose();
          }
        });

        var shouldFail = true;
        var refreshCount = 0;

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: ReviewWorkspacePage(
                storePath: '/tmp/v.scribeforge',
                projectId: 1,
                queue: <ReviewQueueItem>[_makeQueueItem(0, 1)],
                selectedIndex: 0,
                busy: false,
                loading: false,
                includePageFurniture: false,
                decisionFocusNode: focusNode,
                controllerFor: (_) {
                  final c = TextEditingController();
                  controllers.add(c);
                  return c;
                },
                onRecord: (_, _) async {},
                onRefresh: () async {
                  refreshCount++;
                  if (shouldFail) {
                    throw StateError('SQLite busy');
                  }
                },
                onSelect: (_) {},
                onIncludePageFurniture: (_) {},
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        await tester.tap(
          find.byKey(const ValueKey('review-watch-agent-progress')),
        );
        await tester.pump();

        // First tick fails -> surfaces amber error + retry button.
        await tester.pump(const Duration(seconds: 5));
        expect(refreshCount, 1);
        expect(find.textContaining('监听刷新失败（第 1 次）'), findsOneWidget);
        expect(find.textContaining('SQLite busy'), findsOneWidget);
        expect(
          find.byKey(const ValueKey('review-agent-watch-retry')),
          findsOneWidget,
        );

        // Next tick succeeds -> recovers automatically and clears error.
        shouldFail = false;
        await tester.pump(const Duration(seconds: 5));
        expect(refreshCount, 2);
        expect(find.textContaining('监听刷新失败'), findsNothing);
        expect(
          find.byKey(const ValueKey('review-agent-watch-retry')),
          findsNothing,
        );
        expect(tester.takeException(), isNull);
      },
    );
  });

  // =========================================================================
  // Section 2: Agent History Provenance & Cross-Page Deterministic Spot-Check
  // =========================================================================
  group('ReviewHistoryRecord & ReviewHistoryScreen MCP spot-check', () {
    test('distinguishes human, built-in VLM, and MCP Agent and rejects malformed tags', () {
      final human = _makeRecord(
        id: 1,
        actor: 'human',
        refs: const <String>['verification:1', 'mcp_agent:spoofed'],
      );
      final builtinVlm = _makeRecord(
        id: 2,
        actor: 'vlm',
        refs: const <String>['verification:1', 'vlm_model:qwen2.5-vl'],
      );
      final emptyAgent = _makeRecord(
        id: 3,
        actor: 'vlm',
        refs: const <String>['verification:1', 'mcp_agent:   '],
      );
      final validMcpBadChoice = _makeRecord(
        id: 4,
        actor: 'vlm',
        refs: const <String>[
          'verification:1',
          'mcp_agent:opencode',
          'mcp_choice:not_a_choice',
        ],
      );
      final validMcpEmptyChoice = _makeRecord(
        id: 5,
        actor: 'vlm',
        refs: const <String>[
          'verification:1',
          'mcp_agent:opencode',
          'mcp_choice:',
        ],
      );
      final validMcpFull = _makeRecord(
        id: 6,
        actor: 'vlm',
        refs: const <String>[
          'verification:1',
          'mcp_agent:opencode',
          'mcp_choice:secondary',
        ],
      );

      expect(human.isMcpAgentDecision, isFalse);
      expect(human.origin, ReviewDecisionOrigin.human);

      expect(builtinVlm.isMcpAgentDecision, isFalse);
      expect(builtinVlm.isBuiltinVlmDecision, isTrue);
      expect(builtinVlm.origin, ReviewDecisionOrigin.builtinVlm);
      expect(builtinVlm.actorLabel, '内置视觉模型接受');

      expect(emptyAgent.isMcpAgentDecision, isFalse);
      expect(emptyAgent.isBuiltinVlmDecision, isTrue);

      expect(validMcpBadChoice.isMcpAgentDecision, isTrue);
      expect(validMcpBadChoice.mcpAgentName, 'opencode');
      expect(validMcpBadChoice.mcpChoice, isNull);

      expect(validMcpEmptyChoice.isMcpAgentDecision, isTrue);
      expect(validMcpEmptyChoice.mcpChoice, isNull);

      expect(validMcpFull.isMcpAgentDecision, isTrue);
      expect(validMcpFull.origin, ReviewDecisionOrigin.mcpAgent);
      expect(validMcpFull.mcpAgentName, 'opencode');
      expect(validMcpFull.mcpChoice, 'secondary');
    });

    test(
      'selectDeterministicUniformSample is repeatable and covers endpoints',
      () {
        final items = List<int>.generate(40, (i) => 40 - i);
        final first = selectDeterministicUniformSample(items, 15);
        final second = selectDeterministicUniformSample(items, 15);
        expect(first, hasLength(15));
        expect(first, equals(second));
        expect(first.first, 40);
        expect(first.last, 1);

        final small = <int>[10, 9, 8, 7];
        expect(selectDeterministicUniformSample(small, 15), equals(small));
      },
    );

    testWidgets(
      'spot-check scans across multiple pages, excludes built-in VLM, and reports exact population',
      (tester) async {
        // Page 1 (ids 31..40): built-in VLM & human only.
        // Pages 2-3 (ids 1..22): 22 MCP Agent decisions + 8 built-in VLM.
        final records = <ReviewHistoryRecord>[
          for (var i = 36; i <= 40; i++)
            _makeRecord(
              id: i,
              actor: 'human',
              refs: const <String>['verification:1'],
            ),
          for (var i = 23; i <= 35; i++)
            _makeRecord(
              id: i,
              actor: 'vlm',
              refs: const <String>['verification:1', 'vlm_model:local-qwen'],
            ),
          for (var i = 1; i <= 22; i++)
            _makeRecord(
              id: i,
              actor: 'vlm',
              refs: <String>[
                'verification:1',
                'mcp_agent:opencode',
                'mcp_choice:secondary',
              ],
            ),
        ];

        final service = _PaginatedFakeHistoryService(records, pageSize: 10);
        await tester.pumpWidget(
          MaterialApp(home: ReviewHistoryScreen(service: service)),
        );
        await tester.pumpAndSettle();

        // Tap spot-check -> scans across all VLM pages (35 VLM records -> 4 pages of 10),
        // finds all 22 MCP Agent decisions (excluding 13 built-in VLM), samples 15.
        await tester.tap(
          find.byKey(const ValueKey('history-spot-check-button')),
        );
        await tester.pumpAndSettle();

        expect(find.textContaining('全快照已扫描，共 4 页'), findsOneWidget);
        expect(
          find.textContaining('从 22 条 AI Agent (MCP) 裁决中确定性均匀抽取 15 条'),
          findsOneWidget,
        );
        expect(
          find.textContaining('AI Agent: opencode (secondary)'),
          findsWidgets,
        );
        expect(find.textContaining('内置视觉模型接受'), findsNothing);
      },
    );

    testWidgets('spot-check displays actual count when fewer than 15 exist', (
      tester,
    ) async {
      final records = <ReviewHistoryRecord>[
        for (var i = 1; i <= 6; i++)
          _makeRecord(
            id: i,
            actor: 'vlm',
            refs: const <String>['verification:1', 'mcp_agent:opencode'],
          ),
      ];
      await tester.pumpWidget(
        MaterialApp(
          home: ReviewHistoryScreen(
            service: _PaginatedFakeHistoryService(records, pageSize: 10),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('history-spot-check-button')));
      await tester.pumpAndSettle();

      expect(
        find.textContaining('共发现 6 条 AI Agent (MCP) 裁决，全部展示 6 条（不足 15 条）'),
        findsOneWidget,
      );
      // Missing mcp_choice must not render empty parentheses.
      expect(find.text('AI Agent: opencode'), findsWidgets);
      expect(find.textContaining('()'), findsNothing);
    });
  });

  // =========================================================================
  // Section 3: Literary Reading Health Card & Autofix Logic
  // =========================================================================
  group('ExportStudioPanel literary reading health & autofix', () {
    test('distinguishes configured-pending-verification from verified and checks capabilities independently', () {
      // Default EPUB before export: configured, NOT verified.
      final preExport = evaluateLiteraryReadingHealth(
        selectedFormats: const <ExportFormatId>{ExportFormatId.epub},
        literatureReflow: true,
        includePageFurniture: false,
      );
      expect(preExport.configuredCount, 4);
      expect(preExport.verifiedCount, 0);
      expect(preExport.allConfigured, isTrue);
      expect(preExport.allVerified, isFalse);

      // DOCX only: supports poetry & TOC, does NOT support clickable footnotes
      // even when literatureReflow is true!
      final docxOnly = evaluateLiteraryReadingHealth(
        selectedFormats: const <ExportFormatId>{ExportFormatId.docx},
        literatureReflow: true,
        includePageFurniture: false,
      );
      expect(docxOnly.poetrySupported, isTrue);
      expect(docxOnly.clickableFootnotesSupported, isFalse);
      expect(docxOnly.verseAndFootnotes.status, LiteraryHealthStatus.notReady);
      expect(docxOnly.configuredCount, 3);

      // FB2 only: supports poetry & clickable footnotes, does NOT support standalone TOC.
      final fb2Only = evaluateLiteraryReadingHealth(
        selectedFormats: const <ExportFormatId>{ExportFormatId.fb2},
        literatureReflow: true,
        includePageFurniture: false,
      );
      expect(fb2Only.toc.status, LiteraryHealthStatus.notReady);
      expect(
        fb2Only.verseAndFootnotes.status,
        LiteraryHealthStatus.configuredPendingVerification,
      );
      expect(fb2Only.configuredCount, 3);

      // After EPUB export succeeds under current config -> 4/4 verified.
      final verified = evaluateLiteraryReadingHealth(
        selectedFormats: const <ExportFormatId>{ExportFormatId.epub},
        literatureReflow: true,
        includePageFurniture: false,
        verifiedFormatsForCurrentConfig: const <ExportFormatId>{
          ExportFormatId.epub,
        },
      );
      expect(verified.allVerified, isTrue);
      expect(verified.verifiedCount, 4);
    });

    testWidgets(
      'autofix with empty selection adds EPUB and reaches 4/4 configured (pending verification)',
      (tester) async {
        tester.view.physicalSize = const Size(1280, 960);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SingleChildScrollView(
                child: ExportStudioPanel(
                  storePath: '/tmp/v.scribeforge',
                  initialOutputDir: '/tmp/out',
                  initialBaseName: 'V',
                  initialSelectedFormats: const <ExportFormatId>{},
                  onExportFormat: (_, _) async => 'ok',
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.textContaining('0/4 配置就绪'), findsOneWidget);
        await tester.tap(
          find.byKey(const ValueKey('export-literary-health-autofix')),
        );
        await tester.pumpAndSettle();

        expect(find.textContaining('4/4 配置已就绪（待导出后验证成品）'), findsOneWidget);
        expect(find.text('导出所选 1 种格式'), findsOneWidget);
        expect(
          find.byKey(const ValueKey('export-literary-autofix-notice')),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      'autofix with DOCX-only preserves DOCX, adds EPUB with notice, and export upgrades to verified',
      (tester) async {
        tester.view.physicalSize = const Size(1280, 960);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final exported = <ExportFormatId>[];

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SingleChildScrollView(
                child: ExportStudioPanel(
                  storePath: '/tmp/v.scribeforge',
                  initialOutputDir: '/tmp/out',
                  initialBaseName: 'V',
                  initialSelectedFormats: const <ExportFormatId>{
                    ExportFormatId.docx,
                  },
                  onExportFormat: (fmt, _) async {
                    exported.add(fmt);
                    return 'verified';
                  },
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        // DOCX-only cannot claim clickable footnotes ready.
        expect(find.textContaining('3/4 配置就绪'), findsOneWidget);
        expect(find.textContaining('不含可点击脚注回链'), findsOneWidget);

        await tester.tap(
          find.byKey(const ValueKey('export-literary-health-autofix')),
        );
        await tester.pumpAndSettle();

        // Preserves DOCX and adds EPUB -> 2 formats selected.
        expect(find.text('导出所选 2 种格式'), findsOneWidget);
        expect(find.textContaining('已保留原有格式（Word (DOCX)）'), findsOneWidget);
        expect(find.textContaining('4/4 配置已就绪（待导出后验证成品）'), findsOneWidget);

        // Actual export upgrades status to 4/4 verified.
        await tester.tap(find.text('导出所选 2 种格式'));
        await tester.pumpAndSettle();
        expect(
          exported,
          containsAll(<ExportFormatId>[
            ExportFormatId.epub,
            ExportFormatId.docx,
          ]),
        );
        expect(find.textContaining('4/4 已导出验证'), findsOneWidget);

        // Changing config afterwards invalidates previous verification immediately.
        await tester.tap(find.text('保留页眉/页脚/页码'));
        await tester.pumpAndSettle();
        expect(find.textContaining('4/4 已导出验证'), findsNothing);
        expect(find.textContaining('3/4 配置就绪'), findsOneWidget);
      },
    );

    testWidgets(
      'autofix with multiple incompatible settings (FB2 + reflow off + furniture on) preserves selection and fixes all',
      (tester) async {
        tester.view.physicalSize = const Size(1280, 960);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SingleChildScrollView(
                child: ExportStudioPanel(
                  storePath: '/tmp/v.scribeforge',
                  initialOutputDir: '/tmp/out',
                  initialBaseName: 'V',
                  initialSelectedFormats: const <ExportFormatId>{
                    ExportFormatId.fb2,
                  },
                  onExportFormat: (_, _) async => 'ok',
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        await tester.tap(
          find.byKey(const ValueKey('export-studio-literature-reflow-chip')),
        );
        await tester.pumpAndSettle();
        await tester.tap(find.text('保留页眉/页脚/页码'));
        await tester.pumpAndSettle();

        // Only poetry & clickable footnotes are supported by FB2 -> 1/4 configured.
        expect(find.textContaining('1/4 配置就绪'), findsOneWidget);

        await tester.tap(
          find.byKey(const ValueKey('export-literary-health-autofix')),
        );
        await tester.pumpAndSettle();

        expect(find.text('导出所选 2 种格式'), findsOneWidget);
        expect(
          find.textContaining('已保留原有格式（FictionBook 2.0 (FB2)）'),
          findsOneWidget,
        );
        expect(find.textContaining('4/4 配置已就绪（待导出后验证成品）'), findsOneWidget);
      },
    );
  });

  // =========================================================================
  // Section 4: Settings Collapsible Behavior & Compact / High-DPI Layout
  // =========================================================================
  group('UnifiedWorkspace Settings collapsible behavior', () {
    testWidgets(
      'auto-expands developer options when backend transitions to error asynchronously and avoids overflow on compact high-DPI window',
      (tester) async {
        // Compact window + high DPI (2.0x)
        tester.view.physicalSize = const Size(1600, 1200);
        tester.view.devicePixelRatio = 2.0; // logical 800x600
        addTearDown(tester.view.reset);

        final executor = _DynamicRuntimeExecutor();

        await tester.pumpWidget(
          MaterialApp(
            home: UnifiedWorkspace(
              cliExecutor: executor,
              settingsStore: _MemorySettingsStore(),
              backendResolver: DesktopBackendResolver(
                fileExists: (_) async => false,
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        final rail = find.byType(NavigationRail);
        await tester.tap(find.descendant(of: rail, matching: find.text('设置')));
        await tester.pumpAndSettle();

        // Healthy backend -> developer options collapsed by default.
        expect(
          find.byKey(const ValueKey('provision-backend-button')),
          findsNothing,
        );
        expect(tester.takeException(), isNull);

        // Simulate backend failure on async re-check -> auto-expands developer tile!
        executor.failRuntimeStatus = true;
        await tester.tap(find.text('重新检测'));
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('provision-backend-button')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      },
    );
  });
}

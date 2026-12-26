import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:scribeforge_desktop/models/review_history.dart';
import 'package:scribeforge_desktop/models/review_queue.dart';
import 'package:scribeforge_desktop/screens/export/export_studio_panel.dart';
import 'package:scribeforge_desktop/screens/review/review_history_screen.dart';
import 'package:scribeforge_desktop/screens/review/review_workspace_page.dart';
import 'package:scribeforge_desktop/services/cli_executor.dart';
import 'package:scribeforge_desktop/services/review_history_service.dart';

class _FakeReviewHistoryService extends ReviewHistoryService {
  _FakeReviewHistoryService(this._records)
    : super(
        executor: _NoopExecutor(),
        executable: 'scribeforge',
        storePath: '/tmp/book.scribeforge',
        projectId: 1,
      );

  final List<ReviewHistoryRecord> _records;

  @override
  Future<ReviewHistoryBatch> list({
    ReviewHistoryFilter filter = const ReviewHistoryFilter(),
    int? snapshotId,
    int? beforeId,
    int limit = 30,
  }) async {
    final filtered = _records.where((r) {
      if (filter.actor != null && r.actor != filter.actor!.value) return false;
      return true;
    }).toList();
    return ReviewHistoryBatch(
      projectId: 1,
      projectTitle: 'V.',
      snapshotId: 100,
      nextBeforeId: null,
      records: filtered,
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

void main() {
  testWidgets(
    'Item 1: ReviewWorkspacePage agent progress watch polls every 5s',
    (tester) async {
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

      const item = ReviewQueueItem(
        projectId: 1,
        projectTitle: 'V.',
        pageIndex: 0,
        pairIndex: 1,
        score: 0.6,
        reasons: <String>['text_disagreement'],
        primaryText: '这群入站在码头边。',
        secondaryText: '这群人站在码头边。',
        vlmText: null,
        vlmUncertain: false,
        cropPath: null,
        sourceImagePath: '',
        furnitureReason: null,
        reviewToken: 'tok-1',
      );

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: ReviewWorkspacePage(
              storePath: '/tmp/v.scribeforge',
              projectId: 1,
              queue: <ReviewQueueItem>[item],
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
      );
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('review-agent-watch-banner')),
        findsNothing,
      );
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

      await tester.tap(
        find.byKey(const ValueKey('review-watch-agent-progress')),
      );
      await tester.pump();
      expect(
        find.byKey(const ValueKey('review-agent-watch-banner')),
        findsNothing,
      );
    },
  );

  testWidgets(
    'Item 2: ReviewHistoryScreen filters MCP Agent & spot-checks 15 items',
    (tester) async {
      final records = <ReviewHistoryRecord>[
        _makeRecord(
          id: 100,
          actor: 'human',
          refs: const <String>['verification:1'],
        ),
        for (var i = 1; i <= 20; i++)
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

      expect(records.first.isMcpAgentDecision, isFalse);
      expect(records.last.isMcpAgentDecision, isTrue);
      expect(records.last.mcpAgentName, 'opencode');
      expect(records.last.mcpChoice, 'secondary');

      await tester.pumpWidget(
        MaterialApp(
          home: ReviewHistoryScreen(
            service: _FakeReviewHistoryService(records),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Initially all 21 records loaded.
      expect(find.textContaining('21 / 21'), findsOneWidget);

      // Tap spot-check button -> filters to MCP Agent and samples 15 of 20.
      await tester.tap(find.byKey(const ValueKey('history-spot-check-button')));
      await tester.pumpAndSettle();
      expect(find.textContaining('均匀抽取 15 条'), findsOneWidget);
      expect(
        find.textContaining('AI Agent: opencode (secondary)'),
        findsWidgets,
      );
    },
  );

  testWidgets(
    'Item 4: ExportStudioPanel literary reading health check & autofix',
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
                onExportFormat: (_, _) async => 'ok',
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('export-literary-health-card')),
        findsOneWidget,
      );
      expect(find.textContaining('4/4 已达手机 / 电纸书阅读标准'), findsOneWidget);

      // Turning on page furniture drops health score and exposes one-click autofix.
      await tester.tap(find.text('保留页眉/页脚/页码'));
      await tester.pumpAndSettle();
      expect(find.textContaining('3/4 项达标'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('export-literary-health-autofix')),
        findsOneWidget,
      );

      // One-click autofix restores 4/4 literary reading standard.
      await tester.tap(
        find.byKey(const ValueKey('export-literary-health-autofix')),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('4/4 已达手机 / 电纸书阅读标准'), findsOneWidget);
    },
  );
}

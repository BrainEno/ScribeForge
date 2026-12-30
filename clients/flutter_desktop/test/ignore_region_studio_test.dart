import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:scribeforge_desktop/models/ignore_region_models.dart';
import 'package:scribeforge_desktop/screens/preprocess/ignore_region_studio_panel.dart';
import 'package:scribeforge_desktop/services/ignore_region_controller.dart';
import 'package:scribeforge_desktop/services/pro_analysis_service.dart';

class _StubIgnoreAnalysisService extends ProAnalysisService {
  _StubIgnoreAnalysisService({
    required this.storedRegions,
    required this.suggestedRegions,
    required this.previewSummary,
  });

  List<VisualIgnoreRegion> storedRegions;
  final List<VisualIgnoreRegion> suggestedRegions;
  final IgnoreImpactPreviewSummary previewSummary;
  int syncCalls = 0;

  @override
  Future<List<VisualIgnoreRegion>> loadIgnoreRegions({
    required String storePath,
    int? projectId,
    bool enabledOnly = false,
  }) async {
    return List<VisualIgnoreRegion>.from(storedRegions);
  }

  @override
  Future<List<VisualIgnoreRegion>> syncIgnoreRegions({
    required String storePath,
    int? projectId,
    required List<VisualIgnoreRegion> regions,
  }) async {
    syncCalls += 1;
    storedRegions = List<VisualIgnoreRegion>.from(regions);
    return List<VisualIgnoreRegion>.from(storedRegions);
  }

  @override
  Future<IgnoreImpactPreviewSummary> previewIgnoreRegionsImpact({
    required String storePath,
    int? projectId,
  }) async {
    return previewSummary;
  }

  @override
  Future<List<VisualIgnoreRegion>> suggestIgnoreRegions({
    required String storePath,
    int? projectId,
  }) async {
    return List<VisualIgnoreRegion>.from(suggestedRegions);
  }
}

void main() {
  group('NormalizedIgnoreRect & IgnorePageScope', () {
    test('parses CLI rect and computes coverage accurately', () {
      final NormalizedIgnoreRect? header = NormalizedIgnoreRect.tryParseCliRect(
        '0.0, 0.0, 1.0, 0.1',
      );
      expect(header, isNotNull);
      expect(header!.area, closeTo(0.1, 1e-6));

      const NormalizedIgnoreRect lineInHeader = NormalizedIgnoreRect(
        x0: 0.2,
        y0: 0.02,
        x1: 0.8,
        y1: 0.08,
      );
      const NormalizedIgnoreRect lineInBody = NormalizedIgnoreRect(
        x0: 0.1,
        y0: 0.4,
        x1: 0.9,
        y1: 0.45,
      );
      expect(header.coverageOf(lineInHeader), closeTo(1.0, 1e-6));
      expect(header.coverageOf(lineInBody), closeTo(0.0, 1e-6));
      expect(NormalizedIgnoreRect.tryParseCliRect('0.5,0.5,0.2,0.8'), isNull);
    });

    test('enforces 1-based odd/even parity and range parsing', () {
      const IgnorePageScope odd = IgnorePageScope(kind: PageScopeKind.odd);
      const IgnorePageScope even = IgnorePageScope(kind: PageScopeKind.even);
      const IgnorePageScope last = IgnorePageScope(kind: PageScopeKind.last);

      // pageIndex 0 => page 1 (odd); pageIndex 1 => page 2 (even)
      expect(odd.matchesPage(0), isTrue);
      expect(odd.matchesPage(1), isFalse);
      expect(even.matchesPage(0), isFalse);
      expect(even.matchesPage(1), isTrue);
      expect(last.matchesPage(9, totalPages: 10), isTrue);
      expect(last.matchesPage(8, totalPages: 10), isFalse);

      final IgnorePageScope parsed = IgnorePageScope.fromSpec('1, 3-5');
      expect(parsed.kind, PageScopeKind.ranges);
      expect(parsed.matchesPage(0), isTrue);
      expect(parsed.matchesPage(1), isFalse);
      expect(parsed.matchesPage(2), isTrue);
      expect(parsed.matchesPage(4), isTrue);
      expect(parsed.matchesPage(5), isFalse);
    });

    test('round-trips VisualIgnoreRegion through JSON', () {
      final VisualIgnoreRegion original =
          IgnoreRegionPreset.builtInPresets[1].regions.first;
      final Map<String, dynamic> encoded = original.toJson();
      final VisualIgnoreRegion decoded = VisualIgnoreRegion.fromJson(encoded);
      expect(decoded.regionId, original.regionId);
      expect(decoded.category, original.category);
      expect(decoded.scope.kind, PageScopeKind.odd);
      expect(decoded.rect, original.rect);
    });
  });

  group('IgnoreRegionController', () {
    test('supports draw, toggle, remove, undo, redo, and safety ceiling', () {
      final IgnoreRegionController ctrl = IgnoreRegionController(totalPages: 6);
      expect(ctrl.canUndo, isFalse);

      final VisualIgnoreRegion added = ctrl.addDrawnRect(
        const NormalizedIgnoreRect(x0: 0.0, y0: 0.0, x1: 1.0, y1: 0.1),
      );
      expect(ctrl.regions.length, 1);
      expect(ctrl.canUndo, isTrue);
      expect(ctrl.maskedAreaRatioOnCurrentPage, closeTo(0.1, 1e-6));

      ctrl.toggleRegionEnabled(added.regionId);
      expect(ctrl.activeRegionsOnCurrentPage, isEmpty);

      ctrl.undo();
      expect(ctrl.activeRegionsOnCurrentPage.length, 1);

      ctrl.redo();
      expect(ctrl.activeRegionsOnCurrentPage, isEmpty);

      // Exceed 60% safety ceiling
      ctrl.addDrawnRect(
        const NormalizedIgnoreRect(x0: 0.0, y0: 0.1, x1: 1.0, y1: 0.85),
      );
      expect(ctrl.isCurrentPageOverSafetyCeiling, isTrue);
    });
  });

  group('IgnoreRegionStudioPanel widget', () {
    testWidgets('applies asymmetric odd/even preset and toggles pages', (
      WidgetTester tester,
    ) async {
      final IgnoreRegionController ctrl = IgnoreRegionController(totalPages: 4);
      List<VisualIgnoreRegion>? applied;

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(
              child: IgnoreRegionStudioPanel(
                controller: ctrl,
                onApplyPressed: (List<VisualIgnoreRegion> list) {
                  applied = list;
                },
              ),
            ),
          ),
        ),
      );

      // Apply asymmetric odd/even preset
      await tester.tap(
        find.byKey(const Key('preset_chip_odd_even_asymmetric_headers')),
      );
      await tester.pumpAndSettle();

      expect(ctrl.regions.length, 2);
      // Page 1 (odd) should have 1 active region
      expect(ctrl.activeRegionsOnCurrentPage.length, 1);
      expect(
        ctrl.activeRegionsOnCurrentPage.first.scope.kind,
        PageScopeKind.odd,
      );
      expect(find.textContaining('第 1/4 页 · 奇数页'), findsOneWidget);

      // Advance to Page 2 (even)
      await tester.tap(find.byKey(const Key('ignore_next_page_btn')));
      await tester.pumpAndSettle();

      expect(ctrl.currentPageNumber, 2);
      expect(ctrl.activeRegionsOnCurrentPage.length, 1);
      expect(
        ctrl.activeRegionsOnCurrentPage.first.scope.kind,
        PageScopeKind.even,
      );
      expect(find.textContaining('第 2/4 页 · 偶数页'), findsOneWidget);

      // Apply button triggers callback
      await tester.ensureVisible(find.byKey(const Key('ignore_apply_btn')));
      await tester.tap(find.byKey(const Key('ignore_apply_btn')));
      await tester.pumpAndSettle();
      expect(applied, isNotNull);
      expect(applied!.length, 2);
    });

    testWidgets('draws new region via drag gesture on canvas and undoes it', (
      WidgetTester tester,
    ) async {
      final IgnoreRegionController ctrl = IgnoreRegionController(totalPages: 4);
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(
              child: IgnoreRegionStudioPanel(controller: ctrl),
            ),
          ),
        ),
      );

      final Finder canvasFinder = find.byKey(
        const Key('ignore_region_canvas_gesture'),
      );
      expect(canvasFinder, findsOneWidget);

      final Offset topLeft = tester.getTopLeft(canvasFinder);
      final Size size = tester.getSize(canvasFinder);
      final Offset dragStart =
          topLeft + Offset(size.width * 0.1, size.height * 0.1);
      final Offset dragDelta = Offset(size.width * 0.5, size.height * 0.15);

      await tester.dragFrom(dragStart, dragDelta);
      await tester.pumpAndSettle();

      expect(ctrl.regions.length, 1);
      expect(ctrl.canUndo, isTrue);

      await tester.tap(find.byKey(const Key('ignore_undo_btn')));
      await tester.pumpAndSettle();
      expect(ctrl.regions, isEmpty);
    });

    testWidgets(
      'syncs with live ProAnalysisService: load, suggest, preview, and save',
      (WidgetTester tester) async {
        tester.view.physicalSize = const Size(1400, 1000);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final _StubIgnoreAnalysisService stub = _StubIgnoreAnalysisService(
          storedRegions: const <VisualIgnoreRegion>[
            VisualIgnoreRegion(
              regionId: 'db_hdr',
              name: '数据库页眉',
              category: IgnoreRegionCategory.header,
              rect: NormalizedIgnoreRect(x0: 0.0, y0: 0.0, x1: 1.0, y1: 0.08),
            ),
          ],
          suggestedRegions: const <VisualIgnoreRegion>[
            VisualIgnoreRegion(
              regionId: 'auto_ftr',
              name: '自动发现页脚',
              category: IgnoreRegionCategory.footer,
              rect: NormalizedIgnoreRect(x0: 0.0, y0: 0.92, x1: 1.0, y1: 1.0),
            ),
          ],
          previewSummary: const IgnoreImpactPreviewSummary(
            totalPages: 12,
            totalLinesBefore: 360,
            totalLinesAfter: 336,
            totalExcludedLines: 24,
            warningCount: 0,
            highSeverityWarningCount: 0,
          ),
        );

        final IgnoreRegionController ctrl = IgnoreRegionController();
        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SingleChildScrollView(
                child: IgnoreRegionStudioPanel(
                  controller: ctrl,
                  service: stub,
                  dbPath: '/tmp/fake_store/project.sqlite3',
                  projectId: 1,
                  totalPages: 12,
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(
          find.byKey(const Key('ignore_project_sync_bar')),
          findsOneWidget,
        );
        expect(ctrl.regions.length, 1);
        expect(ctrl.regions.first.regionId, 'db_hdr');
        expect(ctrl.totalPages, 12);

        // Auto-suggest appends discovered region
        await tester.tap(find.byKey(const Key('ignore_sync_suggest_btn')));
        await tester.pumpAndSettle();
        expect(ctrl.regions.length, 2);

        // Preview impact syncs and displays impact summary
        await tester.tap(find.byKey(const Key('ignore_sync_preview_btn')));
        await tester.pumpAndSettle();
        expect(stub.syncCalls, 1);
        expect(find.textContaining('24'), findsWidgets);

        // Apply button saves directly to stubbed SQLite project
        await tester.ensureVisible(find.byKey(const Key('ignore_apply_btn')));
        await tester.tap(find.byKey(const Key('ignore_apply_btn')));
        await tester.pumpAndSettle();
        expect(stub.syncCalls, 2);
        expect(stub.storedRegions.length, 2);
      },
    );

    testWidgets(
      'recovers state on save failure and ignores stale async load after project switch',
      (WidgetTester tester) async {
        tester.view.physicalSize = const Size(1400, 1000);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final Completer<List<VisualIgnoreRegion>> project1Load =
            Completer<List<VisualIgnoreRegion>>();
        bool failSync = true;

        final _ControlledIgnoreService service = _ControlledIgnoreService(
          onLoad: (String storePath, int? projectId) {
            if (projectId == 1) {
              return project1Load.future;
            }
            return Future<List<VisualIgnoreRegion>>.value(
              const <VisualIgnoreRegion>[
                VisualIgnoreRegion(
                  regionId: 'p2_ftr',
                  name: '项目2页脚',
                  category: IgnoreRegionCategory.footer,
                  rect: NormalizedIgnoreRect(
                    x0: 0.0,
                    y0: 0.91,
                    x1: 1.0,
                    y1: 1.0,
                  ),
                ),
              ],
            );
          },
          onSync: (List<VisualIgnoreRegion> regions) async {
            if (failSync) {
              throw Exception('disk full');
            }
            return regions;
          },
        );

        final IgnoreRegionController ctrl = IgnoreRegionController();
        int currentProjectId = 1;
        late StateSetter setHostState;

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: StatefulBuilder(
                builder: (BuildContext context, StateSetter setState) {
                  setHostState = setState;
                  return SingleChildScrollView(
                    child: IgnoreRegionStudioPanel(
                      controller: ctrl,
                      service: service,
                      dbPath: '/tmp/switch_store/project.sqlite3',
                      projectId: currentProjectId,
                      totalPages: 8,
                    ),
                  );
                },
              ),
            ),
          ),
        );
        await tester.pump();

        // Switch to project 2 before project 1 finishes loading
        setHostState(() => currentProjectId = 2);
        await tester.pumpAndSettle();
        expect(ctrl.regions.length, 1);
        expect(ctrl.regions.first.regionId, 'p2_ftr');

        // Late completion from project 1 MUST NOT overwrite project 2
        project1Load.complete(const <VisualIgnoreRegion>[
          VisualIgnoreRegion(
            regionId: 'stale_p1_hdr',
            name: '旧项目页眉',
            category: IgnoreRegionCategory.header,
            rect: NormalizedIgnoreRect(x0: 0.0, y0: 0.0, x1: 1.0, y1: 0.08),
          ),
        ]);
        await tester.pumpAndSettle();
        expect(ctrl.regions.length, 1);
        expect(ctrl.regions.first.regionId, 'p2_ftr');

        // Save failure surfaces error without wiping local controller regions
        await tester.ensureVisible(find.byKey(const Key('ignore_apply_btn')));
        await tester.tap(find.byKey(const Key('ignore_apply_btn')));
        await tester.pumpAndSettle();
        expect(find.textContaining('保存忽略区域失败'), findsOneWidget);
        expect(ctrl.regions.length, 1);
        expect(ctrl.regions.first.regionId, 'p2_ftr');

        // Subsequent retry succeeds cleanly
        failSync = false;
        await tester.tap(find.byKey(const Key('ignore_apply_btn')));
        await tester.pumpAndSettle();
        expect(find.textContaining('已原子保存 1 个忽略区域'), findsOneWidget);
      },
    );
  });
}

class _ControlledIgnoreService extends ProAnalysisService {
  _ControlledIgnoreService({required this.onLoad, required this.onSync});

  final Future<List<VisualIgnoreRegion>> Function(
    String storePath,
    int? projectId,
  )
  onLoad;
  final Future<List<VisualIgnoreRegion>> Function(
    List<VisualIgnoreRegion> regions,
  )
  onSync;

  @override
  Future<List<VisualIgnoreRegion>> loadIgnoreRegions({
    required String storePath,
    int? projectId,
    bool enabledOnly = false,
  }) => onLoad(storePath, projectId);

  @override
  Future<List<VisualIgnoreRegion>> syncIgnoreRegions({
    required String storePath,
    int? projectId,
    required List<VisualIgnoreRegion> regions,
  }) => onSync(regions);
}

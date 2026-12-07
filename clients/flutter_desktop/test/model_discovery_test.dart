import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/model_discovery.dart';
import 'package:scribeforge_desktop/models/runtime_status.dart';
import 'package:scribeforge_desktop/models/setup_journey.dart';
import 'package:scribeforge_desktop/screens/runtime_setup_dialog.dart';
import 'package:scribeforge_desktop/widgets/workspace_components.dart';

const String _reusableReport = '''
{
  "schema_version": 1,
  "type": "model-discovery",
  "searched_roots": ["/data/ScribeForge/runtime"],
  "skipped": [],
  "candidates": [
    {
      "root": "/data/ScribeForge/runtime/models",
      "kind": "managed",
      "sources": ["runtime-layout"],
      "reusable": true,
      "backends": ["mineru", "paddleocr"],
      "mineru_path": "/data/ScribeForge/runtime/models/mineru",
      "mineru_present": true,
      "paddle_path": "/data/ScribeForge/runtime/models/paddleocr/verified",
      "paddle_present": true,
      "paddle_verified": true,
      "model_bytes": 12884901888,
      "problems": [],
      "huggingface_cache": null,
      "huggingface_repositories": []
    },
    {
      "root": "/home/me/.cache/huggingface/hub",
      "kind": "huggingface-cache",
      "sources": ["huggingface-cache"],
      "reusable": false,
      "backends": [],
      "mineru_present": false,
      "paddle_present": false,
      "paddle_verified": false,
      "model_bytes": 1073741824,
      "problems": [],
      "huggingface_cache": "/home/me/.cache/huggingface/hub",
      "huggingface_repositories": [
        "PaddlePaddle/PP-OCRv4_mobile_det",
        "PaddlePaddle/PP-OCRv4_mobile_rec"
      ]
    }
  ]
}
''';

const String _partialReport = '''
{
  "schema_version": 1,
  "type": "model-discovery",
  "searched_roots": ["/data/old"],
  "candidates": [
    {
      "root": "/data/old/models",
      "kind": "unverified",
      "sources": ["explicit"],
      "reusable": false,
      "backends": ["mineru", "paddleocr"],
      "mineru_present": true,
      "paddle_present": true,
      "paddle_verified": false,
      "model_bytes": 2147483648,
      "problems": ["PP-OCRv4_mobile_det 未通过哈希校验：weight size mismatch"],
      "huggingface_repositories": []
    }
  ]
}
''';

const String _reusableElsewhereReport = '''
{
  "schema_version": 1,
  "type": "model-discovery",
  "searched_roots": ["/mnt/backup"],
  "skipped": [],
  "candidates": [
    {
      "root": "/mnt/backup/models",
      "kind": "unverified",
      "sources": ["explicit"],
      "reusable": true,
      "backends": ["mineru", "paddleocr"],
      "mineru_path": "/mnt/backup/models/mineru",
      "mineru_present": true,
      "paddle_path": "/mnt/backup/models/paddleocr/verified",
      "paddle_present": true,
      "paddle_verified": true,
      "model_bytes": 12884901888,
      "problems": [],
      "huggingface_repositories": []
    }
  ]
}
''';

const String _statusWithModels = '''
{
  "schema_version": 1,
  "runtime_root": "/data/ScribeForge/runtime",
  "runtime_root_exists": true,
  "uv_available": true,
  "hardware": {"os": "windows", "gpu_name": "NVIDIA RTX 5080", "ram_mb": 32768},
  "paths": {},
  "backends": {
    "mineru": {"state": "missing", "failed_step": null,
      "environment_path": "/data/ScribeForge/runtime/envs/mineru",
      "environment_exists": false, "optional": false},
    "paddleocr": {"state": "missing", "failed_step": null,
      "environment_path": "/data/ScribeForge/runtime/envs/paddleocr",
      "environment_exists": false, "optional": false}
  },
  "disk": {
    "path": "/data",
    "free_bytes": 400000000000,
    "total_bytes": 1000000000000,
    "required_bytes": 21000000000,
    "sufficient": true,
    "missing_bytes": 0,
    "advice": "可以开始安装。",
    "backends": {}
  },
  "models": {
    "models_root": "/data/ScribeForge/runtime/models",
    "models_root_exists": true,
    "mineru": {"present": true, "path": "/data/ScribeForge/runtime/models/mineru",
      "bytes": 4294967296},
    "paddleocr": {"present": true, "verified": true,
      "path": "/data/ScribeForge/runtime/models/paddleocr/verified",
      "bytes": 15461882, "problems": []},
    "huggingface_cache": {"present": false, "path": null, "repositories": []},
    "downloaded_backends": ["mineru", "paddleocr"]
  }
}
''';

const String _statusWithUnverifiedPaddle = '''
{
  "schema_version": 1,
  "runtime_root": "/data/ScribeForge/runtime",
  "runtime_root_exists": true,
  "uv_available": true,
  "hardware": {},
  "paths": {},
  "backends": {
    "mineru": {"state": "ready", "failed_step": null,
      "environment_path": "/r/mineru", "environment_exists": true},
    "paddleocr": {"state": "missing", "failed_step": null,
      "environment_path": "/r/paddle", "environment_exists": false}
  },
  "models": {
    "models_root": "/data/ScribeForge/runtime/models",
    "mineru": {"present": true, "bytes": 4294967296},
    "paddleocr": {"present": true, "verified": false,
      "problems": ["PP-OCRv4_mobile_rec 未通过哈希校验：weight size mismatch"]},
    "huggingface_cache": {"present": false, "repositories": []},
    "downloaded_backends": ["mineru"]
  }
}
''';

void main() {
  group('model discovery parsing', () {
    test('parses reusable candidates and the Hugging Face cache', () {
      final report = ModelDiscoveryReport.fromJsonText(_reusableReport);

      expect(report.candidates, hasLength(2));
      final reusable = report.bestReusable;
      expect(reusable, isNotNull);
      expect(reusable!.root, '/data/ScribeForge/runtime/models');
      expect(reusable.reusable, isTrue);
      expect(reusable.backendLabel, 'MinerU + PaddleOCR');
      expect(reusable.sizeLabel, '12.0 GB');
      final cache = report.candidates[1];
      expect(cache.isHuggingfaceCache, isTrue);
      expect(cache.reusable, isFalse);
      expect(cache.huggingfaceRepositories, hasLength(2));
    });

    test('rejects unsupported schemas and missing roots', () {
      expect(
        () => ModelDiscoveryReport.fromJsonText('{"schema_version": 2}'),
        throwsFormatException,
      );
      expect(
        () => ModelCandidate.fromMap(<String, dynamic>{'kind': 'managed'}),
        throwsFormatException,
      );
    });

    test('managed model block knows which backends are downloaded', () {
      final status = RuntimeStatusSnapshot.fromJsonText(_statusWithModels);
      final models = status.models!;
      expect(models.allCoreModelsPresent, isTrue);
      expect(models.downloadedLabel, 'MinerU + PaddleOCR');
      expect(models.downloaded('mineru'), isTrue);
      expect(models.downloaded('paddleocr'), isTrue);
      expect(models.mineruBytes, 4294967296);
    });

    test(
      'unverified Paddle models are reported as a problem, not as ready',
      () {
        final status = RuntimeStatusSnapshot.fromJsonText(
          _statusWithUnverifiedPaddle,
        );
        final models = status.models!;
        expect(models.allCoreModelsPresent, isFalse);
        expect(models.downloaded('mineru'), isTrue);
        expect(models.downloaded('paddleocr'), isFalse);
        expect(models.paddleProblems.single, contains('哈希校验'));
      },
    );
  });

  group('setup journey', () {
    test('a ready runtime shows every step done', () {
      final status = RuntimeStatusSnapshot.fromJsonText(_statusWithModels);
      final steps = buildSetupSteps(
        status: status,
        downloading: false,
        finished: true,
        failed: false,
      );
      expect(steps.map((step) => step.id), <String>[
        setupStepEnvironment,
        setupStepEngines,
        setupStepModels,
        setupStepVerification,
      ]);
      // The runtime-status snapshot reports the backends missing, so a
      // finished-but-not-ready run must not mark the engines done — but the
      // models are verified on disk, so that one step really is complete.
      expect(steps.first.state, ScribeStepState.pending);
      expect(
        steps.firstWhere((step) => step.id == setupStepModels).state,
        ScribeStepState.done,
      );
      expect(
        steps
            .where((step) => step.id != setupStepModels)
            .every((step) => step.state == ScribeStepState.pending),
        isTrue,
      );
    });

    test(
      'download progress marks finished steps done and the rest pending',
      () {
        final steps = buildSetupSteps(
          status: null,
          downloading: true,
          finished: false,
          failed: false,
          activeStepId: setupStepModels,
        );
        expect(steps[0].state, ScribeStepState.done);
        expect(steps[1].state, ScribeStepState.done);
        expect(steps[2].state, ScribeStepState.active);
        expect(steps[3].state, ScribeStepState.pending);
      },
    );

    test('a failure pins the failing step instead of lying about progress', () {
      final steps = buildSetupSteps(
        status: null,
        downloading: false,
        finished: false,
        failed: true,
        activeStepId: setupStepModels,
      );
      expect(steps[2].state, ScribeStepState.failed);
      expect(steps[3].state, ScribeStepState.pending);
    });

    test('maps CLI phases and steps onto the four user-facing steps', () {
      expect(setupStepForPhase('install', 'python'), setupStepEnvironment);
      expect(setupStepForPhase('install', 'environment'), setupStepEnvironment);
      expect(setupStepForPhase('install', 'install'), setupStepEngines);
      expect(setupStepForPhase('models', 'standard-models'), setupStepModels);
      expect(setupStepForPhase('health', 'sample-ocr'), setupStepVerification);
      expect(setupStepForPhase(null, 'model-integrity'), setupStepVerification);
      expect(setupStepForPhase('complete', null), setupStepVerification);
    });
  });

  group('setup dialog model reuse', () {
    Future<void> showSetupDialog(
      WidgetTester tester, {
      required String statusJson,
      ModelDiscoveryRunner? discover,
      ModelReuseAction? onReuse,
    }) async {
      tester.view.physicalSize = const Size(1280, 1100);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(
        MaterialApp(
          home: Builder(
            builder: (context) => Scaffold(
              body: TextButton(
                onPressed: () => showDialog<bool>(
                  context: context,
                  barrierDismissible: false,
                  builder: (_) => RuntimeSetupDialog(
                    runtimeStatus: RuntimeStatusSnapshot.fromJsonText(
                      statusJson,
                    ),
                    runSetup: ({
                      required backend,
                      required onMessage,
                      required onDiagnostic,
                    }) async => 0,
                    discoverModels: discover,
                    onUseExistingModels: onReuse,
                  ),
                ),
                child: const Text('打开配置'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('打开配置'));
      await tester.pumpAndSettle();
    }

    /// The dialog body scrolls, so the rerun button can be built but outside
    /// the viewport; scroll it in or the tap silently hits nothing.
    Future<void> runDiscovery(WidgetTester tester) async {
      final rerun = find.byKey(const ValueKey('model-discovery-rerun'));
      await tester.ensureVisible(rerun);
      await tester.pumpAndSettle();
      await tester.tap(rerun);
      await tester.pumpAndSettle();
    }

    testWidgets('detected models are labelled as no-download-needed', (
      tester,
    ) async {
      await showSetupDialog(tester, statusJson: _statusWithModels);

      expect(find.byKey(const ValueKey('model-reuse-card')), findsOneWidget);
      expect(find.textContaining('已检测到本机已有模型'), findsOneWidget);
      expect(find.text('MinerU 模型已在本机'), findsOneWidget);
      expect(find.text('PaddleOCR 模型已在本机'), findsOneWidget);
      expect(find.textContaining('不会再次下载'), findsWidgets);
      expect(tester.takeException(), isNull);
    });

    testWidgets('a model search offers one-click reuse of a verified folder', (
      tester,
    ) async {
      var reusedRoot = '';
      await showSetupDialog(
        tester,
        statusJson: _statusWithUnverifiedPaddle,
        discover: () async =>
            ModelDiscoveryReport.fromJsonText(_reusableElsewhereReport),
        onReuse: (root) async => reusedRoot = root,
      );

      await runDiscovery(tester);
      expect(find.textContaining('已找到可直接复用的模型'), findsOneWidget);

      final reuseButton = find.byKey(
        const ValueKey('use-models-/mnt/backup/models'),
      );
      await tester.ensureVisible(reuseButton);
      await tester.pumpAndSettle();
      await tester.tap(reuseButton);
      await tester.pumpAndSettle();
      expect(reusedRoot, '/mnt/backup/models');
      // The switch itself happens after the wizard closes; the activity log
      // must say so instead of implying the runtime already changed.
      expect(find.textContaining('关闭向导后会打开环境检查'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('an unverified layout explains that nothing is reusable yet', (
      tester,
    ) async {
      await showSetupDialog(
        tester,
        statusJson: _statusWithModels,
        discover: () async => ModelDiscoveryReport.fromJsonText(_partialReport),
        onReuse: (_) async {},
      );

      await runDiscovery(tester);

      expect(find.textContaining('这些位置还不能直接复用'), findsOneWidget);
      // The problem belongs to the managed folder in this fixture.
      expect(find.textContaining('未通过哈希校验'), findsWidgets);
      expect(tester.takeException(), isNull);
    });

    testWidgets('reusable folders are also reachable without a host action', (
      tester,
    ) async {
      await showSetupDialog(
        tester,
        statusJson: _statusWithUnverifiedPaddle,
        discover: () async =>
            ModelDiscoveryReport.fromJsonText(_reusableReport),
      );

      await runDiscovery(tester);

      expect(find.textContaining('设置 → 本地模型 → 复用已有模型目录'), findsOneWidget);
      expect(
        find.byKey(
          const ValueKey('use-models-/data/ScribeForge/runtime/models'),
        ),
        findsNothing,
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('a discovery failure is reported, never hidden', (
      tester,
    ) async {
      await showSetupDialog(
        tester,
        statusJson: _statusWithUnverifiedPaddle,
        discover: () async => throw StateError('scan failed'),
        onReuse: (_) async {},
      );

      await runDiscovery(tester);

      expect(
        find.byKey(const ValueKey('model-discovery-error')),
        findsOneWidget,
      );
      expect(find.textContaining('查找本地模型失败'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('discovery is not offered for old CLI status without models', (
      tester,
    ) async {
      await showSetupDialog(
        tester,
        statusJson: '''
{
  "schema_version": 1,
  "runtime_root": "/r",
  "runtime_root_exists": true,
  "uv_available": true,
  "hardware": {},
  "paths": {},
  "backends": {
    "mineru": {"state": "missing", "failed_step": null,
      "environment_path": "/r/m", "environment_exists": false},
    "paddleocr": {"state": "missing", "failed_step": null,
      "environment_path": "/r/p", "environment_exists": false}
  }
}
''',
      );

      expect(find.byKey(const ValueKey('model-reuse-card')), findsNothing);
      expect(
        find.byKey(const ValueKey('model-discovery-button')),
        findsNothing,
      );
      expect(tester.takeException(), isNull);
    });
  });
}

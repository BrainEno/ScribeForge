import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/runtime_setup.dart';
import 'package:scribeforge_desktop/models/runtime_status.dart';
import 'package:scribeforge_desktop/screens/runtime_setup_dialog.dart';

void main() {
  Future<void> showSetupDialog(
    WidgetTester tester, {
    required RuntimeSetupRunner runSetup,
    Future<void> Function()? cancelSetup,
    bool autoStart = false,
  }) async {
    tester.view.physicalSize = const Size(1280, 1000);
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
                  runSetup: runSetup,
                  cancelSetup: cancelSetup,
                  autoStart: autoStart,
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

  /// The dialog body is a 600 px scroll area, so a control may be built but
  /// outside the viewport; scroll it in before tapping.
  Future<void> tapVisible(WidgetTester tester, Finder finder) async {
    await tester.ensureVisible(finder);
    await tester.pumpAndSettle();
    await tester.tap(finder);
    await tester.pumpAndSettle();
  }

  testWidgets('shows per-step progress and successful backend states', (
    tester,
  ) async {
    await showSetupDialog(
      tester,
      runSetup:
          ({
            required backend,
            required onMessage,
            required onDiagnostic,
          }) async {
            expect(backend, isNull);
            onMessage(
              RuntimeSetupMessage.fromJsonLine(
                '{"schema_version":1,"type":"progress","backend":"mineru",'
                '"phase":"install","state":"step_started","step":"environment",'
                '"completed_steps":1,"total_steps":4}',
              ),
            );
            onMessage(
              RuntimeSetupMessage.fromJsonLine(
                '{"schema_version":1,"type":"progress","backend":"mineru",'
                '"phase":"complete","state":"ready","step":null,'
                '"completed_steps":4,"total_steps":4}',
              ),
            );
            onMessage(
              RuntimeSetupMessage.fromJsonLine(
                '{"schema_version":1,"type":"result","action":"install",'
                '"success":true,"message":null,"backends":{'
                '"mineru":{"state":"ready","failed_step":null},'
                '"paddleocr":{"state":"ready","failed_step":null}}}',
              ),
            );
            return 0;
          },
    );

    expect(find.text('首次 OCR 运行时配置'), findsOneWidget);
    // Engine details stay collapsed until asked for; the journey is what the
    // first screen shows.
    expect(find.text('MinerU'), findsNothing);
    // Both engines start ready: the action offers a re-check, not a first install.
    await tester.tap(find.text('重新检查全部后端'));
    await tester.pumpAndSettle();

    // The wizard reports through the journey, the banner, and the engine list
    // (which auto-expands after a run) — never through a bare toast.
    expect(find.textContaining('配置完成'), findsWidgets);
    await tapVisible(tester, find.text('引擎状态与单独修复'));
    expect(find.text('就绪'), findsNWidgets(2));
    expect(find.text('重新安装 MinerU'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('autoStart begins initialization without a second click', (
    tester,
  ) async {
    var calls = 0;
    await showSetupDialog(
      tester,
      autoStart: true,
      runSetup:
          ({
            required backend,
            required onMessage,
            required onDiagnostic,
          }) async {
            calls++;
            expect(backend, isNull);
            onMessage(
              RuntimeSetupMessage.fromJsonLine(
                '{"schema_version":1,"type":"result","action":"install",'
                '"success":true,"message":null,"backends":{'
                '"mineru":{"state":"ready","failed_step":null},'
                '"paddleocr":{"state":"ready","failed_step":null}}}',
              ),
            );
            return 0;
          },
    );

    expect(calls, 1);
    expect(find.text('配置完成，可以开始处理书籍了'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('supports repairing one backend and explains the failed step', (
    tester,
  ) async {
    String? repairedBackend;
    await showSetupDialog(
      tester,
      runSetup: ({required backend, required onMessage, required onDiagnostic}) async {
        repairedBackend = backend;
        onMessage(
          RuntimeSetupMessage.fromJsonLine(
            '{"schema_version":1,"type":"progress","backend":"paddleocr",'
            '"phase":"models","state":"failed","step":"download",'
            '"completed_steps":2,"total_steps":5}',
          ),
        );
        onMessage(
          RuntimeSetupMessage.fromJsonLine(
            '{"schema_version":1,"type":"result","action":"repair",'
            '"success":false,"message":"network unavailable","backends":{'
            '"mineru":{"state":"ready","failed_step":null},'
            '"paddleocr":{"state":"failed","failed_step":"models:download"}}}',
          ),
        );
        return 1;
      },
    );

    await tapVisible(tester, find.text('引擎状态与单独修复'));
    await tapVisible(tester, find.text('只修复 PaddleOCR'));

    expect(repairedBackend, 'paddleocr');
    expect(find.textContaining('失败步骤：下载模型'), findsOneWidget);
    expect(find.text('network unavailable'), findsOneWidget);
    expect(find.text('配置未完成'), findsOneWidget);
    expect(find.textContaining('配置未完成：network unavailable'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('cancels an active setup and keeps cancelled state retryable', (
    tester,
  ) async {
    final pending = Completer<int>();
    void Function(RuntimeSetupMessage message)? emitMessage;
    var cancelCalls = 0;
    await showSetupDialog(
      tester,
      cancelSetup: () async {
        cancelCalls++;
      },
      runSetup:
          ({required backend, required onMessage, required onDiagnostic}) {
            emitMessage = onMessage;
            return pending.future;
          },
    );

    await tester.tap(find.text('开始安装全部后端'));
    await tester.pump();
    expect(find.text('取消配置'), findsOneWidget);

    await tester.tap(find.text('取消配置'));
    await tester.pump();
    expect(cancelCalls, 1);
    expect(find.text('正在取消…'), findsOneWidget);

    // Complete only after the cancellation request has been observed.
    // The real executor finishes with 130 after the CLI kills its process tree.
    emitMessage!(
      RuntimeSetupMessage.fromJsonLine(
        '{"schema_version":1,"type":"result","action":"install",'
        '"success":false,"message":"processing cancelled","backends":{'
        '"mineru":{"state":"cancelled","failed_step":"models:download"},'
        '"paddleocr":{"state":"missing","failed_step":null}}}',
      ),
    );
    pending.complete(130);
    await tester.pumpAndSettle();

    expect(find.text('重试配置'), findsOneWidget);
    await tapVisible(tester, find.text('引擎状态与单独修复'));
    expect(find.text('已取消'), findsWidgets);
    expect(find.text('取消配置'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('renders optional engines in the advanced section only', (
    tester,
  ) async {
    final status = RuntimeStatusSnapshot.fromJsonText('''
{
  "schema_version": 1,
  "runtime_root": "/runtime",
  "runtime_root_exists": true,
  "uv_available": true,
  "hardware": {"os": "linux"},
  "paths": {},
  "backends": {
    "mineru": {"state": "ready", "failed_step": null,
      "environment_path": "/runtime/envs/mineru", "environment_exists": true,
      "optional": false},
    "paddleocr": {"state": "ready", "failed_step": null,
      "environment_path": "/runtime/envs/paddleocr", "environment_exists": true,
      "optional": false},
    "paddleocr-vl": {"state": "missing", "failed_step": null,
      "environment_path": "/runtime/envs/paddleocr-vl",
      "environment_exists": false, "optional": true},
    "surya": {"state": "missing", "failed_step": null,
      "environment_path": "/runtime/envs/surya", "environment_exists": false,
      "optional": true}
  }
}
''');
    String? installedBackend;
    tester.view.physicalSize = const Size(1280, 1000);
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
                  runtimeStatus: status,
                  runSetup:
                      ({
                        required backend,
                        required onMessage,
                        required onDiagnostic,
                      }) async {
                        installedBackend = backend;
                        onMessage(
                          RuntimeSetupMessage.fromJsonLine(
                            '{"schema_version":1,"type":"result",'
                            '"action":"install","success":true,"message":null,'
                            '"backends":{"paddleocr-vl":{"state":"ready",'
                            '"failed_step":null}}}',
                          ),
                        );
                        return 0;
                      },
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

    // Engine details (core and optional, #215) stay collapsed behind the
    // support panel so the first-run journey is not a wall of state.
    expect(find.text('引擎状态与单独修复'), findsOneWidget);
    expect(find.text('MinerU'), findsNothing);
    await tapVisible(tester, find.text('引擎状态与单独修复'));
    expect(find.text('MinerU'), findsOneWidget);
    expect(find.text('PaddleOCR'), findsOneWidget);
    expect(find.text('高级 / 实验性引擎（可选）'), findsOneWidget);
    expect(find.text('PaddleOCR-VL'), findsNothing);
    await tapVisible(tester, find.text('高级 / 实验性引擎（可选）'));
    expect(find.text('PaddleOCR-VL'), findsOneWidget);
    expect(find.text('Surya'), findsOneWidget);

    // Installing one optional engine passes only that backend to setup.
    await tapVisible(tester, find.text('安装 PaddleOCR-VL'));
    expect(installedBackend, 'paddleocr-vl');
    expect(tester.takeException(), isNull);
  });
  testWidgets('shows estimated byte progress and retention policy (#214)', (
    tester,
  ) async {
    await showSetupDialog(
      tester,
      runSetup:
          ({
            required backend,
            required onMessage,
            required onDiagnostic,
          }) async {
            onMessage(
              RuntimeSetupMessage.fromJsonLine(
                '{"schema_version":1,"type":"progress","backend":"mineru",'
                '"phase":"install","state":"step_completed","step":"install",'
                '"completed_steps":3,"total_steps":4,'
                '"downloaded_bytes":6442450944,"installed_bytes":8589934592}',
              ),
            );
            onMessage(
              RuntimeSetupMessage.fromJsonLine(
                '{"schema_version":1,"type":"progress","backend":"mineru",'
                '"phase":"complete","state":"ready","step":null,'
                '"completed_steps":4,"total_steps":4,'
                '"downloaded_bytes":10737418240,"installed_bytes":8589934592}',
              ),
            );
            onMessage(
              RuntimeSetupMessage.fromJsonLine(
                '{"schema_version":1,"type":"result","action":"install",'
                '"success":true,"message":null,'
                '"retention":{"kept":["models"],"cleaned":[],'
                '"policy":"取消或失败后模型与缓存会保留。"},'
                '"backends":{'
                '"mineru":{"state":"ready","failed_step":null},'
                '"paddleocr":{"state":"ready","failed_step":null}}}',
              ),
            );
            return 0;
          },
    );

    await tester.tap(find.text('开始安装全部后端'));
    await tester.pumpAndSettle();
    expect(find.textContaining('预估下载 10.0 GB'), findsWidgets);
    expect(find.textContaining('预估占用 8.0 GB'), findsWidgets);
    expect(find.byKey(const ValueKey('retention-policy-text')), findsOneWidget);
    expect(find.textContaining('模型与缓存会保留'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('accepts progress for optional route backends (#215)', (
    tester,
  ) async {
    final status = RuntimeStatusSnapshot.fromJsonText('''
{
  "schema_version": 1,
  "runtime_root": "/runtime",
  "runtime_root_exists": true,
  "uv_available": true,
  "hardware": {},
  "paths": {},
  "backends": {
    "mineru": {"state": "ready", "failed_step": null,
      "environment_path": "/r/mineru", "environment_exists": true},
    "paddleocr": {"state": "ready", "failed_step": null,
      "environment_path": "/r/paddle", "environment_exists": true},
    "surya": {"state": "missing", "failed_step": null,
      "environment_path": "/r/surya", "environment_exists": false,
      "optional": true}
  }
}
''');
    tester.view.physicalSize = const Size(1280, 1000);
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
                  runtimeStatus: status,
                  runSetup:
                      ({
                        required backend,
                        required onMessage,
                        required onDiagnostic,
                      }) async {
                        expect(backend, 'surya');
                        onMessage(
                          RuntimeSetupMessage.fromJsonLine(
                            '{"schema_version":1,"type":"progress",'
                            '"backend":"surya","phase":"models",'
                            '"state":"step_completed","step":"layout-models",'
                            '"completed_steps":1,"total_steps":1,'
                            '"downloaded_bytes":3221225472,'
                            '"installed_bytes":4294967296}',
                          ),
                        );
                        onMessage(
                          RuntimeSetupMessage.fromJsonLine(
                            '{"schema_version":1,"type":"result",'
                            '"action":"repair","backend":"surya","success":true,'
                            '"message":null,'
                            '"backends":{"surya":{"state":"ready",'
                            '"failed_step":null}}}',
                          ),
                        );
                        return 0;
                      },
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
    // Expand the engine panel, then the advanced section, and install.
    await tapVisible(tester, find.text('引擎状态与单独修复'));
    await tapVisible(tester, find.text('高级 / 实验性引擎（可选）'));
    await tapVisible(tester, find.text('安装 Surya'));
    expect(find.textContaining('Surya：完成'), findsWidgets);
    expect(find.textContaining('预估下载 3.0 GB'), findsWidgets);
    expect(tester.takeException(), isNull);
  });
}

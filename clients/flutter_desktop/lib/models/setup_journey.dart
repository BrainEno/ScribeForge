/// The first-run journey, shared by the setup wizard, the settings screen and
/// the help dialog.
///
/// Keeping this model in one place means the four-step story ("check this
/// machine → prepare the engine → get models → smoke test") is identical
/// everywhere, and widget tests can assert on step ids instead of copy.
library;

import '../widgets/workspace_components.dart';
import 'runtime_status.dart';

/// Ordered step ids of the guided setup.
const String setupStepEnvironment = 'environment';
const String setupStepEngines = 'engines';
const String setupStepModels = 'models';
const String setupStepVerification = 'verification';

List<ScribeStepInfo> buildSetupSteps({
  required RuntimeStatusSnapshot? status,
  required bool downloading,
  required bool finished,
  required bool failed,
  String? activeStepId,
}) => _buildSetupSteps(
  status: status,
  downloading: downloading,
  finished: finished,
  failed: failed,
  activeStepId: activeStepId,
);

List<ScribeStepInfo> _buildSetupSteps({
  required RuntimeStatusSnapshot? status,
  required bool downloading,
  required bool finished,
  required bool failed,
  String? activeStepId,
}) {
  final ready = coreBackendsReady(status);
  final modelsDownloaded = status?.models?.allCoreModelsPresent == true;

  ScribeStepState stateFor(String id) {
    if (failed && activeStepId == id) return ScribeStepState.failed;
    if (downloading) {
      if (activeStepId == null) {
        // Before the first progress event arrives, the engine step is active.
        return id == setupStepEngines
            ? ScribeStepState.active
            : ScribeStepState.pending;
      }
      if (id == activeStepId) return ScribeStepState.active;
      return _order(id) < _order(activeStepId)
          ? ScribeStepState.done
          : ScribeStepState.pending;
    }
    if (finished && ready) return ScribeStepState.done;
    final stepState = switch (id) {
      setupStepModels =>
        ready || modelsDownloaded
            ? ScribeStepState.done
            : ScribeStepState.pending,
      _ => ready ? ScribeStepState.done : ScribeStepState.pending,
    };
    return stepState;
  }

  return <ScribeStepInfo>[
    ScribeStepInfo(
      id: setupStepEnvironment,
      label: '检查本机配置',
      detail: _hardwareDetail(status),
      state: stateFor(setupStepEnvironment),
    ),
    ScribeStepInfo(
      id: setupStepEngines,
      label: '准备 OCR 引擎环境',
      detail: ready ? 'MinerU 与 PaddleOCR 已就绪' : '私有 Python 环境，不影响系统 Python',
      state: stateFor(setupStepEngines),
    ),
    ScribeStepInfo(
      id: setupStepModels,
      label: '准备 OCR 模型',
      detail: modelsDownloaded
          ? '模型已在本机，配置时会复用'
          : '首次需要下载，之后自动复用',
      state: stateFor(setupStepModels),
    ),
    ScribeStepInfo(
      id: setupStepVerification,
      label: '示例识别自检',
      detail: '用内置示例确认引擎可以真正运行',
      state: stateFor(setupStepVerification),
    ),
  ];
}

int _order(String id) => switch (id) {
  setupStepEnvironment => 0,
  setupStepEngines => 1,
  setupStepModels => 2,
  _ => 3,
};

/// Maps a raw setup progress message onto the four user-facing steps.
String setupStepForPhase(String? phase, String? step) {
  switch (phase) {
    case 'models':
      return setupStepModels;
    case 'health':
      return setupStepVerification;
    case 'install':
      if (step == 'download' || step == 'standard-models') {
        return setupStepModels;
      }
      if (step == 'python' || step == 'environment') {
        return setupStepEnvironment;
      }
      return setupStepEngines;
    case 'complete':
      return setupStepVerification;
    default:
      if (step == 'download' ||
          step == 'standard-models' ||
          step == 'pp-ocrv4-word-box-models') {
        return setupStepModels;
      }
      if (step == 'sample-ocr' ||
          step == 'model-integrity' ||
          step == 'runtime-version' ||
          step == 'runtime-and-models') {
        return setupStepVerification;
      }
      return setupStepEngines;
  }
}

/// True when both core engines are recorded ready with an existing environment.
bool coreBackendsReady(RuntimeStatusSnapshot? status) {
  if (status == null) return false;
  return const <String>['mineru', 'paddleocr'].every((name) {
    final backend = status.backends[name];
    return backend != null &&
        backend.state == 'ready' &&
        backend.environmentExists;
  });
}

String _hardwareDetail(RuntimeStatusSnapshot? status) {
  final hardware = status?.hardware;
  if (hardware == null || hardware.isEmpty) return '读取本机硬件信息';
  final gpu = hardware['gpu_name'];
  final ram = hardware['ram_mb'];
  final parts = <String>[
    if (gpu is String && gpu.isNotEmpty) gpu,
    if (ram is num) '${(ram / 1024).toStringAsFixed(0)} GB 内存',
  ];
  return parts.isEmpty ? '本机配置已读取' : parts.join(' · ');
}

import 'dart:async';

import 'package:flutter/material.dart';

import '../models/model_discovery.dart';
import '../models/runtime_setup.dart';
import '../models/runtime_status.dart';
import '../models/setup_journey.dart';
import '../theme/scribe_theme.dart';
import '../widgets/workspace_components.dart';
import '../widgets/responsive_dialog_body.dart';

typedef RuntimeSetupRunner = Future<int> Function({
  required String? backend,
  required void Function(RuntimeSetupMessage message) onMessage,
  required void Function(String diagnostic) onDiagnostic,
});

typedef RuntimeSetupCancel = Future<void> Function();

typedef ModelDiscoveryRunner = Future<ModelDiscoveryReport> Function();
typedef ModelReuseAction = Future<void> Function(String modelsRoot);

/// The single first-run surface: a guided four-step setup with progress,
/// honest size estimates, already-downloaded model detection and per-engine
/// repair.
///
/// The dialog is deliberately *not* a wall of diagnostics. Each of the four
/// steps answers one question ("is my machine enough?", "what is being
/// installed?", "do I need to download models?", "does it actually run?"),
/// while raw phases and steps stay visible as a compact progress line.
class RuntimeSetupDialog extends StatefulWidget {
  const RuntimeSetupDialog({
    super.key,
    required this.runSetup,
    this.cancelSetup,
    this.runtimeStatus,
    this.autoStart = false,
    this.discoverModels,
    this.onUseExistingModels,
  });

  final RuntimeSetupRunner runSetup;
  final RuntimeSetupCancel? cancelSetup;
  final RuntimeStatusSnapshot? runtimeStatus;
  final bool autoStart;

  /// Optional: runs `runtime-discover-models` when the user asks to look for
  /// models that were downloaded earlier. Null hides the discovery offer.
  final ModelDiscoveryRunner? discoverModels;

  /// Optional: called with a discovered model directory the user chose. The
  /// host opens the validated runtime-location flow **after this dialog
  /// closes** (it runs `runtime-location-check` and `setup` against the
  /// candidate before activating it), so reuse is never attempted without the
  /// CLI confirming the layout. Null keeps discovery read-only.
  final ModelReuseAction? onUseExistingModels;

  @override
  State<RuntimeSetupDialog> createState() => _RuntimeSetupDialogState();
}

class _RuntimeSetupDialogState extends State<RuntimeSetupDialog> {
  /// Fallback core engines when no runtime-status snapshot is available yet.
  static const List<String> _fallbackCoreBackends = <String>[
    'mineru',
    'paddleocr',
  ];

  /// Core engines that "开始安装全部后端" installs, taken from the
  /// runtime-status schema (issue #215) instead of a hardcoded list.
  List<String> get _coreBackends =>
      widget.runtimeStatus?.coreBackendNames ?? _fallbackCoreBackends;

  /// Optional technology-route backends (#90), rendered in the advanced
  /// section and installed only on explicit request.
  List<String> get _optionalBackends =>
      widget.runtimeStatus?.optionalBackendNames ?? const <String>[];

  final Map<String, RuntimeSetupMessage> _latestProgress =
      <String, RuntimeSetupMessage>{};
  final Map<String, String> _stateOverrides = <String, String>{};
  final Map<String, String?> _failedSteps = <String, String?>{};
  final List<String> _activity = <String>[];

  bool _running = false;
  bool _cancelling = false;
  bool _attempted = false;
  String? _activeTarget;
  String? _activeBackend;
  RuntimeSetupMessage? _result;
  int? _exitCode;
  String? _diagnostic;
  bool _failed = false;

  // Model discovery state (all optional; only used when callbacks are given).
  bool _discovering = false;
  ModelDiscoveryReport? _discovery;
  String? _discoveryError;
  bool _applyingReuse = false;

  @override
  void initState() {
    super.initState();
    if (widget.autoStart) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _startSetup();
      });
    }
  }

  Future<void> _startSetup({String? backend}) async {
    if (_running || _diskInsufficient) return;
    setState(() {
      _running = true;
      _cancelling = false;
      _attempted = true;
      _activeTarget = backend;
      _activeBackend = backend;
      _result = null;
      _exitCode = null;
      _diagnostic = null;
      _failed = false;
      _latestProgress.clear();
      _activity.clear();
      final targets = backend == null ? _coreBackends : <String>[backend];
      for (final name in targets) {
        _stateOverrides[name] = 'installing';
        _failedSteps.remove(name);
      }
    });

    try {
      final exitCode = await widget.runSetup(
        backend: backend,
        onMessage: _acceptMessage,
        onDiagnostic: _acceptDiagnostic,
      );
      if (!mounted) return;
      setState(() {
        _running = false;
        _cancelling = false;
        _exitCode = exitCode;
        if (_result == null) {
          _diagnostic = _joinDiagnostic(
            _diagnostic,
            '命令行工具未返回最终运行时状态；请检查配置与命令行工具路径后重试。',
          );
        } else if (exitCode != 0 && _result!.success == true) {
          _diagnostic = _joinDiagnostic(
            _diagnostic,
            '命令行工具退出码为 $exitCode，与返回的成功状态不一致。',
          );
        }
        _failed = _result?.success != true || exitCode != 0;
      });
    } on Object catch (error) {
      if (!mounted) return;
      setState(() {
        _running = false;
        _cancelling = false;
        _failed = true;
        _diagnostic = _joinDiagnostic(_diagnostic, '启动或运行配置失败：$error');
      });
    }
  }

  Future<void> _cancelSetup() async {
    final cancel = widget.cancelSetup;
    if (!_running || _cancelling || cancel == null) return;
    setState(() => _cancelling = true);
    try {
      await cancel();
    } on Object catch (error) {
      if (!mounted) return;
      setState(() {
        _cancelling = false;
        _diagnostic = _joinDiagnostic(_diagnostic, '取消配置失败：$error');
      });
    }
  }

  void _acceptMessage(RuntimeSetupMessage message) {
    if (!mounted) return;
    setState(() {
      if (message.isProgress) {
        final backend = message.backend!;
        _latestProgress[backend] = message;
        _activeBackend = backend;
        if (message.state == 'ready') {
          _stateOverrides[backend] = 'ready';
          _failedSteps.remove(backend);
        } else if (message.state == 'failed' || message.state == 'cancelled') {
          _stateOverrides[backend] = message.state!;
          _failedSteps[backend] = _qualifiedStep(message);
          _failed = message.state == 'failed';
        } else {
          _stateOverrides[backend] = 'installing';
        }
        _addActivity(_formatProgress(message));
      } else {
        _result = message;
        for (final entry in message.backends.entries) {
          _stateOverrides[entry.key] = entry.value.state;
          _failedSteps[entry.key] = entry.value.failedStep;
        }
        final resultText = message.success == true
            ? '配置完成：所有目标后端均已就绪。'
            : '配置未完成：${message.message ?? '请查看失败后端与步骤。'}';
        _addActivity(resultText);
      }
    });
  }

  void _acceptDiagnostic(String diagnostic) {
    if (!mounted || diagnostic.trim().isEmpty) return;
    setState(() {
      _diagnostic = _joinDiagnostic(_diagnostic, diagnostic.trim());
    });
  }

  void _addActivity(String value) {
    if (value.trim().isEmpty) return;
    _activity.add(value);
    if (_activity.length > 12) _activity.removeRange(0, _activity.length - 12);
  }

  String? _qualifiedStep(RuntimeSetupMessage message) {
    final step = message.step;
    if (step == null || step.isEmpty) return message.phase;
    return '${message.phase}:$step';
  }

  String _joinDiagnostic(String? current, String next) {
    final combined = <String>[
      if (current != null && current.isNotEmpty) current,
      next,
    ].join('\n');
    return combined.length <= 1800
        ? combined
        : combined.substring(combined.length - 1800);
  }

  double get _overallFraction {
    final targets = _activeTarget == null
        ? _coreBackends
        : <String>[_activeTarget!];
    if (targets.isEmpty) return 0;
    final total = targets.fold<double>(
      0,
      (sum, backend) => sum + _backendFraction(backend),
    );
    return (total / targets.length).clamp(0.0, 1.0).toDouble();
  }

  double _backendFraction(String backend) {
    final fraction = _latestProgress[backend]?.fractionComplete;
    if (fraction != null) return fraction.clamp(0.0, 1.0).toDouble();
    return _backendState(backend) == 'ready' ? 1 : 0;
  }

  String _backendState(String backend) =>
      _stateOverrides[backend] ??
      widget.runtimeStatus?.backends[backend]?.state ??
      'missing';

  RuntimeSetupMessage? get _activeProgress =>
      _activeBackend == null ? null : _latestProgress[_activeBackend];

  String _stateLabel(String state) => switch (state) {
    'ready' => '就绪',
    'failed' => '失败',
    'cancelled' => '已取消',
    'installing' => '安装中',
    'models' => '准备模型',
    'health' => '健康检查中',
    'missing' => '未安装',
    _ => '状态未知（$state）',
  };

  String _backendLabel(String backend) => switch (backend) {
    'mineru' => 'MinerU',
    'paddleocr' => 'PaddleOCR',
    'paddleocr-vl' => 'PaddleOCR-VL',
    'surya' => 'Surya',
    _ => backend,
  };

  String _phaseLabel(String? phase) => switch (phase) {
    'install' => '安装 OCR 依赖',
    'models' => '准备模型',
    'health' => '健康检查',
    'complete' => '完成',
    null => '准备中',
    _ => phase,
  };

  String _stepLabel(String? step) => switch (step) {
    'python' => '准备 Python 解释器',
    'environment' => '创建隔离 Python 环境',
    'engine' => '安装 OCR 引擎',
    'install' => '安装 OCR 依赖',
    'download' => '下载模型',
    'standard-models' => '下载 MinerU 标准模型',
    'model-integrity' => '校验 MinerU 模型',
    'runtime-version' => '检查 MinerU 版本',
    'pp-ocrv4-models' => '下载 PaddleOCR 模型',
    'pp-ocrv4-word-box-models' => '下载 PaddleOCR 模型',
    'sample-ocr' => '识别内置示例',
    'runtime-and-models' => '校验 PaddleOCR 运行环境与模型',
    'verify' => '验证运行环境',
    null => '等待步骤开始',
    _ => step,
  };

  String _formatProgress(RuntimeSetupMessage message) {
    final backend = _backendLabel(message.backend!);
    final phase = _phaseLabel(message.phase);
    final step = message.step == null ? null : _stepLabel(message.step);
    final count = message.totalSteps > 0
        ? '（${message.completedSteps}/${message.totalSteps} 步）'
        : '';
    return switch (message.state) {
      'step_started' => '$backend：开始$step $count'.trim(),
      'step_completed' => '$backend：完成$step $count'.trim(),
      'failed' => '$backend：$phase的${step ?? '当前步骤'}失败',
      'cancelled' => '$backend：$phase的${step ?? '当前步骤'}已取消',
      'ready' => '$backend：运行时已就绪',
      'started' => '$backend：开始$phase',
      'completed' => '$backend：$phase已完成',
      _ => '$backend：$phase $count'.trim(),
    };
  }

  String _failedStepLabel(String? failedStep) {
    if (failedStep == null || failedStep.isEmpty) return '未知步骤';
    final separator = failedStep.lastIndexOf(':');
    final step = separator < 0
        ? failedStep
        : failedStep.substring(separator + 1);
    return '${_stepLabel(step)}（$failedStep）';
  }

  String _progressDescription(RuntimeSetupMessage? progress) {
    if (!_running) return '';
    if (progress == null) {
      return '正在准备运行时工具，首次配置可能需要一些时间…';
    }
    final backend = _backendLabel(progress.backend!);
    final phase = _phaseLabel(progress.phase);
    final step = progress.step == null ? '' : ' · ${_stepLabel(progress.step)}';
    final count = progress.totalSteps > 0
        ? '（${progress.completedSteps}/${progress.totalSteps} 步已完成）'
        : '';
    final bytes = _byteProgressText(progress);
    return '$backend · $phase$step $count $bytes'.trim();
  }

  /// Estimated byte progress for a setup message (issue #214). Estimates,
  /// never measured transfers; empty until the CLI reports counters.
  String _byteProgressText(RuntimeSetupMessage progress) {
    if (progress.downloadedBytes <= 0 && progress.installedBytes <= 0) {
      return '';
    }
    final parts = <String>[
      if (progress.downloadedBytes > 0)
        '预估下载 ${formatBytes(progress.downloadedBytes)}',
      if (progress.installedBytes > 0)
        '预估占用 ${formatBytes(progress.installedBytes)}',
    ];
    return '· ${parts.join('，')}';
  }

  /// First-run disk budget (issue #214): total estimate vs. free space on
  /// the runtime-root drive. Null when the CLI did not report a preflight.
  DiskPreflight? get _diskPreflight => widget.runtimeStatus?.disk;

  bool get _diskInsufficient =>
      _diskPreflight != null && !_diskPreflight!.sufficient;

  String _diskBudgetSummary() {
    final disk = _diskPreflight;
    if (disk == null) return '';
    final required = formatBytes(disk.requiredBytes);
    final free = formatBytes(disk.freeBytes);
    return disk.sufficient
        ? '磁盘预算：预计首跑需要约 $required，当前盘（${disk.path}）剩余 $free，空间足够。'
        : '磁盘预算：预计首跑需要约 $required，当前盘（${disk.path}）剩余 $free，还差约 '
              '${formatBytes(disk.missingBytes)}。';
  }

  Widget _diskBudgetCard() {
    final disk = _diskPreflight;
    if (disk == null) return const SizedBox.shrink();
    final insufficient = !disk.sufficient;
    return Container(
      key: ValueKey(
        insufficient ? 'disk-insufficient-card' : 'disk-budget-card',
      ),
      width: double.infinity,
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: insufficient
            ? ScribePalette.amberSurface
            : ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(
          color: insufficient ? ScribePalette.amber : ScribePalette.border,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Icon(
                insufficient
                    ? Icons.warning_amber_rounded
                    : Icons.storage_outlined,
                size: 18,
                color: insufficient
                    ? ScribePalette.amber
                    : ScribePalette.mutedInk,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              const Expanded(
                child: Text(
                  '磁盘预算（预估值，非实测）',
                  style: TextStyle(fontWeight: FontWeight.w600),
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x1),
          Text(_diskBudgetSummary()),
          for (final entry in disk.backends.entries) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x05),
            Text(
              '${_backendLabel(entry.key)}：下载 ${formatBytes(entry.value.downloadBytes)}'
              ' / 安装后占用 ${formatBytes(entry.value.installBytes)}'
              ' / 模型 ${formatBytes(entry.value.modelBytes)}'
              '（估计预留 ${formatBytes(entry.value.totalBytes)}，含临时下载）',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
          if (insufficient && disk.advice.isNotEmpty) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x1),
            Text(
              disk.advice,
              key: const ValueKey('preflight-insufficient-advice'),
              style: TextStyle(color: ScribePalette.amber),
            ),
          ],
        ],
      ),
    );
  }

  String _hardwareSummary() {
    final hardware = widget.runtimeStatus?.hardware;
    if (hardware == null || hardware.isEmpty) return '硬件信息暂不可用';
    final gpu = hardware['gpu_name'];
    final ram = hardware['ram_mb'];
    final parts = <String>[
      '系统 ${hardware['os'] ?? '未知'}',
      'GPU ${gpu is String && gpu.isNotEmpty ? gpu : '未检测到'}',
      if (ram is num) '内存 ${(ram / 1024).toStringAsFixed(1)} GB',
    ];
    return parts.join(' · ');
  }

  // ------------------------------------------------------------- discovery

  bool get _canDiscover =>
      widget.discoverModels != null && !_running && !_discovering;

  Future<void> _findExistingModels() async {
    final discover = widget.discoverModels;
    if (discover == null || _discovering) return;
    setState(() {
      _discovering = true;
      _discoveryError = null;
    });
    try {
      final report = await discover();
      if (!mounted) return;
      setState(() {
        _discovering = false;
        _discovery = report;
      });
    } on Object catch (error) {
      if (!mounted) return;
      setState(() {
        _discovering = false;
        _discoveryError = '查找本地模型失败：$error';
      });
    }
  }

  Future<void> _useCandidate(ModelCandidate candidate) async {
    final use = widget.onUseExistingModels;
    if (use == null || _applyingReuse) return;
    setState(() {
      _applyingReuse = true;
      _discoveryError = null;
    });
    try {
      await use(candidate.root);
      if (!mounted) return;
      setState(() {
        _applyingReuse = false;
        _activity.add(
          '已选择本地模型：${candidate.root}。'
          '关闭向导后会打开环境检查，确认切换后再安装将跳过模型下载。',
        );
      });
    } on Object catch (error) {
      if (!mounted) return;
      setState(() {
        _applyingReuse = false;
        _discoveryError = '切换模型位置失败：$error';
      });
    }
  }

  /// Detected models in the *active* runtime, from `runtime-status`.
  ManagedModelsStatus? get _managedModels => widget.runtimeStatus?.models;

  Widget _modelReuseCard() {
    final managed = _managedModels;
    final report = _discovery;
    // A folder is only worth switching to when it is not the one already in
    // use; otherwise the headline is just "the models are already here".
    final reusable = report?.candidates
        .where((c) => c.reusable && c.root != managed?.modelsRoot)
        .firstOrNull;
    final hasAnything =
        (managed?.anyPresent ?? false) ||
        (report?.candidates.any((c) => c.paddlePresent || c.mineruPresent) ??
            false);
    if (hasAnything) {
      return _reuseSummaryCard(managed, report, reusable);
    }
    if (widget.discoverModels == null) return const SizedBox.shrink();
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(
                Icons.travel_explore_outlined,
                size: 18,
                color: ScribePalette.mutedInk,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Text(
                  '以前下载过模型？先自动找一找，避免重复下载。',
                  style: Theme.of(context).textTheme.bodyMedium,
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x2),
          OutlinedButton.icon(
            key: const ValueKey('model-discovery-button'),
            onPressed: _canDiscover && !_diskInsufficient
                ? _findExistingModels
                : null,
            icon: _discovering
                ? const SizedBox(
                    width: 14,
                    height: 14,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.search),
            label: Text(_discovering ? '正在查找本地模型…' : '查找本机已有模型'),
          ),
          if (_discoveryError != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x1),
            Text(
              _discoveryError!,
              key: const ValueKey('model-discovery-error'),
              style: TextStyle(
                fontSize: ScribeType.caption,
                color: Theme.of(context).colorScheme.error,
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _reuseSummaryCard(
    ManagedModelsStatus? managed,
    ModelDiscoveryReport? report,
    ModelCandidate? reusable,
  ) {
    final chips = <Widget>[
      if (managed?.mineruPresent == true || reusable?.mineruPresent == true)
        const ScribeStatusPill(
          label: 'MinerU 模型已在本机',
          kind: ScribeStatusKind.success,
        ),
      if (managed?.paddleVerified == true || reusable?.paddleVerified == true)
        const ScribeStatusPill(
          label: 'PaddleOCR 模型已在本机',
          kind: ScribeStatusKind.success,
        ),
      if (managed != null && managed.paddlePresent && !managed.paddleVerified)
        const ScribeStatusPill(
          label: 'PaddleOCR 模型未通过校验',
          kind: ScribeStatusKind.warning,
        ),
    ];
    // The managed folder is always listed: after a search it is usually the
    // best candidate, and it is where verification problems are reported.
    final candidates = <ModelCandidate>[
      if (managed != null && managed.anyPresent)
        ModelCandidate(
          root: managed.modelsRoot,
          kind: 'managed',
          sources: const <String>['runtime-layout'],
          backends: <String>[
            if (managed.mineruPresent) 'mineru',
            if (managed.paddlePresent) 'paddleocr',
          ],
          reusable:
              report?.candidates.any(
                (c) => c.root == managed.modelsRoot && c.reusable,
              ) ??
              false,
          mineruPresent: managed.mineruPresent,
          paddlePresent: managed.paddlePresent,
          paddleVerified: managed.paddleVerified,
          problems: managed.paddleProblems,
          modelBytes: managed.mineruBytes,
        ),
      ...?report?.candidates.where((c) => c.root != managed?.modelsRoot),
    ];
    return Container(
      key: const ValueKey('model-reuse-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.successSurface,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.success.withValues(alpha: 0.3)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(
                Icons.inventory_2_outlined,
                size: 18,
                color: ScribePalette.success,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Text(
                  reusable != null ? '已找到可直接复用的模型，无需重新下载' : '已检测到本机已有模型',
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
              ),
            ],
          ),
          if (chips.isNotEmpty) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x2),
            Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x1,
              children: chips,
            ),
          ],
          if (managed?.mineruBytes != null && managed!.mineruPresent)
            Padding(
              padding: const EdgeInsets.only(top: ScribeSpacing.x1),
              child: Text(
                'MinerU 模型占用 ${formatBytes(managed.mineruBytes)}；'
                '安装时会直接复用，不会再次下载。',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
          if (managed != null && managed.paddleProblems.isNotEmpty) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x1),
            for (final problem in managed.paddleProblems.take(2))
              Text('· $problem', style: Theme.of(context).textTheme.bodySmall),
            Text(
              '安装时会重新下载并校验 PaddleOCR 模型。',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
          if (candidates.isNotEmpty) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x2),
            for (final candidate in candidates.take(4))
              Padding(
                padding: const EdgeInsets.only(bottom: ScribeSpacing.x1),
                child: Row(
                  children: <Widget>[
                    Icon(
                      candidate.reusable
                          ? Icons.check_circle_outline
                          : candidate.isHuggingfaceCache
                          ? Icons.schedule_outlined
                          : Icons.folder_open,
                      size: 16,
                      color: candidate.reusable
                          ? ScribePalette.success
                          : ScribePalette.mutedInk,
                    ),
                    const SizedBox(width: ScribeSpacing.x2),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: <Widget>[
                          Text(
                            candidate.isHuggingfaceCache
                                ? 'Hugging Face 缓存：${candidate.root}'
                                : '${candidate.root}（${candidate.backendLabel}，${candidate.sizeLabel}）',
                            style: Theme.of(context).textTheme.bodySmall,
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                          ),
                          if (!candidate.reusable &&
                              candidate.problems.isNotEmpty &&
                              candidate.root != managed?.modelsRoot)
                            for (final problem in candidate.problems.take(2))
                              Text(
                                '· $problem',
                                style: Theme.of(context).textTheme.bodySmall,
                              ),
                        ],
                      ),
                    ),
                    if (candidate.reusable &&
                        widget.onUseExistingModels != null &&
                        candidate.root != managed?.modelsRoot)
                      TextButton(
                        key: ValueKey('use-models-${candidate.root}'),
                        onPressed: _applyingReuse
                            ? null
                            : () => _useCandidate(candidate),
                        child: Text(_applyingReuse ? '切换中…' : '使用这些模型'),
                      ),
                  ],
                ),
              ),
            if (report != null &&
                candidates.any((c) => c.reusable) &&
                widget.onUseExistingModels == null)
              Text(
                '可复用目录可在「设置 → 本地模型 → 复用已有模型目录」中切换，'
                '切换前同样会做完整校验。',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            if (report != null && candidates.every((c) => !c.reusable))
              Text(
                '这些位置还不能直接复用（需完整模型目录且通过校验）；'
                '安装时仍会复用已下载的缓存，尽量减少重复下载。',
                style: Theme.of(context).textTheme.bodySmall,
              ),
          ],
          if (_discoveryError != null)
            Text(
              _discoveryError!,
              key: const ValueKey('model-discovery-error'),
              style: TextStyle(
                fontSize: ScribeType.caption,
                color: Theme.of(context).colorScheme.error,
              ),
            ),
          if (widget.discoverModels != null)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton.icon(
                key: const ValueKey('model-discovery-rerun'),
                onPressed: _canDiscover ? _findExistingModels : null,
                icon: const Icon(Icons.refresh, size: 16),
                label: Text(_discovering ? '正在重新查找…' : '重新查找'),
              ),
            ),
        ],
      ),
    );
  }

  // --------------------------------------------------------------- layout

  String? get _activeStepId {
    if (_failed) {
      final failedBackend = _activeBackend;
      if (failedBackend != null) {
        final progress = _latestProgress[failedBackend];
        if (progress != null) {
          return setupStepForPhase(progress.phase, progress.step);
        }
      }
      return setupStepEngines;
    }
    final progress = _activeProgress;
    if (progress == null) return null;
    return setupStepForPhase(progress.phase, progress.step);
  }

  /// The four-step journey as this dialog currently understands it. Built once
  /// per frame so the step list and the primary button cannot disagree.
  List<ScribeStepInfo> get _journey => buildSetupSteps(
    status: widget.runtimeStatus,
    downloading: _running,
    finished:
        !_running && _attempted && _result?.success == true && _exitCode == 0,
    failed: _failed,
    activeStepId: _activeStepId,
  );

  @override
  Widget build(BuildContext context) {
    final runtimeRoot = widget.runtimeStatus?.runtimeRoot;
    return AlertDialog(
      title: Row(
        children: <Widget>[
          Container(
            width: 34,
            height: 34,
            decoration: BoxDecoration(
              color: ScribePalette.mist,
              borderRadius: BorderRadius.circular(ScribeRadii.control),
            ),
            alignment: Alignment.center,
            child: const Icon(
              Icons.rocket_launch_outlined,
              size: 19,
              color: ScribePalette.forest,
            ),
          ),
          const SizedBox(width: ScribeSpacing.x3),
          const Expanded(child: Text('首次 OCR 运行时配置')),
        ],
      ),
      content: ResponsiveDialogBody(
        maxWidth: 680,
        scrollable: false,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxHeight: 600),
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                Text(
                  'ScribeForge 在本机准备一套私有 OCR 环境。第一次需要下载依赖与模型；'
                  '之后启动会直接复用，不再重复下载。',
                  style: Theme.of(context).textTheme.bodyMedium,
                ),
                const SizedBox(height: ScribeSpacing.x3),
                ScribeStepList(steps: _journey),
                const SizedBox(height: ScribeSpacing.x4),
                _diskBudgetCard(),
                const SizedBox(height: ScribeSpacing.x3),
                _modelReuseCard(),
                if (_running) ...<Widget>[
                  const SizedBox(height: ScribeSpacing.x4),
                  ScribeStatusBanner(
                    kind: ScribeStatusKind.info,
                    title: _progressHeadline(),
                    message: _progressDescription(_activeProgress),
                  ),
                  const SizedBox(height: ScribeSpacing.x2),
                  LinearProgressIndicator(value: _overallFraction),
                ],
                if (_result != null && !_running) ...<Widget>[
                  const SizedBox(height: ScribeSpacing.x4),
                  _resultBanner(),
                ],
                if (_activity.isNotEmpty) ...<Widget>[
                  const SizedBox(height: ScribeSpacing.x4),
                  _activityPanel(),
                ],
                if (_diagnostic != null) ...<Widget>[
                  const SizedBox(height: ScribeSpacing.x3),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(ScribeSpacing.x3),
                    decoration: BoxDecoration(
                      color: Theme.of(context).colorScheme.errorContainer,
                      borderRadius: BorderRadius.circular(ScribeRadii.control),
                    ),
                    child: SelectableText(
                      _diagnostic!,
                      key: const ValueKey('setup-diagnostic'),
                      style: const TextStyle(fontSize: ScribeType.caption),
                    ),
                  ),
                ],
                const SizedBox(height: ScribeSpacing.x4),
                _engineSection(),
                if (_optionalBackends.isNotEmpty) ...<Widget>[
                  const SizedBox(height: ScribeSpacing.x3),
                  _optionalBackendsSection(),
                ],
                if (!_running) ...<Widget>[
                  const SizedBox(height: ScribeSpacing.x4),
                  ScribeTrustFooter(
                    points: <String>[
                      '模型与环境都存放在专属目录，不改动系统 Python，也不影响其它软件。',
                      if (runtimeRoot != null && runtimeRoot.isNotEmpty)
                        '运行目录：$runtimeRoot',
                      '取消或失败不会留下半成品：已完成的部分会保留，可断点续装。',
                      'VLM 视觉模型默认关闭；不启用时不会发送任何页面图像。',
                    ],
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
      actions: <Widget>[
        if (_running && widget.cancelSetup != null)
          TextButton(
            key: const ValueKey('cancel-runtime-setup-button'),
            onPressed: _cancelling ? null : _cancelSetup,
            child: Text(_cancelling ? '正在取消…' : '取消配置'),
          ),
        TextButton(
          onPressed: _running
              ? null
              : () => Navigator.of(context).pop(_attempted),
          child: Text(
            _result?.success == true && _exitCode == 0
                ? '返回工作台'
                : _attempted
                ? '关闭'
                : '稍后配置',
          ),
        ),
        FilledButton.icon(
          key: const ValueKey('start-setup-button'),
          // Issue #214: never start the first run when the runtime-root drive
          // cannot fit the estimated footprint.
          onPressed: _running || _diskInsufficient ? null : () => _startSetup(),
          icon: _running
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Icon(Icons.download),
          label: Text(
            _running
                ? '配置中…'
                : _diskInsufficient
                ? '磁盘空间不足，无法开始'
                : _attempted
                ? '重试配置'
                : '开始安装全部后端',
          ),
        ),
      ],
    );
  }

  String _progressHeadline() {
    final step = _activeStepId;
    return switch (step) {
      setupStepEnvironment => '正在准备私有运行环境',
      setupStepModels => '正在准备 OCR 模型',
      setupStepVerification => '正在验证引擎',
      setupStepEngines => '正在安装 OCR 引擎',
      _ => '正在配置',
    };
  }

  /// The activity lines are the dialog's audit trail: what was installed, what
  /// failed, and what the model-reuse switch will do after the dialog closes.
  /// They stay inline so the most recent steps are readable without a click.
  Widget _activityPanel() {
    final theme = Theme.of(context);
    return Container(
      key: const ValueKey('setup-activity-panel'),
      width: double.infinity,
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceMuted,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text('最近进度（${_activity.length}）', style: theme.textTheme.titleSmall),
          const SizedBox(height: ScribeSpacing.x1),
          for (final activity in _activity.reversed.take(8))
            Padding(
              padding: const EdgeInsets.symmetric(vertical: ScribeSpacing.x05),
              child: Text(activity, style: theme.textTheme.bodySmall),
            ),
        ],
      ),
    );
  }

  Widget _engineSection() {
    return Column(
      key: const ValueKey('core-engines'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text('引擎状态与单独修复', style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: ScribeSpacing.x1),
        Text(
          '每个引擎可单独重装或修复；硬件：${_hardwareSummary()}',
          style: Theme.of(context).textTheme.bodySmall,
        ),
        const SizedBox(height: ScribeSpacing.x2),
        for (final backend in _coreBackends) ...<Widget>[
          _backendCard(backend),
          const SizedBox(height: ScribeSpacing.x2),
        ],
      ],
    );
  }

  /// Collapsed section for the optional technology-route engines (#90/#215):
  /// visible in the dialog with their volume/license note, installed only via
  /// the per-backend repair button.
  Widget _optionalBackendsSection() {
    return Theme(
      data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
      child: ExpansionTile(
        key: const ValueKey('setup-optional-engines-tile'),
        tilePadding: EdgeInsets.zero,
        title: Text(
          '高级 / 实验性引擎（可选）',
          style: Theme.of(context).textTheme.titleSmall,
        ),
        subtitle: Text(
          '第二/第三识别意见，开源免费；首次安装体积较大，可稍后按需安装。',
          style: Theme.of(context).textTheme.bodySmall,
        ),
        children: <Widget>[
          for (final backend in _optionalBackends) ...<Widget>[
            _backendCard(backend, optional: true),
            const SizedBox(height: ScribeSpacing.x2),
          ],
        ],
      ),
    );
  }

  Widget _backendCard(String backend, {bool optional = false}) {
    final progress = _latestProgress[backend];
    final state = _backendState(backend);
    final snapshot = widget.runtimeStatus?.backends[backend];
    final failedStep = _failedSteps[backend] ?? snapshot?.failedStep;
    final isTarget = _activeTarget == null || _activeTarget == backend;
    final actionLabel = optional
        ? '安装 ${_backendLabel(backend)}'
        : '只修复 ${_backendLabel(backend)}';
    final (kind, icon) = switch (state) {
      'ready' => (ScribeStatusKind.success, Icons.check_circle_outline),
      'failed' => (ScribeStatusKind.error, Icons.error_outline),
      'installing' => (ScribeStatusKind.info, Icons.downloading_outlined),
      'cancelled' => (ScribeStatusKind.warning, Icons.pause_circle_outline),
      _ => (ScribeStatusKind.info, Icons.memory),
    };
    final models = widget.runtimeStatus?.models;
    final modelsPresent =
        models != null && models.downloaded(backend) && state != 'ready';

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Icon(icon, size: 18, color: ScribePalette.mutedInk),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Text(
                  _backendLabel(backend),
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
              ),
              ScribeStatusPill(label: _stateLabel(state), kind: kind),
            ],
          ),
          if (modelsPresent) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x1),
            Text(
              '模型已在本机，安装时只补齐环境，不再重复下载模型。',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
          if (snapshot != null &&
              snapshot.environmentPath.isNotEmpty) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x1),
            Text(
              '环境目录：${snapshot.environmentPath}',
              style: Theme.of(context).textTheme.bodySmall,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
          ],
          if (snapshot?.estimates != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x05),
            Text(
              '预估：下载 ${formatBytes(snapshot!.estimates!.downloadBytes)}'
              ' / 占用 ${formatBytes(snapshot.estimates!.totalBytes)}'
              '${snapshot.estimates!.note.isEmpty ? '' : '（${snapshot.estimates!.note}）'}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
          if (progress != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x2),
            Text(
              '阶段：${_phaseLabel(progress.phase)}'
              '${progress.step == null ? '' : ' · ${_stepLabel(progress.step)}'}',
            ),
            if (progress.totalSteps > 0) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x1),
              LinearProgressIndicator(value: progress.fractionComplete),
              const SizedBox(height: ScribeSpacing.x1),
              Text(
                '已完成 ${progress.completedSteps} / ${progress.totalSteps} 步'
                '${_byteProgressText(progress)}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ],
          ] else if (_running && isTarget && state == 'installing') ...<Widget>[
            const SizedBox(height: ScribeSpacing.x1),
            Text(
              _activeBackend == backend ? '正在准备该后端…' : '等待开始',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
          if (state == 'failed' && failedStep != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x1),
            Text(
              '失败步骤：${_failedStepLabel(failedStep)}',
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
          ],
          Align(
            alignment: Alignment.centerRight,
            child: TextButton.icon(
              onPressed: _running ? null : () => _startSetup(backend: backend),
              icon: Icon(
                optional || state == 'ready'
                    ? Icons.add_circle_outline
                    : Icons.build_outlined,
                size: 16,
              ),
              label: Text(actionLabel),
            ),
          ),
        ],
      ),
    );
  }

  Widget _resultBanner() {
    final success = _result?.success == true && _exitCode == 0;
    final message = _result?.message;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        success
            ? ScribeStatusBanner(
                kind: ScribeStatusKind.success,
                title: '配置完成，可以开始处理书籍了',
                message: message ?? 'MinerU 与 PaddleOCR 均已就绪。',
              )
            : ScribeStatusBanner(
                kind: ScribeStatusKind.error,
                title: '配置未完成',
                message:
                    message ??
                    (_diagnostic != null
                        ? '请查看下方诊断信息并重试。'
                        : '请检查网络与磁盘后重试；已完成的步骤不会丢失。'),
              ),
        if (_result?.retentionPolicy != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x1),
          Text(
            '磁盘保留策略：${_result!.retentionPolicy!}',
            key: const ValueKey('retention-policy-text'),
            style: const TextStyle(
              color: ScribePalette.mutedInk,
              fontSize: ScribeType.caption,
            ),
          ),
        ],
      ],
    );
  }
}

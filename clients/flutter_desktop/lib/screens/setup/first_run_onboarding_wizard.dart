import 'package:flutter/material.dart';

import '../../models/onboarding_wizard.dart';
import '../../services/mirror_and_gpu_advisor.dart';
import '../../theme/scribe_theme.dart';

/// Result returned when the user completes the first-run onboarding wizard.
class OnboardingCompletionResult {
  const OnboardingCompletionResult({
    required this.selectedMirrorId,
    required this.selectedPreprocessPreset,
    this.customPypiUrl,
    this.customHfEndpoint,
    this.offlineBundlePath,
    this.startInstallNow = true,
  });

  final String selectedMirrorId;
  final String selectedPreprocessPreset;
  final String? customPypiUrl;
  final String? customHfEndpoint;
  final String? offlineBundlePath;
  final bool startInstallNow;
}

/// Four-step first-run onboarding wizard for ScribeForge Desktop.
///
/// Guides users through:
/// 1. Local GPU / CPU / RAM / Disk diagnostics & 300-600p speed estimation.
/// 2. China / Global PyPI & Model-Hub mirror selection.
/// 3. Optional offline model bundle verification (skip large downloads).
/// 4. Default scan preset selection & one-click runtime initialization.
class FirstRunOnboardingWizard extends StatefulWidget {
  const FirstRunOnboardingWizard({
    super.key,
    required this.advisorService,
    this.runtimeRoot,
    this.initialReport,
    this.initialMirrors,
    this.onPickOfflineBundleDir,
  });

  final MirrorAndGpuAdvisorService advisorService;
  final String? runtimeRoot;
  final RuntimeAdvisorReport? initialReport;
  final List<MirrorPresetInfo>? initialMirrors;
  final Future<String?> Function()? onPickOfflineBundleDir;

  @override
  State<FirstRunOnboardingWizard> createState() =>
      _FirstRunOnboardingWizardState();
}

class _FirstRunOnboardingWizardState extends State<FirstRunOnboardingWizard> {
  late OnboardingWizardState _state;
  final TextEditingController _customPypiController = TextEditingController();
  final TextEditingController _customHfController = TextEditingController(
    text: 'https://hf-mirror.com',
  );
  final TextEditingController _bundlePathController = TextEditingController();

  @override
  void initState() {
    super.initState();
    _state = OnboardingWizardState(
      advisorReport: widget.initialReport,
      availableMirrors:
          widget.initialMirrors ?? MirrorAndGpuAdvisorService.fallbackPresets(),
    );
    if (widget.initialReport == null) {
      _loadInitialDiagnostics();
    }
  }

  @override
  void dispose() {
    _customPypiController.dispose();
    _customHfController.dispose();
    _bundlePathController.dispose();
    super.dispose();
  }

  Future<void> _loadInitialDiagnostics() async {
    setState(() {
      _state = _state.copyWith(loading: true, clearError: true);
    });
    try {
      final results = await Future.wait<Object>(<Future<Object>>[
        widget.advisorService.fetchHardwareAdvice(
          runtimeRoot: widget.runtimeRoot,
        ),
        widget.advisorService.fetchMirrors(runtimeRoot: widget.runtimeRoot),
      ]);
      if (!mounted) return;
      final report = results[0] as RuntimeAdvisorReport;
      final mirrors = results[1] as MirrorCatalogSnapshot;
      setState(() {
        _state = _state.copyWith(
          loading: false,
          advisorReport: report,
          activeMirror: mirrors.active,
          availableMirrors: mirrors.presets.isNotEmpty
              ? mirrors.presets
              : MirrorAndGpuAdvisorService.fallbackPresets(),
          selectedMirrorId: mirrors.active.presetId,
        );
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _state = _state.copyWith(
          loading: false,
          errorMessage: '硬件与镜像检测未完全完成，可手动继续配置：$error',
        );
      });
    }
  }

  Future<void> _inspectBundle() async {
    final path = _bundlePathController.text.trim();
    if (path.isEmpty) return;
    setState(() {
      _state = _state.copyWith(loading: true, clearError: true);
    });
    try {
      final info = await widget.advisorService.inspectOfflineBundle(path);
      if (!mounted) return;
      setState(() {
        _state = _state.copyWith(loading: false, offlineBundle: info);
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _state = _state.copyWith(
          loading: false,
          errorMessage: '无法检查离线模型目录：$error',
        );
      });
    }
  }

  Future<void> _browseBundle() async {
    final picker = widget.onPickOfflineBundleDir;
    if (picker == null) return;
    final selected = await picker();
    if (selected == null || selected.trim().isEmpty || !mounted) return;
    _bundlePathController.text = selected.trim();
    await _inspectBundle();
  }

  void _goToStep(int index) {
    final clamped = index.clamp(0, OnboardingStep.values.length - 1);
    setState(() {
      _state = _state.copyWith(
        currentStep: OnboardingStep.values[clamped],
        clearError: true,
      );
    });
  }

  Future<void> _finish({required bool startInstallNow}) async {
    final customPypi = _customPypiController.text.trim();
    final customHf = _customHfController.text.trim();
    if (_state.selectedMirrorId == 'custom') {
      final validPypi =
          customPypi.startsWith('https://') || customPypi.startsWith('http://');
      final validHf =
          customHf.startsWith('https://') || customHf.startsWith('http://');
      if (!validPypi || !validHf) {
        setState(() {
          _state = _state.copyWith(
            errorMessage: '自定义镜像地址必须以 https:// 或 http:// 开头。',
          );
        });
        return;
      }
    }
    setState(() {
      _state = _state.copyWith(loading: true, clearError: true);
    });
    try {
      await widget.advisorService.saveMirrorPreset(
        presetId: _state.selectedMirrorId,
        runtimeRoot: widget.runtimeRoot,
        customPypiUrl: customPypi,
        customHfEndpoint: customHf,
        enableModelScope: _state.selectedMirrorId != 'official',
      );
    } catch (err) {
      if (!mounted) return;
      setState(() {
        _state = _state.copyWith(loading: false, errorMessage: '保存镜像配置失败：$err');
      });
      return;
    }
    if (!mounted) return;
    Navigator.of(context).pop(
      OnboardingCompletionResult(
        selectedMirrorId: _state.selectedMirrorId,
        selectedPreprocessPreset: _state.selectedPreprocessPreset,
        customPypiUrl: _state.selectedMirrorId == 'custom'
            ? _customPypiController.text.trim()
            : null,
        customHfEndpoint: _state.selectedMirrorId == 'custom'
            ? _customHfController.text.trim()
            : null,
        offlineBundlePath: _state.offlineBundle?.valid == true
            ? _state.offlineBundle!.bundlePath
            : null,
        startInstallNow: startInstallNow,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Dialog(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 740, maxHeight: 680),
        child: Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x6),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              _buildHeader(context),
              const SizedBox(height: ScribeSpacing.x4),
              _buildStepIndicator(context),
              const SizedBox(height: ScribeSpacing.x4),
              if (_state.errorMessage != null) ...[
                _buildBanner(
                  context,
                  icon: Icons.info_outline,
                  color: ScribePalette.amber,
                  background: ScribePalette.amberSurface,
                  text: _state.errorMessage!,
                ),
                const SizedBox(height: ScribeSpacing.x3),
              ],
              Expanded(
                child: SingleChildScrollView(child: _buildStepBody(context)),
              ),
              const SizedBox(height: ScribeSpacing.x4),
              _buildFooter(context),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildHeader(BuildContext context) {
    return Row(
      children: <Widget>[
        Container(
          width: 40,
          height: 40,
          decoration: BoxDecoration(
            color: ScribePalette.mist,
            borderRadius: BorderRadius.circular(ScribeRadii.control),
          ),
          child: const Icon(
            Icons.auto_fix_high_outlined,
            color: ScribePalette.forest,
          ),
        ),
        const SizedBox(width: ScribeSpacing.x3),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                'ScribeForge 首次配置向导',
                style: Theme.of(context).textTheme.titleMedium,
              ),
              Text(
                '检测本机 GPU 加速能力、配置国内高速下载镜像，并准备好双引擎 OCR 工作台。',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ],
          ),
        ),
        IconButton(
          tooltip: '关闭向导',
          onPressed: () => Navigator.of(context).pop(),
          icon: const Icon(Icons.close),
        ),
      ],
    );
  }

  Widget _buildStepIndicator(BuildContext context) {
    const labels = <String>['1. 硬件与加速', '2. 下载镜像源', '3. 离线模型包', '4. 启动准备'];
    return Row(
      children: List<Widget>.generate(labels.length, (int i) {
        final active = i == _state.stepIndex;
        final done = i < _state.stepIndex;
        return Expanded(
          child: InkWell(
            borderRadius: BorderRadius.circular(ScribeRadii.chip),
            onTap: _state.loading ? null : () => _goToStep(i),
            child: Container(
              margin: EdgeInsets.only(
                right: i == labels.length - 1 ? 0 : ScribeSpacing.x2,
              ),
              padding: const EdgeInsets.symmetric(
                horizontal: ScribeSpacing.x25,
                vertical: ScribeSpacing.x2,
              ),
              decoration: BoxDecoration(
                color: active
                    ? ScribePalette.forest
                    : (done ? ScribePalette.mist : ScribePalette.surfaceMuted),
                borderRadius: BorderRadius.circular(ScribeRadii.chip),
              ),
              child: Text(
                labels[i],
                textAlign: TextAlign.center,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: ScribeType.caption,
                  fontWeight: FontWeight.w600,
                  color: active
                      ? ScribePalette.paper
                      : (done ? ScribePalette.forest : ScribePalette.mutedInk),
                ),
              ),
            ),
          ),
        );
      }),
    );
  }

  Widget _buildStepBody(BuildContext context) {
    switch (_state.currentStep) {
      case OnboardingStep.hardwareCheck:
        return _buildHardwareStep(context);
      case OnboardingStep.mirrorSelection:
        return _buildMirrorStep(context);
      case OnboardingStep.offlineModels:
        return _buildOfflineStep(context);
      case OnboardingStep.readyToInstall:
        return _buildReadyStep(context);
    }
  }

  Widget _buildHardwareStep(BuildContext context) {
    final report = _state.advisorReport;
    if (_state.loading && report == null) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: ScribeSpacing.x10),
        child: Center(
          child: Column(
            children: <Widget>[
              CircularProgressIndicator(),
              SizedBox(height: 12),
              Text('正在检测本机 CPU、内存、显卡与磁盘空间…'),
            ],
          ),
        ),
      );
    }
    if (report == null) {
      return Center(
        child: OutlinedButton.icon(
          onPressed: _loadInitialDiagnostics,
          icon: const Icon(Icons.refresh),
          label: const Text('重新检测本机硬件'),
        ),
      );
    }
    final hw = report.hardware;
    final rec = report.recommendation;
    final est300 = rec.estimateMinutesForPages(300).round();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Container(
          padding: const EdgeInsets.all(ScribeSpacing.x4),
          decoration: BoxDecoration(
            color: ScribePalette.mist,
            borderRadius: BorderRadius.circular(ScribeRadii.card),
            border: Border.all(color: ScribePalette.border),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Wrap(
                spacing: ScribeSpacing.x2,
                runSpacing: ScribeSpacing.x15,
                children: <Widget>[
                  Chip(
                    label: Text(rec.backendBadgeLabel),
                    backgroundColor: ScribePalette.paper,
                  ),
                  Chip(
                    label: Text(rec.tierLabel),
                    backgroundColor: ScribePalette.paper,
                  ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x2),
              Text(
                rec.summaryZh,
                style: ScribeTheme.ocrReadingStyle(fontSize: ScribeType.body),
              ),
              const SizedBox(height: ScribeSpacing.x2),
              Text(
                rec.backendMode == 'cpu'
                    ? '安全并发：${rec.workerConcurrency} worker · 单 worker 预计约 ${(rec.estimatedWorkerRamMb / 1024).toStringAsFixed(1)} GB RAM · OPENBLAS_NUM_THREADS=${rec.blasThreadsPerWorker} · 批次：${rec.batchSize} 页 · 300 页老扫描书预计约 $est300 分钟'
                    : '推荐并发：${rec.workerConcurrency} 线程 · 批次大小：${rec.batchSize} 页 · 300 页老扫描书预计约 $est300 分钟',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ],
          ),
        ),
        const SizedBox(height: ScribeSpacing.x3),
        Wrap(
          spacing: ScribeSpacing.x3,
          runSpacing: ScribeSpacing.x3,
          children: <Widget>[
            _metricTile('操作系统', '${hw.osName} (${hw.arch})'),
            _metricTile('CPU 核心', '${hw.cpuCores} 核'),
            _metricTile('系统内存', '${hw.ramGb.toStringAsFixed(1)} GB'),
            _metricTile('可用磁盘', '${hw.freeDiskGb.toStringAsFixed(1)} GB'),
            _metricTile(
              '检测显卡',
              hw.gpus.isEmpty
                  ? '未检测到独立 GPU'
                  : '${hw.gpus.first.name} (${hw.gpus.first.vramLabel})',
            ),
          ],
        ),
        if (rec.warningsZh.isNotEmpty) ...[
          const SizedBox(height: ScribeSpacing.x3),
          for (final warning in rec.warningsZh)
            Padding(
              padding: const EdgeInsets.only(bottom: ScribeSpacing.x2),
              child: _buildBanner(
                context,
                icon: Icons.warning_amber_rounded,
                color: ScribePalette.amber,
                background: ScribePalette.amberSurface,
                text: warning,
              ),
            ),
        ],
      ],
    );
  }

  Widget _buildMirrorStep(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text(
          '选择 Python 依赖与 OCR 模型下载镜像源',
          style: Theme.of(context).textTheme.titleSmall,
        ),
        const SizedBox(height: ScribeSpacing.x2),
        Text(
          '国内网络建议优先使用清华 TUNA 或阿里云镜像，并自动开启 ModelScope + hf-mirror 加速，避免首装超时。',
          style: Theme.of(context).textTheme.bodySmall,
        ),
        const SizedBox(height: ScribeSpacing.x3),
        for (final preset in _state.availableMirrors)
          _mirrorChoiceCard(
            context,
            id: preset.presetId,
            title: preset.displayNameZh,
            subtitle:
                '${preset.descriptionZh}\nPyPI: ${preset.pypiIndexUrl} · 模型站: ${preset.hfEndpoint}',
          ),
        _mirrorChoiceCard(
          context,
          id: 'custom',
          title: '自定义企业/内网镜像源',
          subtitle: '手动指定 HTTPS PyPI 索引与 HuggingFace 镜像地址。',
        ),
        if (_state.selectedMirrorId == 'custom') ...[
          const SizedBox(height: ScribeSpacing.x3),
          TextField(
            controller: _customPypiController,
            onChanged: (val) =>
                setState(() => _state = _state.copyWith(customPypiUrl: val)),
            decoration: const InputDecoration(
              labelText: '自定义 PyPI Index URL (必须以 https:// 开头)',
              hintText: 'https://pypi.tuna.tsinghua.edu.cn/simple',
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          TextField(
            controller: _customHfController,
            onChanged: (val) =>
                setState(() => _state = _state.copyWith(customHfEndpoint: val)),
            decoration: const InputDecoration(
              labelText: '自定义 HuggingFace Endpoint',
              hintText: 'https://hf-mirror.com',
            ),
          ),
        ],
      ],
    );
  }

  Widget _mirrorChoiceCard(
    BuildContext context, {
    required String id,
    required String title,
    required String subtitle,
  }) {
    final selected = _state.selectedMirrorId == id;
    return Card(
      margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        side: BorderSide(
          color: selected ? ScribePalette.forest : ScribePalette.border,
          width: selected ? 1.5 : 1,
        ),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        onTap: () =>
            setState(() => _state = _state.copyWith(selectedMirrorId: id)),
        child: Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x3),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Icon(
                selected
                    ? Icons.radio_button_checked
                    : Icons.radio_button_unchecked,
                color: selected ? ScribePalette.forest : ScribePalette.mutedInk,
                size: 20,
              ),
              const SizedBox(width: ScribeSpacing.x3),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(title, style: Theme.of(context).textTheme.titleSmall),
                    const SizedBox(height: 4),
                    Text(
                      subtitle,
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildOfflineStep(BuildContext context) {
    final bundle = _state.offlineBundle;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text(
          '复用已有离线 OCR 模型包（可选）',
          style: Theme.of(context).textTheme.titleSmall,
        ),
        const SizedBox(height: ScribeSpacing.x2),
        Text(
          '如果你已在另一台电脑或网盘下载过 PaddleOCR / MinerU 模型权重，可在此直接校验并复用，跳过数 GB 的重复下载。若没有，直接点击「下一步」即可。',
          style: Theme.of(context).textTheme.bodySmall,
        ),
        const SizedBox(height: ScribeSpacing.x3),
        Row(
          children: <Widget>[
            Expanded(
              child: TextField(
                controller: _bundlePathController,
                decoration: const InputDecoration(
                  labelText: '本地离线模型目录路径',
                  hintText: r'例如 D:\ScribeForge-Models 或 /Users/you/models',
                ),
              ),
            ),
            const SizedBox(width: ScribeSpacing.x2),
            if (widget.onPickOfflineBundleDir != null)
              OutlinedButton.icon(
                onPressed: _state.loading ? null : _browseBundle,
                icon: const Icon(Icons.folder_open),
                label: const Text('浏览'),
              ),
            const SizedBox(width: ScribeSpacing.x2),
            FilledButton.tonal(
              onPressed: _state.loading ? null : _inspectBundle,
              child: const Text('校验目录'),
            ),
          ],
        ),
        if (bundle != null) ...[
          const SizedBox(height: ScribeSpacing.x3),
          _buildBanner(
            context,
            icon: bundle.valid
                ? Icons.check_circle_outline
                : Icons.error_outline,
            color: bundle.valid ? ScribePalette.success : ScribePalette.amber,
            background: bundle.valid
                ? ScribePalette.successSurface
                : ScribePalette.amberSurface,
            text: bundle.valid
                ? '校验通过！检测到引擎模型：${bundle.detectedEngines.join(', ')}（共 ${bundle.totalFiles} 个文件，${bundle.formattedSize}）'
                : '未检测到有效模型文件：${bundle.missingItems.join('；')}',
          ),
        ],
      ],
    );
  }

  Widget _buildReadyStep(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text('默认扫描件预处理预设与启动确认', style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: ScribeSpacing.x2),
        SegmentedButton<String>(
          segments: const <ButtonSegment<String>>[
            ButtonSegment<String>(
              value: 'old-book',
              label: Text('老旧扫描书增强（推荐）'),
              icon: Icon(Icons.menu_book_outlined),
            ),
            ButtonSegment<String>(
              value: 'default',
              label: Text('标准平衡模式'),
              icon: Icon(Icons.tune_outlined),
            ),
            ButtonSegment<String>(
              value: 'passthrough',
              label: Text('高清电子原稿直通'),
              icon: Icon(Icons.bolt_outlined),
            ),
          ],
          selected: <String>{_state.selectedPreprocessPreset},
          onSelectionChanged: (selection) {
            if (selection.isEmpty) return;
            setState(() {
              _state = _state.copyWith(
                selectedPreprocessPreset: selection.first,
              );
            });
          },
        ),
        const SizedBox(height: ScribeSpacing.x4),
        Container(
          padding: const EdgeInsets.all(ScribeSpacing.x4),
          decoration: BoxDecoration(
            color: ScribePalette.surfaceRaised,
            borderRadius: BorderRadius.circular(ScribeRadii.card),
            border: Border.all(color: ScribePalette.border),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text('即将应用的初始化配置', style: Theme.of(context).textTheme.titleSmall),
              const SizedBox(height: ScribeSpacing.x2),
              Text('• 镜像源：${_state.selectedMirrorId}'),
              Text('• 默认预处理：${_state.selectedPreprocessPreset}'),
              Text(
                '• 加速策略：${_state.advisorReport?.recommendation.backendBadgeLabel ?? '自动检测'}',
              ),
              Text(
                '• 离线模型复用：${_state.offlineBundle?.valid == true ? _state.offlineBundle!.bundlePath : '在线自动下载并断点续传'}',
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildFooter(BuildContext context) {
    return Row(
      children: <Widget>[
        if (_state.canGoBack)
          OutlinedButton(
            onPressed: _state.loading
                ? null
                : () => _goToStep(_state.stepIndex - 1),
            child: const Text('上一步'),
          ),
        const Spacer(),
        if (_state.isLastStep) ...[
          OutlinedButton(
            onPressed: _state.loading
                ? null
                : () => _finish(startInstallNow: false),
            child: const Text('仅保存配置'),
          ),
          const SizedBox(width: ScribeSpacing.x2),
          FilledButton.icon(
            onPressed: _state.loading
                ? null
                : () => _finish(startInstallNow: true),
            icon: const Icon(Icons.rocket_launch_outlined),
            label: const Text('保存并立即初始化环境'),
          ),
        ] else
          FilledButton(
            onPressed: _state.canProceed
                ? () => _goToStep(_state.stepIndex + 1)
                : null,
            child: const Text('下一步'),
          ),
      ],
    );
  }

  Widget _metricTile(String label, String value) {
    return Container(
      width: 205,
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            label,
            style: const TextStyle(
              fontSize: ScribeType.caption,
              color: ScribePalette.mutedInk,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            value,
            style: const TextStyle(
              fontSize: ScribeType.body,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildBanner(
    BuildContext context, {
    required IconData icon,
    required Color color,
    required Color background,
    required String text,
  }) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(color: color.withValues(alpha: 0.35)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Icon(icon, color: color, size: 18),
          const SizedBox(width: ScribeSpacing.x2),
          Expanded(
            child: Text(
              text,
              style: TextStyle(fontSize: ScribeType.label, color: color),
            ),
          ),
        ],
      ),
    );
  }
}

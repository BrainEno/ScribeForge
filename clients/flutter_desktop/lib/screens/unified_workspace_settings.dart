part of 'unified_workspace.dart';

/// Settings actions and view composition, separate from the workspace shell.
extension _UnifiedWorkspaceSettings on _UnifiedWorkspaceState {
  // ========================================================= 设置页面

  /// First-run disk budget for the settings card (issue #214); null when no
  /// preflight has been reported yet.
  String? _diskBudgetLine() {
    final disk = _runtimeStatus?.disk;
    if (disk == null) return null;
    final required = formatBytes(disk.requiredBytes);
    final free = formatBytes(disk.freeBytes);
    return disk.sufficient
        ? '磁盘预算（预估）：首跑约需 $required，当前盘剩余 $free。'
        : '磁盘预算（预估）：首跑约需 $required，当前盘剩余 $free，还差约 '
              '${formatBytes(disk.missingBytes)}。';
  }

  bool get _diskInsufficient =>
      _runtimeStatus?.disk != null && !_runtimeStatus!.disk!.sufficient;

  String get _diskAdvice => _runtimeStatus?.disk?.advice ?? '';

  /// Runs `runtime-clean` and reports the freed space (issue #214).
  Future<void> _cleanRuntimeArtifacts() async {
    final root = _runtimeStatus?.runtimeRoot;
    if (root == null || root.isEmpty) {
      _updateWorkspace(() => _error = '尚未检测到运行时根目录，请先刷新运行时状态。');
      return;
    }
    _updateWorkspace(() {
      _runtimeCleaning = true;
      _error = null;
    });
    var output = '';
    try {
      final exitCode = await _cliExecutor.run(
        executable: _cliExecutable,
        arguments: ScribeForgeCli.runtimeCleanArguments(runtimeRoot: root),
        onOutput: (chunk) => output += chunk,
        onError: (chunk) => output += chunk,
      );
      if (!mounted) return;
      if (exitCode != 0) {
        _updateWorkspace(() {
          _runtimeCleaning = false;
          _error = '清理失败（退出码 $exitCode）：${output.trim()}';
        });
        return;
      }
      var freed = 0;
      try {
        final decoded = jsonDecode(output);
        if (decoded is Map && decoded['freed_bytes'] is num) {
          freed = (decoded['freed_bytes'] as num).toInt();
        }
      } on FormatException {
        // Non-JSON output: still a success exit; show raw text.
      }
      _updateWorkspace(() {
        _runtimeCleaning = false;
        _notice = '已清理运行时临时文件，释放约 ${formatBytes(freed)}。';
      });
      await _refreshRuntimeStatus();
    } on Object catch (error) {
      if (!mounted) return;
      _updateWorkspace(() {
        _runtimeCleaning = false;
        _error = '清理失败：$error';
      });
    }
  }

  /// Engines that will take part in processing, read from runtime-status
  /// (issue #215): ready core engines first, then installed optional routes.
  String _engineComboSummary() {
    final status = _runtimeStatus;
    if (status == null) return '当前引擎组合：尚未检测运行时状态。';
    final ready = <String>[
      for (final name in status.backendNames)
        if (status.backends[name]?.state == 'ready' &&
            status.backends[name]?.environmentExists == true)
          name,
    ];
    if (ready.isEmpty) return '当前引擎组合：尚无就绪引擎，请先初始化环境。';
    final labels = ready
        .map(
          (name) => switch (name) {
            'mineru' => 'MinerU',
            'paddleocr' => 'PaddleOCR',
            'paddleocr-vl' => 'PaddleOCR-VL',
            'surya' => 'Surya',
            _ => name,
          },
        )
        .join(' + ');
    final optional = ready.where(
      (name) => status.backends[name]?.optional == true,
    );
    final suffix = optional.isEmpty ? '' : '（含可选引擎 ${optional.join(', ')}）';
    return '当前引擎组合：$labels$suffix';
  }

  String _backendDisplayLabel(String name) => switch (name) {
    'mineru' => 'MinerU',
    'paddleocr' => 'PaddleOCR',
    'paddleocr-vl' => 'PaddleOCR-VL',
    'surya' => 'Surya',
    _ => name,
  };

  /// Per-backend size estimate suffix for the settings list (issue #214).
  String _backendEstimateSuffix(RuntimeBackendSnapshot backend) {
    final estimate = backend.estimates;
    if (estimate == null || estimate.totalBytes <= 0) return '';
    return ' · 预估 ${formatBytes(estimate.totalBytes)}';
  }

  String get _environmentHeadline {
    if (_runtimeLoading || !_runtimeChecked) return '正在检测环境';
    if (!_backendConnected) return '处理核心不可用';
    if (_runtimeStatus == null) return '环境检测失败，状态未知';
    if (_runtimeHealthReport != null &&
        !_runtimeHealthReport!.success &&
        !_runtimeHealthReport!.cancelled) {
      return '示例检查未通过：请检查或修复环境';
    }
    if (_ocrRuntimeReady) return '基本就绪：可开始处理';
    return '尚未就绪：需要配置 OCR 环境';
  }

  String get _environmentExplanation {
    if (_runtimeLoading || !_runtimeChecked) return '正在检查处理核心、OCR 引擎与磁盘，请稍候。';
    if (!_backendConnected) return '无法启动处理核心。请检查完整安装包或在设置中修复核心。';
    if (_runtimeStatus == null) return '无法读取运行状态；请重新检测并查看错误详情。';
    if (_ocrRuntimeReady) {
      return 'MinerU 和 PaddleOCR 上次配置状态均为就绪且环境目录存在；这不是本次真实识别测试。';
    }
    return '处理需要 MinerU 和 PaddleOCR 两个核心引擎；可在设置中查看缺失项并配置。';
  }

  Future<void> _openMcpAgentSetup() async {
    await showDialog<void>(
      context: context,
      builder: (_) => McpAgentSetupDialog(
        executable: _cliExecutable,
        storePath: _projectStorePath,
        projectId: _projectStatus?.projectId,
        projectTitle: _projectStatus?.title,
        pendingReviewCount: _reviewQueue.isNotEmpty
            ? _reviewQueue.length
            : _projectStatus?.reviewQueued,
      ),
    );
  }

  Future<void> _openRuntimeHealthCheck() async {
    if (_busy ||
        _runtimeLoading ||
        !_backendConnected ||
        _runtimeStatus == null)
      return;
    final result = await showDialog<RuntimeHealthReport>(
      context: context,
      barrierDismissible: false,
      builder: (_) => RuntimeHealthDialog(
        executor: _cliExecutor,
        executable: _cliExecutable,
      ),
    );
    if (!mounted || result == null) return;
    _updateWorkspace(() => _runtimeHealthReport = result);
  }

  String get _healthSummary {
    final report = _runtimeHealthReport;
    if (report == null) return '尚未进行本次示例识别检查。';
    if (report.cancelled) return '本次示例检查已取消，不代表环境可用。';
    if (report.success) return '本次两个引擎的示例识别通过；不保证书籍内容识别准确。';
    return '本次示例检查未全部通过，请到设置查看或重新检查。';
  }

  Widget _buildEnvironmentOverview() {
    return Card(
      key: const ValueKey('home-environment-overview'),
      margin: EdgeInsets.zero,
      color: _ocrRuntimeReady
          ? ScribePalette.successSurface
          : ScribePalette.amberSurface,
      child: Padding(
        padding: EdgeInsets.all(ScribeSpacing.x4),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(
              _environmentHeadline,
              key: const ValueKey('environment-headline'),
              style: Theme.of(context).textTheme.titleMedium,
            ),
            const SizedBox(height: ScribeSpacing.x15),
            Text(_environmentExplanation),
            const SizedBox(height: ScribeSpacing.x1),
            Text(_healthSummary, key: const ValueKey('home-health-summary')),
            if (_runtimeStatusError != null) ...[
              const SizedBox(height: ScribeSpacing.x15),
              SelectableText(_runtimeStatusError!),
            ],
            const SizedBox(height: ScribeSpacing.x2),
            Wrap(
              spacing: ScribeSpacing.x2,
              children: [
                OutlinedButton.icon(
                  key: const ValueKey('home-environment-settings'),
                  onPressed: () => _updateWorkspace(() => _selectedIndex = 6),
                  icon: const Icon(Icons.settings_outlined),
                  label: const Text('查看环境与配置'),
                ),
                TextButton.icon(
                  key: const ValueKey('home-runtime-health'),
                  onPressed:
                      _backendConnected &&
                          !_runtimeLoading &&
                          !_busy &&
                          _runtimeStatus != null
                      ? _openRuntimeHealthCheck
                      : null,
                  icon: const Icon(Icons.fact_check_outlined),
                  label: const Text('测试 OCR 环境'),
                ),
                TextButton.icon(
                  onPressed: _runtimeLoading || _busy
                      ? null
                      : () => unawaited(_refreshRuntimeStatus()),
                  icon: const Icon(Icons.refresh),
                  label: const Text('重新检测环境'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  String _backendStateLabel(RuntimeBackendSnapshot? backend) {
    if (backend == null) return '未报告';
    if (backend.state == 'ready' && !backend.environmentExists) {
      return '状态为就绪，但环境目录缺失';
    }
    return switch (backend.state) {
      'ready' => '已就绪',
      'missing' => '未安装',
      'failed' => '配置失败',
      'installing' => '配置中或上次配置未完成',
      _ => '状态未知（${backend.state}）',
    };
  }

  Widget _buildEnvironmentDetails() {
    final status = _runtimeStatus;
    if (status == null) return const Text('尚无检测结果；请先重新检测。');
    final hardware = status.hardware;
    final gpu = hardware['gpu_name'];
    final ram = hardware['ram_mb'];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(_healthSummary, key: const ValueKey('settings-health-summary')),
        TextButton.icon(
          key: const ValueKey('settings-runtime-health'),
          onPressed: _backendConnected && !_runtimeLoading && !_busy
              ? _openRuntimeHealthCheck
              : null,
          icon: const Icon(Icons.fact_check_outlined),
          label: const Text('运行内置示例检查'),
        ),
        Text(
          '系统：${hardware['os'] ?? '未知'} · 架构：${hardware['architecture'] ?? '未知'}',
        ),
        Text(
          'NVIDIA GPU：${gpu is String && gpu.isNotEmpty ? gpu : '未检测到（不代表检测了所有 GPU）'}',
        ),
        Text(
          '内存：${ram is num ? '${(ram / 1024).toStringAsFixed(1)} GB' : '未知'}',
        ),
        SelectableText(
          '运行目录：${status.runtimeRoot.isEmpty ? '未知' : status.runtimeRoot}',
        ),
        const SizedBox(height: ScribeSpacing.x2),
        for (final name in <String>[
          'mineru',
          'paddleocr',
          ...status.optionalBackendNames,
        ]) ...[
          Text(
            '${_backendDisplayLabel(name)}：${_backendStateLabel(status.backends[name])}'
            '${status.backends[name]?.optional == true ? '（可选，不影响基本处理）' : '（基本处理必需）'}',
            key: ValueKey('environment-detail-$name'),
          ),
          if (status.backends[name]?.failedStep != null)
            Text('上次失败步骤：${status.backends[name]!.failedStep}'),
          if (status.backends[name]?.estimates case final estimate?)
            Text(
              '完整安装预估：网络下载 ${formatBytes(estimate.downloadBytes)}；'
              '环境占用 ${formatBytes(estimate.installBytes)}；模型占用 ${formatBytes(estimate.modelBytes)}。'
              '${estimate.note.isEmpty ? '' : ' ${estimate.note}'}',
            ),
        ],
        const SizedBox(height: ScribeSpacing.x2),
        const Text(
          '下载量是完整安装的粗略估计（包含模型），不是还需下载的精确大小；'
          '缓存、版本、CPU/GPU 与网络会改变实际用量。当前无法判断可升级版本或增量大小。'
          '可选引擎仅在明确选择时安装。',
        ),
        if (status.disk == null) const Text('磁盘预估不可用，请确认有足够空闲空间。'),
      ],
    );
  }

  Widget _buildInitializationCard() {
    final origin = _backendResolution?.origin;
    final coreLabel = switch (origin) {
      DesktopBackendOrigin.bundled => '内置处理核心（无需系统 Python）',
      DesktopBackendOrigin.provisionedVenv => '已初始化的本地后端环境（backend-venv）',
      DesktopBackendOrigin.custom => '自定义处理核心（开发者配置）',
      DesktopBackendOrigin.developmentPath => 'PATH 开发模式（需要已安装 CLI）',
      null => '正在检测处理核心',
    };
    return Card(
      key: const ValueKey('runtime-initialization-card'),
      margin: EdgeInsets.zero,
      color: _ocrRuntimeReady ? ScribePalette.successSurface : null,
      child: Padding(
        padding: EdgeInsets.all(ScribeSpacing.x4),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                Icon(
                  _ocrRuntimeReady
                      ? Icons.check_circle_outline
                      : Icons.download_for_offline_outlined,
                ),
                const SizedBox(width: ScribeSpacing.x2),
                Expanded(
                  child: Text(
                    _environmentHeadline,
                    style: const TextStyle(
                      fontSize: ScribeType.sectionTitle,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x2),
            Text(_environmentExplanation),
            if (_runtimeStatusError != null)
              SelectableText(_runtimeStatusError!),
            Text('核心来源：$coreLabel'),
            const SizedBox(height: ScribeSpacing.x15),
            Text(
              _backendConnected
                  ? '点击初始化后，会自动准备 uv、私有 Python 3.12、MinerU、PaddleOCR 和模型。不会修改系统 Python；首次安装需要网络与额外磁盘空间。'
                  : '处理核心未连接。完整桌面安装包会附带该组件；请重新检测，或重新安装完整桌面版。开发者仍可在下方指定 CLI。',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            if (_diskBudgetLine() != null) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                _diskBudgetLine()!,
                key: const ValueKey('disk-budget-line'),
                style: TextStyle(
                  color: _diskInsufficient
                      ? ScribePalette.amber
                      : ScribePalette.mutedInk,
                  fontSize: ScribeType.caption,
                ),
              ),
            ],
            if (_diskInsufficient && _diskAdvice.isNotEmpty) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x1),
              Text(
                _diskAdvice,
                key: const ValueKey('disk-insufficient-advice'),
                style: TextStyle(
                  color: ScribePalette.amber,
                  fontSize: ScribeType.caption,
                ),
              ),
            ],
            if (_runtimeStatus?.models?.allCoreModelsPresent == true &&
                !_ocrRuntimeReady) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x2),
              const ScribeStatusPill(
                label: '模型已在本机，配置时将跳过下载',
                kind: ScribeStatusKind.success,
                icon: Icons.inventory_2_outlined,
              ),
            ],
            const SizedBox(height: ScribeSpacing.x3),
            Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x2,
              children: <Widget>[
                FilledButton.icon(
                  key: const ValueKey('initialize-runtime-button'),
                  // Issue #214: never start the first run when the runtime
                  // root drive cannot fit the estimated footprint.
                  onPressed:
                      _backendConnected &&
                          !_runtimeLoading &&
                          !_busy &&
                          !_diskInsufficient
                      ? _showInitialization
                      : null,
                  icon: const Icon(Icons.download),
                  label: Text(_ocrRuntimeReady ? '检查或修复环境' : '初始化环境'),
                ),
                OutlinedButton.icon(
                  onPressed: _runtimeLoading
                      ? null
                      : () => unawaited(_refreshRuntimeStatus()),
                  icon: const Icon(Icons.refresh),
                  label: const Text('重新检测'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _openRuntimeLocations({String modelsRoot = ''}) async {
    if (_busy || _runtimeLoading || _runtimeCleaning) {
      // Never swallow the request: say why the dialog did not open.
      _updateWorkspace(() {
        _notice = '正在检查环境，稍候即可切换模型目录；也可以点「刷新状态」重试。';
      });
      return;
    }
    final before = _runtimeLocations;
    final changed = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (context) => RuntimeLocationDialog(
        preferences: before,
        initialModelsRoot: modelsRoot,
        activeRuntimeRoot: _runtimeStatus?.runtimeRoot,
        filePicker: _filePicker,
        service: RuntimeLocationService(_rawCliExecutor, _cliExecutable),
        activate: (location) async {
          final result = await _settingsStore.activateRuntimeLocation(
            expected: before.active,
            next: location,
          );
          if (mounted && result.ok) {
            _updateWorkspace(
              () => _runtimeLocations = before.activate(location),
            );
          }
          return result;
        },
      ),
    );
    if (!mounted || changed != true) return;
    await _refreshRuntimeStatus();
    if (!mounted || !_ocrRuntimeReady) return;
    _updateWorkspace(() {
      _notice = '已切换运行环境，可以导入或继续处理书籍。';
      _selectedIndex = _pdfPath == null ? 0 : 1;
    });
  }

  /// Hands a discovered model directory to the existing, validated location
  /// dialog. That dialog runs `runtime-location-check` and, on confirm,
  /// `setup` against the candidate before activating it, so "reuse these
  /// models" can never point the app at a directory the CLI would reject.
  Future<void> _useDiscoveredModelLocation(ModelCandidate candidate) async {
    if (_busy || _runtimeLoading) return;
    final before = _runtimeLocations;
    _updateWorkspace(() {
      _notice =
          '即将复用本地模型：${candidate.root}。请确认后由环境检查与配置完成切换'
          '（不会删除或改写原模型目录）。';
      _discoveryReport = null;
    });
    if (before.active.usesExistingModels &&
        before.active.modelsRoot != candidate.root) {
      _updateWorkspace(() {
        _error =
            '当前已在复用另一个模型目录：${before.active.modelsRoot}。'
            '如需更换，请先在同一位置设置中改回默认，再切换新的模型目录。';
      });
      return;
    }
    await _openRuntimeLocations(modelsRoot: candidate.root);
  }

  Widget _buildRuntimeLocationTile() {
    final locations = _runtimeLocations;
    final active = locations.active;
    return ListTile(
      key: const ValueKey('runtime-location-settings'),
      leading: const Icon(Icons.folder_copy_outlined),
      title: const Text('运行环境与模型位置'),
      subtitle: Text(_runtimeLocationSubtitle(active)),
      trailing: const Icon(Icons.chevron_right),
      onTap: _busy || _runtimeLoading || _runtimeCleaning
          ? null
          : _openRuntimeLocations,
    );
  }

  String _runtimeLocationSubtitle(RuntimeLocation active) {
    if (active.isDefault) {
      return '当前使用默认位置。空间不足时可选另一块磁盘；已下载过的模型可以自动复用。';
    }
    return '运行目录：${active.runtimeRoot.isEmpty ? "系统默认" : active.runtimeRoot}\n'
        '模型目录：${active.usesExistingModels ? active.modelsRoot : "由运行环境管理"}';
  }

  /// One-click "find models I already downloaded" from the settings page.
  Future<void> _findExistingModels() async {
    if (_busy || _discoveringModels) return;
    _updateWorkspace(() {
      _discoveringModels = true;
      _discoveryReport = null;
      _error = null;
    });
    try {
      final report = await _discoverExistingModels();
      if (!mounted) return;
      _updateWorkspace(() {
        _discoveringModels = false;
        _discoveryReport = report;
        _notice = report.candidates.isEmpty
            ? '没有在本机找到已下载的 OCR 模型；首次安装会正常下载。'
            : report.hasReusable
            ? '找到可复用的本地模型，可在下方一键切换，之后安装不会重复下载。'
            : '找到部分模型文件，但还不能直接复用；安装时会尽量复用已下载的缓存。';
      });
    } on Object catch (error) {
      if (!mounted) return;
      _updateWorkspace(() {
        _discoveringModels = false;
        _error = '查找本地模型失败：$error';
      });
    }
  }

  Future<void> _useDiscoveredModels(ModelCandidate candidate) =>
      _useDiscoveredModelLocation(candidate);

  /// Models currently on disk for the active runtime (may be null on old CLI).
  Widget _modelPresenceSummary() {
    final models = _runtimeStatus?.models;
    if (models == null) return const SizedBox.shrink();
    final downloaded = models.downloadedBackends;
    return Container(
      key: const ValueKey('model-presence-summary'),
      width: double.infinity,
      margin: const EdgeInsets.only(top: ScribeSpacing.x2),
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: downloaded.isEmpty
            ? ScribePalette.surfaceRaised
            : ScribePalette.successSurface,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(
          color: downloaded.isEmpty
              ? ScribePalette.border
              : ScribePalette.success.withValues(alpha: 0.3),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Icon(
                downloaded.isEmpty
                    ? Icons.cloud_download_outlined
                    : Icons.inventory_2_outlined,
                size: 18,
                color: downloaded.isEmpty
                    ? ScribePalette.mutedInk
                    : ScribePalette.success,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Text(
                  downloaded.isEmpty
                      ? '本机尚无 OCR 模型，首次安装需要下载'
                      : '已检测到本机模型：${models.downloadedLabel}',
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x1),
          Text(
            downloaded.isEmpty
                ? '模型下载完成后会保留在本机；以后重新安装会直接复用，不会重复下载。'
                : '重新初始化或修复时，这些模型会被直接复用，无需再次下载。',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          if (models.mineruPresent && models.mineruBytes > 0)
            Text(
              'MinerU 模型占用 ${formatBytes(models.mineruBytes)}'
              '${models.paddleVerified ? '；PaddleOCR 模型已通过完整性校验' : '；PaddleOCR 模型待校验'}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          if (models.paddlePresent && !models.paddleVerified)
            for (final problem in models.paddleProblems.take(2))
              Text(
                '· $problem',
                key: const ValueKey('model-presence-problem'),
                style: Theme.of(context).textTheme.bodySmall,
              ),
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x1,
            children: <Widget>[
              OutlinedButton.icon(
                key: const ValueKey('find-existing-models-button'),
                onPressed: _busy || _discoveringModels || _runtimeLoading
                    ? null
                    : _findExistingModels,
                icon: _discoveringModels
                    ? const SizedBox(
                        width: 14,
                        height: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.search, size: 18),
                label: Text(_discoveringModels ? '正在查找…' : '查找本机已有模型'),
              ),
            ],
          ),
          if (_discoveryReport != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x1),
            for (final candidate in _discoveryReport!.candidates.take(4))
              Padding(
                padding: const EdgeInsets.only(top: ScribeSpacing.x1),
                child: Row(
                  children: <Widget>[
                    Icon(
                      candidate.reusable
                          ? Icons.check_circle_outline
                          : Icons.folder_open,
                      size: 16,
                      color: candidate.reusable
                          ? ScribePalette.success
                          : ScribePalette.mutedInk,
                    ),
                    const SizedBox(width: ScribeSpacing.x2),
                    Expanded(
                      child: Text(
                        '${candidate.root}'
                        '${candidate.backendLabel.isEmpty ? '' : '（${candidate.backendLabel}）'}',
                        style: Theme.of(context).textTheme.bodySmall,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                    if (candidate.reusable)
                      TextButton(
                        key: ValueKey('settings-use-models-${candidate.root}'),
                        onPressed: _busy
                            ? null
                            : () => _useDiscoveredModels(candidate),
                        child: const Text('复用它'),
                      ),
                  ],
                ),
              ),
            if (_discoveryReport!.candidates.isEmpty)
              Text(
                '没有找到已下载的模型。若模型在其它磁盘，请用「复用已有模型目录」手动指定；'
                '安装器只会下载缺少的部分。',
                key: const ValueKey('model-discovery-empty'),
                style: Theme.of(context).textTheme.bodySmall,
              ),
          ],
        ],
      ),
    );
  }

  void _syncDeveloperOptionsTileController() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      try {
        if (_developerOptionsExpanded &&
            !_developerOptionsController.isExpanded) {
          _developerOptionsController.expand();
        } else if (!_developerOptionsExpanded &&
            _developerOptionsController.isExpanded) {
          _developerOptionsController.collapse();
        }
      } on Object {
        // ExpansionTile may not be mounted yet when on another workspace tab;
        // `initiallyExpanded` applies the tracked state once Settings opens.
      }
    });
  }

  Widget _buildSettingsPage() {
    return ScribePageBody(
      children: <Widget>[
        const ScribePageHeader(
          icon: Icons.settings_outlined,
          title: '设置',
          subtitle: '配置本机的处理核心、OCR 模型和复核选项。桌面安装包无需预装 Python。',
        ),
        const SizedBox(height: ScribeSpacing.x5),
        if (_settingsCorruption != null) ...<Widget>[
          _buildCorruptionCard(),
          const SizedBox(height: ScribeSpacing.x3),
        ],
        _buildInitializationCard(),
        const SizedBox(height: ScribeSpacing.x3),
        ScribeSectionCard(
          icon: Icons.inventory_2_outlined,
          title: '本地模型',
          description: '已下载的模型会被自动复用；换机器时可指向旧模型目录，避免重复下载。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              _modelPresenceSummary(),
              const SizedBox(height: ScribeSpacing.x2),
              _buildRuntimeLocationTile(),
              const SizedBox(height: ScribeSpacing.x2),
              Wrap(
                spacing: ScribeSpacing.x2,
                runSpacing: ScribeSpacing.x2,
                children: <Widget>[
                  OutlinedButton.icon(
                    key: const ValueKey('settings-repair-runtime'),
                    onPressed: _runtimeLoading ? null : _openRuntimeSetup,
                    icon: const Icon(Icons.build_outlined, size: 18),
                    label: const Text('检查或修复引擎'),
                  ),
                  OutlinedButton.icon(
                    key: const ValueKey('settings-reuse-models'),
                    onPressed: _busy || _runtimeLoading
                        ? null
                        : () => _openRuntimeLocations(),
                    icon: const Icon(Icons.folder_copy_outlined, size: 18),
                    label: const Text('复用已有模型目录'),
                  ),
                  OutlinedButton.icon(
                    key: const ValueKey('settings-runtime-health-quick'),
                    onPressed:
                        _backendConnected &&
                            !_runtimeLoading &&
                            !_busy &&
                            _runtimeStatus != null
                        ? _openRuntimeHealthCheck
                        : null,
                    icon: const Icon(Icons.fact_check_outlined, size: 18),
                    label: const Text('示例识别自检'),
                  ),
                  OutlinedButton.icon(
                    onPressed: _runtimeLoading
                        ? null
                        : () => unawaited(_refreshRuntimeStatus()),
                    icon: const Icon(Icons.refresh, size: 18),
                    label: const Text('刷新状态'),
                  ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: ScribeSpacing.x3),
        ScribeSectionCard(
          icon: Icons.smart_toy_outlined,
          title: 'AI 校对与视觉复核',
          description: '推荐通过 MCP 将校对任务外包给 OpenCode 等本地 Agent；内置 VLM 复核默认关闭。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Wrap(
                spacing: ScribeSpacing.x3,
                runSpacing: ScribeSpacing.x2,
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: <Widget>[
                  ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 520),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          'AI Agent 视觉校对接入 (MCP)',
                          style: Theme.of(context).textTheme.titleSmall,
                        ),
                        const SizedBox(height: ScribeSpacing.x05),
                        Text(
                          '生成 OpenCode / Claude Code / Cursor 接入配置与通用校对提示词，把人工校对外包给本地 Agent。',
                          style: Theme.of(context).textTheme.bodySmall,
                        ),
                      ],
                    ),
                  ),
                  FilledButton.tonalIcon(
                    key: const ValueKey('settings-open-mcp-setup'),
                    onPressed: _openMcpAgentSetup,
                    icon: const Icon(Icons.smart_toy_outlined, size: 18),
                    label: const Text('配置 MCP 接入'),
                  ),
                ],
              ),
              const Divider(height: ScribeSpacing.x5),
              Wrap(
                spacing: ScribeSpacing.x3,
                runSpacing: ScribeSpacing.x2,
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: <Widget>[
                  ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 520),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          '视觉模型复核',
                          style: Theme.of(context).textTheme.titleSmall,
                        ),
                        const SizedBox(height: ScribeSpacing.x05),
                        Text(
                          _vlmSettings.enabled
                              ? '已启用：处理时会按配置发送复核裁切图。'
                              : '默认关闭；未明确启用时不会发送复核裁切图。',
                          style: Theme.of(context).textTheme.bodySmall,
                        ),
                      ],
                    ),
                  ),
                  TextButton(
                    onPressed: _busy ? null : _openVlmSettings,
                    child: const Text('配置 VLM 复核'),
                  ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: ScribeSpacing.x3),
        ScribeSectionCard(
          icon: Icons.developer_mode_outlined,
          title: '高级 / 开发者选项',
          description: '日常阅读与转书无需修改；仅在排查环境、指定源码或清理临时文件时展开。',
          child: Theme(
            data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
            child: ExpansionTile(
              key: const ValueKey('settings-developer-advanced-tile'),
              controller: _developerOptionsController,
              maintainState: true,
              tilePadding: EdgeInsets.zero,
              childrenPadding: const EdgeInsets.only(top: ScribeSpacing.x2),
              initiallyExpanded: _developerOptionsExpanded,
              onExpansionChanged: (expanded) {
                _developerOptionsExpanded = expanded;
                _developerOptionsUserOverride = true;
              },
              title: const Text('展开环境诊断、命令行与后端源码配置'),
              subtitle: Text(
                '当前处理核心来源：$_backendOriginLabel',
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.mutedInk,
                ),
              ),
              children: <Widget>[
                _buildEnvironmentDetails(),
                const SizedBox(height: ScribeSpacing.x2),
                Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton.icon(
                    key: const ValueKey('settings-runtime-clean'),
                    onPressed: _runtimeLoading || _runtimeCleaning
                        ? null
                        : _cleanRuntimeArtifacts,
                    icon: _runtimeCleaning
                        ? const SizedBox(
                            width: 14,
                            height: 14,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(Icons.delete_sweep_outlined, size: 18),
                    label: const Text('清理临时文件（保留模型与缓存）'),
                  ),
                ),
                const Divider(),
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('命令行工具'),
                  subtitle: Text(
                    '$_cliExecutable\n来源：$_backendOriginLabel'
                    '${_cliProbeMessage == null ? '' : '\n$_cliProbeMessage '}',
                  ),
                  trailing: IconButton(
                    icon: const Icon(Icons.edit),
                    tooltip: '手动指定命令行工具',
                    onPressed: _busy || _cliProbing ? null : _editCliExecutable,
                  ),
                ),
                const Divider(),
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('运行时配置 (setup)'),
                  subtitle: const Text('查看后端、阶段与步骤进度，或修复单个后端'),
                  trailing: _runtimeLoading
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.play_arrow),
                  onTap: _runtimeLoading ? null : _openRuntimeSetup,
                ),
                const SizedBox(height: ScribeSpacing.x2),
                _buildBackendEnvironmentCard(),
                if (_runtimeStatus != null) ...<Widget>[
                  const SizedBox(height: ScribeSpacing.x2),
                  _buildRuntimeStatusDetailsCard(),
                ],
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildRuntimeStatusDetailsCard() {
    final status = _runtimeStatus!;
    return ScribeSectionCard(
      icon: Icons.dns_outlined,
      title: '运行时状态（只读）',
      description: '用于排查问题；普通使用无需修改这里。',
      child: Theme(
        data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
        child: ExpansionTile(
          tilePadding: EdgeInsets.zero,
          childrenPadding: EdgeInsets.zero,
          title: const Text('展开详细状态'),
          subtitle: Text(
            '根目录：${status.runtimeRoot}',
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
          ),
          children: <Widget>[
            Text('存在：${status.runtimeRootExists}'),
            Text('uv 可用：${status.uvAvailable}'),
            if (status.disk != null)
              Text(
                '磁盘：${status.disk!.path} 剩余 '
                '${formatBytes(status.disk!.freeBytes)} / 共 '
                '${formatBytes(status.disk!.totalBytes)}'
                '（首跑预估需要 ${formatBytes(status.disk!.requiredBytes)}）',
                key: const ValueKey('runtime-disk-line'),
                style: TextStyle(
                  fontSize: ScribeType.caption,
                  color: status.disk!.sufficient
                      ? ScribePalette.mutedInk
                      : Theme.of(context).colorScheme.error,
                ),
              ),
            const SizedBox(height: ScribeSpacing.x2),
            Text('后端：', style: const TextStyle(fontWeight: FontWeight.w600)),
            ...status.backends.entries.map(
              (entry) => Padding(
                padding: const EdgeInsets.only(
                  left: ScribeSpacing.x4,
                  top: ScribeSpacing.x1,
                ),
                child: Text(
                  '${_backendDisplayLabel(entry.key)}: ${_backendStateLabel(entry.value)} '
                  '${entry.value.environmentExists ? '' : '(环境未安装)'}'
                  '${entry.value.optional ? ' · 可选引擎' : ''}'
                  '${_backendEstimateSuffix(entry.value)}',
                  key: ValueKey('runtime-backend-${entry.key}'),
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.mutedInk,
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  // ============================================================ 后端环境

  String get _backendVenvDirectory =>
      _provisioner.defaultVenvDirectory(_settingsStore.settingsDirectory.path);

  Widget _buildBackendEnvironmentCard() {
    return Card(
      child: Padding(
        padding: EdgeInsets.all(ScribeSpacing.x4),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            const Text(
              '后端环境（Python 虚拟环境）',
              style: TextStyle(fontWeight: FontWeight.w600),
            ),
            const SizedBox(height: ScribeSpacing.x1),
            Text(
              '无需手动执行命令行：直接点击'
              '“自动创建后端环境”，客户端会检测 Python 和源码目录，安装后端并接着配置 OCR。'
              '完整桌面安装包自带后端，无需此步骤。',
              style: TextStyle(
                color: ScribePalette.mutedInk,
                fontSize: ScribeType.caption,
              ),
            ),
            const SizedBox(height: ScribeSpacing.x2),
            Text(
              'Python 解释器：${_backendPython.isEmpty ? '未设置（将自动检测系统 Python）' : _backendPython}',
              style: const TextStyle(fontSize: ScribeType.caption),
            ),
            Text(
              '源码目录：${_backendSourcePath.isEmpty ? '未设置（将自动向上检测）' : _backendSourcePath}',
              style: const TextStyle(fontSize: ScribeType.caption),
            ),
            Text(
              '虚拟环境目录：$_backendVenvDirectory',
              style: TextStyle(
                color: ScribePalette.mutedInk,
                fontSize: ScribeType.caption,
              ),
            ),
            const SizedBox(height: ScribeSpacing.x3),
            Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x2,
              children: <Widget>[
                OutlinedButton.icon(
                  onPressed: _backendBusy ? null : _pickBackendPython,
                  icon: const Icon(Icons.edit),
                  label: const Text('选择 Python 解释器'),
                ),
                OutlinedButton.icon(
                  onPressed: _backendBusy ? null : _pickBackendSourcePath,
                  icon: const Icon(Icons.folder_open),
                  label: const Text('选择源码目录'),
                ),
                FilledButton.icon(
                  key: const ValueKey('provision-backend-button'),
                  onPressed: _backendBusy || _busy
                      ? null
                      : () => unawaited(_provisionBackendEnvironment()),
                  icon: const Icon(Icons.build),
                  label: const Text('自动创建后端环境'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _pickBackendPython() async {
    final value = await _promptString(
      'Python 解释器路径',
      _backendPython.isEmpty ? 'python3' : _backendPython,
    );
    if (!mounted || value == null || value.trim().isEmpty) return;
    final candidate = value.trim();
    // Validate before persisting (issue #221): a Python path that cannot
    // even answer `--version` is rejected and the old value stays in effect.
    _updateWorkspace(() {
      _cliProbing = true;
      _cliProbeMessage = '正在检测 Python：$candidate';
      _error = null;
    });
    final probe = await const CliPathValidator(
      probeArguments: <String>['--version'],
    ).probe(candidate);
    if (!mounted) return;
    if (!probe.ok) {
      _updateWorkspace(() {
        _cliProbing = false;
        _cliProbeMessage = null;
        _error = '未保存 Python 路径（旧配置保持不变）。${probe.hint ?? ''}';
      });
      return;
    }
    final result = await _settingsStore.saveBackendPython(candidate);
    if (!mounted) return;
    if (!result.ok) {
      _updateWorkspace(() {
        _cliProbing = false;
        _cliProbeMessage = null;
        _error = '保存 Python 路径失败：${result.error}。输入已保留，可重试。';
      });
      return;
    }
    _updateWorkspace(() {
      _cliProbing = false;
      _backendPython = candidate;
      _cliProbeMessage = 'Python 检测通过：${probe.output.split('\n').first}';
      _error = null;
    });
  }

  Future<void> _pickBackendSourcePath() async {
    final picked = await _filePicker.getDirectoryPath(
      dialogTitle: '选择 ScribeForge 源码仓库目录（包含 pyproject.toml）',
    );
    if (picked == null || picked.trim().isEmpty) return;
    final result = await _settingsStore.saveBackendSourcePath(picked.trim());
    if (!mounted) return;
    if (!result.ok) {
      _updateWorkspace(() => _error = '保存源码目录失败：${result.error}。输入已保留，可重试。');
      return;
    }
    _updateWorkspace(() {
      _backendSourcePath = picked.trim();
      _error = null;
    });
  }

  Future<void> _provisionBackendEnvironment() async {
    if (_backendBusy) return;
    _updateWorkspace(() {
      _backendBusy = true;
      _error = null;
    });
    var connected = false;
    try {
      connected = await _createBackendEnvironment();
    } on Object catch (error) {
      if (mounted) _updateWorkspace(() => _error = '无法配置 Python 后端：$error');
    } finally {
      if (mounted) _updateWorkspace(() => _backendBusy = false);
    }
    if (!mounted || !connected) return;
    if (_ocrRuntimeReady) {
      _continueAfterRuntimeSetup();
    } else {
      await _openRuntimeSetup();
    }
  }

  Future<bool> _createBackendEnvironment() async {
    var python = _backendPython.trim();
    var pythonArgs = <String>[];
    if (python.isEmpty) {
      // #184: never ask a novice for a path — probe the system first.
      final detected = await _pythonLocator.detect();
      if (!mounted) return false;
      if (detected == null) {
        await showDialog<void>(
          context: context,
          builder: (context) => AlertDialog(
            title: const Text('未检测到 Python 3'),
            content: const SingleChildScrollView(
              child: Text(
                '已自动尝试 py -3、python3、python 以及常见安装路径，均未找到可用的 Python 3。\n\n'
                '请安装 Python 3.10 或更高版本后重试：\n'
                '• Windows：winget install Python.Python.3.12，或从 python.org 安装并勾选 '
                '“Add python.exe to PATH”\n'
                '• macOS：brew install python@3.12\n'
                '• Linux：sudo apt install python3 python3-venv\n\n'
                '也可以点击“选择 Python 解释器”手动指定已有安装的路径（高级用户）。',
              ),
            ),
            actions: <Widget>[
              TextButton(
                onPressed: () => Navigator.pop(context),
                child: const Text('知道了'),
              ),
            ],
          ),
        );
        return false;
      }
      python = detected.executable;
      pythonArgs = detected.arguments;
      _updateWorkspace(() => _notice = '自动检测到系统 Python：${detected.label}');
    }
    var sourcePath = _backendSourcePath.trim();
    if (sourcePath.isEmpty) {
      final detected = await _provisioner.detectBackendSourcePath();
      if (detected != null) {
        sourcePath = detected;
      } else {
        if (!mounted) return false;
        final picked = await _filePicker.getDirectoryPath(
          dialogTitle: '选择 ScribeForge 源码仓库目录（包含 pyproject.toml）',
        );
        if (!mounted || picked == null || picked.trim().isEmpty) return false;
        sourcePath = picked.trim();
      }
    }
    if (!mounted) return false;
    final result = await _provisioner.provision(
      pythonExecutable: python,
      pythonArgs: pythonArgs,
      backendSourcePath: sourcePath,
      venvDirectory: _backendVenvDirectory,
    );
    if (!mounted) return false;
    if (!result.ok) {
      await showDialog<void>(
        context: context,
        builder: (context) => AlertDialog(
          title: const Text('后端环境创建失败'),
          content: SingleChildScrollView(
            child: SelectableText('${result.error ?? '未知错误'}\n\n${result.log}'),
          ),
          actions: <Widget>[
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('关闭'),
            ),
          ],
        ),
      );
      return false;
    }

    // Keep the detected launcher automatic: saving just `py` would lose
    // its `-3` argument on the next rebuild.
    final sourceSave = await _settingsStore.saveBackendSourcePath(sourcePath);
    final cliSave = await _settingsStore.saveCliExecutable(
      result.cliExecutable,
    );
    final resolution = await _backendResolver.resolve(result.cliExecutable);
    if (!mounted) return false;
    _updateWorkspace(() {
      _backendSourcePath = sourcePath;
      _cliExecutable = resolution.executable;
      _backendResolution = resolution;
      _notice = 'Python 后端已就绪，正在检查 OCR 环境。';
    });
    await _refreshRuntimeStatus();
    await _refreshStatus();
    await _refreshReviewQueue();
    if (!mounted) return false;
    if (!sourceSave.ok || !cliSave.ok) {
      final failed = !sourceSave.ok ? sourceSave.error : cliSave.error;
      _updateWorkspace(() => _error = '后端已连接，但保存路径失败：$failed。');
    }
    return _backendConnected;
  }

  /// 简单的文本输入对话框。
  String get _backendOriginLabel => switch (_backendResolution?.origin) {
    DesktopBackendOrigin.bundled => '内置核心',
    DesktopBackendOrigin.provisionedVenv => '已初始化的本地环境',
    DesktopBackendOrigin.custom => '自定义路径',
    DesktopBackendOrigin.developmentPath => 'PATH 开发模式',
    null => '未检测',
  };

  Widget _buildCorruptionCard() {
    final corruption = _settingsCorruption!;
    return Card(
      color: ScribePalette.amberSurface,
      child: Padding(
        padding: EdgeInsets.all(ScribeSpacing.x3),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Icon(Icons.warning_amber_rounded, color: ScribePalette.amber),
            const SizedBox(width: ScribeSpacing.x2),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    corruption.message,
                    style: TextStyle(
                      color: ScribePalette.amber,
                      fontSize: ScribeType.label,
                    ),
                  ),
                  const SizedBox(height: ScribeSpacing.x1),
                  Text(
                    '${corruption.backedUp ? '备份文件' : '原文件'}：${corruption.backupPath}',
                    style: TextStyle(
                      color: ScribePalette.mutedInk,
                      fontSize: ScribeType.caption,
                    ),
                  ),
                ],
              ),
            ),
            if (corruption.backedUp)
              TextButton(
                onPressed: () {
                  _settingsStore.clearPendingCorruption();
                  _updateWorkspace(() => _settingsCorruption = null);
                },
                child: const Text('知道了'),
              ),
          ],
        ),
      ),
    );
  }

  /// Prompts for a custom CLI path and validates it *before* persisting
  /// (issue #221): an invalid path is never saved and the old configured
  /// value stays in effect.
  Future<void> _editCliExecutable() async {
    final value = await _promptString('命令行工具路径', _cliExecutable);
    if (!mounted || value == null || value.trim().isEmpty) return;
    final candidate = value.trim();
    _updateWorkspace(() {
      _cliProbing = true;
      _cliProbeMessage = '正在检测：$candidate';
      _error = null;
    });
    final probe = await _cliPathValidator.probe(candidate);
    if (!mounted) return;
    if (!probe.ok) {
      _updateWorkspace(() {
        _cliProbing = false;
        _cliProbeMessage = '无法运行：${probe.status.name}';
        _error = '未保存命令行工具路径（旧配置保持不变）。${probe.hint ?? ''}';
      });
      return;
    }
    final saved = await _settingsStore.saveCliExecutable(candidate);
    if (!mounted) return;
    if (!saved.ok) {
      _updateWorkspace(() {
        _cliProbing = false;
        _cliProbeMessage = null;
        _error = '检测通过但保存失败：${saved.error}。输入已保留，可重试。';
      });
      return;
    }
    final venvCliPath = BackendVenvPaths(_backendVenvDirectory).cliExecutable;
    final resolution = await _backendResolver.resolve(
      candidate,
      venvCliPath: venvCliPath,
    );
    if (!mounted) return;
    _updateWorkspace(() {
      _cliProbing = false;
      _cliExecutable = resolution.executable;
      _backendResolution = resolution;
      _cliProbeMessage = probe.hint;
    });
    await _refreshRuntimeStatus();
    await _refreshStatus();
    await _refreshReviewQueue();
  }
}

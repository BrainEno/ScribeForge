part of 'unified_workspace.dart';

extension _WorkspaceProject on _UnifiedWorkspaceState {
  Future<void> _refreshStatus({bool waitForInFlight = false}) async {
    if (_projectStorePath == null) return;
    if (_statusLoading) {
      if (!waitForInFlight) return;
      while (mounted && _statusLoading) {
        await Future<void>.delayed(const Duration(milliseconds: 50));
      }
      if (!mounted) return;
    }
    final storePath = _projectStorePath;
    final sourcePath = _pdfPath;
    if (storePath == null) return;
    final version = ++_statusRequestVersion;
    _updateWorkspace(() => _statusLoading = true);
    try {
      final databasePath = ScribeForgeCli.joinPath(
        storePath,
        'project.sqlite3',
      );
      if (!await _fileSystem.fileExists(databasePath)) {
        if (!mounted || version != _statusRequestVersion) return;
        _updateWorkspace(() {
          _projectStatus = null;
          _projectSourceMatches = true;
          _projectCanExport = true;
          _projectSourceMismatchMessage = null;
          _error = null;
        });
        return;
      }
      final arguments = ScribeForgeCli.statusArguments(storePath: storePath);
      final buffer = StringBuffer();
      final exitCode = await _cliExecutor.run(
        executable: _cliExecutable,
        arguments: arguments,
        onOutput: buffer.write,
        onError: buffer.write,
      );
      if (!mounted || version != _statusRequestVersion) return;
      if (exitCode != 0) {
        _updateWorkspace(() {
          _projectSourceMatches = false;
          _projectCanExport = false;
          _projectSourceMismatchMessage = '无法核对项目和源文件，请重试检查。';
          final detail = buffer.toString().trim();
          _error =
              '读取项目状态失败（退出码 $exitCode）${detail.isEmpty ? '，未返回详细信息' : '：$detail'}';
        });
        return;
      }

      final projects = ProjectStatusSnapshot.listFromJsonText(
        buffer.toString(),
      );
      var selected = sourcePath == null
          ? null
          : ProjectStatusSnapshot.fromJsonText(
              buffer.toString(),
              sourcePath: sourcePath,
            );
      if (selected == null && projects.length == 1) selected = projects.single;

      var sourceMatches = false;
      var exportAllowed = false;
      String? mismatchMessage = '此存储目录没有与所选源文件匹配的唯一项目。';
      if (selected != null && sourcePath != null) {
        final verification = await _verifyProjectSource(
          selected,
          sourcePath,
          projectCount: projects.length,
        );
        sourceMatches = verification.sourceMatches;
        exportAllowed = verification.exportAllowed;
        mismatchMessage = verification.mismatchMessage;
      }
      _updateWorkspace(() {
        _projectStatus = selected;
        _projectSourceMatches =
            projects.isEmpty || (selected != null && sourceMatches);
        _projectCanExport =
            projects.isEmpty || (selected != null && exportAllowed);
        _projectSourceMismatchMessage =
            projects.isEmpty || (selected != null && sourceMatches)
            ? null
            : mismatchMessage;
        if (selected != null && _exportTitleController.text.trim().isEmpty) {
          _exportTitleController.text = selected.title;
        }
        _error = null;
      });
    } catch (exc) {
      if (!mounted || version != _statusRequestVersion) return;
      _updateWorkspace(() {
        _projectSourceMatches = false;
        _projectCanExport = false;
        _projectSourceMismatchMessage = '无法核对项目和源文件，请重试检查。';
        _error = '读取项目状态失败：$exc';
      });
    } finally {
      if (mounted && version == _statusRequestVersion) {
        _updateWorkspace(() => _statusLoading = false);
      }
    }
  }

  void _clearSourceHashCache() {
    _sourceHashCachePath = null;
    _sourceHashCacheSize = null;
    _sourceHashCacheModifiedMillis = null;
    _sourceHashCacheValue = null;
  }

  Future<String?> _sourceSha256(String sourcePath) async {
    final stat = await _fileSystem.stat(sourcePath);
    if (stat == null) return null;
    final modifiedMillis = stat.modifiedMilliseconds;
    if (_sourceHashCachePath == sourcePath &&
        _sourceHashCacheSize == stat.size &&
        _sourceHashCacheModifiedMillis == modifiedMillis) {
      return _sourceHashCacheValue;
    }
    final digest = (await sha256.bind(_fileSystem.openRead(sourcePath)).first)
        .toString();
    _sourceHashCachePath = sourcePath;
    _sourceHashCacheSize = stat.size;
    _sourceHashCacheModifiedMillis = modifiedMillis;
    _sourceHashCacheValue = digest;
    return digest;
  }

  // ---------------------------------------------------------------- runtime

  Future<void> _pickPdf() async {
    final sourcePath = await _filePicker.pickFile(
      allowedExtensions: <String>['pdf', 'png', 'jpg', 'jpeg'],
    );
    if (!mounted || sourcePath == null) return;
    final storePath = ScribeForgeCli.defaultStorePath(sourcePath);
    final filename = File(sourcePath).uri.pathSegments.last;
    final extension = filename.lastIndexOf('.');
    final title = extension > 0 ? filename.substring(0, extension) : filename;
    _clearSourceHashCache();
    _updateWorkspace(() {
      _statusRequestVersion++;
      _statusLoading = false;
      _pdfPath = sourcePath;
      _exportTitleController.text = title;
      _exportOutputDirectory = null;
      _exportOutputController.clear();
      _projectStorePath = storePath;
      _projectSourceMatches = true;
      _projectCanExport = true;
      _projectSourceMismatchMessage = null;
      _projectStatus = null;
      _resetReviewForProject();
      _error = null;
      _notice = null;
    });
    _rememberProjectStore(storePath);
    await _refreshStatus();
    await _refreshReviewQueue();
  }

  /// Record [storePath] as the newest entry in the project library.
  ///
  /// The library is what makes "已导入的书籍" a list instead of a single
  /// remembered path: without it, closing the app loses every project except
  /// the last one and the user has to hunt for the folder again.
  void _rememberProjectStore(String storePath) {
    // Prefer what the project itself reports, then the export title the user
    // may have edited, and only then the folder name.
    final statusTitle = _projectStatus?.title.trim() ?? '';
    final exportedTitle = _exportTitleController.text.trim();
    final title = statusTitle.isNotEmpty
        ? statusTitle
        : exportedTitle.isNotEmpty
        ? exportedTitle
        : defaultProjectTitle(storePath);
    final project = RecentProject(
      storePath: storePath,
      title: title,
      lastOpened: DateTime.now(),
      sourcePath: _pdfPath,
    );
    final next = _recentProjects.upsert(project);
    _updateWorkspace(() {
      _recentProjects = next;
      _recentProjectsLoading = false;
    });
    unawaited(
      _settingsStore.rememberProject(project).then((result) {
        if (!result.ok && mounted) {
          _updateWorkspace(() => _error = '保存最近项目失败：${result.error}');
        }
      }),
    );
  }

  /// Open a library entry. A missing project is reported and forgotten rather
  /// than opening a store that cannot work.
  Future<void> _openRecentProject(RecentProject project) async {
    if (!project.existsOnDisk()) {
      _updateWorkspace(
        () => _error =
            '项目文件夹已不存在或不是 ScribeForge 项目：'
            '${project.storePath}',
      );
      return;
    }
    await _openProjectAt(project.storePath);
  }

  /// Forget a library entry without touching the project on disk.
  Future<void> _forgetRecentProject(RecentProject project) async {
    final next = _recentProjects.remove(project.storePath);
    _updateWorkspace(() => _recentProjects = next);
    final result = await _settingsStore.forgetProject(project.storePath);
    if (!mounted) return;
    if (!result.ok) {
      _updateWorkspace(() => _error = '移除最近项目失败：${result.error}');
      return;
    }
    _updateWorkspace(() => _notice = '已从最近项目移除「${project.title}」，磁盘上的项目未删除。');
  }

  /// Drop entries whose store or database is gone.
  ///
  /// Only the ones that no longer resolve are pruned; an unplugged drive is
  /// indistinguishable from a deleted folder, so the UI keeps showing the rest
  /// and reports the missing entry inline instead of failing the whole list.
  Future<void> _pruneMissingRecentProjects() async {
    if (_recentProjects.isEmpty) return;
    final present = _recentProjects.withoutMissing();
    if (present.length == _recentProjects.length) return;
    final result = await _settingsStore.saveRecentProjects(present);
    if (!mounted) return;
    if (!result.ok) {
      _updateWorkspace(() => _error = '清理失效项目失败：${result.error}');
      return;
    }
    _updateWorkspace(() => _recentProjects = present);
  }

  Future<void> _openProject() async {
    final storePath = await _filePicker.getDirectoryPath(
      dialogTitle: '选择 ScribeForge 项目文件夹',
    );
    if (!mounted || storePath == null) return;
    await _openProjectAt(storePath);
  }

  Future<({bool sourceMatches, bool exportAllowed, String? mismatchMessage})>
  _verifyProjectSource(
    ProjectStatusSnapshot selected,
    String sourcePath, {
    required int projectCount,
  }) async {
    final pathMatches = selected.sourcePathMatches(sourcePath);
    final sourceExists = await _fileSystem.fileExists(sourcePath);
    final sourceHash = pathMatches && sourceExists
        ? await _sourceSha256(sourcePath)
        : null;
    final hashMatches =
        sourceHash != null && selected.sourceHashMatches(sourceHash);
    final sourceMatches = projectCount == 1 && pathMatches && hashMatches;
    final exportAllowed =
        projectCount == 1 && pathMatches && (!sourceExists || hashMatches);
    String? mismatchMessage;
    if (projectCount > 1) {
      mismatchMessage = '项目存储包含多个项目；请打开每本书各自的项目文件夹。';
    } else if (!pathMatches) {
      mismatchMessage = '所选源文件路径与项目记录不一致；请重新选择原文件或新建项目。';
    } else if (!sourceExists) {
      mismatchMessage = '找不到项目记录的源文件；请重新关联原文件。';
    } else if (!hashMatches) {
      mismatchMessage = '源文件内容与项目记录的 SHA-256 不一致，已阻止继续处理。';
    }
    return (
      sourceMatches: sourceMatches,
      exportAllowed: exportAllowed,
      mismatchMessage: mismatchMessage,
    );
  }

  String _normalizeStorePathInput(String path) {
    var trimmed = path.trim();
    while (trimmed.length > 1 &&
        (trimmed.endsWith('/') || trimmed.endsWith(r'\'))) {
      // Preserve Windows drive root such as "C:\".
      if (trimmed.length == 3 && trimmed[1] == ':') break;
      trimmed = trimmed.substring(0, trimmed.length - 1);
    }
    return trimmed;
  }

  /// Validates and loads the project store at [storePath]; shared by the
  /// file picker and the one-click "继续上次项目" resume action.
  Future<void> _openProjectAt(
    String storePath, {
    bool resumeWorkflow = false,
  }) async {
    final normalizedStore = _normalizeStorePathInput(storePath);
    _updateWorkspace(() {
      _busy = true;
      _error = null;
      _notice = resumeWorkflow ? '正在恢复上次项目并检查断点进度…' : '正在打开项目…';
    });

    ProjectResumePlan? resumePlan;
    var openedPreDbSource = false;
    try {
      final databasePath = ScribeForgeCli.joinPath(
        normalizedStore,
        'project.sqlite3',
      );
      if (!await _fileSystem.fileExists(databasePath)) {
        if (!mounted) return;
        if (resumeWorkflow) {
          RecentProject? matched;
          for (final entry in _recentProjects.entries) {
            if (RecentProject.samePath(entry.storePath, normalizedStore)) {
              matched = entry;
              break;
            }
          }
          final sourcePath = matched?.sourcePath?.trim();
          if (sourcePath != null &&
              sourcePath.isNotEmpty &&
              await _fileSystem.fileExists(sourcePath)) {
            if (!mounted) return;
            _clearSourceHashCache();
            _updateWorkspace(() {
              _statusRequestVersion++;
              _statusLoading = false;
              _pdfPath = sourcePath;
              _projectStorePath = normalizedStore;
              _projectStatus = null;
              _projectSourceMatches = true;
              _projectCanExport = true;
              _projectSourceMismatchMessage = null;
              _resetReviewForProject();
              _selectedIndex = 1;
              _notice = '已恢复上次选择的书籍，准备从头开始处理…';
              _error = null;
            });
            openedPreDbSource = true;
            return;
          }
        }
        _updateWorkspace(() {
          _notice = null;
          _error = resumeWorkflow
              ? '找不到上次的项目数据库（$normalizedStore），可能已被移动或删除。'
              : '所选文件夹中没有 ScribeForge 项目数据库。';
        });
        return;
      }

      _clearSourceHashCache();
      _updateWorkspace(() {
        _statusRequestVersion++;
        _statusLoading = false;
        _projectStorePath = normalizedStore;
        _pdfPath = null;
        _exportOutputDirectory = null;
        _exportOutputController.clear();
        _projectStatus = null;
        _projectSourceMatches = false;
        _projectCanExport = false;
        _projectSourceMismatchMessage = null;
        _resetReviewForProject();
      });

      final buffer = StringBuffer();
      final exitCode = await _cliExecutor.run(
        executable: _cliExecutable,
        arguments: ScribeForgeCli.statusArguments(storePath: normalizedStore),
        onOutput: buffer.write,
        onError: buffer.write,
      );
      if (!mounted) return;
      if (exitCode != 0) {
        final detail = buffer.toString().trim();
        _updateWorkspace(() {
          _notice = null;
          _error = detail.isEmpty ? '读取项目状态失败（退出码 $exitCode）。' : detail;
        });
        return;
      }
      final projects = ProjectStatusSnapshot.listFromJsonText(
        buffer.toString(),
      );
      if (projects.length != 1) {
        _updateWorkspace(() {
          _notice = null;
          _error = projects.isEmpty
              ? '所选项目文件夹还没有导入书籍。'
              : '该文件夹包含多个项目；请打开每本书各自的项目文件夹。';
        });
        return;
      }
      final project = projects.single;
      final verification = await _verifyProjectSource(
        project,
        project.sourceUri,
        projectCount: 1,
      );
      if (!mounted) return;
      _updateWorkspace(() {
        _pdfPath = project.sourceUri;
        _projectStatus = project;
        _projectSourceMatches = verification.sourceMatches;
        _projectCanExport = verification.exportAllowed;
        _projectSourceMismatchMessage = verification.sourceMatches
            ? null
            : verification.mismatchMessage;
        _exportTitleController.text = project.title;
        _error = null;
      });
      _rememberProjectStore(normalizedStore);
      await _refreshReviewQueue();
      if (!mounted) return;

      if (resumeWorkflow) {
        resumePlan = planProjectResume(
          status: project,
          sourceMatches: verification.sourceMatches,
          backendConnected: _backendConnected,
          runtimeReady: _ocrRuntimeReady,
        );
        _updateWorkspace(() {
          _selectedIndex = resumePlan!.targetTabIndex;
          _notice = resumePlan.notice;
        });
      } else {
        _updateWorkspace(() {
          _selectedIndex = 0;
          _notice = '已打开项目「${project.title}」。';
        });
      }
    } catch (exc) {
      if (!mounted) return;
      _updateWorkspace(() {
        _notice = null;
        _error = '打开项目失败：$exc';
      });
    } finally {
      if (mounted) _updateWorkspace(() => _busy = false);
    }

    if (!mounted) return;
    if (openedPreDbSource) {
      if (_backendConnected && _ocrRuntimeReady) {
        await _runProcess();
      }
      return;
    }
    if (resumePlan != null && resumePlan.autoRunProcess && _error == null) {
      await _runProcess();
    }
  }

  Future<void> _chooseProjectStoreDirectory() async {
    final storePath = await _filePicker.getDirectoryPath(
      dialogTitle: '选择项目存储目录',
    );
    if (!mounted || storePath == null) return;
    _updateWorkspace(() {
      _statusRequestVersion++;
      _statusLoading = false;
      _projectStorePath = storePath;
      _projectStatus = null;
      _exportOutputDirectory = null;
      _exportOutputController.clear();
      _projectSourceMatches = true;
      _projectCanExport = true;
      _projectSourceMismatchMessage = null;
      _resetReviewForProject();
    });
    await _refreshStatus();
    await _refreshReviewQueue();
  }

  Future<void> _relinkSource() async {
    final storePath = _projectStorePath;
    if (storePath == null) return;
    final sourcePath = await _filePicker.pickFile(
      dialogTitle: '重新关联原始 PDF 或页面图像',
      allowedExtensions: <String>['pdf', 'png', 'jpg', 'jpeg'],
    );
    if (!mounted || sourcePath == null) return;
    _updateWorkspace(() => _busy = true);
    try {
      final buffer = StringBuffer();
      final exitCode = await _cliExecutor.run(
        executable: _cliExecutable,
        arguments: ScribeForgeCli.relinkSourceArguments(
          storePath: storePath,
          sourcePath: sourcePath,
        ),
        onOutput: buffer.write,
        onError: buffer.write,
      );
      if (!mounted) return;
      if (exitCode == 0) {
        _clearSourceHashCache();
        _updateWorkspace(() {
          _pdfPath = sourcePath;
          _projectSourceMatches = true;
          _projectCanExport = true;
          _projectSourceMismatchMessage = null;
          _notice = '原始文件已重新关联；SHA-256 匹配，现有处理证据未更改。';
          _error = null;
        });
        await _refreshStatus();
      } else {
        _updateWorkspace(() => _error = buffer.toString().trim());
      }
    } catch (exc) {
      if (!mounted) return;
      _updateWorkspace(() => _error = '重新关联源文件失败：$exc');
    } finally {
      if (mounted) _updateWorkspace(() => _busy = false);
    }
  }

  void _openOcrEvidence() {
    final path = _projectStorePath;
    final project = _projectStatus;
    if (path == null || project == null || _busy) return;
    final evidence = OcrEvidenceService(
      executor: _cliExecutor,
      executable: _cliExecutable,
      storePath: path,
      projectId: project.projectId,
    );
    unawaited(
      Navigator.of(context).push<void>(
        MaterialPageRoute<void>(
          builder: (_) => OcrEvidenceBrowser(service: evidence),
        ),
      ),
    );
  }

  Widget _buildLibraryPage() {
    final onboarding = _firstRunOnboarding();
    final primaryColumn = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Wrap(
          spacing: ScribeSpacing.x3,
          runSpacing: ScribeSpacing.x2,
          children: <Widget>[
            FilledButton.icon(
              icon: const Icon(Icons.add),
              label: const Text('导入书籍'),
              onPressed: _busy
                  ? null
                  : () async {
                      await _pickPdf();
                      if (mounted && _pdfPath != null) {
                        _updateWorkspace(() => _selectedIndex = 1);
                      }
                    },
            ),
            OutlinedButton.icon(
              icon: const Icon(Icons.folder_open),
              label: const Text('打开项目文件夹'),
              onPressed: _busy ? null : _openProject,
            ),
            if (_projectStatus != null)
              OutlinedButton.icon(
                key: const ValueKey('open-ocr-evidence'),
                icon: const Icon(Icons.manage_search),
                label: const Text('浏览 OCR 证据'),
                onPressed: _busy ? null : _openOcrEvidence,
              ),
          ],
        ),
        const SizedBox(height: ScribeSpacing.x6),
        if (_statusLoading && _projectStatus == null)
          const LinearProgressIndicator()
        else ...<Widget>[
          if (_projectStatus != null) _buildProjectStatusCard(),
          if (_recentProjects.isNotEmpty) ...<Widget>[
            if (_projectStatus != null)
              const SizedBox(height: ScribeSpacing.x6),
            _buildRecentProjectsList(),
          ] else if (_projectStatus == null && !_recentProjectsLoading)
            const Card(
              child: Padding(
                padding: EdgeInsets.symmetric(
                  vertical: ScribeSpacing.x12,
                  horizontal: ScribeSpacing.x6,
                ),
                child: ScribeEmptyState(
                  icon: Icons.library_books_outlined,
                  title: '尚未选择书籍或打开项目。',
                  message: '支持扫描 PDF、JPG 和 PNG。导入后可检查识别结果，再生成可阅读的 EPUB。',
                ),
              ),
            ),
        ],
      ],
    );
    final secondaryColumn = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        _buildEnvironmentOverview(),
        const SizedBox(height: ScribeSpacing.x6),
        const ScribeSectionCard(
          icon: Icons.route_outlined,
          title: '工作流程',
          description: '每个阶段独立保存证据，随时可以安全中断与续跑。',
          child: Text(
            '使用步骤：① 检查环境  ② 选择原书并处理  ③ 复核疑点  ④ 导出成品。',
            key: ValueKey('getting-started-guide'),
          ),
        ),
      ],
    );
    return ScribePageBody(
      children: <Widget>[
        if (onboarding != null) ...<Widget>[
          onboarding,
          const SizedBox(height: ScribeSpacing.x6),
        ],
        const ScribePageHeader(
          icon: Icons.auto_stories_outlined,
          title: '已导入的书籍',
          subtitle: '导入新书，或打开已有项目继续处理、复核和导出。',
        ),
        const SizedBox(height: ScribeSpacing.x6),
        ScribeAdaptivePair(
          splitAt: 920,
          primaryShare: 0.65,
          primary: primaryColumn,
          secondary: secondaryColumn,
        ),
      ],
    );
  }

  /// The project library: every book this installation has opened, newest
  /// first, with dead entries marked instead of hidden.
  ///
  /// Upgrading from a single remembered path is handled by seeding this list
  /// the first time a project is opened again, so an older `settings.json`
  /// never presents an empty library next to a working "resume" button.
  Widget _buildRecentProjectsList() {
    final statuses = _recentProjects.statuses();
    final current = _projectStorePath;
    return Card(
      key: const ValueKey('recent-projects'),
      child: Padding(
        padding: const EdgeInsets.all(ScribeSpacing.x6),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                const Icon(Icons.history, size: 18),
                const SizedBox(width: ScribeSpacing.x2),
                Text(
                  '最近项目（${statuses.length}）',
                  style: Theme.of(context).textTheme.titleSmall,
                ),
                const Spacer(),
                TextButton.icon(
                  key: const ValueKey('toggle-bookshelf-view'),
                  icon: Icon(
                    _recentProjectsShelfMode
                        ? Icons.view_list_outlined
                        : Icons.grid_view_outlined,
                    size: 16,
                  ),
                  label: Text(_recentProjectsShelfMode ? '列表视图' : '书架视图'),
                  onPressed: () => _updateWorkspace(
                    () => _recentProjectsShelfMode = !_recentProjectsShelfMode,
                  ),
                ),
                const SizedBox(width: ScribeSpacing.x1),
                if (_recentProjectsLoading)
                  const SizedBox(
                    width: 14,
                    height: 14,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                else
                  TextButton.icon(
                    key: const ValueKey('prune-recent-projects'),
                    icon: const Icon(
                      Icons.cleaning_services_outlined,
                      size: 16,
                    ),
                    label: const Text('清理失效项'),
                    onPressed: _busy ? null : _pruneMissingRecentProjects,
                  ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x2),
            if (_recentProjectsShelfMode)
              PersonalBookshelfGrid(
                statuses: statuses,
                currentStorePath: current,
                busy: _busy,
                onOpen: _openRecentProject,
                onForget: _forgetRecentProject,
              )
            else
              for (final status in statuses)
                _buildRecentProjectRow(
                  status,
                  isCurrent:
                      current != null &&
                      RecentProject.samePath(status.project.storePath, current),
                ),
          ],
        ),
      ),
    );
  }

  Widget _buildRecentProjectRow(
    RecentProjectStatus status, {
    required bool isCurrent,
  }) {
    final project = status.project;
    final opened = project.lastOpened;
    final detail = <String>[
      project.storePath,
      if (opened != null) '上次打开：${_formatRecentTimestamp(opened)}',
    ].join(' · ');
    return ListTile(
      key: ValueKey('recent-project-${project.normalizedPath}'),
      contentPadding: const EdgeInsets.symmetric(horizontal: ScribeSpacing.x2),
      dense: true,
      leading: Icon(
        status.available ? Icons.menu_book_outlined : Icons.link_off,
        color: status.available ? null : ScribePalette.amber,
      ),
      title: Row(
        children: <Widget>[
          Flexible(
            child: Text(
              project.title,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontWeight: isCurrent ? FontWeight.w600 : FontWeight.w400,
              ),
            ),
          ),
          if (isCurrent) ...<Widget>[
            const SizedBox(width: ScribeSpacing.x2),
            const ScribeStatusPill(label: '当前', kind: ScribeStatusKind.success),
          ],
        ],
      ),
      subtitle: Text(
        status.available ? detail : '${status.unavailableReason}',
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          TextButton(
            onPressed: _busy || !status.available
                ? null
                : () => _openRecentProject(project),
            child: const Text('打开'),
          ),
          IconButton(
            tooltip: '从最近项目移除（不删除磁盘上的项目）',
            icon: const Icon(Icons.close, size: 18),
            onPressed: _busy ? null : () => _forgetRecentProject(project),
          ),
        ],
      ),
      onTap: _busy || !status.available
          ? null
          : () => _openRecentProject(project),
    );
  }

  String _formatRecentTimestamp(DateTime value) {
    final local = value.toLocal();
    String two(int part) => part.toString().padLeft(2, '0');
    return '${local.year}-${two(local.month)}-${two(local.day)} '
        '${two(local.hour)}:${two(local.minute)}';
  }

  /// Three first-run states, in order: the backend could not start, the OCR
  /// runtime is missing, or the machine has no book yet. A new user should
  /// always see exactly one obvious next action on the home page.
  Widget? _firstRunOnboarding() {
    if (_settingsLoading || !_runtimeChecked) return null;
    if (_projectStatus != null || _pdfPath != null) return null;
    final backendReady = _backendConnected;
    final runtimeReady = _ocrRuntimeReady;
    final models = _runtimeStatus?.models;
    final String title;
    final String message;
    final NextStepAction action;
    if (!backendReady) {
      title = '处理核心未连接';
      message = '完整桌面安装包会自带处理核心。请检查安装是否完整，或到「设置」手动指定命令行工具。';
      action = NextStepAction.configureBackend;
    } else if (!runtimeReady) {
      title = '第一次使用？三步就能开始';
      message =
          '① 下载并配置一次 OCR 环境（仅首次） ② 导入扫描书 ③ 复核疑点后导出 EPUB。'
          '${models?.allCoreModelsPresent == true ? '已检测到本机模型，配置时会直接复用，无需重复下载。' : '配置向导会先检查磁盘空间，并自动复用已下载过的模型。'}';
      action = NextStepAction.initEnvironment;
    } else {
      title = '环境已就绪，导入第一本书开始';
      message = '支持扫描 PDF、JPG、PNG。处理可以在任何时刻中断，进度与人工决策都会保留。';
      action = NextStepAction.importBook;
    }
    return Container(
      key: const ValueKey('first-run-onboarding'),
      width: double.infinity,
      padding: const EdgeInsets.all(ScribeSpacing.x6),
      decoration: BoxDecoration(
        color: ScribePalette.mist,
        borderRadius: BorderRadius.circular(ScribeRadii.panel),
        border: Border.all(color: ScribePalette.forest.withValues(alpha: 0.18)),
      ),
      child: LayoutBuilder(
        builder: (context, constraints) {
          final narrow = constraints.maxWidth < 620;
          final heading = Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(title, style: Theme.of(context).textTheme.titleLarge),
              const SizedBox(height: ScribeSpacing.x1),
              Text(message, style: Theme.of(context).textTheme.bodyMedium),
            ],
          );
          final button = FilledButton.icon(
            key: const ValueKey('first-run-action'),
            onPressed:
                _busy || _backendBusy || (_runtimeLoading && runtimeReady)
                ? null
                : () => unawaited(_runNextStepAction(action)),
            icon: Icon(switch (action) {
              NextStepAction.configureBackend => Icons.settings_outlined,
              NextStepAction.initEnvironment => Icons.download,
              _ => Icons.library_add_outlined,
            }),
            label: Text(action.buttonLabel),
          );
          return narrow
              ? Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    heading,
                    const SizedBox(height: ScribeSpacing.x3),
                    button,
                  ],
                )
              : Row(
                  crossAxisAlignment: CrossAxisAlignment.center,
                  children: <Widget>[
                    Expanded(child: heading),
                    const SizedBox(width: ScribeSpacing.x5),
                    button,
                  ],
                );
        },
      ),
    );
  }

  String _stageLabel(String stage) => switch (stage) {
    'import' => '导入页面',
    'preprocess' => '图像预处理',
    'primary_ocr' => 'OCR 引擎一',
    'secondary_ocr' => 'OCR 引擎二',
    'verify' => '比对与风险评估',
    'vlm_review' => '视觉模型复核',
    _ => stage,
  };

  Widget _buildProjectStatusCard() {
    final status = _projectStatus!;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(ScribeSpacing.x6),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                Expanded(
                  child: Text(
                    status.title,
                    style: const TextStyle(
                      fontSize: ScribeType.subhead,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                if (!_projectSourceMatches)
                  const Icon(
                    Icons.warning_amber_rounded,
                    color: ScribePalette.amber,
                    size: 18,
                  ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x1),
            Text(
              status.sourceUri,
              style: TextStyle(
                color: ScribePalette.neutralInk,
                fontSize: ScribeType.caption,
              ),
            ),
            const SizedBox(height: ScribeSpacing.x3),
            LinearProgressIndicator(value: status.ocrProgress),
            const SizedBox(height: ScribeSpacing.x15),
            Text(
              '${status.pagesWithBothOcrSuccess} / ${status.pagesTotal} 已导入页完成双引擎 OCR',
              style: const TextStyle(fontSize: ScribeType.caption),
            ),
            if (status.sourcePagesTotal != null) ...[
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                '原书 ${status.sourcePagesTotal} 页 · 已导入 ${status.pagesTotal} 页',
                style: const TextStyle(fontSize: ScribeType.caption),
              ),
            ],
            if (status.importState == 'succeeded' &&
                status.sourcePagesTotal != null &&
                status.pagesTotal != status.sourcePagesTotal) ...[
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                '项目页数与原书不一致；请恢复备份或重新导入，暂不能导出全书。',
                style: TextStyle(
                  color: ScribePalette.amber,
                  fontSize: ScribeType.caption,
                ),
              ),
            ],
            if (status.importState == 'succeeded' &&
                status.sourcePagesTotal == null) ...[
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                '原书总页数未知；请用原文件继续处理以核实页数。',
                style: TextStyle(
                  color: ScribePalette.amber,
                  fontSize: ScribeType.caption,
                ),
              ),
            ],
            if (status.importState != 'succeeded') ...[
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                status.importState == null
                    ? (status.sourcePagesTotal == null
                          ? '原书总页数未知；已导入页数不能证明全书已导入。'
                          : '导入任务记录缺失；请恢复备份或重新导入原书。')
                    : '源文件导入尚未完成（${status.importState}）；请继续处理，暂不能导出全书。',
                style: TextStyle(
                  color: ScribePalette.amber,
                  fontSize: ScribeType.caption,
                ),
              ),
            ],
            const SizedBox(height: ScribeSpacing.x2),
            Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x2,
              children: <Widget>[
                ScribeMetric(label: '已完成任务', value: '${status.succeededJobs}'),
                ScribeMetric(label: '等待中', value: '${status.pendingJobs}'),
                ScribeMetric(label: '运行中', value: '${status.runningJobs}'),
                ScribeMetric(label: '失败任务', value: '${status.failedJobs}'),
              ],
            ),
            if (status.currentJob != null) ...[
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                '当前页面任务：${_stageLabel(status.currentJob!.stage)}'
                '${status.currentJob!.pageIndex == null ? '' : ' · 第 ${status.currentJob!.pageIndex! + 1} 页'}',
                style: TextStyle(
                  color: Theme.of(context).colorScheme.primary,
                  fontSize: ScribeType.caption,
                ),
              ),
            ],
            const SizedBox(height: ScribeSpacing.x2),
            Text(
              '复核队列：${status.reviewQueued} 项待处理',
              style: const TextStyle(fontSize: ScribeType.caption),
            ),
            if (!_projectSourceMatches &&
                _projectSourceMismatchMessage != null) ...[
              const SizedBox(height: ScribeSpacing.x2),
              Text(
                _projectSourceMismatchMessage!,
                style: TextStyle(
                  color: ScribePalette.amber,
                  fontSize: ScribeType.caption,
                ),
              ),
              TextButton.icon(
                onPressed: _busy ? null : _relinkSource,
                icon: const Icon(Icons.link, size: 16),
                label: const Text('重新关联源文件（需 SHA-256 相同）'),
              ),
            ],
            TextButton.icon(
              key: const ValueKey('library-job-history'),
              onPressed: _busy ? null : _openJobHistory,
              icon: const Icon(Icons.history, size: 16),
              label: const Text('查看失败与中断历史'),
            ),
            if (status.failedJobs > status.failedJobDetails.length)
              Text('当前状态仅显示前 ${status.failedJobDetails.length} 条失败；历史可分页查看。'),
            if (status.failedJobDetails.isNotEmpty) ...[
              const SizedBox(height: ScribeSpacing.x2),
              const Text(
                '失败任务：',
                style: TextStyle(
                  fontWeight: FontWeight.w600,
                  fontSize: ScribeType.caption,
                ),
              ),
              ...status.failedJobDetails.map(
                (failed) => Padding(
                  padding: const EdgeInsets.only(top: ScribeSpacing.x05),
                  child: Text(
                    failed.description,
                    style: TextStyle(
                      color: ScribePalette.amber,
                      fontSize: ScribeType.micro,
                    ),
                  ),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  // ========================================================= 处理页面

  Widget _buildProjectSafetyPage() {
    var title = _projectStatus?.title ?? '';
    if (title.isEmpty && _pdfPath != null) {
      final filename = File(_pdfPath!).uri.pathSegments.last;
      final extension = filename.lastIndexOf('.');
      title = extension > 0 ? filename.substring(0, extension) : filename;
    }
    return ProjectSafetyScreen(
      storePath: _projectStorePath,
      projectTitle: title,
      cliExecutable: _cliExecutable,
      cliExecutor: _cliExecutor,
      filePicker: _filePicker,
      fileSystem: _fileSystem,
      onProjectRestored: _handleProjectRestored,
    );
  }

  Future<void> _handleProjectRestored(String storePath) async {
    _clearSourceHashCache();
    _updateWorkspace(() {
      _statusRequestVersion++;
      _statusLoading = false;
      _projectStorePath = storePath;
      _pdfPath = null;
      _projectStatus = null;
      _projectSourceMatches = true;
      _projectCanExport = true;
      _projectSourceMismatchMessage = null;
      _exportTitleController.clear();
      _exportOutputController.clear();
      _exportOutputDirectory = null;
      _resetReviewForProject();
      _selectedIndex = 0;
      _error = null;
      _notice = '项目已恢复并载入工作台。';
    });
    _rememberProjectStore(storePath);
    await _refreshStatus();
    if (!mounted) return;
    final restoredSourcePath = _projectStatus?.sourceUri;
    if (restoredSourcePath != null && restoredSourcePath.isNotEmpty) {
      _updateWorkspace(() => _pdfPath = restoredSourcePath);
      await _refreshStatus();
    }
    await _refreshReviewQueue();
  }

  // The settings feature composes callbacks without bypassing the widget lifecycle.
}

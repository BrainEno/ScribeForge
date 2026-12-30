part of 'unified_workspace.dart';

extension _WorkspaceOutput on _UnifiedWorkspaceState {
  Future<bool> _runExport({
    required String outputPath,
    required String language,
    required String title,
    String? author,
    String? modified,
    String? theme,
    bool layoutChapter = true,
    bool strictAcceptance = false,
    bool includePageFurniture = false,
  }) async {
    if (_projectStorePath == null ||
        _projectStatus == null ||
        !_projectCanExport) {
      return false;
    }
    _updateWorkspace(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      final arguments = ScribeForgeCli.exportArguments(
        storePath: _projectStorePath!,
        outputPath: outputPath,
        title: title,
        language: language,
        author: author,
        modified: modified,
        includePageFurniture: includePageFurniture,
        theme: theme,
      );
      // 布局与严格校验：CLI 支持 --layout 与 --strict-acceptance，这里拼接。
      final allArgs = <String>[...arguments];
      allArgs.addAll(<String>['--layout', layoutChapter ? 'chapter' : 'page']);
      if (strictAcceptance) allArgs.add('--strict-acceptance');

      final buffer = StringBuffer();
      final exitCode = await _cliExecutor.run(
        executable: _cliExecutable,
        arguments: allArgs,
        onOutput: buffer.write,
        onError: (chunk) => buffer.write(chunk),
      );
      if (!mounted) return exitCode == 0;
      final s = DesktopStrings.of(context);
      if (exitCode == 0) {
        _updateWorkspace(() {
          _notice = s.exportSuccessNotice(outputPath);
        });
        return true;
      } else {
        _updateWorkspace(() => _error = buffer.toString().trim());
        return false;
      }
    } catch (exc) {
      if (!mounted) return false;
      final s = DesktopStrings.of(context);
      _updateWorkspace(() => _error = s.exportFailureError(exc));
      return false;
    } finally {
      if (mounted) _updateWorkspace(() => _busy = false);
    }
  }

  Future<void> _inspectExportReadiness() async {
    final store = _projectStorePath;
    final projectId = _projectStatus?.projectId;
    if (store == null || projectId == null || _busy) return;
    final link = await Navigator.of(context).push<ExportReadinessLink>(
      MaterialPageRoute<ExportReadinessLink>(
        builder: (_) => ExportReadinessScreen(
          service: ExportReadinessService(
            executor: _cliExecutor,
            executable: _cliExecutable,
            storePath: store,
            projectId: projectId,
          ),
          options: ExportReadinessOptions(
            strict: _exportStrictAcceptance,
            includePageFurniture: _exportIncludePageFurniture,
          ),
          sourceMatches: _projectSourceMatches,
        ),
      ),
    );
    if (!mounted ||
        link == null ||
        _projectStorePath != store ||
        _projectStatus?.projectId != projectId)
      return;
    switch (link.destination) {
      case ExportReadinessDestination.processing:
        _updateWorkspace(() => _selectedIndex = 1);
      case ExportReadinessDestination.review:
        _updateWorkspace(() {
          _selectedIndex = 2;
          // Export also checks unresolved page furniture, even if normally
          // hidden by the review queue's default view.
          _includePageFurnitureInReview = true;
        });
        await _refreshReviewQueue();
        if (!mounted || _projectStorePath != store) return;
        final index = _reviewQueue.indexWhere(
          (item) =>
              item.projectId == projectId &&
              item.pageIndex == link.page &&
              item.pairIndex == link.pair,
        );
        _updateWorkspace(() {
          if (index >= 0) {
            _selectedReviewIndex = index;
          } else {
            _notice = DesktopStrings.of(context).exportPairNotInQueueNotice;
          }
        });
      case ExportReadinessDestination.evidence:
        final page = link.page;
        if (page != null) {
          await showOcrEvidencePage(
            context,
            service: OcrEvidenceService(
              executor: _cliExecutor,
              executable: _cliExecutable,
              storePath: store,
              projectId: projectId,
            ),
            page: page,
          );
        }
      case ExportReadinessDestination.history:
        await showReviewHistory(
          context,
          service: ReviewHistoryService(
            executor: _cliExecutor,
            executable: _cliExecutable,
            storePath: store,
            projectId: projectId,
          ),
          filter: ReviewHistoryFilter(
            pageIndex: link.page,
            pairIndex: link.pair,
          ),
        );
      case ExportReadinessDestination.textless:
        final page = link.page;
        if (page == null) return;
        final saved = await Navigator.of(context).push<bool>(
          MaterialPageRoute<bool>(
            builder: (_) => TextlessConfirmationScreen(
              service: TextlessConfirmationService(
                executor: _cliExecutor,
                executable: _cliExecutable,
                storePath: store,
                project: projectId,
                page: page,
              ),
            ),
          ),
        );
        if (!mounted || _projectStorePath != store) return;
        await _refreshStatus(waitForInFlight: true);
        if (mounted && _projectStorePath == store && saved == true) {
          _updateWorkspace(
            () =>
                _notice = DesktopStrings.of(context)
                    .exportTextlessConfirmedNotice(page + 1),
          );
        }
      case ExportReadinessDestination.safety:
        _updateWorkspace(() => _selectedIndex = 5);
    }
  }

  Future<void> _openExportVerification() => Navigator.of(context).push<void>(
    MaterialPageRoute<void>(
      builder: (_) => ExportVerificationScreen(
        service: ExportVerificationService(
          executor: _cliExecutor,
          executable: _cliExecutable,
        ),
        filePicker: _filePicker,
        lastOutput: _exportOutputController.text,
        sourceDigest: _projectStatus?.sourceSha256,
      ),
    ),
  );

  void _updateExportOutputPath() {
    final directory = _exportOutputDirectory;
    if (directory == null) return;
    var stem = _exportTitleController.text.trim();
    if (stem.isEmpty) stem = 'book';
    stem = stem.replaceAll(RegExp(r'[<>:"/\\|?*]'), '_');
    if (stem.isEmpty) stem = 'book';
    final extension = _exportFormat;
    _exportOutputController.text = ScribeForgeCli.joinPath(
      directory,
      '$stem.$extension',
    );
  }

  Future<void> _pickExportOutput() async {
    final directory = await _filePicker.getDirectoryPath(
      dialogTitle: DesktopStrings.of(context).exportPickFolderTitle,
    );
    if (!mounted || directory == null) return;
    _updateWorkspace(() {
      _exportOutputDirectory = directory;
      _updateExportOutputPath();
    });
  }

  Widget _buildCandidateComparisonPage() {
    final status = _projectStatus;
    final canGenerateCandidates =
        !_busy &&
        !_statusLoading &&
        _projectStorePath != null &&
        status != null &&
        _projectSourceMatches &&
        _projectCanExport &&
        status.pagesTotal > 0 &&
        (status.importState == null || status.importState == 'succeeded') &&
        (status.sourcePagesTotal == null ||
            status.sourcePagesTotal == status.pagesTotal) &&
        status.runningJobs == 0 &&
        status.pendingJobs == 0 &&
        status.pagesWithBothOcrSuccess == status.pagesTotal;
    return CandidateComparisonScreen(
      sourcePdfPath: _pdfPath,
      storePath: _projectStorePath,
      cliExecutable: _cliExecutable,
      canGenerateCandidates: canGenerateCandidates,
      cliExecutor: _cliExecutor,
      filePicker: _filePicker,
      comparisonStore: const FileCandidateComparisonStore(),
      sourcePageCount: status?.sourcePagesTotal,
      expectedSourceSha256: status?.sourceSha256,
      onOpenTrustedReview: () {
        _updateWorkspace(() => _selectedIndex = 2);
        unawaited(_refreshReviewQueue());
      },
    );
  }

  // ========================================================= 导出页面

  Widget _buildExportPage() {
    final s = DesktopStrings.of(context);
    return ScribePageBody(
      children: <Widget>[
        ScribePageHeader(
          icon: Icons.publish_outlined,
          title: s.exportPageTitle,
          subtitle: s.exportPageSubtitle,
        ),
        const SizedBox(height: ScribeSpacing.x4),
        Wrap(
          spacing: 12,
          runSpacing: 8,
          children: <Widget>[
            OutlinedButton.icon(
              key: const ValueKey('open-export-readiness'),
              onPressed: _busy || _projectStatus == null
                  ? null
                  : _inspectExportReadiness,
              icon: const Icon(Icons.fact_check_outlined),
              label: Text(s.exportReadinessButton),
            ),
            OutlinedButton.icon(
              key: const ValueKey('open-book-diagnosis'),
              onPressed: _busy || _projectStorePath == null || _pdfPath == null
                  ? null
                  : () => Navigator.of(context).push<void>(
                      MaterialPageRoute<void>(
                        builder: (_) => BookDiagnosisScreen(
                          service: BookDiagnosisService(
                            executor: _cliExecutor,
                            executable: _cliExecutable,
                          ),
                          filePicker: _filePicker,
                          storePath: _projectStorePath!,
                          sourcePath: _pdfPath!,
                        ),
                      ),
                    ),
              icon: const Icon(Icons.compare_arrows),
              label: Text(s.exportBookDiagnosisButton),
            ),
            OutlinedButton.icon(
              key: const ValueKey('open-export-verification'),
              onPressed: _busy ? null : _openExportVerification,
              icon: const Icon(Icons.verified_outlined),
              label: Text(s.exportVerificationButton),
            ),
          ],
        ),
        const SizedBox(height: ScribeSpacing.x5),
        _buildExportForm(),
      ],
    );
  }

  Widget _buildExportForm() {
    final s = DesktopStrings.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        ScribeAdaptivePair(
          primary: ScribeSectionCard(
            icon: Icons.menu_book_outlined,
            title: s.exportFileSectionTitle,
            child: Column(
              children: <Widget>[
                DropdownButtonFormField<String>(
                  key: const ValueKey('export-format-dropdown'),
                  initialValue: _exportFormat,
                  items: const <DropdownMenuItem<String>>[
                    DropdownMenuItem(value: 'epub', child: Text('EPUB 3')),
                    DropdownMenuItem(
                      value: 'html',
                      child: Text('HTML5 (单文件精排阅读版)'),
                    ),
                    DropdownMenuItem(
                      value: 'md',
                      child: Text('Markdown (.md)'),
                    ),
                    DropdownMenuItem(
                      value: 'mobi',
                      child: Text('MOBI (Kindle)'),
                    ),
                    DropdownMenuItem(
                      value: 'fb2',
                      child: Text('FB2 (FictionBook)'),
                    ),
                    DropdownMenuItem(value: 'docx', child: Text('DOCX')),
                  ],
                  onChanged: (value) => _updateWorkspace(() {
                    if (value != null) {
                      _exportFormat = value;
                      _updateExportOutputPath();
                    }
                  }),
                  decoration: InputDecoration(labelText: s.exportFormatLabel),
                ),
                const SizedBox(height: ScribeSpacing.x3),
                DropdownButtonFormField<String>(
                  key: const ValueKey('export-theme-dropdown'),
                  initialValue: _exportTheme,
                  items: const <DropdownMenuItem<String>>[
                    DropdownMenuItem(value: 'default', child: Text('默认排版')),
                    DropdownMenuItem(
                      value: 'classic-cjk-vertical',
                      child: Text('古籍竖排 (RTL)'),
                    ),
                    DropdownMenuItem(
                      value: 'modern-cjk-literary',
                      child: Text('现代文学'),
                    ),
                    DropdownMenuItem(
                      value: 'academic-monograph',
                      child: Text('学术专著'),
                    ),
                    DropdownMenuItem(
                      value: 'classic-western-serif',
                      child: Text('西文衬线'),
                    ),
                    DropdownMenuItem(
                      value: 'eink-minimal',
                      child: Text('墨水屏高对比'),
                    ),
                  ],
                  onChanged:
                      (_exportFormat == 'epub' || _exportFormat == 'html')
                      ? (value) => _updateWorkspace(() {
                          if (value != null) _exportTheme = value;
                        })
                      : null,
                  decoration: const InputDecoration(
                    labelText: '排版主题 (EPUB 3 / HTML5)',
                  ),
                ),
                const SizedBox(height: ScribeSpacing.x3),
                TextField(
                  controller: _exportOutputController,
                  decoration: InputDecoration(
                    labelText: s.exportOutputFileLabel,
                    hintText: s.exportOutputFileHint,
                    suffixIcon: const Icon(Icons.folder_open_outlined),
                  ),
                  readOnly: true,
                  onTap: _pickExportOutput,
                ),
                const SizedBox(height: ScribeSpacing.x3),
                TextField(
                  controller: _exportLanguageController,
                  decoration: InputDecoration(labelText: s.exportLanguageLabel),
                ),
                const SizedBox(height: ScribeSpacing.x3),
                TextField(
                  controller: _exportTitleController,
                  decoration: InputDecoration(
                    labelText: s.exportBookTitleLabel,
                  ),
                  onChanged: (_) => _updateWorkspace(_updateExportOutputPath),
                ),
                const SizedBox(height: ScribeSpacing.x3),
                TextField(
                  controller: _exportAuthorController,
                  decoration: InputDecoration(labelText: s.exportAuthorLabel),
                ),
                const SizedBox(height: ScribeSpacing.x3),
              ],
            ),
          ),
          secondary: ScribeSectionCard(
            icon: Icons.tune,
            title: s.exportLayoutSectionTitle,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                FilledButton.tonalIcon(
                  key: const ValueKey('apply-literature-reflow-preset'),
                  icon: const Icon(Icons.auto_stories_outlined),
                  label: Text(s.exportLiteraturePresetButton),
                  onPressed: _busy
                      ? null
                      : () => _updateWorkspace(() {
                          _exportLayoutChapter = true;
                          _exportIncludePageFurniture = false;
                          if ((_exportFormat == 'epub' ||
                                  _exportFormat == 'html') &&
                              _exportTheme == 'default') {
                            _exportTheme = 'modern-cjk-literary';
                          }
                          _notice = s.exportLiteraturePresetAppliedNotice;
                        }),
                ),
                const SizedBox(height: ScribeSpacing.x2),
                CheckboxListTile(
                  value: _exportLayoutChapter,
                  title: Text(s.exportLayoutChapterTitle),
                  subtitle: Text(s.exportLayoutChapterSubtitle),
                  onChanged: (v) =>
                      _updateWorkspace(() => _exportLayoutChapter = v ?? true),
                ),
                CheckboxListTile(
                  value: _exportStrictAcceptance,
                  title: Text(s.exportStrictAcceptanceTitle),
                  subtitle: Text(s.exportStrictAcceptanceSubtitle),
                  onChanged: (v) => _updateWorkspace(
                    () => _exportStrictAcceptance = v ?? false,
                  ),
                ),
                CheckboxListTile(
                  value: _exportIncludePageFurniture,
                  title: Text(s.exportIncludeFurnitureTitle),
                  subtitle: Text(s.exportIncludeFurnitureSubtitle),
                  onChanged: (v) => _updateWorkspace(
                    () => _exportIncludePageFurniture = v ?? false,
                  ),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: ScribeSpacing.x5),
        SizedBox(
          width: double.infinity,
          height: 48,
          child: FilledButton.icon(
            icon: Icon(_busy ? Icons.hourglass_empty : Icons.output),
            label: Text(_busy ? s.exportInProgressButton : s.exportStartButton),
            onPressed:
                _busy ||
                    _projectStorePath == null ||
                    _projectStatus == null ||
                    !_projectCanExport ||
                    _exportOutputController.text.isEmpty
                ? null
                : () => _runExport(
                    outputPath: _exportOutputController.text,
                    language: _exportLanguageController.text,
                    title: _exportTitleController.text,
                    author: _exportAuthorController.text,
                    theme: (_exportFormat == 'epub' || _exportFormat == 'html')
                        ? _exportTheme
                        : null,
                    layoutChapter: _exportLayoutChapter,
                    strictAcceptance: _exportStrictAcceptance,
                    includePageFurniture: _exportIncludePageFurniture,
                  ),
          ),
        ),
        const SizedBox(height: ScribeSpacing.x3),
        SizedBox(
          width: double.infinity,
          child: OutlinedButton.icon(
            key: const ValueKey('open-sfbundle-proofread-studio'),
            icon: const Icon(Icons.inventory_2_outlined),
            label: const Text('便携归档 (.sfbundle) 与 Sigil 批量校对工作室'),
            onPressed: _busy ? null : _openSfBundleArchiveStudio,
          ),
        ),
      ],
    );
  }

  Future<void> _openSfBundleArchiveStudio() async {
    final store = _projectStorePath;
    final defaultBundle = store != null && store.trim().isNotEmpty
        ? '$store/book.sfbundle'
        : '';
    await showDialog<void>(
      context: context,
      builder: (_) => SfBundleArchiveDialog(
        service: ProofreadArchiveService(
          executor: _cliExecutor,
          executable: _cliExecutable,
        ),
        storePath: store,
        projectId: _projectStatus?.projectId,
        initialTitle: _exportTitleController.text.trim(),
        initialAuthor: _exportAuthorController.text.trim(),
        initialLanguage: _exportLanguageController.text.trim().isEmpty
            ? 'zh-CN'
            : _exportLanguageController.text.trim(),
        initialBundlePath: defaultBundle,
        initialReexportEpubPath: _exportOutputController.text.trim(),
      ),
    );
  }

  // ========================================================= 项目安全页面
}

import 'package:flutter/material.dart';

import '../../models/proofread_archive_models.dart';
import '../../services/proofread_archive_service.dart';
import '../../theme/scribe_theme.dart';
import '../proofing/sigil_proofread_workbench_panel.dart';

/// Portable `.sfbundle` Book Archive Studio Dialog wired to `scribeforge archive`.
///
/// Covers the full portable archive lifecycle:
/// 1. Export current SQLite store into a single SHA-256 verified `.sfbundle`
/// 2. Verify `.sfbundle` integrity & structural safety
/// 3. Restore & immediately re-export verified EPUB 3 without re-running OCR
/// 4. Launch the Sigil-style Proofread Workbench on the exported/selected bundle
class SfBundleArchiveDialog extends StatefulWidget {
  const SfBundleArchiveDialog({
    super.key,
    required this.service,
    this.storePath,
    this.projectId,
    this.initialTitle = '',
    this.initialAuthor = '',
    this.initialLanguage = 'zh-CN',
    this.initialBundlePath = '',
    this.initialReexportEpubPath = '',
  });

  final ProofreadArchiveService service;
  final String? storePath;
  final int? projectId;
  final String initialTitle;
  final String initialAuthor;
  final String initialLanguage;
  final String initialBundlePath;
  final String initialReexportEpubPath;

  @override
  State<SfBundleArchiveDialog> createState() => _SfBundleArchiveDialogState();
}

class _SfBundleArchiveDialogState extends State<SfBundleArchiveDialog> {
  late final TextEditingController _bundleOutController;
  late final TextEditingController _authorController;
  late final TextEditingController _languageController;
  final TextEditingController _subtitleController = TextEditingController();
  final TextEditingController _publisherController = TextEditingController();
  final TextEditingController _isbnController = TextEditingController();
  late final TextEditingController _reexportEpubController;

  String _reexportLayout = 'chapter';
  int _activeTab = 0;
  bool _busy = false;
  int _requestGeneration = 0;
  String? _errorMessage;

  SfBundleExportReport? _exportReport;
  SfBundleVerifyReport? _verifyReport;
  SfBundleRestoreReport? _restoreReport;

  @override
  void initState() {
    super.initState();
    _bundleOutController = TextEditingController(
      text: widget.initialBundlePath,
    );
    _authorController = TextEditingController(text: widget.initialAuthor);
    _languageController = TextEditingController(text: widget.initialLanguage);
    _reexportEpubController = TextEditingController(
      text: widget.initialReexportEpubPath,
    );
  }

  @override
  void didUpdateWidget(covariant SfBundleArchiveDialog oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.storePath != widget.storePath ||
        oldWidget.projectId != widget.projectId ||
        oldWidget.initialBundlePath != widget.initialBundlePath) {
      _requestGeneration++;
      if (oldWidget.initialBundlePath != widget.initialBundlePath) {
        _bundleOutController.text = widget.initialBundlePath;
      }
      _busy = false;
      _errorMessage = null;
      _exportReport = null;
      _verifyReport = null;
      _restoreReport = null;
    }
  }

  @override
  void dispose() {
    _requestGeneration++;
    _bundleOutController.dispose();
    _authorController.dispose();
    _languageController.dispose();
    _subtitleController.dispose();
    _publisherController.dispose();
    _isbnController.dispose();
    _reexportEpubController.dispose();
    super.dispose();
  }

  bool get _hasStore => widget.storePath?.trim().isNotEmpty ?? false;
  bool get _hasBundlePath => _bundleOutController.text.trim().isNotEmpty;

  Future<void> _exportBundle() async {
    final store = widget.storePath?.trim() ?? '';
    final outPath = _bundleOutController.text.trim();
    if (_busy || store.isEmpty || outPath.isEmpty) return;
    final generation = ++_requestGeneration;
    setState(() {
      _busy = true;
      _errorMessage = null;
    });
    try {
      final report = await widget.service.exportBundle(
        storePath: store,
        outPath: outPath,
        projectId: widget.projectId,
        author: _authorController.text,
        language: _languageController.text,
        subtitle: _subtitleController.text,
        publisher: _publisherController.text,
        isbn: _isbnController.text,
      );
      if (!mounted || generation != _requestGeneration) return;
      setState(() => _exportReport = report);
    } catch (e) {
      if (!mounted || generation != _requestGeneration) return;
      setState(() => _errorMessage = '导出 .sfbundle 失败：$e');
    } finally {
      if (mounted && generation == _requestGeneration) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _verifyBundle() async {
    final bundlePath = _bundleOutController.text.trim();
    if (_busy || bundlePath.isEmpty) return;
    final generation = ++_requestGeneration;
    setState(() {
      _busy = true;
      _errorMessage = null;
    });
    try {
      final report = await widget.service.verifyBundle(bundlePath: bundlePath);
      if (!mounted || generation != _requestGeneration) return;
      setState(() => _verifyReport = report);
    } catch (e) {
      if (!mounted || generation != _requestGeneration) return;
      setState(() => _errorMessage = '校验 .sfbundle 失败：$e');
    } finally {
      if (mounted && generation == _requestGeneration) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _restoreBundle() async {
    final bundlePath = _bundleOutController.text.trim();
    if (_busy || bundlePath.isEmpty) return;
    final generation = ++_requestGeneration;
    setState(() {
      _busy = true;
      _errorMessage = null;
    });
    try {
      final epubOut = _reexportEpubController.text.trim();
      final report = await widget.service.restoreBundle(
        bundlePath: bundlePath,
        reexportEpubPath: epubOut.isEmpty ? null : epubOut,
        layout: _reexportLayout,
      );
      if (!mounted || generation != _requestGeneration) return;
      setState(() => _restoreReport = report);
    } catch (e) {
      if (!mounted || generation != _requestGeneration) return;
      setState(() => _errorMessage = '还原/重导出失败：$e');
    } finally {
      if (mounted && generation == _requestGeneration) {
        setState(() => _busy = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Dialog(
      backgroundColor: ScribePalette.paper,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(ScribeRadii.panel),
        side: const BorderSide(color: ScribePalette.border),
      ),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 880, maxHeight: 740),
        child: Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x5),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                children: <Widget>[
                  const Icon(
                    Icons.inventory_2_outlined,
                    color: ScribePalette.forest,
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Expanded(
                    child: Text(
                      widget.initialTitle.isEmpty
                          ? '便携书籍归档 (.sfbundle) 与 Sigil 校对工作室'
                          : '便携归档与校对 — ${widget.initialTitle}',
                      style: const TextStyle(
                        fontSize: ScribeType.headline,
                        fontWeight: FontWeight.w600,
                        color: ScribePalette.ink,
                      ),
                    ),
                  ),
                  IconButton(
                    tooltip: '关闭',
                    onPressed: () => Navigator.of(context).pop(),
                    icon: const Icon(Icons.close, color: ScribePalette.ink),
                  ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x3),
              Wrap(
                spacing: ScribeSpacing.x2,
                children: <Widget>[
                  ChoiceChip(
                    key: const Key('sfbundle_tab_archive'),
                    label: const Text('1. 便携归档 (.sfbundle)'),
                    selected: _activeTab == 0,
                    selectedColor: ScribePalette.mist,
                    onSelected: (_) => setState(() => _activeTab = 0),
                  ),
                  ChoiceChip(
                    key: const Key('sfbundle_tab_proofread'),
                    label: const Text('2. Sigil 批量校对与回滚'),
                    selected: _activeTab == 1,
                    selectedColor: ScribePalette.mist,
                    onSelected: (_) => setState(() => _activeTab = 1),
                  ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x3),
              Expanded(
                child: SingleChildScrollView(
                  child: _activeTab == 0
                      ? _buildArchiveLifecycleTab()
                      : SigilProofreadWorkbenchPanel(
                          service: widget.service,
                          storePath: widget.storePath,
                          initialBundlePath: _bundleOutController.text.trim(),
                          projectId: widget.projectId,
                        ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildArchiveLifecycleTab() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        TextField(
          key: const Key('sfbundle_path_field'),
          controller: _bundleOutController,
          onChanged: (_) => setState(() {
            _requestGeneration++;
            _busy = false;
            _verifyReport = null;
            _restoreReport = null;
            _errorMessage = null;
          }),
          decoration: const InputDecoration(
            labelText: '.sfbundle 归档文件路径',
            hintText: '/path/to/my_book.sfbundle',
            border: OutlineInputBorder(),
            isDense: true,
          ),
        ),
        const SizedBox(height: ScribeSpacing.x3),
        Row(
          children: <Widget>[
            Expanded(
              child: TextField(
                controller: _authorController,
                decoration: const InputDecoration(
                  labelText: '作者',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              ),
            ),
            const SizedBox(width: ScribeSpacing.x2),
            Expanded(
              child: TextField(
                controller: _languageController,
                decoration: const InputDecoration(
                  labelText: '语言 (BCP 47)',
                  hintText: 'zh-CN',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              ),
            ),
            const SizedBox(width: ScribeSpacing.x2),
            Expanded(
              child: TextField(
                controller: _isbnController,
                decoration: const InputDecoration(
                  labelText: 'ISBN（可选）',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: ScribeSpacing.x2),
        Row(
          children: <Widget>[
            Expanded(
              child: TextField(
                controller: _subtitleController,
                decoration: const InputDecoration(
                  labelText: '副标题（可选）',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              ),
            ),
            const SizedBox(width: ScribeSpacing.x2),
            Expanded(
              child: TextField(
                controller: _publisherController,
                decoration: const InputDecoration(
                  labelText: '出版社（可选）',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: ScribeSpacing.x3),
        Wrap(
          spacing: ScribeSpacing.x2,
          runSpacing: ScribeSpacing.x2,
          children: <Widget>[
            FilledButton.icon(
              key: const Key('sfbundle_export_button'),
              onPressed: _busy || !_hasStore || !_hasBundlePath
                  ? null
                  : _exportBundle,
              icon: const Icon(Icons.archive_outlined),
              label: const Text('导出 .sfbundle'),
            ),
            OutlinedButton.icon(
              key: const Key('sfbundle_verify_button'),
              onPressed: _busy || !_hasBundlePath ? null : _verifyBundle,
              icon: const Icon(Icons.verified_outlined),
              label: const Text('校验 SHA-256 完整性'),
            ),
          ],
        ),
        const SizedBox(height: ScribeSpacing.x4),
        TextField(
          key: const Key('sfbundle_reexport_epub_field'),
          controller: _reexportEpubController,
          decoration: const InputDecoration(
            labelText: '免 OCR 重导出 EPUB 3 目标路径（可选）',
            hintText: '/path/to/reexported.epub',
            border: OutlineInputBorder(),
            isDense: true,
          ),
        ),
        const SizedBox(height: ScribeSpacing.x2),
        Wrap(
          spacing: ScribeSpacing.x2,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: <Widget>[
            ChoiceChip(
              label: const Text('章节流式布局 (chapter)'),
              selected: _reexportLayout == 'chapter',
              selectedColor: ScribePalette.mist,
              onSelected: (_) => setState(() => _reexportLayout = 'chapter'),
            ),
            ChoiceChip(
              label: const Text('逐页布局 (page)'),
              selected: _reexportLayout == 'page',
              selectedColor: ScribePalette.mist,
              onSelected: (_) => setState(() => _reexportLayout = 'page'),
            ),
            FilledButton.tonalIcon(
              key: const Key('sfbundle_restore_button'),
              onPressed: _busy || !_hasBundlePath ? null : _restoreBundle,
              icon: const Icon(Icons.unarchive_outlined),
              label: const Text('还原并重导出 EPUB 3'),
            ),
          ],
        ),
        if (_errorMessage != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(ScribeSpacing.x3),
            decoration: BoxDecoration(
              color: ScribePalette.amberSurface,
              borderRadius: BorderRadius.circular(ScribeRadii.control),
              border: Border.all(color: ScribePalette.sealVermilion),
            ),
            child: Text(
              _errorMessage!,
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.sealVermilion,
              ),
            ),
          ),
        ],
        if (_exportReport != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          _ResultCard(
            title: '导出成功 (.sfbundle)',
            background: ScribePalette.successSurface,
            lines: <String>[
              '输出路径：${_exportReport!.outputPath}',
              '规模：${_exportReport!.pageCount} 页 / ${_exportReport!.chapterCount} 章 / ${_exportReport!.archiveBytes} 字节',
              'SHA-256：${_exportReport!.archiveSha256}',
            ],
          ),
        ],
        if (_verifyReport != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          _ResultCard(
            title: _verifyReport!.valid
                ? '完整性校验通过 (VALID)'
                : '完整性校验失败 (INVALID)',
            background: _verifyReport!.valid
                ? ScribePalette.successSurface
                : ScribePalette.amberSurface,
            lines: <String>[
              '已校验条目：${_verifyReport!.verifiedEntries}',
              if (_verifyReport!.errors.isEmpty)
                '错误：0'
              else
                ..._verifyReport!.errors.map((err) => '错误：$err'),
            ],
          ),
        ],
        if (_restoreReport != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          _ResultCard(
            title: '还原完成 (${_restoreReport!.title})',
            background: ScribePalette.infoSurface,
            lines: <String>[
              '元数据：${_restoreReport!.author.isEmpty ? '未署名' : _restoreReport!.author} · ${_restoreReport!.language}',
              '内容：${_restoreReport!.pageCount} 页 / ${_restoreReport!.chapterCount} 章 / ${_restoreReport!.imageCount} 图',
              if (_restoreReport!.reexportedEpub != null)
                '已重导出 EPUB 3：${_restoreReport!.reexportedEpub} (${_restoreReport!.reexportedEpubBytes} 字节)',
            ],
          ),
        ],
      ],
    );
  }
}

class _ResultCard extends StatelessWidget {
  const _ResultCard({
    required this.title,
    required this.background,
    required this.lines,
  });

  final String title;
  final Color background;
  final List<String> lines;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            title,
            style: const TextStyle(
              fontSize: ScribeType.label,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x1),
          ...lines.map(
            (line) => Padding(
              padding: const EdgeInsets.only(bottom: ScribeSpacing.x05),
              child: SelectableText(
                line,
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.ink,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

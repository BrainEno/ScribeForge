import 'dart:io';

import 'package:flutter/material.dart';

import '../../models/export_studio.dart';
import '../../theme/scribe_theme.dart';

/// Unified 4-format Export Studio panel (EPUB 3 / DOCX / MOBI6 / FB2 2.0).
///
/// Allows users to inspect format capabilities side-by-side, toggle one or more
/// target formats, configure normalization and page-furniture inclusion, and
/// launch a one-click batch export.
class ExportStudioPanel extends StatefulWidget {
  const ExportStudioPanel({
    super.key,
    required this.storePath,
    required this.initialOutputDir,
    required this.initialBaseName,
    required this.onExportFormat,
    this.initialSelectedFormats = const <ExportFormatId>{ExportFormatId.epub},
  });

  final String storePath;
  final String initialOutputDir;
  final String initialBaseName;
  final Set<ExportFormatId> initialSelectedFormats;

  /// Executes a single format export and returns a human-readable summary or
  /// throws on failure.
  final Future<String> Function(ExportFormatId format, List<String> cliArgs)
  onExportFormat;

  @override
  State<ExportStudioPanel> createState() => _ExportStudioPanelState();
}

class _ExportStudioPanelState extends State<ExportStudioPanel> {
  late Set<ExportFormatId> _selected;
  late TextEditingController _dirController;
  late TextEditingController _stemController;
  String _normalization = 'conservative';
  bool _literatureReflow = true;
  bool _includeFurniture = false;
  bool _running = false;
  final Map<ExportFormatId, ExportTaskRecord> _records =
      <ExportFormatId, ExportTaskRecord>{};

  @override
  void initState() {
    super.initState();
    _selected = Set<ExportFormatId>.of(widget.initialSelectedFormats);
    _dirController = TextEditingController(text: widget.initialOutputDir);
    _stemController = TextEditingController(text: widget.initialBaseName);
  }

  @override
  void dispose() {
    _dirController.dispose();
    _stemController.dispose();
    super.dispose();
  }

  Future<void> _runBatchExport() async {
    if (_selected.isEmpty || _running) return;
    final request = ExportBatchRequest(
      storePath: widget.storePath,
      outputDirectory: _dirController.text.trim(),
      baseFilename: _stemController.text.trim(),
      selectedFormats: _selected,
      includePageFurniture: _includeFurniture,
      normalization: _normalization,
      literatureReflow: _literatureReflow,
    );

    setState(() {
      _running = true;
      for (final fmt in _selected) {
        final args = request.buildCliArgsFor(
          fmt,
          separator: Platform.pathSeparator,
        );
        final outIdx = args.indexOf('--out');
        final outPath = outIdx >= 0 && outIdx + 1 < args.length
            ? args[outIdx + 1]
            : '';
        _records[fmt] = ExportTaskRecord(
          format: fmt,
          outputPath: outPath,
          status: ExportTaskStatus.idle,
        );
      }
    });

    for (final fmt in ExportFormatId.values) {
      if (!_selected.contains(fmt)) continue;
      final args = request.buildCliArgsFor(
        fmt,
        separator: Platform.pathSeparator,
      );
      setState(() {
        final prev = _records[fmt]!;
        _records[fmt] = prev.copyWith(
          status: ExportTaskStatus.running,
          message: '正在导出…',
        );
      });
      try {
        final msg = await widget.onExportFormat(fmt, args);
        if (!mounted) return;
        setState(() {
          final prev = _records[fmt]!;
          _records[fmt] = prev.copyWith(
            status: ExportTaskStatus.succeeded,
            message: msg.isEmpty ? '导出并校验通过' : msg,
          );
        });
      } catch (error) {
        if (!mounted) return;
        setState(() {
          final prev = _records[fmt]!;
          _records[fmt] = prev.copyWith(
            status: ExportTaskStatus.failed,
            message: '$error',
          );
        });
      }
    }

    if (mounted) {
      setState(() => _running = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(
                Icons.auto_stories_outlined,
                color: ScribePalette.forest,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      '多格式电子书导出工作台（EPUB 3 / DOCX / MOBI / FB2）',
                      style: Theme.of(context).textTheme.titleMedium,
                    ),
                    Text(
                      '一次勾选多种格式批量导出，自动保留诗歌缩进、脚注回链与斜体语义。',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  ],
                ),
              ),
              TextButton(
                onPressed: _running
                    ? null
                    : () => setState(() {
                        _selected = Set<ExportFormatId>.of(
                          ExportFormatId.values,
                        );
                      }),
                child: const Text('全选 4 种格式'),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Wrap(
            spacing: ScribeSpacing.x3,
            runSpacing: ScribeSpacing.x3,
            children: <Widget>[
              for (final spec in kExportFormatCatalog)
                _buildFormatCard(context, spec),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x4),
          Row(
            children: <Widget>[
              Expanded(
                flex: 3,
                child: TextField(
                  controller: _dirController,
                  enabled: !_running,
                  decoration: const InputDecoration(labelText: '输出目录'),
                ),
              ),
              const SizedBox(width: ScribeSpacing.x3),
              Expanded(
                flex: 2,
                child: TextField(
                  controller: _stemController,
                  enabled: !_running,
                  decoration: const InputDecoration(labelText: '书稿文件名前缀'),
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Wrap(
            spacing: ScribeSpacing.x3,
            runSpacing: ScribeSpacing.x2,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: <Widget>[
              SegmentedButton<String>(
                segments: const <ButtonSegment<String>>[
                  ButtonSegment<String>(value: 'none', label: Text('原文不归一化')),
                  ButtonSegment<String>(
                    value: 'conservative',
                    label: Text('保守标点清洗（推荐）'),
                  ),
                ],
                selected: <String>{_normalization},
                onSelectionChanged: _running
                    ? null
                    : (sel) {
                        if (sel.isEmpty) return;
                        setState(() => _normalization = sel.first);
                      },
              ),
              FilterChip(
                key: const ValueKey('export-studio-literature-reflow-chip'),
                avatar: const Icon(Icons.auto_fix_high_outlined, size: 16),
                label: const Text('文学纯文字重排'),
                tooltip: 'EPUB / MOBI / DOCX 跨页接续段落、过滤页眉页脚并保留可点击目录与脚注',
                selected: _literatureReflow,
                onSelected: _running
                    ? null
                    : (val) => setState(() {
                        _literatureReflow = val;
                        if (val) {
                          _includeFurniture = false;
                        }
                      }),
              ),
              FilterChip(
                label: const Text('保留页眉/页脚/页码'),
                selected: _includeFurniture,
                onSelected: _running
                    ? null
                    : (val) => setState(() => _includeFurniture = val),
              ),
              FilledButton.icon(
                onPressed: _running || _selected.isEmpty
                    ? null
                    : _runBatchExport,
                icon: _running
                    ? const SizedBox(
                        width: 14,
                        height: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.download_for_offline_outlined, size: 18),
                label: Text(
                  _running ? '正在批量导出…' : '导出所选 ${_selected.length} 种格式',
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x3),
          _buildLiteraryReadingHealthCard(context),
          if (_records.isNotEmpty) ...[
            const SizedBox(height: ScribeSpacing.x3),
            const Divider(height: 1),
            const SizedBox(height: ScribeSpacing.x2),
            for (final record in _records.values) _buildRecordRow(record),
          ],
        ],
      ),
    );
  }

  Widget _buildLiteraryReadingHealthCard(BuildContext context) {
    final reflowOk = _literatureReflow;
    final furnitureOk = !_includeFurniture;
    final tocOk = _selected.any(
      (f) =>
          f == ExportFormatId.epub ||
          f == ExportFormatId.mobi ||
          f == ExportFormatId.docx,
    );
    final verseAndFootnoteOk = _literatureReflow;
    final passedCount = <bool>[
      reflowOk,
      furnitureOk,
      tocOk,
      verseAndFootnoteOk,
    ].where((ok) => ok).length;
    final allReady = passedCount == 4;

    return Container(
      key: const ValueKey('export-literary-health-card'),
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: allReady
            ? ScribePalette.successSurface
            : ScribePalette.amberSurface,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(
          color: (allReady ? ScribePalette.success : ScribePalette.amber)
              .withValues(alpha: 0.35),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Icon(
                allReady
                    ? Icons.verified_outlined
                    : Icons.health_and_safety_outlined,
                size: 18,
                color: allReady ? ScribePalette.success : ScribePalette.amber,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Text(
                  allReady
                      ? '导出前文学阅读体检：$passedCount/4 已达手机 / 电纸书阅读标准'
                      : '导出前文学阅读体检：$passedCount/4 项达标（建议开启一键文学纯文字重排）',
                  style: TextStyle(
                    fontWeight: FontWeight.w600,
                    fontSize: ScribeType.label,
                    color: allReady
                        ? ScribePalette.success
                        : ScribePalette.amber,
                  ),
                ),
              ),
              if (!allReady)
                TextButton.icon(
                  key: const ValueKey('export-literary-health-autofix'),
                  onPressed: _running
                      ? null
                      : () => setState(() {
                          _literatureReflow = true;
                          _includeFurniture = false;
                          if (_selected.isEmpty) {
                            _selected.add(ExportFormatId.epub);
                          }
                        }),
                  icon: const Icon(Icons.auto_fix_high, size: 16),
                  label: const Text('一键达标'),
                ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x2),
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x15,
            children: <Widget>[
              _healthBadge(
                ok: reflowOk,
                label: reflowOk ? '跨页连贯重排：已开启' : '跨页连贯重排：未开启',
              ),
              _healthBadge(
                ok: furnitureOk,
                label: furnitureOk ? '页眉页脚剔除：已自动剔除' : '页眉页脚剔除：将保留页码',
              ),
              _healthBadge(
                ok: tocOk,
                label: tocOk
                    ? '可跳转目录：PDF目录 / 视觉聚章'
                    : '可跳转目录：请勾选 EPUB/MOBI/DOCX',
              ),
              _healthBadge(
                ok: verseAndFootnoteOk,
                label: verseAndFootnoteOk
                    ? '诗歌与脚注：无边框斜体 + 可点击脚注'
                    : '诗歌与脚注：标准模式',
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _healthBadge({required bool ok, required String label}) {
    final fg = ok ? ScribePalette.success : ScribePalette.amber;
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x2,
        vertical: ScribeSpacing.x1,
      ),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
        border: Border.all(color: fg.withValues(alpha: 0.35)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Icon(
            ok ? Icons.check_circle : Icons.warning_amber_rounded,
            size: 14,
            color: fg,
          ),
          const SizedBox(width: ScribeSpacing.x1),
          Text(
            label,
            style: TextStyle(fontSize: ScribeType.micro, color: fg),
          ),
        ],
      ),
    );
  }

  Widget _buildFormatCard(BuildContext context, ExportFormatSpec spec) {
    final checked = _selected.contains(spec.id);
    return SizedBox(
      width: 310,
      child: InkWell(
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        onTap: _running
            ? null
            : () {
                setState(() {
                  if (checked) {
                    _selected.remove(spec.id);
                  } else {
                    _selected.add(spec.id);
                  }
                });
              },
        child: Container(
          padding: const EdgeInsets.all(ScribeSpacing.x3),
          decoration: BoxDecoration(
            color: checked ? ScribePalette.mist : ScribePalette.surfaceRaised,
            borderRadius: BorderRadius.circular(ScribeRadii.card),
            border: Border.all(
              color: checked ? ScribePalette.forest : ScribePalette.border,
              width: checked ? 1.5 : 1,
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                children: <Widget>[
                  Icon(
                    checked ? Icons.check_box : Icons.check_box_outline_blank,
                    size: 18,
                    color: checked
                        ? ScribePalette.forest
                        : ScribePalette.mutedInk,
                  ),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      spec.displayName,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: Theme.of(context).textTheme.titleSmall,
                    ),
                  ),
                  const SizedBox(width: 6),
                  Text(
                    '.${spec.extension}',
                    style: ScribeTheme.monoStyle(fontSize: ScribeType.micro),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Text(
                spec.tagline,
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.ink,
                ),
              ),
              const SizedBox(height: 6),
              Text(
                '适用：${spec.bestFor}',
                style: const TextStyle(
                  fontSize: ScribeType.micro,
                  color: ScribePalette.mutedInk,
                ),
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 4,
                runSpacing: 4,
                children: <Widget>[
                  if (spec.supportsPoetry) _capBadge('诗歌缩进'),
                  if (spec.supportsFootnotes) _capBadge('脚注'),
                  if (spec.supportsSmallCapsAndItalics) _capBadge('斜体/小字'),
                  if (spec.supportsEmbeddedImages) _capBadge('插图'),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _capBadge(String text) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x15,
        vertical: ScribeSpacing.x05,
      ),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Text(
        text,
        style: const TextStyle(
          fontSize: ScribeType.micro,
          color: ScribePalette.mutedInk,
          fontWeight: FontWeight.w500,
        ),
      ),
    );
  }

  Widget _buildRecordRow(ExportTaskRecord record) {
    final spec = exportFormatSpecOf(record.format);
    final IconData icon;
    final Color color;
    switch (record.status) {
      case ExportTaskStatus.idle:
        icon = Icons.schedule;
        color = ScribePalette.mutedInk;
      case ExportTaskStatus.running:
        icon = Icons.sync;
        color = ScribePalette.info;
      case ExportTaskStatus.succeeded:
        icon = Icons.check_circle_outline;
        color = ScribePalette.success;
      case ExportTaskStatus.failed:
        icon = Icons.error_outline;
        color = ScribePalette.amber;
    }
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: ScribeSpacing.x1),
      child: Row(
        children: <Widget>[
          Icon(icon, size: 16, color: color),
          const SizedBox(width: 8),
          SizedBox(
            width: 96,
            child: Text(
              spec.displayName,
              style: const TextStyle(
                fontWeight: FontWeight.w600,
                fontSize: ScribeType.caption,
              ),
            ),
          ),
          Expanded(
            child: Text(
              '${record.message} (${record.outputPath})',
              overflow: TextOverflow.ellipsis,
              style: TextStyle(fontSize: ScribeType.caption, color: color),
            ),
          ),
        ],
      ),
    );
  }
}

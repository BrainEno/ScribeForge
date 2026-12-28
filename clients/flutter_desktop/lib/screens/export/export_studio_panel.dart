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
    this.onWirelessShare,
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

  /// Optional callback invoked when the user triggers one-click LAN wireless
  /// transfer on a freshly exported book file (#319).
  final Future<void> Function(ExportTaskRecord record)? onWirelessShare;

  @override
  State<ExportStudioPanel> createState() => _ExportStudioPanelState();
}

class _ExportStudioPanelState extends State<ExportStudioPanel> {
  late Set<ExportFormatId> _selected;
  late TextEditingController _dirController;
  late TextEditingController _stemController;
  late TextEditingController _ownerController;
  late TextEditingController _mottoController;
  String _normalization = 'conservative';
  bool _literatureReflow = true;
  bool _includeFurniture = false;
  bool _includeColophon = false;
  ExLibrisStyleId _exLibrisStyle = ExLibrisStyleId.classicSeal;
  bool _running = false;
  String? _autofixNotice;
  String? _verifiedConfigSignature;
  final Set<ExportFormatId> _verifiedFormats = <ExportFormatId>{};
  final Map<ExportFormatId, ExportTaskRecord> _records =
      <ExportFormatId, ExportTaskRecord>{};

  String get _currentConfigSignature =>
      '$_normalization|$_literatureReflow|$_includeFurniture';

  Set<ExportFormatId> get _activeVerifiedFormats =>
      _verifiedConfigSignature == _currentConfigSignature
      ? _verifiedFormats
      : const <ExportFormatId>{};

  void _invalidateVerificationIfConfigChanged() {
    if (_verifiedConfigSignature != _currentConfigSignature) {
      _verifiedFormats.clear();
      _verifiedConfigSignature = null;
    }
  }

  @override
  void initState() {
    super.initState();
    _selected = Set<ExportFormatId>.of(widget.initialSelectedFormats);
    _dirController = TextEditingController(text: widget.initialOutputDir);
    _stemController = TextEditingController(text: widget.initialBaseName);
    _ownerController = TextEditingController();
    _mottoController = TextEditingController();
  }

  @override
  void dispose() {
    _dirController.dispose();
    _stemController.dispose();
    _ownerController.dispose();
    _mottoController.dispose();
    super.dispose();
  }

  void _applyLiteraryAutofix() {
    final beforeSelected = Set<ExportFormatId>.of(_selected);
    final needsReflowFormat = !_selected.any(
      (f) => exportFormatSpecOf(f).supportsChapterReflow,
    );
    final needsTocFormat = !_selected.any(
      (f) => exportFormatSpecOf(f).supportsNavigableToc,
    );
    final needsVerseAndFootnoteFormat = !_selected.any(
      (f) =>
          exportFormatSpecOf(f).supportsPoetry &&
          exportFormatSpecOf(f).supportsClickableFootnotes,
    );
    final needsEpub =
        _selected.isEmpty ||
        needsReflowFormat ||
        needsTocFormat ||
        needsVerseAndFootnoteFormat;

    setState(() {
      _literatureReflow = true;
      _includeFurniture = false;
      var addedEpub = false;
      if (needsEpub && !_selected.contains(ExportFormatId.epub)) {
        _selected.add(ExportFormatId.epub);
        addedEpub = true;
      }
      if (addedEpub) {
        if (beforeSelected.isEmpty) {
          _autofixNotice = '已启用文学纯文字重排与页眉页脚剔除，并自动勾选推荐格式 EPUB 3；请点击导出完成成品验证。';
        } else {
          final preserved = beforeSelected
              .map((f) => exportFormatSpecOf(f).displayName)
              .join('、');
          _autofixNotice =
              '已保留原有格式（$preserved），并额外勾选推荐格式 EPUB 3 以补齐可跳转目录与可点击脚注能力；请点击导出完成成品验证。';
        }
      } else {
        _autofixNotice = '已补齐文学阅读导出配置（跨页连贯重排已开启、页眉页脚已剔除）；请点击导出完成成品验证。';
      }
      _invalidateVerificationIfConfigChanged();
    });
  }

  Future<void> _runBatchExport() async {
    if (_selected.isEmpty || _running) return;
    final runSignature = _currentConfigSignature;
    final request = ExportBatchRequest(
      storePath: widget.storePath,
      outputDirectory: _dirController.text.trim(),
      baseFilename: _stemController.text.trim(),
      selectedFormats: _selected,
      includePageFurniture: _includeFurniture,
      normalization: _normalization,
      literatureReflow: _literatureReflow,
      includeColophon: _includeColophon,
      exLibrisOwner: _ownerController.text.trim(),
      exLibrisMotto: _mottoController.text.trim(),
      exLibrisStyle: _exLibrisStyle,
    );

    setState(() {
      _running = true;
      if (_verifiedConfigSignature != runSignature) {
        _verifiedFormats.clear();
        _verifiedConfigSignature = runSignature;
      }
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
          if (_currentConfigSignature == runSignature) {
            _verifiedConfigSignature = runSignature;
            _verifiedFormats.add(fmt);
          }
        });
      } catch (error) {
        if (!mounted) return;
        setState(() {
          final prev = _records[fmt]!;
          _records[fmt] = prev.copyWith(
            status: ExportTaskStatus.failed,
            message: '$error',
          );
          _verifiedFormats.remove(fmt);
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
                        _autofixNotice = null;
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
                        setState(() {
                          _normalization = sel.first;
                          _autofixNotice = null;
                          _invalidateVerificationIfConfigChanged();
                        });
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
                        _autofixNotice = null;
                        _invalidateVerificationIfConfigChanged();
                      }),
              ),
              FilterChip(
                label: const Text('保留页眉/页脚/页码'),
                selected: _includeFurniture,
                onSelected: _running
                    ? null
                    : (val) => setState(() {
                        _includeFurniture = val;
                        _autofixNotice = null;
                        _invalidateVerificationIfConfigChanged();
                      }),
              ),
              FilterChip(
                key: const ValueKey('export-studio-colophon-chip'),
                avatar: const Icon(Icons.workspace_premium_outlined, size: 16),
                label: const Text('嵌入藏书票与修复牌记'),
                tooltip:
                    '在 EPUB 3 书尾写入个人矢量藏书票、修复统计与底本指纹，并生成 .colophon.json 侧车档案',
                selected: _includeColophon,
                onSelected: _running
                    ? null
                    : (val) => setState(() => _includeColophon = val),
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
          if (_includeColophon) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x3),
            _buildColophonCustomizer(context),
          ],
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
    final report = evaluateLiteraryReadingHealth(
      selectedFormats: _selected,
      literatureReflow: _literatureReflow,
      includePageFurniture: _includeFurniture,
      verifiedFormatsForCurrentConfig: _activeVerifiedFormats,
    );

    final Color bg;
    final Color fg;
    final IconData icon;
    final String headline;
    if (report.allVerified) {
      bg = ScribePalette.successSurface;
      fg = ScribePalette.success;
      icon = Icons.verified_outlined;
      headline = '导出前文学阅读体检：4/4 已导出验证（达到手机 / 电纸书阅读标准）';
    } else if (report.allConfigured) {
      bg = ScribePalette.infoSurface;
      fg = ScribePalette.info;
      icon = Icons.fact_check_outlined;
      headline = '导出前文学阅读体检：4/4 配置已就绪（待导出后验证成品）';
    } else {
      bg = ScribePalette.amberSurface;
      fg = ScribePalette.amber;
      icon = Icons.health_and_safety_outlined;
      headline = '导出前文学阅读体检：${report.configuredCount}/4 配置就绪（建议点击一键达标补齐配置）';
    }

    return Container(
      key: const ValueKey('export-literary-health-card'),
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: fg.withValues(alpha: 0.35)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Icon(icon, size: 18, color: fg),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Text(
                  headline,
                  style: TextStyle(
                    fontWeight: FontWeight.w600,
                    fontSize: ScribeType.label,
                    color: fg,
                  ),
                ),
              ),
              if (report.needsAutofix)
                TextButton.icon(
                  key: const ValueKey('export-literary-health-autofix'),
                  onPressed: _running ? null : _applyLiteraryAutofix,
                  icon: const Icon(Icons.auto_fix_high, size: 16),
                  label: const Text('一键达标'),
                ),
            ],
          ),
          if (_autofixNotice != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x15),
            Text(
              _autofixNotice!,
              key: const ValueKey('export-literary-autofix-notice'),
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.ink,
              ),
            ),
          ],
          const SizedBox(height: ScribeSpacing.x2),
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x15,
            children: <Widget>[
              for (final check in report.checks) _healthBadge(check),
            ],
          ),
        ],
      ),
    );
  }

  Widget _healthBadge(LiteraryHealthCheck check) {
    final Color fg;
    final IconData icon;
    switch (check.status) {
      case LiteraryHealthStatus.verified:
        fg = ScribePalette.success;
        icon = Icons.check_circle;
      case LiteraryHealthStatus.configuredPendingVerification:
        fg = ScribePalette.info;
        icon = Icons.schedule;
      case LiteraryHealthStatus.notReady:
        fg = ScribePalette.amber;
        icon = Icons.warning_amber_rounded;
    }
    return Container(
      key: ValueKey('export-health-badge-${check.id}'),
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
          Icon(icon, size: 14, color: fg),
          const SizedBox(width: ScribeSpacing.x1),
          Flexible(
            child: Text(
              check.detail,
              style: TextStyle(fontSize: ScribeType.micro, color: fg),
            ),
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
        key: ValueKey('export-format-card-${spec.id.name}'),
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
                  _autofixNotice = null;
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
                  const SizedBox(width: ScribeSpacing.x15),
                  Expanded(
                    child: Text(
                      spec.displayName,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: Theme.of(context).textTheme.titleSmall,
                    ),
                  ),
                  const SizedBox(width: ScribeSpacing.x15),
                  Text(
                    '.${spec.extension}',
                    style: ScribeTheme.monoStyle(fontSize: ScribeType.micro),
                  ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                spec.tagline,
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.ink,
                ),
              ),
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                '适用：${spec.bestFor}',
                style: const TextStyle(
                  fontSize: ScribeType.micro,
                  color: ScribePalette.mutedInk,
                ),
              ),
              const SizedBox(height: ScribeSpacing.x2),
              Wrap(
                spacing: ScribeSpacing.x1,
                runSpacing: ScribeSpacing.x1,
                children: <Widget>[
                  if (spec.supportsNavigableToc) _capBadge('可跳转目录'),
                  if (spec.supportsPoetry) _capBadge('诗歌缩进'),
                  if (spec.supportsClickableFootnotes)
                    _capBadge('可点击脚注')
                  else if (spec.supportsFootnotes)
                    _capBadge('脚注文本'),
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
          const SizedBox(width: ScribeSpacing.x2),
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
          if (record.status == ExportTaskStatus.succeeded &&
              widget.onWirelessShare != null)
            TextButton.icon(
              key: ValueKey('export-studio-share-${record.format.name}'),
              onPressed: _running
                  ? null
                  : () => widget.onWirelessShare!(record),
              icon: const Icon(Icons.qr_code_2, size: 16),
              label: const Text('无线传书'),
            ),
        ],
      ),
    );
  }

  Widget _buildColophonCustomizer(BuildContext context) {
    final ownerPreview = _ownerController.text.trim().isEmpty
        ? '私人藏书'
        : _ownerController.text.trim();
    final mottoPreview = _mottoController.text.trim().isEmpty
        ? '字句归真，纸墨长存'
        : _mottoController.text.trim();
    return Container(
      key: const ValueKey('export-colophon-customizer'),
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.canvas,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(
                Icons.bookmark_added_outlined,
                size: 16,
                color: ScribePalette.forest,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Text(
                '个人藏书票与数字化修复牌记（EPUB 3 专属）',
                style: Theme.of(context).textTheme.titleSmall,
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x2),
          Row(
            children: <Widget>[
              Expanded(
                child: TextField(
                  key: const ValueKey('export-colophon-owner-field'),
                  controller: _ownerController,
                  enabled: !_running,
                  onChanged: (_) => setState(() {}),
                  decoration: const InputDecoration(
                    labelText: '藏书人 / 书斋名',
                    hintText: '例如：林氏藏书 / 山居书屋',
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: ScribeSpacing.x3),
              Expanded(
                child: TextField(
                  key: const ValueKey('export-colophon-motto-field'),
                  controller: _mottoController,
                  enabled: !_running,
                  onChanged: (_) => setState(() {}),
                  decoration: const InputDecoration(
                    labelText: '题词 / 格言',
                    hintText: '例如：字句归真，纸墨长存',
                    isDense: true,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x2),
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x1,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: <Widget>[
              for (final style in ExLibrisStyleId.values)
                ChoiceChip(
                  key: ValueKey('export-colophon-style-${style.cliValue}'),
                  label: Text(style.label),
                  selected: _exLibrisStyle == style,
                  onSelected: _running
                      ? null
                      : (_) => setState(() => _exLibrisStyle = style),
                ),
              Container(
                key: const ValueKey('export-colophon-preview'),
                padding: const EdgeInsets.symmetric(
                  horizontal: ScribeSpacing.x3,
                  vertical: ScribeSpacing.x15,
                ),
                decoration: BoxDecoration(
                  color: ScribePalette.paper,
                  borderRadius: BorderRadius.circular(ScribeRadii.chip),
                  border: Border.all(
                    color: ScribePalette.sealVermilion.withValues(alpha: 0.45),
                  ),
                ),
                child: Text(
                  'EX LIBRIS · $ownerPreview · $mottoPreview (${_exLibrisStyle.label})',
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

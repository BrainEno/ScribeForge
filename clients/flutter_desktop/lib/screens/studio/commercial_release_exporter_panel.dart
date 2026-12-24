import 'package:flutter/material.dart';

import '../../models/commercial_maturity_models.dart';
import '../../services/pro_analysis_service.dart';
import '../../theme/scribe_theme.dart';

/// Multi-format commercial publishing & verified release bundle workbench.
class CommercialReleaseExporterPanel extends StatefulWidget {
  const CommercialReleaseExporterPanel({
    super.key,
    required this.service,
    this.initialTitle = '',
    this.initialOutputDir = '',
    this.dbPath,
    this.projectId = 1,
    this.blocksJsonPath,
    this.initialResult,
    this.recentReleases = const <ReleaseBundleHistoryItem>[],
    this.onReleaseExported,
  });

  final ProAnalysisService? service;
  final String initialTitle;
  final String initialOutputDir;
  final String? dbPath;
  final int projectId;
  final String? blocksJsonPath;
  final CommercialExportResult? initialResult;
  final List<ReleaseBundleHistoryItem> recentReleases;
  final ValueChanged<CommercialExportResult>? onReleaseExported;

  @override
  State<CommercialReleaseExporterPanel> createState() =>
      _CommercialReleaseExporterPanelState();
}

class _CommercialReleaseExporterPanelState
    extends State<CommercialReleaseExporterPanel> {
  static const Map<String, String> _formatLabels = <String, String>{
    'epub3': 'EPUB 3 精排电子书',
    'pdf_print': '印刷级 PDF（镜像页边距）',
    'html5': '单文件 HTML5 网页阅读器',
    'docx': 'Word (.docx) 可编辑稿',
    'mobi': 'Kindle MOBI 电子书',
    'markdown': '出版级 Markdown',
  };

  static const List<String> _themeOptions = <String>[
    'modern-cjk-literary',
    'classic-cjk-vertical',
    'academic-monograph',
    'classic-western-serif',
    'eink-minimal',
  ];

  static const List<String> _trimOptions = <String>[
    'A5',
    'trade_6x9',
    'B5',
    'A4',
  ];

  late final TextEditingController _titleController;
  late final TextEditingController _authorController;
  late final TextEditingController _publisherController;
  late final TextEditingController _outputDirController;

  final Set<String> _selectedFormats = <String>{
    'epub3',
    'pdf_print',
    'html5',
    'docx',
    'mobi',
    'markdown',
  };
  String _selectedTheme = 'modern-cjk-literary';
  String _selectedTrimSize = 'A5';
  bool _exporting = false;
  String? _error;
  CommercialExportResult? _result;

  @override
  void initState() {
    super.initState();
    _titleController = TextEditingController(text: widget.initialTitle);
    _authorController = TextEditingController(text: 'Unknown Author');
    _publisherController = TextEditingController(text: 'ScribeForge Press');
    _outputDirController = TextEditingController(text: widget.initialOutputDir);
    _result = widget.initialResult;
  }

  @override
  void dispose() {
    _titleController.dispose();
    _authorController.dispose();
    _publisherController.dispose();
    _outputDirController.dispose();
    super.dispose();
  }

  Future<void> _runExport() async {
    final svc = widget.service;
    if (svc == null) {
      setState(() => _error = '当前未配置 Python 商业分析服务。');
      return;
    }
    if (_titleController.text.trim().isEmpty ||
        _outputDirController.text.trim().isEmpty) {
      setState(() => _error = '请填写书名和发行包输出目录。');
      return;
    }
    if (_selectedFormats.isEmpty) {
      setState(() => _error = '请至少选择一种导出格式。');
      return;
    }
    setState(() {
      _exporting = true;
      _error = null;
    });
    try {
      final res = await svc.runCommercialExport(
        outputDir: _outputDirController.text.trim(),
        title: _titleController.text.trim(),
        authors: _authorController.text
            .split(RegExp(r'[,，/]'))
            .map((e) => e.trim())
            .where((e) => e.isNotEmpty)
            .toList(growable: false),
        publisher: _publisherController.text.trim(),
        themeId: _selectedTheme,
        trimSize: _selectedTrimSize,
        formats: _selectedFormats.toList(growable: false),
        blocksJsonPath: widget.blocksJsonPath,
        dbPath: widget.dbPath,
        projectId: widget.projectId,
      );
      if (!mounted) return;
      setState(() {
        _result = res;
        _exporting = false;
      });
      widget.onReleaseExported?.call(res);
    } on ProAnalysisException catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = exc.message;
        _exporting = false;
      });
    } catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = '多格式发行包导出失败：$exc';
        _exporting = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      children: <Widget>[
        _buildConfigCard(),
        if (_error != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          Container(
            padding: const EdgeInsets.all(ScribeSpacing.x3),
            decoration: BoxDecoration(
              color: ScribePalette.amberSurface,
              borderRadius: BorderRadius.circular(ScribeRadii.control),
              border: Border.all(color: ScribePalette.amber),
            ),
            child: Text(
              _error!,
              style: const TextStyle(
                fontSize: ScribeType.label,
                color: ScribePalette.ink,
              ),
            ),
          ),
        ],
        if (_result != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          _buildResultCard(_result!),
        ],
        if (widget.recentReleases.isNotEmpty) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          _buildHistoryCard(),
        ],
      ],
    );
  }

  Widget _buildConfigCard() {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Text(
            '多格式商业发行包构建器（含 ONIX 3.0 与 SHA-256 校验）',
            style: TextStyle(
              fontSize: ScribeType.sectionTitle,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Row(
            children: <Widget>[
              Expanded(
                flex: 2,
                child: TextField(
                  controller: _titleController,
                  decoration: const InputDecoration(
                    labelText: '书名',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: ScribeSpacing.x2),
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
                  controller: _publisherController,
                  decoration: const InputDecoration(
                    labelText: '出版社 / 发行方',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x25),
          Row(
            children: <Widget>[
              Expanded(
                flex: 3,
                child: TextField(
                  controller: _outputDirController,
                  decoration: const InputDecoration(
                    labelText: '发行包输出目录',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: ScribeSpacing.x2),
              DropdownButton<String>(
                value: _selectedTheme,
                items: _themeOptions
                    .map(
                      (t) => DropdownMenuItem<String>(value: t, child: Text(t)),
                    )
                    .toList(growable: false),
                onChanged: (v) {
                  if (v != null) setState(() => _selectedTheme = v);
                },
              ),
              const SizedBox(width: ScribeSpacing.x2),
              DropdownButton<String>(
                value: _selectedTrimSize,
                items: _trimOptions
                    .map(
                      (t) => DropdownMenuItem<String>(
                        value: t,
                        child: Text('开本 $t'),
                      ),
                    )
                    .toList(growable: false),
                onChanged: (v) {
                  if (v != null) setState(() => _selectedTrimSize = v);
                },
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x15,
            children: _formatLabels.entries
                .map((entry) {
                  final selected = _selectedFormats.contains(entry.key);
                  return FilterChip(
                    label: Text(entry.value),
                    selected: selected,
                    onSelected: (checked) {
                      setState(() {
                        if (checked) {
                          _selectedFormats.add(entry.key);
                        } else {
                          _selectedFormats.remove(entry.key);
                        }
                      });
                    },
                  );
                })
                .toList(growable: false),
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Align(
            alignment: Alignment.centerRight,
            child: FilledButton.icon(
              onPressed: _exporting ? null : _runExport,
              icon: _exporting
                  ? const SizedBox(
                      width: ScribeSpacing.x4,
                      height: ScribeSpacing.x4,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.publish),
              label: Text(_exporting ? '正在生成并校验…' : '一键构建商业发行包'),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildResultCard(CommercialExportResult res) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: res.verifiedValid
            ? ScribePalette.successSurface
            : ScribePalette.amberSurface,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(
          color: res.verifiedValid
              ? ScribePalette.success
              : ScribePalette.amber,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            res.verifiedValid
                ? '发行包构建并校验通过（ONIX 3.0：${res.onixValid ? "有效" : "缺失"}）'
                : '发行包存在校验警告',
            style: const TextStyle(
              fontSize: ScribeType.subhead,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x1),
          Text(
            '清单 SHA-256：${res.bundleSha256} · 输出目录：${res.outputDir}',
            style: const TextStyle(
              fontSize: ScribeType.caption,
              color: ScribePalette.mutedInk,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x3),
          for (final art in res.artifacts)
            Padding(
              padding: const EdgeInsets.only(bottom: ScribeSpacing.x15),
              child: Text(
                '• [${art.format}] ${art.filename} (${art.byteSize} bytes'
                '${art.pageCount != null ? ", ${art.pageCount} 页" : ""})',
                style: const TextStyle(
                  fontSize: ScribeType.label,
                  color: ScribePalette.ink,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildHistoryCard() {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            '历史发行包记录 (${widget.recentReleases.length})',
            style: const TextStyle(
              fontSize: ScribeType.subhead,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          for (final rel in widget.recentReleases)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(
                '${rel.bookTitle} (${rel.formats.join(", ")})',
                style: const TextStyle(
                  fontSize: ScribeType.body,
                  fontWeight: FontWeight.w600,
                  color: ScribePalette.ink,
                ),
              ),
              subtitle: Text(
                '主题：${rel.themeId} · 预检 ${rel.preflightScore.toStringAsFixed(1)} · ${rel.createdAt}',
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.mutedInk,
                ),
              ),
            ),
        ],
      ),
    );
  }
}

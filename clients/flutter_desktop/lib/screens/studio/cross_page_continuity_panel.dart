import 'package:flutter/material.dart';

import '../../models/commercial_maturity_models.dart';
import '../../services/pro_analysis_service.dart';
import '../../theme/scribe_theme.dart';

/// Cross-page structural continuity inspector wired to `book-continuity`.
class CrossPageContinuityPanel extends StatefulWidget {
  const CrossPageContinuityPanel({
    super.key,
    required this.service,
    this.dbPath,
    this.projectId = 1,
    this.blocksJsonPath,
    this.initialReport,
    this.onJumpToPage,
  });

  final ProAnalysisService? service;
  final String? dbPath;
  final int projectId;
  final String? blocksJsonPath;
  final BookContinuityReport? initialReport;
  final ValueChanged<int>? onJumpToPage;

  @override
  State<CrossPageContinuityPanel> createState() =>
      _CrossPageContinuityPanelState();
}

class _CrossPageContinuityPanelState extends State<CrossPageContinuityPanel> {
  BookContinuityReport? _report;
  bool _loading = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _report = widget.initialReport;
  }

  Future<void> _analyze() async {
    final svc = widget.service;
    if (svc == null) {
      setState(() => _error = '当前未配置 Python 商业分析服务。');
      return;
    }
    if ((widget.dbPath == null || widget.dbPath!.isEmpty) &&
        (widget.blocksJsonPath == null || widget.blocksJsonPath!.isEmpty)) {
      setState(() => _error = '请先打开一个包含 SQLite 数据库或文本块 JSON 的项目。');
      return;
    }
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final result = await svc.runBookContinuity(
        dbPath: widget.dbPath,
        projectId: widget.projectId,
        blocksJsonPath: widget.blocksJsonPath,
      );
      if (!mounted) return;
      setState(() {
        _report = result;
        _loading = false;
      });
    } on ProAnalysisException catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = exc.message;
        _loading = false;
      });
    } catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = '跨页连续性分析失败：$exc';
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final report = _report;
    return ListView(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      children: <Widget>[
        _buildHeaderCard(report),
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
        if (report != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x4),
          _buildSummaryStrip(report),
          const SizedBox(height: ScribeSpacing.x4),
          _buildParagraphMergesSection(report),
          const SizedBox(height: ScribeSpacing.x4),
          _buildStitchedTablesSection(report),
          const SizedBox(height: ScribeSpacing.x4),
          _buildFootnotesSection(report),
          const SizedBox(height: ScribeSpacing.x4),
          _buildPaginationAnomaliesSection(report),
        ],
      ],
    );
  }

  Widget _buildHeaderCard(BookContinuityReport? report) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                const Text(
                  '跨页结构连续性审查（大部头 300–600 页）',
                  style: TextStyle(
                    fontSize: ScribeType.sectionTitle,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
                const SizedBox(height: ScribeSpacing.x1),
                Text(
                  report == null
                      ? '自动检测跨页断行段落、多页续表拼接、跨页脚注绑定以及页眉/页码跳号异常。'
                      : '已分析 ${report.totalPages} 页 · 连续性健康分 ${report.continuityScore.toStringAsFixed(1)} / 100',
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.mutedInk,
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(width: ScribeSpacing.x3),
          FilledButton.icon(
            onPressed: _loading ? null : _analyze,
            icon: _loading
                ? const SizedBox(
                    width: ScribeSpacing.x4,
                    height: ScribeSpacing.x4,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.auto_fix_high),
            label: Text(_loading ? '分析中…' : '运行全书连续性分析'),
          ),
        ],
      ),
    );
  }

  Widget _buildSummaryStrip(BookContinuityReport report) {
    final orphanCount = report.footnoteLinks.where((f) => f.isIssue).length;
    return Wrap(
      spacing: ScribeSpacing.x3,
      runSpacing: ScribeSpacing.x2,
      children: <Widget>[
        _StatBox(
          label: '跨页段落续接',
          value: '${report.paragraphMerges.length}',
          highlight: false,
        ),
        _StatBox(
          label: '多页续表拼接',
          value: '${report.stitchedTables.length}',
          highlight: false,
        ),
        _StatBox(
          label: '脚注关联总数',
          value: '${report.footnoteLinks.length}',
          highlight: false,
        ),
        _StatBox(
          label: '孤立/未匹配脚注',
          value: '$orphanCount',
          highlight: orphanCount > 0,
        ),
        _StatBox(
          label: '页码/页眉异常',
          value: '${report.paginationAnomalies.length}',
          highlight: report.paginationAnomalies.isNotEmpty,
        ),
      ],
    );
  }

  Widget _buildParagraphMergesSection(BookContinuityReport report) {
    return _SectionContainer(
      title: '跨页段落续接建议 (${report.paragraphMerges.length})',
      emptyText: '未发现需要跨页合并的断行段落。',
      children: report.paragraphMerges
          .map((m) {
            return ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(
                '第 ${m.fromPage + 1} 页 → 第 ${m.toPage + 1} 页 (${m.joinStyle} · ${(m.confidence * 100).toStringAsFixed(0)}%)',
                style: const TextStyle(
                  fontSize: ScribeType.body,
                  fontWeight: FontWeight.w600,
                  color: ScribePalette.ink,
                ),
              ),
              subtitle: Text(
                m.mergedPreview,
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.mutedInk,
                ),
              ),
              trailing: widget.onJumpToPage == null
                  ? null
                  : TextButton(
                      onPressed: () => widget.onJumpToPage!(m.fromPage),
                      child: const Text('定位'),
                    ),
            );
          })
          .toList(growable: false),
    );
  }

  Widget _buildStitchedTablesSection(BookContinuityReport report) {
    return _SectionContainer(
      title: '多页续表拼接 (${report.stitchedTables.length})',
      emptyText: '未检测到跨页续表。',
      children: report.stitchedTables
          .map((t) {
            return ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(
                '${t.tableId} · 跨页 ${t.pageIndices.map((p) => p + 1).join(", ")} (${t.columnCount} 列, ${t.totalDataRows} 行)',
                style: const TextStyle(
                  fontSize: ScribeType.body,
                  fontWeight: FontWeight.w600,
                  color: ScribePalette.ink,
                ),
              ),
              subtitle: Text(
                '表头：${t.headerRow.join(" | ")} · 自动去重重复表头 ${t.repeatedHeadersRemoved} 次',
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.mutedInk,
                ),
              ),
            );
          })
          .toList(growable: false),
    );
  }

  Widget _buildFootnotesSection(BookContinuityReport report) {
    return _SectionContainer(
      title: '跨页脚注与尾注绑定 (${report.footnoteLinks.length})',
      emptyText: '未检测到脚注标记。',
      children: report.footnoteLinks
          .map((f) {
            return ListTile(
              contentPadding: EdgeInsets.zero,
              leading: Icon(
                f.isIssue ? Icons.error_outline : Icons.link,
                color: f.isIssue ? ScribePalette.amber : ScribePalette.success,
              ),
              title: Text(
                '注 [${f.marker}] · 状态：${f.status}',
                style: const TextStyle(
                  fontSize: ScribeType.body,
                  fontWeight: FontWeight.w600,
                  color: ScribePalette.ink,
                ),
              ),
              subtitle: Text(
                f.definitionText.isNotEmpty
                    ? f.definitionText
                    : '正文引用页：${f.calloutPage != null ? f.calloutPage! + 1 : "-"}（未找到对应注文）',
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.mutedInk,
                ),
              ),
            );
          })
          .toList(growable: false),
    );
  }

  Widget _buildPaginationAnomaliesSection(BookContinuityReport report) {
    return _SectionContainer(
      title: '页码跳号与页眉漂移审计 (${report.paginationAnomalies.length})',
      emptyText: '全书页码序列连续，无重复或跳号异常。',
      children: report.paginationAnomalies
          .map((a) {
            return ListTile(
              contentPadding: EdgeInsets.zero,
              leading: const Icon(
                Icons.warning_amber_rounded,
                color: ScribePalette.amber,
              ),
              title: Text(
                '第 ${a.pageIndex + 1} 页 · ${a.kind}（预期 ${a.expectedValue} / 实测 ${a.observedValue.isEmpty ? "缺失" : a.observedValue}）',
                style: const TextStyle(
                  fontSize: ScribeType.body,
                  fontWeight: FontWeight.w600,
                  color: ScribePalette.ink,
                ),
              ),
              subtitle: Text(
                a.detail,
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.mutedInk,
                ),
              ),
            );
          })
          .toList(growable: false),
    );
  }
}

class _StatBox extends StatelessWidget {
  const _StatBox({
    required this.label,
    required this.value,
    required this.highlight,
  });

  final String label;
  final String value;
  final bool highlight;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x35,
        vertical: ScribeSpacing.x25,
      ),
      decoration: BoxDecoration(
        color: highlight ? ScribePalette.amberSurface : ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(
          color: highlight ? ScribePalette.amber : ScribePalette.border,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            label,
            style: const TextStyle(
              fontSize: ScribeType.micro,
              color: ScribePalette.mutedInk,
            ),
          ),
          Text(
            value,
            style: const TextStyle(
              fontSize: ScribeType.headline,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
        ],
      ),
    );
  }
}

class _SectionContainer extends StatelessWidget {
  const _SectionContainer({
    required this.title,
    required this.emptyText,
    required this.children,
  });

  final String title;
  final String emptyText;
  final List<Widget> children;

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
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            title,
            style: const TextStyle(
              fontSize: ScribeType.subhead,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          if (children.isEmpty)
            Text(
              emptyText,
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.mutedInk,
              ),
            )
          else
            ...children,
        ],
      ),
    );
  }
}

import 'package:flutter/material.dart';

import '../../models/commercial_maturity_models.dart';
import '../../services/pro_analysis_service.dart';
import '../../theme/scribe_theme.dart';

/// SQLite-backed terminology & glossary consistency studio wired to `glossary-manage`.
class GlossaryManagerPanel extends StatefulWidget {
  const GlossaryManagerPanel({
    super.key,
    required this.service,
    this.dbPath,
    this.projectId = 1,
    this.blocksJsonPath,
    this.initialTerms = const <GlossaryTermItem>[],
    this.initialOccurrences = const <GlossaryOccurrenceItem>[],
  });

  final ProAnalysisService? service;
  final String? dbPath;
  final int projectId;
  final String? blocksJsonPath;
  final List<GlossaryTermItem> initialTerms;
  final List<GlossaryOccurrenceItem> initialOccurrences;

  @override
  State<GlossaryManagerPanel> createState() => _GlossaryManagerPanelState();
}

class _GlossaryManagerPanelState extends State<GlossaryManagerPanel> {
  final TextEditingController _termController = TextEditingController();
  final TextEditingController _aliasesController = TextEditingController();
  final TextEditingController _notesController = TextEditingController();
  final TextEditingController _searchController = TextEditingController();

  String _category = 'person';
  String _matchMode = 'cjk_variant';
  bool _busy = false;
  String? _statusMessage;
  String? _error;
  String? _lastBatchToken;

  late List<GlossaryTermItem> _terms;
  late List<GlossaryOccurrenceItem> _occurrences;

  @override
  void initState() {
    super.initState();
    _terms = List<GlossaryTermItem>.from(widget.initialTerms);
    _occurrences = List<GlossaryOccurrenceItem>.from(widget.initialOccurrences);
  }

  @override
  void dispose() {
    _termController.dispose();
    _aliasesController.dispose();
    _notesController.dispose();
    _searchController.dispose();
    super.dispose();
  }

  bool _ensureReady() {
    if (widget.service == null) {
      setState(() => _error = '当前未配置 Python 商业分析服务。');
      return false;
    }
    if (widget.dbPath == null || widget.dbPath!.isEmpty) {
      setState(() => _error = '请先打开包含 SQLite 数据库的项目以持久化术语规则。');
      return false;
    }
    return true;
  }

  Future<void> _refresh() async {
    if (!_ensureReady()) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final data = await widget.service!.listGlossary(
        dbPath: widget.dbPath!,
        projectId: widget.projectId,
        search: _searchController.text.trim(),
      );
      if (!mounted) return;
      setState(() {
        _terms = data.terms;
        _occurrences = data.occurrences;
        _busy = false;
        _statusMessage =
            '已同步 ${data.terms.length} 条术语规则与 ${data.occurrences.length} 条待核查命中。';
      });
    } catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = '读取术语库失败：$exc';
        _busy = false;
      });
    }
  }

  Future<void> _addOrUpdateTerm() async {
    if (!_ensureReady()) return;
    final canonical = _termController.text.trim();
    if (canonical.isEmpty) {
      setState(() => _error = '请输入规范术语名称。');
      return;
    }
    final aliases = _aliasesController.text
        .split(RegExp(r'[|,，]'))
        .map((e) => e.trim())
        .where((e) => e.isNotEmpty)
        .toList(growable: false);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.service!.upsertGlossaryTerm(
        dbPath: widget.dbPath!,
        projectId: widget.projectId,
        canonicalTerm: canonical,
        aliases: aliases,
        category: _category,
        matchMode: _matchMode,
        notes: _notesController.text.trim(),
      );
      _termController.clear();
      _aliasesController.clear();
      _notesController.clear();
      await _refresh();
    } catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = '保存术语失败：$exc';
        _busy = false;
      });
    }
  }

  Future<void> _deleteTerm(int termId) async {
    if (!_ensureReady()) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.service!.deleteGlossaryTerm(
        dbPath: widget.dbPath!,
        projectId: widget.projectId,
        termId: termId,
      );
      await _refresh();
    } catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = '删除术语失败：$exc';
        _busy = false;
      });
    }
  }

  Future<void> _scanFullBook() async {
    if (!_ensureReady()) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final scan = await widget.service!.scanGlossaryConsistency(
        dbPath: widget.dbPath!,
        projectId: widget.projectId,
        blocksJsonPath: widget.blocksJsonPath,
      );
      if (!mounted) return;
      setState(() {
        _occurrences = scan.occurrences;
        _busy = false;
        _statusMessage =
            '全书扫描完成：检查 ${scan.blocksScanned} 个文本块，发现 ${scan.hitsFound} 处异形词/别名不一致（涉及 ${scan.pagesAffected.length} 页）。';
      });
    } catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = '全书术语扫描失败：$exc';
        _busy = false;
      });
    }
  }

  Future<void> _applyAllPending() async {
    if (!_ensureReady()) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final applied = await widget.service!.applyGlossaryFixes(
        dbPath: widget.dbPath!,
        projectId: widget.projectId,
        blocksJsonPath: widget.blocksJsonPath,
      );
      if (!mounted) return;
      setState(() {
        _lastBatchToken = applied.batchToken;
        _statusMessage =
            '已批量规范 ${applied.appliedOccurrenceCount} 处术语（批次令牌：${applied.batchToken}，可随时回滚）。';
      });
      await _refresh();
    } catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = '批量应用失败：$exc';
        _busy = false;
      });
    }
  }

  Future<void> _rollbackLastBatch() async {
    if (!_ensureReady() || _lastBatchToken == null) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final count = await widget.service!.rollbackGlossaryBatch(
        dbPath: widget.dbPath!,
        projectId: widget.projectId,
        batchToken: _lastBatchToken!,
      );
      if (!mounted) return;
      setState(() {
        _statusMessage = '已回滚批次 $_lastBatchToken，恢复 $count 条记录。';
        _lastBatchToken = null;
      });
      await _refresh();
    } catch (exc) {
      if (!mounted) return;
      setState(() {
        _error = '回滚失败：$exc';
        _busy = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final pendingCount = _occurrences
        .where((o) => o.status == 'pending')
        .length;
    return ListView(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      children: <Widget>[
        _buildTermEditorCard(),
        if (_error != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          _Banner(message: _error!, isWarning: true),
        ],
        if (_statusMessage != null) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          _Banner(message: _statusMessage!, isWarning: false),
        ],
        const SizedBox(height: ScribeSpacing.x4),
        _buildActionToolbar(pendingCount),
        const SizedBox(height: ScribeSpacing.x4),
        _buildTermsListCard(),
        const SizedBox(height: ScribeSpacing.x4),
        _buildOccurrencesCard(),
      ],
    );
  }

  Widget _buildTermEditorCard() {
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
            '全书术语库与 CJK 异形字一致性管理',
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
                  controller: _termController,
                  decoration: const InputDecoration(
                    labelText: '规范术语（如：康熙皇帝 / 辩证法）',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                flex: 3,
                child: TextField(
                  controller: _aliasesController,
                  decoration: const InputDecoration(
                    labelText: '别名 / OCR 常见误识（以 | 或逗号分隔）',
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
              DropdownButton<String>(
                value: _category,
                items: const <DropdownMenuItem<String>>[
                  DropdownMenuItem(value: 'person', child: Text('人名')),
                  DropdownMenuItem(value: 'place', child: Text('地名')),
                  DropdownMenuItem(value: 'concept', child: Text('专有名词')),
                  DropdownMenuItem(value: 'general', child: Text('通用')),
                ],
                onChanged: (v) {
                  if (v != null) setState(() => _category = v);
                },
              ),
              const SizedBox(width: ScribeSpacing.x3),
              DropdownButton<String>(
                value: _matchMode,
                items: const <DropdownMenuItem<String>>[
                  DropdownMenuItem(
                    value: 'cjk_variant',
                    child: Text('CJK 形近字自动检测'),
                  ),
                  DropdownMenuItem(value: 'exact', child: Text('精确别名匹配')),
                  DropdownMenuItem(value: 'regex', child: Text('正则规则')),
                ],
                onChanged: (v) {
                  if (v != null) setState(() => _matchMode = v);
                },
              ),
              const SizedBox(width: ScribeSpacing.x3),
              Expanded(
                child: TextField(
                  controller: _notesController,
                  decoration: const InputDecoration(
                    labelText: '校勘备注（可选）',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: ScribeSpacing.x2),
              FilledButton.icon(
                onPressed: _busy ? null : _addOrUpdateTerm,
                icon: const Icon(Icons.add),
                label: const Text('保存规则'),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildActionToolbar(int pendingCount) {
    return Wrap(
      spacing: ScribeSpacing.x25,
      runSpacing: ScribeSpacing.x2,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: <Widget>[
        SizedBox(
          width: 240,
          child: TextField(
            controller: _searchController,
            decoration: const InputDecoration(
              labelText: '搜索术语',
              prefixIcon: Icon(Icons.search),
              border: OutlineInputBorder(),
              isDense: true,
            ),
            onSubmitted: (_) => _refresh(),
          ),
        ),
        OutlinedButton.icon(
          onPressed: _busy ? null : _refresh,
          icon: const Icon(Icons.refresh),
          label: const Text('刷新术语库'),
        ),
        FilledButton.icon(
          onPressed: _busy ? null : _scanFullBook,
          icon: const Icon(Icons.manage_search),
          label: const Text('扫描全书一致性'),
        ),
        FilledButton.tonalIcon(
          onPressed: (_busy || pendingCount == 0) ? null : _applyAllPending,
          icon: const Icon(Icons.done_all),
          label: Text('一键规范全部待处理 ($pendingCount)'),
        ),
        if (_lastBatchToken != null)
          OutlinedButton.icon(
            onPressed: _busy ? null : _rollbackLastBatch,
            icon: const Icon(Icons.undo),
            label: const Text('回滚上次批量替换'),
          ),
      ],
    );
  }

  Widget _buildTermsListCard() {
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
            '已保存术语规则 (${_terms.length})',
            style: const TextStyle(
              fontSize: ScribeType.subhead,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          if (_terms.isEmpty)
            const Text(
              '当前项目尚无术语规则。添加常见人名、地名或易混淆汉字词条后即可执行全书批量校勘。',
              style: TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.mutedInk,
              ),
            )
          else
            for (final t in _terms)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(
                  '${t.canonicalTerm}  [${t.category} · ${t.matchMode}]',
                  style: const TextStyle(
                    fontSize: ScribeType.body,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
                subtitle: Text(
                  '别名：${t.aliases.isEmpty ? "（自动形近字检测）" : t.aliases.join("、")}'
                  '${t.notes.isNotEmpty ? " · 备注：${t.notes}" : ""}',
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.mutedInk,
                  ),
                ),
                trailing: IconButton(
                  tooltip: '删除规则',
                  onPressed: _busy ? null : () => _deleteTerm(t.termId),
                  icon: const Icon(Icons.delete_outline),
                ),
              ),
        ],
      ),
    );
  }

  Widget _buildOccurrencesCard() {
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
            '全书术语冲突与替换记录 (${_occurrences.length})',
            style: const TextStyle(
              fontSize: ScribeType.subhead,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          if (_occurrences.isEmpty)
            const Text(
              '暂无术语冲突记录。',
              style: TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.mutedInk,
              ),
            )
          else
            for (final occ in _occurrences.take(50))
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(
                  '第 ${occ.pageIndex + 1} 页：${occ.matchedText} → ${occ.suggestedText} (${occ.status})',
                  style: const TextStyle(
                    fontSize: ScribeType.body,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
                subtitle: Text(
                  occ.contextSnippet,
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

class _Banner extends StatelessWidget {
  const _Banner({required this.message, required this.isWarning});

  final String message;
  final bool isWarning;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: isWarning
            ? ScribePalette.amberSurface
            : ScribePalette.successSurface,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(
          color: isWarning ? ScribePalette.amber : ScribePalette.success,
        ),
      ),
      child: Text(
        message,
        style: const TextStyle(
          fontSize: ScribeType.label,
          color: ScribePalette.ink,
        ),
      ),
    );
  }
}

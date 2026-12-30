import 'package:flutter/material.dart';

import '../../models/proofread_archive_models.dart';
import '../../services/proofread_archive_service.dart';
import '../../theme/scribe_theme.dart';

/// Sigil-style Book-Wide Proofreading Workbench wired to `scribeforge proofread`.
///
/// Supports:
/// - Full-book CJK typography audit, OCR scanno suspicions, and rare characters (`scan`)
/// - Non-destructive Dry-Run ReplaceAll with per-match selection (`replace-preview` / `replace-apply`)
/// - Chinese chapter heading whitespace normalization (`normalize-headings`)
/// - Atomic rollback batch history and one-click revert (`history` / `replace-rollback`)
class SigilProofreadWorkbenchPanel extends StatefulWidget {
  const SigilProofreadWorkbenchPanel({
    super.key,
    required this.service,
    this.storePath,
    this.initialBundlePath,
    this.projectId,
    this.onJumpToPage,
  });

  final ProofreadArchiveService service;
  final String? storePath;
  final String? initialBundlePath;
  final int? projectId;
  final ValueChanged<int>? onJumpToPage;

  @override
  State<SigilProofreadWorkbenchPanel> createState() =>
      _SigilProofreadWorkbenchPanelState();
}

class _SigilProofreadWorkbenchPanelState
    extends State<SigilProofreadWorkbenchPanel> {
  static const List<String> _allScopes = <String>[
    'body',
    'heading',
    'footnote',
    'verse',
  ];

  late final TextEditingController _bundleController;
  final TextEditingController _patternController = TextEditingController();
  final TextEditingController _replacementController = TextEditingController();

  bool _useBundleSource = false;
  bool _isRegex = false;
  bool _ignoreCase = false;
  final Set<String> _selectedScopes = <String>{};

  bool _busy = false;
  int _requestGeneration = 0;
  String? _statusMessage;
  String? _errorMessage;

  ProofreadScanReport? _scanReport;
  ReplacePreviewPlan? _previewPlan;
  final Set<String> _excludedMatchIds = <String>{};
  List<ProofreadHistoryItem> _history = const <ProofreadHistoryItem>[];
  int _activeSection = 0;

  @override
  void initState() {
    super.initState();
    _bundleController = TextEditingController(
      text: widget.initialBundlePath ?? '',
    );
    _useBundleSource =
        (widget.initialBundlePath?.trim().isNotEmpty ?? false) ||
        (widget.storePath?.trim().isEmpty ?? true);
  }

  @override
  void didUpdateWidget(covariant SigilProofreadWorkbenchPanel oldWidget) {
    super.didUpdateWidget(oldWidget);
    final sourceChanged =
        oldWidget.storePath != widget.storePath ||
        oldWidget.projectId != widget.projectId ||
        oldWidget.initialBundlePath != widget.initialBundlePath;
    if (!sourceChanged) return;
    _requestGeneration++;
    if (oldWidget.initialBundlePath != widget.initialBundlePath &&
        (widget.initialBundlePath?.trim().isNotEmpty ?? false)) {
      _bundleController.text = widget.initialBundlePath!;
    }
    _useBundleSource =
        (_bundleController.text.trim().isNotEmpty &&
            oldWidget.initialBundlePath != widget.initialBundlePath) ||
        (widget.storePath?.trim().isEmpty ?? true);
    _busy = false;
    _scanReport = null;
    _previewPlan = null;
    _excludedMatchIds.clear();
    _history = const <ProofreadHistoryItem>[];
    _statusMessage = null;
    _errorMessage = null;
  }

  @override
  void dispose() {
    _requestGeneration++;
    _bundleController.dispose();
    _patternController.dispose();
    _replacementController.dispose();
    super.dispose();
  }

  void _invalidateForSourceChange({bool clearScan = false}) {
    _requestGeneration++;
    _busy = false;
    if (clearScan) {
      _scanReport = null;
    }
    _previewPlan = null;
    _excludedMatchIds.clear();
    _history = const <ProofreadHistoryItem>[];
    _errorMessage = null;
  }

  String? get _activeStorePath => _useBundleSource ? null : widget.storePath;

  String? get _activeBundlePath =>
      _useBundleSource ? _bundleController.text.trim() : null;

  bool get _hasValidSource {
    if (_useBundleSource) {
      return _bundleController.text.trim().isNotEmpty;
    }
    return widget.storePath?.trim().isNotEmpty ?? false;
  }

  Future<void> _runScan() async {
    if (_busy || !_hasValidSource) return;
    final generation = ++_requestGeneration;
    setState(() {
      _busy = true;
      _errorMessage = null;
      _statusMessage = '正在执行全书字频、OCR 形近错字与 CJK 排版扫描…';
    });
    try {
      final report = await widget.service.scan(
        storePath: _activeStorePath,
        bundlePath: _activeBundlePath,
        projectId: widget.projectId,
      );
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _scanReport = report;
        _activeSection = 0;
        _statusMessage =
            '扫描完成：${report.totalPages} 页 / ${report.totalChars} 字，'
            '发现 ${report.typographyTotalFindings} 处排版提示、'
            '${report.scannoSuspicions.length} 处疑似错字。';
      });
    } catch (e) {
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _errorMessage = '全书扫描失败：$e';
        _statusMessage = null;
      });
    } finally {
      if (mounted && generation == _requestGeneration) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _runPreview() async {
    final pattern = _patternController.text;
    if (_busy || !_hasValidSource || pattern.isEmpty) return;
    final generation = ++_requestGeneration;
    setState(() {
      _busy = true;
      _errorMessage = null;
      _statusMessage = '正在生成 Dry-Run 批量替换预演计划…';
    });
    try {
      final plan = await widget.service.previewReplace(
        storePath: _activeStorePath,
        bundlePath: _activeBundlePath,
        projectId: widget.projectId,
        pattern: pattern,
        replacement: _replacementController.text,
        isRegex: _isRegex,
        ignoreCase: _ignoreCase,
        scopes: _selectedScopes.toList(growable: false),
      );
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _previewPlan = plan;
        _excludedMatchIds.clear();
        _activeSection = 1;
        _statusMessage =
            '预演完成：命中 ${plan.matchCount} 处（涉及 ${plan.affectedPageCount} 页）。';
      });
    } catch (e) {
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _errorMessage = '预演替换失败：$e';
        _statusMessage = null;
      });
    } finally {
      if (mounted && generation == _requestGeneration) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _applySelectedMatches() async {
    final plan = _previewPlan;
    final bundlePath = _bundleController.text.trim();
    if (_busy || plan == null || bundlePath.isEmpty) return;
    final selectedIds = plan.matches
        .map((m) => m.matchId)
        .where((id) => !_excludedMatchIds.contains(id))
        .toList(growable: false);
    if (selectedIds.isEmpty) {
      setState(() => _errorMessage = '请至少保留一条待替换命中项。');
      return;
    }
    final generation = ++_requestGeneration;
    setState(() {
      _busy = true;
      _errorMessage = null;
      _statusMessage = '正在原子写入 ${selectedIds.length} 处替换并记录回滚批次…';
    });
    try {
      final result = await widget.service.applyReplace(
        bundlePath: bundlePath,
        pattern: plan.pattern,
        replacement: plan.replacement,
        isRegex: plan.isRegex,
        ignoreCase: !plan.caseSensitive,
        scopes: plan.scopes,
        includeIds: selectedIds,
        expectedDigest: plan.sourceDigest,
      );
      List<ProofreadHistoryItem>? updatedHistory;
      String? historyWarning;
      try {
        updatedHistory = await widget.service.listHistory(
          bundlePath: bundlePath,
        );
      } catch (e) {
        historyWarning = '替换已生效，但刷新回滚历史失败：$e';
      }
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _previewPlan = null;
        _excludedMatchIds.clear();
        if (updatedHistory != null) {
          _history = updatedHistory;
        }
        _activeSection = 2;
        _errorMessage = historyWarning;
        _statusMessage =
            '已应用 ${result.appliedCount} 处替换（跳过 ${result.skippedCount} 处），'
            '回滚批次 ID：${result.batchId}。';
      });
    } catch (e) {
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _errorMessage = '应用替换失败：$e';
        _statusMessage = null;
      });
    } finally {
      if (mounted && generation == _requestGeneration) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _normalizeHeadings({required bool apply}) async {
    final bundlePath = _bundleController.text.trim();
    if (_busy || bundlePath.isEmpty) return;
    final generation = ++_requestGeneration;
    setState(() {
      _busy = true;
      _errorMessage = null;
      _statusMessage = apply ? '正在规范中文章节标题并落盘…' : '正在预演中文章节标题规范化…';
    });
    try {
      final result = await widget.service.normalizeHeadings(
        bundlePath: bundlePath,
        apply: apply,
      );
      List<ProofreadHistoryItem>? refreshedHistory;
      String? historyWarning;
      if (apply) {
        try {
          refreshedHistory = await widget.service.listHistory(
            bundlePath: bundlePath,
          );
        } catch (e) {
          historyWarning = '标题规范化已生效，但刷新回滚历史失败：$e';
        }
      }
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _previewPlan = apply ? null : result.plan;
        _excludedMatchIds.clear();
        if (refreshedHistory != null) {
          _history = refreshedHistory;
        }
        _activeSection = apply ? 2 : 1;
        _errorMessage = historyWarning;
        _statusMessage = apply
            ? '已完成标题规范化（批次 ${result.batchId ?? '-'}）。'
            : '预演发现 ${result.plan.matchCount} 处章节标题可规范化。';
      });
    } catch (e) {
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _errorMessage = '章节标题规范化失败：$e';
        _statusMessage = null;
      });
    } finally {
      if (mounted && generation == _requestGeneration) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _loadHistory() async {
    final bundlePath = _bundleController.text.trim();
    if (_busy || bundlePath.isEmpty) return;
    final generation = ++_requestGeneration;
    setState(() {
      _busy = true;
      _errorMessage = null;
      _statusMessage = '正在读取 .sfbundle 原子回滚历史…';
    });
    try {
      final items = await widget.service.listHistory(bundlePath: bundlePath);
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _history = items;
        _activeSection = 2;
        _statusMessage = '已加载 ${items.length} 条替换批次记录。';
      });
    } catch (e) {
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _errorMessage = '读取回滚历史失败：$e';
        _statusMessage = null;
      });
    } finally {
      if (mounted && generation == _requestGeneration) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _rollbackBatch(String batchId) async {
    final bundlePath = _bundleController.text.trim();
    if (_busy || bundlePath.isEmpty) return;
    final generation = ++_requestGeneration;
    setState(() {
      _busy = true;
      _errorMessage = null;
      _statusMessage = '正在原子回滚批次 $batchId…';
    });
    try {
      final result = await widget.service.rollbackBatch(
        bundlePath: bundlePath,
        batchId: batchId,
      );
      List<ProofreadHistoryItem>? updatedHistory;
      String? historyWarning;
      try {
        updatedHistory = await widget.service.listHistory(
          bundlePath: bundlePath,
        );
      } catch (e) {
        historyWarning = '回滚已生效，但刷新回滚历史失败：$e';
      }
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        if (updatedHistory != null) {
          _history = updatedHistory;
        }
        _errorMessage = historyWarning;
        _statusMessage =
            '已回滚批次 ${result.batchId}（恢复 ${result.revertedLines} 行）。';
      });
    } catch (e) {
      if (!mounted || generation != _requestGeneration) return;
      setState(() {
        _errorMessage = '回滚批次失败：$e';
        _statusMessage = null;
      });
    } finally {
      if (mounted && generation == _requestGeneration) {
        setState(() => _busy = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final hasBundle = _bundleController.text.trim().isNotEmpty;
    return Material(
      color: ScribePalette.paper,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(ScribeRadii.panel),
        side: const BorderSide(color: ScribePalette.border),
      ),
      child: Padding(
        padding: const EdgeInsets.all(ScribeSpacing.x5),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              children: <Widget>[
                const Icon(Icons.find_replace, color: ScribePalette.forest),
                const SizedBox(width: ScribeSpacing.x2),
                const Expanded(
                  child: Text(
                    'Sigil 级全书校对与批量替换工作台',
                    style: TextStyle(
                      fontSize: ScribeType.headline,
                      fontWeight: FontWeight.w600,
                      color: ScribePalette.ink,
                    ),
                  ),
                ),
                FilledButton.icon(
                  key: const Key('proofread_scan_button'),
                  onPressed: _busy || !_hasValidSource ? null : _runScan,
                  icon: const Icon(Icons.analytics_outlined),
                  label: const Text('全书扫描'),
                ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x3),
            Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x2,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: <Widget>[
                ChoiceChip(
                  label: const Text('SQLite 项目库（只读扫描/预演）'),
                  selected: !_useBundleSource,
                  selectedColor: ScribePalette.mist,
                  onSelected: (widget.storePath?.trim().isNotEmpty ?? false)
                      ? (_) => setState(() {
                          if (_useBundleSource) {
                            _useBundleSource = false;
                            _invalidateForSourceChange(clearScan: true);
                          }
                        })
                      : null,
                ),
                ChoiceChip(
                  label: const Text('.sfbundle 归档（支持原子写入与回滚）'),
                  selected: _useBundleSource,
                  selectedColor: ScribePalette.mist,
                  onSelected: (_) => setState(() {
                    if (!_useBundleSource) {
                      _useBundleSource = true;
                      _invalidateForSourceChange(clearScan: true);
                    }
                  }),
                ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x3),
            TextField(
              key: const Key('proofread_bundle_path_field'),
              controller: _bundleController,
              onChanged: (_) => setState(() {
                _invalidateForSourceChange(clearScan: _useBundleSource);
              }),
              decoration: const InputDecoration(
                labelText: '.sfbundle 归档路径（用于写入替换、规范标题与回滚）',
                hintText: '/path/to/book.sfbundle',
                border: OutlineInputBorder(),
                isDense: true,
              ),
            ),
            const SizedBox(height: ScribeSpacing.x3),
            Row(
              children: <Widget>[
                Expanded(
                  child: TextField(
                    key: const Key('proofread_pattern_field'),
                    controller: _patternController,
                    onChanged: (_) => setState(() {}),
                    decoration: const InputDecoration(
                      labelText: '查找内容 / 正则表达式',
                      hintText: '例如：普鲁费思 或 第\\s+([一二三四五六七八九十]+)\\s+章',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                ),
                const SizedBox(width: ScribeSpacing.x2),
                Expanded(
                  child: TextField(
                    key: const Key('proofread_replacement_field'),
                    controller: _replacementController,
                    decoration: const InputDecoration(
                      labelText: '替换为',
                      hintText: '例如：普鲁费恩',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x2),
            Wrap(
              spacing: ScribeSpacing.x2,
              runSpacing: ScribeSpacing.x2,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: <Widget>[
                FilterChip(
                  label: const Text('正则表达式'),
                  selected: _isRegex,
                  selectedColor: ScribePalette.mist,
                  onSelected: (v) => setState(() => _isRegex = v),
                ),
                FilterChip(
                  label: const Text('忽略大小写'),
                  selected: _ignoreCase,
                  selectedColor: ScribePalette.mist,
                  onSelected: (v) => setState(() => _ignoreCase = v),
                ),
                ..._allScopes.map((scope) {
                  return FilterChip(
                    label: Text('范围:$scope'),
                    selected: _selectedScopes.contains(scope),
                    selectedColor: ScribePalette.infoSurface,
                    onSelected: (selected) {
                      setState(() {
                        if (selected) {
                          _selectedScopes.add(scope);
                        } else {
                          _selectedScopes.remove(scope);
                        }
                      });
                    },
                  );
                }),
                OutlinedButton.icon(
                  key: const Key('proofread_preview_button'),
                  onPressed:
                      _busy ||
                          !_hasValidSource ||
                          _patternController.text.isEmpty
                      ? null
                      : _runPreview,
                  icon: const Icon(Icons.preview_outlined),
                  label: const Text('预演替换 (Dry-Run)'),
                ),
                OutlinedButton.icon(
                  key: const Key('proofread_normalize_headings_button'),
                  onPressed: _busy || !hasBundle
                      ? null
                      : () => _normalizeHeadings(apply: true),
                  icon: const Icon(Icons.title_outlined),
                  label: const Text('规范中文章节标题'),
                ),
                OutlinedButton.icon(
                  key: const Key('proofread_history_button'),
                  onPressed: _busy || !hasBundle ? null : _loadHistory,
                  icon: const Icon(Icons.history),
                  label: const Text('回滚历史'),
                ),
              ],
            ),
            if (_statusMessage != null) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x3),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(ScribeSpacing.x3),
                decoration: BoxDecoration(
                  color: ScribePalette.infoSurface,
                  borderRadius: BorderRadius.circular(ScribeRadii.control),
                  border: Border.all(color: ScribePalette.border),
                ),
                child: Text(
                  _statusMessage!,
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
            ],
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
            const SizedBox(height: ScribeSpacing.x4),
            Wrap(
              spacing: ScribeSpacing.x2,
              children: <Widget>[
                ChoiceChip(
                  label: Text(
                    '扫描报告 (${_scanReport?.typographyTotalFindings ?? 0})',
                  ),
                  selected: _activeSection == 0,
                  selectedColor: ScribePalette.mist,
                  onSelected: (_) => setState(() => _activeSection = 0),
                ),
                ChoiceChip(
                  label: Text('预演命中 (${_previewPlan?.matchCount ?? 0})'),
                  selected: _activeSection == 1,
                  selectedColor: ScribePalette.mist,
                  onSelected: (_) => setState(() => _activeSection = 1),
                ),
                ChoiceChip(
                  label: Text('回滚历史 (${_history.length})'),
                  selected: _activeSection == 2,
                  selectedColor: ScribePalette.mist,
                  onSelected: (_) => setState(() => _activeSection = 2),
                ),
              ],
            ),
            const SizedBox(height: ScribeSpacing.x3),
            if (_activeSection == 0) _buildScanSection(),
            if (_activeSection == 1) _buildPreviewSection(hasBundle: hasBundle),
            if (_activeSection == 2) _buildHistorySection(),
          ],
        ),
      ),
    );
  }

  Widget _buildScanSection() {
    final report = _scanReport;
    if (report == null) {
      return const Text(
        '点击「全书扫描」运行 CJK 排版规范检查、OCR 形近错字检测与低频孤字统计。',
        style: TextStyle(
          fontSize: ScribeType.caption,
          color: ScribePalette.mutedInk,
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Wrap(
          spacing: ScribeSpacing.x2,
          runSpacing: ScribeSpacing.x2,
          children: <Widget>[
            _MetricBadge(label: '页数', value: '${report.totalPages}'),
            _MetricBadge(label: '总字数', value: '${report.totalChars}'),
            _MetricBadge(label: '唯一字符', value: '${report.uniqueChars}'),
            _MetricBadge(
              label: 'CJK 排版提示',
              value: '${report.typographyTotalFindings}',
            ),
            _MetricBadge(
              label: '疑似错字',
              value: '${report.scannoSuspicions.length}',
            ),
            _MetricBadge(
              label: '低频孤字',
              value: '${report.rareCharacters.length}',
            ),
          ],
        ),
        if (report.typographyFindings.isNotEmpty) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          const Text(
            'CJK 排版提示',
            style: TextStyle(
              fontSize: ScribeType.label,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x15),
          ...report.typographyFindings.take(25).map((item) {
            return Container(
              margin: const EdgeInsets.only(bottom: ScribeSpacing.x15),
              padding: const EdgeInsets.all(ScribeSpacing.x25),
              decoration: BoxDecoration(
                color: ScribePalette.surfaceMuted,
                borderRadius: BorderRadius.circular(ScribeRadii.control),
                border: Border.all(color: ScribePalette.border),
              ),
              child: Row(
                children: <Widget>[
                  Text(
                    'p.${item.pageNumber} [${item.ruleId}]',
                    style: const TextStyle(
                      fontSize: ScribeType.micro,
                      fontWeight: FontWeight.w600,
                      color: ScribePalette.forest,
                    ),
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Expanded(
                    child: Text(
                      '${item.message} ${item.snippet}',
                      style: const TextStyle(
                        fontSize: ScribeType.caption,
                        color: ScribePalette.ink,
                      ),
                    ),
                  ),
                ],
              ),
            );
          }),
        ],
        if (report.scannoSuspicions.isNotEmpty) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x3),
          const Text(
            '疑似 OCR 形近错字 (Scanno)',
            style: TextStyle(
              fontSize: ScribeType.label,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x15),
          ...report.scannoSuspicions.take(25).map((item) {
            return Container(
              margin: const EdgeInsets.only(bottom: ScribeSpacing.x15),
              padding: const EdgeInsets.all(ScribeSpacing.x25),
              decoration: BoxDecoration(
                color: ScribePalette.amberSurface,
                borderRadius: BorderRadius.circular(ScribeRadii.control),
                border: Border.all(color: ScribePalette.border),
              ),
              child: Text(
                'p.${item.pageNumber} (${item.kind}): ${item.context} — ${item.reason}',
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.ink,
                ),
              ),
            );
          }),
        ],
      ],
    );
  }

  Widget _buildPreviewSection({required bool hasBundle}) {
    final plan = _previewPlan;
    if (plan == null) {
      return const Text(
        '输入查找/替换内容后点击「预演替换 (Dry-Run)」，可逐条审阅上下文并勾选需应用的条目。',
        style: TextStyle(
          fontSize: ScribeType.caption,
          color: ScribePalette.mutedInk,
        ),
      );
    }
    final selectedCount = plan.matches.length - _excludedMatchIds.length;
    const maxVisibleMatches = 50;
    final hiddenMatches = plan.matches.length - maxVisibleMatches;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Wrap(
          spacing: ScribeSpacing.x2,
          runSpacing: ScribeSpacing.x2,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: <Widget>[
            Text(
              '命中 ${plan.matchCount} 处（已选 $selectedCount 处，涉及 ${plan.affectedPageCount} 页）',
              style: const TextStyle(
                fontSize: ScribeType.label,
                fontWeight: FontWeight.w600,
                color: ScribePalette.ink,
              ),
            ),
            TextButton(
              key: const Key('proofread_select_all_button'),
              onPressed: _busy || _excludedMatchIds.isEmpty
                  ? null
                  : () => setState(() => _excludedMatchIds.clear()),
              child: const Text('全选'),
            ),
            TextButton(
              key: const Key('proofread_clear_all_button'),
              onPressed: _busy || selectedCount <= 0
                  ? null
                  : () => setState(() {
                      _excludedMatchIds
                        ..clear()
                        ..addAll(plan.matches.map((m) => m.matchId));
                    }),
              child: const Text('取消全选'),
            ),
            FilledButton.icon(
              key: const Key('proofread_apply_button'),
              onPressed: _busy || !hasBundle || selectedCount <= 0
                  ? null
                  : _applySelectedMatches,
              icon: const Icon(Icons.check_circle_outline),
              label: Text('应用选中项 ($selectedCount)'),
            ),
          ],
        ),
        if (!hasBundle) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x15),
          const Text(
            '提示：请先填写 .sfbundle 归档路径，才能执行原子写入与回滚。',
            style: TextStyle(
              fontSize: ScribeType.caption,
              color: ScribePalette.mutedInk,
            ),
          ),
        ],
        if (hiddenMatches > 0) ...<Widget>[
          const SizedBox(height: ScribeSpacing.x15),
          Text(
            '当前仅展示前 $maxVisibleMatches 条命中项（其余 $hiddenMatches 条已折叠，仍受全选/取消全选控制）。',
            style: const TextStyle(
              fontSize: ScribeType.caption,
              color: ScribePalette.mutedInk,
            ),
          ),
        ],
        const SizedBox(height: ScribeSpacing.x2),
        ...plan.matches.take(maxVisibleMatches).map((match) {
          final checked = !_excludedMatchIds.contains(match.matchId);
          return CheckboxListTile(
            key: Key('proofread_match_${match.matchId}'),
            dense: true,
            controlAffinity: ListTileControlAffinity.leading,
            value: checked,
            onChanged: (value) {
              setState(() {
                if (value == true) {
                  _excludedMatchIds.remove(match.matchId);
                } else {
                  _excludedMatchIds.add(match.matchId);
                }
              });
            },
            title: Text(
              'p.${match.pageNumber} (${match.role}): '
              '${match.contextBefore}[${match.matchedText} → ${match.replacementText}]${match.contextAfter}',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.ink,
              ),
            ),
          );
        }),
      ],
    );
  }

  Widget _buildHistorySection() {
    if (_history.isEmpty) {
      return const Text(
        '暂无替换批次记录。填写 .sfbundle 路径并点击「回滚历史」加载，或在应用替换后自动显示。',
        style: TextStyle(
          fontSize: ScribeType.caption,
          color: ScribePalette.mutedInk,
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: _history
          .map((item) {
            return Container(
              margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
              padding: const EdgeInsets.all(ScribeSpacing.x3),
              decoration: BoxDecoration(
                color: item.reverted
                    ? ScribePalette.surfaceMuted
                    : ScribePalette.successSurface,
                borderRadius: BorderRadius.circular(ScribeRadii.control),
                border: Border.all(color: ScribePalette.border),
              ),
              child: Row(
                children: <Widget>[
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          '批次 ${item.batchId} · ${item.reverted ? '已回滚' : '已生效'} · ${item.appliedCount} 处替换',
                          style: const TextStyle(
                            fontSize: ScribeType.label,
                            fontWeight: FontWeight.w600,
                            color: ScribePalette.ink,
                          ),
                        ),
                        const SizedBox(height: ScribeSpacing.x05),
                        Text(
                          '「${item.pattern}」 → 「${item.replacement}」 (${item.appliedAt})',
                          style: const TextStyle(
                            fontSize: ScribeType.caption,
                            color: ScribePalette.mutedInk,
                          ),
                        ),
                      ],
                    ),
                  ),
                  OutlinedButton.icon(
                    key: Key('proofread_rollback_${item.batchId}'),
                    onPressed: _busy || item.reverted
                        ? null
                        : () => _rollbackBatch(item.batchId),
                    icon: const Icon(Icons.undo),
                    label: Text(item.reverted ? '已回滚' : '回滚此批次'),
                  ),
                ],
              ),
            );
          })
          .toList(growable: false),
    );
  }
}

class _MetricBadge extends StatelessWidget {
  const _MetricBadge({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x25,
        vertical: ScribeSpacing.x15,
      ),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceMuted,
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Text(
        '$label：$value',
        style: const TextStyle(
          fontSize: ScribeType.caption,
          fontWeight: FontWeight.w600,
          color: ScribePalette.ink,
        ),
      ),
    );
  }
}

import 'dart:async';

import 'package:flutter/material.dart';

import '../../models/review_queue.dart';
import '../../models/review_triage.dart';
import '../../theme/scribe_theme.dart';
import '../../widgets/review_keyboard_shortcuts.dart';
import '../../widgets/workspace_components.dart';
import 'review_evidence_card.dart';
import 'review_triage_dialog.dart';

/// Keeps view-only triage state separate from the project coordinator. The
/// coordinator alone loads evidence and writes explicit human decisions.
class ReviewWorkspacePage extends StatefulWidget {
  const ReviewWorkspacePage({
    super.key,
    required this.storePath,
    required this.projectId,
    required this.queue,
    required this.selectedIndex,
    required this.busy,
    required this.loading,
    required this.includePageFurniture,
    required this.decisionFocusNode,
    required this.controllerFor,
    required this.onRecord,
    required this.onRefresh,
    required this.onSelect,
    required this.onIncludePageFurniture,
    this.onHistory,
    this.onSupersededDrafts,
    this.onOpenMcpSetup,
  });

  final String? storePath;
  final int? projectId;
  final List<ReviewQueueItem> queue;
  final int selectedIndex;
  final bool busy;
  final bool loading;
  final bool includePageFurniture;
  final FocusNode decisionFocusNode;
  final TextEditingController Function(ReviewQueueItem) controllerFor;
  final Future<void> Function(ReviewQueueItem, String) onRecord;
  final Future<void> Function() onRefresh;
  final ValueChanged<int> onSelect;
  final ValueChanged<bool> onIncludePageFurniture;
  final ValueChanged<ReviewQueueItem?>? onHistory;
  final VoidCallback? onSupersededDrafts;
  final VoidCallback? onOpenMcpSetup;

  @override
  State<ReviewWorkspacePage> createState() => _ReviewWorkspacePageState();
}

class _ReviewWorkspacePageState extends State<ReviewWorkspacePage> {
  final _jump = TextEditingController();
  final _jumpFocus = FocusNode(debugLabel: 'review-page-jump');
  final _evidenceScroll = ScrollController();
  final _marks = <ReviewItemKey>{};
  var _query = const ReviewTriageQuery();
  String? _jumpError;
  bool _watchingAgentProgress = false;
  Timer? _agentPollTimer;
  bool _refreshInFlight = false;
  int _refreshGeneration = 0;
  Set<ReviewItemKey> _watchLastKnownKeys = <ReviewItemKey>{};
  final Set<ReviewItemKey> _watchResolvedKeys = <ReviewItemKey>{};
  final Set<ReviewItemKey> _watchAddedKeys = <ReviewItemKey>{};
  String? _watchLastError;
  int _watchFailureCount = 0;

  @override
  void didUpdateWidget(covariant ReviewWorkspacePage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.storePath != widget.storePath ||
        oldWidget.projectId != widget.projectId) {
      _query = const ReviewTriageQuery();
      _marks.clear();
      _jump.clear();
      _jumpError = null;
      _stopAgentWatch();
      _scrollToEvidenceStart();
      return;
    }
    if (_watchingAgentProgress) {
      _reconcileWatchedQueue();
    }
  }

  void _reconcileWatchedQueue() {
    final currentKeys = widget.queue.map(reviewItemKey).toSet();
    final removed = _watchLastKnownKeys.difference(currentKeys);
    final added = currentKeys.difference(_watchLastKnownKeys);
    _watchResolvedKeys.addAll(removed);
    _watchResolvedKeys.removeAll(added);
    _watchAddedKeys.addAll(added);
    _watchLastKnownKeys = currentKeys;
  }

  void _stopAgentWatch() {
    _agentPollTimer?.cancel();
    _agentPollTimer = null;
    _refreshGeneration++;
    _watchingAgentProgress = false;
    _watchLastKnownKeys = <ReviewItemKey>{};
    _watchResolvedKeys.clear();
    _watchAddedKeys.clear();
    _watchLastError = null;
    _watchFailureCount = 0;
  }

  Future<void> _triggerRefresh({required bool fromAutoWatch}) async {
    if (!mounted ||
        _refreshInFlight ||
        widget.loading ||
        widget.busy ||
        widget.storePath == null ||
        widget.projectId == null) {
      return;
    }
    if (fromAutoWatch && !_watchingAgentProgress) return;
    final generation = _refreshGeneration;
    setState(() {
      _refreshInFlight = true;
    });
    try {
      await widget.onRefresh();
      if (!mounted || generation != _refreshGeneration) return;
      setState(() {
        _watchLastError = null;
        _watchFailureCount = 0;
      });
    } on Object catch (error) {
      if (!mounted || generation != _refreshGeneration) return;
      setState(() {
        _watchLastError = '$error';
        _watchFailureCount++;
      });
    } finally {
      if (mounted) {
        setState(() {
          _refreshInFlight = false;
        });
      } else {
        _refreshInFlight = false;
      }
    }
  }

  void _toggleAgentWatch(bool enabled) {
    if (!enabled) {
      setState(_stopAgentWatch);
      return;
    }
    _agentPollTimer?.cancel();
    _refreshGeneration++;
    setState(() {
      _watchingAgentProgress = true;
      _watchLastKnownKeys = widget.queue.map(reviewItemKey).toSet();
      _watchResolvedKeys.clear();
      _watchAddedKeys.clear();
      _watchLastError = null;
      _watchFailureCount = 0;
    });
    _agentPollTimer = Timer.periodic(const Duration(seconds: 5), (_) {
      unawaited(_triggerRefresh(fromAutoWatch: true));
    });
  }

  @override
  void dispose() {
    _agentPollTimer?.cancel();
    _agentPollTimer = null;
    _refreshGeneration++;
    _jump.dispose();
    _jumpFocus.dispose();
    _evidenceScroll.dispose();
    super.dispose();
  }

  void _scrollToEvidenceStart() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && _evidenceScroll.hasClients) _evidenceScroll.jumpTo(0);
    });
  }

  void _select(int index, {bool focus = true}) {
    if (widget.loading ||
        widget.busy ||
        index < 0 ||
        index >= widget.queue.length) {
      return;
    }
    widget.onSelect(index);
    if (_jumpError != null) setState(() => _jumpError = null);
    _scrollToEvidenceStart();
    if (focus) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && widget.decisionFocusNode.canRequestFocus) {
          widget.decisionFocusNode.requestFocus();
        }
      });
    }
  }

  void _move(ReviewTriageResult result, int delta) {
    final index = result.move(widget.selectedIndex, delta);
    if (index != null && index != result.visibleIndex(widget.selectedIndex)) {
      _select(index);
    }
  }

  void _jumpToPage(ReviewTriageResult result, String raw) {
    final number = int.tryParse(raw.trim());
    final index = number == null ? null : result.firstOnPage(number);
    if (index == null) {
      final suffix = _query.filtersItems ? '；可清除筛选后再试。' : '。';
      setState(
        () => _jumpError = number == null || number < 1
            ? '请输入大于零的实体页码。'
            : '当前队列中找不到第 $number 页的待复核配对$suffix',
      );
      return;
    }
    _select(index);
  }

  Future<void> _editFilters(ReviewTriageResult result) async {
    final store = widget.storePath;
    final query = await showReviewTriageDialog(
      context,
      initial: _query,
      reasonCounts: result.reasonCounts,
      markedCount: result.markedCount,
    );
    if (!mounted || query == null || store != widget.storePath) return;
    setState(() {
      _query = query;
      _jumpError = null;
    });
    _scrollToEvidenceStart();
  }

  Future<void> _browse(ReviewTriageResult result) async {
    final store = widget.storePath;
    // The modal owns its snapshot. A background refresh can replace or remove
    // entries while it is open, so reconcile by identity on return.
    final entries = <ReviewQueueItem>[
      for (final index in result.indexes) widget.queue[index],
    ];
    final key = await showReviewQueueBrowser(
      context,
      entries: entries,
      marked: Set<ReviewItemKey>.of(_marks),
    );
    if (!mounted || key == null || store != widget.storePath) return;
    final index = widget.queue.indexWhere((item) => reviewItemKey(item) == key);
    if (index < 0) {
      setState(() => _jumpError = '这条记录已不在当前复核队列中，请重新选择。');
      return;
    }
    _select(index);
  }

  void _clearFilters() {
    setState(() {
      _query = const ReviewTriageQuery();
      _jumpError = null;
    });
    _scrollToEvidenceStart();
  }

  void _toggleMark(ReviewQueueItem item) {
    setState(() {
      final key = reviewItemKey(item);
      if (!_marks.remove(key)) _marks.add(key);
    });
  }

  Widget _heading(ReviewTriageResult result) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: <Widget>[
      const ScribePageHeader(
        icon: Icons.fact_check_outlined,
        title: '复核队列',
        subtitle: '比较原始候选和图像。只有明确记录后，人工决策才会写入证据链。',
      ),
      const SizedBox(height: ScribeSpacing.x1),
      Text(
        '快捷键：Alt+←/→ 上一项/下一项；Ctrl+J 聚焦决策输入；Ctrl+G 聚焦跳页；Alt+1/2/3 填入候选；Ctrl+Enter 明确记录。',
        style: Theme.of(context).textTheme.bodySmall,
      ),
      const SizedBox(height: ScribeSpacing.x35),
      Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 8,
        runSpacing: 6,
        children: <Widget>[
          OutlinedButton.icon(
            key: const ValueKey('review-manual-refresh'),
            icon: Icon(
              widget.loading || _refreshInFlight
                  ? Icons.hourglass_empty
                  : Icons.refresh,
            ),
            label: Text(widget.loading || _refreshInFlight ? '刷新中…' : '刷新队列'),
            onPressed:
                widget.loading ||
                    widget.busy ||
                    _refreshInFlight ||
                    widget.storePath == null ||
                    widget.projectId == null
                ? null
                : () => unawaited(_triggerRefresh(fromAutoWatch: false)),
          ),
          FilterChip(
            key: const ValueKey('review-include-page-furniture'),
            label: const Text('显示页眉 / 页脚 / 页码'),
            selected: widget.includePageFurniture,
            onSelected: widget.loading || widget.busy
                ? null
                : widget.onIncludePageFurniture,
          ),
          OutlinedButton.icon(
            key: const ValueKey('review-triage-filters'),
            onPressed: widget.storePath == null || widget.loading
                ? null
                : () => _editFilters(result),
            icon: const Icon(Icons.filter_alt_outlined),
            label: const Text('筛选与排序'),
          ),
          if (widget.onHistory != null)
            OutlinedButton.icon(
              key: const ValueKey('open-review-history'),
              onPressed: widget.projectId == null || widget.busy
                  ? null
                  : () => widget.onHistory!(null),
              icon: const Icon(Icons.history),
              label: const Text('决策历史'),
            ),
          if (widget.onSupersededDrafts != null)
            OutlinedButton.icon(
              onPressed: widget.busy ? null : widget.onSupersededDrafts,
              icon: const Icon(Icons.edit_note),
              label: const Text('旧版本草稿'),
            ),
          if (widget.onOpenMcpSetup != null)
            FilledButton.tonalIcon(
              key: const ValueKey('review-open-mcp-setup'),
              onPressed: widget.busy ? null : widget.onOpenMcpSetup,
              icon: const Icon(Icons.smart_toy_outlined, size: 18),
              label: const Text('交给 AI Agent (MCP) 校对'),
            ),
          FilterChip(
            key: const ValueKey('review-watch-agent-progress'),
            avatar: Icon(
              _watchingAgentProgress ? Icons.sync : Icons.sensors_outlined,
              size: 16,
            ),
            label: Text(
              _watchingAgentProgress ? '监听 Agent 进度中（5秒刷新）' : '监听 Agent 进度',
            ),
            selected: _watchingAgentProgress,
            onSelected: widget.storePath == null || widget.projectId == null
                ? null
                : _toggleAgentWatch,
          ),
          if (!_query.isDefault)
            TextButton(onPressed: _clearFilters, child: const Text('清除筛选')),
        ],
      ),
      if (_watchingAgentProgress) ...<Widget>[
        const SizedBox(height: ScribeSpacing.x2),
        Builder(
          builder: (context) {
            final resolvedCount = _watchResolvedKeys.length;
            final addedCount = _watchAddedKeys.length;
            final addedSuffix = addedCount > 0 ? '，新增 $addedCount 条' : '';
            final hasError = _watchLastError != null;
            final done = !hasError && widget.queue.isEmpty;
            final Color bg = hasError
                ? ScribePalette.amberSurface
                : (done
                      ? ScribePalette.successSurface
                      : ScribePalette.infoSurface);
            final Color fg = hasError
                ? ScribePalette.amber
                : (done ? ScribePalette.success : ScribePalette.info);
            final IconData icon = hasError
                ? Icons.warning_amber_rounded
                : (done
                      ? Icons.check_circle_outline
                      : Icons.smart_toy_outlined);
            final String message = hasError
                ? '监听刷新失败（第 $_watchFailureCount 次）：$_watchLastError · 将在 5 秒后自动重试（已处理 $resolvedCount 条$addedSuffix，剩余 ${widget.queue.length} 条）。'
                : (done
                      ? '队列已清空（本次监听期间已处理 $resolvedCount 条$addedSuffix），可直接前往导出页面检验成品。'
                      : '正在每 5 秒监听外部 AI Agent 校对进度 · 本次已处理 $resolvedCount 条$addedSuffix，剩余 ${widget.queue.length} 条。');
            return Container(
              key: const ValueKey('review-agent-watch-banner'),
              width: double.infinity,
              padding: const EdgeInsets.symmetric(
                horizontal: ScribeSpacing.x3,
                vertical: ScribeSpacing.x2,
              ),
              decoration: BoxDecoration(
                color: bg,
                borderRadius: BorderRadius.circular(ScribeRadii.control),
                border: Border.all(color: fg.withValues(alpha: 0.35)),
              ),
              child: Row(
                children: <Widget>[
                  Icon(icon, size: 18, color: fg),
                  const SizedBox(width: ScribeSpacing.x2),
                  Expanded(
                    child: Text(
                      message,
                      style: TextStyle(fontSize: ScribeType.caption, color: fg),
                    ),
                  ),
                  if (hasError)
                    TextButton(
                      key: const ValueKey('review-agent-watch-retry'),
                      onPressed:
                          _refreshInFlight || widget.loading || widget.busy
                          ? null
                          : () => unawaited(
                              _triggerRefresh(fromAutoWatch: false),
                            ),
                      child: const Text('立即重试'),
                    ),
                ],
              ),
            );
          },
        ),
      ] else if (_watchLastError != null) ...<Widget>[
        const SizedBox(height: ScribeSpacing.x2),
        Container(
          key: const ValueKey('review-agent-watch-error'),
          width: double.infinity,
          padding: const EdgeInsets.symmetric(
            horizontal: ScribeSpacing.x3,
            vertical: ScribeSpacing.x2,
          ),
          decoration: BoxDecoration(
            color: ScribePalette.amberSurface,
            borderRadius: BorderRadius.circular(ScribeRadii.control),
            border: Border.all(
              color: ScribePalette.amber.withValues(alpha: 0.35),
            ),
          ),
          child: Text(
            '刷新队列失败：$_watchLastError',
            style: const TextStyle(
              fontSize: ScribeType.caption,
              color: ScribePalette.amber,
            ),
          ),
        ),
      ],
      const SizedBox(height: ScribeSpacing.x2),
      Text(
        _query.filtersItems
            ? '显示 ${result.indexes.length} / ${widget.queue.length} 项 · ${result.matchingPages} 页。未显示的项目仍需复核。'
            : '${widget.queue.length} 项当前队列 · ${result.matchingPages} 页',
        key: const ValueKey('review-triage-count'),
        style: Theme.of(context).textTheme.bodySmall,
      ),
    ],
  );

  Widget _navigation(ReviewTriageResult result, int index) {
    final position = result.indexes.indexOf(index);
    final item = widget.queue[index];
    final marked = _marks.contains(reviewItemKey(item));
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Wrap(
          crossAxisAlignment: WrapCrossAlignment.center,
          spacing: 6,
          runSpacing: 6,
          children: <Widget>[
            Row(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                IconButton(
                  tooltip: '上一项',
                  onPressed: !widget.busy && position > 0
                      ? () => _move(result, -1)
                      : null,
                  icon: const Icon(Icons.chevron_left),
                ),
                Text('${position + 1} / ${result.indexes.length}'),
                IconButton(
                  tooltip: '下一项',
                  onPressed:
                      !widget.busy && position + 1 < result.indexes.length
                      ? () => _move(result, 1)
                      : null,
                  icon: const Icon(Icons.chevron_right),
                ),
              ],
            ),
            SizedBox(
              width: 115,
              child: TextField(
                key: const ValueKey('review-page-jump'),
                controller: _jump,
                focusNode: _jumpFocus,
                keyboardType: TextInputType.number,
                textInputAction: TextInputAction.go,
                onSubmitted: (raw) => _jumpToPage(result, raw),
                decoration: const InputDecoration(
                  labelText: '跳转页码',
                  isDense: true,
                ),
              ),
            ),
            OutlinedButton(
              onPressed: () => _jumpToPage(result, _jump.text),
              child: const Text('跳转'),
            ),
            if (widget.onHistory != null)
              IconButton(
                tooltip: '查看此页组的决策历史',
                onPressed: widget.busy ? null : () => widget.onHistory!(item),
                icon: const Icon(Icons.history),
              ),
            IconButton(
              tooltip: '浏览当前队列',
              onPressed: widget.busy ? null : () => _browse(result),
              icon: const Icon(Icons.view_list_outlined),
            ),
            IconButton(
              tooltip: marked ? '取消本次会话标记' : '标记为稍后查看（不记录决策）',
              isSelected: marked,
              selectedIcon: const Icon(Icons.bookmark),
              onPressed: widget.busy ? null : () => _toggleMark(item),
              icon: const Icon(Icons.bookmark_border),
            ),
          ],
        ),
        if (_jumpError case final error?)
          Text(
            error,
            style: TextStyle(color: Theme.of(context).colorScheme.error),
          ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final result = _query.apply(widget.queue, _marks);
    final selected = result.visibleIndex(widget.selectedIndex);
    final item = selected == null ? null : widget.queue[selected];
    final status = widget.loading
        ? const LinearProgressIndicator()
        : widget.storePath == null
        ? const Text('请先导入书籍或打开一个项目。')
        : widget.queue.isEmpty
        ? const Text('暂无待处理配对。')
        : item == null
        ? const Text('没有符合条件的配对。请调整筛选；其他项目仍待复核。')
        : null;
    final navigation = selected == null || status != null
        ? null
        : _navigation(result, selected);
    final evidence = item == null || status != null
        ? null
        : ReviewEvidenceCard(
            key: ValueKey(reviewItemKey(item)),
            item: item,
            busy: widget.busy,
            projectId: widget.projectId,
            controller: widget.controllerFor(item),
            decisionFocusNode: widget.decisionFocusNode,
            onRecord: widget.onRecord,
          );
    final header = <Widget>[
      _heading(result),
      const SizedBox(height: ScribeSpacing.x3),
      if (status != null) status,
      if (navigation != null) navigation,
    ];
    return ReviewKeyboardShortcuts(
      onPreviousPage: () => _move(result, -1),
      onNextPage: () => _move(result, 1),
      onNextDifference: () => _move(result, 1),
      onFocusDecisionInput: widget.decisionFocusNode.requestFocus,
      onFocusPageJump: _jumpFocus.requestFocus,
      child: LayoutBuilder(
        builder: (context, constraints) {
          if (constraints.maxHeight < 550 ||
              constraints.maxWidth < 530 ||
              MediaQuery.textScalerOf(context).scale(14) > 18) {
            return SingleChildScrollView(
              key: const PageStorageKey('compact-review-scroll'),
              controller: _evidenceScroll,
              padding: const EdgeInsets.all(ScribeSpacing.x3),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: <Widget>[...header, if (evidence != null) evidence],
              ),
            );
          }
          return Padding(
            padding: const EdgeInsets.all(ScribeSpacing.x5),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                ...header,
                if (evidence != null) ...<Widget>[
                  const SizedBox(height: ScribeSpacing.x2),
                  Expanded(
                    child: SingleChildScrollView(
                      key: const PageStorageKey('review-evidence-scroll'),
                      controller: _evidenceScroll,
                      child: evidence,
                    ),
                  ),
                ],
              ],
            ),
          );
        },
      ),
    );
  }
}

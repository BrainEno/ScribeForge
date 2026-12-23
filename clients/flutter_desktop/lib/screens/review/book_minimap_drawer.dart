import 'package:flutter/material.dart';

import '../../models/batch_review_session.dart';
import '../../services/batch_review_controller.dart';
import '../../theme/scribe_theme.dart';

/// Visual page-by-page heatmap minimap for navigating 300–600 page scanned books.
///
/// Color-codes every physical page (Done / High Risk / In Progress / Pending),
/// highlights bookmarked pages, and lets reviewers jump directly to any page.
class BookMinimapDialog extends StatefulWidget {
  const BookMinimapDialog({
    super.key,
    required this.controller,
    required this.onJumpToPage,
    this.currentPageNumber,
  });

  final BatchReviewController controller;
  final ValueChanged<int> onJumpToPage;
  final int? currentPageNumber;

  @override
  State<BookMinimapDialog> createState() => _BookMinimapDialogState();
}

class _BookMinimapDialogState extends State<BookMinimapDialog> {
  PageHeatmapStatus? _statusFilter;
  bool _onlyBookmarked = false;

  @override
  Widget build(BuildContext context) {
    final telemetry = widget.controller.computeTelemetry();
    final filteredPages = telemetry.pages
        .where((PageHeatmapCell cell) {
          if (_onlyBookmarked && cell.bookmarkedItems == 0) return false;
          if (_statusFilter != null && cell.status != _statusFilter)
            return false;
          return true;
        })
        .toList(growable: false);

    return Dialog(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 780, maxHeight: 640),
        child: Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x5),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              Row(
                children: <Widget>[
                  const Icon(
                    Icons.grid_view_rounded,
                    color: ScribePalette.forest,
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          '全书页码热力图（共 ${telemetry.totalPages} 页）',
                          style: Theme.of(context).textTheme.titleMedium,
                        ),
                        Text(
                          '已完成 ${telemetry.resolvedItems}/${telemetry.totalItems} 项 · 高风险剩余 ${telemetry.highRiskRemaining} 项 · 书签 ${telemetry.bookmarkedCount} 项',
                          style: Theme.of(context).textTheme.bodySmall,
                        ),
                      ],
                    ),
                  ),
                  IconButton(
                    tooltip: '关闭',
                    onPressed: () => Navigator.of(context).pop(),
                    icon: const Icon(Icons.close),
                  ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x3),
              Wrap(
                spacing: ScribeSpacing.x2,
                runSpacing: ScribeSpacing.x15,
                children: <Widget>[
                  ChoiceChip(
                    label: const Text('全部页码'),
                    selected: _statusFilter == null && !_onlyBookmarked,
                    onSelected: (_) => setState(() {
                      _statusFilter = null;
                      _onlyBookmarked = false;
                    }),
                  ),
                  ChoiceChip(
                    label: const Text('高风险页'),
                    selected: _statusFilter == PageHeatmapStatus.highRisk,
                    onSelected: (_) => setState(() {
                      _statusFilter = PageHeatmapStatus.highRisk;
                    }),
                  ),
                  ChoiceChip(
                    label: const Text('待复核页'),
                    selected: _statusFilter == PageHeatmapStatus.pending,
                    onSelected: (_) => setState(() {
                      _statusFilter = PageHeatmapStatus.pending;
                    }),
                  ),
                  ChoiceChip(
                    label: const Text('进行中'),
                    selected: _statusFilter == PageHeatmapStatus.inProgress,
                    onSelected: (_) => setState(() {
                      _statusFilter = PageHeatmapStatus.inProgress;
                    }),
                  ),
                  ChoiceChip(
                    label: const Text('已完成'),
                    selected: _statusFilter == PageHeatmapStatus.done,
                    onSelected: (_) => setState(() {
                      _statusFilter = PageHeatmapStatus.done;
                    }),
                  ),
                  FilterChip(
                    label: const Text('仅看书签页'),
                    selected: _onlyBookmarked,
                    onSelected: (val) => setState(() => _onlyBookmarked = val),
                  ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x3),
              Expanded(
                child: filteredPages.isEmpty
                    ? const Center(child: Text('当前筛选条件下没有匹配页码。'))
                    : GridView.builder(
                        gridDelegate:
                            const SliverGridDelegateWithMaxCrossAxisExtent(
                              maxCrossAxisExtent: 64,
                              mainAxisSpacing: 6,
                              crossAxisSpacing: 6,
                              childAspectRatio: 1.25,
                            ),
                        itemCount: filteredPages.length,
                        itemBuilder: (_, int idx) {
                          final cell = filteredPages[idx];
                          final isCurrent =
                              widget.currentPageNumber == cell.pageNumber;
                          return _buildPageTile(context, cell, isCurrent);
                        },
                      ),
              ),
              const SizedBox(height: ScribeSpacing.x3),
              _buildLegend(),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildPageTile(
    BuildContext context,
    PageHeatmapCell cell,
    bool isCurrent,
  ) {
    final (Color bg, Color fg) = _colorsFor(cell.status);
    return Tooltip(
      message:
          '第 ${cell.pageNumber} 页：已复核 ${cell.resolvedItems}/${cell.totalItems}'
          '${cell.highRiskItems > 0 ? ' · 高风险 ${cell.highRiskItems}' : ''}'
          '${cell.bookmarkedItems > 0 ? ' · 书签 ${cell.bookmarkedItems}' : ''}',
      child: InkWell(
        borderRadius: BorderRadius.circular(ScribeRadii.chip),
        onTap: () {
          widget.onJumpToPage(cell.pageNumber);
          Navigator.of(context).pop(cell.pageNumber);
        },
        child: Container(
          decoration: BoxDecoration(
            color: bg,
            borderRadius: BorderRadius.circular(ScribeRadii.chip),
            border: Border.all(
              color: isCurrent ? ScribePalette.ink : ScribePalette.border,
              width: isCurrent ? 2 : 1,
            ),
          ),
          child: Stack(
            children: <Widget>[
              Center(
                child: Text(
                  '${cell.pageNumber}',
                  style: TextStyle(
                    fontSize: ScribeType.caption,
                    fontWeight: FontWeight.w700,
                    color: fg,
                  ),
                ),
              ),
              if (cell.bookmarkedItems > 0)
                const Positioned(
                  right: 3,
                  top: 2,
                  child: Icon(
                    Icons.bookmark,
                    size: 10,
                    color: ScribePalette.forest,
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  (Color, Color) _colorsFor(PageHeatmapStatus status) {
    switch (status) {
      case PageHeatmapStatus.done:
        return (ScribePalette.successSurface, ScribePalette.success);
      case PageHeatmapStatus.highRisk:
        return (ScribePalette.amberSurface, ScribePalette.amber);
      case PageHeatmapStatus.inProgress:
        return (ScribePalette.infoSurface, ScribePalette.info);
      case PageHeatmapStatus.pending:
        return (ScribePalette.surfaceMuted, ScribePalette.mutedInk);
    }
  }

  Widget _buildLegend() {
    Widget dot(Color color, String label) => Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Container(
          width: 12,
          height: 12,
          decoration: BoxDecoration(
            color: color,
            borderRadius: BorderRadius.circular(ScribeRadii.chip),
            border: Border.all(color: ScribePalette.border),
          ),
        ),
        const SizedBox(width: 6),
        Text(
          label,
          style: const TextStyle(
            fontSize: ScribeType.caption,
            color: ScribePalette.mutedInk,
          ),
        ),
      ],
    );

    return Wrap(
      spacing: ScribeSpacing.x4,
      runSpacing: ScribeSpacing.x15,
      children: <Widget>[
        dot(ScribePalette.successSurface, '已完成 / 无需复核'),
        dot(ScribePalette.amberSurface, '含高风险差异'),
        dot(ScribePalette.infoSurface, '部分已复核'),
        dot(ScribePalette.surfaceMuted, '待复核'),
      ],
    );
  }
}

import 'package:flutter/material.dart';

import '../models/recent_projects.dart';
import '../theme/scribe_theme.dart';

/// Filter mode for the personal restoration bookshelf (#318).
enum BookshelfFilter { all, available, missing }

/// Tactile personal bookshelf & craft milestones widget inspired by Readest,
/// Foliate, and Koodo Reader.
///
/// Renders a deterministic clothbound book-cover grid with spine accents,
/// archive milestones, and availability filters while keeping all actions
/// local-first.
class PersonalBookshelfGrid extends StatefulWidget {
  const PersonalBookshelfGrid({
    super.key,
    required this.statuses,
    required this.currentStorePath,
    required this.busy,
    required this.onOpen,
    required this.onForget,
  });

  final List<RecentProjectStatus> statuses;
  final String? currentStorePath;
  final bool busy;
  final ValueChanged<RecentProject> onOpen;
  final ValueChanged<RecentProject> onForget;

  @override
  State<PersonalBookshelfGrid> createState() => _PersonalBookshelfGridState();
}

class _PersonalBookshelfGridState extends State<PersonalBookshelfGrid> {
  BookshelfFilter _filter = BookshelfFilter.all;

  Color _coverColorFor(String title) {
    var hash = 0;
    for (final unit in title.codeUnits) {
      hash = (hash * 31 + unit) & 0x7FFFFFFF;
    }
    const palette = ScribePalette.bookClothPalette;
    return palette[hash % palette.length];
  }

  List<RecentProjectStatus> get _filteredStatuses {
    switch (_filter) {
      case BookshelfFilter.all:
        return widget.statuses;
      case BookshelfFilter.available:
        return widget.statuses.where((s) => s.available).toList();
      case BookshelfFilter.missing:
        return widget.statuses.where((s) => !s.available).toList();
    }
  }

  @override
  Widget build(BuildContext context) {
    final total = widget.statuses.length;
    final availableCount = widget.statuses.where((s) => s.available).length;
    final linkedSources = widget.statuses
        .where((s) => s.project.sourcePath != null)
        .length;
    final visible = _filteredStatuses;

    return Column(
      key: const ValueKey('personal-bookshelf-grid'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Container(
          key: const ValueKey('bookshelf-milestones-banner'),
          padding: const EdgeInsets.symmetric(
            horizontal: ScribeSpacing.x3,
            vertical: ScribeSpacing.x2,
          ),
          decoration: BoxDecoration(
            color: ScribePalette.canvas,
            borderRadius: BorderRadius.circular(ScribeRadii.card),
            border: Border.all(color: ScribePalette.border),
          ),
          child: Wrap(
            spacing: ScribeSpacing.x4,
            runSpacing: ScribeSpacing.x2,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: <Widget>[
              _milestoneBadge(Icons.auto_stories_outlined, '个人藏书', '$total 册'),
              _milestoneBadge(
                Icons.verified_outlined,
                '在库可用',
                '$availableCount 册',
              ),
              _milestoneBadge(Icons.link_outlined, '已关联底本', '$linkedSources 册'),
              Wrap(
                spacing: ScribeSpacing.x15,
                children: <Widget>[
                  ChoiceChip(
                    key: const ValueKey('bookshelf-filter-all'),
                    label: Text('全部 ($total)'),
                    selected: _filter == BookshelfFilter.all,
                    onSelected: (_) =>
                        setState(() => _filter = BookshelfFilter.all),
                  ),
                  ChoiceChip(
                    key: const ValueKey('bookshelf-filter-available'),
                    label: Text('可用 ($availableCount)'),
                    selected: _filter == BookshelfFilter.available,
                    onSelected: (_) =>
                        setState(() => _filter = BookshelfFilter.available),
                  ),
                  if (total > availableCount)
                    ChoiceChip(
                      key: const ValueKey('bookshelf-filter-missing'),
                      label: Text('路径失效 (${total - availableCount})'),
                      selected: _filter == BookshelfFilter.missing,
                      onSelected: (_) =>
                          setState(() => _filter = BookshelfFilter.missing),
                    ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: ScribeSpacing.x3),
        if (visible.isEmpty)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: ScribeSpacing.x4),
            child: Text(
              '当前筛选条件下暂无藏书。',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          )
        else
          Wrap(
            spacing: ScribeSpacing.x3,
            runSpacing: ScribeSpacing.x3,
            children: <Widget>[
              for (final status in visible) _buildBookCard(context, status),
            ],
          ),
      ],
    );
  }

  Widget _milestoneBadge(IconData icon, String label, String value) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Icon(icon, size: 15, color: ScribePalette.forest),
        const SizedBox(width: ScribeSpacing.x1),
        Text(
          '$label：',
          style: const TextStyle(
            fontSize: ScribeType.caption,
            color: ScribePalette.mutedInk,
          ),
        ),
        Text(
          value,
          style: const TextStyle(
            fontSize: ScribeType.caption,
            fontWeight: FontWeight.w600,
          ),
        ),
      ],
    );
  }

  Widget _buildBookCard(BuildContext context, RecentProjectStatus status) {
    final project = status.project;
    final isCurrent =
        widget.currentStorePath != null &&
        RecentProject.samePath(project.storePath, widget.currentStorePath!);
    final coverColor = status.available
        ? _coverColorFor(project.title)
        : ScribePalette.mutedInk;
    final monogram = project.title.trim().isEmpty
        ? '书'
        : project.title.trim().substring(0, 1);

    return SizedBox(
      width: 184,
      child: Material(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        child: InkWell(
          key: ValueKey('bookshelf-card-${project.normalizedPath}'),
          borderRadius: BorderRadius.circular(ScribeRadii.card),
          onTap: widget.busy || !status.available
              ? null
              : () => widget.onOpen(project),
          child: Container(
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(ScribeRadii.card),
              border: Border.all(
                color: isCurrent ? ScribePalette.forest : ScribePalette.border,
                width: isCurrent ? 1.6 : 1.0,
              ),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                // Clothbound cover with subtle spine accent
                Container(
                  height: 92,
                  decoration: BoxDecoration(
                    color: coverColor,
                    borderRadius: const BorderRadius.vertical(
                      top: Radius.circular(ScribeRadii.card - 1),
                    ),
                  ),
                  child: Row(
                    children: <Widget>[
                      Container(
                        width: 10,
                        decoration: BoxDecoration(
                          color: ScribePalette.imageBackdrop.withValues(
                            alpha: 0.22,
                          ),
                          borderRadius: const BorderRadius.only(
                            topLeft: Radius.circular(ScribeRadii.card - 1),
                          ),
                        ),
                      ),
                      Expanded(
                        child: Padding(
                          padding: const EdgeInsets.all(ScribeSpacing.x2),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            mainAxisAlignment: MainAxisAlignment.spaceBetween,
                            children: <Widget>[
                              Row(
                                mainAxisAlignment:
                                    MainAxisAlignment.spaceBetween,
                                children: <Widget>[
                                  Container(
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: ScribeSpacing.x15,
                                      vertical: ScribeSpacing.x05,
                                    ),
                                    decoration: BoxDecoration(
                                      border: Border.all(
                                        color: ScribePalette.paper.withValues(
                                          alpha: 0.55,
                                        ),
                                      ),
                                      borderRadius: BorderRadius.circular(
                                        ScribeRadii.chip,
                                      ),
                                    ),
                                    child: Text(
                                      monogram,
                                      style: const TextStyle(
                                        color: ScribePalette.paper,
                                        fontSize: ScribeType.caption,
                                        fontWeight: FontWeight.w600,
                                      ),
                                    ),
                                  ),
                                  if (isCurrent)
                                    const Icon(
                                      Icons.bookmark,
                                      size: 16,
                                      color: ScribePalette.gildedAccent,
                                    ),
                                ],
                              ),
                              Text(
                                project.title,
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  color: ScribePalette.paper,
                                  fontSize: ScribeType.label,
                                  fontWeight: FontWeight.w600,
                                  height: 1.25,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.all(ScribeSpacing.x2),
                  child: Row(
                    children: <Widget>[
                      Expanded(
                        child: Text(
                          status.available ? '在库可用' : '路径已移动',
                          style: TextStyle(
                            fontSize: ScribeType.micro,
                            color: status.available
                                ? ScribePalette.forest
                                : ScribePalette.amber,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                      IconButton(
                        tooltip: '从最近项目移除（不删除磁盘上的项目）',
                        padding: EdgeInsets.zero,
                        constraints: const BoxConstraints(
                          minWidth: 26,
                          minHeight: 26,
                        ),
                        icon: const Icon(Icons.close, size: 15),
                        onPressed: widget.busy
                            ? null
                            : () => widget.onForget(project),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

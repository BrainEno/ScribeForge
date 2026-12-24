import 'package:flutter/material.dart';

import '../../models/layout_structure_inspector.dart';
import '../../theme/scribe_theme.dart';

/// Hierarchical Book TOC Tree + Cross-Page Footnote Linker Inspector.
class TocAndFootnoteInspector extends StatelessWidget {
  const TocAndFootnoteInspector({
    super.key,
    required this.tocNodes,
    required this.footnotes,
    this.onJumpToPage,
  });

  final List<TocNodeItem> tocNodes;
  final List<FootnoteLinkItem> footnotes;
  final ValueChanged<int>? onJumpToPage;

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.panel),
        border: Border.all(color: ScribePalette.border),
      ),
      padding: const EdgeInsets.all(ScribeSpacing.x5),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Text(
            '多级目录树与跨页脚注校验',
            style: TextStyle(
              fontSize: ScribeType.headline,
              fontWeight: FontWeight.w600,
              color: ScribePalette.ink,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x3),
          const Text(
            '章节目录结构',
            style: TextStyle(
              fontSize: ScribeType.label,
              fontWeight: FontWeight.w600,
              color: ScribePalette.mutedInk,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          ...tocNodes.map((node) {
            final hasAnomaly =
                node.anomalyNote != null && node.anomalyNote!.isNotEmpty;
            return InkWell(
              onTap: () => onJumpToPage?.call(node.pageNumber),
              borderRadius: BorderRadius.circular(ScribeRadii.chip),
              child: Padding(
                padding: const EdgeInsets.symmetric(
                  vertical: ScribeSpacing.x15,
                  horizontal: ScribeSpacing.x2,
                ),
                child: Row(
                  children: <Widget>[
                    SizedBox(width: (node.level - 1) * ScribeSpacing.x4),
                    Icon(
                      hasAnomaly
                          ? Icons.warning_amber_rounded
                          : Icons.bookmark_border,
                      size: ScribeType.subhead,
                      color: hasAnomaly
                          ? ScribePalette.amber
                          : ScribePalette.forest,
                    ),
                    const SizedBox(width: ScribeSpacing.x2),
                    Expanded(
                      child: Text(
                        node.title,
                        style: const TextStyle(
                          fontSize: ScribeType.body,
                          color: ScribePalette.ink,
                        ),
                      ),
                    ),
                    Text(
                      'p.${node.pageNumber}',
                      style: const TextStyle(
                        fontSize: ScribeType.caption,
                        color: ScribePalette.mutedInk,
                      ),
                    ),
                  ],
                ),
              ),
            );
          }),
          const SizedBox(height: ScribeSpacing.x4),
          const Text(
            '脚注双向链接状态',
            style: TextStyle(
              fontSize: ScribeType.label,
              fontWeight: FontWeight.w600,
              color: ScribePalette.mutedInk,
            ),
          ),
          const SizedBox(height: ScribeSpacing.x2),
          ...footnotes.map((fn) {
            return Container(
              margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
              padding: const EdgeInsets.all(ScribeSpacing.x25),
              decoration: BoxDecoration(
                color: fn.isLinked
                    ? ScribePalette.successSurface
                    : ScribePalette.amberSurface,
                borderRadius: BorderRadius.circular(ScribeRadii.control),
                border: Border.all(color: ScribePalette.border),
              ),
              child: Row(
                children: <Widget>[
                  Text(
                    fn.marker,
                    style: const TextStyle(
                      fontSize: ScribeType.label,
                      fontWeight: FontWeight.w700,
                      color: ScribePalette.ink,
                    ),
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Expanded(
                    child: Text(
                      fn.bodyExcerpt,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: ScribeType.caption,
                        color: ScribePalette.ink,
                      ),
                    ),
                  ),
                  if (fn.stitchedAcrossPages)
                    const Padding(
                      padding: EdgeInsets.only(left: ScribeSpacing.x2),
                      child: Text(
                        '跨页续接',
                        style: TextStyle(
                          fontSize: ScribeType.micro,
                          color: ScribePalette.info,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                ],
              ),
            );
          }),
        ],
      ),
    );
  }
}

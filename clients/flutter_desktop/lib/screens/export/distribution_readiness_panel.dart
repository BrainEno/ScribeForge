import 'package:flutter/material.dart';

import '../../theme/scribe_theme.dart';

class StoreDistributionItem {
  const StoreDistributionItem({
    required this.channelId,
    required this.displayName,
    required this.isReady,
    this.blockers = const <String>[],
    this.warnings = const <String>[],
  });

  final String channelId;
  final String displayName;
  final bool isReady;
  final List<String> blockers;
  final List<String> warnings;
}

/// Commercial 5-Store Distribution Readiness Matrix (Apple Books, Kindle KDP,
/// Kobo, Google Play Books, WeChat Read).
class DistributionReadinessPanel extends StatelessWidget {
  const DistributionReadinessPanel({
    super.key,
    required this.channels,
    this.isbnDisplay,
  });

  final List<StoreDistributionItem> channels;
  final String? isbnDisplay;

  @override
  Widget build(BuildContext context) {
    final readyCount = channels.where((c) => c.isReady).length;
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
          Row(
            children: <Widget>[
              const Icon(
                Icons.storefront_outlined,
                color: ScribePalette.forest,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              const Expanded(
                child: Text(
                  '多平台商业发行合规矩阵',
                  style: TextStyle(
                    fontSize: ScribeType.headline,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
              Text(
                '$readyCount / ${channels.length} 平台就绪',
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  fontWeight: FontWeight.w600,
                  color: ScribePalette.forest,
                ),
              ),
            ],
          ),
          if (isbnDisplay != null && isbnDisplay!.isNotEmpty) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x15),
            Text(
              'ISBN：$isbnDisplay',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.mutedInk,
              ),
            ),
          ],
          const SizedBox(height: ScribeSpacing.x4),
          ...channels.map((ch) {
            return Container(
              margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
              padding: const EdgeInsets.all(ScribeSpacing.x3),
              decoration: BoxDecoration(
                color: ch.isReady
                    ? ScribePalette.successSurface
                    : ScribePalette.amberSurface,
                borderRadius: BorderRadius.circular(ScribeRadii.card),
                border: Border.all(color: ScribePalette.border),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Row(
                    children: <Widget>[
                      Icon(
                        ch.isReady
                            ? Icons.check_circle_outline
                            : Icons.error_outline,
                        size: ScribeType.subhead,
                        color: ch.isReady
                            ? ScribePalette.success
                            : ScribePalette.amber,
                      ),
                      const SizedBox(width: ScribeSpacing.x2),
                      Expanded(
                        child: Text(
                          ch.displayName,
                          style: const TextStyle(
                            fontSize: ScribeType.body,
                            fontWeight: FontWeight.w600,
                            color: ScribePalette.ink,
                          ),
                        ),
                      ),
                      Text(
                        ch.isReady ? '可上架' : '需修复 ${ch.blockers.length} 项',
                        style: TextStyle(
                          fontSize: ScribeType.caption,
                          fontWeight: FontWeight.w600,
                          color: ch.isReady
                              ? ScribePalette.success
                              : ScribePalette.amber,
                        ),
                      ),
                    ],
                  ),
                  if (ch.blockers.isNotEmpty) ...<Widget>[
                    const SizedBox(height: ScribeSpacing.x15),
                    Text(
                      ch.blockers.join(' · '),
                      style: const TextStyle(
                        fontSize: ScribeType.caption,
                        color: ScribePalette.ink,
                      ),
                    ),
                  ],
                  if (ch.warnings.isNotEmpty) ...<Widget>[
                    const SizedBox(height: ScribeSpacing.x1),
                    Text(
                      ch.warnings.join(' · '),
                      style: const TextStyle(
                        fontSize: ScribeType.micro,
                        color: ScribePalette.mutedInk,
                      ),
                    ),
                  ],
                ],
              ),
            );
          }),
        ],
      ),
    );
  }
}

import 'package:flutter/material.dart';

import '../models/layout_structure_inspector.dart';
import '../theme/scribe_theme.dart';

/// Interactive visual overlay rendering XY-Cut reading-order badges and
/// quarantined noise bounding boxes over a scanned page preview.
class ReadingOrderOverlay extends StatelessWidget {
  const ReadingOrderOverlay({
    super.key,
    required this.blocks,
    required this.pageWidth,
    required this.pageHeight,
    this.showQuarantinedNoise = true,
    this.selectedBlockId,
    this.onSelectBlock,
  });

  final List<LayoutOverlayBlock> blocks;
  final double pageWidth;
  final double pageHeight;
  final bool showQuarantinedNoise;
  final String? selectedBlockId;
  final ValueChanged<LayoutOverlayBlock>? onSelectBlock;

  @override
  Widget build(BuildContext context) {
    final visible = showQuarantinedNoise
        ? blocks
        : blocks.where((b) => !b.isQuarantinedNoise).toList(growable: false);

    return AspectRatio(
      aspectRatio: pageHeight > 0 ? (pageWidth / pageHeight) : 0.72,
      child: LayoutBuilder(
        builder: (context, constraints) {
          final sx = pageWidth > 0 ? constraints.maxWidth / pageWidth : 1.0;
          final sy = pageHeight > 0 ? constraints.maxHeight / pageHeight : 1.0;

          return Container(
            decoration: BoxDecoration(
              color: ScribePalette.imageBackdrop,
              borderRadius: BorderRadius.circular(ScribeRadii.card),
              border: Border.all(color: ScribePalette.border),
            ),
            child: Stack(
              children: visible
                  .map((blk) {
                    final isSelected = blk.blockId == selectedBlockId;
                    final borderColor = blk.isQuarantinedNoise
                        ? ScribePalette.amber
                        : (isSelected
                              ? ScribePalette.forest
                              : ScribePalette.info);
                    final fillColor = blk.isQuarantinedNoise
                        ? ScribePalette.amberSurface
                        : (isSelected
                              ? ScribePalette.mist
                              : ScribePalette.infoSurface);

                    return Positioned(
                      left: (blk.x0 * sx).clamp(0.0, constraints.maxWidth),
                      top: (blk.y0 * sy).clamp(0.0, constraints.maxHeight),
                      width: ((blk.x1 - blk.x0) * sx).clamp(
                        ScribeSpacing.x4,
                        constraints.maxWidth,
                      ),
                      height: ((blk.y1 - blk.y0) * sy).clamp(
                        ScribeSpacing.x4,
                        constraints.maxHeight,
                      ),
                      child: GestureDetector(
                        onTap: () => onSelectBlock?.call(blk),
                        child: Container(
                          decoration: BoxDecoration(
                            color: fillColor.withValues(alpha: 0.45),
                            border: Border.all(
                              color: borderColor,
                              width: isSelected ? 2.0 : 1.0,
                            ),
                            borderRadius: BorderRadius.circular(
                              ScribeRadii.chip,
                            ),
                          ),
                          padding: const EdgeInsets.all(ScribeSpacing.x05),
                          child: Align(
                            alignment: Alignment.topLeft,
                            child: Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: ScribeSpacing.x1,
                                vertical: ScribeSpacing.x05,
                              ),
                              decoration: BoxDecoration(
                                color: borderColor,
                                borderRadius: BorderRadius.circular(
                                  ScribeRadii.chip,
                                ),
                              ),
                              child: Text(
                                blk.isQuarantinedNoise
                                    ? '噪'
                                    : '${blk.orderIndex + 1}',
                                style: const TextStyle(
                                  fontSize: ScribeType.micro,
                                  fontWeight: FontWeight.w600,
                                  color: ScribePalette.onImage,
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                    );
                  })
                  .toList(growable: false),
            ),
          );
        },
      ),
    );
  }
}

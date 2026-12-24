import 'package:flutter/material.dart';

import '../../models/layout_structure_inspector.dart';
import '../../theme/scribe_theme.dart';
import '../../widgets/reading_order_overlay.dart';

/// Commercial Layout & Noise Quarantine Inspector combining XY-Cut reading
/// order visualization with quarantine-only noise audit metrics.
class LayoutStructurePanel extends StatefulWidget {
  const LayoutStructurePanel({
    super.key,
    required this.snapshot,
    required this.blocks,
    this.pageWidth = 1000.0,
    this.pageHeight = 1400.0,
  });

  final LayoutAnalysisSnapshot snapshot;
  final List<LayoutOverlayBlock> blocks;
  final double pageWidth;
  final double pageHeight;

  @override
  State<LayoutStructurePanel> createState() => _LayoutStructurePanelState();
}

class _LayoutStructurePanelState extends State<LayoutStructurePanel> {
  bool _showNoise = true;
  String? _selectedId;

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
          Row(
            children: <Widget>[
              const Icon(
                Icons.view_quilt_outlined,
                color: ScribePalette.forest,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              const Expanded(
                child: Text(
                  '版面阅读顺序与噪音隔离审查',
                  style: TextStyle(
                    fontSize: ScribeType.headline,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
              FilterChip(
                label: const Text('显示已隔离噪音框'),
                selected: _showNoise,
                selectedColor: ScribePalette.amberSurface,
                labelStyle: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.ink,
                ),
                onSelected: (v) => setState(() => _showNoise = v),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x2,
            children: <Widget>[
              _InfoBadge(
                label: '书写方向',
                value: widget.snapshot.writingDirection,
              ),
              _InfoBadge(
                label: '栏数',
                value: '${widget.snapshot.columnCount} 栏',
              ),
              _InfoBadge(
                label: '版面置信度',
                value:
                    '${(widget.snapshot.confidence * 100).toStringAsFixed(0)}%',
              ),
              _InfoBadge(
                label: '已隔离噪音',
                value: '${widget.snapshot.quarantinedNoiseCount} 条',
              ),
              if (widget.snapshot.isBilingual)
                const _InfoBadge(label: '双语对照', value: '已识别'),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x4),
          SizedBox(
            height: 280,
            child: ReadingOrderOverlay(
              blocks: widget.blocks,
              pageWidth: widget.pageWidth,
              pageHeight: widget.pageHeight,
              showQuarantinedNoise: _showNoise,
              selectedBlockId: _selectedId,
              onSelectBlock: (blk) => setState(() => _selectedId = blk.blockId),
            ),
          ),
        ],
      ),
    );
  }
}

class _InfoBadge extends StatelessWidget {
  const _InfoBadge({required this.label, required this.value});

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
          color: ScribePalette.ink,
        ),
      ),
    );
  }
}

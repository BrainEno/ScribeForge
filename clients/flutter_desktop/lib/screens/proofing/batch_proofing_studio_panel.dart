import 'package:flutter/material.dart';

import '../../theme/scribe_theme.dart';

class ProofingRuleSuggestionItem {
  const ProofingRuleSuggestionItem({
    required this.pageNumber,
    required this.ruleLabel,
    required this.originalText,
    required this.suggestedText,
    required this.autoSafe,
  });

  final int pageNumber;
  final String ruleLabel;
  final String originalText;
  final String suggestedText;
  final bool autoSafe;
}

/// Commercial Batch Proofreading & CJK Editorial Typography Studio Panel.
class BatchProofingStudioPanel extends StatefulWidget {
  const BatchProofingStudioPanel({
    super.key,
    required this.suggestions,
    this.onApplyAllSafe,
    this.onJumpToPage,
  });

  final List<ProofingRuleSuggestionItem> suggestions;
  final VoidCallback? onApplyAllSafe;
  final ValueChanged<int>? onJumpToPage;

  @override
  State<BatchProofingStudioPanel> createState() =>
      _BatchProofingStudioPanelState();
}

class _BatchProofingStudioPanelState extends State<BatchProofingStudioPanel> {
  bool _onlyAutoSafe = false;
  bool _normalizeEllipsis = true;
  bool _normalizeEmDash = true;
  bool _insertCjkLatinSpace = false;

  @override
  Widget build(BuildContext context) {
    final visible = _onlyAutoSafe
        ? widget.suggestions.where((s) => s.autoSafe).toList(growable: false)
        : widget.suggestions;
    final safeCount = widget.suggestions.where((s) => s.autoSafe).length;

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
                Icons.spellcheck_outlined,
                color: ScribePalette.forest,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              const Expanded(
                child: Text(
                  '批量校对与出版级标点规范工作室',
                  style: TextStyle(
                    fontSize: ScribeType.headline,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
              FilledButton(
                onPressed: safeCount > 0 ? widget.onApplyAllSafe : null,
                child: Text('一键应用高置信修复 ($safeCount)'),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x2,
            children: <Widget>[
              FilterChip(
                label: const Text('仅显示高置信自动修复'),
                selected: _onlyAutoSafe,
                selectedColor: ScribePalette.mist,
                labelStyle: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.ink,
                ),
                onSelected: (v) => setState(() => _onlyAutoSafe = v),
              ),
              FilterChip(
                label: const Text('规范省略号 (……)'),
                selected: _normalizeEllipsis,
                selectedColor: ScribePalette.successSurface,
                labelStyle: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.ink,
                ),
                onSelected: (v) => setState(() => _normalizeEllipsis = v),
              ),
              FilterChip(
                label: const Text('规范破折号 (——)'),
                selected: _normalizeEmDash,
                selectedColor: ScribePalette.successSurface,
                labelStyle: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.ink,
                ),
                onSelected: (v) => setState(() => _normalizeEmDash = v),
              ),
              FilterChip(
                label: const Text('中西文混排空格'),
                selected: _insertCjkLatinSpace,
                selectedColor: ScribePalette.infoSurface,
                labelStyle: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.ink,
                ),
                onSelected: (v) => setState(() => _insertCjkLatinSpace = v),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x4),
          ...visible.map((item) {
            return InkWell(
              onTap: () => widget.onJumpToPage?.call(item.pageNumber),
              borderRadius: BorderRadius.circular(ScribeRadii.control),
              child: Container(
                margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
                padding: const EdgeInsets.all(ScribeSpacing.x3),
                decoration: BoxDecoration(
                  color: ScribePalette.surfaceMuted,
                  borderRadius: BorderRadius.circular(ScribeRadii.control),
                  border: Border.all(color: ScribePalette.border),
                ),
                child: Row(
                  children: <Widget>[
                    Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: ScribeSpacing.x2,
                        vertical: ScribeSpacing.x05,
                      ),
                      decoration: BoxDecoration(
                        color: item.autoSafe
                            ? ScribePalette.successSurface
                            : ScribePalette.amberSurface,
                        borderRadius: BorderRadius.circular(ScribeRadii.chip),
                      ),
                      child: Text(
                        'p.${item.pageNumber}',
                        style: const TextStyle(
                          fontSize: ScribeType.micro,
                          fontWeight: FontWeight.w600,
                          color: ScribePalette.ink,
                        ),
                      ),
                    ),
                    const SizedBox(width: ScribeSpacing.x25),
                    Expanded(
                      child: Text(
                        '${item.originalText}  →  ${item.suggestedText}',
                        style: const TextStyle(
                          fontSize: ScribeType.body,
                          color: ScribePalette.ink,
                        ),
                      ),
                    ),
                    Text(
                      item.ruleLabel,
                      style: const TextStyle(
                        fontSize: ScribeType.micro,
                        color: ScribePalette.mutedInk,
                      ),
                    ),
                  ],
                ),
              ),
            );
          }),
        ],
      ),
    );
  }
}

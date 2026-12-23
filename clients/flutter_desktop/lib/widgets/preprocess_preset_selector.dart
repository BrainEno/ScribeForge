import 'package:flutter/material.dart';

import '../models/preprocess_preset_catalog.dart';
import '../theme/scribe_theme.dart';

/// Visual card selector for choosing `--preprocess-preset` (`old-book`,
/// `default`, `passthrough`) with transparent step-by-step explanations.
class PreprocessPresetSelector extends StatelessWidget {
  const PreprocessPresetSelector({
    super.key,
    required this.selectedPreset,
    required this.onChanged,
    this.enabled = true,
  });

  final String selectedPreset;
  final ValueChanged<String> onChanged;
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text(
          '扫描件预处理预设（--preprocess-preset）',
          style: Theme.of(context).textTheme.titleSmall,
        ),
        const SizedBox(height: ScribeSpacing.x2),
        for (final spec in kPreprocessPresetCatalog)
          _buildPresetCard(context, spec),
      ],
    );
  }

  Widget _buildPresetCard(BuildContext context, PreprocessPresetSpec spec) {
    final isSelected = spec.cliValue == selectedPreset;
    return Container(
      margin: const EdgeInsets.only(bottom: ScribeSpacing.x2),
      decoration: BoxDecoration(
        color: isSelected ? ScribePalette.mist : ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(
          color: isSelected ? ScribePalette.forest : ScribePalette.border,
          width: isSelected ? 1.5 : 1,
        ),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        onTap: enabled ? () => onChanged(spec.cliValue) : null,
        child: Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x3),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Icon(
                isSelected
                    ? Icons.radio_button_checked
                    : Icons.radio_button_unchecked,
                size: 18,
                color: isSelected
                    ? ScribePalette.forest
                    : ScribePalette.mutedInk,
              ),
              const SizedBox(width: ScribeSpacing.x25),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Row(
                      children: <Widget>[
                        Expanded(
                          child: Text(
                            spec.titleZh,
                            style: Theme.of(context).textTheme.titleSmall,
                          ),
                        ),
                        if (spec.recommended)
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: ScribeSpacing.x15,
                              vertical: ScribeSpacing.x05,
                            ),
                            decoration: BoxDecoration(
                              color: ScribePalette.forest,
                              borderRadius: BorderRadius.circular(
                                ScribeRadii.chip,
                              ),
                            ),
                            child: const Text(
                              '推荐',
                              style: TextStyle(
                                fontSize: ScribeType.micro,
                                color: ScribePalette.paper,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ),
                      ],
                    ),
                    const SizedBox(height: 4),
                    Text(
                      spec.subtitleZh,
                      style: const TextStyle(
                        fontSize: ScribeType.caption,
                        color: ScribePalette.ink,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      '适用场景：${spec.bestForZh}',
                      style: const TextStyle(
                        fontSize: ScribeType.micro,
                        color: ScribePalette.mutedInk,
                      ),
                    ),
                    if (isSelected) ...[
                      const SizedBox(height: 6),
                      for (final step in spec.stepsZh)
                        Padding(
                          padding: const EdgeInsets.only(
                            top: ScribeSpacing.x05,
                          ),
                          child: Text(
                            '• $step',
                            style: const TextStyle(
                              fontSize: ScribeType.micro,
                              color: ScribePalette.forest,
                            ),
                          ),
                        ),
                    ],
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

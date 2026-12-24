import 'package:flutter/material.dart';

import '../../models/publishing_theme_catalog.dart';
import '../../theme/scribe_theme.dart';

/// Commercial Publishing Theme Studio allowing one-click EPUB 3 / HTML5
/// typography theme selection with live specimen preview.
class PublishingThemeStudio extends StatefulWidget {
  const PublishingThemeStudio({
    super.key,
    this.themes = PublishingThemeItem.builtInThemes,
    this.initialThemeId = 'modern-cjk-literary',
    this.onThemeSelected,
  });

  final List<PublishingThemeItem> themes;
  final String initialThemeId;
  final ValueChanged<PublishingThemeItem>? onThemeSelected;

  @override
  State<PublishingThemeStudio> createState() => _PublishingThemeStudioState();
}

class _PublishingThemeStudioState extends State<PublishingThemeStudio> {
  late String _selectedId = widget.initialThemeId;

  PublishingThemeItem get _selectedTheme {
    return widget.themes.firstWhere(
      (t) => t.themeId == _selectedId,
      orElse: () => widget.themes.first,
    );
  }

  @override
  Widget build(BuildContext context) {
    final active = _selectedTheme;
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
          const Row(
            children: <Widget>[
              Icon(Icons.palette_outlined, color: ScribePalette.forest),
              SizedBox(width: ScribeSpacing.x2),
              Text(
                '商业出版级排版主题工作室',
                style: TextStyle(
                  fontSize: ScribeType.headline,
                  fontWeight: FontWeight.w600,
                  color: ScribePalette.ink,
                ),
              ),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x3),
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x2,
            children: widget.themes
                .map((theme) {
                  final selected = theme.themeId == _selectedId;
                  return ChoiceChip(
                    label: Text(theme.displayNameZh),
                    selected: selected,
                    selectedColor: ScribePalette.mist,
                    labelStyle: TextStyle(
                      fontSize: ScribeType.caption,
                      color: selected
                          ? ScribePalette.forest
                          : ScribePalette.ink,
                      fontWeight: selected ? FontWeight.w600 : FontWeight.w400,
                    ),
                    onSelected: (_) {
                      setState(() => _selectedId = theme.themeId);
                      widget.onThemeSelected?.call(theme);
                    },
                  );
                })
                .toList(growable: false),
          ),
          const SizedBox(height: ScribeSpacing.x4),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(ScribeSpacing.x4),
            decoration: BoxDecoration(
              color: ScribePalette.surfaceMuted,
              borderRadius: BorderRadius.circular(ScribeRadii.card),
              border: Border.all(color: ScribePalette.border),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  '${active.displayNameZh} · ${active.displayName}',
                  style: const TextStyle(
                    fontSize: ScribeType.subhead,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
                const SizedBox(height: ScribeSpacing.x15),
                Text(
                  active.description,
                  style: const TextStyle(
                    fontSize: ScribeType.label,
                    color: ScribePalette.mutedInk,
                  ),
                ),
                const SizedBox(height: ScribeSpacing.x25),
                Wrap(
                  spacing: ScribeSpacing.x2,
                  children: active.recommendedFor
                      .map((tag) {
                        return Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: ScribeSpacing.x2,
                            vertical: ScribeSpacing.x05,
                          ),
                          decoration: BoxDecoration(
                            color: ScribePalette.paper,
                            borderRadius: BorderRadius.circular(
                              ScribeRadii.chip,
                            ),
                            border: Border.all(color: ScribePalette.border),
                          ),
                          child: Text(
                            tag,
                            style: const TextStyle(
                              fontSize: ScribeType.micro,
                              color: ScribePalette.ink,
                            ),
                          ),
                        );
                      })
                      .toList(growable: false),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

import 'package:flutter/material.dart';

import '../models/workspace_preferences.dart';
import '../theme/scribe_theme.dart';

/// Categorized keyboard shortcut reference and live typography/density tuner.
class ShortcutCheatsheetOverlay extends StatelessWidget {
  const ShortcutCheatsheetOverlay({super.key, this.preferencesController});

  final WorkspacePreferencesController? preferencesController;

  static const List<(String, List<(String, String)>)> shortcutGroups =
      <(String, List<(String, String)>)>[
        (
          '复核队列导航与决策',
          <(String, String)>[
            ('Alt + ← / →', '切换到上一项 / 下一项复核条目'),
            ('Ctrl + J', '聚焦人工确认文字输入框'),
            ('Ctrl + G', '聚焦页码跳转输入框'),
            ('Alt + 1 / 2 / 3', '快速填入 OCR 1 / OCR 2 / VLM 候选'),
            ('Ctrl + Enter', '提交并记录当前人工复核决策'),
          ],
        ),
        (
          '大部头扫描书批量校对',
          <(String, String)>[
            ('Ctrl + K / Cmd + K', '打开全局命令面板'),
            ('Ctrl + H', '打开全书批量查找与替换'),
            ('Ctrl + M', '打开全书页码热力图与书签导航'),
            ('Ctrl + Z / Ctrl + Y', '撤销 / 重做最近一次批量操作'),
            ('Space / 双击扫描图', '打开双图同步放大对比灯箱'),
          ],
        ),
      ];

  @override
  Widget build(BuildContext context) {
    return Dialog(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 680, maxHeight: 620),
        child: Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x5),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              Row(
                children: <Widget>[
                  const Icon(
                    Icons.keyboard_alt_outlined,
                    color: ScribePalette.forest,
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Text(
                    '快捷键速查与阅读排版设置',
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                  const Spacer(),
                  IconButton(
                    tooltip: '关闭',
                    onPressed: () => Navigator.of(context).pop(),
                    icon: const Icon(Icons.close),
                  ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x3),
              Expanded(
                child: SingleChildScrollView(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: <Widget>[
                      for (final (String group, List<(String, String)> items)
                          in shortcutGroups) ...[
                        Text(
                          group,
                          style: Theme.of(context).textTheme.titleSmall,
                        ),
                        const SizedBox(height: ScribeSpacing.x2),
                        Container(
                          decoration: BoxDecoration(
                            color: ScribePalette.surfaceRaised,
                            borderRadius: BorderRadius.circular(
                              ScribeRadii.card,
                            ),
                            border: Border.all(color: ScribePalette.border),
                          ),
                          child: Column(
                            children: <Widget>[
                              for (var i = 0; i < items.length; i++) ...[
                                Padding(
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: ScribeSpacing.x3,
                                    vertical: ScribeSpacing.x2,
                                  ),
                                  child: Row(
                                    children: <Widget>[
                                      Container(
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 8,
                                          vertical: 3,
                                        ),
                                        decoration: BoxDecoration(
                                          color: ScribePalette.paper,
                                          borderRadius: BorderRadius.circular(
                                            ScribeRadii.chip,
                                          ),
                                          border: Border.all(
                                            color: ScribePalette.border,
                                          ),
                                        ),
                                        child: Text(
                                          items[i].$1,
                                          style: ScribeTheme.monoStyle(
                                            fontSize: ScribeType.caption,
                                          ),
                                        ),
                                      ),
                                      const SizedBox(width: ScribeSpacing.x3),
                                      Expanded(
                                        child: Text(
                                          items[i].$2,
                                          style: const TextStyle(
                                            fontSize: ScribeType.label,
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                                if (i < items.length - 1)
                                  const Divider(height: 1),
                              ],
                            ],
                          ),
                        ),
                        const SizedBox(height: ScribeSpacing.x4),
                      ],
                      if (preferencesController != null)
                        _buildTypographyControls(
                          context,
                          preferencesController!,
                        ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildTypographyControls(
    BuildContext context,
    WorkspacePreferencesController controller,
  ) {
    return ListenableBuilder(
      listenable: controller,
      builder: (BuildContext context, Widget? child) {
        final prefs = controller.value;
        return Container(
          padding: const EdgeInsets.all(ScribeSpacing.x4),
          decoration: BoxDecoration(
            color: ScribePalette.mist,
            borderRadius: BorderRadius.circular(ScribeRadii.card),
            border: Border.all(color: ScribePalette.border),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                '校对文字排版与界面密度',
                style: Theme.of(context).textTheme.titleSmall,
              ),
              const SizedBox(height: ScribeSpacing.x2),
              Row(
                children: <Widget>[
                  Text(
                    'OCR 候选字号：${prefs.ocrReadingFontSize.toStringAsFixed(0)} px',
                  ),
                  Expanded(
                    child: Slider(
                      min: WorkspacePreferences.minFontSize,
                      max: WorkspacePreferences.maxFontSize,
                      divisions: 9,
                      value: prefs.ocrReadingFontSize,
                      onChanged: (v) => controller.update(
                        prefs.copyWith(ocrReadingFontSize: v),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x15),
              Text(
                '预览示例：1955年，在复核队列中核对《古籍整理规范》——简体字形清晰无乱码。',
                style: ScribeTheme.ocrReadingStyle(
                  fontSize: prefs.ocrReadingFontSize,
                ),
              ),
              const SizedBox(height: ScribeSpacing.x3),
              SegmentedButton<WorkspaceDensity>(
                segments: const <ButtonSegment<WorkspaceDensity>>[
                  ButtonSegment<WorkspaceDensity>(
                    value: WorkspaceDensity.compact,
                    label: Text('紧凑'),
                  ),
                  ButtonSegment<WorkspaceDensity>(
                    value: WorkspaceDensity.comfortable,
                    label: Text('标准'),
                  ),
                  ButtonSegment<WorkspaceDensity>(
                    value: WorkspaceDensity.spacious,
                    label: Text('舒展'),
                  ),
                ],
                selected: <WorkspaceDensity>{prefs.density},
                onSelectionChanged: (sel) {
                  if (sel.isEmpty) return;
                  controller.update(prefs.copyWith(density: sel.first));
                },
              ),
            ],
          ),
        );
      },
    );
  }
}

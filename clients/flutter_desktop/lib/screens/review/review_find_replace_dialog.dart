import 'package:flutter/material.dart';

import '../../models/batch_review_session.dart';
import '../../services/batch_review_controller.dart';
import '../../theme/scribe_theme.dart';

/// Interactive batch Find & Replace dialog with live diff preview and
/// per-item checkbox selection for correcting systematic OCR errors
/// (e.g. `巳` -> `已`, `曰` -> `日`) across 300–600 page books.
class ReviewFindReplaceDialog extends StatefulWidget {
  const ReviewFindReplaceDialog({super.key, required this.controller});

  final BatchReviewController controller;

  @override
  State<ReviewFindReplaceDialog> createState() =>
      _ReviewFindReplaceDialogState();
}

class _ReviewFindReplaceDialogState extends State<ReviewFindReplaceDialog> {
  final TextEditingController _findController = TextEditingController();
  final TextEditingController _replaceController = TextEditingController();

  bool _useRegex = false;
  bool _caseSensitive = true;
  bool _unresolvedOnly = false;
  String? _error;
  BatchFindReplacePreview? _preview;
  final Set<String> _includedKeys = <String>{};

  @override
  void dispose() {
    _findController.dispose();
    _replaceController.dispose();
    super.dispose();
  }

  void _runPreview() {
    final pattern = _findController.text;
    if (pattern.isEmpty) {
      setState(() {
        _preview = null;
        _error = '请输入要查找的文本或正则表达式。';
      });
      return;
    }
    try {
      final preview = widget.controller.previewFindReplace(
        BatchFindReplaceQuery(
          pattern: pattern,
          replacement: _replaceController.text,
          useRegex: _useRegex,
          caseSensitive: _caseSensitive,
          unresolvedOnly: _unresolvedOnly,
        ),
      );
      setState(() {
        _error = null;
        _preview = preview;
        _includedKeys
          ..clear()
          ..addAll(preview.hits.map((h) => h.itemKey));
      });
    } on FormatException catch (e) {
      setState(() {
        _preview = null;
        _error = '正则表达式语法错误：${e.message}';
      });
    }
  }

  void _applySelected() {
    final preview = _preview;
    if (preview == null || _includedKeys.isEmpty) return;
    final applied = widget.controller.applyFindReplace(
      preview,
      includeKeys: _includedKeys,
    );
    Navigator.of(context).pop(applied);
  }

  @override
  Widget build(BuildContext context) {
    final preview = _preview;
    return Dialog(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 720, maxHeight: 640),
        child: Padding(
          padding: const EdgeInsets.all(ScribeSpacing.x5),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              Row(
                children: <Widget>[
                  const Icon(Icons.find_replace, color: ScribePalette.forest),
                  const SizedBox(width: ScribeSpacing.x2),
                  Text(
                    '全书批量查找与替换',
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
              Row(
                children: <Widget>[
                  Expanded(
                    child: TextField(
                      controller: _findController,
                      onSubmitted: (_) => _runPreview(),
                      decoration: const InputDecoration(
                        labelText: '查找内容',
                        hintText: '例如：巳 / 第—章 / (\\d{4})年',
                      ),
                    ),
                  ),
                  const SizedBox(width: ScribeSpacing.x3),
                  Expanded(
                    child: TextField(
                      controller: _replaceController,
                      onSubmitted: (_) => _runPreview(),
                      decoration: const InputDecoration(
                        labelText: '替换为',
                        hintText: '例如：已 / 第一章 / \$1 年',
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: ScribeSpacing.x2),
              Wrap(
                spacing: ScribeSpacing.x2,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: <Widget>[
                  FilterChip(
                    label: const Text('正则表达式'),
                    selected: _useRegex,
                    onSelected: (v) => setState(() => _useRegex = v),
                  ),
                  FilterChip(
                    label: const Text('区分大小写'),
                    selected: _caseSensitive,
                    onSelected: (v) => setState(() => _caseSensitive = v),
                  ),
                  FilterChip(
                    label: const Text('仅限未复核项'),
                    selected: _unresolvedOnly,
                    onSelected: (v) => setState(() => _unresolvedOnly = v),
                  ),
                  FilledButton.tonalIcon(
                    onPressed: _runPreview,
                    icon: const Icon(Icons.preview, size: 16),
                    label: const Text('预览命中结果'),
                  ),
                ],
              ),
              if (_error != null) ...[
                const SizedBox(height: ScribeSpacing.x2),
                Text(
                  _error!,
                  style: const TextStyle(
                    color: ScribePalette.amber,
                    fontSize: ScribeType.label,
                  ),
                ),
              ],
              const SizedBox(height: ScribeSpacing.x3),
              Expanded(
                child: preview == null
                    ? const Center(
                        child: Text(
                          '输入查找词并点击「预览命中结果」，确认无误后再应用。所有替换均可一键撤销。',
                          style: TextStyle(color: ScribePalette.mutedInk),
                        ),
                      )
                    : preview.hits.isEmpty
                    ? const Center(child: Text('未找到匹配项。'))
                    : Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: <Widget>[
                          Text(
                            '命中 ${preview.matchedItemCount} 条复核项（共 ${preview.totalReplacementCount} 处替换），已勾选 ${_includedKeys.length} 项：',
                            style: Theme.of(context).textTheme.bodySmall,
                          ),
                          const SizedBox(height: ScribeSpacing.x2),
                          Expanded(
                            child: ListView.separated(
                              itemCount: preview.hits.length,
                              separatorBuilder: (_, __) =>
                                  const Divider(height: 1),
                              itemBuilder: (_, int idx) {
                                final hit = preview.hits[idx];
                                final checked = _includedKeys.contains(
                                  hit.itemKey,
                                );
                                return CheckboxListTile(
                                  value: checked,
                                  controlAffinity:
                                      ListTileControlAffinity.leading,
                                  onChanged: (val) {
                                    setState(() {
                                      if (val == true) {
                                        _includedKeys.add(hit.itemKey);
                                      } else {
                                        _includedKeys.remove(hit.itemKey);
                                      }
                                    });
                                  },
                                  title: Text(
                                    '第 ${hit.pageNumber} 页 · 命中 ${hit.matchCount} 处',
                                    style: const TextStyle(
                                      fontSize: ScribeType.caption,
                                      color: ScribePalette.mutedInk,
                                    ),
                                  ),
                                  subtitle: Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    children: <Widget>[
                                      Text(
                                        '原：${hit.beforeText}',
                                        style: ScribeTheme.ocrReadingStyle(
                                          fontSize: ScribeType.label,
                                          color: ScribePalette.mutedInk,
                                        ),
                                      ),
                                      Text(
                                        '新：${hit.afterText}',
                                        style: ScribeTheme.ocrReadingStyle(
                                          fontSize: ScribeType.label,
                                          color: ScribePalette.forest,
                                        ),
                                      ),
                                    ],
                                  ),
                                );
                              },
                            ),
                          ),
                        ],
                      ),
              ),
              const SizedBox(height: ScribeSpacing.x3),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: <Widget>[
                  TextButton(
                    onPressed: () => Navigator.of(context).pop(),
                    child: const Text('取消'),
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  FilledButton(
                    onPressed: preview != null && _includedKeys.isNotEmpty
                        ? _applySelected
                        : null,
                    child: Text('应用 ${_includedKeys.length} 项替换'),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

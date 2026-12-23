import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../models/command_palette.dart';
import '../theme/scribe_theme.dart';

/// Quick desktop command palette (`Ctrl+K` / `Cmd+K`) with fuzzy search,
/// arrow-key selection, and Enter-to-execute.
class CommandPaletteDialog extends StatefulWidget {
  const CommandPaletteDialog({
    super.key,
    required this.commands,
    this.recentCommandIds = const <String>{},
    this.onCommandExecuted,
  });

  final List<PaletteCommand> commands;
  final Set<String> recentCommandIds;
  final ValueChanged<String>? onCommandExecuted;

  @override
  State<CommandPaletteDialog> createState() => _CommandPaletteDialogState();
}

class _CommandPaletteDialogState extends State<CommandPaletteDialog> {
  final TextEditingController _queryController = TextEditingController();
  final FocusNode _inputFocus = FocusNode();
  int _selectedIndex = 0;

  List<ScoredPaletteCommand> get _results => searchPaletteCommands(
    commands: widget.commands,
    query: _queryController.text,
    recentCommandIds: widget.recentCommandIds,
  );

  @override
  void initState() {
    super.initState();
    _queryController.addListener(() {
      setState(() => _selectedIndex = 0);
    });
  }

  @override
  void dispose() {
    _queryController.dispose();
    _inputFocus.dispose();
    super.dispose();
  }

  void _execute(PaletteCommand cmd) {
    Navigator.of(context).pop(cmd.id);
    widget.onCommandExecuted?.call(cmd.id);
    cmd.onExecute();
  }

  KeyEventResult _handleKeyEvent(FocusNode node, KeyEvent event) {
    if (event is! KeyDownEvent) return KeyEventResult.ignored;
    final items = _results;
    if (event.logicalKey == LogicalKeyboardKey.arrowDown) {
      if (items.isNotEmpty) {
        setState(() => _selectedIndex = (_selectedIndex + 1) % items.length);
      }
      return KeyEventResult.handled;
    }
    if (event.logicalKey == LogicalKeyboardKey.arrowUp) {
      if (items.isNotEmpty) {
        setState(
          () => _selectedIndex =
              (_selectedIndex - 1 + items.length) % items.length,
        );
      }
      return KeyEventResult.handled;
    }
    if (event.logicalKey == LogicalKeyboardKey.enter) {
      if (items.isNotEmpty) {
        final safeIdx = _selectedIndex.clamp(0, items.length - 1);
        _execute(items[safeIdx].command);
      }
      return KeyEventResult.handled;
    }
    return KeyEventResult.ignored;
  }

  @override
  Widget build(BuildContext context) {
    final items = _results;
    return Dialog(
      alignment: Alignment.topCenter,
      insetPadding: const EdgeInsets.only(
        top: ScribeSpacing.x10,
        left: ScribeSpacing.x6,
        right: ScribeSpacing.x6,
      ),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 620, maxHeight: 500),
        child: Focus(
          onKeyEvent: _handleKeyEvent,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              Padding(
                padding: const EdgeInsets.all(ScribeSpacing.x3),
                child: TextField(
                  controller: _queryController,
                  focusNode: _inputFocus,
                  autofocus: true,
                  onSubmitted: (_) {
                    if (items.isNotEmpty) {
                      final safeIdx = _selectedIndex.clamp(0, items.length - 1);
                      _execute(items[safeIdx].command);
                    }
                  },
                  decoration: const InputDecoration(
                    prefixIcon: Icon(Icons.search),
                    hintText: '输入命令名称或关键词（例如：批量替换、热力图、导出、镜像）…',
                    border: OutlineInputBorder(),
                  ),
                ),
              ),
              const Divider(height: 1),
              Flexible(
                child: items.isEmpty
                    ? const Padding(
                        padding: EdgeInsets.all(ScribeSpacing.x6),
                        child: Text(
                          '没有匹配的命令。',
                          style: TextStyle(color: ScribePalette.mutedInk),
                        ),
                      )
                    : ListView.builder(
                        shrinkWrap: true,
                        itemCount: items.length,
                        itemBuilder: (BuildContext context, int index) {
                          final cmd = items[index].command;
                          final selected = index == _selectedIndex;
                          return Material(
                            color: selected
                                ? ScribePalette.mist
                                : Colors.transparent,
                            child: ListTile(
                              dense: true,
                              leading: Icon(
                                cmd.icon,
                                size: 20,
                                color: selected
                                    ? ScribePalette.forest
                                    : ScribePalette.mutedInk,
                              ),
                              title: Text(
                                cmd.title,
                                style: const TextStyle(
                                  fontWeight: FontWeight.w600,
                                  fontSize: ScribeType.body,
                                ),
                              ),
                              subtitle: Text(
                                '${cmd.categoryLabel} · ${cmd.subtitle}',
                                style: const TextStyle(
                                  fontSize: ScribeType.caption,
                                  color: ScribePalette.mutedInk,
                                ),
                              ),
                              trailing: cmd.shortcutHint.isEmpty
                                  ? null
                                  : Container(
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 8,
                                        vertical: 3,
                                      ),
                                      decoration: BoxDecoration(
                                        color: ScribePalette.surfaceMuted,
                                        borderRadius: BorderRadius.circular(
                                          ScribeRadii.chip,
                                        ),
                                        border: Border.all(
                                          color: ScribePalette.border,
                                        ),
                                      ),
                                      child: Text(
                                        cmd.shortcutHint,
                                        style: ScribeTheme.monoStyle(
                                          fontSize: ScribeType.micro,
                                        ),
                                      ),
                                    ),
                              onTap: () => _execute(cmd),
                            ),
                          );
                        },
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

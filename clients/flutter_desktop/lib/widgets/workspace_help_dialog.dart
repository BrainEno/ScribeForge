import 'package:flutter/material.dart';

import '../l10n/desktop_strings.dart';
import '../theme/scribe_theme.dart';
import 'responsive_dialog_body.dart';

/// 全局「使用帮助」对话框：把首次配置与日常流程讲清楚，
/// 让新手在任何页面都能一键找到唯一正确的下一步（#189）。
class WorkspaceHelpDialog extends StatelessWidget {
  const WorkspaceHelpDialog({super.key});

  static const TextStyle _heading = TextStyle(
    fontWeight: FontWeight.w600,
    fontSize: ScribeType.label,
  );

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final s = DesktopStrings.of(context);
    return AlertDialog(
      title: Text(s.helpTitle),
      content: ResponsiveDialogBody(
        maxWidth: ScribeBreakpoints.narrowDialogMaxWidth,
        scrollable: false,
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              Text(s.helpFirstUseHeading, style: _heading),
              const SizedBox(height: ScribeSpacing.x1),
              Text(s.helpFirstUseBody, style: theme.textTheme.bodyMedium),
              const SizedBox(height: ScribeSpacing.x2),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(ScribeSpacing.x3),
                decoration: BoxDecoration(
                  color: ScribePalette.surfaceRaised,
                  borderRadius: BorderRadius.circular(ScribeRadii.card),
                  border: Border.all(color: ScribePalette.border),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    _JourneyLine(index: 1, text: s.helpStep1),
                    _JourneyLine(index: 2, text: s.helpStep2),
                    _JourneyLine(index: 3, text: s.helpStep3),
                    _JourneyLine(index: 4, text: s.helpStep4),
                  ],
                ),
              ),
              const SizedBox(height: ScribeSpacing.x2),
              Text(s.helpIsolationNote, style: theme.textTheme.bodySmall),
              const SizedBox(height: ScribeSpacing.x3),
              Text(s.helpWorkflowHeading, style: _heading),
              const SizedBox(height: ScribeSpacing.x1),
              Text(s.helpWorkflowBody),
              const SizedBox(height: ScribeSpacing.x3),
              Text(s.helpShortcutsHeading, style: _heading),
              const SizedBox(height: ScribeSpacing.x1),
              Text(s.helpShortcutsBody),
              const SizedBox(height: ScribeSpacing.x3),
              Text(s.helpRulesHeading, style: _heading),
              const SizedBox(height: ScribeSpacing.x1),
              Text(s.helpRulesBody),
              const SizedBox(height: ScribeSpacing.x3),
              Text(s.helpStorageHeading, style: _heading),
              const SizedBox(height: ScribeSpacing.x1),
              Text(s.helpStorageBody),
            ],
          ),
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(s.commonGotIt),
        ),
      ],
    );
  }
}

class _JourneyLine extends StatelessWidget {
  const _JourneyLine({required this.index, required this.text});

  final int index;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: ScribeSpacing.x1),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Container(
            width: 22,
            height: 22,
            decoration: const BoxDecoration(
              color: ScribePalette.mist,
              shape: BoxShape.circle,
            ),
            alignment: Alignment.center,
            child: Text(
              '$index',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                fontWeight: FontWeight.w600,
                color: ScribePalette.forest,
              ),
            ),
          ),
          const SizedBox(width: ScribeSpacing.x2),
          Expanded(
            child: Text(text, style: Theme.of(context).textTheme.bodySmall),
          ),
        ],
      ),
    );
  }
}

/// 打开「使用帮助」对话框。
Future<void> showWorkspaceHelpDialog(BuildContext context) {
  return showDialog<void>(
    context: context,
    builder: (context) => const WorkspaceHelpDialog(),
  );
}

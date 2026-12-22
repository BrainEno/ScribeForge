import 'package:flutter/material.dart';

import '../../l10n/desktop_strings.dart';
import '../../models/physical_page_selection.dart';
import '../../theme/scribe_theme.dart';
import '../../widgets/responsive_dialog_body.dart';

class ScopedRetryDialog extends StatefulWidget {
  const ScopedRetryDialog({
    super.key,
    required this.initialPages,
    required this.sourcePages,
    required this.remoteVlmEnabled,
  });
  final List<int> initialPages;
  final int? sourcePages;
  final bool remoteVlmEnabled;
  @override
  State<ScopedRetryDialog> createState() => _ScopedRetryDialogState();
}

class _ScopedRetryDialogState extends State<ScopedRetryDialog> {
  late final TextEditingController pages;
  String? error;
  @override
  void initState() {
    super.initState();
    pages = TextEditingController(
      text: widget.initialPages.map((p) => '${p + 1}').join(', '),
    );
  }

  @override
  void dispose() {
    pages.dispose();
    super.dispose();
  }

  void _confirm() {
    try {
      final selection = parsePhysicalPages(
        pages.text,
        sourcePages: widget.sourcePages,
      );
      Navigator.of(context).pop(selection);
    } on FormatException catch (exc) {
      setState(() => error = exc.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = DesktopStrings.of(context);
    return AlertDialog(
      title: Text(s.scopedRetryTitle),
      content: ResponsiveDialogBody(
        maxWidth: ScribeBreakpoints.narrowDialogMaxWidth,
        scrollable: false,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(s.scopedRetryPageExplanation),
              const SizedBox(height: ScribeSpacing.x3),
              TextField(
                controller: pages,
                autofocus: true,
                key: const ValueKey('scoped-retry-pages'),
                decoration: InputDecoration(
                  labelText: s.scopedRetryInputLabel,
                  errorText: error,
                  helperText: widget.sourcePages == null
                      ? s.scopedRetryUnknownTotalHelper
                      : s.scopedRetryKnownTotalHelper(widget.sourcePages!),
                ),
              ),
              const SizedBox(height: ScribeSpacing.x3),
              Text(s.scopedRetryScopeNote),
              if (widget.remoteVlmEnabled) ...[
                const SizedBox(height: ScribeSpacing.x2),
                Text(s.scopedRetryVlmWarning),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: Text(s.commonCancel),
        ),
        FilledButton(
          key: const ValueKey('confirm-scoped-retry'),
          onPressed: _confirm,
          child: Text(s.scopedRetryConfirmButton),
        ),
      ],
    );
  }
}

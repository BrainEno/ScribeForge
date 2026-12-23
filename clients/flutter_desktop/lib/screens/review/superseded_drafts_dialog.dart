import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../l10n/desktop_strings.dart';
import '../../models/superseded_review_drafts.dart';
import '../../theme/scribe_theme.dart';
import '../../widgets/responsive_dialog_body.dart';

class SupersededDraftsDialog extends StatefulWidget {
  const SupersededDraftsDialog({super.key, required this.archive});

  final SupersededReviewDrafts archive;

  @override
  State<SupersededDraftsDialog> createState() => _SupersededDraftsDialogState();
}

class _SupersededDraftsDialogState extends State<SupersededDraftsDialog> {
  String? _message;

  Future<void> _copy(SupersededReviewDraft draft) async {
    final s = DesktopStrings.of(context);
    var message = s.supersededDraftCopiedMessage;
    try {
      await Clipboard.setData(ClipboardData(text: draft.text));
    } on PlatformException {
      message = s.supersededDraftClipboardUnavailable;
    }
    if (mounted) setState(() => _message = message);
  }

  @override
  Widget build(BuildContext context) {
    final s = DesktopStrings.of(context);
    final drafts = widget.archive.newestFirst;
    return AlertDialog(
      scrollable: true,
      title: Text(s.supersededDraftsTitle),
      content: ResponsiveDialogBody(
        maxWidth: 600,
        scrollable: false,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Text(s.supersededDraftsIntro),
            Text(s.supersededDraftsRetention),
            if (_message case final message?)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: ScribeSpacing.x2),
                child: Text(message),
              ),
            if (drafts.isEmpty) Text(s.supersededDraftsEmpty),
            for (final draft in drafts)
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(ScribeSpacing.x3),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(draft.location),
                      Text(
                        s.supersededDraftTokenLabel(
                          draft.token ?? s.commonNotProvided,
                        ),
                      ),
                      const Divider(),
                      SelectableText(draft.text),
                      Wrap(
                        spacing: ScribeSpacing.x2,
                        children: <Widget>[
                          TextButton.icon(
                            onPressed: () => _copy(draft),
                            icon: const Icon(Icons.copy),
                            label: Text(s.supersededDraftCopyButton),
                          ),
                          TextButton(
                            onPressed: () => setState(() {
                              widget.archive.remove(draft);
                              _message = s.supersededDraftRemovedMessage;
                            }),
                            child: Text(s.supersededDraftRemoveButton),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
          ],
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(s.commonClose),
        ),
      ],
    );
  }
}

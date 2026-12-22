part of 'desktop_strings.dart';

/// Review workspace, superseded drafts archive, triage, and candidate comparison strings.
extension DesktopReviewStrings on DesktopStrings {
  String reviewQueueFailedCode(int exitCode) => tr(
    '读取复核队列失败（退出码 $exitCode）。',
    'Failed to load review queue (exit code $exitCode).',
  );
  String reviewQueueFailedError(Object error) =>
      tr('读取复核队列失败：$error', 'Failed to load review queue: $error');
  String get reviewVersionChangedNotice => tr(
    '核验版本已变化。旧草稿已单独保留，请重新核对。',
    'Verification version changed. Previous drafts were archived separately '
        'for re-checking.',
  );
  String reviewDecisionRecordedNotice(int page, int pair) => tr(
    '已记录第 $page 页第 $pair 组的人工决策',
    'Recorded human decision for page $page, pair $pair',
  );
  String reviewDecisionNotRecordedError(String detail) => tr(
    '未记录人工决策。请复制必要的草稿内容，再刷新队列。$detail',
    'Human decision was not recorded. Copy any needed draft text and refresh '
        'the queue. $detail',
  );
  String reviewDecisionFailedError(Object error) =>
      tr('记录决策失败：$error', 'Failed to record decision: $error');

  // Superseded drafts dialog
  String get supersededDraftsTitle => tr('旧版本复核草稿', 'Superseded Review Drafts');
  String get supersededDraftsIntro => tr(
    '这些文字基于不同的核验证据，未写入决策。只能查看或复制，不会自动填入新证据。',
    'These drafts were written against an earlier verification version and '
        'were not saved as decisions. View or copy them manually; they are '
        'never auto-filled.',
  );
  String get supersededDraftsRetention => tr(
    '仅保存在当前会话，最多保留最近 30 条。切换项目或退出会清除。',
    'Kept in memory for this session only (up to 30 entries). Switching '
        'projects or closing the app clears them.',
  );
  String get supersededDraftsEmpty =>
      tr('没有保留的旧草稿。', 'No superseded drafts stored.');
  String supersededDraftTokenLabel(String token) =>
      tr('原证据版本：$token', 'Original evidence token: $token');
  String get supersededDraftCopyButton => tr('复制旧稿', 'Copy draft');
  String get supersededDraftRemoveButton => tr('移除此旧稿', 'Remove draft');
  String get supersededDraftCopiedMessage => tr(
    '已复制旧稿。请对照当前证据重新核对。',
    'Draft copied. Re-verify it against the current evidence.',
  );
  String get supersededDraftClipboardUnavailable => tr(
    '剪贴板不可用，可以手动选中文字。',
    'Clipboard unavailable; you can select and copy the text manually.',
  );
  String get supersededDraftRemovedMessage =>
      tr('已移除此旧稿。', 'Removed this superseded draft.');
}

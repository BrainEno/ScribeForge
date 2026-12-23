import 'package:flutter/material.dart';

/// Category grouping inside the desktop command palette (`Ctrl+K` / `Cmd+K`).
enum PaletteCommandCategory { navigation, review, processing, export, setup }

/// One executable command surfaced in the desktop command palette.
@immutable
class PaletteCommand {
  const PaletteCommand({
    required this.id,
    required this.title,
    required this.subtitle,
    required this.category,
    required this.icon,
    required this.onExecute,
    this.shortcutHint = '',
    this.keywords = const <String>[],
    this.enabled = true,
  });

  final String id;
  final String title;
  final String subtitle;
  final PaletteCommandCategory category;
  final IconData icon;
  final VoidCallback onExecute;
  final String shortcutHint;
  final List<String> keywords;
  final bool enabled;

  String get categoryLabel {
    switch (category) {
      case PaletteCommandCategory.navigation:
        return '工作区导航';
      case PaletteCommandCategory.review:
        return '校对与批量操作';
      case PaletteCommandCategory.processing:
        return 'OCR 处理与预处理';
      case PaletteCommandCategory.export:
        return '多格式电子书导出';
      case PaletteCommandCategory.setup:
        return '环境与首装配置';
    }
  }
}

/// Scored command match returned by [searchPaletteCommands].
@immutable
class ScoredPaletteCommand {
  const ScoredPaletteCommand({required this.command, required this.score});

  final PaletteCommand command;
  final int score;
}

/// Rank and filter [commands] against [query] using exact-prefix, substring,
/// keyword, and ordered-subsequence fuzzy matching.
List<ScoredPaletteCommand> searchPaletteCommands({
  required List<PaletteCommand> commands,
  required String query,
  Set<String> recentCommandIds = const <String>{},
}) {
  final trimmed = query.trim().toLowerCase();
  final enabledCommands = commands.where((c) => c.enabled);
  if (trimmed.isEmpty) {
    return enabledCommands
        .map(
          (c) => ScoredPaletteCommand(
            command: c,
            score: recentCommandIds.contains(c.id) ? 100 : 10,
          ),
        )
        .toList(growable: false)
      ..sort((a, b) => b.score.compareTo(a.score));
  }

  final scored = <ScoredPaletteCommand>[];
  for (final cmd in enabledCommands) {
    final score = _scoreCommand(
      cmd,
      trimmed,
      recentCommandIds.contains(cmd.id),
    );
    if (score > 0) {
      scored.add(ScoredPaletteCommand(command: cmd, score: score));
    }
  }
  scored.sort((a, b) {
    final cmp = b.score.compareTo(a.score);
    if (cmp != 0) return cmp;
    return a.command.title.compareTo(b.command.title);
  });
  return scored;
}

int _scoreCommand(PaletteCommand cmd, String query, bool isRecent) {
  final title = cmd.title.toLowerCase();
  final subtitle = cmd.subtitle.toLowerCase();
  final shortcut = cmd.shortcutHint.toLowerCase();
  final keywords = cmd.keywords.map((k) => k.toLowerCase()).toList();

  var score = 0;
  if (title == query) {
    score = 1000;
  } else if (title.startsWith(query)) {
    score = 800;
  } else if (title.contains(query)) {
    score = 600;
  } else if (keywords.any((k) => k.startsWith(query))) {
    score = 520;
  } else if (keywords.any((k) => k.contains(query))) {
    score = 450;
  } else if (subtitle.contains(query)) {
    score = 350;
  } else if (shortcut.isNotEmpty && shortcut.contains(query)) {
    score = 300;
  } else if (_isSubsequence(query, '$title ${keywords.join(' ')}')) {
    score = 200;
  }

  if (score > 0 && isRecent) {
    score += 40;
  }
  return score;
}

bool _isSubsequence(String needle, String haystack) {
  var ni = 0;
  for (var hi = 0; hi < haystack.length && ni < needle.length; hi++) {
    if (haystack.codeUnitAt(hi) == needle.codeUnitAt(ni)) {
      ni++;
    }
  }
  return ni == needle.length;
}

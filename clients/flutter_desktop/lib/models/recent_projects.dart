import 'dart:io';

/// One project directory remembered by the desktop client.
///
/// A "recent project" is a *path plus what was observed about it*, never a
/// promise that the path still exists. The library re-checks every entry
/// against the filesystem before showing it, so a project moved, deleted, or
/// sitting on an unplugged drive is reported as unavailable instead of
/// silently failing when the user clicks it.
class RecentProject {
  const RecentProject({
    required this.storePath,
    required this.title,
    this.lastOpened,
    this.sourcePath,
  });

  /// Absolute path of the `.scribeforge` project directory.
  final String storePath;

  /// Book title last seen for this project. Shown before anything is read
  /// from disk, and replaced once the project is reopened.
  final String title;

  /// When the user last opened it, if known. Used only for ordering.
  final DateTime? lastOpened;

  /// Absolute path of the source PDF/image, when it was observed.
  final String? sourcePath;

  String get normalizedPath => normalizeStorePath(storePath);

  /// A project is *present* when its directory exists and holds the SQLite
  /// database this application writes. A bare directory with the right name
  /// is not enough: the user may have moved the archive out and left a husk.
  bool existsOnDisk() {
    final directory = Directory(storePath);
    if (!directory.existsSync()) return false;
    return File(storeDatabasePath(storePath)).existsSync();
  }

  RecentProject copyWith({
    String? storePath,
    String? title,
    DateTime? lastOpened,
    String? sourcePath,
  }) {
    return RecentProject(
      storePath: storePath ?? this.storePath,
      title: title ?? this.title,
      lastOpened: lastOpened ?? this.lastOpened,
      sourcePath: sourcePath ?? this.sourcePath,
    );
  }

  Map<String, Object?> toJson() => <String, Object?>{
    'store_path': storePath,
    'title': title,
    if (lastOpened != null)
      'last_opened': lastOpened!.toUtc().toIso8601String(),
    if (sourcePath != null) 'source_path': sourcePath,
  };

  /// Tolerant parse: a malformed entry is dropped rather than resurrected as a
  /// half-initialised object, because a broken library row would make the whole
  /// page unusable.
  static RecentProject? tryFromJson(Object? value) {
    if (value is! Map) return null;
    final rawPath = value['store_path'];
    if (rawPath is! String || rawPath.trim().isEmpty) return null;
    final title = value['title'];
    final sourcePath = value['source_path'];
    return RecentProject(
      storePath: rawPath.trim(),
      title: title is String && title.trim().isNotEmpty
          ? title.trim()
          : defaultProjectTitle(rawPath),
      lastOpened: _tryParseDate(value['last_opened']),
      sourcePath: sourcePath is String && sourcePath.trim().isNotEmpty
          ? sourcePath.trim()
          : null,
    );
  }

  static DateTime? _tryParseDate(Object? value) {
    if (value is! String) return null;
    return DateTime.tryParse(value)?.toLocal();
  }

  /// Two entries are the same project when they point at the same directory,
  /// regardless of trailing separators or relative segments. Windows compares
  /// case-insensitively, which matches how the filesystem there behaves.
  static bool samePath(String a, String b) =>
      normalizeStorePath(a) == normalizeStorePath(b);
}

/// The name of the SQLite store inside a project directory.
///
/// Must stay in step with `ProjectStore.root` in the Python CLI
/// (`src/scribeforge/cli/__init__.py`); it is the file the CLI refuses to open
/// a project without.
String storeDatabasePath(String storePath) =>
    '${storePath.replaceFirst(RegExp(r'[/\\]+$'), '')}/project.sqlite3';

/// Collapse separators and drop a trailing slash so stored and compared paths
/// are stable. Case is folded only on Windows, where the filesystem itself
/// makes `C:/Books` and `c:/books` the same directory.
String normalizeStorePath(String path) {
  var normalized = path.trim().replaceAll(RegExp(r'[/\\]+'), '/');
  while (normalized.length > 1 && normalized.endsWith('/')) {
    normalized = normalized.substring(0, normalized.length - 1);
  }
  if (Platform.isWindows) {
    normalized = normalized.toLowerCase();
  }
  return normalized;
}

/// Human-readable fallback title for a project directory.
///
/// Projects live at `<book>.scribeforge`, so stripping the suffix leaves the
/// book's own file stem — the closest thing to a title available without
/// opening the database.
///
/// This is a *display* string, so it must not go through
/// [normalizeStorePath]: that folds case on Windows, which would render a book
/// called `論語.scribeforge` or `Book A.scribeforge` as `book a`. Only the
/// separators are collapsed here.
String defaultProjectTitle(String storePath) {
  final collapsed = storePath
      .trim()
      .replaceAll(RegExp(r'[/\\]+'), '/')
      .replaceFirst(RegExp(r'/+$'), '');
  final segments = collapsed.split('/');
  var name = segments.isEmpty ? collapsed : segments.last;
  if (name.toLowerCase().endsWith('.scribeforge')) {
    name = name.substring(0, name.length - '.scribeforge'.length);
  }
  return name.isEmpty ? storePath : name;
}

/// Ordered, de-duplicated collection of recent projects.
///
/// The list is capped so `settings.json` stays small, newest first. Opening an
/// already-present project promotes it instead of adding a second row, which is
/// the bug a naive `append` produces when a user reopens their book every day.
class RecentProjects {
  const RecentProjects(this.entries, {this.capacity = defaultCapacity});

  static const int defaultCapacity = 12;

  static const RecentProjects empty = RecentProjects(<RecentProject>[]);

  final List<RecentProject> entries;
  final int capacity;

  bool get isEmpty => entries.isEmpty;
  bool get isNotEmpty => entries.isNotEmpty;
  int get length => entries.length;

  /// Add or refresh [project]. The newest entry is first and the list never
  /// exceeds [capacity].
  RecentProjects upsert(RecentProject project) {
    final kept = entries.where(
      (item) => !RecentProject.samePath(item.storePath, project.storePath),
    );
    final next = <RecentProject>[project, ...kept.take(capacity - 1)];
    return RecentProjects(next, capacity: capacity);
  }

  RecentProjects remove(String storePath) {
    return RecentProjects(
      entries
          .where((item) => !RecentProject.samePath(item.storePath, storePath))
          .toList(),
      capacity: capacity,
    );
  }

  /// Drop entries whose directory or database is gone.
  ///
  /// Called before rendering the library so a deleted or unmounted project
  /// never offers a click that cannot work. Entries are not removed from
  /// persistence by this method alone — the caller decides whether to save,
  /// because an unplugged drive should not permanently forget a library.
  RecentProjects withoutMissing() {
    return RecentProjects(
      entries.where((item) => item.existsOnDisk()).toList(),
      capacity: capacity,
    );
  }

  /// Entries that still resolve, paired with whether they were reachable.
  List<RecentProjectStatus> statuses() => entries
      .map(
        (item) =>
            RecentProjectStatus(project: item, available: item.existsOnDisk()),
      )
      .toList();

  List<Map<String, Object?>> toJson() =>
      entries.map((item) => item.toJson()).toList(growable: false);

  static RecentProjects fromJson(
    Object? value, {
    int capacity = defaultCapacity,
  }) {
    if (value is! List) {
      return RecentProjects(<RecentProject>[], capacity: capacity);
    }
    final byKey = <String, RecentProject>{};
    for (final raw in value) {
      final parsed = RecentProject.tryFromJson(raw);
      if (parsed == null) continue;
      // Later duplicates are older in a newest-first list, so the first wins.
      byKey.putIfAbsent(parsed.normalizedPath, () => parsed);
    }
    return RecentProjects(
      byKey.values.take(capacity).toList(growable: false),
      capacity: capacity,
    );
  }
}

/// A recent project together with whether it can currently be opened.
class RecentProjectStatus {
  const RecentProjectStatus({required this.project, required this.available});

  final RecentProject project;
  final bool available;

  /// Why the entry cannot be opened, or null when it is fine.
  String? get unavailableReason => available
      ? null
      : '项目文件夹已不存在或不是 ScribeForge 项目：'
            '${project.storePath}';
}

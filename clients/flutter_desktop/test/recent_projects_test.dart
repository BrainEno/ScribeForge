import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/recent_projects.dart';

void main() {
  late Directory temporary;

  setUp(() {
    temporary = Directory.systemTemp.createTempSync('scribeforge-recent-');
  });

  tearDown(() {
    if (temporary.existsSync()) temporary.deleteSync(recursive: true);
  });

  Directory makeProject(String name) {
    final directory = Directory('${temporary.path}/$name')
      ..createSync(recursive: true);
    File('${directory.path}/project.sqlite3').writeAsBytesSync(<int>[1]);
    return directory;
  }

  group('normalizeStorePath', () {
    // Windows folds case because the filesystem there does; a test that hard
    // coded the mixed-case result passed on Linux and macOS and failed on the
    // Windows runner, which is exactly the platform difference this function
    // exists to absorb.
    String expected(String path) =>
        Platform.isWindows ? path.toLowerCase() : path;

    test('collapses repeated separators and drops a trailing slash', () {
      expect(
        normalizeStorePath('/books//Scribe.scribeforge/'),
        expected('/books/Scribe.scribeforge'),
      );
      expect(
        normalizeStorePath(' /books/Scribe.scribeforge  '),
        expected('/books/Scribe.scribeforge'),
      );
    });

    test(
      'treats backslashes as separators so a copied Windows path matches',
      () {
        final a = normalizeStorePath(r'C:\Books\Scribe.scribeforge');
        final b = normalizeStorePath('C:/Books/Scribe.scribeforge');
        expect(a, b);
      },
    );
  });

  group('defaultProjectTitle', () {
    test('strips the .scribeforge suffix from the directory name', () {
      expect(defaultProjectTitle('/books/論語.scribeforge'), '論語');
      expect(defaultProjectTitle('/books/論語.scribeforge/'), '論語');
    });

    test('keeps a name without the suffix intact', () {
      expect(defaultProjectTitle('/books/custom-store'), 'custom-store');
    });

    test('preserves the title case even though paths fold case on Windows', () {
      // The title is display text. Folding it with the path would render
      // "Book A.scribeforge" as "book a" on Windows only.
      expect(defaultProjectTitle('/books/Book A.scribeforge'), 'Book A');
      expect(defaultProjectTitle(r'C:\Books\Book A.scribeforge'), 'Book A');
    });
  });

  group('RecentProject', () {
    test('reports a project present only when the database exists', () {
      final project = RecentProject(
        storePath: makeProject('A.scribeforge').path,
        title: 'A',
      );
      expect(project.existsOnDisk(), isTrue);

      // A directory with the right name but no database is not a project:
      // the user may have archived the store elsewhere.
      final husk = Directory('${temporary.path}/husk.scribeforge')
        ..createSync();
      expect(
        RecentProject(storePath: husk.path, title: 'husk').existsOnDisk(),
        isFalse,
      );
    });

    test('reports a deleted project as missing', () {
      final path = makeProject('gone.scribeforge').path;
      Directory(path).deleteSync(recursive: true);
      expect(
        RecentProject(storePath: path, title: 'gone').existsOnDisk(),
        isFalse,
      );
    });

    test('round-trips through JSON', () {
      final project = RecentProject(
        storePath: '/books/A.scribeforge',
        title: 'Book A',
        lastOpened: DateTime.utc(2026, 12, 6, 10, 30),
        sourcePath: '/books/A.pdf',
      );
      final restored = RecentProject.tryFromJson(project.toJson())!;
      expect(restored.storePath, project.storePath);
      expect(restored.title, 'Book A');
      expect(restored.lastOpened!.toUtc(), project.lastOpened);
      expect(restored.sourcePath, '/books/A.pdf');
    });

    test('drops a malformed entry instead of producing a broken row', () {
      expect(RecentProject.tryFromJson(null), isNull);
      expect(RecentProject.tryFromJson(<String, Object?>{}), isNull);
      expect(
        RecentProject.tryFromJson(<String, Object?>{'store_path': '   '}),
        isNull,
      );
      expect(RecentProject.tryFromJson('not a map'), isNull);
    });

    test('falls back to the directory name when the title is blank', () {
      final parsed = RecentProject.tryFromJson(<String, Object?>{
        'store_path': '/books/無題.scribeforge',
        'title': '  ',
      })!;
      expect(parsed.title, '無題');
    });
  });

  group('RecentProjects ordering', () {
    RecentProject project(String name) =>
        RecentProject(storePath: '/books/$name.scribeforge', title: name);

    test('upsert puts the newest first', () {
      var recent = RecentProjects.empty.upsert(project('A'));
      recent = recent.upsert(project('B'));
      expect(recent.entries.map((e) => e.title), <String>['B', 'A']);
    });

    test('reopening a project promotes it instead of duplicating it', () {
      var recent = RecentProjects.empty
          .upsert(project('A'))
          .upsert(project('B'))
          .upsert(project('C'));
      recent = recent.upsert(project('A').copyWith(title: 'A again'));

      expect(recent.length, 3);
      expect(recent.entries.first.title, 'A again');
      expect(recent.entries.map((e) => e.title), <String>['A again', 'C', 'B']);
    });

    test('a trailing-slash variant of the same path is not a second entry', () {
      var recent = RecentProjects.empty.upsert(project('A'));
      recent = recent.upsert(
        RecentProject(storePath: '/books/A.scribeforge/', title: 'A dup'),
      );
      expect(recent.length, 1);
      expect(recent.entries.single.title, 'A dup');
    });

    test('never exceeds its capacity', () {
      var recent = const RecentProjects(<RecentProject>[], capacity: 3);
      for (final name in <String>['A', 'B', 'C', 'D', 'E']) {
        recent = recent.upsert(project(name));
      }
      expect(recent.length, 3);
      expect(recent.entries.map((e) => e.title), <String>['E', 'D', 'C']);
    });

    test('remove drops exactly the requested path', () {
      final recent = RecentProjects.empty
          .upsert(project('A'))
          .upsert(project('B'))
          .remove('/books/A.scribeforge/');
      expect(recent.entries.map((e) => e.title), <String>['B']);
    });
  });

  group('RecentProjects persistence', () {
    test('round-trips a list and de-duplicates on read', () {
      final recent = RecentProjects.empty
          .upsert(
            RecentProject(
              storePath: '/books/A.scribeforge',
              title: 'A',
              lastOpened: DateTime.utc(2026, 12, 6),
            ),
          )
          .upsert(RecentProject(storePath: '/books/B.scribeforge', title: 'B'));

      final restored = RecentProjects.fromJson(recent.toJson());
      expect(restored.entries.map((e) => e.title), <String>['B', 'A']);
      expect(
        restored.entries.last.lastOpened?.toUtc(),
        DateTime.utc(2026, 12, 6),
      );
    });

    test('keeps the first occurrence when the stored list has duplicates', () {
      final restored = RecentProjects.fromJson(<Object?>[
        <String, Object?>{
          'store_path': '/books/A.scribeforge',
          'title': 'newer',
        },
        <String, Object?>{
          'store_path': '/books/A.scribeforge/',
          'title': 'older',
        },
      ]);
      expect(restored.length, 1);
      expect(restored.entries.single.title, 'newer');
    });

    test('tolerates junk without throwing', () {
      expect(RecentProjects.fromJson(null).isEmpty, isTrue);
      expect(RecentProjects.fromJson('nonsense').isEmpty, isTrue);
      expect(
        RecentProjects.fromJson(<Object?>[
          <String, Object?>{
            'store_path': '/books/ok.scribeforge',
            'title': 'ok',
          },
          null,
          42,
          <String, Object?>{'nope': 1},
        ]).entries.map((e) => e.title),
        <String>['ok'],
      );
    });
  });

  group('RecentProjects availability', () {
    test('statuses mark missing projects without deleting them', () {
      final live = makeProject('live.scribeforge');
      final vanished = makeProject('vanished.scribeforge');
      var recent = RecentProjects.empty
          .upsert(RecentProject(storePath: live.path, title: 'live'))
          .upsert(RecentProject(storePath: vanished.path, title: 'vanished'));

      Directory(vanished.path).deleteSync(recursive: true);

      final statuses = recent.statuses();
      expect(
        statuses.firstWhere((s) => s.project.title == 'live').available,
        isTrue,
      );
      final missing = statuses.firstWhere((s) => s.project.title == 'vanished');
      expect(missing.available, isFalse);
      expect(missing.unavailableReason, contains('vanished.scribeforge'));
      // The entry is still remembered, so reconnecting a drive restores it.
      expect(recent.length, 2);

      expect(recent.withoutMissing().entries.map((e) => e.title), <String>[
        'live',
      ]);
    });
  });
}

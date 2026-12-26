import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/services/cli_runner.dart';

void main() {
  group('Commercial themed export CLI arguments', () {
    test('omits --theme when theme is null or default', () {
      final argsNull = ScribeForgeCli.exportArguments(
        storePath: '/tmp/book.scribeforge',
        outputPath: '/tmp/book.epub',
        title: 'Test Book',
        language: 'zh',
      );
      final argsDefault = ScribeForgeCli.exportArguments(
        storePath: '/tmp/book.scribeforge',
        outputPath: '/tmp/book.epub',
        title: 'Test Book',
        language: 'zh',
        theme: 'default',
      );

      expect(argsNull, isNot(contains('--theme')));
      expect(argsDefault, isNot(contains('--theme')));
    });

    test('passes --theme for commercial EPUB 3 and HTML5 themes', () {
      final args = ScribeForgeCli.exportArguments(
        storePath: '/tmp/book.scribeforge',
        outputPath: '/tmp/book.html',
        title: '古籍测试集',
        language: 'zh',
        author: '李白',
        theme: 'classic-cjk-vertical',
      );

      expect(args, <String>[
        'export',
        '--store',
        '/tmp/book.scribeforge',
        '--out',
        '/tmp/book.html',
        '--language',
        'zh',
        '--title',
        '古籍测试集',
        '--author',
        '李白',
        '--theme',
        'classic-cjk-vertical',
      ]);
    });
  });
}

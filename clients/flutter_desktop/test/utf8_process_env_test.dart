import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/services/utf8_process_env.dart';

void main() {
  group('buildUtf8ProcessEnvironment', () {
    test('enforces PYTHONUTF8=1 and PYTHONIOENCODING=utf-8:replace', () {
      final env = buildUtf8ProcessEnvironment(
        baseEnvironment: const <String, String>{
          'PATH': r'C:\Windows\System32',
          'PYTHONIOENCODING': 'gbk',
          'CUSTOM_VAR': 'keep',
        },
        operatingSystem: 'windows',
      );

      expect(env['PYTHONUTF8'], '1');
      expect(env['PYTHONIOENCODING'], 'utf-8:replace');
      expect(env['PATH'], r'C:\Windows\System32');
      expect(env['CUSTOM_VAR'], 'keep');
    });

    test('applies extra overrides without mutating baseEnvironment', () {
      final base = <String, String>{'EXISTING': '1'};
      final env = buildUtf8ProcessEnvironment(
        baseEnvironment: base,
        extra: const <String, String>{
          'HF_ENDPOINT': 'https://hf-mirror.com',
          'EXISTING': '2',
        },
        operatingSystem: 'macos',
      );

      expect(base['EXISTING'], '1');
      expect(base.containsKey('PYTHONUTF8'), isFalse);
      expect(env['EXISTING'], '2');
      expect(env['HF_ENDPOINT'], 'https://hf-mirror.com');
      expect(env['PYTHONUTF8'], '1');
      expect(env['LC_ALL'], 'C.UTF-8');
    });
  });

  group('Utf8ProcessCodec', () {
    test('decodes valid multi-byte CJK UTF-8 streams without corruption', () {
      const text = '1955年，在复核队列中核对《古籍整理规范》——第十二章·附注';
      final bytes = utf8.encode(text);
      final decoded = Utf8ProcessCodec.decodeBytes(bytes);
      expect(decoded, text);
      expect(Utf8ProcessCodec.containsMojibakeReplacement(decoded), isFalse);
      expect(Utf8ProcessCodec.replacementCount(decoded), 0);
    });

    test('detects malformed legacy GBK bytes via replacement count', () {
      const gbkBytes = <int>[0x31, 0x39, 0x35, 0x35, 0xB8, 0xB4, 0xBA, 0xCB];
      final decoded = Utf8ProcessCodec.decodeBytes(gbkBytes);
      expect(decoded.startsWith('1955'), isTrue);
      expect(Utf8ProcessCodec.containsMojibakeReplacement(decoded), isTrue);
      expect(Utf8ProcessCodec.replacementCount(decoded), greaterThan(0));
    });
  });
}

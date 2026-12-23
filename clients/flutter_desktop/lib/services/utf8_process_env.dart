import 'dart:convert';
import 'dart:io';

/// Environment variables that force Python subprocesses (CLI, venv pip, OCR
/// workers, and frozen PyInstaller backends) to emit UTF-8 on stdout/stderr
/// even on Windows systems whose legacy ANSI/OEM codepage is GBK/CP936.
const Map<String, String> kUtf8ProcessOverrides = <String, String>{
  'PYTHONUTF8': '1',
  'PYTHONIOENCODING': 'utf-8:replace',
};

/// Builds a child-process environment map that inherits [baseEnvironment] (or
/// [Platform.environment] when omitted) and guarantees UTF-8 stdio for Python
/// child processes.
Map<String, String> buildUtf8ProcessEnvironment({
  Map<String, String>? baseEnvironment,
  Map<String, String>? extra,
  String? operatingSystem,
}) {
  final env = Map<String, String>.from(baseEnvironment ?? Platform.environment);
  env.addAll(kUtf8ProcessOverrides);
  final os = operatingSystem ?? Platform.operatingSystem;
  if (os != 'windows') {
    env.putIfAbsent('LC_ALL', () => 'C.UTF-8');
    env.putIfAbsent('LANG', () => 'C.UTF-8');
  }
  if (extra != null && extra.isNotEmpty) {
    env.addAll(extra);
  }
  return env;
}

/// Decodes raw bytes from a child process as UTF-8 with graceful replacement
/// for malformed sequences, and provides a lightweight diagnostic detector so
/// tests and health checks can catch legacy codepage corruption immediately.
abstract final class Utf8ProcessCodec {
  static const Utf8Decoder decoder = Utf8Decoder(allowMalformed: true);

  /// Unicode Replacement Character (`U+FFFD`) emitted when non-UTF-8 bytes
  /// (such as Windows CP936/GBK) are fed to a UTF-8 decoder.
  static const String replacementChar = '\uFFFD';

  static String decodeBytes(List<int> bytes) => decoder.convert(bytes);

  /// Returns `true` when [text] contains replacement characters indicating a
  /// mismatched child-process encoding boundary.
  static bool containsMojibakeReplacement(String text) =>
      text.contains(replacementChar);

  /// Counts the number of replacement characters present in [text].
  static int replacementCount(String text) {
    var count = 0;
    for (var i = 0; i < text.length; i++) {
      if (text.codeUnitAt(i) == 0xFFFD) {
        count++;
      }
    }
    return count;
  }
}

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import '../models/recent_projects.dart';
import '../models/runtime_location.dart';
import 'settings_file_lock.dart';

/// Outcome of a single settings save attempt.
///
/// Saves never throw for I/O problems: the UI decides how to present
/// [error] and keeps the user's input so the save can be retried.
class SettingsSaveResult {
  const SettingsSaveResult._({required this.ok, this.error});

  factory SettingsSaveResult.ok() => const SettingsSaveResult._(ok: true);

  factory SettingsSaveResult.failure(String error) =>
      SettingsSaveResult._(ok: false, error: error);

  final bool ok;
  final String? error;
}

/// A `settings.json` that existed but could not be parsed.
///
/// The original bytes are preserved in [backupPath]; the app continues with
/// default settings instead of silently discarding user configuration.
class SettingsCorruption {
  const SettingsCorruption({
    required this.backupPath,
    required this.detectedAt,
    this.backedUp = true,
  });

  final String backupPath;
  final DateTime detectedAt;
  final bool backedUp;

  String get message => backedUp
      ? '配置文件 settings.json 已损坏，原始内容已备份为 '
            '$backupPath；本次启动使用默认设置。'
      : '配置文件 settings.json 已损坏，无法备份。原文件仍在 '
            '$backupPath；为防止数据丢失，保存已暂停，请检查权限并手动备份。';
}

typedef SettingsClock = DateTime Function();

/// Injects file reads for deterministic I/O failure tests.
typedef SettingsReadBytes = Future<List<int>> Function(File file);

/// Test hook for a failed quarantine operation.
typedef SettingsQuarantineHook = Future<void> Function(
  File source,
  File backup,
);

/// Called after the temporary file is flushed, before replacing the main file.
typedef SettingsWriteHook = Future<void> Function(
  File tmpFile,
  List<int> bytes,
);

class DesktopVlmSettings {
  const DesktopVlmSettings({
    this.enabled = false,
    this.endpoint = '',
    this.model = '',
    this.apiKeyEnvironmentVariable = '',
    this.timeoutSeconds = 120,
    this.allowRemote = false,
  });

  final bool enabled;
  final String endpoint;
  final String model;
  final String apiKeyEnvironmentVariable;
  final double timeoutSeconds;
  final bool allowRemote;

  bool get isConfigured =>
      endpoint.trim().isNotEmpty && model.trim().isNotEmpty;

  factory DesktopVlmSettings.fromJson(Object? value) {
    if (value is! Map) return const DesktopVlmSettings();
    final json = Map<String, dynamic>.from(value);
    final rawTimeout = json['timeout_seconds'];
    final timeout = rawTimeout is num && rawTimeout.isFinite && rawTimeout > 0
        ? rawTimeout.toDouble()
        : 120.0;
    return DesktopVlmSettings(
      enabled: json['enabled'] == true,
      endpoint: _stringValue(json['endpoint']),
      model: _stringValue(json['model']),
      apiKeyEnvironmentVariable: _stringValue(
        json['api_key_environment_variable'],
      ),
      timeoutSeconds: timeout,
      allowRemote: json['allow_remote'] == true,
    );
  }

  Map<String, Object?> toJson() => <String, Object?>{
    'enabled': enabled,
    'endpoint': endpoint.trim(),
    'model': model.trim(),
    'api_key_environment_variable': apiKeyEnvironmentVariable.trim(),
    'timeout_seconds': timeoutSeconds,
    'allow_remote': allowRemote,
  };

  static String _stringValue(Object? value) =>
      value is String ? value.trim() : '';
}

/// Single source of truth for the desktop app's persisted settings.
///
/// Persistence contract (issue #216/#218):
/// - Reads, quarantines, and updates use cooperative locks across processes
///   and isolates, plus a queue within each isolate.
/// - Every write is atomic: the new JSON is written to `settings.json.tmp`,
///   fsynced, then renamed over `settings.json`. A crash mid-write leaves
///   either the old file or the tmp file — never a torn main file.
/// - A corrupt main file is quarantined to `settings.corrupt-<stamp>.json`
///   and surfaced via [pendingCorruption] / [onCorruption] so the UI can
///   show a visible recovery notice instead of silently resetting.
class DesktopSettingsStore {
  DesktopSettingsStore({
    this.directory,
    this.clock,
    this.onCorruption,
    this.beforeRename,
    this.quarantineHook,
    this.readBytes,
    this.lockTimeout = const Duration(seconds: 5),
  });

  static const String defaultCliExecutable = 'scribeforge';
  static const String settingsFileName = 'settings.json';

  final Directory? directory;
  final SettingsClock? clock;
  final void Function(SettingsCorruption corruption)? onCorruption;
  final SettingsWriteHook? beforeRename;
  final SettingsQuarantineHook? quarantineHook;
  final SettingsReadBytes? readBytes;
  final Duration lockTimeout;

  // The in-isolate queue also prevents concurrent fcntl locks in this process:
  // POSIX record locks alone do not exclude another descriptor in the same PID.
  static final Map<String, Future<void>> _queues = <String, Future<void>>{};
  SettingsCorruption? _pendingCorruption;

  /// The most recent corruption detected while reading, if any. The UI
  /// reads this once at startup to show a recovery banner.
  SettingsCorruption? get pendingCorruption => _pendingCorruption;

  void clearPendingCorruption() {
    if (_pendingCorruption?.backedUp != false) _pendingCorruption = null;
  }

  Future<String> loadCliExecutable() async {
    final settings = await _enqueue(_readSettings);
    final value = settings['cli_executable'];
    if (value is String && value.trim().isNotEmpty) return value.trim();
    return defaultCliExecutable;
  }

  Future<SettingsSaveResult> saveCliExecutable(String executable) async {
    final value = executable.trim();
    if (value.isEmpty) {
      throw ArgumentError.value(executable, 'executable', 'must not be empty');
    }
    return update((settings) => settings['cli_executable'] = value);
  }

  /// Directory that holds `settings.json`; the managed backend venv lives
  /// beside it as `backend-venv`.
  Directory get settingsDirectory => directory ?? _defaultDirectory();

  Future<String> loadBackendPython() async {
    final settings = await _enqueue(_readSettings);
    final value = settings['backend_python'];
    return value is String ? value.trim() : '';
  }

  Future<SettingsSaveResult> saveBackendPython(String pythonExecutable) {
    return update(
      (settings) => settings['backend_python'] = pythonExecutable.trim(),
    );
  }

  Future<String> loadBackendSourcePath() async {
    final settings = await _enqueue(_readSettings);
    final value = settings['backend_source_path'];
    return value is String ? value.trim() : '';
  }

  Future<SettingsSaveResult> saveBackendSourcePath(String sourcePath) {
    return update(
      (settings) => settings['backend_source_path'] = sourcePath.trim(),
    );
  }

  /// Last successfully opened project store directory, if any remembered.
  Future<String?> loadLastProjectStore() async {
    final settings = await _enqueue(_readSettings);
    final value = settings['last_project_store'];
    return value is String && value.trim().isNotEmpty ? value.trim() : null;
  }

  /// Whether the first-run interactive beginner onboarding tour was completed
  /// or explicitly dismissed by the user.
  Future<bool> loadBeginnerTourCompleted() async {
    final settings = await _enqueue(_readSettings);
    return settings['beginner_tour_completed'] == true;
  }

  Future<SettingsSaveResult> saveBeginnerTourCompleted(bool completed) {
    return update((settings) {
      settings['beginner_tour_completed'] = completed;
    });
  }

  /// Remember [storePath] as the last opened project; an empty value clears
  /// the memory (used when the remembered store turns out to be gone).
  Future<SettingsSaveResult> saveLastProjectStore(String storePath) {
    final value = storePath.trim();
    return update((settings) {
      if (value.isEmpty) {
        settings.remove('last_project_store');
      } else {
        settings['last_project_store'] = value;
      }
    });
  }

  /// The project library: every store the user has opened, newest first.
  ///
  /// Kept separate from `last_project_store` so an older settings file still
  /// opens the book it remembered. [rememberProject] writes both, which keeps
  /// the two keys from disagreeing after an upgrade.
  Future<RecentProjects> loadRecentProjects() async {
    final settings = await _enqueue(_readSettings);
    return RecentProjects.fromJson(settings['recent_projects']);
  }

  /// Record [project] as the most recently opened project.
  ///
  /// Reopening an existing book promotes it rather than appending a duplicate,
  /// and the list is capped by [RecentProjects.defaultCapacity] so a long-lived
  /// installation cannot grow `settings.json` without bound.
  Future<SettingsSaveResult> rememberProject(RecentProject project) async {
    return update((settings) {
      final recent = RecentProjects.fromJson(settings['recent_projects'])
          .upsert(project);
      settings['recent_projects'] = recent.toJson();
      settings['last_project_store'] = project.storePath;
    });
  }

  /// Forget one project. The last-project pointer follows only when it named
  /// the same directory, so removing an old entry cannot hijack "resume".
  Future<SettingsSaveResult> forgetProject(String storePath) async {
    return update((settings) {
      final recent = RecentProjects.fromJson(settings['recent_projects'])
          .remove(storePath);
      if (recent.isEmpty) {
        settings.remove('recent_projects');
      } else {
        settings['recent_projects'] = recent.toJson();
      }
      final last = settings['last_project_store'];
      if (last is String && RecentProject.samePath(last, storePath)) {
        settings.remove('last_project_store');
      }
    });
  }

  /// Replace the whole library, used when pruning entries whose store is gone.
  Future<SettingsSaveResult> saveRecentProjects(RecentProjects recent) async {
    return update((settings) {
      if (recent.isEmpty) {
        settings.remove('recent_projects');
      } else {
        settings['recent_projects'] = recent.toJson();
      }
    });
  }

  Future<RuntimeLocationPreferences> loadRuntimeLocations() async {
    final settings = await _enqueue(_readSettings);
    return RuntimeLocationPreferences.fromJson(settings['runtime_locations']);
  }

  Future<SettingsSaveResult> activateRuntimeLocation({
    required RuntimeLocation expected,
    required RuntimeLocation next,
  }) => update((settings) {
    final saved = RuntimeLocationPreferences.fromJson(
      settings['runtime_locations'],
    );
    if (saved.active != expected) {
      throw StateError('运行目录设置已变更，请重新打开位置设置。');
    }
    settings['runtime_locations'] = saved.activate(next).toJson();
  });

  Future<DesktopVlmSettings> loadVlmSettings() async {
    final settings = await _enqueue(_readSettings);
    return DesktopVlmSettings.fromJson(settings['vlm_settings']);
  }

  Future<SettingsSaveResult> saveVlmSettings(
    DesktopVlmSettings settings,
  ) async {
    if (!settings.timeoutSeconds.isFinite || settings.timeoutSeconds <= 0) {
      throw ArgumentError.value(
        settings.timeoutSeconds,
        'timeoutSeconds',
        'must be finite and greater than zero',
      );
    }
    if (settings.enabled && !settings.isConfigured) {
      throw ArgumentError(
        'VLM review requires both an endpoint and a model when enabled.',
      );
    }
    return update(
      (allSettings) => allSettings['vlm_settings'] = settings.toJson(),
    );
  }

  /// Serialized read-modify-write. [mutation] receives the current settings
  /// map (already queued behind any pending write) and may change it in
  /// place. I/O failures are reported as a failed [SettingsSaveResult]
  /// instead of throwing, so callers can keep the user's input and retry.
  Future<SettingsSaveResult> update(
    void Function(Map<String, dynamic> settings) mutation,
  ) async {
    try {
      return await _enqueue(() async {
        final current = await _readSettings();
        if (_pendingCorruption != null && !_pendingCorruption!.backedUp) {
          throw StateError(_pendingCorruption!.message);
        }
        mutation(current);
        await _writeSettingsAtomic(current);
        return SettingsSaveResult.ok();
      });
    } on Object catch (error) {
      return SettingsSaveResult.failure('$error');
    }
  }

  Future<T> _enqueue<T>(Future<T> Function() task) async {
    // Resolve aliases before selecting the in-isolate queue, so two paths to
    // the same directory cannot bypass POSIX per-process lock semantics.
    await settingsDirectory.create(recursive: true);
    final canonical = Directory(await settingsDirectory.resolveSymbolicLinks());
    final key = canonical.path;
    final previous = _queues[key] ?? Future<void>.value();
    final result = previous.then(
      (_) => SettingsFileLock(timeout: lockTimeout).protect(canonical, task),
    );
    final tail = result.then<void>(
      (_) {},
      onError: (Object _, StackTrace __) {},
    );
    _queues[key] = tail;
    unawaited(
      tail.then((_) {
        if (identical(_queues[key], tail)) _queues.remove(key);
      }),
    );
    return result;
  }

  Future<Map<String, dynamic>> _readSettings() async {
    final file = _settingsFile;
    late final List<int> bytes;
    try {
      bytes = await (readBytes?.call(file) ?? file.readAsBytes());
    } on FileSystemException catch (error) {
      // Only a genuine missing path is an empty configuration. Permission and
      // device errors must propagate so neither reads nor writes reset data.
      final code = error.osError?.errorCode;
      if (code == 2 || (Platform.isWindows && code == 3)) {
        if (_pendingCorruption?.backedUp == false) _pendingCorruption = null;
        return <String, dynamic>{};
      }
      rethrow;
    }
    try {
      final decoded = jsonDecode(utf8.decode(bytes));
      if (decoded is Map) {
        final settings = Map<String, dynamic>.from(decoded);
        if (_pendingCorruption?.backedUp == false) _pendingCorruption = null;
        return settings;
      }
      throw const FormatException('settings.json must contain a JSON object');
    } on FormatException {
      await _quarantineCorruptFile(file);
      return <String, dynamic>{};
    }
  }

  Future<void> _quarantineCorruptFile(File file) async {
    final now = (clock ?? DateTime.now)();
    final prefix =
        '${file.parent.path}${Platform.pathSeparator}'
        'settings.corrupt-${now.microsecondsSinceEpoch}';
    var backup = File('$prefix.json');
    var suffix = 0;
    while (await backup.exists()) {
      backup = File('$prefix-${++suffix}.json');
    }
    var backedUp = false;
    try {
      if (quarantineHook != null) {
        await quarantineHook!(file, backup);
      } else {
        // Rename preserves the original bytes; do not delete the original
        // as a fallback if the backup cannot be created.
        await file.rename(backup.path);
      }
      backedUp = true;
    } on FileSystemException {
      // Keep the original in place and prevent a subsequent atomic write
      // from replacing the only remaining copy.
    }
    final corruption = SettingsCorruption(
      backupPath: backedUp ? backup.path : file.path,
      detectedAt: now,
      backedUp: backedUp,
    );
    _pendingCorruption = corruption;
    try {
      onCorruption?.call(corruption);
    } on Object {
      // A faulty listener must not break settings reads.
    }
  }

  Future<void> _writeSettingsAtomic(Map<String, dynamic> settings) async {
    final file = _settingsFile;
    await file.parent.create(recursive: true);
    final tmp = File('${file.path}.tmp');
    final bytes = utf8.encode(jsonEncode(settings));
    final raf = await tmp.open(mode: FileMode.write);
    try {
      await raf.writeFrom(bytes);
      // fsync: after the rename below, readers must never see a torn file.
      await raf.flush();
    } finally {
      await raf.close();
    }
    await beforeRename?.call(tmp, bytes);
    await tmp.rename(file.path);
  }

  File get _settingsFile {
    final directory = settingsDirectory;
    return File('${directory.path}${Platform.pathSeparator}$settingsFileName');
  }

  Directory _defaultDirectory() {
    final env = Platform.environment;
    final home = env['USERPROFILE'] ?? env['HOME'] ?? Directory.current.path;
    if (Platform.isWindows) {
      final appData = env['APPDATA'];
      final base = appData == null || appData.isEmpty
          ? '$home${Platform.pathSeparator}AppData${Platform.pathSeparator}Roaming'
          : appData;
      return Directory('$base${Platform.pathSeparator}ScribeForge');
    }
    if (Platform.isMacOS) {
      return Directory(
        '$home${Platform.pathSeparator}Library${Platform.pathSeparator}Application Support${Platform.pathSeparator}ScribeForge',
      );
    }
    final xdg = env['XDG_CONFIG_HOME'];
    final base = xdg != null && xdg.startsWith('/')
        ? xdg
        : '$home${Platform.pathSeparator}.config';
    return Directory('$base${Platform.pathSeparator}scribeforge');
  }
}

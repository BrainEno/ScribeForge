import 'dart:convert';

import '../models/onboarding_wizard.dart';
import 'cli_executor.dart';

/// Parsed payload from `scribeforge runtime-mirrors --json`.
class MirrorCatalogSnapshot {
  const MirrorCatalogSnapshot({
    required this.active,
    required this.presets,
    required this.environmentOverrides,
  });

  final MirrorPresetInfo active;
  final List<MirrorPresetInfo> presets;
  final Map<String, String> environmentOverrides;

  factory MirrorCatalogSnapshot.fromJson(Map<String, dynamic> json) {
    final activeRaw = json['active'];
    final activeMap = activeRaw is Map
        ? activeRaw.map((k, v) => MapEntry(k.toString(), v))
        : const <String, dynamic>{};
    final presetsRaw = json['presets'];
    final presetsList = presetsRaw is List
        ? presetsRaw
              .whereType<Map>()
              .map(
                (entry) => MirrorPresetInfo.fromJson(
                  entry.map((k, v) => MapEntry(k.toString(), v)),
                ),
              )
              .toList(growable: false)
        : const <MirrorPresetInfo>[];
    final envRaw = json['env'];
    final envMap = envRaw is Map
        ? envRaw.map((k, v) => MapEntry(k.toString(), v.toString()))
        : const <String, String>{};
    return MirrorCatalogSnapshot(
      active: MirrorPresetInfo.fromJson(activeMap),
      presets: presetsList,
      environmentOverrides: envMap,
    );
  }
}

/// Service bridging the Flutter desktop onboarding UI with Python's
/// `runtime-advisor` and `runtime-mirrors` CLI subcommands.
class MirrorAndGpuAdvisorService {
  MirrorAndGpuAdvisorService({
    required ScribeForgeCliExecutor executor,
    this.executable = 'scribeforge',
  }) : _executor = executor;

  final ScribeForgeCliExecutor _executor;
  final String executable;

  Future<(int, String, String)> _invoke(List<String> args) async {
    final out = StringBuffer();
    final err = StringBuffer();
    final code = await _executor.run(
      executable: executable,
      arguments: args,
      onOutput: out.write,
      onError: err.write,
    );
    return (code, out.toString(), err.toString());
  }

  /// Run `scribeforge runtime-advisor --json` and parse hardware recommendations.
  Future<RuntimeAdvisorReport> fetchHardwareAdvice({
    String? runtimeRoot,
  }) async {
    final args = <String>[
      'runtime-advisor',
      if (runtimeRoot != null && runtimeRoot.trim().isNotEmpty) ...[
        '--runtime-root',
        runtimeRoot.trim(),
      ],
      '--json',
    ];
    final (code, stdout, stderr) = await _invoke(args);
    if (code != 0) {
      throw StateError(
        stderr.trim().isNotEmpty
            ? stderr.trim()
            : 'runtime-advisor exited with code $code',
      );
    }
    final decoded = _decodeJsonObject(stdout);
    return RuntimeAdvisorReport.fromJson(decoded);
  }

  /// List available mirror presets and the currently active configuration.
  Future<MirrorCatalogSnapshot> fetchMirrors({String? runtimeRoot}) async {
    final args = <String>[
      'runtime-mirrors',
      if (runtimeRoot != null && runtimeRoot.trim().isNotEmpty) ...[
        '--runtime-root',
        runtimeRoot.trim(),
      ],
      '--json',
    ];
    final (code, stdout, stderr) = await _invoke(args);
    if (code != 0) {
      throw StateError(
        stderr.trim().isNotEmpty
            ? stderr.trim()
            : 'runtime-mirrors exited with code $code',
      );
    }
    final decoded = _decodeJsonObject(stdout);
    return MirrorCatalogSnapshot.fromJson(decoded);
  }

  /// Persist a chosen mirror preset (or custom URLs) under [runtimeRoot].
  Future<MirrorPresetInfo> saveMirrorPreset({
    required String presetId,
    String? runtimeRoot,
    String? customPypiUrl,
    String? customHfEndpoint,
    bool enableModelScope = false,
  }) async {
    final args = <String>[
      'runtime-mirrors',
      if (runtimeRoot != null && runtimeRoot.trim().isNotEmpty) ...[
        '--runtime-root',
        runtimeRoot.trim(),
      ],
      '--preset',
      presetId,
      if (presetId == 'custom' &&
          customPypiUrl != null &&
          customPypiUrl.trim().isNotEmpty) ...[
        '--pypi-url',
        customPypiUrl.trim(),
      ],
      if (presetId == 'custom' &&
          customHfEndpoint != null &&
          customHfEndpoint.trim().isNotEmpty) ...[
        '--hf-endpoint',
        customHfEndpoint.trim(),
      ],
      if (presetId == 'custom' && enableModelScope) ...[
        '--modelscope-endpoint',
        'https://modelscope.cn',
      ],
      '--json',
    ];
    final (code, stdout, stderr) = await _invoke(args);
    if (code != 0) {
      throw StateError(
        stderr.trim().isNotEmpty
            ? stderr.trim()
            : 'Failed to save mirror preset ($presetId)',
      );
    }
    final decoded = _decodeJsonObject(stdout);
    final activeRaw = decoded['active'];
    if (activeRaw is Map) {
      return MirrorPresetInfo.fromJson(
        activeRaw.map((k, v) => MapEntry(k.toString(), v)),
      );
    }
    throw const FormatException(
      'Missing "active" mirror payload in CLI output',
    );
  }

  /// Inspect a local offline OCR model directory without modifying disk state.
  Future<OfflineModelBundleInfo> inspectOfflineBundle(String bundlePath) async {
    final args = <String>[
      'runtime-mirrors',
      '--inspect-bundle',
      bundlePath.trim(),
      '--json',
    ];
    final (_, stdout, stderr) = await _invoke(args);
    if (stdout.trim().isEmpty) {
      throw StateError(
        stderr.trim().isNotEmpty
            ? stderr.trim()
            : 'Offline bundle inspection returned no data',
      );
    }
    final decoded = _decodeJsonObject(stdout);
    return OfflineModelBundleInfo.fromJson(decoded);
  }

  /// Default built-in mirror presets used when offline or before first CLI probe.
  static List<MirrorPresetInfo> fallbackPresets() => const <MirrorPresetInfo>[
    MirrorPresetInfo(
      presetId: 'tsinghua',
      displayNameZh: '清华大学 TUNA 镜像（推荐国内用户）',
      displayNameEn: 'Tsinghua TUNA Mirror (Recommended in China)',
      region: 'CN',
      pypiIndexUrl: 'https://pypi.tuna.tsinghua.edu.cn/simple',
      pypiTrustedHost: 'pypi.tuna.tsinghua.edu.cn',
      hfEndpoint: 'https://hf-mirror.com',
      modelscopeEnabled: true,
      descriptionZh: '显著加速 PyTorch / Paddle / MinerU 依赖与模型下载。',
      descriptionEn: 'Fast mainland China mirror for PyPI and model hubs.',
    ),
    MirrorPresetInfo(
      presetId: 'aliyun',
      displayNameZh: '阿里云镜像',
      displayNameEn: 'Alibaba Cloud Mirror',
      region: 'CN',
      pypiIndexUrl: 'https://mirrors.aliyun.com/pypi/simple/',
      pypiTrustedHost: 'mirrors.aliyun.com',
      hfEndpoint: 'https://hf-mirror.com',
      modelscopeEnabled: true,
      descriptionZh: '多线 CDN 加速，适合家庭宽带与企业网络。',
      descriptionEn: 'Multi-carrier CDN mirror in mainland China.',
    ),
    MirrorPresetInfo(
      presetId: 'huawei',
      displayNameZh: '华为云镜像',
      displayNameEn: 'Huawei Cloud Mirror',
      region: 'CN',
      pypiIndexUrl: 'https://repo.huaweicloud.com/repository/pypi/simple',
      pypiTrustedHost: 'repo.huaweicloud.com',
      hfEndpoint: 'https://hf-mirror.com',
      modelscopeEnabled: true,
      descriptionZh: '稳定的国内云镜像备选。',
      descriptionEn: 'Reliable fallback mirror in China.',
    ),
    MirrorPresetInfo(
      presetId: 'official',
      displayNameZh: '官方源（PyPI + HuggingFace）',
      displayNameEn: 'Official Upstream (PyPI + HuggingFace)',
      region: 'GLOBAL',
      pypiIndexUrl: 'https://pypi.org/simple',
      pypiTrustedHost: 'pypi.org',
      hfEndpoint: 'https://huggingface.co',
      modelscopeEnabled: false,
      descriptionZh: '直连官方仓库，适合海外或已配置代理的环境。',
      descriptionEn: 'Direct connection to official upstream repositories.',
    ),
  ];

  static Map<String, dynamic> _decodeJsonObject(String raw) {
    final trimmed = raw.trim();
    if (trimmed.isEmpty) {
      throw const FormatException('Empty JSON response from backend');
    }
    final dynamic parsed = jsonDecode(trimmed);
    if (parsed is Map<String, dynamic>) {
      return parsed;
    }
    if (parsed is Map) {
      return parsed.map((k, v) => MapEntry(k.toString(), v));
    }
    throw const FormatException('Expected a JSON object from backend');
  }
}

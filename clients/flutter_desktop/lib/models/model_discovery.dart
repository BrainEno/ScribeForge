/// Parsing for `scribeforge runtime-discover-models --json` and the managed
/// model block of `runtime-status --json`.
///
/// Model reuse is the difference between a five-minute first run and a
/// two-hour download. The client must therefore be honest about what was
/// found: only a directory the CLI would accept for `--model-location` is
/// offered as a one-click reuse, while a Hugging Face cache is reported as
/// "already downloaded, still has to be materialised".
library;

import 'dart:convert';

import 'runtime_status.dart';

/// One directory (or cache) reported by model discovery.
class ModelCandidate {
  const ModelCandidate({
    required this.root,
    required this.kind,
    required this.sources,
    required this.reusable,
    required this.backends,
    this.mineruPresent = false,
    this.paddlePresent = false,
    this.paddleVerified = false,
    this.modelBytes = 0,
    this.problems = const <String>[],
    this.huggingfaceRepositories = const <String>[],
  });

  final String root;

  /// `managed`, `unverified`, `partial`, or `huggingface-cache`.
  final String kind;

  /// Where the finding came from, e.g. `explicit`, `runtime-layout`.
  final List<String> sources;

  /// True only when the CLI would accept this directory for
  /// `--model-location` (full locked layout, Paddle weights hash-verified).
  final bool reusable;

  /// Backend names whose models are present (`mineru`, `paddleocr`).
  final List<String> backends;

  final bool mineruPresent;
  final bool paddlePresent;
  final bool paddleVerified;
  final int modelBytes;

  /// Human-readable reasons the directory cannot be reused yet.
  final List<String> problems;

  /// For Hugging Face caches: pinned repositories already downloaded.
  final List<String> huggingfaceRepositories;

  bool get isHuggingfaceCache => kind == 'huggingface-cache';

  /// Short backend label used in the UI, e.g. `MinerU + PaddleOCR`.
  String get backendLabel => <String>[
    if (mineruPresent) 'MinerU',
    if (paddlePresent) 'PaddleOCR',
  ].join(' + ');

  String get sizeLabel => formatBytes(modelBytes);

  factory ModelCandidate.fromMap(Map<String, dynamic> json) {
    List<String> strings(Object? value) => value is List
        ? List<String>.unmodifiable(value.whereType<String>())
        : const <String>[];
    int number(Object? value) => value is num ? value.toInt() : 0;
    final root = json['root'];
    if (root is! String || root.isEmpty) {
      throw const FormatException('Model candidate is missing its root path.');
    }
    return ModelCandidate(
      root: root,
      kind: json['kind'] is String ? json['kind'] as String : 'unknown',
      sources: strings(json['sources']),
      reusable: json['reusable'] == true,
      backends: strings(json['backends']),
      mineruPresent: json['mineru_present'] == true,
      paddlePresent: json['paddle_present'] == true,
      paddleVerified: json['paddle_verified'] == true,
      modelBytes: number(json['model_bytes']),
      problems: strings(json['problems']),
      huggingfaceRepositories: strings(json['huggingface_repositories']),
    );
  }
}

/// Result of one discovery run.
class ModelDiscoveryReport {
  const ModelDiscoveryReport({
    required this.searchedRoots,
    required this.candidates,
    this.skipped = const <String>[],
  });

  final List<String> searchedRoots;
  final List<ModelCandidate> candidates;
  final List<String> skipped;

  /// The best one-click reuse target, if discovery found one.
  ModelCandidate? get bestReusable {
    for (final candidate in candidates) {
      if (candidate.reusable) return candidate;
    }
    return null;
  }

  bool get hasReusable => bestReusable != null;

  factory ModelDiscoveryReport.fromJsonText(String source) {
    final decoded = jsonDecode(source);
    if (decoded is! Map) {
      throw const FormatException('Model discovery must be a JSON object.');
    }
    final json = Map<String, dynamic>.from(decoded);
    if (json['schema_version'] != 1) {
      throw const FormatException('Unsupported model discovery schema.');
    }
    final candidates = json['candidates'];
    final searched = json['searched_roots'];
    final skipped = json['skipped'];
    return ModelDiscoveryReport(
      searchedRoots: searched is List
          ? List<String>.unmodifiable(searched.whereType<String>())
          : const <String>[],
      candidates: candidates is List
          ? List<ModelCandidate>.unmodifiable(
              candidates.whereType<Map>().map(
                (entry) =>
                    ModelCandidate.fromMap(Map<String, dynamic>.from(entry)),
              ),
            )
          : const <ModelCandidate>[],
      skipped: skipped is List
          ? List<String>.unmodifiable(skipped.whereType<String>())
          : const <String>[],
    );
  }
}

/// Managed-model block of `runtime-status --json` (added with the discovery
/// command; older CLI builds simply omit it).
class ManagedModelsStatus {
  const ManagedModelsStatus({
    required this.modelsRoot,
    required this.downloadedBackends,
    this.mineruPresent = false,
    this.mineruBytes = 0,
    this.paddlePresent = false,
    this.paddleVerified = false,
    this.paddleProblems = const <String>[],
    this.huggingfaceRepositories = const <String>[],
  });

  final String modelsRoot;

  /// Backends whose locked models already exist and passed integrity checks.
  final List<String> downloadedBackends;

  final bool mineruPresent;
  final int mineruBytes;
  final bool paddlePresent;
  final bool paddleVerified;
  final List<String> paddleProblems;
  final List<String> huggingfaceRepositories;

  bool get anyPresent => mineruPresent || paddlePresent;

  /// True when every core model is on disk: re-running setup will not
  /// download model weights again.
  bool get allCoreModelsPresent =>
      mineruPresent && paddlePresent && paddleVerified;

  bool downloaded(String backend) => switch (backend) {
    'mineru' => mineruPresent,
    'paddleocr' => paddleVerified,
    _ => false,
  };

  String get downloadedLabel => <String>[
    if (mineruPresent) 'MinerU',
    if (paddleVerified) 'PaddleOCR',
  ].join(' + ');

  factory ManagedModelsStatus.fromMap(Map<String, dynamic> json) {
    final mineru = json['mineru'] is Map
        ? Map<String, dynamic>.from(json['mineru'] as Map)
        : const <String, dynamic>{};
    final paddle = json['paddleocr'] is Map
        ? Map<String, dynamic>.from(json['paddleocr'] as Map)
        : const <String, dynamic>{};
    final huggingface = json['huggingface_cache'] is Map
        ? Map<String, dynamic>.from(json['huggingface_cache'] as Map)
        : const <String, dynamic>{};
    List<String> strings(Object? value) => value is List
        ? List<String>.unmodifiable(value.whereType<String>())
        : const <String>[];
    return ManagedModelsStatus(
      modelsRoot: json['models_root'] is String
          ? json['models_root'] as String
          : '',
      downloadedBackends: strings(json['downloaded_backends']),
      mineruPresent: mineru['present'] == true,
      mineruBytes: mineru['bytes'] is num
          ? (mineru['bytes'] as num).toInt()
          : 0,
      paddlePresent: paddle['present'] == true,
      paddleVerified: paddle['verified'] == true,
      paddleProblems: strings(paddle['problems']),
      huggingfaceRepositories: strings(huggingface['repositories']),
    );
  }
}

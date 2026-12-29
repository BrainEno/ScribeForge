import 'package:flutter/foundation.dart';

/// Detected GPU or hardware accelerator device reported by `runtime-advisor`.
@immutable
class GpuDeviceInfo {
  const GpuDeviceInfo({
    required this.name,
    required this.vendor,
    this.vramMb,
    this.driverVersion,
    this.cudaVersion,
  });

  final String name;
  final String vendor; // nvidia | apple | amd | intel | unknown
  final int? vramMb;
  final String? driverVersion;
  final String? cudaVersion;

  factory GpuDeviceInfo.fromJson(Map<String, dynamic> json) {
    return GpuDeviceInfo(
      name: (json['name'] as String?) ?? 'Unknown GPU',
      vendor: (json['vendor'] as String?) ?? 'unknown',
      vramMb: (json['vram_mb'] as num?)?.toInt(),
      driverVersion: json['driver_version'] as String?,
      cudaVersion: json['cuda_version'] as String?,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    'name': name,
    'vendor': vendor,
    'vram_mb': vramMb,
    'driver_version': driverVersion,
    'cuda_version': cudaVersion,
  };

  String get vramLabel {
    final mb = vramMb;
    if (mb == null || mb <= 0) return '共享显存 / 未知';
    final gb = mb / 1024.0;
    return '${gb.toStringAsFixed(gb >= 10 ? 0 : 1)} GB';
  }
}

/// Host hardware snapshot used during first-run setup.
@immutable
class HardwareSnapshot {
  const HardwareSnapshot({
    required this.osName,
    required this.arch,
    required this.cpuCores,
    required this.ramMb,
    required this.freeDiskMb,
    this.gpus = const <GpuDeviceInfo>[],
  });

  final String osName;
  final String arch;
  final int cpuCores;
  final int ramMb;
  final int freeDiskMb;
  final List<GpuDeviceInfo> gpus;

  factory HardwareSnapshot.fromJson(Map<String, dynamic> json) {
    final rawGpus = json['gpus'];
    final gpuList = rawGpus is List
        ? rawGpus
              .whereType<Map>()
              .map(
                (entry) => GpuDeviceInfo.fromJson(
                  entry.map((k, v) => MapEntry(k.toString(), v)),
                ),
              )
              .toList(growable: false)
        : const <GpuDeviceInfo>[];
    return HardwareSnapshot(
      osName: (json['os_name'] as String?) ?? 'unknown',
      arch: (json['arch'] as String?) ?? 'unknown',
      cpuCores: (json['cpu_cores'] as num?)?.toInt() ?? 1,
      ramMb: (json['ram_mb'] as num?)?.toInt() ?? 0,
      freeDiskMb: (json['free_disk_mb'] as num?)?.toInt() ?? 0,
      gpus: gpuList,
    );
  }

  double get ramGb => ramMb / 1024.0;
  double get freeDiskGb => freeDiskMb / 1024.0;
  bool get hasDedicatedGpu => gpus.any(
    (g) => g.vendor == 'nvidia' || g.vendor == 'amd' || g.vendor == 'apple',
  );
}

/// Actionable OCR acceleration recommendation from `runtime-advisor`.
@immutable
class AccelerationAdvice {
  const AccelerationAdvice({
    required this.backendMode,
    required this.tier,
    required this.recommendedEngines,
    required this.workerConcurrency,
    required this.batchSize,
    required this.minFreeDiskMb,
    required this.diskOk,
    required this.summaryZh,
    required this.summaryEn,
    this.warningsZh = const <String>[],
    this.warningsEn = const <String>[],
    this.installHintsZh = const <String>[],
    this.installHintsEn = const <String>[],
    this.estimatedWorkerRamMb = 4096,
    this.availableRamMb,
    this.blasThreadsPerWorker = 1,
  });

  final String backendMode; // cuda | mps | directml | cpu
  final String tier; // high | balanced | compact | cpu_fallback
  final List<String> recommendedEngines;
  final int workerConcurrency;
  final int batchSize;
  final int minFreeDiskMb;
  final bool diskOk;
  final String summaryZh;
  final String summaryEn;
  final List<String> warningsZh;
  final List<String> warningsEn;
  final List<String> installHintsZh;
  final List<String> installHintsEn;
  final int estimatedWorkerRamMb;
  final int? availableRamMb;
  final int blasThreadsPerWorker;

  factory AccelerationAdvice.fromJson(Map<String, dynamic> json) {
    List<String> stringList(String key) {
      final raw = json[key];
      if (raw is! List) return const <String>[];
      return raw.map((e) => e.toString()).toList(growable: false);
    }

    return AccelerationAdvice(
      backendMode: (json['backend_mode'] as String?) ?? 'cpu',
      tier: (json['tier'] as String?) ?? 'cpu_fallback',
      recommendedEngines: stringList('recommended_engines'),
      workerConcurrency: (json['worker_concurrency'] as num?)?.toInt() ?? 2,
      batchSize: (json['batch_size'] as num?)?.toInt() ?? 4,
      minFreeDiskMb: (json['min_free_disk_mb'] as num?)?.toInt() ?? 6144,
      diskOk: (json['disk_ok'] as bool?) ?? true,
      summaryZh: (json['summary_zh'] as String?) ?? '',
      summaryEn: (json['summary_en'] as String?) ?? '',
      warningsZh: stringList('warnings_zh'),
      warningsEn: stringList('warnings_en'),
      installHintsZh: stringList('install_hints_zh'),
      installHintsEn: stringList('install_hints_en'),
      estimatedWorkerRamMb:
          (json['estimated_worker_ram_mb'] as num?)?.toInt() ?? 4096,
      availableRamMb: (json['available_ram_mb'] as num?)?.toInt(),
      blasThreadsPerWorker:
          (json['blas_threads_per_worker'] as num?)?.toInt() ?? 1,
    );
  }

  String get backendBadgeLabel {
    switch (backendMode) {
      case 'cuda':
        return 'NVIDIA CUDA 加速';
      case 'mps':
        return 'Apple Silicon MPS 加速';
      case 'directml':
        return 'Windows DirectML 加速';
      default:
        return 'CPU 兼容模式';
    }
  }

  String get tierLabel {
    switch (tier) {
      case 'high':
        return '高性能（大部头扫描书推荐）';
      case 'balanced':
        return '均衡模式';
      case 'compact':
        return '轻量省显存模式';
      default:
        return '纯 CPU 模式（建议分批处理）';
    }
  }

  /// Rough estimate of minutes needed to OCR a book of [pageCount] pages.
  double estimateMinutesForPages(int pageCount) {
    if (pageCount <= 0) return 0;
    final double pagesPerMin;
    switch (backendMode) {
      case 'cuda':
        pagesPerMin = tier == 'high' ? 18.0 : 10.0;
      case 'mps':
        pagesPerMin = 12.0;
      case 'directml':
        pagesPerMin = 7.5;
      default:
        pagesPerMin = 2.5;
    }
    return pageCount / pagesPerMin;
  }
}

/// Combined response from `scribeforge runtime-advisor --json`.
@immutable
class RuntimeAdvisorReport {
  const RuntimeAdvisorReport({
    required this.hardware,
    required this.recommendation,
  });

  final HardwareSnapshot hardware;
  final AccelerationAdvice recommendation;

  factory RuntimeAdvisorReport.fromJson(Map<String, dynamic> json) {
    final hwRaw = json['hardware'];
    final recRaw = json['recommendation'];
    final hwMap = hwRaw is Map
        ? hwRaw.map((k, v) => MapEntry(k.toString(), v))
        : const <String, dynamic>{};
    final recMap = recRaw is Map
        ? recRaw.map((k, v) => MapEntry(k.toString(), v))
        : const <String, dynamic>{};
    return RuntimeAdvisorReport(
      hardware: HardwareSnapshot.fromJson(hwMap),
      recommendation: AccelerationAdvice.fromJson(recMap),
    );
  }
}

/// Named PyPI + Model Hub mirror preset.
@immutable
class MirrorPresetInfo {
  const MirrorPresetInfo({
    required this.presetId,
    required this.displayNameZh,
    required this.displayNameEn,
    required this.region,
    required this.pypiIndexUrl,
    required this.pypiTrustedHost,
    required this.hfEndpoint,
    required this.modelscopeEnabled,
    this.descriptionZh = '',
    this.descriptionEn = '',
  });

  final String presetId;
  final String displayNameZh;
  final String displayNameEn;
  final String region;
  final String pypiIndexUrl;
  final String pypiTrustedHost;
  final String hfEndpoint;
  final bool modelscopeEnabled;
  final String descriptionZh;
  final String descriptionEn;

  factory MirrorPresetInfo.fromJson(Map<String, dynamic> json) {
    return MirrorPresetInfo(
      presetId: (json['preset_id'] as String?) ?? 'tsinghua',
      displayNameZh: (json['display_name_zh'] as String?) ?? '',
      displayNameEn: (json['display_name_en'] as String?) ?? '',
      region: (json['region'] as String?) ?? 'CN',
      pypiIndexUrl: (json['pypi_index_url'] as String?) ?? '',
      pypiTrustedHost: (json['pypi_trusted_host'] as String?) ?? '',
      hfEndpoint: (json['hf_endpoint'] as String?) ?? '',
      modelscopeEnabled: (json['modelscope_enabled'] as bool?) ?? false,
      descriptionZh: (json['description_zh'] as String?) ?? '',
      descriptionEn: (json['description_en'] as String?) ?? '',
    );
  }

  bool get isMainlandChina => region.toUpperCase() == 'CN';
}

/// Result of inspecting a user-supplied offline OCR model folder.
@immutable
class OfflineModelBundleInfo {
  const OfflineModelBundleInfo({
    required this.bundlePath,
    required this.valid,
    this.detectedEngines = const <String>[],
    this.totalFiles = 0,
    this.totalBytes = 0,
    this.missingItems = const <String>[],
    this.notes = const <String>[],
  });

  final String bundlePath;
  final bool valid;
  final List<String> detectedEngines;
  final int totalFiles;
  final int totalBytes;
  final List<String> missingItems;
  final List<String> notes;

  factory OfflineModelBundleInfo.fromJson(Map<String, dynamic> json) {
    List<String> strList(String key) {
      final raw = json[key];
      if (raw is! List) return const <String>[];
      return raw.map((e) => e.toString()).toList(growable: false);
    }

    return OfflineModelBundleInfo(
      bundlePath: (json['bundle_path'] as String?) ?? '',
      valid: (json['valid'] as bool?) ?? false,
      detectedEngines: strList('detected_engines'),
      totalFiles: (json['total_files'] as num?)?.toInt() ?? 0,
      totalBytes: (json['total_bytes'] as num?)?.toInt() ?? 0,
      missingItems: strList('missing_items'),
      notes: strList('notes'),
    );
  }

  String get formattedSize {
    if (totalBytes <= 0) return '0 B';
    if (totalBytes < 1024 * 1024) {
      return '${(totalBytes / 1024).toStringAsFixed(1)} KB';
    }
    if (totalBytes < 1024 * 1024 * 1024) {
      return '${(totalBytes / (1024 * 1024)).toStringAsFixed(1)} MB';
    }
    return '${(totalBytes / (1024 * 1024 * 1024)).toStringAsFixed(2)} GB';
  }
}

/// Steps in the ScribeForge first-run onboarding wizard.
enum OnboardingStep {
  hardwareCheck,
  mirrorSelection,
  offlineModels,
  readyToInstall,
}

/// Immutable state snapshot for the first-run onboarding wizard.
@immutable
class OnboardingWizardState {
  const OnboardingWizardState({
    this.currentStep = OnboardingStep.hardwareCheck,
    this.loading = false,
    this.errorMessage,
    this.advisorReport,
    this.activeMirror,
    this.availableMirrors = const <MirrorPresetInfo>[],
    this.selectedMirrorId = 'tsinghua',
    this.customPypiUrl = '',
    this.customHfEndpoint = 'https://hf-mirror.com',
    this.offlineBundle,
    this.selectedPreprocessPreset = 'old-book',
  });

  final OnboardingStep currentStep;
  final bool loading;
  final String? errorMessage;
  final RuntimeAdvisorReport? advisorReport;
  final MirrorPresetInfo? activeMirror;
  final List<MirrorPresetInfo> availableMirrors;
  final String selectedMirrorId;
  final String customPypiUrl;
  final String customHfEndpoint;
  final OfflineModelBundleInfo? offlineBundle;
  final String selectedPreprocessPreset;

  int get stepIndex => OnboardingStep.values.indexOf(currentStep);
  int get totalSteps => OnboardingStep.values.length;
  bool get canGoBack => stepIndex > 0;
  bool get isLastStep => stepIndex == totalSteps - 1;

  bool get canProceed {
    if (loading) return false;
    if (currentStep == OnboardingStep.mirrorSelection &&
        selectedMirrorId == 'custom') {
      return customPypiUrl.trim().startsWith('https://');
    }
    return true;
  }

  OnboardingWizardState copyWith({
    OnboardingStep? currentStep,
    bool? loading,
    String? errorMessage,
    bool clearError = false,
    RuntimeAdvisorReport? advisorReport,
    MirrorPresetInfo? activeMirror,
    List<MirrorPresetInfo>? availableMirrors,
    String? selectedMirrorId,
    String? customPypiUrl,
    String? customHfEndpoint,
    OfflineModelBundleInfo? offlineBundle,
    bool clearOfflineBundle = false,
    String? selectedPreprocessPreset,
  }) {
    return OnboardingWizardState(
      currentStep: currentStep ?? this.currentStep,
      loading: loading ?? this.loading,
      errorMessage: clearError ? null : (errorMessage ?? this.errorMessage),
      advisorReport: advisorReport ?? this.advisorReport,
      activeMirror: activeMirror ?? this.activeMirror,
      availableMirrors: availableMirrors ?? this.availableMirrors,
      selectedMirrorId: selectedMirrorId ?? this.selectedMirrorId,
      customPypiUrl: customPypiUrl ?? this.customPypiUrl,
      customHfEndpoint: customHfEndpoint ?? this.customHfEndpoint,
      offlineBundle: clearOfflineBundle
          ? null
          : (offlineBundle ?? this.offlineBundle),
      selectedPreprocessPreset:
          selectedPreprocessPreset ?? this.selectedPreprocessPreset,
    );
  }
}

import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/screens/setup/first_run_onboarding_wizard.dart';
import 'package:scribeforge_desktop/services/cli_executor.dart';
import 'package:scribeforge_desktop/services/mirror_and_gpu_advisor.dart';
import 'package:scribeforge_desktop/theme/scribe_theme.dart';

class _FakeCliExecutor implements ScribeForgeCliExecutor {
  _FakeCliExecutor(this.responses);

  final Map<String, (int, String, String)> responses;
  final List<List<String>> recordedArgs = <List<String>>[];

  @override
  Future<int> run({
    required String executable,
    required List<String> arguments,
    required void Function(String chunk) onOutput,
    required void Function(String chunk) onError,
  }) async {
    recordedArgs.add(List<String>.of(arguments));
    final key = arguments.isNotEmpty ? arguments.first : '';
    final resp = responses[key] ?? (0, '{}', '');
    if (resp.$2.isNotEmpty) onOutput(resp.$2);
    if (resp.$3.isNotEmpty) onError(resp.$3);
    return resp.$1;
  }

  @override
  Future<void> cancel() async {}
}

Map<String, dynamic> _sampleAdvisorJson() => <String, dynamic>{
  'schema_version': 1,
  'hardware': <String, dynamic>{
    'os_name': 'windows',
    'arch': 'x86_64',
    'cpu_cores': 16,
    'ram_mb': 32768,
    'free_disk_mb': 102400,
    'gpus': <Map<String, dynamic>>[
      <String, dynamic>{
        'name': 'NVIDIA GeForce RTX 4070',
        'vendor': 'nvidia',
        'vram_mb': 12288,
        'driver_version': '560.70',
      },
    ],
  },
  'recommendation': <String, dynamic>{
    'backend_mode': 'cuda',
    'tier': 'high',
    'recommended_engines': <String>['mineru', 'paddleocr'],
    'worker_concurrency': 4,
    'batch_size': 16,
    'min_free_disk_mb': 6144,
    'disk_ok': true,
    'summary_zh': '检测到 RTX 4070（12 GB 显存），推荐启用 CUDA 加速模式。',
    'summary_en':
        'Detected RTX 4070 (12 GB VRAM); CUDA acceleration recommended.',
    'warnings_zh': <String>[],
    'warnings_en': <String>[],
    'install_hints_zh': <String>['保持 NVIDIA 驱动为最新版本'],
    'install_hints_en': <String>['Keep NVIDIA drivers up to date'],
  },
};

Map<String, dynamic> _sampleMirrorsJson() => <String, dynamic>{
  'schema_version': 1,
  'active': <String, dynamic>{
    'preset_id': 'tsinghua',
    'display_name_zh': '清华大学 TUNA 镜像（推荐国内用户）',
    'display_name_en': 'Tsinghua TUNA Mirror',
    'region': 'CN',
    'pypi_index_url': 'https://pypi.tuna.tsinghua.edu.cn/simple',
    'pypi_trusted_host': 'pypi.tuna.tsinghua.edu.cn',
    'hf_endpoint': 'https://hf-mirror.com',
    'modelscope_enabled': true,
    'description_zh': '教育网与公网高速镜像。',
  },
  'env': <String, String>{
    'PIP_INDEX_URL': 'https://pypi.tuna.tsinghua.edu.cn/simple',
    'HF_ENDPOINT': 'https://hf-mirror.com',
  },
  'presets': <Map<String, dynamic>>[
    <String, dynamic>{
      'preset_id': 'tsinghua',
      'display_name_zh': '清华大学 TUNA 镜像（推荐国内用户）',
      'display_name_en': 'Tsinghua TUNA Mirror',
      'region': 'CN',
      'pypi_index_url': 'https://pypi.tuna.tsinghua.edu.cn/simple',
      'pypi_trusted_host': 'pypi.tuna.tsinghua.edu.cn',
      'hf_endpoint': 'https://hf-mirror.com',
      'modelscope_enabled': true,
      'description_zh': '教育网与公网高速镜像。',
    },
    <String, dynamic>{
      'preset_id': 'aliyun',
      'display_name_zh': '阿里云镜像',
      'display_name_en': 'Alibaba Cloud Mirror',
      'region': 'CN',
      'pypi_index_url': 'https://mirrors.aliyun.com/pypi/simple/',
      'pypi_trusted_host': 'mirrors.aliyun.com',
      'hf_endpoint': 'https://hf-mirror.com',
      'modelscope_enabled': true,
      'description_zh': '多线 CDN 加速。',
    },
  ],
};

void main() {
  group('MirrorAndGpuAdvisorService', () {
    test('parses runtime-advisor and runtime-mirrors JSON cleanly', () async {
      final fake = _FakeCliExecutor(<String, (int, String, String)>{
        'runtime-advisor': (0, jsonEncode(_sampleAdvisorJson()), ''),
        'runtime-mirrors': (0, jsonEncode(_sampleMirrorsJson()), ''),
      });
      final service = MirrorAndGpuAdvisorService(executor: fake);

      final advice = await service.fetchHardwareAdvice();
      expect(advice.hardware.cpuCores, 16);
      expect(advice.hardware.hasDedicatedGpu, isTrue);
      expect(advice.recommendation.backendMode, 'cuda');
      expect(
        advice.recommendation.estimateMinutesForPages(300),
        closeTo(16.7, 0.2),
      );

      final mirrors = await service.fetchMirrors();
      expect(mirrors.active.presetId, 'tsinghua');
      expect(mirrors.presets.length, 2);
      expect(mirrors.active.isMainlandChina, isTrue);
    });

    test('parses offline bundle inspection report', () async {
      final fake = _FakeCliExecutor(<String, (int, String, String)>{
        'runtime-mirrors': (
          0,
          jsonEncode(<String, dynamic>{
            'bundle_path': '/tmp/models',
            'valid': true,
            'detected_engines': <String>['mineru', 'paddleocr'],
            'total_files': 14,
            'total_bytes': 1572864000,
          }),
          '',
        ),
      });
      final service = MirrorAndGpuAdvisorService(executor: fake);
      final report = await service.inspectOfflineBundle('/tmp/models');
      expect(report.valid, isTrue);
      expect(
        report.detectedEngines,
        containsAll(<String>['mineru', 'paddleocr']),
      );
      expect(report.formattedSize, contains('GB'));
    });
  });

  group('FirstRunOnboardingWizard widget', () {
    testWidgets(
      'walks through all 4 steps and returns OnboardingCompletionResult',
      (WidgetTester tester) async {
        await tester.binding.setSurfaceSize(const Size(1280, 900));
        addTearDown(() => tester.binding.setSurfaceSize(null));

        final fake = _FakeCliExecutor(<String, (int, String, String)>{
          'runtime-advisor': (0, jsonEncode(_sampleAdvisorJson()), ''),
          'runtime-mirrors': (0, jsonEncode(_sampleMirrorsJson()), ''),
        });
        final service = MirrorAndGpuAdvisorService(executor: fake);
        OnboardingCompletionResult? completion;

        await tester.pumpWidget(
          MaterialApp(
            theme: ScribeTheme.light,
            home: Builder(
              builder: (BuildContext context) {
                return Scaffold(
                  body: Center(
                    child: ElevatedButton(
                      onPressed: () async {
                        completion =
                            await showDialog<OnboardingCompletionResult>(
                              context: context,
                              builder: (_) => FirstRunOnboardingWizard(
                                advisorService: service,
                              ),
                            );
                      },
                      child: const Text('Open Wizard'),
                    ),
                  ),
                );
              },
            ),
          ),
        );

        await tester.tap(find.text('Open Wizard'));
        await tester.pumpAndSettle();

        // Step 1: Hardware & GPU diagnostics
        expect(find.textContaining('NVIDIA CUDA 加速'), findsOneWidget);
        expect(find.textContaining('RTX 4070'), findsAtLeastNWidgets(1));
        await tester.tap(find.text('下一步'));
        await tester.pumpAndSettle();

        // Step 2: Mirror selection -> choose Aliyun
        expect(find.text('阿里云镜像'), findsOneWidget);
        await tester.tap(find.text('阿里云镜像'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('下一步'));
        await tester.pumpAndSettle();

        // Step 3: Offline models -> skip directly
        expect(find.textContaining('离线 OCR 模型包'), findsOneWidget);
        await tester.tap(find.text('下一步'));
        await tester.pumpAndSettle();

        // Step 4: Ready -> finish
        expect(find.text('保存并立即初始化环境'), findsOneWidget);
        await tester.tap(find.text('保存并立即初始化环境'));
        await tester.pumpAndSettle();

        expect(completion, isNotNull);
        expect(completion!.selectedMirrorId, 'aliyun');
        expect(completion!.selectedPreprocessPreset, 'old-book');
        expect(completion!.startInstallNow, isTrue);
      },
    );
  });
}

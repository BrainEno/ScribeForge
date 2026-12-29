import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../models/onboarding_wizard.dart';
import '../../services/utf8_process_env.dart';
import '../../theme/scribe_theme.dart';

/// Diagnostic summary card displaying UTF-8 encoding enforcement, active CJK
/// font stack, hardware acceleration mode, and mirror configuration, with
/// one-click Markdown report copy for bug reports.
class EnvironmentDiagnosticsPanel extends StatelessWidget {
  const EnvironmentDiagnosticsPanel({
    super.key,
    this.advisorReport,
    this.activeMirror,
    this.onRunOnboardingWizard,
  });

  final RuntimeAdvisorReport? advisorReport;
  final MirrorPresetInfo? activeMirror;
  final VoidCallback? onRunOnboardingWizard;

  /// Build a clean, copyable Markdown summary of the current desktop runtime.
  String buildDiagnosticMarkdown() {
    final env = buildUtf8ProcessEnvironment(
      baseEnvironment: const <String, String>{},
    );
    final hw = advisorReport?.hardware;
    final rec = advisorReport?.recommendation;
    final lines = <String>[
      '### ScribeForge Desktop Environment Diagnostics',
      '- **Platform**: ${Platform.operatingSystem} (${Platform.operatingSystemVersion})',
      '- **Primary CJK Font**: ${ScribeTheme.primaryFontFamily}',
      '- **CJK Fallbacks**: ${ScribeTheme.cjkFontFallback.join(', ')}',
      '- **Subprocess UTF-8**: PYTHONUTF8=${env['PYTHONUTF8']}, PYTHONIOENCODING=${env['PYTHONIOENCODING']}',
      if (hw != null)
        '- **Hardware**: ${hw.cpuCores} cores, ${hw.ramGb.toStringAsFixed(1)} GB RAM, ${hw.freeDiskGb.toStringAsFixed(1)} GB free disk',
      if (rec != null)
        '- **Acceleration**: ${rec.backendBadgeLabel} (${rec.tier}), workers=${rec.workerConcurrency}, batch=${rec.batchSize}',
      if (rec != null && rec.backendMode == 'cpu')
        '- **CPU Memory Guard**: est_worker_ram=${(rec.estimatedWorkerRamMb / 1024).toStringAsFixed(1)} GB, available_ram=${rec.availableRamMb == null ? 'unknown' : '${(rec.availableRamMb! / 1024).toStringAsFixed(1)} GB'}, OPENBLAS_NUM_THREADS=${rec.blasThreadsPerWorker}',
      if (activeMirror != null)
        '- **Mirror Preset**: ${activeMirror!.presetId} (${activeMirror!.pypiIndexUrl})',
    ];
    return lines.join('\n');
  }

  @override
  Widget build(BuildContext context) {
    final env = buildUtf8ProcessEnvironment(
      baseEnvironment: const <String, String>{},
    );
    final utf8Healthy =
        env['PYTHONUTF8'] == '1' &&
        (env['PYTHONIOENCODING'] ?? '').startsWith('utf-8');
    final rec = advisorReport?.recommendation;

    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x4),
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(
                Icons.health_and_safety_outlined,
                color: ScribePalette.forest,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Text(
                  '桌面端编码、字体与硬件加速诊断',
                  style: Theme.of(context).textTheme.titleMedium,
                ),
              ),
              OutlinedButton.icon(
                onPressed: () {
                  Clipboard.setData(
                    ClipboardData(text: buildDiagnosticMarkdown()),
                  );
                  ScaffoldMessenger.of(
                    context,
                  ).showSnackBar(const SnackBar(content: Text('已复制诊断信息到剪贴板')));
                },
                icon: const Icon(Icons.copy_all_outlined, size: 16),
                label: const Text('复制诊断报告'),
              ),
              if (onRunOnboardingWizard != null) ...[
                const SizedBox(width: ScribeSpacing.x2),
                FilledButton.tonalIcon(
                  onPressed: onRunOnboardingWizard,
                  icon: const Icon(Icons.auto_fix_high_outlined, size: 16),
                  label: const Text('打开配置向导'),
                ),
              ],
            ],
          ),
          const SizedBox(height: ScribeSpacing.x3),
          _statusRow(
            ok: utf8Healthy,
            title: '跨进程 UTF-8 编码保护（防止 Windows GBK 乱码）',
            detail:
                'PYTHONUTF8=${env['PYTHONUTF8']} · PYTHONIOENCODING=${env['PYTHONIOENCODING']}',
          ),
          const Divider(height: 16),
          _statusRow(
            ok: ScribeTheme.cjkFontFallback.isNotEmpty,
            title: '简体中文（zh-Hans-CN）字体渲染链',
            detail:
                '主字体：${ScribeTheme.primaryFontFamily} · 回退：${ScribeTheme.cjkFontFallback.take(3).join(' → ')}',
          ),
          const Divider(height: 16),
          _statusRow(
            ok: rec != null,
            title: '本机 GPU / CPU 加速策略',
            detail: rec == null
                ? '尚未运行硬件检测（点击右上角「打开配置向导」自动评估）'
                : rec.backendMode == 'cpu'
                ? '${rec.backendBadgeLabel} · 安全并发 ${rec.workerConcurrency}（单 worker 预计 ${(rec.estimatedWorkerRamMb / 1024).toStringAsFixed(1)} GB RAM，OPENBLAS_NUM_THREADS=${rec.blasThreadsPerWorker}）'
                : '${rec.backendBadgeLabel} · 推荐 ${rec.workerConcurrency} 线程 · ${rec.summaryZh}',
          ),
          const Divider(height: 16),
          _statusRow(
            ok: activeMirror != null,
            title: 'PyPI 与 OCR 模型下载镜像',
            detail: activeMirror == null
                ? '默认使用清华 TUNA + hf-mirror 国内加速预设'
                : '${activeMirror!.displayNameZh} (${activeMirror!.pypiIndexUrl})',
          ),
        ],
      ),
    );
  }

  Widget _statusRow({
    required bool ok,
    required String title,
    required String detail,
  }) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Icon(
          ok ? Icons.check_circle_outline : Icons.info_outline,
          size: 18,
          color: ok ? ScribePalette.success : ScribePalette.info,
        ),
        const SizedBox(width: ScribeSpacing.x25),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                title,
                style: const TextStyle(
                  fontSize: ScribeType.body,
                  fontWeight: FontWeight.w600,
                  color: ScribePalette.ink,
                ),
              ),
              const SizedBox(height: 2),
              Text(
                detail,
                style: const TextStyle(
                  fontSize: ScribeType.caption,
                  color: ScribePalette.mutedInk,
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

import 'package:flutter/material.dart';

import '../theme/scribe_theme.dart';

/// Live progress snapshot read by [BeginnerOnboardingOverlay] so every step
/// reflects real workspace state rather than a static slideshow.
class BeginnerOnboardingProgress {
  const BeginnerOnboardingProgress({
    required this.hasPdf,
    this.pdfName,
    required this.processing,
    required this.pagesCompleted,
    required this.pagesTotal,
    required this.reviewQueued,
    required this.canExport,
    required this.busy,
    required this.selectedTabIndex,
  });

  final bool hasPdf;
  final String? pdfName;
  final bool processing;
  final int pagesCompleted;
  final int pagesTotal;
  final int reviewQueued;
  final bool canExport;
  final bool busy;
  final int selectedTabIndex;

  bool get ocrCompleted => pagesTotal > 0 && pagesCompleted >= pagesTotal;
}

class _TourStepSpec {
  const _TourStepSpec({
    required this.badge,
    required this.title,
    required this.summary,
    required this.tip,
    required this.icon,
    required this.actionLabel,
    required this.targetTabIndex,
  });

  final String badge;
  final String title;
  final String summary;
  final String tip;
  final IconData icon;
  final String actionLabel;
  final int targetTabIndex;
}

const List<_TourStepSpec> _kBeginnerTourSteps = <_TourStepSpec>[
  _TourStepSpec(
    badge: '欢迎来到 ScribeForge',
    title: '4 步把扫描版 PDF 变成精美 EPUB 电子书',
    summary:
        '不需要懂任何命令行或电脑参数。接下来我会一步步陪你完成真实操作：'
        '① 选择一本 PDF 扫描书 → ② 一键启动显卡加速识别 → ③ 简单核对存疑字 → ④ 导出 EPUB 电子书。',
    tip: '随时可以点击右下角「先收起」边看界面边操作，也可以随时在右上角小灯泡按钮重新打开本引导。',
    icon: Icons.auto_stories_rounded,
    actionLabel: '开始第 1 步：导入 PDF',
    targetTabIndex: 0,
  ),
  _TourStepSpec(
    badge: '第 1 步 · 导入扫描书',
    title: '从电脑里挑一本扫描版 PDF',
    summary:
        '点击下方绿色按钮，在弹出的窗口里选中你想转换的 PDF 文件。'
        '软件会自动为这本书创建一个独立工程，绝不会修改或损坏你原来的 PDF 文件。',
    tip: '小贴士：哪怕是几百页的旧书扫描件也能直接导入，建议优先选一本日常想读的 PDF 试试看。',
    icon: Icons.upload_file_rounded,
    actionLabel: '选择一本 PDF 扫描书',
    targetTabIndex: 0,
  ),
  _TourStepSpec(
    badge: '第 2 步 · 启动识别工程',
    title: '点一下，让显卡帮你把图片变成文字',
    summary:
        '选好书之后，我们已自动切换到「处理」页面。点击下方按钮即可启动识别；'
        '如果你电脑装有 NVIDIA 显卡（如 RTX 系列），软件会自动启用 CUDA 加速全速识别。',
    tip: '小贴士：识别过程中可以随时暂停或关闭窗口，下次打开会自动从上次停下的那一页继续，不会白跑。',
    icon: Icons.bolt_rounded,
    actionLabel: '立即启动识别工程',
    targetTabIndex: 1,
  ),
  _TourStepSpec(
    badge: '第 3 步 · 检查存疑文字（可选）',
    title: '只看软件帮你标出的“拿不准的字”',
    summary:
        '识别完成后，软件会自动比对双引擎结果，只把少数模糊或分歧的地方放进「复核」列表。'
        '你可以点开快速扫一眼，也可以直接跳过这一步，马上导出电子书。',
    tip: '小贴士：不确定怎么改也没关系，保持默认推荐项就能顺利导出。',
    icon: Icons.fact_check_rounded,
    actionLabel: '去看看复核列表',
    targetTabIndex: 2,
  ),
  _TourStepSpec(
    badge: '第 4 步 · 导出 EPUB 电子书',
    title: '最后一步：把识别结果保存为 EPUB',
    summary:
        '现在来到「导出」页面。默认已经选好 EPUB 电子书格式（Kindle、微信读书、Apple Books 都支持）。'
        '点击下方按钮选个保存位置，几秒钟就能得到一本可调字体、可搜索目录的电子书！',
    tip: '恭喜！完成这一步后，你就已经完全掌握了 ScribeForge 的完整工作流。',
    icon: Icons.menu_book_rounded,
    actionLabel: '立即导出 EPUB 电子书',
    targetTabIndex: 4,
  ),
];

/// Explicit outcome returned by interactive onboarding actions so the tour
/// never falsely marks a step or the entire onboarding complete on cancel/error.
enum BeginnerActionOutcome { succeeded, cancelled, failed }

/// Interactive novice onboarding overlay guiding first-time users through
/// Import PDF -> Run OCR -> Review -> Export EPUB with live step actions.
class BeginnerOnboardingOverlay extends StatefulWidget {
  const BeginnerOnboardingOverlay({
    super.key,
    required this.progress,
    required this.onNavigateTab,
    required this.onImportPdf,
    required this.onStartProcessing,
    required this.onExportEpub,
    required this.onFinish,
    required this.onSkip,
    this.initialStep = 0,
  });

  final BeginnerOnboardingProgress progress;
  final ValueChanged<int> onNavigateTab;
  final Future<bool> Function() onImportPdf;
  final Future<void> Function() onStartProcessing;
  final Future<BeginnerActionOutcome> Function() onExportEpub;
  final VoidCallback onFinish;
  final VoidCallback onSkip;
  final int initialStep;

  @override
  State<BeginnerOnboardingOverlay> createState() =>
      _BeginnerOnboardingOverlayState();
}

class _BeginnerOnboardingOverlayState extends State<BeginnerOnboardingOverlay> {
  late int _stepIndex;
  bool _minimized = false;
  bool _actionInFlight = false;
  String? _actionFeedback;
  bool _actionFeedbackIsError = false;

  @override
  void initState() {
    super.initState();
    _stepIndex = widget.initialStep.clamp(0, _kBeginnerTourSteps.length - 1);
  }

  void _goToStep(int index) {
    final clamped = index.clamp(0, _kBeginnerTourSteps.length - 1);
    setState(() {
      _stepIndex = clamped;
      _minimized = false;
      _actionFeedback = null;
      _actionFeedbackIsError = false;
    });
    widget.onNavigateTab(_kBeginnerTourSteps[clamped].targetTabIndex);
  }

  void _setFeedback(String message, {bool isError = false}) {
    if (!mounted) return;
    setState(() {
      _actionFeedback = message;
      _actionFeedbackIsError = isError;
    });
  }

  Future<void> _handlePrimaryAction() async {
    if (_actionInFlight) return;
    setState(() {
      _actionInFlight = true;
      _actionFeedback = null;
      _actionFeedbackIsError = false;
    });
    try {
      switch (_stepIndex) {
        case 0:
          _goToStep(1);
        case 1:
          widget.onNavigateTab(0);
          try {
            final imported = await widget.onImportPdf();
            if (!mounted) return;
            if (imported) {
              _goToStep(2);
            } else {
              _setFeedback('未导入 PDF 文件，可重新选择一本扫描书后再继续。');
            }
          } catch (_) {
            _setFeedback('导入 PDF 失败，请检查文件是否有效后重试。', isError: true);
          }
        case 2:
          if (!widget.progress.hasPdf) {
            _setFeedback('请先返回第 1 步导入一本 PDF 扫描书，再启动识别。', isError: true);
            return;
          }
          widget.onNavigateTab(1);
          setState(() => _minimized = true);
          try {
            await widget.onStartProcessing();
          } catch (_) {
            if (mounted) {
              setState(() => _minimized = false);
              _setFeedback('启动识别失败，请检查运行环境或稍后重试。', isError: true);
            }
          }
        case 3:
          widget.onNavigateTab(2);
          _goToStep(4);
        case 4:
          widget.onNavigateTab(4);
          try {
            final outcome = await widget.onExportEpub();
            if (!mounted) return;
            switch (outcome) {
              case BeginnerActionOutcome.succeeded:
                widget.onFinish();
              case BeginnerActionOutcome.cancelled:
                _setFeedback('已取消选择保存位置，新手引导保留在当前步骤，可随时重试导出。');
              case BeginnerActionOutcome.failed:
                _setFeedback('导出 EPUB 未成功，请先完成识别或检查导出设置后重试。', isError: true);
            }
          } catch (_) {
            _setFeedback('导出 EPUB 时发生异常，请检查输出目录权限后重试。', isError: true);
          }
      }
    } finally {
      if (mounted) {
        setState(() => _actionInFlight = false);
      }
    }
  }

  String? _liveStatusLabel() {
    if (_actionFeedback != null) {
      return _actionFeedback;
    }
    final p = widget.progress;
    switch (_stepIndex) {
      case 1:
        if (p.hasPdf) {
          return '已完成：已导入 ${p.pdfName ?? "PDF 文件"}';
        }
        return '当前状态：尚未选择 PDF 文件';
      case 2:
        if (p.processing) {
          return '正在识别中：已完成 ${p.pagesCompleted} / ${p.pagesTotal} 页…';
        }
        if (p.ocrCompleted) {
          return '已完成：全部 ${p.pagesTotal} 页均已识别完成';
        }
        if (p.pagesTotal > 0 && p.pagesCompleted > 0) {
          return '识别已暂停：已完成 ${p.pagesCompleted} / ${p.pagesTotal} 页，点击下方按钮可断点续跑';
        }
        return p.hasPdf ? '准备就绪：点击下方按钮即可开始识别' : '请先回到第 1 步选择一本 PDF';
      case 3:
        if (p.reviewQueued > 0) {
          return '当前有 ${p.reviewQueued} 处存疑文字待确认（也可直接跳过）';
        }
        return '当前无待复核项，可直接进入下一步导出 EPUB';
      case 4:
        return p.canExport ? '已就绪：可以立即生成 EPUB 电子书' : '提示：完成识别后即可一键导出 EPUB';
      default:
        return null;
    }
  }

  bool _isStepSatisfied() {
    if (_actionFeedback != null) {
      return false;
    }
    final p = widget.progress;
    return switch (_stepIndex) {
      1 => p.hasPdf,
      2 => p.ocrCompleted,
      3 => p.ocrCompleted && p.reviewQueued == 0,
      4 => p.canExport,
      _ => false,
    };
  }

  @override
  Widget build(BuildContext context) {
    final step = _kBeginnerTourSteps[_stepIndex];
    final total = _kBeginnerTourSteps.length;
    if (_minimized) {
      return Positioned(
        right: ScribeSpacing.x6,
        bottom: ScribeSpacing.x6,
        child: Material(
          elevation: 6,
          color: ScribePalette.forest,
          borderRadius: BorderRadius.circular(ScribeRadii.panel),
          child: InkWell(
            key: const ValueKey('beginner-tour-expand-pill'),
            borderRadius: BorderRadius.circular(ScribeRadii.panel),
            onTap: () => setState(() => _minimized = false),
            child: Padding(
              padding: const EdgeInsets.symmetric(
                horizontal: ScribeSpacing.x4,
                vertical: ScribeSpacing.x3,
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  const Icon(
                    Icons.tips_and_updates_rounded,
                    color: ScribePalette.paper,
                    size: 18,
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Text(
                    '新手引导 · 第 ${_stepIndex + 1}/$total 步（点此展开）',
                    style: const TextStyle(
                      color: ScribePalette.paper,
                      fontSize: ScribeType.label,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }

    final statusLabel = _liveStatusLabel();
    final satisfied = _isStepSatisfied();
    final theme = Theme.of(context);

    return Positioned.fill(
      child: Material(
        key: const ValueKey('beginner-onboarding-overlay'),
        color: ScribePalette.ink.withValues(alpha: 0.56),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(
              maxWidth: ScribeBreakpoints.narrowDialogMaxWidth,
            ),
            child: Card(
              margin: const EdgeInsets.all(ScribeSpacing.x6),
              elevation: 10,
              color: ScribePalette.paper,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(ScribeRadii.panel),
                side: const BorderSide(color: ScribePalette.border),
              ),
              child: Padding(
                padding: const EdgeInsets.all(ScribeSpacing.x6),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Row(
                      children: <Widget>[
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: ScribeSpacing.x3,
                            vertical: ScribeSpacing.x1,
                          ),
                          decoration: BoxDecoration(
                            color: ScribePalette.mist,
                            borderRadius: BorderRadius.circular(
                              ScribeRadii.chip,
                            ),
                          ),
                          child: Text(
                            '${step.badge}  (${_stepIndex + 1}/$total)',
                            style: const TextStyle(
                              color: ScribePalette.forest,
                              fontSize: ScribeType.caption,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ),
                        const Spacer(),
                        TextButton(
                          key: const ValueKey('beginner-tour-minimize'),
                          onPressed: () => setState(() => _minimized = true),
                          child: const Text('先收起'),
                        ),
                        IconButton(
                          key: const ValueKey('beginner-tour-close'),
                          tooltip: '跳过新手引导',
                          icon: const Icon(Icons.close, size: 18),
                          onPressed: widget.onSkip,
                        ),
                      ],
                    ),
                    const SizedBox(height: ScribeSpacing.x3),
                    ClipRRect(
                      borderRadius: BorderRadius.circular(ScribeRadii.chip),
                      child: LinearProgressIndicator(
                        value: (_stepIndex + 1) / total,
                        minHeight: 6,
                        backgroundColor: ScribePalette.surfaceMuted,
                        color: ScribePalette.forest,
                      ),
                    ),
                    const SizedBox(height: ScribeSpacing.x5),
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Container(
                          padding: const EdgeInsets.all(ScribeSpacing.x3),
                          decoration: BoxDecoration(
                            color: ScribePalette.mist,
                            borderRadius: BorderRadius.circular(
                              ScribeRadii.card,
                            ),
                          ),
                          child: Icon(
                            step.icon,
                            color: ScribePalette.forest,
                            size: 28,
                          ),
                        ),
                        const SizedBox(width: ScribeSpacing.x4),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: <Widget>[
                              Text(
                                step.title,
                                style: theme.textTheme.titleMedium?.copyWith(
                                  color: ScribePalette.ink,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                              const SizedBox(height: ScribeSpacing.x2),
                              Text(
                                step.summary,
                                style: theme.textTheme.bodyMedium?.copyWith(
                                  color: ScribePalette.mutedInk,
                                  height: 1.5,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                    if (statusLabel != null) ...<Widget>[
                      const SizedBox(height: ScribeSpacing.x4),
                      Container(
                        width: double.infinity,
                        padding: const EdgeInsets.symmetric(
                          horizontal: ScribeSpacing.x35,
                          vertical: ScribeSpacing.x25,
                        ),
                        decoration: BoxDecoration(
                          color: _actionFeedbackIsError
                              ? theme.colorScheme.errorContainer
                              : satisfied
                              ? ScribePalette.successSurface
                              : ScribePalette.infoSurface,
                          borderRadius: BorderRadius.circular(
                            ScribeRadii.control,
                          ),
                          border: Border.all(
                            color: _actionFeedbackIsError
                                ? theme.colorScheme.error.withValues(
                                    alpha: 0.35,
                                  )
                                : satisfied
                                ? ScribePalette.success.withValues(alpha: 0.28)
                                : ScribePalette.info.withValues(alpha: 0.24),
                          ),
                        ),
                        child: Row(
                          children: <Widget>[
                            Icon(
                              _actionFeedbackIsError
                                  ? Icons.error_outline
                                  : satisfied
                                  ? Icons.check_circle_outline
                                  : Icons.info_outline,
                              size: 16,
                              color: _actionFeedbackIsError
                                  ? theme.colorScheme.error
                                  : satisfied
                                  ? ScribePalette.success
                                  : ScribePalette.info,
                            ),
                            const SizedBox(width: ScribeSpacing.x2),
                            Expanded(
                              child: Text(
                                statusLabel,
                                key: const ValueKey('beginner-tour-status'),
                                style: TextStyle(
                                  fontSize: ScribeType.caption,
                                  color: _actionFeedbackIsError
                                      ? theme.colorScheme.error
                                      : satisfied
                                      ? ScribePalette.success
                                      : ScribePalette.info,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                    const SizedBox(height: ScribeSpacing.x3),
                    Container(
                      width: double.infinity,
                      padding: const EdgeInsets.all(ScribeSpacing.x3),
                      decoration: BoxDecoration(
                        color: ScribePalette.surfaceRaised,
                        borderRadius: BorderRadius.circular(
                          ScribeRadii.control,
                        ),
                        border: Border.all(color: ScribePalette.border),
                      ),
                      child: Text(
                        step.tip,
                        style: const TextStyle(
                          fontSize: ScribeType.caption,
                          color: ScribePalette.neutralInk,
                          height: 1.45,
                        ),
                      ),
                    ),
                    const SizedBox(height: ScribeSpacing.x5),
                    SizedBox(
                      width: double.infinity,
                      child: Wrap(
                        alignment: WrapAlignment.spaceBetween,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        spacing: ScribeSpacing.x2,
                        runSpacing: ScribeSpacing.x2,
                        children: <Widget>[
                          if (_stepIndex > 0)
                            OutlinedButton(
                              key: const ValueKey('beginner-tour-prev'),
                              onPressed: () => _goToStep(_stepIndex - 1),
                              child: const Text('上一步'),
                            )
                          else
                            TextButton(
                              key: const ValueKey('beginner-tour-skip'),
                              onPressed: widget.onSkip,
                              child: const Text('跳过引导'),
                            ),
                          Wrap(
                            crossAxisAlignment: WrapCrossAlignment.center,
                            spacing: ScribeSpacing.x2,
                            runSpacing: ScribeSpacing.x2,
                            children: <Widget>[
                              if (_stepIndex < total - 1)
                                TextButton(
                                  key: const ValueKey('beginner-tour-next'),
                                  onPressed: () => _goToStep(_stepIndex + 1),
                                  child: const Text('下一步'),
                                ),
                              FilledButton.icon(
                                key: const ValueKey(
                                  'beginner-tour-primary-action',
                                ),
                                onPressed:
                                    (widget.progress.busy || _actionInFlight)
                                    ? null
                                    : () => _handlePrimaryAction(),
                                icon: Icon(
                                  _stepIndex == total - 1
                                      ? Icons.check_rounded
                                      : Icons.play_arrow_rounded,
                                  size: 18,
                                ),
                                label: Text(step.actionLabel),
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

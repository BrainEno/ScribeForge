import 'package:flutter/foundation.dart';

/// Descriptor for one ScribeForge scan preprocessing preset (`--preprocess-preset`).
@immutable
class PreprocessPresetSpec {
  const PreprocessPresetSpec({
    required this.cliValue,
    required this.titleZh,
    required this.subtitleZh,
    required this.bestForZh,
    required this.stepsZh,
    this.recommended = false,
  });

  final String cliValue;
  final String titleZh;
  final String subtitleZh;
  final String bestForZh;
  final List<String> stepsZh;
  final bool recommended;
}

/// Canonical presets matching `scribeforge process --preprocess-preset`.
const List<PreprocessPresetSpec> kPreprocessPresetCatalog =
    <PreprocessPresetSpec>[
      PreprocessPresetSpec(
        cliValue: 'old-book',
        titleZh: '老旧扫描书增强（old-book）',
        subtitleZh: '小角度精细纠偏 + 自适应低清放大 + 防误锐化去阴影',
        bestForZh: '1950–1990 年代泛黄纸本、偏斜影印本、细字体中文书',
        stepsZh: <String>[
          '两阶段倾斜检测（覆盖 ±0.1°~±8° 微倾斜）',
          '双指标模糊评估（防止噪点或清晰细字被误锐化）',
          '温和去阴影与局部对比度均衡（上限 2x 安全放大）',
        ],
        recommended: true,
      ),
      PreprocessPresetSpec(
        cliValue: 'default',
        titleZh: '标准均衡模式（default）',
        subtitleZh: '常规纠偏、去阴影与温和对比度调整',
        bestForZh: '现代图书馆高清扫描 PDF、手机拍书后已裁边页面',
        stepsZh: <String>['标准页面倾斜校正', '背景光照均匀化', '保留原始灰度细节供人工复核对比'],
      ),
      PreprocessPresetSpec(
        cliValue: 'passthrough',
        titleZh: '电子原稿直通（passthrough）',
        subtitleZh: '跳过图像变换，无损直传双 OCR 引擎',
        bestForZh: '排版规整的出生即电子版 PDF 或已手工精修的扫描图',
        stepsZh: <String>['不做旋转、缩放或锐化', '最低内存与磁盘开销，处理速度最快'],
      ),
    ];

PreprocessPresetSpec preprocessPresetOf(String cliValue) {
  return kPreprocessPresetCatalog.firstWhere(
    (p) => p.cliValue == cliValue,
    orElse: () => kPreprocessPresetCatalog.first,
  );
}

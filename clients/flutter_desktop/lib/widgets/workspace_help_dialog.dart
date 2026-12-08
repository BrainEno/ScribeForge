import 'package:flutter/material.dart';

import '../theme/scribe_theme.dart';

/// 全局「使用帮助」对话框：把首次配置与日常流程讲清楚，
/// 让新手在任何页面都能一键找到唯一正确的下一步（#189）。
class WorkspaceHelpDialog extends StatelessWidget {
  const WorkspaceHelpDialog({super.key});

  static const TextStyle _heading = TextStyle(
    fontWeight: FontWeight.w600,
    fontSize: ScribeType.label,
  );

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AlertDialog(
      title: const Text('使用帮助'),
      content: SizedBox(
        width: 560,
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              const Text('第一次使用', style: _heading),
              const SizedBox(height: ScribeSpacing.x1),
              Text(
                '打开客户端 → 点击「下载并配置」→ 向导会完成下面四步，然后直接导入第一本书。',
                style: theme.textTheme.bodyMedium,
              ),
              const SizedBox(height: ScribeSpacing.x2),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(ScribeSpacing.x3),
                decoration: BoxDecoration(
                  color: ScribePalette.surfaceRaised,
                  borderRadius: BorderRadius.circular(ScribeRadii.card),
                  border: Border.all(color: ScribePalette.border),
                ),
                child: const Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    _JourneyLine(index: 1, text: '检查本机硬件与磁盘空间'),
                    _JourneyLine(index: 2, text: '准备私有 OCR 引擎环境'),
                    _JourneyLine(index: 3, text: '准备模型（已下载过的会自动复用）'),
                    _JourneyLine(index: 4, text: '用内置示例确认引擎可以运行'),
                  ],
                ),
              ),
              const SizedBox(height: ScribeSpacing.x2),
              Text(
                '整个过程不需要安装 Python 或运行命令行。环境与模型都在专属目录中，不会改动系统。',
                style: theme.textTheme.bodySmall,
              ),
              const SizedBox(height: ScribeSpacing.x3),
              const Text('标准流程', style: _heading),
              const SizedBox(height: 4),
              const Text('导入书籍 → 开始处理 → 复核决策 →（可选）候选比较 → 导出 EPUB/DOCX。'),
              const SizedBox(height: ScribeSpacing.x3),
              const Text('复核快捷键', style: _heading),
              const SizedBox(height: 4),
              const Text(
                'Alt+←/→ 上一项/下一项；Ctrl+J 聚焦决策输入；Ctrl+G 聚焦跳页；'
                'Alt+1/2/3 填入候选；Ctrl+Enter 记录人工决策。',
              ),
              const SizedBox(height: ScribeSpacing.x3),
              const Text('重要规则', style: _heading),
              const SizedBox(height: 4),
              const Text(
                '填入候选只是填空，不会记录决策；只有「记录人工决策」（Ctrl+Enter）'
                '才会写入证据链。处理可随时取消，进度与人工决策都会保留，可继续或重试。',
              ),
              const SizedBox(height: ScribeSpacing.x3),
              const Text('模型与磁盘', style: _heading),
              const SizedBox(height: 4),
              const Text(
                '已下载的模型会保留在本机，之后重新安装、修复或升级都会直接复用，不会重复下载。'
                '空间不足时可在「设置 → 本地模型」切换到另一块磁盘，或指向旧模型目录。',
              ),
            ],
          ),
        ),
      ),
      actions: <Widget>[
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('知道了'),
        ),
      ],
    );
  }
}

class _JourneyLine extends StatelessWidget {
  const _JourneyLine({required this.index, required this.text});

  final int index;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: ScribeSpacing.x1),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Container(
            width: 22,
            height: 22,
            decoration: const BoxDecoration(
              color: ScribePalette.mist,
              shape: BoxShape.circle,
            ),
            alignment: Alignment.center,
            child: Text(
              '$index',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                fontWeight: FontWeight.w600,
                color: ScribePalette.forest,
              ),
            ),
          ),
          const SizedBox(width: ScribeSpacing.x2),
          Expanded(
            child: Text(text, style: Theme.of(context).textTheme.bodySmall),
          ),
        ],
      ),
    );
  }
}

/// 打开「使用帮助」对话框。
Future<void> showWorkspaceHelpDialog(BuildContext context) {
  return showDialog<void>(
    context: context,
    builder: (context) => const WorkspaceHelpDialog(),
  );
}

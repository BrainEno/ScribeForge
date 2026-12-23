import 'package:flutter/material.dart';

import '../l10n/desktop_strings.dart';
import '../models/runtime_health.dart';
import '../services/cli_executor.dart';
import '../services/cli_runner.dart';
import '../theme/scribe_theme.dart';
import '../widgets/responsive_dialog_body.dart';

/// Explicit sample check: never takes a book path and never installs a model.
class RuntimeHealthDialog extends StatefulWidget {
  const RuntimeHealthDialog({
    super.key,
    required this.executor,
    required this.executable,
  });
  final ScribeForgeCliExecutor executor;
  final String executable;

  @override
  State<RuntimeHealthDialog> createState() => _RuntimeHealthDialogState();
}

class _RuntimeHealthDialogState extends State<RuntimeHealthDialog> {
  bool running = false;
  bool cancelling = false;
  String? current;
  String? error;
  RuntimeHealthReport? report;

  Future<void> _start() async {
    if (running) return;
    final s = DesktopStrings.of(context);
    setState(() {
      running = true;
      cancelling = false;
      current = null;
      error = null;
      report = null;
    });
    final stream = RuntimeHealthStream((name) {
      if (mounted)
        setState(() => current = name == 'mineru' ? 'MinerU' : 'PaddleOCR');
    });
    var diagnostics = '';
    Object? parseError;
    try {
      final code = await widget.executor.run(
        executable: widget.executable,
        arguments: ScribeForgeCli.runtimeCheckArguments(),
        onOutput: (chunk) {
          if (parseError != null) return;
          try {
            stream.add(chunk);
          } on Object catch (exc) {
            parseError = exc;
          }
        },
        onError: (chunk) {
          if (diagnostics.length < 4000) {
            diagnostics += chunk.substring(
              0,
              chunk.length.clamp(0, 4000 - diagnostics.length),
            );
          }
        },
      );
      if (parseError != null) throw parseError!;
      stream.finish();
      final result = stream.report!;
      if ((code == 0) != result.success || (code == 130) != result.cancelled) {
        throw FormatException(s.runtimeHealthExitMismatchError);
      }
      if (mounted) setState(() => report = result);
    } on Object catch (exc) {
      if (mounted) {
        final strings = DesktopStrings.of(context);
        setState(
          () => error = strings.runtimeHealthUnableToFinish(
            exc,
            diagnostics.trim(),
          ),
        );
      }
    } finally {
      if (mounted) {
        setState(() {
          running = false;
          cancelling = false;
          current = null;
        });
      }
    }
  }

  Future<void> _cancel() async {
    if (!running || cancelling) return;
    setState(() => cancelling = true);
    try {
      await widget.executor.cancel();
    } on Object catch (exc) {
      if (mounted) {
        final strings = DesktopStrings.of(context);
        setState(() {
          cancelling = false;
          error = strings.runtimeHealthCancelFailed(exc);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = DesktopStrings.of(context);
    return PopScope(
      canPop: !running,
      child: AlertDialog(
        title: Text(s.runtimeHealthTitle),
        content: ResponsiveDialogBody(
          maxWidth: 620,
          scrollable: false,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(s.runtimeHealthIntro),
                const SizedBox(height: ScribeSpacing.x2),
                Text(s.runtimeHealthPrivacyNote),
                if (running) ...[
                  const SizedBox(height: ScribeSpacing.x4),
                  const LinearProgressIndicator(),
                  const SizedBox(height: ScribeSpacing.x2),
                  Text(
                    cancelling
                        ? s.runtimeHealthCancellingStatus
                        : s.runtimeHealthCheckingStatus(current),
                  ),
                ],
                if (report != null) ...[
                  const SizedBox(height: ScribeSpacing.x4),
                  Text(
                    report!.cancelled
                        ? s.runtimeHealthResultCancelled
                        : report!.success
                        ? s.runtimeHealthResultPassed
                        : s.runtimeHealthResultFailed,
                    key: const ValueKey('runtime-health-result'),
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                  for (final item in report!.items) ...[
                    const SizedBox(height: ScribeSpacing.x2),
                    Text(s.runtimeHealthItemLine(item.label, item.stateLabel)),
                    if (item.detail != null) SelectableText(item.detail!),
                  ],
                  if (report!.error != null) SelectableText(report!.error!),
                  if (!report!.success && !report!.cancelled)
                    Text(s.runtimeHealthFailureHint),
                ],
                if (error != null) ...[
                  const SizedBox(height: ScribeSpacing.x3),
                  SelectableText(error!),
                ],
              ],
            ),
          ),
        ),
        actions: [
          if (running)
            TextButton(
              onPressed: cancelling ? null : _cancel,
              child: Text(
                cancelling
                    ? s.runtimeHealthCancellingButton
                    : s.runtimeHealthCancelButton,
              ),
            ),
          if (!running)
            TextButton(
              onPressed: () => Navigator.pop(context, report),
              child: Text(s.commonClose),
            ),
          if (!running)
            FilledButton(
              onPressed: _start,
              child: Text(
                report == null && error == null
                    ? s.runtimeHealthStartButton
                    : s.runtimeHealthRerunButton,
              ),
            ),
        ],
      ),
    );
  }
}

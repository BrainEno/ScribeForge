import 'package:flutter/material.dart';

import '../theme/scribe_theme.dart';

enum ScribeStatusKind { info, success, warning, error }

/// Shared page heading: clear hierarchy, restrained icon badge, optional action.
class ScribePageHeader extends StatelessWidget {
  const ScribePageHeader({
    super.key,
    required this.icon,
    required this.title,
    required this.subtitle,
    this.trailing,
  });

  final IconData icon;
  final String title;
  final String subtitle;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      final compact = constraints.maxWidth < 640;
      final heading = Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Container(
            width: 48,
            height: 48,
            decoration: BoxDecoration(
              color: Theme.of(context).colorScheme.primaryContainer,
              borderRadius: BorderRadius.circular(ScribeRadii.card),
            ),
            alignment: Alignment.center,
            child: Icon(
              icon,
              color: Theme.of(context).colorScheme.primary,
              size: 24,
            ),
          ),
          const SizedBox(width: ScribeSpacing.x4),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(title, style: Theme.of(context).textTheme.headlineSmall),
                const SizedBox(height: ScribeSpacing.x1),
                Text(subtitle, style: Theme.of(context).textTheme.bodySmall),
              ],
            ),
          ),
          if (trailing != null && !compact) ...<Widget>[
            const SizedBox(width: ScribeSpacing.x4),
            trailing!,
          ],
        ],
      );
      final header = trailing == null || !compact
          ? heading
          : Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                heading,
                const SizedBox(height: ScribeSpacing.x3),
                Align(
                  alignment: AlignmentDirectional.centerEnd,
                  child: trailing,
                ),
              ],
            );
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          header,
          const SizedBox(height: ScribeSpacing.x4),
          const Divider(height: 1),
        ],
      );
    },
  );
}

/// A calm, low-elevation grouping for one related task or decision.
class ScribeSectionCard extends StatelessWidget {
  const ScribeSectionCard({
    super.key,
    required this.icon,
    required this.title,
    required this.child,
    this.description,
    this.trailing,
  });

  final IconData icon;
  final String title;
  final String? description;
  final Widget child;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final textTheme = Theme.of(context).textTheme;
    final colorScheme = Theme.of(context).colorScheme;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(ScribeSpacing.x6),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Icon(icon, color: colorScheme.primary, size: 22),
                const SizedBox(width: ScribeSpacing.x3),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(title, style: textTheme.titleMedium),
                      if (description != null) ...<Widget>[
                        const SizedBox(height: ScribeSpacing.x1),
                        Text(description!, style: textTheme.bodySmall),
                      ],
                    ],
                  ),
                ),
                if (trailing != null) ...<Widget>[
                  const SizedBox(width: ScribeSpacing.x3),
                  trailing!,
                ],
              ],
            ),
            const SizedBox(height: ScribeSpacing.x4),
            const Divider(height: 1),
            const SizedBox(height: ScribeSpacing.x5),
            child,
          ],
        ),
      ),
    );
  }
}

/// Persistent operation-level status with a semantic icon, label, and message.
class ScribeStatusBanner extends StatelessWidget {
  const ScribeStatusBanner({
    super.key,
    required this.kind,
    required this.title,
    required this.message,
    this.icon,
  });

  final ScribeStatusKind kind;
  final String title;
  final String message;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    final colorScheme = Theme.of(context).colorScheme;
    final (foreground, background, defaultIcon) = switch (kind) {
      ScribeStatusKind.info => (
        ScribePalette.info,
        ScribePalette.infoSurface,
        Icons.info_outline,
      ),
      ScribeStatusKind.success => (
        ScribePalette.success,
        ScribePalette.successSurface,
        Icons.check_circle_outline,
      ),
      ScribeStatusKind.warning => (
        ScribePalette.amber,
        ScribePalette.amberSurface,
        Icons.warning_amber_outlined,
      ),
      ScribeStatusKind.error => (
        colorScheme.error,
        colorScheme.errorContainer,
        Icons.error_outline,
      ),
    };
    return Semantics(
      liveRegion: true,
      child: Container(
        width: double.infinity,
        padding: const EdgeInsets.all(ScribeSpacing.x4),
        decoration: BoxDecoration(
          color: background,
          borderRadius: BorderRadius.circular(ScribeRadii.card),
          border: Border.all(color: foreground.withValues(alpha: 0.18)),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Icon(icon ?? defaultIcon, color: foreground, size: 22),
            const SizedBox(width: ScribeSpacing.x3),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    title,
                    style: Theme.of(context).textTheme.titleSmall?.copyWith(
                      color: foreground,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  if (message.isNotEmpty) ...<Widget>[
                    const SizedBox(height: ScribeSpacing.x1),
                    Text(message, style: Theme.of(context).textTheme.bodySmall),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Explicit prerequisite/next-step presentation for an empty work surface.
class ScribeEmptyState extends StatelessWidget {
  const ScribeEmptyState({
    super.key,
    required this.icon,
    required this.title,
    required this.message,
    this.action,
  });

  final IconData icon;
  final String title;
  final String message;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final colorScheme = Theme.of(context).colorScheme;
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 480),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Container(
              width: 56,
              height: 56,
              decoration: BoxDecoration(
                color: colorScheme.primaryContainer,
                borderRadius: BorderRadius.circular(ScribeRadii.panel),
              ),
              alignment: Alignment.center,
              child: Icon(icon, color: colorScheme.primary, size: 28),
            ),
            const SizedBox(height: ScribeSpacing.x4),
            Text(
              title,
              textAlign: TextAlign.center,
              style: Theme.of(context).textTheme.titleMedium,
            ),
            const SizedBox(height: ScribeSpacing.x2),
            Text(
              message,
              textAlign: TextAlign.center,
              style: Theme.of(context).textTheme.bodySmall,
            ),
            if (action != null) ...<Widget>[
              const SizedBox(height: ScribeSpacing.x4),
              action!,
            ],
          ],
        ),
      ),
    );
  }
}

/// Centers forms on wide screens without giving narrow windows fixed widths.
/// The scroll surface stays mounted across navigation and resize.
class ScribePageBody extends StatelessWidget {
  const ScribePageBody({super.key, required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      final padding = constraints.maxWidth >= 1100
          ? const EdgeInsets.symmetric(
              horizontal: ScribeSpacing.x10,
              vertical: ScribeSpacing.x8,
            )
          : constraints.maxWidth >= 680
          ? const EdgeInsets.all(ScribeSpacing.x6)
          : const EdgeInsets.all(ScribeSpacing.x4);
      return SingleChildScrollView(
        primary: false,
        padding: padding,
        child: Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 1200),
            child: SizedBox(
              width: double.infinity,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: children,
              ),
            ),
          ),
        ),
      );
    },
  );
}

/// Keeps both panes in the same widget tree while changing their arrangement.
class ScribeAdaptivePair extends StatelessWidget {
  const ScribeAdaptivePair({
    super.key,
    required this.primary,
    required this.secondary,
    this.splitAt = 810,
    this.primaryShare = 0.58,
  });

  final Widget primary;
  final Widget secondary;
  final double splitAt;
  final double primaryShare;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      final split =
          constraints.maxWidth >= splitAt &&
          MediaQuery.textScalerOf(context).scale(14) <= 18;
      const gap = ScribeSpacing.x6;
      final width = constraints.maxWidth;
      final primaryWidth = split ? (width - gap) * primaryShare : width;
      return Wrap(
        spacing: gap,
        runSpacing: gap,
        children: <Widget>[
          SizedBox(width: primaryWidth, child: primary),
          SizedBox(
            width: split ? width - gap - primaryWidth : width,
            child: secondary,
          ),
        ],
      );
    },
  );
}

class ScribeMetric extends StatelessWidget {
  const ScribeMetric({super.key, required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) => DecoratedBox(
    decoration: BoxDecoration(
      color: ScribePalette.surfaceRaised,
      borderRadius: BorderRadius.circular(ScribeRadii.control),
      border: Border.all(color: ScribePalette.border),
    ),
    child: Padding(
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x4,
        vertical: ScribeSpacing.x3,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Text(value, style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: ScribeSpacing.x05),
          Text(label, style: Theme.of(context).textTheme.bodySmall),
        ],
      ),
    ),
  );
}

/// Compact semantic state label (icon + text, never colour alone).
///
/// Used for backend states, setup steps and model-presence badges so every
/// screen reports "ready / missing / downloading" the same way.
class ScribeStatusPill extends StatelessWidget {
  const ScribeStatusPill({
    super.key,
    required this.label,
    required this.kind,
    this.icon,
  });

  final String label;
  final ScribeStatusKind kind;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    final (foreground, background, defaultIcon) = switch (kind) {
      ScribeStatusKind.info => (
        ScribePalette.info,
        ScribePalette.infoSurface,
        Icons.info_outline,
      ),
      ScribeStatusKind.success => (
        ScribePalette.success,
        ScribePalette.successSurface,
        Icons.check_circle_outline,
      ),
      ScribeStatusKind.warning => (
        ScribePalette.amber,
        ScribePalette.amberSurface,
        Icons.warning_amber_outlined,
      ),
      ScribeStatusKind.error => (
        Theme.of(context).colorScheme.error,
        Theme.of(context).colorScheme.errorContainer,
        Icons.error_outline,
      ),
    };
    return Semantics(
      label: label,
      child: Container(
        padding: const EdgeInsets.symmetric(
          horizontal: ScribeSpacing.x2,
          vertical: ScribeSpacing.x1,
        ),
        decoration: BoxDecoration(
          color: background,
          borderRadius: BorderRadius.circular(ScribeRadii.control),
          border: Border.all(color: foreground.withValues(alpha: 0.22)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Icon(icon ?? defaultIcon, size: 14, color: foreground),
            const SizedBox(width: ScribeSpacing.x1),
            Text(
              label,
              style: Theme.of(context).textTheme.labelSmall
                  ?.copyWith(color: foreground, fontWeight: FontWeight.w600),
            ),
          ],
        ),
      ),
    );
  }
}

/// One step in a first-run/repair checklist.
class ScribeStepInfo {
  const ScribeStepInfo({
    required this.id,
    required this.label,
    this.detail,
    this.state = ScribeStepState.pending,
  });

  final String id;
  final String label;
  final String? detail;
  final ScribeStepState state;

  ScribeStepInfo copyWith({ScribeStepState? state}) => ScribeStepInfo(
    id: id,
    label: label,
    detail: detail,
    state: state ?? this.state,
  );
}

enum ScribeStepState { done, active, pending, failed, skipped }

/// Numbered checklist that makes long setups feel finite.
///
/// The wizard and the settings screen render the identical step model, so a
/// user who learned the flow once recognises it everywhere.
class ScribeStepList extends StatelessWidget {
  const ScribeStepList({super.key, required this.steps});

  final List<ScribeStepInfo> steps;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colorScheme = theme.colorScheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        for (var index = 0; index < steps.length; index++)
          Padding(
            padding: EdgeInsets.only(
              bottom: index == steps.length - 1 ? 0 : ScribeSpacing.x2,
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                _marker(theme, colorScheme, index + 1, steps[index].state),
                const SizedBox(width: ScribeSpacing.x3),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        steps[index].label,
                        key: ValueKey('setup-step-${steps[index].id}'),
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight:
                              steps[index].state == ScribeStepState.active
                              ? FontWeight.w600
                              : FontWeight.w500,
                          color: steps[index].state == ScribeStepState.pending
                              ? ScribePalette.neutralInk
                              : null,
                        ),
                      ),
                      if (steps[index].detail != null)
                        Text(
                          steps[index].detail!,
                          style: theme.textTheme.bodySmall,
                        ),
                    ],
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _marker(
    ThemeData theme,
    ColorScheme colorScheme,
    int number,
    ScribeStepState state,
  ) {
    final (background, foreground, icon) = switch (state) {
      ScribeStepState.done => (
        ScribePalette.successSurface,
        ScribePalette.success,
        Icons.check_rounded,
      ),
      ScribeStepState.active => (
        ScribePalette.mist,
        ScribePalette.forest,
        Icons.downloading_rounded,
      ),
      ScribeStepState.failed => (
        colorScheme.errorContainer,
        colorScheme.error,
        Icons.error_outline,
      ),
      ScribeStepState.skipped => (
        ScribePalette.surfaceMuted,
        ScribePalette.neutralInk,
        Icons.skip_next_rounded,
      ),
      ScribeStepState.pending => (
        ScribePalette.surfaceMuted,
        ScribePalette.neutralInk,
        null,
      ),
    };
    return Container(
      width: 26,
      height: 26,
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(
          color: state == ScribeStepState.active
              ? ScribePalette.forest
              : ScribePalette.border,
        ),
      ),
      alignment: Alignment.center,
      child: icon == null
          ? Text(
              '$number',
              style: theme.textTheme.labelSmall?.copyWith(color: foreground),
            )
          : Icon(icon, size: 15, color: foreground),
    );
  }
}

/// Quiet footer stating where managed data lives and what setup never does.
///
/// First-run copy must be concrete: people hesitate to click "download"
/// without knowing the location, the size, and whether their system changes.
class ScribeTrustFooter extends StatelessWidget {
  const ScribeTrustFooter({super.key, required this.points, this.trailing});

  final List<String> points;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(
                Icons.shield_outlined,
                size: 16,
                color: ScribePalette.mutedInk,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Text('安心说明', style: theme.textTheme.labelMedium),
            ],
          ),
          const SizedBox(height: ScribeSpacing.x2),
          for (final point in points)
            Padding(
              padding: const EdgeInsets.only(bottom: ScribeSpacing.x1),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  const Padding(
                    padding: EdgeInsets.only(top: ScribeSpacing.x15),
                    child: SizedBox(
                      width: 4,
                      height: 4,
                      child: DecoratedBox(
                        decoration: BoxDecoration(
                          color: ScribePalette.mutedInk,
                          shape: BoxShape.circle,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: ScribeSpacing.x2),
                  Expanded(
                    child: Text(point, style: theme.textTheme.bodySmall),
                  ),
                ],
              ),
            ),
          if (trailing != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x2),
            trailing!,
          ],
        ],
      ),
    );
  }
}

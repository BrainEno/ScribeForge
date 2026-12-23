import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../theme/scribe_theme.dart';

/// Responsive content wrapper for desktop dialogs (issue #223).
///
/// Caps dialog width and height relative to the current viewport so dialogs
/// remain readable and scrollable at 800x600 and 125%–150% text scale factors
/// instead of overflowing fixed pixel boxes.
class ResponsiveDialogBody extends StatelessWidget {
  const ResponsiveDialogBody({
    super.key,
    required this.child,
    this.maxWidth = ScribeBreakpoints.wideDialogMaxWidth,
    this.maxHeightRatio = ScribeBreakpoints.dialogMaxHeightRatio,
    this.scrollable = true,
  });

  final Widget child;
  final double maxWidth;
  final double maxHeightRatio;
  final bool scrollable;

  @override
  Widget build(BuildContext context) {
    final size = MediaQuery.sizeOf(context);
    final effectiveMaxWidth = math.max(
      280.0,
      math.min(maxWidth, size.width - ScribeSpacing.x8),
    );
    final effectiveMaxHeight = math.max(200.0, size.height * maxHeightRatio);

    final content = scrollable ? SingleChildScrollView(child: child) : child;

    return ConstrainedBox(
      constraints: BoxConstraints(
        maxWidth: effectiveMaxWidth,
        maxHeight: effectiveMaxHeight,
      ),
      child: SizedBox(width: effectiveMaxWidth, child: content),
    );
  }
}

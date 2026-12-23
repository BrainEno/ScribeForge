import 'dart:io';

import 'package:flutter/material.dart';

import '../../models/bbox_overlay.dart';
import '../../theme/scribe_theme.dart';
import '../../widgets/interactive_ocr_canvas.dart';

/// Synchronized Original vs Preprocessed split-screen lightbox for inspecting
/// aged or dense scanned pages during proofreading.
///
/// Features:
/// - Linked zoom & pan across both panes (toggleable).
/// - Quick zoom controls (50% – 600%) + Reset 1:1.
/// - Aged-scan visual filters (Normal / High Contrast / Invert).
/// - Toggleable OCR 1 / OCR 2 / Selection bounding-box overlays.
class SynchronizedSplitViewerDialog extends StatefulWidget {
  const SynchronizedSplitViewerDialog({
    super.key,
    required this.title,
    this.originalImagePath,
    this.preprocessedImagePath,
    this.originalWidget,
    this.preprocessedWidget,
    this.boxes = const <NormalizedBBox>[],
    this.initialSelectedBoxId,
  });

  final String title;
  final String? originalImagePath;
  final String? preprocessedImagePath;
  final Widget? originalWidget;
  final Widget? preprocessedWidget;
  final List<NormalizedBBox> boxes;
  final String? initialSelectedBoxId;

  @override
  State<SynchronizedSplitViewerDialog> createState() =>
      _SynchronizedSplitViewerDialogState();
}

class _SynchronizedSplitViewerDialogState
    extends State<SynchronizedSplitViewerDialog> {
  final TransformationController _leftController = TransformationController();
  final TransformationController _rightController = TransformationController();

  bool _syncPanZoom = true;
  bool _syncing = false;
  double _zoomScale = 1.0;
  OcrOverlaySettings _overlaySettings = const OcrOverlaySettings();
  String? _selectedBoxId;
  NormalizedBBox? _selectedBox;

  @override
  void initState() {
    super.initState();
    _selectedBoxId = widget.initialSelectedBoxId;
    _leftController.addListener(_onLeftTransformed);
    _rightController.addListener(_onRightTransformed);
  }

  @override
  void dispose() {
    _leftController
      ..removeListener(_onLeftTransformed)
      ..dispose();
    _rightController
      ..removeListener(_onRightTransformed)
      ..dispose();
    super.dispose();
  }

  void _onLeftTransformed() {
    if (_syncing) return;
    final scale = _leftController.value.getMaxScaleOnAxis();
    if ((scale - _zoomScale).abs() > 0.01) {
      setState(() => _zoomScale = scale);
    }
    if (!_syncPanZoom) return;
    _syncing = true;
    _rightController.value = _leftController.value.clone();
    _syncing = false;
  }

  void _onRightTransformed() {
    if (_syncing) return;
    final scale = _rightController.value.getMaxScaleOnAxis();
    if ((scale - _zoomScale).abs() > 0.01) {
      setState(() => _zoomScale = scale);
    }
    if (!_syncPanZoom) return;
    _syncing = true;
    _leftController.value = _rightController.value.clone();
    _syncing = false;
  }

  void _setZoom(double target) {
    final clamped = target.clamp(0.5, 6.0);
    final matrix = Matrix4.diagonal3Values(clamped, clamped, 1.0);
    _syncing = true;
    _leftController.value = matrix.clone();
    _rightController.value = matrix.clone();
    _syncing = false;
    setState(() => _zoomScale = clamped);
  }

  @override
  Widget build(BuildContext context) {
    return Dialog.fullscreen(
      child: Scaffold(
        backgroundColor: ScribePalette.imageBackdrop,
        appBar: AppBar(
          backgroundColor: ScribePalette.imageBackdrop,
          foregroundColor: ScribePalette.onImage,
          title: Text(
            widget.title,
            style: const TextStyle(color: ScribePalette.onImage),
          ),
          actions: <Widget>[
            IconButton(
              tooltip: '缩小',
              onPressed: () => _setZoom(_zoomScale - 0.5),
              icon: const Icon(Icons.zoom_out),
            ),
            Center(
              child: Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: ScribeSpacing.x15,
                ),
                child: Text(
                  '${(_zoomScale * 100).round()}%',
                  style: const TextStyle(
                    color: ScribePalette.onImage,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            ),
            IconButton(
              tooltip: '放大',
              onPressed: () => _setZoom(_zoomScale + 0.5),
              icon: const Icon(Icons.zoom_in),
            ),
            TextButton(
              onPressed: () => _setZoom(1.0),
              child: const Text(
                '重置 100%',
                style: TextStyle(color: ScribePalette.onImage),
              ),
            ),
            const SizedBox(width: 8),
            FilterChip(
              label: const Text('双图同步缩放'),
              selected: _syncPanZoom,
              onSelected: (v) => setState(() => _syncPanZoom = v),
            ),
            const SizedBox(width: 12),
          ],
        ),
        body: Column(
          children: <Widget>[
            _buildControlStrip(),
            Expanded(
              child: Row(
                children: <Widget>[
                  Expanded(
                    child: _buildPane(
                      label: '原始扫描图像',
                      controller: _leftController,
                      imageWidget: _resolveImage(
                        widget.originalWidget,
                        widget.originalImagePath,
                      ),
                    ),
                  ),
                  Container(
                    width: 1,
                    color: ScribePalette.onImage.withValues(alpha: 0.24),
                  ),
                  Expanded(
                    child: _buildPane(
                      label: 'OCR 预处理图像（叠加坐标框）',
                      controller: _rightController,
                      imageWidget: _resolveImage(
                        widget.preprocessedWidget,
                        widget.preprocessedImagePath,
                      ),
                    ),
                  ),
                ],
              ),
            ),
            if (_selectedBox != null) _buildSelectedBoxBar(_selectedBox!),
          ],
        ),
      ),
    );
  }

  Widget _buildControlStrip() {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x4,
        vertical: ScribeSpacing.x2,
      ),
      color: ScribePalette.ink.withValues(alpha: 0.26),
      child: Wrap(
        spacing: ScribeSpacing.x2,
        runSpacing: ScribeSpacing.x15,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: <Widget>[
          FilterChip(
            label: const Text('OCR 1 框'),
            selected: _overlaySettings.showOcr1,
            onSelected: (v) => setState(
              () => _overlaySettings = _overlaySettings.copyWith(showOcr1: v),
            ),
          ),
          FilterChip(
            label: const Text('OCR 2 框'),
            selected: _overlaySettings.showOcr2,
            onSelected: (v) => setState(
              () => _overlaySettings = _overlaySettings.copyWith(showOcr2: v),
            ),
          ),
          FilterChip(
            label: const Text('页眉页脚框'),
            selected: _overlaySettings.showFurniture,
            onSelected: (v) => setState(
              () => _overlaySettings = _overlaySettings.copyWith(
                showFurniture: v,
              ),
            ),
          ),
          SegmentedButton<ScanVisualFilter>(
            segments: const <ButtonSegment<ScanVisualFilter>>[
              ButtonSegment<ScanVisualFilter>(
                value: ScanVisualFilter.normal,
                label: Text('原色'),
              ),
              ButtonSegment<ScanVisualFilter>(
                value: ScanVisualFilter.highContrast,
                label: Text('高对比增强'),
              ),
              ButtonSegment<ScanVisualFilter>(
                value: ScanVisualFilter.invert,
                label: Text('反色查看'),
              ),
            ],
            selected: <ScanVisualFilter>{_overlaySettings.visualFilter},
            onSelectionChanged: (selection) {
              if (selection.isEmpty) return;
              setState(() {
                _overlaySettings = _overlaySettings.copyWith(
                  visualFilter: selection.first,
                );
              });
            },
          ),
        ],
      ),
    );
  }

  Widget _buildPane({
    required String label,
    required TransformationController controller,
    required Widget imageWidget,
  }) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Container(
          padding: const EdgeInsets.symmetric(
            horizontal: ScribeSpacing.x3,
            vertical: ScribeSpacing.x15,
          ),
          color: ScribePalette.ink.withValues(alpha: 0.38),
          child: Text(
            label,
            style: const TextStyle(
              color: ScribePalette.onImage,
              fontSize: ScribeType.caption,
              fontWeight: FontWeight.w600,
            ),
          ),
        ),
        Expanded(
          child: InteractiveViewer(
            transformationController: controller,
            minScale: 0.5,
            maxScale: 6.0,
            boundaryMargin: const EdgeInsets.all(ScribeSpacing.x10),
            child: Center(
              child: InteractiveOcrCanvas(
                imageChild: imageWidget,
                boxes: widget.boxes,
                settings: _overlaySettings,
                selectedBoxId: _selectedBoxId,
                onBoxSelected: (NormalizedBBox box) {
                  setState(() {
                    _selectedBoxId = box.id;
                    _selectedBox = box;
                  });
                },
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _resolveImage(Widget? customWidget, String? path) {
    if (customWidget != null) return customWidget;
    if (path != null && path.trim().isNotEmpty && File(path).existsSync()) {
      return Image.file(
        File(path),
        fit: BoxFit.contain,
        filterQuality: FilterQuality.medium,
      );
    }
    return const Padding(
      padding: EdgeInsets.all(ScribeSpacing.x8),
      child: Text('暂无可用页面图像', style: TextStyle(color: ScribePalette.onImage)),
    );
  }

  Widget _buildSelectedBoxBar(NormalizedBBox box) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x4,
        vertical: ScribeSpacing.x25,
      ),
      color: ScribePalette.paper,
      child: Row(
        children: <Widget>[
          Chip(label: Text(box.label.isNotEmpty ? box.label : box.id)),
          const SizedBox(width: ScribeSpacing.x3),
          Expanded(
            child: SelectableText(
              box.text.isNotEmpty ? box.text : '（无识别文本）',
              style: ScribeTheme.ocrReadingStyle(fontSize: ScribeType.body),
            ),
          ),
          if (box.confidence != null)
            Text(
              '置信度 ${(box.confidence! * 100).toStringAsFixed(1)}%',
              style: const TextStyle(
                fontSize: ScribeType.caption,
                color: ScribePalette.mutedInk,
              ),
            ),
        ],
      ),
    );
  }
}

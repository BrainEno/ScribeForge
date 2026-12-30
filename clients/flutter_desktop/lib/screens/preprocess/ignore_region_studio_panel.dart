import 'package:flutter/material.dart';

import '../../models/ignore_region_models.dart';
import '../../services/ignore_region_controller.dart';
import '../../services/pro_analysis_service.dart';
import '../../theme/scribe_theme.dart';
import '../../widgets/ignore_region_canvas.dart';

/// Full-featured Visual Ignore Regions Studio Panel (#321).
///
/// Combines:
/// - Built-in CJK literature & scan border presets
/// - Interactive page canvas with drag-to-draw and drag-to-move boxes
/// - Odd/even/all/first/last page scope parity controls
/// - Area safety ceiling monitor (35% warning, 60% hard guard)
/// - Full undo/redo history and region inspector list
/// - Optional SQLite project sync via [ProAnalysisService]
class IgnoreRegionStudioPanel extends StatefulWidget {
  const IgnoreRegionStudioPanel({
    super.key,
    this.controller,
    this.pageImage,
    this.impactSummary,
    this.onRegionsChanged,
    this.onApplyPressed,
    this.service,
    this.dbPath,
    this.projectId,
    this.totalPages,
  });

  final IgnoreRegionController? controller;
  final ImageProvider? pageImage;
  final IgnoreImpactPreviewSummary? impactSummary;
  final ValueChanged<List<VisualIgnoreRegion>>? onRegionsChanged;
  final ValueChanged<List<VisualIgnoreRegion>>? onApplyPressed;
  final ProAnalysisService? service;
  final String? dbPath;
  final int? projectId;
  final int? totalPages;

  @override
  State<IgnoreRegionStudioPanel> createState() =>
      _IgnoreRegionStudioPanelState();
}

class _IgnoreRegionStudioPanelState extends State<IgnoreRegionStudioPanel> {
  IgnoreRegionController? _internalController;
  bool _ownsController = false;
  bool _busy = false;
  int _requestGeneration = 0;
  String? _statusMessage;
  String? _errorMessage;
  IgnoreImpactPreviewSummary? _liveImpact;

  IgnoreRegionController get _ctrl => widget.controller ?? _internalController!;
  bool get _hasLiveStore =>
      widget.dbPath != null && widget.dbPath!.trim().isNotEmpty;
  ProAnalysisService get _svc => widget.service ?? ProAnalysisService();

  @override
  void initState() {
    super.initState();
    if (widget.controller == null) {
      _internalController = IgnoreRegionController(
        totalPages: widget.totalPages ?? 10,
      );
      _ownsController = true;
    } else if (widget.totalPages != null && widget.totalPages! > 0) {
      widget.controller!.setTotalPages(widget.totalPages!);
    }
    _ctrl.addListener(_onControllerChanged);
    if (_hasLiveStore) {
      _loadFromProject();
    }
  }

  @override
  void didUpdateWidget(covariant IgnoreRegionStudioPanel oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.controller != oldWidget.controller) {
      final IgnoreRegionController? oldCtrl =
          oldWidget.controller ?? _internalController;
      oldCtrl?.removeListener(_onControllerChanged);
      if (widget.controller == null && _internalController == null) {
        _internalController = IgnoreRegionController(
          totalPages: widget.totalPages ?? 10,
        );
        _ownsController = true;
      }
      _ctrl.addListener(_onControllerChanged);
    }
    if (widget.totalPages != null &&
        widget.totalPages != oldWidget.totalPages &&
        widget.totalPages! > 0) {
      _ctrl.setTotalPages(widget.totalPages!);
    }
    if (widget.dbPath != oldWidget.dbPath ||
        widget.projectId != oldWidget.projectId) {
      _requestGeneration += 1;
      _busy = false;
      _liveImpact = null;
      _errorMessage = null;
      _statusMessage = null;
      if (_hasLiveStore) {
        _loadFromProject(force: true);
      } else {
        _ctrl.replaceRegions(const <VisualIgnoreRegion>[]);
      }
    }
  }

  Future<void> _loadFromProject({bool force = false}) async {
    if (!_hasLiveStore || (_busy && !force)) return;
    final int gen = ++_requestGeneration;
    final String targetDb = widget.dbPath!;
    final int? targetProjectId = widget.projectId;
    setState(() {
      _busy = true;
      _errorMessage = null;
      _statusMessage = '正在从 SQLite 项目库加载忽略区域…';
    });
    try {
      final List<VisualIgnoreRegion> loaded = await _svc.loadIgnoreRegions(
        storePath: targetDb,
        projectId: targetProjectId,
      );
      if (!mounted || gen != _requestGeneration) return;
      _ctrl.replaceRegions(loaded);
      setState(() {
        _busy = false;
        _statusMessage = '已加载 ${loaded.length} 个项目忽略区域。';
      });
    } catch (e) {
      if (!mounted || gen != _requestGeneration) return;
      setState(() {
        _busy = false;
        _errorMessage = '加载忽略区域失败：$e';
      });
    }
  }

  Future<void> _syncToProject() async {
    if (!_hasLiveStore || _busy) return;
    final int gen = ++_requestGeneration;
    final String targetDb = widget.dbPath!;
    final int? targetProjectId = widget.projectId;
    final List<VisualIgnoreRegion> snapshot = _ctrl.regions.toList(
      growable: false,
    );
    setState(() {
      _busy = true;
      _errorMessage = null;
      _statusMessage = '正在原子保存到项目库…';
    });
    try {
      final List<VisualIgnoreRegion> saved = await _svc.syncIgnoreRegions(
        storePath: targetDb,
        projectId: targetProjectId,
        regions: snapshot,
      );
      if (!mounted || gen != _requestGeneration) return;
      setState(() {
        _busy = false;
        _statusMessage = '已原子保存 ${saved.length} 个忽略区域，导出与组装将自动生效。';
      });
    } catch (e) {
      if (!mounted || gen != _requestGeneration) return;
      setState(() {
        _busy = false;
        _errorMessage = '保存忽略区域失败：$e';
      });
    }
  }

  Future<void> _previewImpact() async {
    if (!_hasLiveStore || _busy) return;
    final int gen = ++_requestGeneration;
    final String targetDb = widget.dbPath!;
    final int? targetProjectId = widget.projectId;
    final List<VisualIgnoreRegion> snapshot = _ctrl.regions.toList(
      growable: false,
    );
    setState(() {
      _busy = true;
      _errorMessage = null;
      _statusMessage = '正在同步并预演全书 OCR 影响…';
    });
    try {
      await _svc.syncIgnoreRegions(
        storePath: targetDb,
        projectId: targetProjectId,
        regions: snapshot,
      );
      if (!mounted || gen != _requestGeneration) return;
      final IgnoreImpactPreviewSummary summary = await _svc
          .previewIgnoreRegionsImpact(
            storePath: targetDb,
            projectId: targetProjectId,
          );
      if (!mounted || gen != _requestGeneration) return;
      setState(() {
        _liveImpact = summary;
        _busy = false;
        _statusMessage = summary.highSeverityWarningCount > 0
            ? '预演发现 ${summary.highSeverityWarningCount} 项高风险遮罩告警，请检查后再导出。'
            : '预演完成：将过滤 ${summary.totalExcludedLines}/${summary.totalLinesBefore} 行。';
      });
    } catch (e) {
      if (!mounted || gen != _requestGeneration) return;
      setState(() {
        _busy = false;
        _errorMessage = '预演忽略区域影响失败：$e';
      });
    }
  }

  Future<void> _autoSuggest() async {
    if (!_hasLiveStore || _busy) return;
    final int gen = ++_requestGeneration;
    final String targetDb = widget.dbPath!;
    final int? targetProjectId = widget.projectId;
    setState(() {
      _busy = true;
      _errorMessage = null;
      _statusMessage = '正在自动聚类页眉/页脚候选区域…';
    });
    try {
      final List<VisualIgnoreRegion> suggested = await _svc
          .suggestIgnoreRegions(
            storePath: targetDb,
            projectId: targetProjectId,
          );
      if (!mounted || gen != _requestGeneration) return;
      for (final VisualIgnoreRegion region in suggested) {
        _ctrl.upsertRegion(region);
      }
      setState(() {
        _busy = false;
        _statusMessage = suggested.isEmpty
            ? '未发现高频重复页眉/页脚候选区。'
            : '已自动添加 ${suggested.length} 个高频噪声候选区域。';
      });
    } catch (e) {
      if (!mounted || gen != _requestGeneration) return;
      setState(() {
        _busy = false;
        _errorMessage = '自动发现候选区失败：$e';
      });
    }
  }

  @override
  void dispose() {
    _requestGeneration += 1;
    _ctrl.removeListener(_onControllerChanged);
    if (_ownsController) {
      _internalController?.dispose();
    }
    super.dispose();
  }

  void _onControllerChanged() {
    if (mounted) {
      setState(() {});
    }
    widget.onRegionsChanged?.call(_ctrl.regions.toList(growable: false));
  }

  @override
  Widget build(BuildContext context) {
    final double areaPct = _ctrl.maskedAreaRatioOnCurrentPage * 100.0;
    final bool overCeiling = _ctrl.isCurrentPageOverSafetyCeiling;
    final bool isWarning = _ctrl.isCurrentPageAreaWarning;
    final Color safetyBg = overCeiling
        ? ScribePalette.sealVermilion.withValues(alpha: 0.14)
        : isWarning
        ? ScribePalette.amberSurface
        : ScribePalette.successSurface;
    final Color safetyFg = overCeiling
        ? ScribePalette.sealVermilion
        : isWarning
        ? ScribePalette.amber
        : ScribePalette.success;

    return Container(
      decoration: BoxDecoration(
        color: ScribePalette.paper,
        borderRadius: BorderRadius.circular(ScribeRadii.panel),
        border: Border.all(color: ScribePalette.border),
      ),
      padding: const EdgeInsets.all(ScribeSpacing.x5),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          _buildHeaderRow(areaPct, safetyBg, safetyFg, overCeiling),
          if (_hasLiveStore) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x2),
            _buildProjectSyncBar(),
          ],
          const SizedBox(height: ScribeSpacing.x3),
          _buildPresetStrip(),
          const SizedBox(height: ScribeSpacing.x3),
          _buildDrawingToolbar(),
          const SizedBox(height: ScribeSpacing.x3),
          LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) {
              final bool compact = constraints.maxWidth < 720;
              final Widget canvasPane = SizedBox(
                height: 400,
                child: IgnoreRegionCanvas(
                  regions: _ctrl.activeRegionsOnCurrentPage,
                  selectedRegionId: _ctrl.selectedRegionId,
                  activeCategory: _ctrl.activeCategory,
                  pageNumber: _ctrl.currentPageNumber,
                  pageImage: widget.pageImage,
                  onDrawRegion: _ctrl.addDrawnRect,
                  onSelectRegion: _ctrl.selectRegion,
                  onMoveRegion: _ctrl.updateRegionRect,
                ),
              );
              final Widget inspectorPane = _buildInspectorPane(overCeiling);
              if (compact) {
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: <Widget>[
                    canvasPane,
                    const SizedBox(height: ScribeSpacing.x3),
                    inspectorPane,
                  ],
                );
              }
              return Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Expanded(flex: 5, child: canvasPane),
                  const SizedBox(width: ScribeSpacing.x4),
                  Expanded(flex: 4, child: inspectorPane),
                ],
              );
            },
          ),
        ],
      ),
    );
  }

  Widget _buildHeaderRow(
    double areaPct,
    Color safetyBg,
    Color safetyFg,
    bool overCeiling,
  ) {
    final String parityLabel = _ctrl.currentPageNumber.isOdd ? '奇数页' : '偶数页';
    return Wrap(
      spacing: ScribeSpacing.x2,
      runSpacing: ScribeSpacing.x2,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: <Widget>[
        const Icon(Icons.layers_clear_outlined, color: ScribePalette.forest),
        const Text(
          '可视化忽略区域遮罩工作室',
          style: TextStyle(
            fontSize: ScribeType.headline,
            fontWeight: FontWeight.w600,
            color: ScribePalette.ink,
          ),
        ),
        Container(
          key: const Key('ignore_page_parity_badge'),
          padding: const EdgeInsets.symmetric(
            horizontal: ScribeSpacing.x25,
            vertical: ScribeSpacing.x1,
          ),
          decoration: BoxDecoration(
            color: ScribePalette.mist,
            borderRadius: BorderRadius.circular(ScribeRadii.chip),
          ),
          child: Text(
            '第 ${_ctrl.currentPageNumber}/${_ctrl.totalPages} 页 · $parityLabel',
            style: const TextStyle(
              fontSize: ScribeType.caption,
              fontWeight: FontWeight.w600,
              color: ScribePalette.forest,
            ),
          ),
        ),
        Container(
          key: const Key('ignore_area_safety_badge'),
          padding: const EdgeInsets.symmetric(
            horizontal: ScribeSpacing.x25,
            vertical: ScribeSpacing.x1,
          ),
          decoration: BoxDecoration(
            color: safetyBg,
            borderRadius: BorderRadius.circular(ScribeRadii.chip),
          ),
          child: Text(
            overCeiling
                ? '遮罩超限 ${areaPct.toStringAsFixed(1)}% (>60%)'
                : '本页遮罩面积 ${areaPct.toStringAsFixed(1)}%',
            style: TextStyle(
              fontSize: ScribeType.caption,
              fontWeight: FontWeight.w600,
              color: safetyFg,
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildPresetStrip() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        const Text(
          '一键预设模板',
          style: TextStyle(
            fontSize: ScribeType.label,
            fontWeight: FontWeight.w600,
            color: ScribePalette.mutedInk,
          ),
        ),
        const SizedBox(height: ScribeSpacing.x15),
        Wrap(
          spacing: ScribeSpacing.x2,
          runSpacing: ScribeSpacing.x15,
          children: IgnoreRegionPreset.builtInPresets.map((
            IgnoreRegionPreset preset,
          ) {
            return ActionChip(
              key: Key('preset_chip_${preset.presetId}'),
              avatar: const Icon(
                Icons.auto_awesome_mosaic_outlined,
                size: 16,
                color: ScribePalette.forest,
              ),
              label: Text(preset.nameZh),
              tooltip: preset.descriptionZh,
              onPressed: () => _ctrl.applyPreset(preset),
            );
          }).toList(),
        ),
      ],
    );
  }

  Widget _buildDrawingToolbar() {
    const List<IgnoreRegionCategory> primaryCategories = <IgnoreRegionCategory>[
      IgnoreRegionCategory.header,
      IgnoreRegionCategory.footer,
      IgnoreRegionCategory.pageNumber,
      IgnoreRegionCategory.stamp,
      IgnoreRegionCategory.gutterShadow,
      IgnoreRegionCategory.scanBorder,
    ];
    const List<PageScopeKind> quickScopes = <PageScopeKind>[
      PageScopeKind.all,
      PageScopeKind.odd,
      PageScopeKind.even,
      PageScopeKind.first,
      PageScopeKind.last,
    ];

    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceRaised,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Wrap(
        spacing: ScribeSpacing.x3,
        runSpacing: ScribeSpacing.x2,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: <Widget>[
          Row(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              IconButton(
                key: const Key('ignore_prev_page_btn'),
                tooltip: '上一页',
                onPressed: _ctrl.currentPageIndex > 0
                    ? _ctrl.previousPage
                    : null,
                icon: const Icon(Icons.chevron_left),
              ),
              IconButton(
                key: const Key('ignore_next_page_btn'),
                tooltip: '下一页',
                onPressed: _ctrl.currentPageIndex < _ctrl.totalPages - 1
                    ? _ctrl.nextPage
                    : null,
                icon: const Icon(Icons.chevron_right),
              ),
              const SizedBox(width: ScribeSpacing.x1),
              IconButton(
                key: const Key('ignore_undo_btn'),
                tooltip: '撤销',
                onPressed: _ctrl.canUndo ? _ctrl.undo : null,
                icon: const Icon(Icons.undo),
              ),
              IconButton(
                key: const Key('ignore_redo_btn'),
                tooltip: '重做',
                onPressed: _ctrl.canRedo ? _ctrl.redo : null,
                icon: const Icon(Icons.redo),
              ),
            ],
          ),
          Wrap(
            spacing: ScribeSpacing.x1,
            children: primaryCategories.map((IgnoreRegionCategory cat) {
              final bool selected = _ctrl.activeCategory == cat;
              return ChoiceChip(
                key: Key('cat_chip_${cat.name}'),
                label: Text(cat.labelZh),
                selected: selected,
                onSelected: (_) => _ctrl.setActiveCategory(cat),
              );
            }).toList(),
          ),
          DropdownButton<PageScopeKind>(
            key: const Key('ignore_scope_dropdown'),
            value: quickScopes.contains(_ctrl.activeScopeKind)
                ? _ctrl.activeScopeKind
                : PageScopeKind.all,
            underline: const SizedBox.shrink(),
            items: quickScopes
                .map(
                  (PageScopeKind kind) => DropdownMenuItem<PageScopeKind>(
                    value: kind,
                    child: Text('范围: ${kind.labelZh}'),
                  ),
                )
                .toList(),
            onChanged: (PageScopeKind? next) {
              if (next != null) {
                _ctrl.setActiveScopeKind(next);
              }
            },
          ),
        ],
      ),
    );
  }

  Widget _buildProjectSyncBar() {
    final bool hasError = _errorMessage != null;
    return Container(
      key: const Key('ignore_project_sync_bar'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(
        horizontal: ScribeSpacing.x3,
        vertical: ScribeSpacing.x2,
      ),
      decoration: BoxDecoration(
        color: hasError
            ? ScribePalette.sealVermilion.withValues(alpha: 0.10)
            : ScribePalette.surfaceMuted,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
        border: Border.all(
          color: hasError ? ScribePalette.sealVermilion : ScribePalette.border,
        ),
      ),
      child: Wrap(
        spacing: ScribeSpacing.x2,
        runSpacing: ScribeSpacing.x15,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: <Widget>[
          Icon(
            hasError ? Icons.error_outline : Icons.storage_outlined,
            size: 16,
            color: hasError
                ? ScribePalette.sealVermilion
                : ScribePalette.forest,
          ),
          Text(
            _errorMessage ?? _statusMessage ?? '已连接真实 SQLite 项目库',
            style: TextStyle(
              fontSize: ScribeType.caption,
              color: hasError ? ScribePalette.sealVermilion : ScribePalette.ink,
            ),
          ),
          OutlinedButton.icon(
            key: const Key('ignore_sync_reload_btn'),
            onPressed: _busy ? null : _loadFromProject,
            icon: const Icon(Icons.refresh, size: 15),
            label: const Text('重新加载'),
          ),
          OutlinedButton.icon(
            key: const Key('ignore_sync_suggest_btn'),
            onPressed: _busy ? null : _autoSuggest,
            icon: const Icon(Icons.auto_fix_high_outlined, size: 15),
            label: const Text('自动发现页眉页脚'),
          ),
          OutlinedButton.icon(
            key: const Key('ignore_sync_preview_btn'),
            onPressed: _busy ? null : _previewImpact,
            icon: const Icon(Icons.preview_outlined, size: 15),
            label: const Text('预演全书影响'),
          ),
        ],
      ),
    );
  }

  Widget _buildInspectorPane(bool overCeiling) {
    final List<VisualIgnoreRegion> allRegions = _ctrl.regions.toList();
    final IgnoreImpactPreviewSummary? effectiveImpact =
        _liveImpact ?? widget.impactSummary;
    final bool canApply =
        !overCeiling &&
        !_busy &&
        (widget.onApplyPressed != null || _hasLiveStore);
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x3),
      decoration: BoxDecoration(
        color: ScribePalette.surfaceMuted,
        borderRadius: BorderRadius.circular(ScribeRadii.card),
        border: Border.all(color: ScribePalette.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Row(
            children: <Widget>[
              Expanded(
                child: Text(
                  '忽略区域列表 (${allRegions.length})',
                  style: const TextStyle(
                    fontSize: ScribeType.body,
                    fontWeight: FontWeight.w600,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
              if (allRegions.isNotEmpty)
                TextButton(
                  key: const Key('ignore_clear_all_btn'),
                  onPressed: _ctrl.clearAllRegions,
                  child: const Text('清空'),
                ),
            ],
          ),
          if (effectiveImpact != null) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x15),
            _buildImpactBanner(effectiveImpact),
          ],
          const SizedBox(height: ScribeSpacing.x2),
          if (allRegions.isEmpty)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: ScribeSpacing.x6),
              child: Text(
                '在左侧书页画布上拖拽即可框选忽略区域，或点击上方一键预设模板。',
                style: TextStyle(
                  fontSize: ScribeType.label,
                  color: ScribePalette.mutedInk,
                ),
                textAlign: TextAlign.center,
              ),
            )
          else
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 280),
              child: ListView.separated(
                shrinkWrap: true,
                itemCount: allRegions.length,
                separatorBuilder: (BuildContext context, int index) =>
                    const SizedBox(height: ScribeSpacing.x15),
                itemBuilder: (BuildContext context, int index) {
                  return _buildRegionCard(allRegions[index]);
                },
              ),
            ),
          const SizedBox(height: ScribeSpacing.x3),
          FilledButton.icon(
            key: const Key('ignore_apply_btn'),
            onPressed: !canApply
                ? null
                : () {
                    if (widget.onApplyPressed != null) {
                      widget.onApplyPressed!.call(allRegions);
                    } else if (_hasLiveStore) {
                      _syncToProject();
                    }
                  },
            icon: const Icon(Icons.check_circle_outline),
            label: Text(overCeiling ? '遮罩面积超限（>60%），禁止应用' : '保存并应用忽略区域'),
          ),
        ],
      ),
    );
  }

  Widget _buildImpactBanner(IgnoreImpactPreviewSummary summary) {
    return Container(
      padding: const EdgeInsets.all(ScribeSpacing.x25),
      decoration: BoxDecoration(
        color: ScribePalette.infoSurface,
        borderRadius: BorderRadius.circular(ScribeRadii.control),
      ),
      child: Text(
        '预演影响：共 ${summary.totalPages} 页，将排除 '
        '${summary.totalExcludedLines} 行'
        '（${summary.totalLinesBefore} → ${summary.totalLinesAfter}）',
        style: const TextStyle(
          fontSize: ScribeType.caption,
          color: ScribePalette.info,
          fontWeight: FontWeight.w600,
        ),
      ),
    );
  }

  Widget _buildRegionCard(VisualIgnoreRegion region) {
    final bool selected = region.regionId == _ctrl.selectedRegionId;
    final bool appliesHere = region.scope.matchesPage(
      _ctrl.currentPageIndex,
      totalPages: _ctrl.totalPages,
    );
    return InkWell(
      onTap: () => _ctrl.selectRegion(region.regionId),
      borderRadius: BorderRadius.circular(ScribeRadii.control),
      child: Container(
        key: Key('region_card_${region.regionId}'),
        padding: const EdgeInsets.symmetric(
          horizontal: ScribeSpacing.x25,
          vertical: ScribeSpacing.x2,
        ),
        decoration: BoxDecoration(
          color: selected ? ScribePalette.mist : ScribePalette.paper,
          borderRadius: BorderRadius.circular(ScribeRadii.control),
          border: Border.all(
            color: selected ? ScribePalette.forest : ScribePalette.border,
          ),
        ),
        child: Row(
          children: <Widget>[
            Container(
              width: 10,
              height: 32,
              decoration: BoxDecoration(
                color: region.enabled
                    ? region.category.accentColor
                    : ScribePalette.border,
                borderRadius: BorderRadius.circular(ScribeRadii.chip),
              ),
            ),
            const SizedBox(width: ScribeSpacing.x2),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    region.name,
                    style: TextStyle(
                      fontSize: ScribeType.label,
                      fontWeight: FontWeight.w600,
                      color: region.enabled
                          ? ScribePalette.ink
                          : ScribePalette.mutedInk,
                      decoration: region.enabled
                          ? null
                          : TextDecoration.lineThrough,
                    ),
                  ),
                  Text(
                    '${region.category.labelZh} · '
                    '${region.scope.displayLabelZh}'
                    '${appliesHere ? ' · 本页生效' : ' · 本页未命中'}',
                    style: const TextStyle(
                      fontSize: ScribeType.micro,
                      color: ScribePalette.mutedInk,
                    ),
                  ),
                ],
              ),
            ),
            IconButton(
              key: Key('toggle_region_${region.regionId}'),
              tooltip: region.enabled ? '禁用' : '启用',
              icon: Icon(
                region.enabled
                    ? Icons.visibility_outlined
                    : Icons.visibility_off_outlined,
                size: 18,
              ),
              onPressed: () => _ctrl.toggleRegionEnabled(region.regionId),
            ),
            IconButton(
              key: Key('delete_region_${region.regionId}'),
              tooltip: '删除',
              icon: const Icon(Icons.delete_outline, size: 18),
              onPressed: () => _ctrl.removeRegion(region.regionId),
            ),
          ],
        ),
      ),
    );
  }
}

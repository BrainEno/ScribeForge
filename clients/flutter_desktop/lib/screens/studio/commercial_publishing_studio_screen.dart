import 'package:flutter/material.dart';

import '../../models/book_preflight_model.dart';
import '../../models/commercial_workspace_models.dart';
import '../../models/layout_structure_inspector.dart';
import '../../models/publishing_theme_catalog.dart';
import '../../models/scan_restoration_lab.dart';
import '../../services/pro_analysis_service.dart';
import '../../theme/scribe_theme.dart';
import '../export/book_preflight_panel.dart';
import '../export/distribution_readiness_panel.dart';
import '../export/publishing_theme_studio.dart';
import '../preprocess/ignore_region_studio_panel.dart';
import '../preprocess/scan_restoration_lab_panel.dart';
import '../proofing/batch_proofing_studio_panel.dart';
import '../structure/layout_structure_panel.dart';
import '../structure/toc_and_footnote_inspector.dart';
import 'commercial_maturity_dashboard_panel.dart';
import 'commercial_release_exporter_panel.dart';
import 'cross_page_continuity_panel.dart';
import 'glossary_and_benchmark_panel.dart';
import 'glossary_manager_panel.dart';
import 'large_book_batch_ops_panel.dart';
import 'scan_calibration_panel.dart';

/// Unified Commercial Publishing Studio integrating all 4 digitization pillars:
/// 1. Old-Book Scan Restoration Lab
/// 2. Layout Reading Order, Noise Quarantine, TOC & Footnote Inspector
/// 3. Batch Proofreading, Editorial Typography & Glossary Drift
/// 4. Publishing Theme Studio, 6-Dimension Preflight & 5-Store Distribution
class CommercialPublishingStudioScreen extends StatefulWidget {
  const CommercialPublishingStudioScreen({
    super.key,
    required this.bookTitle,
    required this.layoutSnapshot,
    required this.overlayBlocks,
    required this.tocNodes,
    required this.footnotes,
    required this.proofingSuggestions,
    required this.driftItems,
    required this.preflightScorecard,
    required this.distributionChannels,
    this.scanAuditSummary,
    this.benchmark,
    this.onJumpToPage,
    this.onApplyProfile,
    this.onThemeSelected,
    this.storePath,
    this.projectId,
    this.analysisService,
    this.isLiveProjectMode = false,
  });

  final String bookTitle;
  final ScanAuditSummary? scanAuditSummary;
  final LayoutAnalysisSnapshot layoutSnapshot;
  final List<LayoutOverlayBlock> overlayBlocks;
  final List<TocNodeItem> tocNodes;
  final List<FootnoteLinkItem> footnotes;
  final List<ProofingRuleSuggestionItem> proofingSuggestions;
  final List<GlossaryDriftItem> driftItems;
  final BenchmarkScorecardModel? benchmark;
  final BookPreflightScorecard preflightScorecard;
  final List<StoreDistributionItem> distributionChannels;
  final ValueChanged<int>? onJumpToPage;
  final ValueChanged<RestorationProfile>? onApplyProfile;
  final ValueChanged<PublishingThemeItem>? onThemeSelected;
  final String? storePath;
  final int? projectId;
  final ProAnalysisService? analysisService;
  final bool isLiveProjectMode;

  @override
  State<CommercialPublishingStudioScreen> createState() =>
      _CommercialPublishingStudioScreenState();
}

class _CommercialPublishingStudioScreenState
    extends State<CommercialPublishingStudioScreen> {
  int _activeTab = 0;
  bool _loadingLive = false;
  String? _liveStatusMessage;
  String? _liveError;
  ProjectStudioSnapshot? _liveSnapshot;

  @override
  void initState() {
    super.initState();
    if (widget.isLiveProjectMode &&
        widget.storePath != null &&
        widget.storePath!.trim().isNotEmpty) {
      _refreshLiveProject();
    }
  }

  Future<void> _refreshLiveProject() async {
    final store = widget.storePath;
    if (store == null || store.trim().isEmpty) return;
    setState(() {
      _loadingLive = true;
      _liveError = null;
      _liveStatusMessage = '正在从 SQLite 项目库读取真实 OCR 与校对记录…';
    });
    final svc = widget.analysisService ?? ProAnalysisService();
    try {
      final snap = await svc.loadProjectStudioSnapshot(
        store,
        projectId: widget.projectId,
      );
      if (!mounted) return;
      setState(() {
        _liveSnapshot = snap;
        _loadingLive = false;
        _liveStatusMessage = snap.hasRealOcr
            ? '已连接真实项目「${snap.bookTitle}」(${snap.pageCount} 页 / ${snap.ocrBlockCount} 个 OCR 块)'
            : (snap.message.isNotEmpty
                  ? snap.message
                  : '当前项目尚无真实 OCR 数据，请先在「处理」页执行 OCR。');
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loadingLive = false;
        _liveError = '读取真实项目数据失败：$e';
      });
    }
  }

  static const List<String> _tabs = <String>[
    '1. 旧书修复',
    '2. 版面与结构',
    '3. 批量校对与专名',
    '4. 主题与商业发行',
    '5. 自适应校准',
    '6. 跨页连续性',
    '7. SQLite 术语库',
    '8. 多格式发行包',
    '9. 成熟度总览',
    '10. 批量校对工作台',
    '11. 忽略区域遮罩',
  ];

  @override
  Widget build(BuildContext context) {
    return Container(
      color: ScribePalette.canvas,
      padding: const EdgeInsets.all(ScribeSpacing.x5),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              const Icon(
                Icons.auto_stories_outlined,
                color: ScribePalette.forest,
              ),
              const SizedBox(width: ScribeSpacing.x2),
              Expanded(
                child: Text(
                  '商业出版工作台 · ${widget.bookTitle}',
                  style: const TextStyle(
                    fontSize: ScribeType.title,
                    fontWeight: FontWeight.w700,
                    color: ScribePalette.ink,
                  ),
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: ScribeSpacing.x3,
                  vertical: ScribeSpacing.x15,
                ),
                decoration: BoxDecoration(
                  color: ScribePalette.mist,
                  borderRadius: BorderRadius.circular(ScribeRadii.chip),
                ),
                child: Text(
                  'Preflight ${widget.preflightScorecard.overallScore.toStringAsFixed(1)} (${widget.preflightScorecard.grade})',
                  style: const TextStyle(
                    fontSize: ScribeType.caption,
                    fontWeight: FontWeight.w700,
                    color: ScribePalette.forest,
                  ),
                ),
              ),
            ],
          ),
          if (widget.isLiveProjectMode) ...<Widget>[
            const SizedBox(height: ScribeSpacing.x2),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(
                horizontal: ScribeSpacing.x3,
                vertical: ScribeSpacing.x2,
              ),
              decoration: BoxDecoration(
                color: _liveError != null
                    ? Theme.of(context).colorScheme.errorContainer
                    : ScribePalette.surfaceMuted,
                borderRadius: BorderRadius.circular(ScribeRadii.control),
                border: Border.all(
                  color: _liveError != null
                      ? Theme.of(context).colorScheme.error
                      : ScribePalette.border,
                ),
              ),
              child: Row(
                children: <Widget>[
                  Icon(
                    _liveError != null
                        ? Icons.error_outline
                        : (_liveSnapshot?.hasRealOcr == true
                              ? Icons.verified_outlined
                              : Icons.info_outline),
                    size: 16,
                    color: _liveError != null
                        ? Theme.of(context).colorScheme.error
                        : ScribePalette.forest,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      _liveError ??
                          _liveStatusMessage ??
                          '商业出版工作室已接入真实项目工作区（不使用静态演示数据冒充分析结果）。',
                      style: const TextStyle(fontSize: ScribeType.caption),
                    ),
                  ),
                  if (_loadingLive)
                    const SizedBox(
                      width: 14,
                      height: 14,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  else
                    TextButton.icon(
                      onPressed: _refreshLiveProject,
                      icon: const Icon(Icons.refresh, size: 15),
                      label: const Text('刷新真实数据'),
                    ),
                ],
              ),
            ),
          ],
          const SizedBox(height: ScribeSpacing.x4),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Row(
              children: List<Widget>.generate(_tabs.length, (idx) {
                final selected = _activeTab == idx;
                return Padding(
                  padding: EdgeInsets.only(
                    right: idx < _tabs.length - 1 ? ScribeSpacing.x2 : 0,
                  ),
                  child: ChoiceChip(
                    label: Text(_tabs[idx]),
                    selected: selected,
                    selectedColor: ScribePalette.mist,
                    labelStyle: TextStyle(
                      fontSize: ScribeType.label,
                      fontWeight: selected ? FontWeight.w600 : FontWeight.w400,
                      color: selected
                          ? ScribePalette.forest
                          : ScribePalette.ink,
                    ),
                    onSelected: (_) => setState(() => _activeTab = idx),
                  ),
                );
              }),
            ),
          ),
          const SizedBox(height: ScribeSpacing.x4),
          Expanded(
            child: _activeTab >= 4
                ? _buildActiveSection()
                : SingleChildScrollView(child: _buildActiveSection()),
          ),
        ],
      ),
    );
  }

  Widget _buildActiveSection() {
    final svc = widget.analysisService;
    final dbPath = widget.storePath;
    final projectId = widget.projectId ?? 1;
    switch (_activeTab) {
      case 0:
        return ScanRestorationLabPanel(
          auditSummary: widget.scanAuditSummary,
          onApplyProfile: widget.onApplyProfile,
        );
      case 1:
        return Column(
          children: <Widget>[
            LayoutStructurePanel(
              snapshot: widget.layoutSnapshot,
              blocks: widget.overlayBlocks,
            ),
            const SizedBox(height: ScribeSpacing.x4),
            TocAndFootnoteInspector(
              tocNodes: widget.tocNodes,
              footnotes: widget.footnotes,
              onJumpToPage: widget.onJumpToPage,
            ),
          ],
        );
      case 2:
        return Column(
          children: <Widget>[
            BatchProofingStudioPanel(
              suggestions: widget.proofingSuggestions,
              onJumpToPage: widget.onJumpToPage,
            ),
            const SizedBox(height: ScribeSpacing.x4),
            GlossaryAndBenchmarkPanel(
              driftItems: widget.driftItems,
              benchmark: widget.benchmark,
              onJumpToPage: widget.onJumpToPage,
            ),
          ],
        );
      case 3:
        return Column(
          children: <Widget>[
            PublishingThemeStudio(onThemeSelected: widget.onThemeSelected),
            const SizedBox(height: ScribeSpacing.x4),
            BookPreflightPanel(
              scorecard: widget.preflightScorecard,
              onJumpToPage: widget.onJumpToPage,
            ),
            const SizedBox(height: ScribeSpacing.x4),
            DistributionReadinessPanel(channels: widget.distributionChannels),
          ],
        );
      case 4:
        return ScanCalibrationPanel(
          service: svc,
          dbPath: dbPath,
          projectId: projectId,
        );
      case 5:
        return CrossPageContinuityPanel(
          service: svc,
          dbPath: dbPath,
          projectId: projectId,
          onJumpToPage: widget.onJumpToPage,
        );
      case 6:
        return GlossaryManagerPanel(
          service: svc,
          dbPath: dbPath,
          projectId: projectId,
        );
      case 7:
        return CommercialReleaseExporterPanel(
          service: svc,
          initialTitle: widget.bookTitle,
          dbPath: dbPath,
          projectId: projectId,
        );
      case 8:
        return CommercialMaturityDashboardPanel(
          service: svc,
          dbPath: dbPath,
          projectId: projectId,
          onNavigateTab: (idx) => setState(() => _activeTab = idx),
        );
      case 9:
        return LargeBookBatchOpsPanel(
          service: svc,
          dbPath: dbPath,
          projectId: projectId,
          onJumpToPage: widget.onJumpToPage,
        );
      default:
        return SingleChildScrollView(
          child: IgnoreRegionStudioPanel(
            service: svc,
            dbPath: dbPath,
            projectId: projectId,
            totalPages: _liveSnapshot?.pageCount,
          ),
        );
    }
  }
}

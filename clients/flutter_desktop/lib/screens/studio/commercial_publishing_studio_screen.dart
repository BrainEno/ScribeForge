import 'package:flutter/material.dart';

import '../../models/book_preflight_model.dart';
import '../../models/commercial_workspace_models.dart';
import '../../models/layout_structure_inspector.dart';
import '../../models/publishing_theme_catalog.dart';
import '../../models/scan_restoration_lab.dart';
import '../../theme/scribe_theme.dart';
import '../export/book_preflight_panel.dart';
import '../export/distribution_readiness_panel.dart';
import '../export/publishing_theme_studio.dart';
import '../preprocess/scan_restoration_lab_panel.dart';
import '../proofing/batch_proofing_studio_panel.dart';
import '../structure/layout_structure_panel.dart';
import '../structure/toc_and_footnote_inspector.dart';
import 'glossary_and_benchmark_panel.dart';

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

  @override
  State<CommercialPublishingStudioScreen> createState() =>
      _CommercialPublishingStudioScreenState();
}

class _CommercialPublishingStudioScreenState
    extends State<CommercialPublishingStudioScreen> {
  int _activeTab = 0;

  static const List<String> _tabs = <String>[
    '1. 旧书修复',
    '2. 版面与结构',
    '3. 批量校对与专名',
    '4. 主题与商业发行',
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
          const SizedBox(height: ScribeSpacing.x4),
          Wrap(
            spacing: ScribeSpacing.x2,
            runSpacing: ScribeSpacing.x2,
            children: List<Widget>.generate(_tabs.length, (idx) {
              final selected = _activeTab == idx;
              return ChoiceChip(
                label: Text(_tabs[idx]),
                selected: selected,
                selectedColor: ScribePalette.mist,
                labelStyle: TextStyle(
                  fontSize: ScribeType.label,
                  fontWeight: selected ? FontWeight.w600 : FontWeight.w400,
                  color: selected ? ScribePalette.forest : ScribePalette.ink,
                ),
                onSelected: (_) => setState(() => _activeTab = idx),
              );
            }),
          ),
          const SizedBox(height: ScribeSpacing.x4),
          Expanded(child: SingleChildScrollView(child: _buildActiveSection())),
        ],
      ),
    );
  }

  Widget _buildActiveSection() {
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
      default:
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
    }
  }
}

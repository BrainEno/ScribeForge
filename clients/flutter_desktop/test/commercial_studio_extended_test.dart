import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/screens/export/distribution_readiness_panel.dart';
import 'package:scribeforge_desktop/screens/proofing/batch_proofing_studio_panel.dart';

void main() {
  testWidgets(
    'BatchProofingStudioPanel filters safe items and fires callbacks',
    (tester) async {
      var applied = false;
      int? jumpedPage;
      const items = <ProofingRuleSuggestionItem>[
        ProofingRuleSuggestionItem(
          pageNumber: 5,
          ruleLabel: '形近字',
          originalText: '自已',
          suggestedText: '自己',
          autoSafe: true,
        ),
        ProofingRuleSuggestionItem(
          pageNumber: 9,
          ruleLabel: '数字误识',
          originalText: 'b0ok',
          suggestedText: 'book',
          autoSafe: false,
        ),
      ];

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(
              child: BatchProofingStudioPanel(
                suggestions: items,
                onApplyAllSafe: () => applied = true,
                onJumpToPage: (p) => jumpedPage = p,
              ),
            ),
          ),
        ),
      );

      expect(find.textContaining('自已  →  自己'), findsOneWidget);
      expect(find.textContaining('b0ok  →  book'), findsOneWidget);
      await tester.tap(find.text('仅显示高置信自动修复'));
      await tester.pump();
      expect(find.textContaining('b0ok  →  book'), findsNothing);

      await tester.tap(find.text('一键应用高置信修复 (1)'));
      expect(applied, isTrue);

      await tester.tap(find.textContaining('自已  →  自己'));
      expect(jumpedPage, 5);
    },
  );

  testWidgets('DistributionReadinessPanel displays ready counts and blockers', (
    tester,
  ) async {
    const channels = <StoreDistributionItem>[
      StoreDistributionItem(
        channelId: 'apple_books',
        displayName: 'Apple Books',
        isReady: true,
      ),
      StoreDistributionItem(
        channelId: 'wechat_read',
        displayName: 'WeChat Read (微信读书)',
        isReady: false,
        blockers: <String>['Requires EPUB 3.x'],
      ),
    ];

    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: DistributionReadinessPanel(
              channels: channels,
              isbnDisplay: '978-0-306-40615-7',
            ),
          ),
        ),
      ),
    );

    expect(find.text('1 / 2 平台就绪'), findsOneWidget);
    expect(find.text('Requires EPUB 3.x'), findsOneWidget);
  });
}

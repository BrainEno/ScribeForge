import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:scribeforge_desktop/models/mcp_agent_config.dart';
import 'package:scribeforge_desktop/models/review_history.dart';
import 'package:scribeforge_desktop/screens/mcp_agent_setup_dialog.dart';

void main() {
  group('McpAgentConfigBuilder', () {
    test(
      'builds valid OpenCode JSON config with store path and project id',
      () {
        final raw = McpAgentConfigBuilder.buildClientConfig(
          preset: McpAgentClientPreset.opencode,
          executable: 'scribeforge',
          storePath: r'E:\ScribeForge-bench\V.scribeforge',
          projectId: 2,
        );
        final decoded = jsonDecode(raw) as Map<String, dynamic>;
        final mcp = decoded['mcp'] as Map<String, dynamic>;
        final entry =
            mcp[McpAgentConfigBuilder.serverName] as Map<String, dynamic>;
        expect(entry['type'], 'local');
        expect(entry['enabled'], isTrue);
        expect(entry['command'], <String>[
          'scribeforge',
          'mcp-server',
          '--store',
          r'E:\ScribeForge-bench\V.scribeforge',
          '--project-id',
          '2',
        ]);
      },
    );

    test('builds valid Claude/Cursor mcpServers config', () {
      final raw = McpAgentConfigBuilder.buildClientConfig(
        preset: McpAgentClientPreset.claudeOrCursor,
        executable: '/usr/local/bin/scribeforge',
        storePath: '/tmp/book.scribeforge',
      );
      final decoded = jsonDecode(raw) as Map<String, dynamic>;
      final servers = decoded['mcpServers'] as Map<String, dynamic>;
      final entry =
          servers[McpAgentConfigBuilder.serverName] as Map<String, dynamic>;
      expect(entry['command'], '/usr/local/bin/scribeforge');
      expect(entry['args'], <String>[
        'mcp-server',
        '--store',
        '/tmp/book.scribeforge',
      ]);
    });

    test('quotes paths with spaces in generic CLI command', () {
      final cmd = McpAgentConfigBuilder.buildClientConfig(
        preset: McpAgentClientPreset.genericCli,
        executable: 'scribeforge',
        storePath: r'E:\My Books\V.scribeforge',
      );
      expect(
        cmd,
        'scribeforge mcp-server --store "E:\\My Books\\V.scribeforge"',
      );
    });

    test('builds universal proofreading prompts for both modes', () {
      final fullPrompt = McpAgentConfigBuilder.buildUniversalPrompt(
        mode: McpProofreadingPromptMode.fullVisualProofread,
        projectTitle: 'V.',
        pendingReviewCount: 3848,
      );
      expect(fullPrompt, contains('《V.》'));
      expect(fullPrompt, contains('3848'));
      expect(fullPrompt, contains('scribeforge_get_review_crop_image'));
      expect(fullPrompt, contains('scribeforge_get_visual_evidence'));
      expect(fullPrompt, contains('scribeforge_verify_pattern_samples'));
      expect(fullPrompt, contains('scribeforge_submit_cross_verification'));
      expect(fullPrompt, contains('scribeforge_submit_batch_decisions'));
      expect(fullPrompt, contains('scribeforge_rollback_agent_batch'));

      final fastPrompt = McpAgentConfigBuilder.buildUniversalPrompt(
        mode: McpProofreadingPromptMode.repeatedPatternsOnly,
        projectTitle: 'V.',
      );
      expect(fastPrompt, contains('scribeforge_list_repeated_patterns'));
      expect(fastPrompt, contains('scribeforge_verify_pattern_samples'));
      expect(fastPrompt, contains('dry_run=true'));
    });

    test('parses Autonomous Visual Adjudication provenance tags on ReviewHistoryRecord', () {
      const record = ReviewHistoryRecord(
        id: 42,
        pageIndex: 2,
        pairIndex: 1,
        actor: 'vlm',
        createdAt: '2026-12-27T02:00:00Z',
        text: '他说：天快亮了。',
        textTruncated: false,
        evidenceRefs: <String>[
          'verification:1',
          'mcp_agent:opencode-vision',
          'mcp_model:qwen2.5-vl-7b',
          'mcp_choice:secondary',
          'mcp_tier:HIGH_CONFIDENCE',
          'mcp_batch:batch-abc123',
          'mcp_verifier:glm-4v-checker',
        ],
        citationInvalid: false,
        verificationId: 1,
        currentVerificationId: 1,
        binding: ReviewHistoryBinding.current,
        latestForPair: true,
        previousDecisionId: null,
        riskScore: 0.52,
        riskReasons: <String>['text_disagreement'],
      );
      expect(record.isMcpAgentDecision, isTrue);
      expect(record.mcpModelName, 'qwen2.5-vl-7b');
      expect(record.mcpConfidenceTier, 'HIGH_CONFIDENCE');
      expect(record.mcpConfidenceTierLabel, '高置信');
      expect(record.mcpBatchId, 'batch-abc123');
      expect(record.mcpVerifierAgent, 'glm-4v-checker');
    });
  });

  group('McpAgentSetupDialog', () {
    testWidgets(
      'switches presets, copies config/prompt, and writes opencode.json',
      (tester) async {
        final clipboardWrites = <String>[];
        tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          SystemChannels.platform,
          (call) async {
            if (call.method == 'Clipboard.setData') {
              final args = call.arguments as Map<dynamic, dynamic>;
              clipboardWrites.add(args['text'] as String);
            }
            return null;
          },
        );
        addTearDown(() {
          tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
            SystemChannels.platform,
            null,
          );
        });

        tester.view.physicalSize = const Size(1280, 960);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);
        final tempDir = Directory.systemTemp.createTempSync('sf-mcp-ui-');
        addTearDown(() => tempDir.deleteSync(recursive: true));

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: McpAgentSetupDialog(
                executable: 'scribeforge',
                storePath: tempDir.path,
                projectTitle: 'V.',
                pendingReviewCount: 120,
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        // Default is OpenCode config.
        final configWidget = tester.widget<SelectableText>(
          find.byKey(const ValueKey('mcp-config-preview')),
        );
        expect(configWidget.data, contains('"mcp"'));
        expect(configWidget.data, contains(McpAgentConfigBuilder.serverName));

        // Write opencode.json into temp project directory.
        await tester.tap(
          find.byKey(const ValueKey('mcp-write-opencode-button')),
        );
        await tester.pumpAndSettle();
        final written = File(
          '${tempDir.path}${Platform.pathSeparator}opencode.json',
        );
        expect(written.existsSync(), isTrue);
        expect(
          written.readAsStringSync(),
          contains('"scribeforge-proofreader"'),
        );

        // Copy config & prompt to clipboard.
        await tester.ensureVisible(
          find.byKey(const ValueKey('mcp-copy-config-button')),
        );
        await tester.tap(find.byKey(const ValueKey('mcp-copy-config-button')));
        await tester.pumpAndSettle();
        expect(clipboardWrites.length, 1);

        await tester.ensureVisible(
          find.byKey(const ValueKey('mcp-copy-prompt-button')),
        );
        await tester.tap(find.byKey(const ValueKey('mcp-copy-prompt-button')));
        await tester.pumpAndSettle();
        expect(clipboardWrites.length, 2);
        expect(
          clipboardWrites.last,
          contains('scribeforge_get_review_crop_image'),
        );

        // Switch client preset to Claude / Cursor.
        await tester.ensureVisible(find.text('Claude / Cursor'));
        await tester.tap(find.text('Claude / Cursor'));
        await tester.pumpAndSettle();
        final claudeConfig = tester.widget<SelectableText>(
          find.byKey(const ValueKey('mcp-config-preview')),
        );
        expect(claudeConfig.data, contains('"mcpServers"'));

        // Expand collapsed-by-default advanced policy & rollback section.
        expect(
          find.byKey(const ValueKey('mcp-copy-rollback-cli')),
          findsNothing,
        );
        await tester.ensureVisible(
          find.byKey(const ValueKey('mcp-advanced-policy-tile')),
        );
        await tester.tap(
          find.byKey(const ValueKey('mcp-advanced-policy-tile')),
        );
        await tester.pumpAndSettle();
        await tester.ensureVisible(
          find.byKey(const ValueKey('mcp-copy-rollback-cli')),
        );
        await tester.tap(find.byKey(const ValueKey('mcp-copy-rollback-cli')));
        await tester.pumpAndSettle();
        expect(clipboardWrites.last, contains('adjudication-audit'));
        expect(clipboardWrites.last, contains('--action rollback'));
      },
    );
  });
}

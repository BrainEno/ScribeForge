import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:scribeforge_desktop/models/mcp_agent_config.dart';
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
      expect(fullPrompt, contains('scribeforge_submit_batch_decisions'));

      final fastPrompt = McpAgentConfigBuilder.buildUniversalPrompt(
        mode: McpProofreadingPromptMode.repeatedPatternsOnly,
        projectTitle: 'V.',
      );
      expect(fastPrompt, contains('scribeforge_list_repeated_patterns'));
      expect(fastPrompt, contains('dry_run=true'));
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
      },
    );
  });
}

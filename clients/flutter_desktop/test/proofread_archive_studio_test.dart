import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/screens/export/sfbundle_archive_dialog.dart';
import 'package:scribeforge_desktop/screens/proofing/sigil_proofread_workbench_panel.dart';
import 'package:scribeforge_desktop/services/proofread_archive_service.dart';

void main() {
  group('ProofreadArchiveService & Studio Widgets', () {
    test(
      'service constructs accurate CLI arguments for proofread & archive',
      () async {
        final recordedCalls = <List<String>>[];
        final service = ProofreadArchiveService(
          jsonRunner: (args) async {
            recordedCalls.add(args);
            if (args.contains('scan')) {
              return <String, dynamic>{
                'book_title': 'V.',
                'book_digest': 'abc123',
                'total_pages': 10,
                'total_lines': 200,
                'total_chars': 5000,
                'unique_chars': 800,
                'script_counts': <String, dynamic>{'cjk': 4800},
                'top_characters': <dynamic>[],
                'rare_characters': <dynamic>[],
                'scanno_suspicions': <dynamic>[],
                'typography_audit': <String, dynamic>{
                  'summary': <String, dynamic>{'total_findings': 1},
                  'findings': <dynamic>[
                    <String, dynamic>{
                      'rule_id': 'cjk-ellipsis',
                      'severity': 'warning',
                      'page_index': 0,
                      'line_index': 2,
                      'message': '省略号不规范',
                      'snippet': '...',
                    },
                  ],
                },
              };
            }
            if (args.contains('export')) {
              return <String, dynamic>{
                'output_path': '/tmp/v.sfbundle',
                'page_count': 10,
                'chapter_count': 2,
                'archive_bytes': 12345,
                'archive_sha256': 'deadbeef' * 8,
              };
            }
            return <String, dynamic>{
              'valid': true,
              'verified_entries': 4,
              'errors': <dynamic>[],
            };
          },
        );

        final scan = await service.scan(storePath: '/tmp/store', projectId: 3);
        expect(scan.bookTitle, 'V.');
        expect(scan.typographyTotalFindings, 1);
        expect(
          recordedCalls.first,
          containsAllInOrder(<String>[
            'proofread',
            'scan',
            '--store',
            '/tmp/store',
            '--project-id',
            '3',
            '--json',
          ]),
        );

        final exported = await service.exportBundle(
          storePath: '/tmp/store',
          outPath: '/tmp/v.sfbundle',
          author: 'Thomas Pynchon',
          language: 'zh-CN',
        );
        expect(exported.pageCount, 10);
        expect(exported.archiveBytes, 12345);

        final verified = await service.verifyBundle(
          bundlePath: '/tmp/v.sfbundle',
        );
        expect(verified.valid, isTrue);
        expect(verified.verifiedEntries, 4);
      },
    );

    testWidgets(
      'SigilProofreadWorkbenchPanel runs scan, selective dry-run apply, and rollback',
      (tester) async {
        tester.view.physicalSize = const Size(1400, 1000);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);

        var reverted = false;
        List<String>? capturedApplyArgs;

        final service = ProofreadArchiveService(
          jsonRunner: (args) async {
            if (args.contains('scan')) {
              return <String, dynamic>{
                'book_title': '测试小说',
                'book_digest': 'digest_1',
                'total_pages': 12,
                'total_lines': 240,
                'total_chars': 6400,
                'unique_chars': 950,
                'script_counts': <String, dynamic>{'cjk': 6100},
                'top_characters': <dynamic>[],
                'rare_characters': <dynamic>[],
                'scanno_suspicions': <dynamic>[
                  <String, dynamic>{
                    'kind': 'scanno',
                    'page_index': 1,
                    'line_index': 4,
                    'token': '普鲁费思',
                    'context': '普鲁费思走进酒吧',
                    'reason': '高频形近词',
                  },
                ],
                'typography_audit': <String, dynamic>{
                  'summary': <String, dynamic>{'total_findings': 1},
                  'findings': <dynamic>[
                    <String, dynamic>{
                      'rule_id': 'cjk-em-dash',
                      'severity': 'warning',
                      'page_index': 0,
                      'line_index': 1,
                      'message': '破折号长度不规范',
                      'snippet': '---',
                    },
                  ],
                },
              };
            }
            if (args.contains('replace-preview')) {
              return <String, dynamic>{
                'plan_id': 'plan_1',
                'book_title': '测试小说',
                'source_digest': 'digest_1',
                'pattern': '普鲁费思',
                'replacement': '普鲁费恩',
                'is_regex': false,
                'case_sensitive': true,
                'scopes': <String>['all'],
                'match_count': 2,
                'affected_page_count': 2,
                'truncated': false,
                'matches': <dynamic>[
                  <String, dynamic>{
                    'match_id': 'm1',
                    'page_index': 0,
                    'line_index': 1,
                    'role': 'body',
                    'matched_text': '普鲁费思',
                    'replacement_text': '普鲁费恩',
                    'context_before': '于是',
                    'context_after': '走进酒吧',
                    'line_before': '于是普鲁费思走进酒吧',
                    'line_after': '于是普鲁费恩走进酒吧',
                  },
                  <String, dynamic>{
                    'match_id': 'm2',
                    'page_index': 1,
                    'line_index': 2,
                    'role': 'body',
                    'matched_text': '普鲁费思',
                    'replacement_text': '普鲁费恩',
                    'context_before': '后来',
                    'context_after': '离开海岸',
                    'line_before': '后来普鲁费思离开海岸',
                    'line_after': '后来普鲁费恩离开海岸',
                  },
                ],
              };
            }
            if (args.contains('replace-apply')) {
              capturedApplyArgs = args;
              return <String, dynamic>{
                'status': 'applied',
                'batch_id': 'batch_99',
                'applied_count': 1,
                'skipped_count': 1,
                'before_digest': 'digest_1',
                'after_digest': 'digest_2',
              };
            }
            if (args.contains('replace-rollback')) {
              reverted = true;
              return <String, dynamic>{
                'status': 'reverted',
                'batch_id': 'batch_99',
                'restored_digest': 'digest_1',
                'reverted_lines': 1,
              };
            }
            if (args.contains('history')) {
              return <String, dynamic>{
                'bundle': '/tmp/test.sfbundle',
                'count': 1,
                'entries': <dynamic>[
                  <String, dynamic>{
                    'applied_at': '2026-12-30T00:00:00Z',
                    'reverted': reverted,
                    'reverted_at': reverted ? '2026-12-30T00:01:00Z' : null,
                    'record': <String, dynamic>{
                      'batch_id': 'batch_99',
                      'plan_id': 'plan_1',
                      'pattern': '普鲁费思',
                      'replacement': '普鲁费恩',
                      'is_regex': false,
                      'before_digest': 'digest_1',
                      'after_digest': 'digest_2',
                      'applied_count': 1,
                      'deltas': <dynamic>[],
                    },
                  },
                ],
              };
            }
            return <String, dynamic>{};
          },
        );

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SingleChildScrollView(
                child: SigilProofreadWorkbenchPanel(
                  service: service,
                  storePath: '/tmp/store',
                  initialBundlePath: '/tmp/test.sfbundle',
                ),
              ),
            ),
          ),
        );

        // 1. Run scan
        await tester.tap(find.byKey(const Key('proofread_scan_button')));
        await tester.pumpAndSettle();
        expect(find.textContaining('破折号长度不规范'), findsOneWidget);
        expect(find.textContaining('高频形近词'), findsOneWidget);

        // 2. Enter pattern/replacement and run dry-run preview
        await tester.enterText(
          find.byKey(const Key('proofread_pattern_field')),
          '普鲁费思',
        );
        await tester.enterText(
          find.byKey(const Key('proofread_replacement_field')),
          '普鲁费恩',
        );
        await tester.pump();
        await tester.tap(find.byKey(const Key('proofread_preview_button')));
        await tester.pumpAndSettle();
        expect(find.textContaining('已选 2 处'), findsOneWidget);

        // 3. Uncheck m2 and apply only m1
        await tester.tap(find.byKey(const Key('proofread_match_m2')));
        await tester.pump();
        await tester.tap(find.byKey(const Key('proofread_apply_button')));
        await tester.pumpAndSettle();

        expect(capturedApplyArgs, isNotNull);
        expect(capturedApplyArgs, contains('--include-id'));
        expect(capturedApplyArgs, contains('m1'));
        expect(capturedApplyArgs, isNot(contains('m2')));
        expect(capturedApplyArgs, contains('--expected-digest'));
        expect(capturedApplyArgs, contains('digest_1'));

        // 4. Rollback history is automatically shown; click rollback
        expect(find.textContaining('批次 batch_99'), findsOneWidget);
        await tester.tap(find.byKey(const Key('proofread_rollback_batch_99')));
        await tester.pumpAndSettle();
        expect(find.textContaining('已回滚批次 batch_99'), findsOneWidget);
      },
    );

    testWidgets(
      'SfBundleArchiveDialog exports, verifies, restores, and switches to Sigil tab',
      (tester) async {
        tester.view.physicalSize = const Size(1400, 1000);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);

        final service = ProofreadArchiveService(
          jsonRunner: (args) async {
            if (args.contains('export')) {
              return <String, dynamic>{
                'output_path': '/tmp/out.sfbundle',
                'page_count': 42,
                'chapter_count': 5,
                'archive_bytes': 65432,
                'archive_sha256': 'a1b2c3d4e5f6',
              };
            }
            if (args.contains('verify')) {
              return <String, dynamic>{
                'valid': true,
                'verified_entries': 7,
                'errors': <dynamic>[],
              };
            }
            if (args.contains('restore')) {
              return <String, dynamic>{
                'status': 'restored',
                'schema_version': '1',
                'metadata': <String, dynamic>{
                  'title': 'V.',
                  'author': 'Thomas Pynchon',
                  'language': 'zh-CN',
                },
                'page_count': 42,
                'chapter_count': 5,
                'image_count': 3,
                'has_colophon': true,
                'reexported_epub': '/tmp/out.epub',
                'reexported_epub_bytes': 98765,
              };
            }
            return <String, dynamic>{};
          },
        );

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SfBundleArchiveDialog(
                service: service,
                storePath: '/tmp/store',
                initialTitle: 'V.',
                initialAuthor: 'Thomas Pynchon',
                initialBundlePath: '/tmp/out.sfbundle',
                initialReexportEpubPath: '/tmp/out.epub',
              ),
            ),
          ),
        );

        await tester.tap(find.byKey(const Key('sfbundle_export_button')));
        await tester.pumpAndSettle();
        expect(find.textContaining('42 页 / 5 章'), findsOneWidget);

        await tester.tap(find.byKey(const Key('sfbundle_verify_button')));
        await tester.pumpAndSettle();
        expect(find.textContaining('完整性校验通过 (VALID)'), findsOneWidget);

        await tester.tap(find.byKey(const Key('sfbundle_restore_button')));
        await tester.pumpAndSettle();
        expect(find.textContaining('/tmp/out.epub'), findsWidgets);

        await tester.tap(find.byKey(const Key('sfbundle_tab_proofread')));
        await tester.pumpAndSettle();
        expect(find.textContaining('Sigil 级全书校对与批量替换工作台'), findsOneWidget);
      },
    );

    testWidgets(
      'SigilProofreadWorkbenchPanel clears stale preview on path change and preserves apply result when history refresh fails',
      (tester) async {
        tester.view.physicalSize = const Size(1400, 1000);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);

        final service = ProofreadArchiveService(
          jsonRunner: (args) async {
            if (args.contains('replace-preview')) {
              return <String, dynamic>{
                'plan_id': 'plan_large',
                'book_title': '测试小说',
                'source_digest': 'digest_1',
                'pattern': '旧词',
                'replacement': '新词',
                'is_regex': false,
                'case_sensitive': true,
                'scopes': <String>['all'],
                'match_count': 52,
                'affected_page_count': 3,
                'truncated': false,
                'matches': List<Map<String, dynamic>>.generate(
                  52,
                  (i) => <String, dynamic>{
                    'match_id': 'm$i',
                    'page_index': 0,
                    'line_index': i,
                    'role': 'body',
                    'matched_text': '旧词',
                    'replacement_text': '新词',
                    'context_before': '前',
                    'context_after': '后',
                    'line_before': '前旧词后',
                    'line_after': '前新词后',
                  },
                ),
              };
            }
            if (args.contains('replace-apply')) {
              return <String, dynamic>{
                'status': 'applied',
                'batch_id': 'batch_ok_1',
                'applied_count': 52,
                'skipped_count': 0,
                'before_digest': 'digest_1',
                'after_digest': 'digest_2',
              };
            }
            if (args.contains('history')) {
              throw const ProofreadArchiveFailure(2, 'history sidecar locked');
            }
            return <String, dynamic>{};
          },
        );

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SingleChildScrollView(
                child: SigilProofreadWorkbenchPanel(
                  service: service,
                  storePath: '/tmp/store',
                  initialBundlePath: '/tmp/book_a.sfbundle',
                ),
              ),
            ),
          ),
        );

        // Preview 52 matches -> displays folding notice & select-all/clear-all
        await tester.enterText(
          find.byKey(const Key('proofread_pattern_field')),
          '旧词',
        );
        await tester.enterText(
          find.byKey(const Key('proofread_replacement_field')),
          '新词',
        );
        await tester.pump();
        await tester.tap(find.byKey(const Key('proofread_preview_button')));
        await tester.pumpAndSettle();
        expect(find.textContaining('其余 2 条已折叠'), findsOneWidget);

        // Changing bundle path clears stale preview plan
        await tester.enterText(
          find.byKey(const Key('proofread_bundle_path_field')),
          '/tmp/book_b.sfbundle',
        );
        await tester.pumpAndSettle();
        expect(find.textContaining('其余 2 条已折叠'), findsNothing);

        // Re-preview on book_b and apply -> apply succeeds even if history refresh throws
        await tester.tap(find.byKey(const Key('proofread_preview_button')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const Key('proofread_apply_button')));
        await tester.pumpAndSettle();
        expect(find.textContaining('batch_ok_1'), findsOneWidget);
        expect(find.textContaining('刷新回滚历史失败'), findsOneWidget);
      },
    );

    testWidgets(
      'SfBundleArchiveDialog clears stale verify report when bundle path changes',
      (tester) async {
        tester.view.physicalSize = const Size(1400, 1000);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);

        final service = ProofreadArchiveService(
          jsonRunner: (args) async => <String, dynamic>{
            'valid': true,
            'verified_entries': 5,
            'errors': <dynamic>[],
          },
        );

        await tester.pumpWidget(
          MaterialApp(
            home: Scaffold(
              body: SfBundleArchiveDialog(
                service: service,
                storePath: '/tmp/store',
                initialBundlePath: '/tmp/first.sfbundle',
              ),
            ),
          ),
        );

        await tester.tap(find.byKey(const Key('sfbundle_verify_button')));
        await tester.pumpAndSettle();
        expect(find.textContaining('完整性校验通过 (VALID)'), findsOneWidget);

        await tester.enterText(
          find.byKey(const Key('sfbundle_path_field')),
          '/tmp/second.sfbundle',
        );
        await tester.pumpAndSettle();
        expect(find.textContaining('完整性校验通过 (VALID)'), findsNothing);
      },
    );
  });
}

import 'package:flutter_test/flutter_test.dart';
import 'package:scribeforge_desktop/models/commercial_maturity_models.dart';

void main() {
  group('CommercialMaturityModels JSON contracts', () {
    test('parses ScanCalibrationReport accurately', () {
      final report = ScanCalibrationReport.fromJson(<String, dynamic>{
        'schema_version': '1.0',
        'sample_pages': <int>[0, 5, 10],
        'sample_paths': <String>['p0.png', 'p5.png', 'p10.png'],
        'winning_preset_id': 'aged_yellowed',
        'readiness_before': 61.5,
        'readiness_after': 88.2,
        'readiness_delta': 26.7,
        'persisted_profile': <String, dynamic>{'profile_id': 7},
        'candidates': <Map<String, dynamic>>[
          <String, dynamic>{
            'preset_id': 'aged_yellowed',
            'sample_count': 3,
            'readiness_before': 61.5,
            'readiness_after': 88.2,
            'readiness_delta': 26.7,
            'contrast_before': 55.0,
            'contrast_after': 82.0,
            'uniformity_before': 60.0,
            'uniformity_after': 89.0,
            'bleed_risk_before': 0.42,
            'bleed_risk_after': 0.11,
            'yellowing_before': 0.55,
            'yellowing_after': 0.08,
            'stroke_preservation_ratio': 0.94,
            'specks_removed_total': 142,
            'composite_rank_score': 94.8,
          },
        ],
      });

      expect(report.winningPresetId, 'aged_yellowed');
      expect(report.persistedProfileId, 7);
      expect(report.samplePages, <int>[0, 5, 10]);
      expect(
        report.candidates.single.strokePreservationRatio,
        closeTo(0.94, 0.001),
      );
      expect(report.candidates.single.specksRemovedTotal, 142);
    });

    test('parses BookContinuityReport accurately', () {
      final report = BookContinuityReport.fromJson(<String, dynamic>{
        'total_pages': 120,
        'continuity_score': 93.5,
        'paragraph_merges': <Map<String, dynamic>>[
          <String, dynamic>{
            'from_page': 0,
            'to_page': 1,
            'from_block_id': 'p0-b4',
            'to_block_id': 'p1-b0',
            'tail_excerpt': '江南运河之畔',
            'head_excerpt': '静静伫立着古书肆。',
            'merged_preview': '江南运河之畔静静伫立着古书肆。',
            'join_style': 'cjk_direct',
            'confidence': 0.91,
            'reasons': <String>['non_terminal_page_ending'],
          },
        ],
        'stitched_tables': <Map<String, dynamic>>[
          <String, dynamic>{
            'table_id': 'stitched-table-p2-p3',
            'page_indices': <int>[2, 3],
            'column_count': 4,
            'header_row': <String>['朝代', '版别', '册数', '备注'],
            'repeated_headers_removed': 1,
            'total_data_rows': 18,
            'confidence': 0.95,
            'reasons': <String>['repeated_header_deduplicated'],
          },
        ],
        'footnote_links': <Map<String, dynamic>>[
          <String, dynamic>{
            'marker': '1',
            'callout_page': 0,
            'definition_page': 1,
            'definition_text': '见《清代书林考》。',
            'status': 'linked_cross_page',
            'cross_page_distance': 1,
          },
          <String, dynamic>{
            'marker': '9',
            'callout_page': 4,
            'definition_page': null,
            'definition_text': '',
            'status': 'orphan_callout',
            'cross_page_distance': 0,
          },
        ],
        'pagination_anomalies': <Map<String, dynamic>>[
          <String, dynamic>{
            'page_index': 10,
            'kind': 'skipped_folio',
            'severity': 'warning',
            'expected_value': '11',
            'observed_value': '13',
            'detail': 'Expected 11, observed 13',
          },
        ],
        'running_header_clusters': <String, dynamic>{'第一章 江南旧事': 12},
      });

      expect(report.totalPages, 120);
      expect(report.paragraphMerges.single.joinStyle, 'cjk_direct');
      expect(report.stitchedTables.single.repeatedHeadersRemoved, 1);
      expect(report.footnoteLinks.first.isIssue, isFalse);
      expect(report.footnoteLinks.last.isIssue, isTrue);
      expect(report.paginationAnomalies.single.kind, 'skipped_folio');
      expect(report.runningHeaderClusters['第一章 江南旧事'], 12);
    });

    test(
      'parses Glossary, CommercialExport, and CommercialDashboard models',
      () {
        final glossary = GlossaryListPayload.fromJson(<String, dynamic>{
          'project_id': 1,
          'terms': <Map<String, dynamic>>[
            <String, dynamic>{
              'term_id': 3,
              'project_id': 1,
              'canonical_term': '辩证法',
              'aliases': <String>['辨证法'],
              'category': 'concept',
              'match_mode': 'cjk_variant',
              'case_sensitive': true,
              'notes': '哲学核心术语',
            },
          ],
          'occurrences': <Map<String, dynamic>>[
            <String, dynamic>{
              'occurrence_id': 11,
              'term_id': 3,
              'page_index': 2,
              'block_id': 'p2-b1',
              'matched_text': '辨证法',
              'suggested_text': '辩证法',
              'context_snippet': '黑格尔辨证法',
              'status': 'pending',
              'batch_token': null,
            },
          ],
        });
        expect(glossary.terms.single.canonicalTerm, '辩证法');
        expect(glossary.occurrences.single.status, 'pending');

        final exportRes = CommercialExportResult.fromJson(<String, dynamic>{
          'output_dir': '/tmp/out',
          'theme_id': 'modern-cjk-literary',
          'trim_size': 'A5',
          'bundle_sha256': 'deadbeef',
          'verification': <String, dynamic>{
            'valid': true,
            'onix_valid': true,
            'verified_files': <String>['book.epub', 'book_print.pdf'],
            'errors': <String>[],
          },
          'artifacts': <Map<String, dynamic>>[
            <String, dynamic>{
              'format': 'pdf_print',
              'path': '/tmp/out/book_print.pdf',
              'filename': 'book_print.pdf',
              'byte_size': 12345,
              'sha256': 'abc',
              'page_count': 42,
            },
          ],
        });
        expect(exportRes.verifiedValid, isTrue);
        expect(exportRes.onixValid, isTrue);
        expect(exportRes.artifacts.single.pageCount, 42);

        final dashboard = CommercialDashboardSnapshot.fromJson(
          <String, dynamic>{
            'project_id': 1,
            'overall_maturity_score': 94.2,
            'continuity_score': 96.0,
            'blocks_analyzed': 480,
            'pillar_scores': <String, dynamic>{
              'scan_calibration': 100.0,
              'structural_continuity': 96.0,
              'terminology_consistency': 85.0,
              'release_readiness': 100.0,
            },
            'commercial_state': <String, dynamic>{
              'glossary_term_count': 12,
              'glossary_occurrences': <String, dynamic>{
                'pending': 2,
                'applied': 19,
              },
              'release_bundle_count': 3,
              'active_calibration': <String, dynamic>{
                'preset_id': 'aged_yellowed',
              },
              'recent_releases': <Map<String, dynamic>>[
                <String, dynamic>{
                  'release_uid': 'rel-abc',
                  'book_title': '江南旧事',
                  'theme_id': 'modern-cjk-literary',
                  'formats': <String>['epub3', 'pdf_print'],
                  'manifest_sha256': 'fff',
                  'preflight_score': 97.0,
                  'preflight_passed': true,
                  'onix_included': true,
                  'total_bytes': 51200,
                  'created_at': '2026-12-24T12:00:00Z',
                },
              ],
            },
          },
        );
        expect(dashboard.overallMaturityScore, closeTo(94.2, 0.01));
        expect(dashboard.activeCalibrationPreset, 'aged_yellowed');
        expect(dashboard.recentReleases.single.onixIncluded, isTrue);
      },
    );
  });
}

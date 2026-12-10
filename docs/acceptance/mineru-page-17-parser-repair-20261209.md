# MinerU Page 17 Parser Repair — Acceptance Report

**Date:** 2026-12-09  
**Branch:** `arena/d0105fe4-scribeforge`  
**Fixture:** `tests/fixtures/mineru-4.0.12-page-000017.json` (unmodified 227-line middle-JSON from real Windows acceptance run)

## Summary

The MinerU 4.0.12 page-17 parser previously raised `TypeError: MinerU text content must be a string` when encountering an `index` block whose `content` is a list of child blocks (each with its own `list[InlineSpan]` content). The recursive parser now handles every branch of the Middle JSON 2.0 `content` union without raising, preserves all 19 lines and 20 blocks with full provenance, and emits zero diagnostics on the clean fixture.

## Test Results

All tests below were executed against `main` + the `arena/d0105fe4-scribeforge` branch changes. No models were downloaded; no real PDF OCR was executed. All validation uses the fixture JSON only.

### test_mineru_page17_fixture.py (6 tests, all passed)

| Test | Result |
|------|--------|
| `test_real_page17_extracts_all_nineteen_lines_without_diagnostics` | passed |
| `test_real_page17_keeps_each_toc_entry_as_its_own_block` | passed |
| `test_real_page17_lines_carry_source_paths_back_to_the_middle_json` | passed |
| `test_real_page17_contract_and_storage_round_trip` | passed |
| `test_mfr_dict_content_is_extracted_without_a_type_error` | passed |
| `test_crop_annotation_with_dict_content_does_not_crash_the_page` | passed |
| `test_non_list_content_never_fabricates_text_via_str_coercion` | passed |

### test_mineru_content_parsing.py (24 tests, all passed)

Covers: plain string content, list of spans, nested dict/hyperlink spans, recursive index container, nested container geometry inheritance, null content on figures/text blocks, unknown content structures, unrecognised span types, bare-string block content, blank pages, empty text blocks, image-only pages, visual payloads (table HTML), cover page with title, TOC page parsing, headings mixed with body, table caption vs table body, two-column layout, missing bbox, malformed bbox, non-list bbox, diagnostic JSON round-trip.

### test_worker_payloads.py (29 tests, all passed)

Includes the page-17 fixture round-trip test (`test_mineru_real_page_17_nested_index_content_is_preserved`, `test_mineru_real_page_17_contract_and_storage_round_trip`) plus all content extractor shape tests, unsupported content diagnostics, mixed content handling, unknown block type preservation, nested table caption handling.

## Verified Behaviours

### 1. Real nested structure parsing
- 19 lines extracted from the fixture (1 title + 18 TOC entries)
- 20 blocks: 1 title, 1 index container (empty structural parent), 18 individual TOC entry blocks
- Each TOC entry block has its own `line_start`/`line_end` range, `parent_path` pointing to the index container, and `source_path` tracing to the exact middle-JSON node

### 2. Text, title, list, table, and image region handling
- `paragraph_title` → canonical label `title`
- `index` → canonical label `text` (structural container), raw `source_type` = `index`
- `table` → canonical label `table`, body HTML never enters text layer
- `table_caption` → extracted as text, emitted as its own child block
- `image` → canonical label `figure`, no text line emitted
- `page_footnote` → canonical label `footnote`

### 3. Exception field diagnostics
- `null_item` for null inline content items
- `unsupported_content_type` for non-string/non-list/non-object/non-null content
- `unknown_item_type` for unrecognised span types
- `unsupported_dict` for dicts without recognised text fields
- `unknown_block_type` for unrecognised block types
- `missing_bbox` for blocks without a bbox (warning)
- `malformed_bbox` for bboxes that are not a list of 4 numbers (error)
- All diagnostics include `path`, `block_index`, `block_type`, `value_type`, `raw` (original value), `severity`, and `message`

### 4. Original JSON path and raw value preservation
- `source_path` on every line and block traces back to the exact middle-JSON node
- `source_paths` (plural) when multiple leaf nodes contribute
- `raw` in diagnostics preserves the original offending value (no `str()` coercion)
- `raw_content` on blocks preserves the original content value

### 5. Missing bbox is not faked as valid geometry
- Blocks without a bbox are diagnosed with `missing_bbox`
- The placeholder box `[0, 0, 0, 0]` is flagged with `bbox_missing: true`
- Downstream consumers (alignment, review crops) check `bbox_missing` before trusting geometry
- Malformed bboxes (wrong length, non-list) are diagnosed with `malformed_bbox` and treated identically

## Evidence Persistence Chain

The full chain `fixture → parser → worker JSON → subprocess adapter → PageOCRResult → SQLite → reload` is verified by `test_mineru_real_page_17_contract_and_storage_round_trip`, which confirms:

- Raw evidence survives all layer transitions unchanged
- `diagnostics`, `source_paths`, `source_digest`, and `parse_error` are correctly preserved
- Parse failures are not recorded as success
- Reloaded evidence matches the pre-write content exactly

## Not Tested (out of scope for this round)

- Real PDF processing
- Model download or inference
- Windows-specific OCR execution
- Cross-engine CER/WER improvement claims (no such claims are made)

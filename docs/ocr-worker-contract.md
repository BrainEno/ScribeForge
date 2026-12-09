# OCR Worker Contract v2

Heavy OCR backends are isolated from the ScribeForge core. A worker is invoked with:

```text
<command> --image <path> --page-index <zero-based-index>
```

It writes exactly one UTF-8 JSON document to stdout. Diagnostic logging belongs on
stderr so stdout remains machine-readable.

## Example

```json
{
  "schema_version": 2,
  "engine": "mineru",
  "engine_version": "x.y",
  "page_index": 0,
  "direction": "horizontal-lr",
  "lines": [
    {
      "text": "source text",
      "box": [0.1, 0.2, 0.5, 0.04],
      "confidence": 0.93,
      "tokens": [
        {"text": "字", "confidence": 0.98, "box": [0.1, 0.2, 0.02, 0.04]}
      ]
    }
  ],
  "blocks": [
    {"type": "title", "box": [0.1, 0.2, 0.5, 0.04], "line_start": 0, "line_end": 1}
  ]
}
```

Boxes are normalized page coordinates `[x, y, width, height]` in 0..1. Geometry is
clamped into the page by the adapter: a polygon that spills past the trim or carries
negative coordinates after deskew is corrected rather than rejecting the page.

The page orchestrator applies the same exact page-index and engine-name checks
to every `OCREngine`, including in-process implementations. A mismatched result
is rejected before persistence, marks that page's OCR stage failed, and may be
retried; existing runs are not rewritten. This check does not repair historical
runs or prove that an engine actually read the supplied pixels.

## Fields

| Field | Required | Meaning |
| --- | --- | --- |
| `schema_version` | yes | `1` or `2`. New workers emit `2`. |
| `engine` | yes | Must equal the engine name the adapter was constructed with. |
| `engine_version` | yes | Free-form string, persisted as evidence. |
| `page_index` | yes | Must equal the requested zero-based page index. |
| `direction` | v2 | One of `horizontal-lr`, `horizontal-rl`, `vertical-rl`, `vertical-lr`. Defaults to `horizontal-lr`. |

`direction` is read as an **assertion about the page**, not a default: a worker
that omits the field (every v1 worker, and any v2 worker that genuinely cannot
tell) is recorded as *undeclared*, and ScribeForge then infers the direction from
line geometry. Omitting it is safer than guessing `horizontal-lr` — a guessed
horizontal declaration would suppress geometry detection and mis-pair every
page of a vertical book. Declaring is only worthwhile when the engine really
decides it (e.g. PaddleOCR-VL's layout stage); do not echo a constant.
| `lines[].text` | yes | Verbatim recognized text; never normalized by the worker. |
| `lines[].box` | yes | Normalized line geometry. |
| `lines[].confidence` | v2 | Optional line-level score in 0..1. |
| `lines[].tokens` | optional | Native token/word/character entries with their own geometry; `null` or omitted means unavailable, `[]` means the worker reported no token entries. |
| `lines[].tokens[].text` | yes, when a token exists | Verbatim recognized token text. |
| `lines[].tokens[].box` | yes, when a token exists | The token's own normalized geometry; never copy the enclosing line/block box as a token box. |
| `lines[].tokens[].confidence` | optional | Per-token score in 0..1, only when the engine reports one. |
| `blocks[]` | v2 | Structural regions covering a contiguous run of lines. |
| `diagnostics[]` | optional | Structured parser diagnostics. Each entry includes `code`, `severity`, `path`, `block_index`, `block_type`, `value_type`, `raw`, and `message`. |
| `blocks[].source_type` | optional | Original engine block label, retained alongside the canonical `type`. |
| `blocks[].source_index` | optional | Original engine block index when one was reported. |
| `blocks[].source_bbox` | optional | Original engine bbox before conversion to `[x, y, width, height]`. |
| `blocks[].reading_order` | optional | Zero-based preorder position emitted by the worker. |
| `blocks[].source_path` | optional | JSON path of the source block in the engine payload. |
| `blocks[].raw_content` | optional | Unmodified content retained for non-text, empty, or unsupported blocks. |
| `lines[].source_paths` | optional | JSON paths of all text leaves contributing to the line. |
| `lines[].source_type` | optional | Original engine item discriminator. |
| `lines[].source_bbox` | optional | Original engine item bbox, when reported. |

### Blocks

`line_start` is inclusive, `line_end` is exclusive, and both index `lines`. A
textless structural region, or a region whose content could not be decoded,
uses an empty range so the region and its raw evidence are not silently lost.

`type` is one of:

`text`, `title`, `footnote`, `figure`, `table`, `header`, `footer`, `formula`,
`marginalia`, `unknown`

Workers translate engine-specific labels into these values. Common aliases are mapped
centrally (`page_footnote` → `footnote`, `image` → `figure`, `paragraph` → `text`, …).
**An unrecognised label becomes `unknown` rather than failing the page**, because a new
engine category must not make previously readable pages unprocessable.

Blocks are evidence, not decoration. They drive three downstream behaviours:

- `header`/`footer` are page furniture and are excluded from the readable text layer.
- `figure`/`table` are non-text and are excluded from the text layer.
- `title` identifies chapter headings; `footnote` keeps notes out of the body flow.

### MinerU middle-JSON content extraction

MinerU 4 middle-JSON is schema 2.0 and uses structured inline spans. A text
item's `content` may be a string, a list of spans, a nested span object, or
null. The MinerU worker recursively expands supported text, equation, code, and
hyperlink spans in source order. List members are inline fragments and are
joined without inserting whitespace or punctuation; the worker never rewrites
the recognized text.

Unknown item types, null text, unsupported primitives, and missing fields are
reported in `diagnostics` with their JSON path and raw value. Valid siblings are
still emitted. Visual bodies remain structural evidence rather than readable
body text, while nested captions and footnotes retain their own readable line
ranges. Original block labels, indexes, bboxes, reading order, and source paths
are emitted alongside the canonical contract fields.

The real MinerU 4.0.12 regression fixture is
`tests/fixtures/mineru-4.0.12-page-000017.json`. Its `index` block contains 18
`text` items whose `content` is a nested list of text spans; the worker emits
those 18 lines plus the page title without raising the former
`MinerU text content must be a string` error.

### Confidence and token absence

Line and token confidence are independent evidence. Omitting a score means *unknown*,
which is materially different from a low score: unknown never raises the
low-confidence risk and never counts as agreement. A worker must not emit `0.0` as a
stand-in for "no score", or copy a line score into every token as if it were measured
per-token confidence. A known low line-level score is still preserved and can trigger
review even when token data is unavailable.

Token availability has three states: an omitted `tokens` field or `"tokens": null`
means the engine did not provide token evidence; `"tokens": []` means it explicitly
reported no token entries; a non-empty array carries token/word/character evidence.
These states survive adapter parsing and SQLite persistence. If an engine has no native
token/word geometry, it must report `null` rather than wrap a line or region in a fake
token. PaddleOCR's worker runs PP-OCRv4 and requests its native
[`return_word_box` output](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/OCR.en.md),
mapping PaddleX's serialized `text_word` / `text_word_boxes` fields (see the
[OCR result serializer](https://github.com/PaddlePaddle/PaddleX/blob/develop/paddlex/inference/pipelines/ocr/result.py)). PP-OCRv4's CTC path supports this output; current PP-OCRv5/v6 Transformers recognizers do not. The worker preserves `rec_score` at line level and does not fabricate per-word scores. MinerU middle-JSON and PaddleOCR-VL region output do not currently provide token boxes, so those workers report `null`.

## Compatibility

- The adapter accepts both `schema_version` 1 and 2.
- The missing / `null` / empty-array token semantics apply to both versions; they do
  not require workers to change their schema version.
- A v1 document has no blocks, so **every line counts as text**. Absence of block
  evidence must never silently delete content.
- Unknown block labels degrade to `unknown`, which is also retained as text.
- Optional diagnostics and source-evidence fields are retained by the adapter in
  `PageOCRResult.raw_evidence` and persisted with the OCR run as JSON. Schema v21
  adds the nullable evidence column; historical rows remain `NULL` and are not
  rewritten or treated as if they had supplied evidence.

## Why this boundary exists

Adapters reject schema, engine, and page identity mismatches. This allows MinerU,
PaddleOCR and future engines to live in independent environments without importing
their dependency stacks into the core process.

## Real-model smoke test (opt-in)

Contract fixtures verify parsing and geometry mapping, but they do not prove that a
PaddleOCR installation downloads and emits native word boxes. The opt-in test
`tests/test_paddle_real_smoke.py` runs the actual PP-OCRv4 worker against the
repository's dense Chinese sample page (or an image selected with
`SCRIBEFORGE_PADDLE_SMOKE_IMAGE`) and checks for non-empty word geometry, normalized
boxes, and line-only confidence. It is marked `gpu` because it needs an installed
PaddleOCR model runtime and may take several minutes; the default CI suite excludes
this test and never downloads model weights.

After installing PaddleOCR and provisioning PP-OCRv4 models in the managed runtime, run:

```sh
SCRIBEFORGE_RUN_PADDLE_SMOKE=1 \
SCRIBEFORGE_RUNTIME_ROOT=/path/to/ScribeForgeData/runtime \
python -m pytest -m gpu tests/test_paddle_real_smoke.py
```

`SCRIBEFORGE_RUNTIME_ROOT` is optional when using the default per-user runtime path.
The test resolves the managed Python, PaddleOCR executable, and model/cache
environment from that root; on Windows this uses the environment's `Scripts`
directory automatically. Setting the opt-in flag without an installed runtime is
an error, not a skip. `SCRIBEFORGE_PADDLE_SMOKE_REPORT` optionally names a JSON
file that receives the actual worker result. Fixture results alone must not be
reported as a successful model smoke test.

For a clean end-to-end run, the `Paddle Real Model Smoke` workflow executes
`scripts/run_paddle_real_smoke.sh`: production Paddle-only setup, independent
model/file hashing, managed-Python worker inference on a synthetic image, and
artifact publication. Run
[`42358636275`](https://github.com/BrainEno/ScribeForge/actions/runs/42358636275)
passed with Python 3.12.16, PaddlePaddle 3.2.0, PaddleOCR/PaddleX 3.3.0, three
schema-2 lines, and eleven native word boxes. It did not measure recognition
accuracy.

### Textless structural blocks

A figure, table, or structure-only region can have `line_start == line_end`.
This is a half-open empty range, not a synthetic text line. As of project schema
v17 such blocks round-trip through storage. MinerU retains reported figure/table
blocks without text when a valid bbox exists; a reported such region without a
bbox fails rather than inventing geometry. Existing projects cannot recover
previously discarded detections without new processing. OCR region labels and
boxes remain unverified model observations, not human-confirmed assets.

For saved evidence, `ocr-evidence --section blocks --project-id ID --page N
--run ID --store PATH` returns blocks in index order with cursor pagination and
requires the run to belong to that page. The desktop OCR evidence browser exposes
this same list per batch. It displays the saved OCR frame, not a transformation to
the original page. Older databases must be initialized/migrated before querying
tables they do not have. An empty list is not evidence that a page has no figures.

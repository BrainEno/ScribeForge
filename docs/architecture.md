# Architecture

## Goal
Convert scanned literary books into verified structured text with provenance. Accuracy is achieved by disagreement detection and evidence review, not by trusting a single model.

## Layers
1. **Domain** (`src/scribeforge/domain/`) — engine-neutral page/block/line/token evidence, alignment, consensus, decisions, risk, and normalization.
2. **Application** (`src/scribeforge/pipeline/`) — resumable jobs and pipeline orchestration.
3. **Adapters** (`src/scribeforge/adapters/`) — MinerU, PaddleOCR, Surya, OpenAI-compatible VLM, and EPUB/DOCX exporters.
4. **Persistence** (`src/scribeforge/storage/sqlite/`) — layered SQLite package (`_base.py` connection/lock infrastructure, `models.py`, `schema.py`, `projects.py`, `jobs.py`, `ocr.py`, `verification.py`, `decisions.py`) re-exported through `SQLiteStore`, plus immutable source assets.
5. **CLI Backend** (`src/scribeforge/cli/`) — layered command package (`_parser.py`, `_common.py`, `_pipeline.py`, `_project.py`, `_review.py`, `_export.py`, `_benchmark.py`, `_runtime.py`, `_format.py`) behind the `scribeforge.cli` facade.
6. **Export** — EPUB 3 and DOCX from verified text only (`assemble_verified_content`); candidate EPUB export is a separate unverified layer.
7. **Desktop UI** (`clients/flutter_desktop/`) — Flutter Desktop is the only UI client. It runs the first-run wizard in-app, opens immutable source PDFs and separate raw-OCR EPUB candidates with human evaluation sidecars, and stays outside OCR model processes. The Python CLI is the local backend and automation surface; it never presents a window.

## Pipeline
IMPORT -> PREPROCESS -> PRIMARY_OCR -> SECONDARY_OCR -> ALIGN -> RISK -> VLM_REVIEW -> HUMAN_REVIEW -> EXPORT

Every stage is idempotent or records enough state to resume safely. Page-level work is committed incrementally.

## Runtime isolation
Model dependencies are expected to conflict. Each backend implements the same contract and may run in a separate Python environment/process. The core exchanges versioned serializable results.

## Text layers
- source OCR: immutable engine output
- comparison keys: conservative glyph folding used only for alignment/risk, never reading text
- verified: evidence-backed accepted transcription
- normalized export: explicit, reportable derivation from verified text; `preserve` by default
- editorial: optional future author/user edits

No downstream layer may mutate upstream evidence.

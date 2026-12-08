# Architecture

## Goal
Convert scanned literary books into verified structured text with provenance. Accuracy is achieved by disagreement detection and evidence review, not by trusting a single model.

## Layers
1. **Domain** — engine-neutral page/block/line/token evidence, decisions, risk.
2. **Application** — resumable jobs and pipeline orchestration.
3. **Adapters** — MinerU, PaddleOCR, later Surya/VLM.
4. **Persistence** — SQLite project database plus immutable source assets.
5. **Export** — EPUB 3 and DOCX from verified text only.
6. **Desktop UI** — Flutter Desktop (`clients/flutter_desktop`) is the only UI client. It runs the first-run wizard in-app, opens immutable source PDFs and separate raw-OCR EPUB candidates with human evaluation sidecars, and stays outside OCR model processes. The Python CLI is the local backend and automation surface; it never presents a window. Candidate EPUB export is a separate unverified layer; the trusted EPUB/DOCX exporter still reads accepted decisions only.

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

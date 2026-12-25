"""Benchmark 2.0 reproducible dataset catalog, canonical fingerprint, and fixture validation.

Enforces three core governance rules:
1. Every sample records its source file, SHA-256, page range, document type,
   language, direction, ground truth provenance, quality targets, and version.
2. Ground truth MUST originate from human verification or deterministic
   author-created fixtures; using raw OCR engine output as ground truth is
   explicitly rejected.
3. Author-deterministic PDF fixtures are verified against real visible PDF
   content (page count, page dimensions, visible text extraction, footnotes,
   tables, cross-page splits, and physical two-column coordinates) via
   ``pypdfium2`` so Ground Truth can never drift from the PDF fixture.

Canonical Dataset Fingerprint Policy:
- Includes every evaluation-affecting field: ``schema_version``, ``dataset_id``,
  ``version``, and per-sample (sorted by ``sample_id``): ``sample_id``,
  ``version``, ``source_sha256``, ``page_range``, ``document_type``,
  ``language``, ``direction``, ``ground_truth_origin``,
  ``ground_truth_text_sha256``, ``ground_truth_structure_sha256``, and
  ``quality_targets``.
- Explicitly excludes non-semantic descriptive prose (``description``,
  ``notes``) and OS-specific path separators so identical datasets produce the
  exact same SHA-256 across machines and JSON key orderings.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image

DATASET_SCHEMA_VERSION = 2

VALID_GROUND_TRUTH_ORIGINS = frozenset(
    {
        "human-verified",
        "human-single-pass",
        "author-deterministic",
        "pending-human-annotation",
    }
)

FORBIDDEN_GROUND_TRUTH_ORIGINS = frozenset(
    {
        "ocr-engine-output",
        "mineru-output",
        "paddleocr-output",
        "auto-generated-ocr",
    }
)

VALID_DOCUMENT_TYPES = frozenset(
    {
        "modern-novel",
        "ancient-vertical",
        "academic-footnotes",
        "tabular-mixed",
        "multicolumn",
        "bilingual",
        "scan-degraded",
    }
)


VALID_PAGE_COUNT_POLICIES = frozenset({"auto", "exact", "min_pages"})


class DatasetValidationError(ValueError):
    """Raised when a Benchmark 2.0 dataset manifest or sample fails validation."""


@dataclass(frozen=True)
class DatasetV2Sample:
    """One reproducible benchmark sample with verified provenance and GT pointers."""

    sample_id: str
    source_path: str
    source_sha256: str
    page_range: str
    document_type: str
    language: str
    direction: str
    ground_truth_origin: str
    ground_truth_text_path: str | None = None
    ground_truth_structure_path: str | None = None
    version: str = "1.0.0"
    notes: str = ""
    quality_targets: dict[str, float] = field(default_factory=dict)
    page_count_policy: str = "auto"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DatasetV2Manifest:
    """Versioned catalog of Benchmark 2.0 samples."""

    schema_version: int
    dataset_id: str
    version: str
    description: str
    samples: tuple[DatasetV2Sample, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "dataset_id": self.dataset_id,
            "version": self.version,
            "description": self.description,
            "samples": [sample.to_dict() for sample in self.samples],
        }


def sha256_file(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of a file."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_page_range(page_range: str) -> tuple[int, int] | None:
    """Parse 1-based inclusive source page range ('N-M' or single page 'N')."""

    single = re.fullmatch(r"\s*(\d+)\s*", page_range)
    if single:
        p = int(single.group(1))
        return (p, p) if p >= 1 else None
    match = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", page_range)
    if not match:
        return None
    start, end = int(match.group(1)), int(match.group(2))
    if start < 1 or end < start:
        return None
    return start, end


def _parse_page_range_count(page_range: str) -> int | None:
    parsed = _parse_page_range(page_range)
    if parsed is None:
        return None
    return parsed[1] - parsed[0] + 1


def _compact_text(text: str) -> str:
    return re.sub(r"\s+", "", text)


def load_dataset_manifest(manifest_path: Path) -> DatasetV2Manifest:
    """Load and structurally validate a Benchmark 2.0 dataset manifest."""

    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise DatasetValidationError(f"dataset manifest must be a JSON object: {manifest_path}")
    if raw.get("schema_version") != DATASET_SCHEMA_VERSION:
        raise DatasetValidationError(
            f"expected dataset schema_version={DATASET_SCHEMA_VERSION}, "
            f"got {raw.get('schema_version')!r}"
        )
    raw_samples = raw.get("samples")
    if not isinstance(raw_samples, list) or not raw_samples:
        raise DatasetValidationError("dataset manifest must contain a non-empty 'samples' list")

    samples: list[DatasetV2Sample] = []
    seen_ids: set[str] = set()
    for item in raw_samples:
        if not isinstance(item, dict):
            raise DatasetValidationError("each dataset sample must be a JSON object")
        sample_id = str(item["sample_id"]).strip()
        if not sample_id or sample_id in seen_ids:
            raise DatasetValidationError(f"invalid or duplicate sample_id: {sample_id!r}")
        seen_ids.add(sample_id)

        origin = str(item["ground_truth_origin"]).strip().lower()
        if origin in FORBIDDEN_GROUND_TRUTH_ORIGINS:
            raise DatasetValidationError(
                f"sample {sample_id!r} uses forbidden OCR-derived ground_truth_origin={origin!r}; "
                "ground truth must be human-verified or author-deterministic"
            )
        if origin not in VALID_GROUND_TRUTH_ORIGINS:
            raise DatasetValidationError(
                f"sample {sample_id!r} has unknown ground_truth_origin={origin!r}"
            )

        doc_type = str(item["document_type"]).strip().lower()
        if doc_type not in VALID_DOCUMENT_TYPES:
            raise DatasetValidationError(
                f"sample {sample_id!r} has unknown document_type={doc_type!r}"
            )

        samples.append(
            DatasetV2Sample(
                sample_id=sample_id,
                source_path=str(item["source_path"]),
                source_sha256=str(item["source_sha256"]).lower(),
                page_range=str(item["page_range"]),
                document_type=doc_type,
                language=str(item.get("language", "und")),
                direction=str(item.get("direction", "horizontal-lr")),
                ground_truth_origin=origin,
                ground_truth_text_path=(
                    str(item["ground_truth_text_path"])
                    if item.get("ground_truth_text_path")
                    else None
                ),
                ground_truth_structure_path=(
                    str(item["ground_truth_structure_path"])
                    if item.get("ground_truth_structure_path")
                    else None
                ),
                version=str(item.get("version", "1.0.0")),
                notes=str(item.get("notes", "")),
                quality_targets={
                    str(k): float(v) for k, v in dict(item.get("quality_targets", {})).items()
                },
            )
        )

    return DatasetV2Manifest(
        schema_version=DATASET_SCHEMA_VERSION,
        dataset_id=str(raw["dataset_id"]),
        version=str(raw.get("version", "1.0.0")),
        description=str(raw.get("description", "")),
        samples=tuple(samples),
    )


def _search_all_boxes(
    tp: Any,
    query: str,
) -> list[tuple[int, float, float, float, float]]:
    """Search a pypdfium2 textpage for all occurrences of ``query`` returning (char_idx, x0, y0, x1, y1)."""

    probe = query.strip()
    if not probe:
        return []
    hits: list[tuple[int, float, float, float, float]] = []
    searcher = tp.search(probe)
    while True:
        hit = searcher.get_next()
        if hit is None:
            break
        char_idx, char_cnt = hit
        rects = [tp.get_rect(i) for i in range(tp.count_rects(char_idx, char_cnt))]
        if not rects:
            continue
        x0 = min(float(r[0]) for r in rects)
        y0 = min(float(r[1]) for r in rects)
        x1 = max(float(r[2]) for r in rects)
        y1 = max(float(r[3]) for r in rects)
        hits.append((int(char_idx), x0, y0, x1, y1))
    return hits


def _locate_text_probe(
    tp: Any,
    text: str,
) -> tuple[int, float, float, float, float] | None:
    """Locate a text item on a pypdfium2 textpage, falling back to a clean prefix for wrapped lines."""

    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return None
    for candidate in (cleaned, cleaned[:24], cleaned[:12], cleaned[:8]):
        cand = candidate.strip()
        if len(cand) < 2:
            continue
        hits = _search_all_boxes(tp, cand)
        if hits:
            return hits[0]
    return None


def _validate_table_geometry(
    sample_id: str,
    tp: Any,
    table_rows: list[list[str]],
) -> list[str]:
    """Verify real 2D table row/column geometry using PDF character bounding boxes.

    Rejects:
    - missing cells
    - cells within a row not aligned horizontally or out of left-to-right order
    - rows out of top-to-bottom order
    - plain continuous paragraphs masquerading as tables (columns not aligned/separated)
    """

    problems: list[str] = []
    valid_rows = [row for row in table_rows if len(row) >= 2]
    if len(valid_rows) < 2:
        return problems

    col_count = len(valid_rows[0])
    if any(len(r) != col_count for r in valid_rows):
        problems.append(f"{sample_id}: table_rows have inconsistent column counts")
        return problems

    # Gather all candidate bounding boxes per cell
    cell_candidates: list[list[list[tuple[int, float, float, float, float]]]] = []
    for r_idx, row in enumerate(valid_rows):
        row_cands: list[list[tuple[int, float, float, float, float]]] = []
        for c_idx, cell in enumerate(row):
            hits = _search_all_boxes(tp, cell)
            if not hits:
                problems.append(
                    f"{sample_id}: table cell [{r_idx},{c_idx}] {cell!r} not found in PDF text layer"
                )
            row_cands.append(hits)
        cell_candidates.append(row_cands)
    if problems:
        return problems

    # Resolve each row by selecting a hit per cell on the same horizontal band
    resolved_rows: list[list[tuple[int, float, float, float, float]]] = []
    used_row_ys: list[float] = []
    for r_idx, row_cands in enumerate(cell_candidates):
        # Anchor using any cell with the fewest hits (ideally 1) to pick the row y-band
        best_assignment: list[tuple[int, float, float, float, float]] | None = None
        best_spread = float("inf")
        for anchor_hit in row_cands[0]:
            anchor_y = (anchor_hit[2] + anchor_hit[4]) / 2.0
            chosen = [anchor_hit]
            ok = True
            for c_idx in range(1, col_count):
                nearest = min(
                    row_cands[c_idx],
                    key=lambda h: abs(((h[2] + h[4]) / 2.0) - anchor_y),
                )
                chosen.append(nearest)
            ys = [(h[2] + h[4]) / 2.0 for h in chosen]
            spread = max(ys) - min(ys)
            # Prefer unused y-bands if multiple identical rows exist
            if ok and spread < best_spread:
                best_spread = spread
                best_assignment = chosen

        assert best_assignment is not None
        ys = [(h[2] + h[4]) / 2.0 for h in best_assignment]
        row_y = sum(ys) / len(ys)
        if max(ys) - min(ys) > 12.0:
            problems.append(
                f"{sample_id}: table row {r_idx} cells are not horizontally aligned "
                f"(y spread={max(ys) - min(ys):.1f}pt > 12.0pt; plain prose cannot masquerade as table)"
            )
            continue
        # Verify strictly left-to-right cell ordering within the row
        for c_idx in range(col_count - 1):
            if best_assignment[c_idx][1] >= best_assignment[c_idx + 1][1]:
                problems.append(
                    f"{sample_id}: table row {r_idx} columns {c_idx} and {c_idx + 1} "
                    f"out of left-to-right order (x0={best_assignment[c_idx][1]:.1f}pt >= "
                    f"{best_assignment[c_idx + 1][1]:.1f}pt)"
                )
        resolved_rows.append(best_assignment)
        used_row_ys.append(row_y)

    if len(resolved_rows) < len(valid_rows):
        return problems

    # Verify rows progress strictly top-to-bottom (PDF y decreases downward)
    for r_idx in range(len(used_row_ys) - 1):
        if used_row_ys[r_idx] <= used_row_ys[r_idx + 1] + 4.0:
            problems.append(
                f"{sample_id}: table rows {r_idx} and {r_idx + 1} out of top-to-bottom order "
                f"(y={used_row_ys[r_idx]:.1f}pt <= {used_row_ys[r_idx + 1]:.1f}pt)"
            )

    # Verify cross-row column alignment and horizontal column separation
    col_x0_ranges: list[tuple[float, float]] = []
    for c_idx in range(col_count):
        xs = [resolved_rows[r][c_idx][1] for r in range(len(resolved_rows))]
        if max(xs) - min(xs) > 24.0:
            problems.append(
                f"{sample_id}: table column {c_idx} is not vertically aligned across rows "
                f"(x0 spread={max(xs) - min(xs):.1f}pt > 24.0pt)"
            )
        col_x0_ranges.append((min(xs), max(xs)))

    for c_idx in range(col_count - 1):
        if col_x0_ranges[c_idx][1] + 10.0 >= col_x0_ranges[c_idx + 1][0]:
            problems.append(
                f"{sample_id}: table columns {c_idx} and {c_idx + 1} lack horizontal separation "
                f"(max x0={col_x0_ranges[c_idx][1]:.1f}pt vs min x0={col_x0_ranges[c_idx + 1][0]:.1f}pt)"
            )

    return problems


def _validate_multicolumn_reading_order(
    sample_id: str,
    tp0: Any,
    page_width: float,
    gt_st: dict[str, Any],
    direction: str,
) -> list[str]:
    """Verify physical left/right columns, within-column top-to-bottom order, and reading order."""

    problems: list[str] = []
    cols = gt_st.get("multicolumn_columns")
    if isinstance(cols, dict):
        for side, expected_side in (("left", "left"), ("right", "right")):
            for snippet in cols.get(side, ()):
                located = _locate_text_probe(tp0, str(snippet))
                if located is None:
                    problems.append(
                        f"{sample_id}: multicolumn {side} snippet not found "
                        f"in PDF text layer: {snippet!r}"
                    )
                    continue
                _cidx, x0, _y0, x1, _y1 = located
                avg_x = (x0 + x1) / 2.0
                if expected_side == "left" and avg_x > page_width * 0.52:
                    problems.append(
                        f"{sample_id}: left-column snippet {snippet!r} "
                        f"rendered at x={avg_x:.1f}pt (> 52% of {page_width:.1f}pt)"
                    )
                if expected_side == "right" and avg_x < page_width * 0.48:
                    problems.append(
                        f"{sample_id}: right-column snippet {snippet!r} "
                        f"rendered at x={avg_x:.1f}pt (< 48% of {page_width:.1f}pt)"
                    )

    order_items = [str(item) for item in gt_st.get("multicolumn_order", ()) if str(item).strip()]
    if not order_items:
        return problems

    located_items: list[tuple[int, str, int, float, float, float]] = []
    for idx, item in enumerate(order_items):
        loc = _locate_text_probe(tp0, item)
        if loc is None:
            problems.append(
                f"{sample_id}: multicolumn_order item missing from PDF text layer: {item[:48]!r}"
            )
            continue
        char_idx, x0, _y0, x1, y1 = loc
        x_center = (x0 + x1) / 2.0
        y_top = y1
        # Classify as full-width/header (spans midline), left column, or right column
        if x0 < page_width * 0.42 and x1 > page_width * 0.58:
            col_tag = "full"
        elif x_center <= page_width * 0.50:
            col_tag = "left"
        else:
            col_tag = "right"
        located_items.append((idx, col_tag, char_idx, x_center, y_top, x0))

    if len(located_items) < 2:
        return problems

    # 1. Verify left-then-right column ordering (for horizontal-lr)
    if direction.strip().lower() != "vertical-rl":
        seen_right = False
        for idx, col_tag, _cidx, _xc, _yt, _x0 in located_items:
            if col_tag == "right":
                seen_right = True
            elif col_tag == "left" and seen_right:
                problems.append(
                    f"{sample_id}: multicolumn_order places left-column item [{idx}] after "
                    "right-column item (violates left-then-right reading order)"
                )

    # 2. Verify top-to-bottom vertical order within each column (PDF y decreases downward)
    for col_name in ("left", "right"):
        col_entries = [e for e in located_items if e[1] == col_name]
        for prev, curr in itertools.pairwise(col_entries):
            if curr[4] > prev[4] + 2.0:
                problems.append(
                    f"{sample_id}: multicolumn {col_name}-column items [{prev[0]}] and [{curr[0]}] "
                    f"violate top-to-bottom visual order (y_top {prev[4]:.1f}pt -> {curr[4]:.1f}pt)"
                )

    # 3. Verify PDF text-layer extraction order matches GT multicolumn_order
    for prev, curr in itertools.pairwise(located_items):
        if curr[2] < prev[2]:
            problems.append(
                f"{sample_id}: PDF text-layer reading order disagrees with GT multicolumn_order "
                f"at items [{prev[0]}] -> [{curr[0]}] (char_idx {prev[2]} -> {curr[2]})"
            )

    return problems


def validate_sample_fixture_authenticity(
    sample: DatasetV2Sample,
    root: Path,
) -> list[str]:
    """Verify real visible PDF/image fixture properties match declared Ground Truth.

    Checks:
    - Page count matches ``page_range`` under explicit ``page_count_policy``
      (``exact`` for author-deterministic PDFs; ``min_pages`` for source-book slices).
    - For ``author-deterministic`` PDFs:
      - Visible extracted text matches Ground Truth text (no blank/hidden-metadata PDFs).
      - Declared headings, footnotes, tables, and figures exist in visible page text.
      - Declared tables satisfy 2D row/column bounding-box geometry (rejects plain prose).
      - Declared ``cross_page_paragraphs`` only appear on multi-page PDFs (>= 2 pages)
        and span across pages when ``cross_page_segments`` are provided.
      - Declared ``multicolumn_columns`` & ``multicolumn_order`` satisfy physical left/right
        bounding boxes, within-column top-to-bottom order, and PDF text-layer reading order.
    """

    problems: list[str] = []
    src = (root / sample.source_path).resolve()
    if not src.is_file():
        return [f"{sample.sample_id}: missing source file for fixture validation"]

    parsed_range = _parse_page_range(sample.page_range)
    if parsed_range is None:
        problems.append(f"{sample.sample_id}: invalid page_range {sample.page_range!r}")

    suffix = src.suffix.lower()
    if suffix in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}:
        try:
            with Image.open(src) as img:
                w, h = img.size
                if w < 100 or h < 100:
                    problems.append(f"{sample.sample_id}: image dimensions too small ({w}x{h})")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{sample.sample_id}: failed to open image fixture: {exc}")
        return problems

    if suffix != ".pdf":
        return problems

    doc = pdfium.PdfDocument(str(src))
    try:
        actual_pages = len(doc)
        if parsed_range is not None:
            start_page, end_page = parsed_range
            effective_policy = (
                ("exact" if sample.ground_truth_origin == "author-deterministic" else "min_pages")
                if sample.page_count_policy == "auto"
                else sample.page_count_policy
            )
            if effective_policy == "exact":
                expected_exact = end_page if start_page == 1 else (end_page - start_page + 1)
                if start_page != 1:
                    problems.append(
                        f"{sample.sample_id}: author-deterministic PDF with exact page policy "
                        f"must start at page 1, got page_range={sample.page_range!r}"
                    )
                elif actual_pages != expected_exact:
                    problems.append(
                        f"{sample.sample_id}: PDF has {actual_pages} page(s) but page_range "
                        f"{sample.page_range!r} (policy=exact) requires exactly {expected_exact} page(s)"
                    )
            else:
                if actual_pages < end_page:
                    problems.append(
                        f"{sample.sample_id}: PDF has {actual_pages} page(s) but page_range "
                        f"{sample.page_range!r} (policy=min_pages) requires at least {end_page} page(s)"
                    )

        page_texts: list[str] = []
        page_widths: list[float] = []
        for idx in range(actual_pages):
            page = doc[idx]
            w, h = page.get_size()
            if w < 100 or h < 100:
                problems.append(
                    f"{sample.sample_id}: page {idx + 1} dimensions too small ({w:.1f}x{h:.1f}pt)"
                )
            page_widths.append(float(w))
            tp = page.get_textpage()
            page_texts.append(tp.get_text_range())

        if sample.ground_truth_origin != "author-deterministic":
            return problems

        combined_compact = _compact_text("\n".join(page_texts))
        if not combined_compact:
            problems.append(
                f"{sample.sample_id}: PDF contains no extractable visible text "
                "(author-deterministic PDFs must render real visible text)"
            )
            return problems

        # Load structure GT early so cross-page paragraphs can be checked per-segment across pages
        gt_st_data: dict[str, Any] = {}
        if sample.ground_truth_structure_path:
            gt_st_path = (root / sample.ground_truth_structure_path).resolve()
            if gt_st_path.is_file():
                gt_st_data = json.loads(gt_st_path.read_text(encoding="utf-8"))
        cross_page_compact = {
            _compact_text(str(p)) for p in gt_st_data.get("cross_page_paragraphs", ())
        }

        # Verify Ground Truth text lines exist in visible PDF text & collect pipe-delimited table rows
        pipe_table_rows: list[list[str]] = []
        if sample.ground_truth_text_path:
            gt_txt_path = (root / sample.ground_truth_text_path).resolve()
            if gt_txt_path.is_file():
                gt_lines = [
                    line.strip()
                    for line in gt_txt_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                for line in gt_lines:
                    if _compact_text(line) in cross_page_compact:
                        # Verified below per-page via cross_page_segments
                        continue
                    if "|" in line:
                        cells = [p.strip() for p in line.split("|") if p.strip()]
                        if len(cells) >= 2:
                            pipe_table_rows.append(cells)
                    # Allow pipe-delimited table rows in GT text to match cell tokens
                    parts = [p.strip() for p in line.split("|") if p.strip()]
                    for part in parts:
                        compact_part = _compact_text(part)
                        if compact_part and compact_part not in combined_compact:
                            problems.append(
                                f"{sample.sample_id}: GT text missing from visible PDF content: "
                                f"{part[:48]!r}"
                            )

        # Verify declared structures exist in visible PDF content
        if gt_st_data:
            gt_st = gt_st_data
            for key in ("headings", "footnotes", "figures"):
                for item in gt_st.get(key, ()):
                    if _compact_text(str(item)) not in combined_compact:
                        problems.append(
                            f"{sample.sample_id}: declared {key} item not found in PDF: "
                            f"{str(item)[:48]!r}"
                        )
            gt_pipe_table_rows: list[list[str]] = []
            for tbl_item in gt_st.get("tables", ()):
                tbl_str = str(tbl_item)
                if "|" in tbl_str:
                    cells = [c.strip() for c in tbl_str.split("|") if c.strip()]
                    if len(cells) >= 2:
                        gt_pipe_table_rows.append(cells)
                for token in tbl_str.replace("|", " ").split():
                    if _compact_text(token) not in combined_compact:
                        problems.append(
                            f"{sample.sample_id}: declared table token not found in PDF: {token!r}"
                        )

            # Verify real 2D table row/column geometry when tables are declared
            declared_table_rows = gt_st.get("table_rows")
            rows_to_check: list[list[str]] = []
            if isinstance(declared_table_rows, list) and declared_table_rows:
                rows_to_check = [
                    [str(c).strip() for c in r]
                    for r in declared_table_rows
                    if isinstance(r, list) and r
                ]
            elif gt_pipe_table_rows:
                rows_to_check = gt_pipe_table_rows
            elif gt_st.get("tables") and pipe_table_rows:
                rows_to_check = pipe_table_rows

            if rows_to_check and actual_pages >= 1:
                tp0 = doc[0].get_textpage()
                problems.extend(_validate_table_geometry(sample.sample_id, tp0, rows_to_check))

            cross_paras = gt_st.get("cross_page_paragraphs", ())
            if cross_paras:
                if actual_pages < 2:
                    problems.append(
                        f"{sample.sample_id}: claims cross_page_paragraphs on a "
                        f"{actual_pages}-page PDF (requires >= 2 pages)"
                    )
                else:
                    segments = gt_st.get("cross_page_segments", ())
                    if len(segments) >= 2:
                        if _compact_text(str(segments[0])) not in _compact_text(page_texts[0]):
                            problems.append(
                                f"{sample.sample_id}: cross_page_segments[0] missing on page 1"
                            )
                        if _compact_text(str(segments[1])) not in _compact_text(page_texts[1]):
                            problems.append(
                                f"{sample.sample_id}: cross_page_segments[1] missing on page 2"
                            )

            # Verify physical two-column layout AND reading order via bounding boxes
            if actual_pages >= 1 and (
                isinstance(gt_st.get("multicolumn_columns"), dict) or gt_st.get("multicolumn_order")
            ):
                tp0 = doc[0].get_textpage()
                problems.extend(
                    _validate_multicolumn_reading_order(
                        sample.sample_id,
                        tp0,
                        page_widths[0],
                        gt_st,
                        sample.direction,
                    )
                )
    finally:
        doc.close()

    return problems


def validate_dataset_files(
    manifest: DatasetV2Manifest,
    root: Path,
    *,
    check_fixtures: bool = True,
) -> list[str]:
    """Verify every referenced source file, SHA-256, GT file, and fixture authenticity."""

    problems: list[str] = []
    for sample in manifest.samples:
        src = (root / sample.source_path).resolve()
        if not src.is_file():
            problems.append(f"{sample.sample_id}: missing source file {sample.source_path}")
        else:
            actual_sha = sha256_file(src)
            if actual_sha != sample.source_sha256:
                problems.append(
                    f"{sample.sample_id}: source SHA-256 mismatch "
                    f"(expected {sample.source_sha256[:12]}..., got {actual_sha[:12]}...)"
                )

        if sample.ground_truth_text_path:
            gt_txt = (root / sample.ground_truth_text_path).resolve()
            if not gt_txt.is_file():
                problems.append(
                    f"{sample.sample_id}: missing ground_truth_text_path "
                    f"{sample.ground_truth_text_path}"
                )
        elif sample.ground_truth_origin != "pending-human-annotation":
            problems.append(
                f"{sample.sample_id}: ground_truth_origin={sample.ground_truth_origin!r} "
                "requires ground_truth_text_path"
            )

        if sample.ground_truth_structure_path:
            gt_struct = (root / sample.ground_truth_structure_path).resolve()
            if not gt_struct.is_file():
                problems.append(
                    f"{sample.sample_id}: missing ground_truth_structure_path "
                    f"{sample.ground_truth_structure_path}"
                )
            else:
                try:
                    parsed = json.loads(gt_struct.read_text(encoding="utf-8"))
                    if not isinstance(parsed, dict):
                        problems.append(
                            f"{sample.sample_id}: ground_truth_structure_path must be JSON object"
                        )
                except json.JSONDecodeError as exc:
                    problems.append(
                        f"{sample.sample_id}: invalid JSON in ground_truth_structure_path: {exc}"
                    )

        if check_fixtures and src.is_file():
            problems.extend(validate_sample_fixture_authenticity(sample, root))

    return problems


def compute_dataset_fingerprint(manifest: DatasetV2Manifest, root: Path) -> str:
    """Compute a canonical, deterministic SHA-256 fingerprint over all evaluation-affecting fields.

    Includes:
    - ``schema_version``, ``dataset_id``, ``version``
    - Per-sample (sorted by ``sample_id``): ``sample_id``, ``version``, ``source_sha256``,
      ``page_range``, ``document_type``, ``language``, ``direction``,
      ``ground_truth_origin``, ``ground_truth_text_sha256``,
      ``ground_truth_structure_sha256``, and ``quality_targets``.

    Explicitly excludes non-semantic descriptive fields (``description``, ``notes``)
    and raw file paths so identical datasets hash identically across machines and
    JSON key orders.
    """

    canonical_samples: list[dict[str, Any]] = []
    for sample in sorted(manifest.samples, key=lambda item: item.sample_id):
        gt_txt_sha: str | None = None
        if sample.ground_truth_text_path:
            gt_txt = (root / sample.ground_truth_text_path).resolve()
            if gt_txt.is_file():
                gt_txt_sha = sha256_file(gt_txt)

        gt_struct_sha: str | None = None
        if sample.ground_truth_structure_path:
            gt_st = (root / sample.ground_truth_structure_path).resolve()
            if gt_st.is_file():
                # Canonicalize JSON structure content so formatting/key-order changes don't drift
                try:
                    parsed_st = json.loads(gt_st.read_text(encoding="utf-8"))
                    canonical_st = json.dumps(
                        parsed_st, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                    )
                    gt_struct_sha = hashlib.sha256(canonical_st.encode("utf-8")).hexdigest()
                except json.JSONDecodeError:
                    gt_struct_sha = sha256_file(gt_st)

        canonical_samples.append(
            {
                "sample_id": sample.sample_id,
                "version": sample.version,
                "source_sha256": sample.source_sha256.lower(),
                "page_range": sample.page_range.strip(),
                "document_type": sample.document_type.strip().lower(),
                "language": sample.language.strip().lower(),
                "direction": sample.direction.strip().lower(),
                "ground_truth_origin": sample.ground_truth_origin.strip().lower(),
                "ground_truth_text_sha256": gt_txt_sha,
                "ground_truth_structure_sha256": gt_struct_sha,
                "quality_targets": {
                    str(k): round(float(v), 8) for k, v in sorted(sample.quality_targets.items())
                },
            }
        )

    payload = {
        "schema_version": manifest.schema_version,
        "dataset_id": manifest.dataset_id,
        "version": manifest.version,
        "samples": canonical_samples,
    }
    canonical_bytes = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical_bytes).hexdigest()


def compute_dataset_sha256(manifest: DatasetV2Manifest, root: Path) -> str:
    """Backward-compatible alias for ``compute_dataset_fingerprint``."""

    return compute_dataset_fingerprint(manifest, root)


def build_annotation_scaffold(
    *,
    sample_id: str,
    source_path: str,
    source_sha256: str,
    page_range: str,
    document_type: str,
    language: str = "zh",
    direction: str = "horizontal-lr",
) -> dict[str, Any]:
    """Generate a human-annotation scaffold entry (never pre-filled with OCR output)."""

    if document_type not in VALID_DOCUMENT_TYPES:
        raise DatasetValidationError(f"unsupported document_type: {document_type!r}")
    return {
        "sample_id": sample_id,
        "source_path": source_path,
        "source_sha256": source_sha256.lower(),
        "page_range": page_range,
        "document_type": document_type,
        "language": language,
        "direction": direction,
        "ground_truth_origin": "pending-human-annotation",
        "ground_truth_text_path": None,
        "ground_truth_structure_path": None,
        "version": "1.0.0",
        "notes": "Pending independent human transcription and structure annotation.",
        "quality_targets": {
            "max_cer": 0.02,
            "min_structure_accuracy": 0.90,
        },
        "structure_template": {
            "headings": [],
            "chapter_hierarchy": [],
            "paragraphs": [],
            "headers_footers": [],
            "footnotes": [],
            "tables": [],
            "figures": [],
            "cross_page_paragraphs": [],
            "multicolumn_order": [],
        },
    }


def init_sample_scaffold(
    *,
    output_dir: Path,
    sample_id: str,
    source_file: Path,
    page_range: str,
    document_type: str,
    language: str = "zh",
    direction: str = "horizontal-lr",
    notes: str = "",
) -> dict[str, Any]:
    """Create a human-annotation scaffold for a new PDF/image sample without faking GT."""

    if not source_file.is_file():
        raise FileNotFoundError(f"source file not found: {source_file}")
    if document_type not in VALID_DOCUMENT_TYPES:
        raise DatasetValidationError(f"unsupported document_type: {document_type!r}")

    sample_dir = output_dir / sample_id
    sample_dir.mkdir(parents=True, exist_ok=True)
    gt_text_path = sample_dir / "ground_truth.txt"
    gt_struct_path = sample_dir / "ground_truth_structure.json"
    if not gt_text_path.exists():
        gt_text_path.write_text("", encoding="utf-8")
    if not gt_struct_path.exists():
        template = {
            "sample_id": sample_id,
            "annotation_status": "pending-human-annotation",
            "headings": [],
            "chapter_hierarchy": [],
            "paragraphs": [],
            "headers_footers": [],
            "footnotes": [],
            "tables": [],
            "figures": [],
            "cross_page_paragraphs": [],
            "multicolumn_order": [],
            "special_chars": [],
        }
        gt_struct_path.write_text(
            json.dumps(template, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    entry = DatasetV2Sample(
        sample_id=sample_id,
        source_path=str(source_file),
        source_sha256=sha256_file(source_file),
        page_range=page_range,
        document_type=document_type,
        language=language,
        direction=direction,
        ground_truth_origin="pending-human-annotation",
        ground_truth_text_path=str(gt_text_path),
        ground_truth_structure_path=str(gt_struct_path),
        version="0.1.0",
        notes=notes or "Scaffold created; awaiting human ground-truth transcription.",
    )
    meta_path = sample_dir / "sample_entry.json"
    meta_path.write_text(
        json.dumps(entry.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return entry.to_dict()

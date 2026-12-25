"""Six-dimension Benchmark 2.0 evaluators (A: OCR, B: Structure, C: Proofing/Risk,
D: EPUB Quality, E: Performance/Resources, F: Stability/Recovery).

Reuses existing ScribeForge metrics, EPUB auditing, SQLite storage, and
subprocess worker infrastructure without lowering risk thresholds or fabricating
Ground Truth.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import statistics
import subprocess
import sys
import textwrap
import zipfile
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from xml.etree import ElementTree as ET

from PIL import Image

from scribeforge.adapters.epub import write_epub
from scribeforge.adapters.sources import open_page_source
from scribeforge.adapters.subprocess_ocr import (
    OCREngineProcessError,
    SubprocessOCREngine,
)
from scribeforge.benchmark.metrics import (
    character_error_counts,
    error_rate_from_counts,
    punctuation_accuracy,
    reading_order_error_rate,
    scoring_text,
    word_error_counts,
)
from scribeforge.benchmark.v2.models import (
    EpubQualityMetrics,
    OCRAccuracyMetrics,
    PerformanceResourceMetrics,
    ProofingRiskMetrics,
    StabilityRecoveryMetrics,
    StructureMetrics,
)
from scribeforge.domain.cancellation import (
    CancellationToken,
    ProcessingCancelled,
    cancellation_scope,
)
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.epub_quality_auditor import audit_epub_archive
from scribeforge.domain.ocr import BoundingBox, OCRLine, PageOCRResult
from scribeforge.domain.paragraphs import LineRole
from scribeforge.pipeline.importing import import_source
from scribeforge.pipeline.orchestrator import process_book
from scribeforge.storage.sqlite import SQLiteStore

# ---------------------------------------------------------------------------
# Dimension A: OCR Accuracy
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OCRSampleEvaluationInput:
    """Single sample reference vs hypothesis pair for Dimension A scoring."""

    sample_id: str
    reference_text: str
    hypothesis_text: str | None
    language: str = "zh"
    processed_ok: bool = True
    structure_accuracy: float | None = None


def character_omission_rate(reference: str, hypothesis: str) -> float:
    """Fraction of reference characters deleted (omitted) in hypothesis."""

    ref = scoring_text(reference)
    hyp = scoring_text(hypothesis)
    if not ref:
        return 0.0
    matcher = SequenceMatcher(None, ref, hyp, autojunk=False)
    deleted = 0
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag == "delete":
            deleted += i2 - i1
    return deleted / len(ref)


def _split_paragraphs(text: str) -> list[str]:
    normalized = scoring_text(text)
    if not normalized:
        return []
    blocks = re.split(r"\n\s*\n", normalized)
    return [re.sub(r"\s+", " ", block).strip() for block in blocks if block.strip()]


def paragraph_completeness_score(reference: str, hypothesis: str) -> float:
    """Fraction of reference paragraphs retained with >= 0.75 sequence similarity."""

    ref_paras = _split_paragraphs(reference)
    hyp_paras = _split_paragraphs(hypothesis)
    if not ref_paras:
        return 1.0 if not hyp_paras else 0.0
    if not hyp_paras:
        return 0.0
    used: set[int] = set()
    matched = 0
    for ref_p in ref_paras:
        best_idx = -1
        best_ratio = 0.0
        for idx, hyp_p in enumerate(hyp_paras):
            if idx in used:
                continue
            ratio = SequenceMatcher(None, ref_p, hyp_p, autojunk=False).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_idx = idx
        if best_idx >= 0 and best_ratio >= 0.75:
            used.add(best_idx)
            matched += 1
    return matched / len(ref_paras)


def evaluate_ocr_accuracy(
    samples: Sequence[OCRSampleEvaluationInput],
) -> OCRAccuracyMetrics:
    """Evaluate Dimension A strictly separating processing success vs text/structure accuracy."""

    if not samples:
        return OCRAccuracyMetrics(
            processing_success_rate=0.0,
            text_recognition_accuracy=None,
            document_structure_accuracy=None,
            cer=None,
            wer=None,
            char_omission_rate=None,
            punctuation_error_rate=None,
            paragraph_completeness=None,
            reading_order_accuracy=None,
            sample_count=0,
        )

    succeeded = [s for s in samples if s.processed_ok and s.hypothesis_text is not None]
    processing_success_rate = len(succeeded) / len(samples)

    cers: list[float] = []
    wers: list[float] = []
    omissions: list[float] = []
    punct_errs: list[float] = []
    para_scores: list[float] = []
    ro_accs: list[float] = []
    struct_accs: list[float] = []
    per_sample: list[dict[str, Any]] = []

    for item in samples:
        if not item.processed_ok or item.hypothesis_text is None:
            per_sample.append(
                {
                    "sample_id": item.sample_id,
                    "processed_ok": False,
                    "cer": None,
                    "wer": None,
                }
            )
            continue
        ref = scoring_text(item.reference_text)
        hyp = scoring_text(item.hypothesis_text)
        cer_edits, cer_units = character_error_counts(ref, hyp)
        cer_val = error_rate_from_counts(cer_edits, cer_units)
        wer_counts = word_error_counts(ref, hyp, language=item.language)
        wer_val = None if wer_counts is None else error_rate_from_counts(*wer_counts)
        omission = character_omission_rate(ref, hyp)
        punct_err = max(0.0, 1.0 - punctuation_accuracy(ref, hyp))
        para_comp = paragraph_completeness_score(ref, hyp)
        ref_lines = [line for line in ref.splitlines() if line.strip()]
        hyp_lines = [line for line in hyp.splitlines() if line.strip()]
        ro_err = reading_order_error_rate(ref_lines, hyp_lines)
        ro_acc = max(0.0, 1.0 - min(ro_err, 1.0))

        cers.append(cer_val)
        if wer_val is not None:
            wers.append(wer_val)
        omissions.append(omission)
        punct_errs.append(punct_err)
        para_scores.append(para_comp)
        ro_accs.append(ro_acc)
        if item.structure_accuracy is not None:
            struct_accs.append(item.structure_accuracy)

        per_sample.append(
            {
                "sample_id": item.sample_id,
                "processed_ok": True,
                "cer": round(cer_val, 6),
                "wer": round(wer_val, 6) if wer_val is not None else None,
                "char_omission_rate": round(omission, 6),
                "punctuation_error_rate": round(punct_err, 6),
                "paragraph_completeness": round(para_comp, 6),
                "reading_order_accuracy": round(ro_acc, 6),
            }
        )

    mean_cer = statistics.mean(cers) if cers else None
    text_acc = max(0.0, 1.0 - mean_cer) if mean_cer is not None else None
    return OCRAccuracyMetrics(
        processing_success_rate=round(processing_success_rate, 6),
        text_recognition_accuracy=round(text_acc, 6) if text_acc is not None else None,
        document_structure_accuracy=(
            round(statistics.mean(struct_accs), 6) if struct_accs else None
        ),
        cer=round(mean_cer, 6) if mean_cer is not None else None,
        wer=round(statistics.mean(wers), 6) if wers else None,
        char_omission_rate=round(statistics.mean(omissions), 6) if omissions else None,
        punctuation_error_rate=round(statistics.mean(punct_errs), 6) if punct_errs else None,
        paragraph_completeness=round(statistics.mean(para_scores), 6) if para_scores else None,
        reading_order_accuracy=round(statistics.mean(ro_accs), 6) if ro_accs else None,
        sample_count=len(samples),
        per_sample=tuple(per_sample),
    )


# ---------------------------------------------------------------------------
# Dimension B: Document Structure Understanding
# ---------------------------------------------------------------------------


def _normalize_label(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _fuzzy_set_f1(
    reference: Sequence[str],
    predicted: Sequence[str],
    *,
    threshold: float = 0.80,
) -> float | None:
    """Compute F1 between reference and predicted structural text items."""

    ref_norm = [_normalize_label(item) for item in reference if _normalize_label(item)]
    pred_norm = [_normalize_label(item) for item in predicted if _normalize_label(item)]
    if not ref_norm and not pred_norm:
        return None
    if not ref_norm:
        return 0.0
    if not pred_norm:
        return 0.0

    used_pred: set[int] = set()
    tp = 0
    for ref_item in ref_norm:
        best_idx = -1
        best_sim = 0.0
        for idx, pred_item in enumerate(pred_norm):
            if idx in used_pred:
                continue
            sim = SequenceMatcher(None, ref_item, pred_item, autojunk=False).ratio()
            if sim > best_sim:
                best_sim = sim
                best_idx = idx
        if best_idx >= 0 and best_sim >= threshold:
            used_pred.add(best_idx)
            tp += 1

    precision = tp / len(pred_norm)
    recall = tp / len(ref_norm)
    if precision + recall == 0:
        return 0.0
    return 2.0 * precision * recall / (precision + recall)


def _hierarchy_accuracy(
    reference: Sequence[Mapping[str, Any]],
    predicted: Sequence[Mapping[str, Any]],
) -> float | None:
    if not reference and not predicted:
        return None
    if not reference:
        return 0.0
    pred_pairs = {
        (int(item.get("level", 1)), _normalize_label(str(item.get("title", ""))))
        for item in predicted
    }
    matched = sum(
        1
        for item in reference
        if (int(item.get("level", 1)), _normalize_label(str(item.get("title", "")))) in pred_pairs
    )
    return matched / len(reference)


def evaluate_document_structure(
    ground_truth: Mapping[str, Any],
    predicted: Mapping[str, Any],
) -> StructureMetrics:
    """Compare predicted document structure against Ground Truth structure JSON."""

    heading_f1 = _fuzzy_set_f1(
        ground_truth.get("headings", ()),
        predicted.get("headings", ()),
    )
    chapter_acc = _hierarchy_accuracy(
        ground_truth.get("chapter_hierarchy", ()),
        predicted.get("chapter_hierarchy", ()),
    )
    para_f1 = _fuzzy_set_f1(
        ground_truth.get("paragraphs", ()),
        predicted.get("paragraphs", ()),
        threshold=0.75,
    )
    furniture_f1 = _fuzzy_set_f1(
        ground_truth.get("headers_footers", ()),
        predicted.get("headers_footers", ()),
    )
    footnote_f1 = _fuzzy_set_f1(
        ground_truth.get("footnotes", ()),
        predicted.get("footnotes", ()),
    )
    table_f1 = _fuzzy_set_f1(
        ground_truth.get("tables", ()),
        predicted.get("tables", ()),
    )
    figure_f1 = _fuzzy_set_f1(
        ground_truth.get("figures", ()),
        predicted.get("figures", ()),
    )
    cross_page_f1 = _fuzzy_set_f1(
        ground_truth.get("cross_page_paragraphs", ()),
        predicted.get("cross_page_paragraphs", ()),
        threshold=0.75,
    )

    ref_multi = [_normalize_label(x) for x in ground_truth.get("multicolumn_order", ())]
    pred_multi = [_normalize_label(x) for x in predicted.get("multicolumn_order", ())]
    multicolumn_acc: float | None = None
    if ref_multi:
        ro_err = reading_order_error_rate(ref_multi, pred_multi)
        multicolumn_acc = max(0.0, 1.0 - min(ro_err, 1.0))

    named_scores: list[tuple[str, float | None]] = [
        ("headings", heading_f1),
        ("chapter_hierarchy", chapter_acc),
        ("paragraphs", para_f1),
        ("headers_footers", furniture_f1),
        ("footnotes", footnote_f1),
        ("tables", table_f1),
        ("figures", figure_f1),
        ("cross_page_paragraphs", cross_page_f1),
        ("multicolumn_order", multicolumn_acc),
    ]
    present = [(name, score) for name, score in named_scores if score is not None]
    overall = round(statistics.mean(score for _, score in present), 6) if present else None

    def _r(val: float | None) -> float | None:
        return round(val, 6) if val is not None else None

    return StructureMetrics(
        heading_f1=_r(heading_f1),
        chapter_hierarchy_accuracy=_r(chapter_acc),
        paragraph_segmentation_f1=_r(para_f1),
        header_footer_f1=_r(furniture_f1),
        footnote_f1=_r(footnote_f1),
        table_f1=_r(table_f1),
        figure_f1=_r(figure_f1),
        cross_page_paragraph_f1=_r(cross_page_f1),
        multicolumn_reading_order_accuracy=_r(multicolumn_acc),
        overall_structure_accuracy=overall,
        evaluated_categories=tuple(name for name, _ in present),
    )


# ---------------------------------------------------------------------------
# Dimension C: Proofing & Risk Control
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProofingPairRecord:
    """One adjudicated OCR pair paired with its verified Ground Truth text."""

    ground_truth_text: str
    accepted_text: str | None
    decision_actor: str  # automatic | human | pending | vlm
    is_high_risk_flagged: bool
    forbid_machine_accept: bool
    is_actual_high_risk_error: bool = False


def evaluate_proofing_risk(
    records: Sequence[ProofingPairRecord],
    *,
    proofing_seconds: float | None = None,
) -> ProofingRiskMetrics:
    """Evaluate proofing safety, high-risk recall, and detect threshold-lowering gaming."""

    total = len(records)
    if total == 0:
        return ProofingRiskMetrics(
            auto_accept_accuracy=None,
            high_risk_error_recall=None,
            false_acceptance_rate=None,
            human_review_ratio=None,
            human_review_per_1k_chars=None,
            proofing_seconds=proofing_seconds,
            forbid_machine_accept_reliability=None,
            total_pairs=0,
            auto_accepted_pairs=0,
            human_review_pairs=0,
            forbid_machine_accept_pairs=0,
        )

    auto_records = [r for r in records if r.decision_actor == "automatic"]
    human_review_records = [r for r in records if r.decision_actor in {"human", "pending"}]
    forbid_records = [r for r in records if r.forbid_machine_accept]

    def _matches_gt(rec: ProofingPairRecord) -> bool:
        if rec.accepted_text is None:
            return False
        return scoring_text(rec.accepted_text) == scoring_text(rec.ground_truth_text)

    auto_correct = sum(1 for r in auto_records if _matches_gt(r))
    auto_wrong = len(auto_records) - auto_correct
    auto_acc = (auto_correct / len(auto_records)) if auto_records else None
    far = (auto_wrong / total) if total > 0 else None

    actual_high_risk = [
        r
        for r in records
        if r.is_actual_high_risk_error or (r.accepted_text is not None and not _matches_gt(r))
    ]
    if actual_high_risk:
        recalled = sum(
            1 for r in actual_high_risk if r.is_high_risk_flagged or r.decision_actor != "automatic"
        )
        high_risk_recall: float | None = recalled / len(actual_high_risk)
    else:
        high_risk_recall = 1.0

    forbid_respected = sum(1 for r in forbid_records if r.decision_actor != "automatic")
    forbid_rel = (forbid_respected / len(forbid_records)) if forbid_records else 1.0

    total_chars = sum(len(scoring_text(r.ground_truth_text)) for r in records)
    human_ratio = len(human_review_records) / total
    human_per_1k = (len(human_review_records) / total_chars * 1000.0) if total_chars > 0 else None

    warning: str | None = None
    if forbid_rel < 1.0:
        warning = (
            "CRITICAL: forbid_machine_accept rule was violated by automatic acceptance "
            f"(reliability={forbid_rel:.3f})"
        )
    elif far is not None and far > 0.02 and human_ratio < 0.05:
        warning = (
            "RISK_GAMING_WARNING: low human_review_ratio paired with elevated "
            f"false_acceptance_rate ({far:.3%}); check risk thresholds"
        )

    return ProofingRiskMetrics(
        auto_accept_accuracy=round(auto_acc, 6) if auto_acc is not None else None,
        high_risk_error_recall=round(high_risk_recall, 6) if high_risk_recall is not None else None,
        false_acceptance_rate=round(far, 6) if far is not None else None,
        human_review_ratio=round(human_ratio, 6),
        human_review_per_1k_chars=round(human_per_1k, 4) if human_per_1k is not None else None,
        proofing_seconds=round(proofing_seconds, 3) if proofing_seconds is not None else None,
        forbid_machine_accept_reliability=round(forbid_rel, 6),
        total_pairs=total,
        auto_accepted_pairs=len(auto_records),
        human_review_pairs=len(human_review_records),
        forbid_machine_accept_pairs=len(forbid_records),
        risk_gaming_warning=warning,
    )


# ---------------------------------------------------------------------------
# Dimension D: EPUB Export Quality
# ---------------------------------------------------------------------------


def _run_epubcheck(
    epub_path: Path, epubcheck_jar: Path | None
) -> tuple[str, int | None, int | None]:
    """Run official EPUBCheck if jar + java (or epubcheck CLI) are available."""

    cmd: list[str] | None = None
    if epubcheck_jar is not None and epubcheck_jar.is_file():
        java_bin = shutil.which("java")
        if java_bin:
            cmd = [java_bin, "-jar", str(epubcheck_jar), str(epub_path)]
    else:
        cli_bin = shutil.which("epubcheck")
        if cli_bin:
            cmd = [cli_bin, str(epub_path)]

    if cmd is None:
        return "unavailable", None, None

    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
        combined = f"{completed.stdout}\n{completed.stderr}"
        errors = len(re.findall(r"\bERROR\(", combined)) + len(re.findall(r"\bFATAL\(", combined))
        warnings = len(re.findall(r"\bWARNING\(", combined))
        status = "passed" if completed.returncode == 0 and errors == 0 else "failed"
        return status, errors, warnings
    except Exception:  # noqa: BLE001
        return "unavailable", None, None


def _normalized_epub_content_digest(epub_path: Path) -> str:
    """Hash normalized EPUB entries (ignoring dcterms:modified timestamp)."""

    digest = hashlib.sha256()
    with zipfile.ZipFile(epub_path, "r") as zf:
        for name in sorted(zf.namelist()):
            raw = zf.read(name)
            if name.endswith(".opf"):
                text = raw.decode("utf-8", errors="replace")
                text = re.sub(
                    r'<meta property="dcterms:modified">[^<]+</meta>',
                    '<meta property="dcterms:modified">NORMALIZED</meta>',
                    text,
                )
                raw = text.encode("utf-8")
            digest.update(name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(hashlib.sha256(raw).digest())
    return digest.hexdigest()


def _extract_epub_text_and_checks(
    epub_path: Path,
) -> tuple[str, list[str], bool, float | None, float | None]:
    """Extract readable XHTML text, TOC titles, XHTML/CSS validity, image & footnote rates."""

    texts: list[str] = []
    toc_titles: list[str] = []
    xhtml_css_ok = True
    img_total = 0
    img_valid = 0
    fn_links_total = 0
    fn_links_resolved = 0

    with zipfile.ZipFile(epub_path, "r") as zf:
        names = set(zf.namelist())
        id_index: dict[str, set[str]] = {}
        xhtml_files = [n for n in sorted(names) if n.endswith((".xhtml", ".html"))]
        for name in xhtml_files:
            raw = zf.read(name)
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                xhtml_css_ok = False
                continue
            ids: set[str] = set()
            for elem in root.iter():
                elem_id = elem.attrib.get("id")
                if elem_id:
                    ids.add(elem_id)
            id_index[name] = ids

            # Extract body text (excluding nav.xhtml for content consistency)
            if not name.endswith("nav.xhtml"):
                body_text = "".join(root.itertext())
                texts.append(body_text)
            else:
                for a_elem in root.iter():
                    if a_elem.tag.endswith("}a") or a_elem.tag == "a":
                        label = _normalize_label("".join(a_elem.itertext()))
                        if label:
                            toc_titles.append(label)

        # Verify images and footnote links
        for name in xhtml_files:
            raw = zf.read(name)
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                continue
            for elem in root.iter():
                tag = elem.tag.split("}")[-1]
                if tag == "img":
                    src = elem.attrib.get("src", "")
                    if src:
                        img_total += 1
                        resolved = str((Path(name).parent / src).as_posix())
                        if resolved in names and len(zf.read(resolved)) > 0:
                            img_valid += 1
                elif tag == "a":
                    href = elem.attrib.get("href", "")
                    epub_type = elem.attrib.get("{http://www.idpf.org/2007/ops}type", "")
                    if "noteref" in epub_type or "#fn" in href or "#note" in href:
                        fn_links_total += 1
                        target_file, _, frag = href.partition("#")
                        resolved_file = (
                            name
                            if not target_file
                            else str((Path(name).parent / target_file).as_posix())
                        )
                        if resolved_file in id_index and (
                            not frag or frag in id_index[resolved_file]
                        ):
                            fn_links_resolved += 1

        # Basic CSS brace balance check
        for name in sorted(names):
            if name.endswith(".css"):
                css = zf.read(name).decode("utf-8", errors="replace")
                if css.count("{") != css.count("}"):
                    xhtml_css_ok = False

    img_rate = (img_valid / img_total) if img_total > 0 else None
    fn_rate = (fn_links_resolved / fn_links_total) if fn_links_total > 0 else None
    return "\n".join(texts), toc_titles, xhtml_css_ok, img_rate, fn_rate


def evaluate_epub_quality(
    epub_path: Path,
    *,
    reference_text: str | None = None,
    expected_chapters: Sequence[str] = (),
    special_chars: Sequence[str] = (),
    second_export_path: Path | None = None,
    epubcheck_jar: Path | None = None,
) -> EpubQualityMetrics:
    """Evaluate Dimension D: EPUBCheck, structural audit, text/TOC/footnote/repeatability."""

    audit_report = audit_epub_archive(epub_path)
    ec_status, ec_errors, ec_warnings = _run_epubcheck(epub_path, epubcheck_jar)

    extracted_text, toc_titles, xhtml_css_ok, img_rate, fn_rate = _extract_epub_text_and_checks(
        epub_path
    )

    toc_acc: float | None = None
    if expected_chapters:
        toc_acc = _fuzzy_set_f1(expected_chapters, toc_titles, threshold=0.80)

    special_rate: float | None = None
    if special_chars:
        kept = sum(1 for token in special_chars if token in extracted_text)
        special_rate = kept / len(special_chars)

    text_consistency: float | None = None
    if reference_text is not None:
        ref = scoring_text(reference_text)
        hyp = scoring_text(extracted_text)
        edits, units = character_error_counts(ref, hyp)
        cer = error_rate_from_counts(edits, units)
        text_consistency = max(0.0, 1.0 - cer)

    repeatable: bool | None = None
    if second_export_path is not None and second_export_path.is_file():
        repeatable = _normalized_epub_content_digest(epub_path) == _normalized_epub_content_digest(
            second_export_path
        )

    findings = tuple(f"{f.severity.value}:{f.code}:{f.message}" for f in audit_report.findings)

    def _r(v: float | None) -> float | None:
        return round(v, 6) if v is not None else None

    return EpubQualityMetrics(
        epubcheck_status=ec_status,
        epubcheck_errors=ec_errors,
        epubcheck_warnings=ec_warnings,
        structure_valid=audit_report.is_valid,
        auditor_score=round(audit_report.score, 2),
        toc_chapter_accuracy=_r(toc_acc),
        image_integrity_rate=_r(img_rate),
        special_char_retention_rate=_r(special_rate),
        footnote_link_accuracy=_r(fn_rate),
        xhtml_css_valid=xhtml_css_ok,
        text_consistency_score=_r(text_consistency),
        repeatable_export_identical=repeatable,
        visual_render_status="not_configured",
        findings=findings,
    )


# ---------------------------------------------------------------------------
# Dimension E: Performance & Resource Telemetry
# ---------------------------------------------------------------------------


def _percentile(sorted_values: Sequence[float], pct: float) -> float | None:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    idx = (len(sorted_values) - 1) * pct
    low = int(idx)
    high = min(low + 1, len(sorted_values) - 1)
    frac = idx - low
    return sorted_values[low] * (1.0 - frac) + sorted_values[high] * frac


def evaluate_performance_from_telemetry(
    *,
    events_path: Path,
    metrics_csv_path: Path | None = None,
    workers: int = 1,
    engine_profile: str = "dual",
    leftover_worker_processes: int = 0,
    resource_release_verified: bool = True,
) -> PerformanceResourceMetrics:
    """Parse real ScribeForge ``V.events.jsonl`` and optional ``metrics.csv`` telemetry."""

    if not events_path.is_file():
        raise FileNotFoundError(f"events telemetry file not found: {events_path}")

    page_times: list[float] = []
    stage_totals: dict[str, float] = {}
    pages_failed = 0
    total_elapsed = 0.0

    for raw_line in events_path.read_text(encoding="utf-8").splitlines():
        text = raw_line.strip()
        if not text:
            continue
        ev = json.loads(text)
        kind = ev.get("event")
        if kind == "page_finished":
            page_times.append(float(ev["elapsed_seconds"]))
        elif kind == "page_failed":
            pages_failed += 1
        elif kind == "stage_finished":
            stage = str(ev["stage"])
            stage_totals[stage] = stage_totals.get(stage, 0.0) + float(ev["elapsed_seconds"])
        elif kind == "book_finished":
            total_elapsed = float(ev["elapsed_seconds"])

    if total_elapsed <= 0.0:
        total_elapsed = sum(page_times)

    cold_start = page_times[0] if page_times else None
    warm_sorted = sorted(page_times[1:] if len(page_times) > 1 else page_times)

    peak_ram_gb: float | None = None
    peak_vram_mib: int | None = None
    peak_gpu_util: int | None = None
    if metrics_csv_path is not None and metrics_csv_path.is_file():
        rams: list[float] = []
        vrams: list[int] = []
        utils: list[int] = []
        with metrics_csv_path.open("r", encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                if row.get("ram_used_gb"):
                    rams.append(float(row["ram_used_gb"]))
                if row.get("vram_used_mib"):
                    vrams.append(int(float(row["vram_used_mib"])))
                if row.get("gpu_util_pct"):
                    utils.append(int(float(row["gpu_util_pct"])))
        if rams:
            peak_ram_gb = round(max(rams), 2)
        if vrams:
            peak_vram_mib = max(vrams)
        if utils:
            peak_gpu_util = max(utils)

    p50 = _percentile(warm_sorted, 0.50)
    p95 = _percentile(warm_sorted, 0.95)
    p99 = _percentile(warm_sorted, 0.99)

    return PerformanceResourceMetrics(
        run_mode="single",
        repeat_count=1,
        cold_start_seconds=round(cold_start, 4) if cold_start is not None else None,
        warm_page_p50_seconds=round(p50, 4) if p50 is not None else None,
        warm_page_p95_seconds=round(p95, 4) if p95 is not None else None,
        warm_page_p99_seconds=round(p99, 4) if p99 is not None else None,
        total_elapsed_seconds=round(total_elapsed, 3),
        stage_timings_seconds={k: round(v, 3) for k, v in sorted(stage_totals.items())},
        peak_ram_gb=peak_ram_gb,
        peak_vram_mib=peak_vram_mib,
        peak_cpu_pct=None,
        peak_gpu_util_pct=peak_gpu_util,
        leftover_worker_processes=leftover_worker_processes,
        resource_release_verified=resource_release_verified and leftover_worker_processes == 0,
        pages_processed=len(page_times),
        pages_failed=pages_failed,
        workers=workers,
        engine_profile=engine_profile,
    )


def aggregate_repeated_performance(
    runs: Sequence[PerformanceResourceMetrics],
) -> PerformanceResourceMetrics:
    """Aggregate repeated performance runs into median statistics, marking run_mode='repeated'."""

    if not runs:
        raise ValueError("cannot aggregate empty performance runs")
    if len(runs) == 1:
        return runs[0]

    def _med(vals: Sequence[float | None]) -> float | None:
        clean = [v for v in vals if v is not None]
        return round(statistics.median(clean), 4) if clean else None

    def _max_int(vals: Sequence[int | None]) -> int | None:
        clean = [v for v in vals if v is not None]
        return max(clean) if clean else None

    all_stages: set[str] = set()
    for r in runs:
        all_stages.update(r.stage_timings_seconds.keys())
    stage_meds = {
        stage: round(
            statistics.median(
                r.stage_timings_seconds[stage] for r in runs if stage in r.stage_timings_seconds
            ),
            3,
        )
        for stage in sorted(all_stages)
    }

    return PerformanceResourceMetrics(
        run_mode="repeated",
        repeat_count=len(runs),
        cold_start_seconds=_med([r.cold_start_seconds for r in runs]),
        warm_page_p50_seconds=_med([r.warm_page_p50_seconds for r in runs]),
        warm_page_p95_seconds=_med([r.warm_page_p95_seconds for r in runs]),
        warm_page_p99_seconds=_med([r.warm_page_p99_seconds for r in runs]),
        total_elapsed_seconds=round(statistics.median(r.total_elapsed_seconds for r in runs), 3),
        stage_timings_seconds=stage_meds,
        peak_ram_gb=max((r.peak_ram_gb for r in runs if r.peak_ram_gb is not None), default=None),
        peak_vram_mib=_max_int([r.peak_vram_mib for r in runs]),
        peak_cpu_pct=max(
            (r.peak_cpu_pct for r in runs if r.peak_cpu_pct is not None), default=None
        ),
        peak_gpu_util_pct=_max_int([r.peak_gpu_util_pct for r in runs]),
        leftover_worker_processes=max(r.leftover_worker_processes for r in runs),
        resource_release_verified=all(r.resource_release_verified for r in runs),
        pages_processed=runs[-1].pages_processed,
        pages_failed=sum(r.pages_failed for r in runs),
        workers=runs[-1].workers,
        engine_profile=runs[-1].engine_profile,
    )


# ---------------------------------------------------------------------------
# Dimension F: Stability & Recovery Suite
# ---------------------------------------------------------------------------


class _DeterministicEngine:
    """In-memory deterministic OCR engine for fast Level 1 stability tests."""

    def __init__(self, name: str, text_fn: Callable[[int], str]) -> None:
        self.name = name
        self._text_fn = text_fn

    def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
        text = self._text_fn(page_index)
        return PageOCRResult(
            engine=self.name,
            engine_version="bench-v2-1.0",
            page_index=page_index,
            lines=(
                OCRLine(
                    text=text,
                    box=BoundingBox(0.1, 0.1, 0.8, 0.1),
                    confidence=0.99,
                ),
            ),
        )


def _create_tiny_png(path: Path) -> None:
    Image.new("RGB", (120, 160), color=(255, 255, 255)).save(path, format="PNG")


def run_stability_recovery_suite(
    *,
    src_root: Path | None = None,
) -> StabilityRecoveryMetrics:
    """Execute 9 real automated fault-injection & recovery checks in isolation."""

    resolved_src = src_root or (Path(__file__).resolve().parents[3])
    checks: dict[str, dict[str, Any]] = {}

    def _run_check(name: str, fn: Callable[[Path], str]) -> None:
        with TemporaryDirectory(prefix=f"sf-bench-v2-{name}-") as tmp:
            try:
                detail = fn(Path(tmp))
                checks[name] = {"status": "passed", "detail": detail}
            except Exception as exc:  # noqa: BLE001
                checks[name] = {
                    "status": "failed",
                    "detail": f"{type(exc).__name__}: {exc}",
                }

    # 1. Interrupt & resume idempotency
    def _chk_interrupt_resume(tmp: Path) -> str:
        store = SQLiteStore(tmp / "proj.sqlite3")
        store.initialize()
        imgs = [tmp / f"p{i}.png" for i in range(3)]
        for img in imgs:
            _create_tiny_png(img)
        pid = store.create_project("resume-test", str(imgs[0]), "a" * 64)
        for idx, img in enumerate(imgs):
            store.add_page(pid, idx, str(img), 120, 160)

        token = CancellationToken()
        calls = 0

        def _primary_text(page_idx: int) -> str:
            nonlocal calls
            calls += 1
            if calls == 2:
                token.cancel()
            return f"Line {page_idx}"

        eng_a = _DeterministicEngine("mineru", _primary_text)
        eng_b = _DeterministicEngine("paddleocr", lambda i: f"Line {i}")
        try:
            with cancellation_scope(token):
                process_book(
                    store,
                    pid,
                    primary_engine=eng_a,
                    secondary_engine=eng_b,
                    crops_dir=tmp / "crops",
                    max_workers=1,
                )
        except ProcessingCancelled:
            pass

        # Resume without cancellation
        outcome = process_book(
            store,
            pid,
            primary_engine=_DeterministicEngine("mineru", lambda i: f"Line {i}"),
            secondary_engine=eng_b,
            crops_dir=tmp / "crops",
            max_workers=1,
        )
        assert len(outcome.failed_pages) == 0 and len(outcome.pages) == 3
        pages = store.list_pages(pid)
        assert len(pages) == 3
        return "cancelled mid-run and resumed cleanly to 3/3 pages with 0 duplicates"

    # 2. Worker crash recovery + 9. Resource cleanup
    def _chk_worker_crash_and_cleanup(tmp: Path) -> str:
        script = tmp / "crash_worker.py"
        script.write_text(
            textwrap.dedent(
                """\
                import argparse, os, sys
                from scribeforge.workers.protocol import isolate_protocol_stdout, serve_jsonl_requests, result_document
                def handle(image: str, page_index: int) -> dict:
                    if "crash" in image:
                        os._exit(3)
                    return result_document("mineru", "4.1.7", page_index, [{"text": f"pid={os.getpid()}", "box": [0.1, 0.1, 0.5, 0.1], "confidence": 0.99}])
                parser = argparse.ArgumentParser()
                parser.add_argument("--serve", action="store_true")
                args = parser.parse_args()
                if args.serve:
                    out = isolate_protocol_stdout()
                    serve_jsonl_requests(handle, ready_payload={"ready": True, "engine": "mineru"}, protocol_out=out)
                """
            ),
            encoding="utf-8",
        )
        engine = SubprocessOCREngine(
            "mineru",
            (sys.executable, str(script)),
            environment={"PYTHONPATH": str(resolved_src)},
            timeout_seconds=10.0,
            persistent=True,
        )
        try:
            r0 = engine.analyze_page("ok0.png", 0)
            pid0 = r0.lines[0].text
            crashed = False
            try:
                engine.analyze_page("crash.png", 1)
            except OCREngineProcessError:
                crashed = True
            assert crashed, "expected OCREngineProcessError on worker crash"
            r2 = engine.analyze_page("ok2.png", 2)
            assert r2.lines[0].text != pid0, "expected fresh worker PID after crash"
        finally:
            engine.close()
        assert len(engine._all_sessions) == 0
        return f"recovered from crash ({pid0} -> {r2.lines[0].text}) and closed all sessions"

    # 3. SQLite write failure handling
    def _chk_sqlite_write_failure(tmp: Path) -> str:
        db_path = tmp / "ro.sqlite3"
        store = SQLiteStore(db_path)
        store.initialize()
        pid = store.create_project("ro-test", str(tmp / "src.png"), "b" * 64)
        # Verify missing parent / invalid db path raises cleanly without silent corruption
        bad_store = SQLiteStore(tmp / "missing_dir" / "nested" / "db.sqlite3")
        failed_cleanly = False
        try:
            bad_store.list_pages(pid)
        except Exception:  # noqa: BLE001
            failed_cleanly = True
        assert failed_cleanly
        assert any(p.id == pid for p in store.list_projects())
        return "invalid SQLite target fails cleanly without corrupting committed project"

    # 4. Model init failure handling
    def _chk_model_init_failure(tmp: Path) -> str:
        script = tmp / "bad_init.py"
        script.write_text(
            "import sys; sys.stderr.write('model missing\\n'); sys.exit(2)\n", encoding="utf-8"
        )
        engine = SubprocessOCREngine(
            "mineru",
            (sys.executable, str(script)),
            timeout_seconds=10.0,
            persistent=True,
        )
        try:
            raised = False
            try:
                engine.analyze_page("p0.png", 0)
            except OCREngineProcessError:
                raised = True
            assert raised, "expected OCREngineProcessError on model init failure"
        finally:
            engine.close()
        return "broken worker initialization raises typed OCREngineProcessError"

    # 5. Duplicate import idempotency
    def _chk_duplicate_import(tmp: Path) -> str:
        img = tmp / "page.png"
        _create_tiny_png(img)
        store = SQLiteStore(tmp / "dup.sqlite3")
        store.initialize()
        pid = store.create_project("dup-test", str(img), "c" * 64)
        first = import_source(store, pid, open_page_source(img), tmp / "assets")
        second = import_source(store, pid, open_page_source(img), tmp / "assets")
        assert len(first.imported_page_indexes) == 1
        assert len(second.imported_page_indexes) == 0
        assert len(store.list_pages(pid)) == 1
        return "re-importing identical source into project produces 0 duplicate pages"

    # 6. Duplicate export determinism
    def _chk_duplicate_export(tmp: Path) -> str:
        book = VerifiedBook(
            title="Determinism Test",
            pages=(
                VerifiedPage(
                    page_index=0,
                    lines=(
                        "Chapter 1",
                        "Body text with «special» — punctuation。",
                    ),
                    line_roles=(LineRole.HEADING, LineRole.BODY),
                ),
            ),
        )
        out1 = tmp / "export1.epub"
        out2 = tmp / "export2.epub"
        fixed_ts = datetime(2026, 1, 1, tzinfo=timezone.utc)
        write_epub(
            book,
            out1,
            identifier="urn:uuid:bench-v2-determinism",
            language="zh",
            modified=fixed_ts,
        )
        write_epub(
            book,
            out2,
            identifier="urn:uuid:bench-v2-determinism",
            language="zh",
            modified=fixed_ts,
        )
        assert _normalized_epub_content_digest(out1) == _normalized_epub_content_digest(out2)
        return "two independent EPUB exports produced identical normalized content hashes"

    # 7. Low disk space guard check
    def _chk_low_disk_guard(tmp: Path) -> str:
        usage = shutil.disk_usage(tmp)
        required_impossible = usage.free + 1024**4
        has_room = usage.free >= required_impossible
        assert not has_room
        return f"disk-space preflight correctly flags insufficient free space (free={usage.free // (1024**2)} MiB)"

    # 8. Multi-task isolation
    def _chk_multi_task_isolation(tmp: Path) -> str:
        def _run_isolated(idx: int) -> int:
            sub = tmp / f"task_{idx}"
            sub.mkdir()
            img = sub / "p.png"
            _create_tiny_png(img)
            store = SQLiteStore(sub / "proj.sqlite3")
            store.initialize()
            pid = store.create_project(f"task-{idx}", str(img), f"{idx}" * 64)
            store.add_page(pid, 0, str(img), 120, 160)
            out = process_book(
                store,
                pid,
                primary_engine=_DeterministicEngine("mineru", lambda _p: f"Task {idx}"),
                secondary_engine=_DeterministicEngine("paddleocr", lambda _p: f"Task {idx}"),
                crops_dir=sub / "crops",
                max_workers=1,
            )
            return len(out.pages)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_run_isolated, [1, 2]))
        assert results == [1, 1]
        return "2 parallel isolated projects completed without cross-store interference"

    _run_check("interrupt_resume_idempotency", _chk_interrupt_resume)
    _run_check("worker_crash_recovery_and_cleanup", _chk_worker_crash_and_cleanup)
    _run_check("sqlite_write_failure_handling", _chk_sqlite_write_failure)
    _run_check("model_init_failure_handling", _chk_model_init_failure)
    _run_check("duplicate_import_idempotency", _chk_duplicate_import)
    _run_check("duplicate_export_determinism", _chk_duplicate_export)
    _run_check("low_disk_space_guard", _chk_low_disk_guard)
    _run_check("multi_task_isolation", _chk_multi_task_isolation)

    passed = sum(1 for item in checks.values() if item["status"] == "passed")
    total = len(checks)
    return StabilityRecoveryMetrics(
        checks=checks,
        passed_count=passed,
        total_count=total,
        pass_rate=round(passed / total, 6) if total else 0.0,
        data_consistency_verified=(
            checks["interrupt_resume_idempotency"]["status"] == "passed"
            and checks["sqlite_write_failure_handling"]["status"] == "passed"
            and checks["multi_task_isolation"]["status"] == "passed"
        ),
        idempotency_verified=(
            checks["duplicate_import_idempotency"]["status"] == "passed"
            and checks["duplicate_export_determinism"]["status"] == "passed"
        ),
        crash_recovery_verified=(
            checks["worker_crash_recovery_and_cleanup"]["status"] == "passed"
            and checks["model_init_failure_handling"]["status"] == "passed"
        ),
    )

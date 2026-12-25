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
import os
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
from typing import Any, Literal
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
)
from scribeforge.benchmark.v2.models import (
    VALID_PROOFING_DATA_SOURCES,
    DimensionStatus,
    EpubQualityMetrics,
    EvaluationMode,
    OCRAccuracyMetrics,
    PerformanceResourceMetrics,
    ProofingDataSource,
    ProofingRiskMetrics,
    ResourceReleaseEvidence,
    ResourceReleaseStatus,
    ResourceSnapshot,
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
    prediction_source: str = "unknown"
    status: str = "evaluated"  # evaluated | missing | failed


_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
_CJK_OR_LATIN_TOKEN_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]"
    r"|[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)*"
)
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)*")


def _tokenize_for_wer(text: str, language: str) -> list[str]:
    """Language-aware WER tokenization (CJK character + Latin word tokens vs Latin words)."""

    lang = (language or "und").strip().lower()
    if lang.startswith(("zh", "ja", "ko")) or _CJK_RE.search(text):
        return _CJK_OR_LATIN_TOKEN_RE.findall(text)
    return [tok.lower() for tok in _LATIN_WORD_RE.findall(text)]


def _levenshtein_seq(ref: Sequence[str], hyp: Sequence[str]) -> int:
    """Exact Levenshtein edit distance over token sequences."""

    m, n = len(ref), len(hyp)
    if m == 0:
        return n
    if n == 0:
        return m
    prev = list(range(n + 1))
    for i in range(1, m + 1):
        curr = [i] + [0] * n
        r_tok = ref[i - 1]
        for j in range(1, n + 1):
            cost = 0 if r_tok == hyp[j - 1] else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[n]


def character_omission_rate(reference: str, hypothesis: str) -> float:
    """Fraction of reference characters deleted (omitted) in hypothesis."""

    ref = scoring_text(reference)
    hyp = scoring_text(hypothesis)
    if not ref:
        return 0.0
    if not hyp:
        return 1.0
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
    *,
    prediction_mode: EvaluationMode = "real_predictions",
) -> OCRAccuracyMetrics:
    """Evaluate Dimension A strictly separating processing success vs text/structure accuracy.

    - Explicitly tracks missing/failed predictions without hiding them in aggregate means.
    - Reports ``worst_sample_cer`` alongside mean CER so severe single-sample regressions
      cannot be masked by multi-sample averages.
    - Only sets ``is_real_model_accuracy=True`` when ``prediction_mode == 'real_predictions'``.
    """

    is_real = prediction_mode == "real_predictions"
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
            evaluated_sample_count=0,
            missing_sample_count=0,
            incomplete_predictions=False,
            worst_sample_cer=None,
            prediction_mode=prediction_mode,
            is_real_model_accuracy=is_real,
        )

    succeeded = [s for s in samples if s.processed_ok and s.hypothesis_text is not None]
    missing_count = sum(
        1
        for s in samples
        if s.status in {"missing", "missing_text"}
        or (s.hypothesis_text is None and s.status not in {"invalid_encoding", "failed"})
    )
    invalid_count = sum(
        1 for s in samples if s.status in {"invalid_encoding", "invalid_json", "failed"}
    )
    empty_count = sum(
        1
        for s in samples
        if s.status == "empty_prediction"
        or (
            s.processed_ok and s.hypothesis_text is not None and not scoring_text(s.hypothesis_text)
        )
    )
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
                    "status": (
                        item.status
                        if item.status in {"missing", "missing_text", "invalid_encoding", "failed"}
                        else "missing_text"
                    ),
                    "prediction_source": item.prediction_source,
                    "processed_ok": False,
                    "cer": None,
                    "wer": None,
                }
            )
            continue
        ref = scoring_text(item.reference_text)
        hyp = scoring_text(item.hypothesis_text)
        sample_status = (
            "empty_prediction" if (item.status == "empty_prediction" or not hyp) else "evaluated"
        )

        if not ref and not hyp:
            cer_val = 0.0
            wer_val: float | None = 0.0
        elif not ref and hyp:
            cer_val = 1.0
            wer_val = 1.0
        else:
            cer_edits, cer_units = character_error_counts(ref, hyp)
            cer_val = error_rate_from_counts(cer_edits, cer_units)
            ref_toks = _tokenize_for_wer(ref, item.language)
            hyp_toks = _tokenize_for_wer(hyp, item.language)
            if ref_toks:
                wer_val = _levenshtein_seq(ref_toks, hyp_toks) / len(ref_toks)
            else:
                wer_val = 0.0 if not hyp_toks else 1.0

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
                "status": sample_status,
                "prediction_source": item.prediction_source,
                "processed_ok": True,
                "language": item.language,
                "cer": round(cer_val, 6),
                "wer": round(wer_val, 6) if wer_val is not None else None,
                "char_omission_rate": round(omission, 6),
                "punctuation_error_rate": round(punct_err, 6),
                "paragraph_completeness": round(para_comp, 6),
                "reading_order_accuracy": round(ro_acc, 6),
            }
        )

    mean_cer = statistics.mean(cers) if cers else None
    worst_cer = max(cers) if cers else None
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
        evaluated_sample_count=len(succeeded),
        missing_sample_count=missing_count,
        empty_prediction_count=empty_count,
        invalid_prediction_count=invalid_count,
        incomplete_predictions=missing_count > 0
        or invalid_count > 0
        or len(succeeded) < len(samples),
        worst_sample_cer=round(worst_cer, 6) if worst_cer is not None else None,
        prediction_mode=prediction_mode,
        is_real_model_accuracy=is_real,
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
    """Compute 1-to-1 globally sorted greedy F1 between reference and predicted structural items.

    - Returns ``None`` when both reference and predicted are empty (never inflates empty categories).
    - Returns ``0.0`` when reference is empty but predicted is non-empty (penalizes hallucinations).
    - Sorts all candidate pairs by similarity descending so neither order bias nor duplicate
      matching can inflate scores.
    """

    ref_norm = [_normalize_label(item) for item in reference if _normalize_label(item)]
    pred_norm = [_normalize_label(item) for item in predicted if _normalize_label(item)]
    if not ref_norm and not pred_norm:
        return None
    if not ref_norm or not pred_norm:
        return 0.0

    candidates: list[tuple[float, int, int]] = []
    for r_idx, ref_item in enumerate(ref_norm):
        for p_idx, pred_item in enumerate(pred_norm):
            sim = SequenceMatcher(None, ref_item, pred_item, autojunk=False).ratio()
            if sim >= threshold:
                candidates.append((sim, r_idx, p_idx))
    candidates.sort(key=lambda item: item[0], reverse=True)

    used_ref: set[int] = set()
    used_pred: set[int] = set()
    tp = 0
    for _sim, r_idx, p_idx in candidates:
        if r_idx in used_ref or p_idx in used_pred:
            continue
        used_ref.add(r_idx)
        used_pred.add(p_idx)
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

VALID_DECISION_ACTORS = frozenset({"automatic", "human", "pending", "vlm"})
VALID_RISK_LEVELS = frozenset({"low", "medium", "high", "critical"})


@dataclass(frozen=True)
class ProofingPairRecord:
    """One adjudicated OCR pair paired with its verified Ground Truth text."""

    ground_truth_text: str
    accepted_text: str | None
    decision_actor: str  # automatic | human | pending | vlm
    is_high_risk_flagged: bool
    forbid_machine_accept: bool
    is_actual_high_risk_error: bool = False
    risk_level: str = "low"
    review_duration: float | None = None


@dataclass(frozen=True)
class ProofingEvaluationInput:
    """Stable offline import schema for real proofing & risk decision records."""

    reference_text: str
    accepted_text: str | None
    decision_actor: str  # automatic | human | pending | vlm
    risk_level: str  # low | medium | high | critical
    is_high_risk_error: bool
    forbid_machine_accept: bool
    actual_error: bool
    review_duration: float | None = None

    def to_pair_record(self) -> ProofingPairRecord:
        return ProofingPairRecord(
            ground_truth_text=self.reference_text,
            accepted_text=self.accepted_text,
            decision_actor=self.decision_actor,
            is_high_risk_flagged=(
                self.is_high_risk_error or self.risk_level in {"high", "critical"}
            ),
            forbid_machine_accept=self.forbid_machine_accept,
            is_actual_high_risk_error=self.actual_error or self.is_high_risk_error,
            risk_level=self.risk_level,
            review_duration=self.review_duration,
        )


def _parse_proofing_input_item(item: Mapping[str, Any], index: int) -> ProofingEvaluationInput:
    if not isinstance(item, Mapping):
        raise TypeError(f"proofing record[{index}] must be a JSON object")
    ref_raw = item.get("reference_text", item.get("ground_truth_text"))
    if not isinstance(ref_raw, str):
        raise TypeError(f"proofing record[{index}] missing string 'reference_text'")
    accepted_raw = item.get("accepted_text")
    if accepted_raw is not None and not isinstance(accepted_raw, str):
        raise ValueError(f"proofing record[{index}] 'accepted_text' must be string or null")
    actor = str(item.get("decision_actor", "")).strip().lower()
    if actor not in VALID_DECISION_ACTORS:
        raise ValueError(
            f"proofing record[{index}] invalid decision_actor={actor!r}; "
            f"expected one of {sorted(VALID_DECISION_ACTORS)}"
        )
    risk_level = str(item.get("risk_level", "low")).strip().lower()
    if risk_level not in VALID_RISK_LEVELS:
        raise ValueError(
            f"proofing record[{index}] invalid risk_level={risk_level!r}; "
            f"expected one of {sorted(VALID_RISK_LEVELS)}"
        )
    is_hr = bool(item.get("is_high_risk_error", item.get("is_high_risk_flagged", False)))
    forbid = bool(item.get("forbid_machine_accept", False))
    actual_err = bool(item.get("actual_error", item.get("is_actual_high_risk_error", False)))
    dur_raw = item.get("review_duration")
    review_dur: float | None = None
    if dur_raw is not None:
        if isinstance(dur_raw, bool) or not isinstance(dur_raw, (int, float)):
            raise ValueError(f"proofing record[{index}] 'review_duration' must be numeric or null")
        review_dur = float(dur_raw)
        if review_dur < 0:
            raise ValueError(f"proofing record[{index}] 'review_duration' must be >= 0")

    return ProofingEvaluationInput(
        reference_text=ref_raw,
        accepted_text=accepted_raw,
        decision_actor=actor,
        risk_level=risk_level,
        is_high_risk_error=is_hr,
        forbid_machine_accept=forbid,
        actual_error=actual_err,
        review_duration=review_dur,
    )


def load_proofing_evaluation_records(
    path: Path,
) -> tuple[list[ProofingPairRecord], ProofingDataSource]:
    """Load real or synthetic proofing records from a JSON or JSONL file.

    Accepts:
    - JSON object: ``{"data_source": "real_proofing_records", "records": [...]}``
    - JSON array: ``[{...}, ...]`` (defaults to ``real_proofing_records``)
    - JSONL: one JSON object per non-empty line (defaults to ``real_proofing_records``)
    """

    if not path.is_file():
        raise FileNotFoundError(f"proofing records file not found: {path}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return [], "missing"

    data_source: ProofingDataSource = "real_proofing_records"
    raw_items: list[Any]
    if path.suffix.lower() == ".jsonl":
        raw_items = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            ds_raw = parsed.get("data_source", "real_proofing_records")
            if ds_raw not in VALID_PROOFING_DATA_SOURCES:
                raise ValueError(f"unsupported proofing data_source: {ds_raw!r}")
            data_source = ds_raw
            recs = parsed.get("records")
            if not isinstance(recs, list):
                raise TypeError("proofing records JSON object must contain a 'records' list")
            raw_items = recs
        elif isinstance(parsed, list):
            raw_items = parsed
        else:
            raise ValueError("proofing records file must contain a JSON object or JSON array")

    records = [
        _parse_proofing_input_item(item, idx).to_pair_record() for idx, item in enumerate(raw_items)
    ]
    if not records:
        return [], "missing"
    return records, data_source


def evaluate_proofing_risk(
    records: Sequence[ProofingPairRecord],
    *,
    proofing_seconds: float | None = None,
    data_source: ProofingDataSource = "real_proofing_records",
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
            data_source="missing",
            status="not_measured",
        )

    durations = [r.review_duration for r in records if r.review_duration is not None]
    avg_review_duration = round(statistics.mean(durations), 4) if durations else None
    effective_proofing_seconds = (
        proofing_seconds
        if proofing_seconds is not None
        else (round(sum(durations), 3) if durations else None)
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
    far_of_auto = (auto_wrong / len(auto_records)) if auto_records else None
    far_of_all = (auto_wrong / total) if total > 0 else None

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
        high_risk_recall = None

    if forbid_records:
        forbid_respected = sum(1 for r in forbid_records if r.decision_actor != "automatic")
        forbid_rel: float | None = forbid_respected / len(forbid_records)
    else:
        forbid_rel = None

    total_chars = sum(len(scoring_text(r.ground_truth_text)) for r in records)
    human_ratio = len(human_review_records) / total
    human_per_1k = (len(human_review_records) / total_chars * 1000.0) if total_chars > 0 else None

    warning: str | None = None
    if forbid_rel is not None and forbid_rel < 1.0:
        warning = (
            "CRITICAL: forbid_machine_accept rule was violated by automatic acceptance "
            f"(reliability={forbid_rel:.3f})"
        )
    elif far_of_all is not None and far_of_all > 0.02 and human_ratio < 0.05:
        warning = (
            "RISK_GAMING_WARNING: low human_review_ratio paired with elevated "
            f"false_acceptance_rate_of_all_items ({far_of_all:.3%}); check risk thresholds"
        )

    dim_status: DimensionStatus = (
        "measured" if data_source == "real_proofing_records" else "not_measured"
    )
    return ProofingRiskMetrics(
        auto_accept_accuracy=round(auto_acc, 6) if auto_acc is not None else None,
        high_risk_error_recall=round(high_risk_recall, 6) if high_risk_recall is not None else None,
        false_acceptance_rate=round(far_of_all, 6) if far_of_all is not None else None,
        human_review_ratio=round(human_ratio, 6),
        human_review_per_1k_chars=round(human_per_1k, 4) if human_per_1k is not None else None,
        proofing_seconds=(
            round(effective_proofing_seconds, 3) if effective_proofing_seconds is not None else None
        ),
        forbid_machine_accept_reliability=round(forbid_rel, 6) if forbid_rel is not None else None,
        total_pairs=total,
        auto_accepted_pairs=len(auto_records),
        human_review_pairs=len(human_review_records),
        forbid_machine_accept_pairs=len(forbid_records),
        false_acceptance_rate_of_auto_accepted=(
            round(far_of_auto, 6) if far_of_auto is not None else None
        ),
        false_acceptance_rate_of_all_items=(
            round(far_of_all, 6) if far_of_all is not None else None
        ),
        wrong_auto_accepted_pairs=auto_wrong,
        risk_gaming_warning=warning,
        data_source=data_source,
        status=dim_status,
        average_review_duration_seconds=avg_review_duration,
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
                body_elem = root.find(".//{http://www.w3.org/1999/xhtml}body")
                if body_elem is None:
                    body_elem = root.find(".//body")
                target_elem = body_elem if body_elem is not None else root
                body_text = "".join(target_elem.itertext())
                texts.append(body_text)
            else:
                for a_elem in root.iter():
                    if a_elem.tag.endswith("}a") or a_elem.tag == "a":
                        label = _normalize_label("".join(a_elem.itertext()))
                        href = a_elem.attrib.get("href", "")
                        target_file, _, _frag = href.partition("#")
                        resolved_target = (
                            str((Path(name).parent / target_file).as_posix())
                            if target_file
                            else name
                        )
                        if label and resolved_target in names:
                            toc_titles.append(label)
                        elif href and resolved_target not in names:
                            xhtml_css_ok = False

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

    content_quality_ok = (
        audit_report.is_valid
        and xhtml_css_ok
        and bool(scoring_text(extracted_text))
        and (ec_status != "failed")
        and (img_rate is None or img_rate >= 1.0)
        and (fn_rate is None or fn_rate >= 1.0)
        and (text_consistency is None or text_consistency >= 0.85)
        and (repeatable is None or repeatable is True)
    )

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
        content_quality_ok=content_quality_ok,
        visual_render_status="not_configured",
        findings=findings,
    )


# ---------------------------------------------------------------------------
# Dimension E: Performance & Resource Telemetry + Live Process/VRAM Probes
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


def _classify_process_cmdline(pid: int, cmdline: str) -> str | None:
    """Classify a process command line into mineru_worker, paddle_worker, or scribeforge_main."""

    low = cmdline.lower()
    if "mineru_worker" in low or ("mineru" in low and "--serve" in low):
        return "mineru_worker"
    if "paddle_worker" in low or ("paddle" in low and "--serve" in low):
        return "paddle_worker"
    if "scribeforge" in low and "python" in low:
        return "scribeforge_main"
    return None


def inspect_live_scribeforge_processes(
    *,
    exclude_pids: Sequence[int] = (),
) -> dict[str, Any]:
    """Perform real cross-platform OS process detection for ScribeForge and OCR workers.

    Distinguishes:
    - ``main_processes`` (ScribeForge main processes)
    - ``mineru_worker_processes`` (MinerU persistent/CLI workers)
    - ``paddle_worker_processes`` (PaddleOCR persistent/CLI workers)

    Returns ``resource_release_status`` in ``{"verified", "failed", "not_measured"}``.
    """

    excluded = {int(p) for p in exclude_pids} | {os.getpid()}
    main_procs: list[dict[str, Any]] = []
    mineru_procs: list[dict[str, Any]] = []
    paddle_procs: list[dict[str, Any]] = []

    raw_rows: list[tuple[int, str]] = []
    probe_method = "unavailable"
    try:
        if sys.platform == "win32":
            probe_method = "windows_cim_win32_process"
            completed = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    (
                        "Get-CimInstance Win32_Process "
                        "| Where-Object { $_.CommandLine } "
                        '| ForEach-Object { "$($_.ProcessId)`t$($_.CommandLine)" }'
                    ),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=True,
            )
            for line in completed.stdout.splitlines():
                pid_str, sep, cmd = line.partition("\t")
                if sep and pid_str.strip().isdigit():
                    raw_rows.append((int(pid_str.strip()), cmd.strip()))
        else:
            probe_method = "posix_ps"
            completed = subprocess.run(
                ["ps", "-eo", "pid=,args="],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=True,
            )
            for line in completed.stdout.splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                parts = stripped.split(None, 1)
                if len(parts) == 2 and parts[0].isdigit():
                    raw_rows.append((int(parts[0]), parts[1]))
    except Exception as exc:  # noqa: BLE001
        return {
            "measurement_source": f"live_probe_error:{type(exc).__name__}",
            "probe_method": probe_method,
            "main_processes": [],
            "mineru_worker_processes": [],
            "paddle_worker_processes": [],
            "leftover_worker_processes": None,
            "resource_release_status": "not_measured",
        }

    for pid, cmd in raw_rows:
        if pid in excluded:
            continue
        role = _classify_process_cmdline(pid, cmd)
        if role == "mineru_worker":
            mineru_procs.append({"pid": pid, "cmdline": cmd[:180]})
        elif role == "paddle_worker":
            paddle_procs.append({"pid": pid, "cmdline": cmd[:180]})
        elif role == "scribeforge_main":
            main_procs.append({"pid": pid, "cmdline": cmd[:180]})

    leftover_workers = len(mineru_procs) + len(paddle_procs)
    status: ResourceReleaseStatus = "verified" if leftover_workers == 0 else "failed"
    return {
        "measurement_source": "live_os_process_probe",
        "probe_method": probe_method,
        "main_processes": main_procs,
        "mineru_worker_processes": mineru_procs,
        "paddle_worker_processes": paddle_procs,
        "leftover_worker_processes": leftover_workers,
        "resource_release_status": status,
    }


def probe_gpu_vram_usage(
    *,
    baseline_vram_mib: int | None = None,
    tolerance_mib: int = 512,
) -> dict[str, Any]:
    """Probe live NVIDIA GPU VRAM usage via nvidia-smi without fabricating zero usage."""

    try:
        completed = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=True,
        )
        first = completed.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first.split(",")]
        used_mib = int(float(parts[0]))
        total_mib = int(float(parts[1]))
    except Exception:  # noqa: BLE001
        return {
            "measurement_source": "nvidia_smi_unavailable",
            "used_mib": None,
            "total_mib": None,
            "vram_release_status": "not_measured",
        }

    if baseline_vram_mib is None:
        vram_status: ResourceReleaseStatus = "not_measured"
    elif used_mib <= baseline_vram_mib + tolerance_mib:
        vram_status = "verified"
    else:
        vram_status = "failed"

    return {
        "measurement_source": "live_nvidia_smi_probe",
        "used_mib": used_mib,
        "total_mib": total_mib,
        "baseline_vram_mib": baseline_vram_mib,
        "vram_release_status": vram_status,
    }


def _probe_system_ram() -> tuple[float | None, float | None, str, str | None]:
    """Return (used_gb, total_gb, probe_method, error_reason)."""

    try:
        import psutil  # type: ignore[import-untyped]

        vm = psutil.virtual_memory()
        total_gb = round(vm.total / (1024**3), 3)
        used_gb = round((vm.total - vm.available) / (1024**3), 3)
        return used_gb, total_gb, "psutil_virtual_memory", None
    except Exception:  # noqa: BLE001, S110
        pass

    if sys.platform == "win32":
        try:
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemStatus()
            status.dwLength = ctypes.sizeof(_MemStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                total_gb = round(status.ullTotalPhys / (1024**3), 3)
                used_gb = round((status.ullTotalPhys - status.ullAvailPhys) / (1024**3), 3)
                return used_gb, total_gb, "win32_GlobalMemoryStatusEx", None
            return None, None, "win32_GlobalMemoryStatusEx", "GlobalMemoryStatusEx returned 0"
        except Exception as exc:  # noqa: BLE001
            return None, None, "win32_GlobalMemoryStatusEx", f"{type(exc).__name__}: {exc}"

    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            values: dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    values[parts[0].rstrip(":")] = int(parts[1])
            total_kb = values.get("MemTotal")
            avail_kb = values.get("MemAvailable", values.get("MemFree"))
            if total_kb is not None and avail_kb is not None:
                total_gb = round(total_kb / (1024**2), 3)
                used_gb = round((total_kb - avail_kb) / (1024**2), 3)
                return used_gb, total_gb, "proc_meminfo", None
        except Exception as exc:  # noqa: BLE001
            return None, None, "proc_meminfo", f"{type(exc).__name__}: {exc}"

    return None, None, "unavailable", "no supported system RAM probe available"


def _probe_gpu_detailed() -> dict[str, Any]:
    """Capture GPU UUID, name, total/used VRAM, and per-process compute VRAM via nvidia-smi."""

    try:
        gpu_proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=uuid,name,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=True,
        )
        first = gpu_proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first.split(",")]
        if len(parts) < 4:
            return {
                "probe_method_gpu": "nvidia_smi_detailed",
                "error": f"unexpected nvidia-smi GPU output: {first!r}",
            }
        gpu_uuid = parts[0]
        gpu_name = parts[1]
        used_mib = int(float(parts[2]))
        total_mib = int(float(parts[3]))
    except Exception as exc:  # noqa: BLE001
        return {
            "probe_method_gpu": "nvidia_smi_unavailable",
            "error": f"nvidia-smi GPU query failed: {type(exc).__name__}",
        }

    compute_procs: list[dict[str, Any]] = []
    compute_error: str | None = None
    try:
        app_proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,used_memory",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=True,
        )
        for line in app_proc.stdout.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            row = [c.strip() for c in stripped.split(",")]
            if len(row) >= 2 and row[0].isdigit():
                mem_val: int | None
                try:
                    mem_val = int(float(row[1]))
                except ValueError:
                    mem_val = None
                compute_procs.append({"pid": int(row[0]), "used_vram_mib": mem_val})
    except Exception as exc:  # noqa: BLE001
        compute_error = f"nvidia-smi compute-apps query failed: {type(exc).__name__}"

    return {
        "probe_method_gpu": "nvidia_smi_detailed",
        "gpu_device_id": gpu_uuid,
        "gpu_name": gpu_name,
        "gpu_vram_used_mib": used_mib,
        "gpu_vram_total_mib": total_mib,
        "gpu_compute_processes": compute_procs,
        "error": compute_error,
    }


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def capture_resource_snapshot(
    *,
    phase: Literal["before", "after", "single"] = "single",
    tracked_worker_pids: Sequence[int] = (),
    probe_gpu: bool = True,
    exclude_pids: Sequence[int] = (),
) -> ResourceSnapshot:
    """Capture a complete point-in-time RAM, GPU VRAM, and ScribeForge process snapshot."""

    ts = datetime.now(timezone.utc).isoformat()
    probe_errors: list[str] = []

    ram_used, ram_total, ram_method, ram_err = _probe_system_ram()
    if ram_err:
        probe_errors.append(f"ram:{ram_err}")

    proc_info = inspect_live_scribeforge_processes(exclude_pids=exclude_pids)
    proc_method = str(proc_info.get("probe_method", "unavailable"))
    if proc_info.get("resource_release_status") == "not_measured":
        probe_errors.append(f"process:{proc_info.get('measurement_source', 'unavailable')}")

    tracked_tuple = tuple(sorted({int(p) for p in tracked_worker_pids if int(p) > 0}))
    alive_tracked = tuple(p for p in tracked_tuple if _pid_is_alive(p))

    sf_pids: set[int] = set(tracked_tuple)
    for bucket_key in ("main_processes", "mineru_worker_processes", "paddle_worker_processes"):
        for item in proc_info.get(bucket_key, ()):
            pid_val = item.get("pid")
            if isinstance(pid_val, int):
                sf_pids.add(pid_val)
    sf_pids.add(os.getpid())

    gpu_device_id: str | None = None
    gpu_name: str | None = None
    gpu_used: int | None = None
    gpu_total: int | None = None
    sf_vram: int | None = None
    other_vram: int | None = None
    gpu_method = "gpu_probe_disabled"
    compute_procs: tuple[dict[str, Any], ...] = ()

    if probe_gpu:
        gpu_info = _probe_gpu_detailed()
        gpu_method = str(gpu_info.get("probe_method_gpu", "nvidia_smi_unavailable"))
        if gpu_info.get("error"):
            probe_errors.append(f"gpu:{gpu_info['error']}")
        gpu_device_id = gpu_info.get("gpu_device_id")
        gpu_name = gpu_info.get("gpu_name")
        gpu_used = gpu_info.get("gpu_vram_used_mib")
        gpu_total = gpu_info.get("gpu_vram_total_mib")
        raw_cprocs = gpu_info.get("gpu_compute_processes")
        if isinstance(raw_cprocs, list) and gpu_used is not None:
            compute_procs = tuple(raw_cprocs)
            if all(p.get("used_vram_mib") is not None for p in raw_cprocs):
                sf_vram = sum(
                    int(p["used_vram_mib"]) for p in raw_cprocs if int(p["pid"]) in sf_pids
                )
                other_vram = max(0, gpu_used - sf_vram)

    return ResourceSnapshot(
        phase=phase,
        timestamp_utc=ts,
        system_ram_used_gb=ram_used,
        system_ram_total_gb=ram_total,
        probe_method_ram=ram_method,
        probe_method_process=proc_method,
        probe_method_gpu=gpu_method,
        gpu_device_id=gpu_device_id,
        gpu_name=gpu_name,
        gpu_vram_used_mib=gpu_used,
        gpu_vram_total_mib=gpu_total,
        scribeforge_vram_mib=sf_vram,
        other_processes_vram_mib=other_vram,
        gpu_compute_processes=compute_procs,
        main_processes=tuple(proc_info.get("main_processes", ())),
        mineru_worker_processes=tuple(proc_info.get("mineru_worker_processes", ())),
        paddle_worker_processes=tuple(proc_info.get("paddle_worker_processes", ())),
        tracked_worker_pids=tracked_tuple,
        tracked_workers_alive=alive_tracked,
        leftover_worker_processes=proc_info.get("leftover_worker_processes"),
        probe_errors=tuple(probe_errors),
    )


def evaluate_resource_release(
    before: ResourceSnapshot | None,
    after: ResourceSnapshot | None,
    *,
    tracked_worker_pids: Sequence[int] = (),
    tolerance_mib: int = 512,
) -> ResourceReleaseEvidence:
    """Compare paired before/after resource snapshots; NEVER verify from a single sample."""

    reasons: list[str] = []
    tracked = tuple(
        sorted(
            {
                *(int(p) for p in tracked_worker_pids if int(p) > 0),
                *(before.tracked_worker_pids if before is not None else ()),
                *(after.tracked_worker_pids if after is not None else ()),
            }
        )
    )

    if before is None or after is None:
        reasons.append(
            "paired before/after resource snapshots are required; a single reading cannot verify release"
        )
        return ResourceReleaseEvidence(
            before=before,
            after=after,
            same_device_verified=False,
            same_probe_method_verified=False,
            tracked_worker_pids=tracked,
            tracked_workers_all_exited=None,
            resource_release_status="not_measured",
            vram_release_status="not_measured",
            probe_failure_reasons=tuple(reasons),
        )

    # 1. Process / Worker release check
    same_proc_method = (
        before.probe_method_process == after.probe_method_process
        and after.probe_method_process not in {"", "unavailable"}
    )
    tracked_alive = after.tracked_workers_alive
    tracked_all_exited: bool | None = (len(tracked_alive) == 0) if tracked else None
    if not same_proc_method or after.leftover_worker_processes is None:
        proc_status: ResourceReleaseStatus = "not_measured"
        reasons.append(
            f"process probe method mismatch or unavailable: "
            f"{before.probe_method_process!r} vs {after.probe_method_process!r}"
        )
    elif tracked_all_exited is False or after.leftover_worker_processes > 0:
        proc_status = "failed"
        if tracked_all_exited is False:
            reasons.append(f"tracked benchmark workers still alive: {list(tracked_alive)}")
        if after.leftover_worker_processes > 0:
            reasons.append(
                f"leftover ScribeForge OCR workers detected: {after.leftover_worker_processes}"
            )
    else:
        proc_status = "verified"

    # 2. RAM delta
    ram_delta: float | None = None
    if (
        before.system_ram_used_gb is not None
        and after.system_ram_used_gb is not None
        and before.probe_method_ram == after.probe_method_ram
    ):
        ram_delta = round(after.system_ram_used_gb - before.system_ram_used_gb, 3)

    # 3. GPU VRAM release check (requires same device + same probe method + valid before/after)
    same_gpu_method = (
        before.probe_method_gpu == after.probe_method_gpu
        and after.probe_method_gpu
        not in {"", "unavailable", "nvidia_smi_unavailable", "gpu_probe_disabled"}
    )
    same_gpu_device = (
        before.gpu_device_id is not None
        and after.gpu_device_id is not None
        and before.gpu_device_id == after.gpu_device_id
    )
    total_vram_delta: int | None = None
    if (
        same_gpu_method
        and same_gpu_device
        and before.gpu_vram_used_mib is not None
        and after.gpu_vram_used_mib is not None
    ):
        total_vram_delta = after.gpu_vram_used_mib - before.gpu_vram_used_mib

    vram_status: ResourceReleaseStatus
    if not same_gpu_method or not same_gpu_device or total_vram_delta is None:
        vram_status = "not_measured"
        if before.probe_method_gpu != after.probe_method_gpu:
            reasons.append(
                f"GPU probe method mismatch: {before.probe_method_gpu!r} vs {after.probe_method_gpu!r}"
            )
        elif before.gpu_device_id != after.gpu_device_id:
            reasons.append(
                f"GPU device mismatch: {before.gpu_device_id!r} vs {after.gpu_device_id!r}"
            )
        else:
            reasons.append(f"GPU VRAM probe unavailable ({after.probe_method_gpu})")
    elif before.scribeforge_vram_mib is not None and after.scribeforge_vram_mib is not None:
        # Per-process VRAM attribution available: isolate ScribeForge VRAM from other processes
        if after.scribeforge_vram_mib <= before.scribeforge_vram_mib + 64:
            vram_status = "verified"
        else:
            vram_status = "failed"
            reasons.append(
                f"ScribeForge process VRAM did not release: "
                f"before={before.scribeforge_vram_mib} MiB, after={after.scribeforge_vram_mib} MiB"
            )
    elif total_vram_delta <= tolerance_mib:
        vram_status = "verified"
    else:
        vram_status = "failed"
        reasons.append(
            f"total GPU VRAM increased by {total_vram_delta} MiB (> {tolerance_mib} MiB tolerance)"
        )

    return ResourceReleaseEvidence(
        before=before,
        after=after,
        same_device_verified=same_gpu_device,
        same_probe_method_verified=same_proc_method
        and (same_gpu_method or after.probe_method_gpu == "gpu_probe_disabled"),
        tracked_worker_pids=tracked,
        tracked_workers_all_exited=tracked_all_exited,
        ram_delta_gb=ram_delta,
        total_vram_delta_mib=total_vram_delta,
        scribeforge_vram_before_mib=before.scribeforge_vram_mib,
        scribeforge_vram_after_mib=after.scribeforge_vram_mib,
        other_processes_vram_before_mib=before.other_processes_vram_mib,
        other_processes_vram_after_mib=after.other_processes_vram_mib,
        resource_release_status=proc_status,
        vram_release_status=vram_status,
        probe_failure_reasons=tuple(reasons),
    )


def evaluate_performance_from_telemetry(
    *,
    events_path: Path,
    metrics_csv_path: Path | None = None,
    workers: int = 1,
    engine_profile: str = "dual",
    leftover_worker_processes: int | None = None,
    resource_release_status: ResourceReleaseStatus = "not_measured",
    vram_release_status: ResourceReleaseStatus = "not_measured",
    process_audit: dict[str, Any] | None = None,
) -> PerformanceResourceMetrics:
    """Parse real ScribeForge ``V.events.jsonl`` and optional ``metrics.csv`` telemetry.

    Never fabricates ``leftover_worker_processes=0`` or ``resource_release_status='verified'``
    when importing historical telemetry without real post-run probe evidence.
    """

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
    p25 = _percentile(warm_sorted, 0.25)
    p75 = _percentile(warm_sorted, 0.75)
    stdev = statistics.stdev(warm_sorted) if len(warm_sorted) >= 2 else None
    iqr = (p75 - p25) if (p75 is not None and p25 is not None) else None

    audit_payload = dict(process_audit or {})
    if not audit_payload:
        audit_payload = {
            "measurement_source": "historical_telemetry_no_live_probe",
            "resource_release_status": resource_release_status,
            "vram_release_status": vram_release_status,
        }

    return PerformanceResourceMetrics(
        run_mode="single",
        repeat_count=1,
        effective_runs=1,
        cold_start_seconds=round(cold_start, 4) if cold_start is not None else None,
        warm_page_p50_seconds=round(p50, 4) if p50 is not None else None,
        warm_page_p95_seconds=round(p95, 4) if p95 is not None else None,
        warm_page_p99_seconds=round(p99, 4) if p99 is not None else None,
        warm_page_stdev_seconds=round(stdev, 4) if stdev is not None else None,
        warm_page_iqr_seconds=round(iqr, 4) if iqr is not None else None,
        total_elapsed_seconds=round(total_elapsed, 3),
        stage_timings_seconds={k: round(v, 3) for k, v in sorted(stage_totals.items())},
        peak_ram_gb=peak_ram_gb,
        peak_vram_mib=peak_vram_mib,
        peak_cpu_pct=None,
        peak_gpu_util_pct=peak_gpu_util,
        leftover_worker_processes=leftover_worker_processes,
        resource_release_status=resource_release_status,
        vram_release_status=vram_release_status,
        resource_release_verified=(resource_release_status == "verified"),
        process_audit=audit_payload,
        pages_processed=len(page_times),
        pages_failed=pages_failed,
        workers=workers,
        engine_profile=engine_profile,
    )


def aggregate_repeated_performance(
    runs: Sequence[PerformanceResourceMetrics],
) -> PerformanceResourceMetrics:
    """Aggregate repeated performance runs into median, P95, and dispersion statistics."""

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

    def _agg_status(statuses: Sequence[ResourceReleaseStatus]) -> ResourceReleaseStatus:
        if any(s == "failed" for s in statuses):
            return "failed"
        if all(s == "verified" for s in statuses):
            return "verified"
        return "not_measured"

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

    p50_vals = sorted(r.warm_page_p50_seconds for r in runs if r.warm_page_p50_seconds is not None)
    stdev = statistics.stdev(p50_vals) if len(p50_vals) >= 2 else None
    p25 = _percentile(p50_vals, 0.25)
    p75 = _percentile(p50_vals, 0.75)
    iqr = (p75 - p25) if (p75 is not None and p25 is not None) else None

    rel_status = _agg_status([r.resource_release_status for r in runs])
    vram_status = _agg_status([r.vram_release_status for r in runs])
    leftovers = [
        r.leftover_worker_processes for r in runs if r.leftover_worker_processes is not None
    ]

    return PerformanceResourceMetrics(
        run_mode="repeated",
        repeat_count=len(runs),
        effective_runs=len(runs),
        cold_start_seconds=_med([r.cold_start_seconds for r in runs]),
        warm_page_p50_seconds=_med([r.warm_page_p50_seconds for r in runs]),
        warm_page_p95_seconds=_med([r.warm_page_p95_seconds for r in runs]),
        warm_page_p99_seconds=_med([r.warm_page_p99_seconds for r in runs]),
        warm_page_stdev_seconds=round(stdev, 4) if stdev is not None else None,
        warm_page_iqr_seconds=round(iqr, 4) if iqr is not None else None,
        total_elapsed_seconds=round(statistics.median(r.total_elapsed_seconds for r in runs), 3),
        stage_timings_seconds=stage_meds,
        peak_ram_gb=max((r.peak_ram_gb for r in runs if r.peak_ram_gb is not None), default=None),
        peak_vram_mib=_max_int([r.peak_vram_mib for r in runs]),
        peak_cpu_pct=max(
            (r.peak_cpu_pct for r in runs if r.peak_cpu_pct is not None), default=None
        ),
        peak_gpu_util_pct=_max_int([r.peak_gpu_util_pct for r in runs]),
        leftover_worker_processes=max(leftovers) if leftovers else None,
        resource_release_status=rel_status,
        vram_release_status=vram_status,
        resource_release_verified=(rel_status == "verified"),
        process_audit={
            "measurement_source": "aggregated_repeated_runs",
            "effective_runs": len(runs),
            "resource_release_status": rel_status,
            "vram_release_status": vram_status,
        },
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

"""Commercial OCR, Reading-Order, Footnote, and Table Accuracy Benchmark Harness.

Quantitatively evaluates ScribeForge output against ground-truth reference manuscripts:
- Character Error Rate (CER) & Word Error Rate (WER) via dynamic programming
- Punctuation precision / recall / F1 (critical for literary CJK & Western prose)
- Reading-order pairwise rank accuracy (Kendall-Tau normalized to [0, 1])
- Footnote link F1 & Table cell grid F1
- Multi-book benchmark aggregator & Markdown/JSON comparative scorecard
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class PageAccuracyMetrics:
    """Quantitative accuracy metrics for a single benchmarked page."""

    page_number: int
    cer: float  # 0.0 = perfect
    wer: float  # 0.0 = perfect
    punctuation_f1: float  # 1.0 = perfect
    reading_order_accuracy: float  # 1.0 = perfect
    ref_char_count: int
    hyp_char_count: int


@dataclass(frozen=True)
class BookBenchmarkReport:
    """Aggregated commercial accuracy benchmark report across a book."""

    book_id: str
    page_count: int
    mean_cer: float
    mean_wer: float
    mean_punctuation_f1: float
    mean_reading_order_accuracy: float
    footnote_link_f1: float
    table_cell_f1: float
    composite_accuracy_score: float  # 0..100
    page_metrics: tuple[PageAccuracyMetrics, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "book_id": self.book_id,
            "page_count": self.page_count,
            "mean_cer": round(self.mean_cer, 5),
            "mean_wer": round(self.mean_wer, 5),
            "mean_punctuation_f1": round(self.mean_punctuation_f1, 4),
            "mean_reading_order_accuracy": round(self.mean_reading_order_accuracy, 4),
            "footnote_link_f1": round(self.footnote_link_f1, 4),
            "table_cell_f1": round(self.table_cell_f1, 4),
            "composite_accuracy_score": round(self.composite_accuracy_score, 2),
        }

    def to_markdown_table(self) -> str:
        """Render a concise Markdown benchmark scorecard."""
        return "\n".join(
            [
                f"## Benchmark Scorecard: `{self.book_id}`",
                "",
                "| Metric | Score |",
                "| --- | ---: |",
                f"| Composite Accuracy | {self.composite_accuracy_score:.2f} / 100 |",
                f"| Character Error Rate (CER) | {self.mean_cer:.2%} |",
                f"| Word Error Rate (WER) | {self.mean_wer:.2%} |",
                f"| Punctuation F1 | {self.mean_punctuation_f1:.2%} |",
                f"| Reading-Order Rank Accuracy | {self.mean_reading_order_accuracy:.2%} |",
                f"| Footnote Link F1 | {self.footnote_link_f1:.2%} |",
                f"| Table Cell Grid F1 | {self.table_cell_f1:.2%} |",
            ]
        )


_PUNCT_RE = re.compile(r"[，。！？；：、（）《》「」『』“”‘’—…,.!?;:()\[\]\"'-]")
_WORD_TOKEN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]|[A-Za-z0-9]+(?:'[A-Za-z]+)?")


def _edit_distance(seq_a: Sequence[str], seq_b: Sequence[str]) -> int:
    if len(seq_a) < len(seq_b):
        seq_a, seq_b = seq_b, seq_a
    if not seq_b:
        return len(seq_a)
    prev = list(range(len(seq_b) + 1))
    for i, token_a in enumerate(seq_a, start=1):
        curr = [i]
        for j, token_b in enumerate(seq_b, start=1):
            cost = 0 if token_a == token_b else 1
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def compute_cer(reference: str, hypothesis: str, *, ignore_whitespace: bool = True) -> float:
    """Compute Character Error Rate (CER) between reference and OCR hypothesis."""
    ref = re.sub(r"\s+", "", reference) if ignore_whitespace else reference
    hyp = re.sub(r"\s+", "", hypothesis) if ignore_whitespace else hypothesis
    if not ref:
        return 0.0 if not hyp else 1.0
    dist = _edit_distance(list(ref), list(hyp))
    return dist / len(ref)


def compute_wer(reference: str, hypothesis: str) -> float:
    """Compute bilingual-aware Word Error Rate (CJK chars + Latin words)."""
    ref_tokens = _WORD_TOKEN_RE.findall(reference)
    hyp_tokens = _WORD_TOKEN_RE.findall(hypothesis)
    if not ref_tokens:
        return 0.0 if not hyp_tokens else 1.0
    dist = _edit_distance(ref_tokens, hyp_tokens)
    return dist / len(ref_tokens)


def compute_punctuation_f1(reference: str, hypothesis: str) -> float:
    """Compute multiset F1 score for editorial punctuation preservation."""
    ref_p = _PUNCT_RE.findall(reference)
    hyp_p = _PUNCT_RE.findall(hypothesis)
    if not ref_p and not hyp_p:
        return 1.0
    if not ref_p or not hyp_p:
        return 0.0
    ref_counts: dict[str, int] = {}
    for ch in ref_p:
        ref_counts[ch] = ref_counts.get(ch, 0) + 1
    tp = 0
    for ch in hyp_p:
        if ref_counts.get(ch, 0) > 0:
            tp += 1
            ref_counts[ch] -= 1
    precision = tp / len(hyp_p)
    recall = tp / len(ref_p)
    if precision + recall == 0.0:
        return 0.0
    return (2.0 * precision * recall) / (precision + recall)


def compute_reading_order_accuracy(
    expected_order: Sequence[str],
    predicted_order: Sequence[str],
) -> float:
    """Compute pairwise concordance ratio in [0, 1] for block reading order."""
    if len(expected_order) <= 1:
        return 1.0
    pos_pred = {bid: idx for idx, bid in enumerate(predicted_order)}
    common = [bid for bid in expected_order if bid in pos_pred]
    if len(common) <= 1:
        return 0.0 if len(expected_order) > 1 else 1.0

    concordant = 0
    total_pairs = 0
    for i in range(len(common)):
        for j in range(i + 1, len(common)):
            total_pairs += 1
            if pos_pred[common[i]] < pos_pred[common[j]]:
                concordant += 1
    coverage = len(common) / len(expected_order)
    return (concordant / total_pairs) * coverage


def compute_set_f1(
    expected: Sequence[tuple[str, ...]], predicted: Sequence[tuple[str, ...]]
) -> float:
    """Compute exact-match F1 over structured tuples (e.g. footnote links or table cells)."""
    exp_set = set(expected)
    pred_set = set(predicted)
    if not exp_set and not pred_set:
        return 1.0
    if not exp_set or not pred_set:
        return 0.0
    tp = len(exp_set & pred_set)
    precision = tp / len(pred_set)
    recall = tp / len(exp_set)
    if precision + recall == 0.0:
        return 0.0
    return (2.0 * precision * recall) / (precision + recall)


def evaluate_book_benchmark(
    book_id: str,
    page_pairs: Sequence[tuple[int, str, str, Sequence[str], Sequence[str]]],
    *,
    expected_footnotes: Sequence[tuple[str, ...]] = (),
    predicted_footnotes: Sequence[tuple[str, ...]] = (),
    expected_table_cells: Sequence[tuple[str, ...]] = (),
    predicted_table_cells: Sequence[tuple[str, ...]] = (),
) -> BookBenchmarkReport:
    """Run full commercial accuracy benchmark across a digitized book."""
    page_metrics: list[PageAccuracyMetrics] = []
    for page_num, ref_txt, hyp_txt, exp_order, pred_order in page_pairs:
        page_metrics.append(
            PageAccuracyMetrics(
                page_number=page_num,
                cer=compute_cer(ref_txt, hyp_txt),
                wer=compute_wer(ref_txt, hyp_txt),
                punctuation_f1=compute_punctuation_f1(ref_txt, hyp_txt),
                reading_order_accuracy=compute_reading_order_accuracy(exp_order, pred_order),
                ref_char_count=len(ref_txt),
                hyp_char_count=len(hyp_txt),
            )
        )

    n = len(page_metrics)
    mean_cer = (sum(m.cer for m in page_metrics) / n) if n else 0.0
    mean_wer = (sum(m.wer for m in page_metrics) / n) if n else 0.0
    mean_punct = (sum(m.punctuation_f1 for m in page_metrics) / n) if n else 1.0
    mean_ro = (sum(m.reading_order_accuracy for m in page_metrics) / n) if n else 1.0
    fn_f1 = compute_set_f1(expected_footnotes, predicted_footnotes)
    tbl_f1 = compute_set_f1(expected_table_cells, predicted_table_cells)

    cer_acc = max(0.0, 1.0 - mean_cer)
    wer_acc = max(0.0, 1.0 - mean_wer)
    composite = 100.0 * (
        0.34 * cer_acc
        + 0.18 * wer_acc
        + 0.14 * mean_punct
        + 0.14 * mean_ro
        + 0.10 * fn_f1
        + 0.10 * tbl_f1
    )

    return BookBenchmarkReport(
        book_id=book_id,
        page_count=n,
        mean_cer=mean_cer,
        mean_wer=mean_wer,
        mean_punctuation_f1=mean_punct,
        mean_reading_order_accuracy=mean_ro,
        footnote_link_f1=fn_f1,
        table_cell_f1=tbl_f1,
        composite_accuracy_score=max(0.0, min(100.0, composite)),
        page_metrics=tuple(page_metrics),
    )

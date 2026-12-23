"""Quarantine-only OCR and scan noise filter with strict body-prose protection.

Detects and quarantines non-book artifacts that degrade ebook quality while
preserving an immutable audit trail and protecting real prose, poetry, and
bibliographic references from false removal:
- Digital library watermarks & provenance stamps (超星, 读秀, 书格, Google Books,
  Internet Archive, HathiTrust, JSTOR, Gallica, 内部资料, 仅供学习, etc.)
- Library call numbers & accession barcodes (CLC 中图分类号, LCC, stray stamps)
- Scanner-border gibberish bursts (binding shadow punctuation/symbol noise)
- Duplicate overlapping OCR lines (bbox IoU + character similarity deduplication)
- Cross-page repeated marginalia / spine-edge vertical watermarks
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum

BBox = tuple[float, float, float, float]


class NoiseCategory(str, Enum):
    """Taxonomy of non-body scan and OCR artifacts."""

    DIGITAL_WATERMARK = "digital_watermark"
    LIBRARY_STAMP_TEXT = "library_stamp_text"
    SCANNER_EDGE_GIBBERISH = "scanner_edge_gibberish"
    DUPLICATE_OVERLAP_LINE = "duplicate_overlap_line"
    REPEATED_MARGINALIA = "repeated_marginalia"
    OCR_ARTIFACT_BURST = "ocr_artifact_burst"
    URL_OR_CREDIT_FOOTER = "url_or_credit_footer"
    BARCODE_OR_CALL_NUMBER = "barcode_or_call_number"


class NoiseAction(str, Enum):
    """Disposition taken for a detected noise candidate."""

    QUARANTINE = "quarantine"
    KEEP_WITH_FLAG = "keep_with_flag"
    MERGE_DUPLICATE = "merge_duplicate"


@dataclass(frozen=True)
class OCRLineRecord:
    """Single OCR line input with page geometry and confidence."""

    page_number: int
    line_index: int
    text: str
    bbox: BBox
    confidence: float = 0.95
    page_width: float = 1000.0
    page_height: float = 1400.0

    @property
    def x0(self) -> float:
        return float(self.bbox[0])

    @property
    def y0(self) -> float:
        return float(self.bbox[1])

    @property
    def x1(self) -> float:
        return float(self.bbox[2])

    @property
    def y1(self) -> float:
        return float(self.bbox[3])

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass(frozen=True)
class NoiseCandidate:
    """Audit record for every line quarantined, flagged, or deduplicated."""

    page_number: int
    line_index: int
    text: str
    bbox: BBox
    category: NoiseCategory
    action: NoiseAction
    confidence: float
    reason: str
    matched_pattern: str = ""
    duplicate_of_line_index: int | None = None
    protected_by_guard: bool = False


@dataclass(frozen=True)
class NoiseFilterConfig:
    """Configurable thresholds for quarantine-only OCR noise filtering."""

    edge_margin_ratio: float = 0.11
    top_bottom_margin_ratio: float = 0.10
    gibberish_symbol_ratio: float = 0.62
    gibberish_min_chars: int = 3
    gibberish_max_chars: int = 42
    duplicate_iou_threshold: float = 0.55
    duplicate_text_similarity_threshold: float = 0.78
    repeated_marginalia_min_pages: int = 3
    repeated_marginalia_coord_bucket: float = 0.06
    body_prose_min_chars_guard: int = 46
    custom_watermark_patterns: tuple[str, ...] = ()
    enable_duplicate_dedup: bool = True
    enable_repeated_marginalia: bool = True


@dataclass(frozen=True)
class NoiseFilterResult:
    """Complete output of noise filtering: kept lines + immutable quarantine audit."""

    kept_lines: tuple[OCRLineRecord, ...]
    quarantined: tuple[NoiseCandidate, ...]
    flagged_kept: tuple[NoiseCandidate, ...]
    category_counts: dict[str, int] = field(default_factory=dict)

    @property
    def total_input_lines(self) -> int:
        return len(self.kept_lines) + len(self.quarantined)

    def to_audit_dict(self) -> dict[str, object]:
        return {
            "total_input_lines": self.total_input_lines,
            "kept_count": len(self.kept_lines),
            "quarantined_count": len(self.quarantined),
            "flagged_kept_count": len(self.flagged_kept),
            "category_counts": dict(self.category_counts),
        }


# ---------------------------------------------------------------------------
# Curated high-precision watermark / library / provenance patterns
# ---------------------------------------------------------------------------

_WATERMARK_PATTERNS: tuple[tuple[str, re.Pattern[str], NoiseCategory], ...] = (
    (
        "cjk_digital_library_watermark",
        re.compile(
            r"(?:超星数字图书馆|超星读书|读秀学术搜索|书格数字古籍|爱如生|国学大师|"
            r"国家图书馆藏|中国国家图书馆|上海图书馆藏|仅供学习交流|仅供个人学习|"
            r"禁止商用|严禁翻印|内部资料[·・\s]*注意保存|版权所有[·・\s]*翻印必究|"
            r"试读版|样章试读|免费试读|扫描版仅供试读)",
            re.IGNORECASE,
        ),
        NoiseCategory.DIGITAL_WATERMARK,
    ),
    (
        "western_digital_archive_watermark",
        re.compile(
            r"(?:digitized\s+by\s+(?:google|the\s+internet\s+archive|microsoft)|"
            r"scanned\s+by\s+(?:google|camscanner|adobe\s+scan|abbyy)|"
            r"generated\s+at\s+\S+\s+on\s+\d{4}|"
            r"public\s+domain,\s+google-digitized|"
            r"original\s+from\s+(?:harvard|stanford|oxford|university\s+of)|"
            r"downloaded\s+from\s+(?:https?://|www\.|jstor|proquest|archive\.org|gallica)|"
            r"this\s+content\s+downloaded\s+from|"
            r"hathitrust\s+digital\s+library|"
            r"copyrighted\s+material)",
            re.IGNORECASE,
        ),
        NoiseCategory.DIGITAL_WATERMARK,
    ),
    (
        "library_stamp_marker",
        re.compile(
            r"^(?:(?:藏书章|赠书章|图书馆藏|资料室藏|文献中心藏|注销章|复本)|"
            r"(?:property\s+of\s+.{2,40}library|withdrawn\s+from\s+.{2,40}library|"
            r"ex\s+libris\s+.{2,30}|discarded\s+library\s+copy))$",
            re.IGNORECASE,
        ),
        NoiseCategory.LIBRARY_STAMP_TEXT,
    ),
    (
        "standalone_url_or_credit",
        re.compile(
            r"^(?:https?://\S+|www\.[a-z0-9.-]+\.[a-z]{2,}(?:/\S*)?|"
            r"(?:来源|出处|下载|网址)\s*[:：]\s*(?:https?://|www\.)\S+)$",
            re.IGNORECASE,
        ),
        NoiseCategory.URL_OR_CREDIT_FOOTER,
    ),
    (
        "library_call_number_or_barcode",
        re.compile(
            r"^(?:[A-Z]{1,2}\d{1,4}(?:\.\d{1,3})?(?:/[A-Z0-9.-]{1,10})?|"
            r"(?:索书号|分类号|登录号|条码号|馆藏号)\s*[:：]\s*[A-Za-z0-9./-]+|"
            r"\*[A-Z0-9]{6,18}\*)$",
        ),
        NoiseCategory.BARCODE_OR_CALL_NUMBER,
    ),
)

_CHAPTER_HEADING_GUARD_RE = re.compile(
    r"^\s*(?:第[零一二三四五六七八九十百千万\d]+[章节回卷篇部节]|"
    r"(?:chapter|part|section|book|act|scene)\s+[\dIVXivx]+|"
    r"(?:序言|前言|导言|后记|附录|目录|preface|introduction|epilogue|appendix))",
    re.IGNORECASE,
)
_REAL_SENTENCE_PUNCT_RE = re.compile(r"[。！？；.!?;]")
_WORD_CHAR_RE = re.compile(r"[A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff]")
_BIBLIO_CONTEXT_RE = re.compile(
    r"(?:see\s+also|available\s+at|retrieved\s+from|cited\s+in|参见|见于|载于|引自)",
    re.IGNORECASE,
)


def _bbox_iou(a: BBox, b: BBox) -> float:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    iw = max(0.0, ix1 - ix0)
    ih = max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(0.0, (b[2] - b[0]) * (b[3] - b[1]))
    union = area_a + area_b - inter
    if union <= 1e-6:
        return 0.0
    return inter / union


def _normalized_text_similarity(a: str, b: str) -> float:
    """Fast character-bigram Dice similarity resilient to minor OCR punctuation jitter."""
    sa = re.sub(r"\s+", "", a).lower()
    sb = re.sub(r"\s+", "", b).lower()
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    if sa == sb:
        return 1.0
    if len(sa) < 2 or len(sb) < 2:
        return 1.0 if sa == sb else 0.0
    bigrams_a = [sa[i : i + 2] for i in range(len(sa) - 1)]
    bigrams_b = [sb[i : i + 2] for i in range(len(sb) - 1)]
    counts_b: dict[str, int] = {}
    for bg in bigrams_b:
        counts_b[bg] = counts_b.get(bg, 0) + 1
    matches = 0
    for bg in bigrams_a:
        if counts_b.get(bg, 0) > 0:
            matches += 1
            counts_b[bg] -= 1
    return (2.0 * matches) / (len(bigrams_a) + len(bigrams_b))


def _is_near_page_edge(line: OCRLineRecord, cfg: NoiseFilterConfig) -> bool:
    pw = max(line.page_width, 1.0)
    ph = max(line.page_height, 1.0)
    near_left = line.x1 <= pw * cfg.edge_margin_ratio
    near_right = line.x0 >= pw * (1.0 - cfg.edge_margin_ratio)
    near_top = line.y1 <= ph * cfg.top_bottom_margin_ratio
    near_bottom = line.y0 >= ph * (1.0 - cfg.top_bottom_margin_ratio)
    return near_left or near_right or near_top or near_bottom


def _is_protected_body_prose(line: OCRLineRecord, cfg: NoiseFilterConfig) -> bool:
    """Return True if a line clearly belongs to authentic literary or academic body text."""
    stripped = line.text.strip()
    if not stripped:
        return False
    if _CHAPTER_HEADING_GUARD_RE.match(stripped):
        return True
    if _BIBLIO_CONTEXT_RE.search(stripped) and len(stripped) >= 20:
        return True
    no_urls = re.sub(r"https?://\S+|www\.\S+", "", stripped).strip()
    if len(no_urls) >= cfg.body_prose_min_chars_guard:
        word_chars = len(_WORD_CHAR_RE.findall(no_urls))
        if (word_chars / max(len(no_urls), 1)) >= 0.60 and _REAL_SENTENCE_PUNCT_RE.search(no_urls):
            return True
    return False


def _detect_scanner_edge_gibberish(
    line: OCRLineRecord,
    cfg: NoiseFilterConfig,
) -> tuple[bool, float, str]:
    """Detect binding-shadow punctuation bursts and corrupted edge artifacts."""
    stripped = line.text.strip()
    if not stripped:
        return False, 0.0, ""
    compact = re.sub(r"\s+", "", stripped)
    if len(compact) < cfg.gibberish_min_chars or len(compact) > cfg.gibberish_max_chars:
        return False, 0.0, ""

    word_chars = len(_WORD_CHAR_RE.findall(compact))
    non_word_ratio = 1.0 - (word_chars / len(compact))
    near_edge = _is_near_page_edge(line, cfg)

    # Pure or near-pure scanner punctuation burst (e.g. "| | ; ' : . ~ _")
    if non_word_ratio >= cfg.gibberish_symbol_ratio and (near_edge or line.confidence < 0.65):
        score = min(0.98, 0.70 + 0.25 * non_word_ratio)
        return True, score, f"symbol_ratio={non_word_ratio:.2f},near_edge={near_edge}"

    # Repeated identical garbage character burst (e.g. "|||||||", "~~~~~", ",,,,,,")
    if len(compact) >= 5 and len(set(compact)) <= 2 and word_chars == 0:
        return True, 0.95, "repeated_nonword_burst"

    return False, 0.0, ""


def _match_watermark_or_stamp(
    line: OCRLineRecord,
    custom_compiled: Sequence[tuple[str, re.Pattern[str]]],
) -> tuple[NoiseCategory, str, float] | None:
    stripped = line.text.strip()
    if not stripped:
        return None
    for name, pattern, category in _WATERMARK_PATTERNS:
        if pattern.search(stripped):
            return category, name, 0.96
    for name, pattern in custom_compiled:
        if pattern.search(stripped):
            return NoiseCategory.DIGITAL_WATERMARK, name, 0.94
    return None


def _detect_repeated_marginalia_keys(
    lines: Sequence[OCRLineRecord],
    cfg: NoiseFilterConfig,
) -> set[tuple[str, int, int]]:
    """Identify short edge text repeating at consistent normalized coordinates across pages."""
    if not cfg.enable_repeated_marginalia:
        return set()
    bucket_size = max(0.01, cfg.repeated_marginalia_coord_bucket)
    pages_by_key: dict[tuple[str, int, int], set[int]] = {}
    for line in lines:
        stripped = line.text.strip()
        if not stripped or len(stripped) > 36:
            continue
        if not _is_near_page_edge(line, cfg):
            continue
        if _CHAPTER_HEADING_GUARD_RE.match(stripped):
            continue
        norm_text = re.sub(r"\s+", " ", stripped).lower()
        bx = round((line.x0 / max(line.page_width, 1.0)) / bucket_size)
        by = round((line.y0 / max(line.page_height, 1.0)) / bucket_size)
        key = (norm_text, bx, by)
        pages_by_key.setdefault(key, set()).add(line.page_number)

    return {
        key
        for key, page_set in pages_by_key.items()
        if len(page_set) >= cfg.repeated_marginalia_min_pages
    }


def _deduplicate_page_lines(
    page_lines: Sequence[OCRLineRecord],
    cfg: NoiseFilterConfig,
) -> tuple[list[OCRLineRecord], list[NoiseCandidate]]:
    """Deduplicate overlapping OCR lines on the same page, keeping the cleaner line."""
    if not cfg.enable_duplicate_dedup or len(page_lines) < 2:
        return list(page_lines), []

    dropped: set[int] = set()
    candidates: list[NoiseCandidate] = []
    indexed = list(enumerate(page_lines))

    for i, line_a in indexed:
        if i in dropped:
            continue
        for j, line_b in indexed[i + 1 :]:
            if j in dropped:
                continue
            iou = _bbox_iou(line_a.bbox, line_b.bbox)
            if iou < cfg.duplicate_iou_threshold:
                continue
            sim = _normalized_text_similarity(line_a.text, line_b.text)
            if sim < cfg.duplicate_text_similarity_threshold:
                continue
            # Keep higher confidence; break ties by longer non-whitespace text
            score_a = (line_a.confidence, len(line_a.text.strip()))
            score_b = (line_b.confidence, len(line_b.text.strip()))
            if score_a >= score_b:
                loser_idx, loser, winner = j, line_b, line_a
            else:
                loser_idx, loser, winner = i, line_a, line_b
            dropped.add(loser_idx)
            candidates.append(
                NoiseCandidate(
                    page_number=loser.page_number,
                    line_index=loser.line_index,
                    text=loser.text,
                    bbox=loser.bbox,
                    category=NoiseCategory.DUPLICATE_OVERLAP_LINE,
                    action=NoiseAction.MERGE_DUPLICATE,
                    confidence=round(min(0.99, 0.5 * (iou + sim)), 4),
                    reason=f"overlapping_duplicate_iou={iou:.2f},sim={sim:.2f}",
                    duplicate_of_line_index=winner.line_index,
                )
            )
            if loser_idx == i:
                break

    kept = [line for idx, line in indexed if idx not in dropped]
    return kept, candidates


def filter_ocr_noise(
    lines: Sequence[OCRLineRecord],
    config: NoiseFilterConfig | None = None,
) -> NoiseFilterResult:
    """Run quarantine-only noise detection and deduplication across OCR lines."""
    cfg = config or NoiseFilterConfig()
    if not lines:
        return NoiseFilterResult(kept_lines=(), quarantined=(), flagged_kept=(), category_counts={})

    custom_compiled = [
        (f"custom_pattern_{idx}", re.compile(pat, re.IGNORECASE))
        for idx, pat in enumerate(cfg.custom_watermark_patterns)
        if pat.strip()
    ]

    # Step 1: Per-page overlapping duplicate line deduplication
    by_page: dict[int, list[OCRLineRecord]] = {}
    for line in lines:
        by_page.setdefault(line.page_number, []).append(line)

    deduped_lines: list[OCRLineRecord] = []
    quarantined: list[NoiseCandidate] = []
    flagged_kept: list[NoiseCandidate] = []

    for page_num in sorted(by_page):
        page_kept, dup_candidates = _deduplicate_page_lines(by_page[page_num], cfg)
        deduped_lines.extend(page_kept)
        quarantined.extend(dup_candidates)

    # Step 2: Cross-page repeated marginalia detection
    repeated_keys = _detect_repeated_marginalia_keys(deduped_lines, cfg)
    bucket_size = max(0.01, cfg.repeated_marginalia_coord_bucket)

    # Step 3: Pattern, call-number, gibberish, and marginalia evaluation with body-prose guard
    final_kept: list[OCRLineRecord] = []
    for line in deduped_lines:
        protected = _is_protected_body_prose(line, cfg)

        wm_match = _match_watermark_or_stamp(line, custom_compiled)
        if wm_match is not None:
            category, pat_name, conf = wm_match
            if protected and category != NoiseCategory.DIGITAL_WATERMARK:
                flagged_kept.append(
                    NoiseCandidate(
                        page_number=line.page_number,
                        line_index=line.line_index,
                        text=line.text,
                        bbox=line.bbox,
                        category=category,
                        action=NoiseAction.KEEP_WITH_FLAG,
                        confidence=conf,
                        reason="matched_pattern_but_protected_by_prose_guard",
                        matched_pattern=pat_name,
                        protected_by_guard=True,
                    )
                )
                final_kept.append(line)
                continue
            # Even for watermarks, if it's a long real prose sentence merely quoting a library name,
            # protect it unless it's strictly a standalone credit/watermark line.
            if protected and len(line.text.strip()) >= cfg.body_prose_min_chars_guard:
                flagged_kept.append(
                    NoiseCandidate(
                        page_number=line.page_number,
                        line_index=line.line_index,
                        text=line.text,
                        bbox=line.bbox,
                        category=category,
                        action=NoiseAction.KEEP_WITH_FLAG,
                        confidence=conf * 0.6,
                        reason="watermark_phrase_inside_long_prose_sentence",
                        matched_pattern=pat_name,
                        protected_by_guard=True,
                    )
                )
                final_kept.append(line)
                continue
            quarantined.append(
                NoiseCandidate(
                    page_number=line.page_number,
                    line_index=line.line_index,
                    text=line.text,
                    bbox=line.bbox,
                    category=category,
                    action=NoiseAction.QUARANTINE,
                    confidence=conf,
                    reason=f"matched_{pat_name}",
                    matched_pattern=pat_name,
                )
            )
            continue

        is_gib, gib_conf, gib_reason = _detect_scanner_edge_gibberish(line, cfg)
        if is_gib and not protected:
            quarantined.append(
                NoiseCandidate(
                    page_number=line.page_number,
                    line_index=line.line_index,
                    text=line.text,
                    bbox=line.bbox,
                    category=NoiseCategory.SCANNER_EDGE_GIBBERISH,
                    action=NoiseAction.QUARANTINE,
                    confidence=round(gib_conf, 4),
                    reason=gib_reason,
                )
            )
            continue

        if repeated_keys and _is_near_page_edge(line, cfg) and not protected:
            norm_text = re.sub(r"\s+", " ", line.text.strip()).lower()
            bx = round((line.x0 / max(line.page_width, 1.0)) / bucket_size)
            by = round((line.y0 / max(line.page_height, 1.0)) / bucket_size)
            if (norm_text, bx, by) in repeated_keys:
                quarantined.append(
                    NoiseCandidate(
                        page_number=line.page_number,
                        line_index=line.line_index,
                        text=line.text,
                        bbox=line.bbox,
                        category=NoiseCategory.REPEATED_MARGINALIA,
                        action=NoiseAction.QUARANTINE,
                        confidence=0.90,
                        reason="repeated_edge_marginalia_across_pages",
                    )
                )
                continue

        final_kept.append(line)

    category_counts: dict[str, int] = {}
    for item in quarantined:
        key = item.category.value
        category_counts[key] = category_counts.get(key, 0) + 1

    return NoiseFilterResult(
        kept_lines=tuple(final_kept),
        quarantined=tuple(quarantined),
        flagged_kept=tuple(flagged_kept),
        category_counts=category_counts,
    )

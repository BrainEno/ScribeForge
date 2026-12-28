"""Sigil-style Dry-Run ReplaceAll, selective apply with atomic rollback, and
book-wide character/scanno frequency reporting (issue #320).

Pure domain logic with zero filesystem or database I/O:
- ``build_book_character_report()`` scans an entire ``VerifiedBook`` for
  character frequencies, rare/hapax characters, OCR confusable scannos
  (``1/l/I``, ``0/O``, ``rn/m``), mixed straight/curly quotes, stray ASCII
  punctuation in CJK prose, and integrates ``cjk_proofread_rules``.
- ``build_dry_run_replace_plan()`` previews plain-text or regex replacements
  across configurable line-role scopes with stable per-match IDs and context
  snippets, rejecting invalid regexes and zero-length match explosions.
- ``apply_replace_plan()`` verifies the source book digest (optimistic lock),
  applies only selected/non-excluded match IDs in reverse offset order, and
  returns an ``AppliedReplacementBatch`` containing a lossless ``RollbackRecord``.
- ``rollback_replace_batch()`` restores the exact pre-replacement text when
  applied to the matching post-replacement book digest.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from typing import Any

from scribeforge.domain.cjk_proofread_rules import (
    TypographyAuditReport,
    audit_book_typography,
    normalize_cjk_chapter_heading,
)
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.paragraphs import LineRole

_MAX_SAFE_MATCHES = 20_000
_CONFUSABLE_LATIN_DIGIT_RE = re.compile(
    r"\b(?=[A-Za-z0-9]*[A-Za-z])(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{2,}\b"
)
_STRAY_ASCII_PUNCT_IN_CJK_RE = re.compile(r"[\u4e00-\u9fff][,;.!?][\u4e00-\u9fff]")
_MIXED_STRAIGHT_QUOTE_IN_CJK_RE = re.compile(r'[\u4e00-\u9fff]["\']|["\'][\u4e00-\u9fff]')
_RN_CONFUSABLE_RE = re.compile(r"\b[A-Za-z]*rn[A-Za-z]*\b")
_CONTROL_OR_PRIVATE_CATS = frozenset({"Cc", "Cf", "Co", "Cs"})


def compute_book_text_digest(book: VerifiedBook) -> str:
    """Compute a deterministic SHA-256 digest over all pages' text and roles."""
    hasher = hashlib.sha256()
    hasher.update(book.title.encode("utf-8"))
    hasher.update(b"\x00")
    for page in book.pages:
        hasher.update(str(page.page_index).encode("ascii"))
        hasher.update(b"\x1f")
        roles = page.line_roles if page.line_roles else tuple(LineRole.BODY for _ in page.lines)
        for line, role in zip(page.lines, roles, strict=True):
            hasher.update(role.value.encode("ascii"))
            hasher.update(b"\x1e")
            hasher.update(line.encode("utf-8"))
            hasher.update(b"\x1d")
    return hasher.hexdigest()


@dataclass(frozen=True, slots=True)
class CharacterFrequencyEntry:
    """One character entry in a book-wide frequency distribution."""

    char: str
    codepoint: str
    unicode_name: str
    script_group: str  # "cjk", "latin", "digit", "punctuation", "symbol", "other"
    count: int
    sample_pages: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "char": self.char,
            "codepoint": self.codepoint,
            "unicode_name": self.unicode_name,
            "script_group": self.script_group,
            "count": self.count,
            "sample_pages": list(self.sample_pages),
        }


@dataclass(frozen=True, slots=True)
class ScannoSuspicion:
    """One book-wide OCR scanno or suspicious character anomaly."""

    kind: str  # "confusable_alnum", "stray_ascii_punct", "straight_quote_in_cjk", "control_char", "rare_rn_token"
    page_index: int
    line_index: int
    role: str
    token: str
    context: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "page_index": self.page_index,
            "line_index": self.line_index,
            "role": self.role,
            "token": self.token,
            "context": self.context,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class BookCharacterReport:
    """Sigil-style book-wide character frequency, rare-char, and scanno report."""

    book_title: str
    book_digest: str
    total_pages: int
    total_lines: int
    total_chars: int
    unique_chars: int
    script_counts: dict[str, int]
    top_characters: tuple[CharacterFrequencyEntry, ...]
    rare_characters: tuple[CharacterFrequencyEntry, ...]
    scanno_suspicions: tuple[ScannoSuspicion, ...]
    typography_audit: TypographyAuditReport

    def to_dict(self) -> dict[str, Any]:
        return {
            "book_title": self.book_title,
            "book_digest": self.book_digest,
            "total_pages": self.total_pages,
            "total_lines": self.total_lines,
            "total_chars": self.total_chars,
            "unique_chars": self.unique_chars,
            "script_counts": dict(self.script_counts),
            "top_characters": [c.to_dict() for c in self.top_characters],
            "rare_characters": [c.to_dict() for c in self.rare_characters],
            "scanno_suspicions": [s.to_dict() for s in self.scanno_suspicions],
            "typography_audit": self.typography_audit.to_dict(),
        }

    def render_markdown(self, *, max_rows: int = 20) -> str:
        lines = [
            f"# Book Character & Scanno Report: {self.book_title}",
            "",
            f"- Digest: `{self.book_digest[:16]}`",
            (
                f"- Pages: {self.total_pages} | Lines: {self.total_lines} | "
                f"Characters: {self.total_chars} ({self.unique_chars} unique)"
            ),
            (
                f"- Scanno suspicions: {len(self.scanno_suspicions)} | "
                f"CJK typography findings: {self.typography_audit.summary.total_findings}"
            ),
            "",
            "## Script Distribution",
            "",
            "| Script | Count |",
            "| --- | ---: |",
        ]
        for group, count in sorted(self.script_counts.items()):
            lines.append(f"| `{group}` | {count} |")
        lines.append("")
        if self.rare_characters:
            lines.append("## Rare / Single-Occurrence Characters")
            lines.append("")
            lines.append("| Char | Codepoint | Script | Count | Sample Pages |")
            lines.append("| --- | --- | --- | ---: | --- |")
            for entry in self.rare_characters[:max_rows]:
                pages_str = ", ".join(str(p + 1) for p in entry.sample_pages)
                safe_ch = entry.char.replace("|", "\\|")
                lines.append(
                    f"| `{safe_ch}` | `{entry.codepoint}` | `{entry.script_group}` "
                    f"| {entry.count} | {pages_str} |"
                )
            lines.append("")
        if self.scanno_suspicions:
            lines.append("## Scanno Suspicions")
            lines.append("")
            lines.append("| Page | Kind | Token | Reason |")
            lines.append("| ---: | --- | --- | --- |")
            for item in self.scanno_suspicions[:max_rows]:
                tok = item.token.replace("|", "\\|")
                reason = item.reason.replace("|", "\\|")
                lines.append(f"| {item.page_index + 1} | `{item.kind}` | `{tok}` | {reason} |")
            lines.append("")
        return "\n".join(lines)


def _classify_script(ch: str) -> str:
    code = ord(ch)
    if 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF or 0xF900 <= code <= 0xFAFF:
        return "cjk"
    if ch.isdigit():
        return "digit"
    if ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
        return "latin"
    cat = unicodedata.category(ch)
    if cat.startswith("P"):
        return "punctuation"
    if cat.startswith("S"):
        return "symbol"
    return "other"


def _snippet(text: str, start: int, end: int, radius: int = 18) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    return text[left:right]


def build_book_character_report(
    book: VerifiedBook,
    *,
    top_limit: int = 50,
    rare_max_count: int = 1,
    rare_limit: int = 100,
    max_scannos: int = 500,
) -> BookCharacterReport:
    """Build a complete Sigil-style character frequency & scanno report."""
    if top_limit < 1:
        raise ValueError(f"top_limit must be >= 1, got {top_limit}")
    if rare_max_count < 1:
        raise ValueError(f"rare_max_count must be >= 1, got {rare_max_count}")

    char_counts: Counter[str] = Counter()
    char_pages: dict[str, list[int]] = {}
    script_counts: Counter[str] = Counter()
    scannos: list[ScannoSuspicion] = []
    total_lines = 0
    total_chars = 0

    for page in book.pages:
        total_lines += len(page.lines)
        roles = page.line_roles if page.line_roles else tuple(LineRole.BODY for _ in page.lines)
        for line_index, (line, role_enum) in enumerate(zip(page.lines, roles, strict=True)):
            role = role_enum.value
            for pos, ch in enumerate(line):
                if ch.isspace():
                    continue
                total_chars += 1
                char_counts[ch] += 1
                script_counts[_classify_script(ch)] += 1
                sample_list = char_pages.setdefault(ch, [])
                if len(sample_list) < 5 and (not sample_list or sample_list[-1] != page.page_index):
                    sample_list.append(page.page_index)
                if (
                    len(scannos) < max_scannos
                    and unicodedata.category(ch) in _CONTROL_OR_PRIVATE_CATS
                ):
                    scannos.append(
                        ScannoSuspicion(
                            kind="control_char",
                            page_index=page.page_index,
                            line_index=line_index,
                            role=role,
                            token=f"U+{ord(ch):04X}",
                            context=_snippet(line, pos, pos + 1),
                            reason="Unexpected control or private-use Unicode character",
                        )
                    )

            if len(scannos) < max_scannos:
                for m in _CONFUSABLE_LATIN_DIGIT_RE.finditer(line):
                    tok = m.group(0)
                    # Skip common model/edition tags like "3D", "2B", "v2", "H2O", "B200"
                    if any(ch in tok for ch in "01lIO"):
                        scannos.append(
                            ScannoSuspicion(
                                kind="confusable_alnum",
                                page_index=page.page_index,
                                line_index=line_index,
                                role=role,
                                token=tok,
                                context=_snippet(line, m.start(), m.end()),
                                reason="Mixed Latin/digit token with confusable 0/O or 1/l/I glyph",
                            )
                        )
                        if len(scannos) >= max_scannos:
                            break

            if len(scannos) < max_scannos:
                for m in _STRAY_ASCII_PUNCT_IN_CJK_RE.finditer(line):
                    scannos.append(
                        ScannoSuspicion(
                            kind="stray_ascii_punct",
                            page_index=page.page_index,
                            line_index=line_index,
                            role=role,
                            token=m.group(0),
                            context=_snippet(line, m.start(), m.end()),
                            reason="Half-width ASCII punctuation embedded between CJK characters",
                        )
                    )
                    if len(scannos) >= max_scannos:
                        break

            if len(scannos) < max_scannos:
                for m in _MIXED_STRAIGHT_QUOTE_IN_CJK_RE.finditer(line):
                    scannos.append(
                        ScannoSuspicion(
                            kind="straight_quote_in_cjk",
                            page_index=page.page_index,
                            line_index=line_index,
                            role=role,
                            token=m.group(0),
                            context=_snippet(line, m.start(), m.end()),
                            reason="Straight ASCII quote adjacent to CJK character",
                        )
                    )
                    if len(scannos) >= max_scannos:
                        break

            if len(scannos) < max_scannos:
                for m in _RN_CONFUSABLE_RE.finditer(line):
                    tok = m.group(0)
                    if len(tok) >= 4:
                        scannos.append(
                            ScannoSuspicion(
                                kind="rare_rn_token",
                                page_index=page.page_index,
                                line_index=line_index,
                                role=role,
                                token=tok,
                                context=_snippet(line, m.start(), m.end()),
                                reason="Latin token containing 'rn' (common OCR scanno for 'm')",
                            )
                        )
                        if len(scannos) >= max_scannos:
                            break

    def _make_entry(ch: str, cnt: int) -> CharacterFrequencyEntry:
        return CharacterFrequencyEntry(
            char=ch,
            codepoint=f"U+{ord(ch):04X}",
            unicode_name=unicodedata.name(ch, "UNKNOWN"),
            script_group=_classify_script(ch),
            count=cnt,
            sample_pages=tuple(char_pages.get(ch, ())),
        )

    top_entries = tuple(_make_entry(ch, cnt) for ch, cnt in char_counts.most_common(top_limit))
    rare_items = sorted(
        ((ch, cnt) for ch, cnt in char_counts.items() if cnt <= rare_max_count),
        key=lambda pair: (pair[1], ord(pair[0])),
    )
    rare_entries = tuple(_make_entry(ch, cnt) for ch, cnt in rare_items[:rare_limit])
    typography_audit = audit_book_typography(book)

    return BookCharacterReport(
        book_title=book.title,
        book_digest=compute_book_text_digest(book),
        total_pages=len(book.pages),
        total_lines=total_lines,
        total_chars=total_chars,
        unique_chars=len(char_counts),
        script_counts=dict(script_counts),
        top_characters=top_entries,
        rare_characters=rare_entries,
        scanno_suspicions=tuple(scannos),
        typography_audit=typography_audit,
    )


@dataclass(frozen=True, slots=True)
class ReplaceMatchCandidate:
    """One previewed replacement occurrence with a stable ID and context."""

    match_id: str
    page_index: int
    line_index: int
    role: str
    start: int
    end: int
    matched_text: str
    replacement_text: str
    context_before: str
    context_after: str
    line_before: str
    line_after: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id,
            "page_index": self.page_index,
            "line_index": self.line_index,
            "role": self.role,
            "start": self.start,
            "end": self.end,
            "matched_text": self.matched_text,
            "replacement_text": self.replacement_text,
            "context_before": self.context_before,
            "context_after": self.context_after,
            "line_before": self.line_before,
            "line_after": self.line_after,
        }


@dataclass(frozen=True, slots=True)
class DryRunReplacePlan:
    """Non-destructive preview of a book-wide ReplaceAll operation."""

    plan_id: str
    book_title: str
    source_digest: str
    pattern: str
    replacement: str
    is_regex: bool
    case_sensitive: bool
    scopes: tuple[str, ...]
    matches: tuple[ReplaceMatchCandidate, ...]
    truncated: bool = False

    @property
    def match_count(self) -> int:
        return len(self.matches)

    @property
    def affected_page_count(self) -> int:
        return len({m.page_index for m in self.matches})

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "book_title": self.book_title,
            "source_digest": self.source_digest,
            "pattern": self.pattern,
            "replacement": self.replacement,
            "is_regex": self.is_regex,
            "case_sensitive": self.case_sensitive,
            "scopes": list(self.scopes),
            "match_count": self.match_count,
            "affected_page_count": self.affected_page_count,
            "truncated": self.truncated,
            "matches": [m.to_dict() for m in self.matches],
        }


@dataclass(frozen=True, slots=True)
class LineDelta:
    """Exact before/after snapshot of one modified line for lossless rollback."""

    page_index: int
    line_index: int
    before_text: str
    after_text: str
    applied_match_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "line_index": self.line_index,
            "before_text": self.before_text,
            "after_text": self.after_text,
            "applied_match_ids": list(self.applied_match_ids),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> LineDelta:
        return cls(
            page_index=int(raw["page_index"]),
            line_index=int(raw["line_index"]),
            before_text=str(raw["before_text"]),
            after_text=str(raw["after_text"]),
            applied_match_ids=tuple(str(x) for x in raw.get("applied_match_ids", ())),
        )


@dataclass(frozen=True, slots=True)
class RollbackRecord:
    """Serializable atomic rollback record for one applied replacement batch."""

    batch_id: str
    plan_id: str
    pattern: str
    replacement: str
    is_regex: bool
    before_digest: str
    after_digest: str
    applied_count: int
    deltas: tuple[LineDelta, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "plan_id": self.plan_id,
            "pattern": self.pattern,
            "replacement": self.replacement,
            "is_regex": self.is_regex,
            "before_digest": self.before_digest,
            "after_digest": self.after_digest,
            "applied_count": self.applied_count,
            "deltas": [d.to_dict() for d in self.deltas],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> RollbackRecord:
        return cls(
            batch_id=str(raw["batch_id"]),
            plan_id=str(raw["plan_id"]),
            pattern=str(raw["pattern"]),
            replacement=str(raw["replacement"]),
            is_regex=bool(raw["is_regex"]),
            before_digest=str(raw["before_digest"]),
            after_digest=str(raw["after_digest"]),
            applied_count=int(raw["applied_count"]),
            deltas=tuple(LineDelta.from_dict(d) for d in raw.get("deltas", ())),
        )


@dataclass(frozen=True, slots=True)
class AppliedReplacementBatch:
    """Result of selectively applying a ``DryRunReplacePlan`` to a ``VerifiedBook``."""

    updated_book: VerifiedBook
    rollback: RollbackRecord
    skipped_match_ids: tuple[str, ...]


def _compile_replace_pattern(
    pattern: str,
    *,
    is_regex: bool,
    case_sensitive: bool,
) -> re.Pattern[str]:
    if not pattern:
        raise ValueError("replace pattern must not be empty")
    flags = 0 if case_sensitive else re.IGNORECASE
    raw = pattern if is_regex else re.escape(pattern)
    try:
        return re.compile(raw, flags)
    except re.error as exc:
        raise ValueError(f"invalid regular expression {pattern!r}: {exc}") from exc


def build_dry_run_replace_plan(
    book: VerifiedBook,
    pattern: str,
    replacement: str,
    *,
    is_regex: bool = False,
    case_sensitive: bool = True,
    scopes: Iterable[LineRole | str] | None = None,
    max_matches: int = 5000,
    context_radius: int = 16,
) -> DryRunReplacePlan:
    """Build a non-destructive Dry-Run ReplaceAll plan with stable match IDs."""
    if max_matches < 1 or max_matches > _MAX_SAFE_MATCHES:
        raise ValueError(f"max_matches must be in 1..{_MAX_SAFE_MATCHES}, got {max_matches}")
    compiled = _compile_replace_pattern(pattern, is_regex=is_regex, case_sensitive=case_sensitive)

    allowed_roles: set[str] | None = None
    scope_labels: tuple[str, ...] = ("all",)
    if scopes is not None:
        normalized_scopes = sorted(
            {
                s.value if isinstance(s, LineRole) else str(s).strip().lower()
                for s in scopes
                if str(s).strip()
            }
        )
        if normalized_scopes and "all" not in normalized_scopes:
            allowed_roles = set(normalized_scopes)
            scope_labels = tuple(normalized_scopes)

    source_digest = compute_book_text_digest(book)
    matches: list[ReplaceMatchCandidate] = []
    truncated = False

    for page in book.pages:
        roles = page.line_roles if page.line_roles else tuple(LineRole.BODY for _ in page.lines)
        for line_index, (line, role_enum) in enumerate(zip(page.lines, roles, strict=True)):
            role = role_enum.value
            if allowed_roles is not None and role not in allowed_roles:
                continue
            occ_idx = 0
            for m in compiled.finditer(line):
                start, end = m.span()
                if start == end:
                    raise ValueError(
                        f"pattern {pattern!r} produced a zero-length match at "
                        f"page {page.page_index + 1}, line {line_index + 1}"
                    )
                try:
                    expanded = m.expand(replacement) if is_regex else replacement
                except re.error as exc:
                    raise ValueError(
                        f"invalid replacement template {replacement!r}: {exc}"
                    ) from exc
                matched = m.group(0)
                if matched == expanded:
                    continue
                if len(matches) >= max_matches:
                    truncated = True
                    break
                occ_idx += 1
                match_id = f"m_p{page.page_index}_l{line_index}_{occ_idx}_{start}_{end}"
                line_after = line[:start] + expanded + line[end:]
                matches.append(
                    ReplaceMatchCandidate(
                        match_id=match_id,
                        page_index=page.page_index,
                        line_index=line_index,
                        role=role,
                        start=start,
                        end=end,
                        matched_text=matched,
                        replacement_text=expanded,
                        context_before=line[max(0, start - context_radius) : start],
                        context_after=line[end : min(len(line), end + context_radius)],
                        line_before=line,
                        line_after=line_after,
                    )
                )
            if truncated:
                break
        if truncated:
            break

    plan_hash = hashlib.sha256(
        f"{source_digest}|{pattern}|{replacement}|{is_regex}|{case_sensitive}|{scope_labels}".encode()
    ).hexdigest()[:16]

    return DryRunReplacePlan(
        plan_id=f"plan_{plan_hash}",
        book_title=book.title,
        source_digest=source_digest,
        pattern=pattern,
        replacement=replacement,
        is_regex=is_regex,
        case_sensitive=case_sensitive,
        scopes=scope_labels,
        matches=tuple(matches),
        truncated=truncated,
    )


def apply_replace_plan(
    book: VerifiedBook,
    plan: DryRunReplacePlan,
    *,
    selected_match_ids: Collection[str] | None = None,
    excluded_match_ids: Collection[str] | None = None,
) -> AppliedReplacementBatch:
    """Selectively apply approved matches from ``plan`` with optimistic-lock verification."""
    current_digest = compute_book_text_digest(book)
    if current_digest != plan.source_digest:
        raise ValueError(
            f"book digest mismatch: plan expects {plan.source_digest[:12]}, "
            f"but current book is {current_digest[:12]}; re-run dry-run preview"
        )

    all_ids = {m.match_id for m in plan.matches}
    if selected_match_ids is not None:
        unknown = sorted(set(selected_match_ids) - all_ids)
        if unknown:
            raise ValueError(f"unknown selected match ID(s): {unknown[:5]}")
    excluded = set(excluded_match_ids or ())
    selected_set = set(selected_match_ids) if selected_match_ids is not None else all_ids
    active_ids = selected_set - excluded

    grouped: dict[tuple[int, int], list[ReplaceMatchCandidate]] = {}
    skipped: list[str] = []
    for candidate in plan.matches:
        if candidate.match_id in active_ids:
            grouped.setdefault((candidate.page_index, candidate.line_index), []).append(candidate)
        else:
            skipped.append(candidate.match_id)

    deltas: list[LineDelta] = []
    new_pages: list[VerifiedPage] = []
    applied_total = 0

    for page in book.pages:
        lines = list(page.lines)
        page_changed = False
        for line_index in range(len(lines)):
            key = (page.page_index, line_index)
            candidates = grouped.get(key)
            if not candidates:
                continue
            before = lines[line_index]
            updated = before
            # Apply right-to-left so earlier character offsets remain valid.
            ordered = sorted(candidates, key=lambda c: c.start, reverse=True)
            last_start = len(before) + 1
            for cand in ordered:
                if cand.end > last_start:
                    raise ValueError(
                        f"overlapping match spans on page {page.page_index + 1}, "
                        f"line {line_index + 1}"
                    )
                if updated[cand.start : cand.end] != cand.matched_text:
                    raise ValueError(f"match {cand.match_id} no longer matches underlying text")
                updated = updated[: cand.start] + cand.replacement_text + updated[cand.end :]
                last_start = cand.start
                applied_total += 1
            if updated != before:
                lines[line_index] = updated
                page_changed = True
                deltas.append(
                    LineDelta(
                        page_index=page.page_index,
                        line_index=line_index,
                        before_text=before,
                        after_text=updated,
                        applied_match_ids=tuple(c.match_id for c in reversed(ordered)),
                    )
                )
        if page_changed:
            new_pages.append(replace(page, lines=tuple(lines)))
        else:
            new_pages.append(page)

    updated_book = replace(book, pages=tuple(new_pages))
    after_digest = compute_book_text_digest(updated_book)
    batch_hash = hashlib.sha256(
        f"{plan.plan_id}|{current_digest}|{after_digest}|{applied_total}".encode()
    ).hexdigest()[:16]

    rollback = RollbackRecord(
        batch_id=f"batch_{batch_hash}",
        plan_id=plan.plan_id,
        pattern=plan.pattern,
        replacement=plan.replacement,
        is_regex=plan.is_regex,
        before_digest=current_digest,
        after_digest=after_digest,
        applied_count=applied_total,
        deltas=tuple(deltas),
    )
    return AppliedReplacementBatch(
        updated_book=updated_book,
        rollback=rollback,
        skipped_match_ids=tuple(skipped),
    )


def rollback_replace_batch(book: VerifiedBook, rollback: RollbackRecord) -> VerifiedBook:
    """Atomically revert a previously applied replacement batch."""
    current_digest = compute_book_text_digest(book)
    if current_digest != rollback.after_digest:
        raise ValueError(
            f"rollback rejected: book digest is {current_digest[:12]}, "
            f"expected post-batch digest {rollback.after_digest[:12]}"
        )

    delta_map: dict[tuple[int, int], LineDelta] = {
        (d.page_index, d.line_index): d for d in rollback.deltas
    }
    restored_pages: list[VerifiedPage] = []
    for page in book.pages:
        lines = list(page.lines)
        changed = False
        for line_index in range(len(lines)):
            delta = delta_map.get((page.page_index, line_index))
            if delta is None:
                continue
            if lines[line_index] != delta.after_text:
                raise ValueError(
                    f"rollback integrity error at page {page.page_index + 1}, line {line_index + 1}"
                )
            lines[line_index] = delta.before_text
            changed = True
        restored_pages.append(replace(page, lines=tuple(lines)) if changed else page)

    restored_book = replace(book, pages=tuple(restored_pages))
    restored_digest = compute_book_text_digest(restored_book)
    if restored_digest != rollback.before_digest:
        raise ValueError(
            f"rollback post-check failed: expected {rollback.before_digest[:12]}, "
            f"got {restored_digest[:12]}"
        )
    return restored_book


def build_heading_normalization_plan(book: VerifiedBook) -> DryRunReplacePlan:
    """Build a DryRunReplacePlan covering all CJK chapter heading spacing fixes (#330)."""
    source_digest = compute_book_text_digest(book)
    matches: list[ReplaceMatchCandidate] = []
    for page in book.pages:
        roles = page.line_roles if page.line_roles else tuple(LineRole.BODY for _ in page.lines)
        for line_index, (line, role_enum) in enumerate(zip(page.lines, roles, strict=True)):
            stripped = line.strip()
            if not stripped or (role_enum is not LineRole.HEADING and len(stripped) > 36):
                continue
            normalized = normalize_cjk_chapter_heading(stripped)
            if normalized is None:
                continue
            start = line.index(stripped)
            end = start + len(stripped)
            matches.append(
                ReplaceMatchCandidate(
                    match_id=f"hdr_p{page.page_index}_l{line_index}",
                    page_index=page.page_index,
                    line_index=line_index,
                    role=role_enum.value,
                    start=start,
                    end=end,
                    matched_text=stripped,
                    replacement_text=normalized,
                    context_before=line[:start],
                    context_after=line[end:],
                    line_before=line,
                    line_after=line[:start] + normalized + line[end:],
                )
            )
    plan_hash = hashlib.sha256(f"headings|{source_digest}|{len(matches)}".encode()).hexdigest()[:16]
    return DryRunReplacePlan(
        plan_id=f"plan_hdr_{plan_hash}",
        book_title=book.title,
        source_digest=source_digest,
        pattern="<cjk_chapter_heading_normalization>",
        replacement="<normalized_heading>",
        is_regex=False,
        case_sensitive=True,
        scopes=("heading",),
        matches=tuple(matches),
        truncated=False,
    )

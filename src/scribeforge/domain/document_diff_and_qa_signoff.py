"""Editorial revision diffing, proofing SLA metrics & commercial QA sign-off.

Gives publishers and solo digitization studios an auditable release gate:
1. Computes character-level edit distance / edit rate and unified diff hunks
   between raw OCR pages and proofed/reconstructed pages.
2. Ranks hotspot pages by edit density to surface systemic OCR or layout issues.
3. Evaluates commercial release gates (preflight score, EPUB structural errors,
   orphan footnotes, unreviewed quarantined noise, distribution readiness).
4. Issues a tamper-evident SHA-256 ``QaSignoffCertificate`` across 4 publishing
   roles (ScanOperator, CopyEditor, Typesetter, PublisherQA).
"""

from __future__ import annotations

import difflib
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum


class QaRole(str, Enum):
    """Commercial book-digitization sign-off roles."""

    SCAN_OPERATOR = "scan_operator"
    COPY_EDITOR = "copy_editor"
    TYPESETTER = "typesetter"
    PUBLISHER_QA = "publisher_qa"


class ReleaseGateStatus(str, Enum):
    """Final commercial release decision."""

    APPROVED = "approved"
    CONDITIONAL = "conditional"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class PageDiffMetrics:
    """Revision diff metrics for a single page."""

    page_number: int
    raw_chars: int
    proofed_chars: int
    inserted_chars: int
    deleted_chars: int
    replaced_chars: int
    edit_rate: float
    changed_lines: int
    unified_hunks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RevisionDiffReport:
    """Book-wide comparison between raw OCR and proofed manuscript."""

    pages: tuple[PageDiffMetrics, ...]
    total_raw_chars: int
    total_proofed_chars: int
    overall_edit_rate: float
    hotspot_pages: tuple[int, ...]
    manuscript_sha256: str

    def to_markdown(self) -> str:
        lines = [
            "# 编校修订差异报告",
            "",
            f"- 覆盖页数: {len(self.pages)}",
            f"- 原始 OCR 字符数: {self.total_raw_chars}",
            f"- 校对后字符数: {self.total_proofed_chars}",
            f"- 整书字符修订率: {self.overall_edit_rate * 100:.2f}%",
            f"- 高修订热点页: {', '.join(f'P.{p}' for p in self.hotspot_pages) or '无'}",
            f"- 定稿 SHA-256: `{self.manuscript_sha256[:16]}...`",
        ]
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class QaGateInput:
    """Quantitative quality signals evaluated before commercial release."""

    preflight_score: float
    epub_critical_errors: int
    unresolved_footnotes: int
    unreviewed_noise_items: int
    distribution_blockers: int
    overall_edit_rate: float


@dataclass(frozen=True, slots=True)
class RoleSignoff:
    """Individual role sign-off record."""

    role: QaRole
    reviewer_name: str
    signed_off: bool
    notes: str = ""


@dataclass(frozen=True, slots=True)
class QaSignoffCertificate:
    """Tamper-evident commercial publishing release certificate."""

    book_title: str
    manuscript_sha256: str
    gate_status: ReleaseGateStatus
    blocking_reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    role_signoffs: tuple[RoleSignoff, ...]
    certificate_sha256: str

    def verify_integrity(self) -> bool:
        """Recompute certificate digest to detect post-signoff tampering."""
        expected = _compute_certificate_digest(
            book_title=self.book_title,
            manuscript_sha256=self.manuscript_sha256,
            gate_status=self.gate_status,
            blocking_reasons=self.blocking_reasons,
            role_signoffs=self.role_signoffs,
        )
        return expected == self.certificate_sha256

    def to_json(self) -> str:
        return json.dumps(
            {
                "book_title": self.book_title,
                "manuscript_sha256": self.manuscript_sha256,
                "gate_status": self.gate_status.value,
                "blocking_reasons": list(self.blocking_reasons),
                "warnings": list(self.warnings),
                "role_signoffs": [
                    {
                        "role": r.role.value,
                        "reviewer_name": r.reviewer_name,
                        "signed_off": r.signed_off,
                        "notes": r.notes,
                    }
                    for r in self.role_signoffs
                ],
                "certificate_sha256": self.certificate_sha256,
            },
            ensure_ascii=False,
            indent=2,
        )

    def to_markdown(self) -> str:
        lines = [
            f"# 商业出版签发证书 — {self.book_title}",
            "",
            f"- 签发状态: **{self.gate_status.value.upper()}**",
            f"- 文稿摘要: `{self.manuscript_sha256[:16]}...`",
            f"- 证书摘要: `{self.certificate_sha256[:16]}...`",
            "",
            "## 角色会签",
            "",
            "| 角色 | 审核人 | 状态 | 备注 |",
            "| --- | --- | --- | --- |",
        ]
        for rs in self.role_signoffs:
            mark = "已签发" if rs.signed_off else "待签发"
            lines.append(f"| {rs.role.value} | {rs.reviewer_name} | {mark} | {rs.notes} |")
        if self.blocking_reasons:
            lines.extend(["", "## 阻断项"])
            for reason in self.blocking_reasons:
                lines.append(f"- {reason}")
        if self.warnings:
            lines.extend(["", "## 警告项"])
            for warn in self.warnings:
                lines.append(f"- {warn}")
        return "\n".join(lines)


def compute_page_diff(page_number: int, raw_text: str, proofed_text: str) -> PageDiffMetrics:
    """Compute character edit counts and unified diff hunks for a page."""
    matcher = difflib.SequenceMatcher(a=raw_text, b=proofed_text, autojunk=False)
    inserted = 0
    deleted = 0
    replaced = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "insert":
            inserted += j2 - j1
        elif tag == "delete":
            deleted += i2 - i1
        elif tag == "replace":
            replaced += max(i2 - i1, j2 - j1)

    denom = max(len(raw_text), 1)
    edit_rate = round((inserted + deleted + replaced) / denom, 4)

    raw_lines = raw_text.splitlines()
    proofed_lines = proofed_text.splitlines()
    unified = tuple(
        difflib.unified_diff(
            raw_lines,
            proofed_lines,
            fromfile=f"p{page_number}_raw",
            tofile=f"p{page_number}_proofed",
            lineterm="",
            n=1,
        )
    )
    changed_lines = sum(
        1
        for line in unified
        if (line.startswith("+") and not line.startswith("+++"))
        or (line.startswith("-") and not line.startswith("---"))
    )

    return PageDiffMetrics(
        page_number=page_number,
        raw_chars=len(raw_text),
        proofed_chars=len(proofed_text),
        inserted_chars=inserted,
        deleted_chars=deleted,
        replaced_chars=replaced,
        edit_rate=edit_rate,
        changed_lines=changed_lines,
        unified_hunks=unified,
    )


def build_revision_diff_report(
    raw_pages: Mapping[int, str],
    proofed_pages: Mapping[int, str],
    *,
    hotspot_limit: int = 5,
    hotspot_threshold: float = 0.05,
) -> RevisionDiffReport:
    """Build a book-wide revision diff report and SHA-256 manuscript digest."""
    all_page_nums = sorted(set(raw_pages) | set(proofed_pages))
    page_metrics: list[PageDiffMetrics] = []
    hasher = hashlib.sha256()

    total_raw = 0
    total_proofed = 0
    total_edits = 0

    for pnum in all_page_nums:
        raw = raw_pages.get(pnum, "")
        proofed = proofed_pages.get(pnum, "")
        metrics = compute_page_diff(pnum, raw, proofed)
        page_metrics.append(metrics)
        total_raw += metrics.raw_chars
        total_proofed += metrics.proofed_chars
        total_edits += metrics.inserted_chars + metrics.deleted_chars + metrics.replaced_chars
        hasher.update(f"P{pnum}:".encode())
        hasher.update(proofed.encode("utf-8"))
        hasher.update(b"\n")

    overall_rate = round(total_edits / max(total_raw, 1), 4)
    hotspots = tuple(
        m.page_number
        for m in sorted(page_metrics, key=lambda x: (-x.edit_rate, x.page_number))
        if m.edit_rate >= hotspot_threshold
    )[:hotspot_limit]

    return RevisionDiffReport(
        pages=tuple(page_metrics),
        total_raw_chars=total_raw,
        total_proofed_chars=total_proofed,
        overall_edit_rate=overall_rate,
        hotspot_pages=hotspots,
        manuscript_sha256=hasher.hexdigest(),
    )


def _compute_certificate_digest(
    *,
    book_title: str,
    manuscript_sha256: str,
    gate_status: ReleaseGateStatus,
    blocking_reasons: Sequence[str],
    role_signoffs: Sequence[RoleSignoff],
) -> str:
    payload = json.dumps(
        {
            "book_title": book_title,
            "manuscript_sha256": manuscript_sha256,
            "gate_status": gate_status.value,
            "blocking_reasons": list(blocking_reasons),
            "signoffs": [(r.role.value, r.reviewer_name, r.signed_off) for r in role_signoffs],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def evaluate_qa_signoff(
    *,
    book_title: str,
    manuscript_sha256: str,
    gate_input: QaGateInput,
    role_signoffs: Sequence[RoleSignoff],
    min_preflight_score: float = 80.0,
) -> QaSignoffCertificate:
    """Evaluate commercial publishing release gates and issue a signed certificate."""
    blockers: list[str] = []
    warnings: list[str] = []

    if gate_input.epub_critical_errors > 0:
        blockers.append(f"EPUB 结构存在 {gate_input.epub_critical_errors} 项阻断级错误")
    if gate_input.distribution_blockers > 0:
        blockers.append(f"渠道分发校验存在 {gate_input.distribution_blockers} 项阻断问题")
    if gate_input.preflight_score < min_preflight_score:
        blockers.append(
            f"出版预检总分 {gate_input.preflight_score:.1f} 低于商用阈值 {min_preflight_score:.1f}"
        )
    if gate_input.unresolved_footnotes > 0:
        warnings.append(f"尚有 {gate_input.unresolved_footnotes} 条孤立或未闭环脚注")
    if gate_input.unreviewed_noise_items > 0:
        warnings.append(f"尚有 {gate_input.unreviewed_noise_items} 条隔离噪音未经人工抽检")
    if gate_input.overall_edit_rate > 0.25:
        warnings.append(
            f"整书字符修订率较高 ({gate_input.overall_edit_rate * 100:.1f}%)，建议二次通读"
        )

    signed_roles = {r.role for r in role_signoffs if r.signed_off}
    missing_roles = [role.value for role in QaRole if role not in signed_roles]
    if missing_roles:
        blockers.append(f"缺少以下角色会签: {', '.join(missing_roles)}")

    if blockers:
        status = ReleaseGateStatus.BLOCKED
    elif warnings:
        status = ReleaseGateStatus.CONDITIONAL
    else:
        status = ReleaseGateStatus.APPROVED

    signoff_tuple = tuple(role_signoffs)
    blocker_tuple = tuple(blockers)
    digest = _compute_certificate_digest(
        book_title=book_title,
        manuscript_sha256=manuscript_sha256,
        gate_status=status,
        blocking_reasons=blocker_tuple,
        role_signoffs=signoff_tuple,
    )
    return QaSignoffCertificate(
        book_title=book_title,
        manuscript_sha256=manuscript_sha256,
        gate_status=status,
        blocking_reasons=blocker_tuple,
        warnings=tuple(warnings),
        role_signoffs=signoff_tuple,
        certificate_sha256=digest,
    )

"""Commercial book-digitization studio effort, cost & delivery SLA estimator.

Translates scan triage lane counts into realistic production quotes:
1. Compute time (GPU vs CPU throughput multipliers) for preprocessing & dual OCR.
2. Human editorial proofing hours stratified by scan quality lane.
3. Unit cost breakdown, recommended turnaround days (with QA buffer), and
   commercial quote Markdown report.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum


class ComputeTier(str, Enum):
    """Hardware profile executing OCR & image restoration."""

    LOCAL_CPU = "local_cpu"
    APPLE_SILICON_MPS = "apple_silicon_mps"
    DEDICATED_CUDA_GPU = "dedicated_cuda_gpu"


@dataclass(frozen=True, slots=True)
class StudioRateCard:
    """Commercial pricing and throughput assumptions."""

    editor_hourly_rate: float = 120.0
    typesetter_hourly_rate: float = 100.0
    compute_hourly_rate: float = 8.0
    currency: str = "CNY"
    qa_buffer_ratio: float = 0.20
    work_hours_per_day: float = 7.0


@dataclass(frozen=True, slots=True)
class VolumeWorkloadInput:
    """Page counts per scan-quality triage lane."""

    book_title: str
    fast_track_pages: int
    standard_pages: int
    heavy_restoration_pages: int
    manual_escalation_pages: int
    has_footnotes_or_tables: bool = False
    target_format_count: int = 2

    @property
    def total_pages(self) -> int:
        return (
            self.fast_track_pages
            + self.standard_pages
            + self.heavy_restoration_pages
            + self.manual_escalation_pages
        )


@dataclass(frozen=True, slots=True)
class StudioQuoteEstimate:
    """Actionable commercial quote and delivery SLA."""

    book_title: str
    total_pages: int
    compute_hours: float
    editor_hours: float
    typesetter_hours: float
    estimated_total_cost: float
    cost_per_page: float
    currency: str
    recommended_turnaround_days: int

    def to_markdown(self) -> str:
        return "\n".join(
            [
                f"# 商业数字化工期与成本评估 — {self.book_title}",
                "",
                f"- 总页数: {self.total_pages} 页",
                f"- 预计机器处理耗时: {self.compute_hours:.2f} 小时",
                f"- 预计人工编校工时: {self.editor_hours:.2f} 小时",
                f"- 预计版式与质检工时: {self.typesetter_hours:.2f} 小时",
                f"- 预估总成本: {self.estimated_total_cost:.2f} {self.currency} ({self.cost_per_page:.2f} {self.currency}/页)",
                f"- 建议交付周期 (SLA): {self.recommended_turnaround_days} 个工作日",
            ]
        )


_COMPUTE_SPEED_FACTOR: dict[ComputeTier, float] = {
    ComputeTier.LOCAL_CPU: 1.0,
    ComputeTier.APPLE_SILICON_MPS: 0.42,
    ComputeTier.DEDICATED_CUDA_GPU: 0.22,
}


def estimate_studio_quote(
    workload: VolumeWorkloadInput,
    *,
    compute_tier: ComputeTier = ComputeTier.APPLE_SILICON_MPS,
    rate_card: StudioRateCard | None = None,
) -> StudioQuoteEstimate:
    """Estimate compute time, human proofing hours, unit cost, and delivery SLA."""
    rates = rate_card or StudioRateCard()
    speed = _COMPUTE_SPEED_FACTOR[compute_tier]

    # Base CPU seconds per page per lane
    raw_cpu_seconds = (
        workload.fast_track_pages * 3.0
        + workload.standard_pages * 7.5
        + workload.heavy_restoration_pages * 18.0
        + workload.manual_escalation_pages * 24.0
    )
    compute_hours = round((raw_cpu_seconds * speed) / 3600.0, 2)

    # Human proofing minutes per page per lane
    editor_minutes = (
        workload.fast_track_pages * 0.6
        + workload.standard_pages * 1.8
        + workload.heavy_restoration_pages * 4.5
        + workload.manual_escalation_pages * 10.0
    )
    if workload.has_footnotes_or_tables:
        editor_minutes *= 1.25
    editor_hours = round(editor_minutes / 60.0, 2)

    typesetter_hours = round(
        (workload.total_pages * 0.35 + workload.target_format_count * 45.0) / 60.0,
        2,
    )

    subtotal = (
        compute_hours * rates.compute_hourly_rate
        + editor_hours * rates.editor_hourly_rate
        + typesetter_hours * rates.typesetter_hourly_rate
    )
    total_cost = round(subtotal * (1.0 + rates.qa_buffer_ratio), 2)
    cost_per_page = round(total_cost / max(workload.total_pages, 1), 2)

    human_hours_with_buffer = (editor_hours + typesetter_hours) * (1.0 + rates.qa_buffer_ratio)
    turnaround_days = max(
        1, math.ceil((compute_hours + human_hours_with_buffer) / max(rates.work_hours_per_day, 1.0))
    )

    return StudioQuoteEstimate(
        book_title=workload.book_title,
        total_pages=workload.total_pages,
        compute_hours=compute_hours,
        editor_hours=editor_hours,
        typesetter_hours=typesetter_hours,
        estimated_total_cost=total_cost,
        cost_per_page=cost_per_page,
        currency=rates.currency,
        recommended_turnaround_days=turnaround_days,
    )

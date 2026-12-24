"""Tests for EPUB 3 navigation/landmarks builder & commercial studio SLA estimator."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from scribeforge.domain.commercial_sla_and_cost_estimator import (
    ComputeTier,
    StudioRateCard,
    VolumeWorkloadInput,
    estimate_studio_quote,
)
from scribeforge.domain.epub_navigation_and_landmarks import (
    LandmarkEntry,
    LandmarkKind,
    NavTocEntry,
    PageListMapping,
    audit_navigation_inputs,
    render_epub3_nav_xhtml,
)


def test_epub3_nav_xhtml_rendering_and_audit() -> None:
    toc = [
        NavTocEntry(
            label="第一编 总论",
            href="ch01.xhtml",
            children=(NavTocEntry(label="第一节 缘起", href="ch01.xhtml#sec1"),),
        ),
        NavTocEntry(label="第二编 考证", href="ch02.xhtml"),
    ]
    page_list = [
        PageListMapping("1", "ch01.xhtml#p1"),
        PageListMapping("2", "ch01.xhtml#p2"),
    ]
    landmarks = [
        LandmarkEntry(LandmarkKind.COVER, "封面", "cover.xhtml"),
        LandmarkEntry(LandmarkKind.TOC, "目录", "nav.xhtml"),
        LandmarkEntry(LandmarkKind.BODYMATTER, "正文", "ch01.xhtml"),
        LandmarkEntry(LandmarkKind.COLOPHON, "版权页", "colophon.xhtml"),
    ]
    audit = audit_navigation_inputs(toc=toc, page_list=page_list, landmarks=landmarks)
    assert audit.is_valid is True
    assert audit.toc_node_count == 3
    assert audit.page_list_count == 2
    assert audit.warnings == ()

    xhtml = render_epub3_nav_xhtml(
        book_title="古典目录学讲义",
        language="zh",
        toc=toc,
        page_list=page_list,
        landmarks=landmarks,
    )
    tree = ET.fromstring(xhtml)
    assert tree.tag.endswith("html")
    assert 'epub:type="page-list"' in xhtml
    assert 'epub:type="landmarks"' in xhtml
    assert "第一节 缘起" in xhtml

    bad_audit = audit_navigation_inputs(
        toc=[],
        page_list=[PageListMapping("1", "a.xhtml"), PageListMapping("1", "b.xhtml")],
        landmarks=[],
    )
    assert bad_audit.is_valid is False
    assert len(bad_audit.warnings) == 3


def test_commercial_sla_and_cost_estimator_tiers() -> None:
    workload = VolumeWorkloadInput(
        book_title="民国旧籍合集",
        fast_track_pages=260,
        standard_pages=100,
        heavy_restoration_pages=50,
        manual_escalation_pages=10,
        has_footnotes_or_tables=True,
        target_format_count=3,
    )
    cpu_q = estimate_studio_quote(workload, compute_tier=ComputeTier.LOCAL_CPU)
    mps_q = estimate_studio_quote(workload, compute_tier=ComputeTier.APPLE_SILICON_MPS)
    gpu_q = estimate_studio_quote(
        workload,
        compute_tier=ComputeTier.DEDICATED_CUDA_GPU,
        rate_card=StudioRateCard(
            currency="USD", editor_hourly_rate=40.0, typesetter_hourly_rate=35.0
        ),
    )
    assert cpu_q.compute_hours > mps_q.compute_hours > gpu_q.compute_hours
    assert cpu_q.total_pages == 420
    assert mps_q.estimated_total_cost > 0
    assert gpu_q.currency == "USD"
    assert "商业数字化工期与成本评估" in mps_q.to_markdown()

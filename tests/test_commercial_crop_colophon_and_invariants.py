"""Tests for book-wide crop standardization, colophon/social-DRM & cross-module invariants."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from scribeforge.domain.book_licensing_and_watermark_policy import (
    ColophonSpec,
    LicenseModel,
    audit_colophon_spec,
    build_social_drm_stamp,
    render_colophon_xhtml,
)
from scribeforge.domain.scan_book_spine_and_crop_planner import (
    InkBoundingBox,
    PageParity,
    plan_book_crop_standardization,
)


def test_plan_book_crop_standardization_recto_verso_and_full_bleed() -> None:
    boxes = [
        InkBoundingBox(1, 2400, 3400, 320, 260, 2120, 3100),  # recto
        InkBoundingBox(2, 2400, 3400, 260, 265, 2060, 3105),  # verso
        InkBoundingBox(3, 2400, 3400, 315, 255, 2115, 3095),  # recto
        InkBoundingBox(4, 2400, 3400, 265, 260, 2065, 3100),  # verso
        InkBoundingBox(5, 2400, 3400, 0, 0, 2400, 3400, is_full_bleed_plate=True),
        InkBoundingBox(6, 2400, 3400, 100, 260, 2320, 3100),  # wide marginalia outlier
    ]
    plan = plan_book_crop_standardization(boxes, safety_padding_px=40, preserve_all_ink=True)
    assert plan.recto_profile is not None
    assert plan.verso_profile is not None
    assert plan.recto_profile.parity == PageParity.RECTO_ODD
    assert plan.verso_profile.parity == PageParity.VERSO_EVEN
    assert 5 in plan.outlier_pages
    assert 6 in plan.outlier_pages
    assert plan.clipped_pages == ()
    assert len(plan.crops) == 6
    assert plan.crops[4].width == 2400 and plan.crops[4].height == 3400
    assert "整书版心统一裁切规划报告" in plan.to_markdown()


def test_plan_book_crop_fixed_mode_reports_clipped_pages_and_empty() -> None:
    assert plan_book_crop_standardization([]).crops == ()
    boxes = [
        InkBoundingBox(1, 2000, 3000, 400, 400, 1600, 2600),
        InkBoundingBox(3, 2000, 3000, 400, 400, 1600, 2600),
        InkBoundingBox(5, 2000, 3000, 100, 400, 1900, 2600),  # much wider than median
    ]
    plan = plan_book_crop_standardization(boxes, safety_padding_px=20, preserve_all_ink=False)
    assert 5 in plan.clipped_pages


@pytest.mark.parametrize("license_model", list(LicenseModel))
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_render_colophon_xhtml_all_licenses_and_social_drm(
    license_model: LicenseModel,
    lang: str,
) -> None:
    spec = ColophonSpec(
        title="唐诗三百首校注",
        authors=("蘅塘退士", "现代校注组"),
        publisher="ScribeForge Press",
        publication_year=2026,
        isbn13="978-7-101-00303-1",
        license_model=license_model,
        language=lang,
        source_edition_note="据民国二十四年商务印书馆铅印本影印校订",
        cip_catalog_number="2026-000123",
    )
    audit = audit_colophon_spec(spec)
    assert audit.is_ready is True
    assert audit.missing_fields == ()

    drm = build_social_drm_stamp(
        order_reference="ORD-2026-8899",
        licensee_identifier="reader@example.com",
        issued_iso_date="2026-12-23",
        display_ex_libris="Beckett Library",
    )
    assert "reader@example.com" not in drm.html_comment
    assert "reader@example.com" not in drm.ex_libris_xhtml

    xhtml = render_colophon_xhtml(spec, social_drm=drm)
    root_el = ET.fromstring(xhtml)
    assert root_el.tag.endswith("html")
    assert "Beckett Library" in xhtml
    assert drm.buyer_hash_prefix in xhtml


def test_audit_colophon_spec_missing_and_warnings() -> None:
    bad = ColophonSpec(
        title=" ",
        authors=(),
        publisher="",
        publication_year=1500,
        isbn13="",
        license_model=LicenseModel.ALL_RIGHTS_RESERVED,
    )
    audit = audit_colophon_spec(bad)
    assert audit.is_ready is False
    assert set(audit.missing_fields) == {"title", "publisher", "publication_year"}
    assert len(audit.warnings) == 3

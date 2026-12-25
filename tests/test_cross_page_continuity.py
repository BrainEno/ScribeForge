"""Unit tests for cross-page structural continuity analysis (300-600p books)."""

from __future__ import annotations

from scribeforge.domain.cross_page_continuity import (
    PageBlockInput,
    analyze_cross_page_continuity,
)


def test_empty_book_returns_clean_report() -> None:
    report = analyze_cross_page_continuity([])
    assert report.total_pages == 0
    assert report.continuity_score == 100.0
    assert report.to_dict()["summary"]["paragraph_merge_count"] == 0


def test_cjk_and_latin_cross_page_paragraph_merges() -> None:
    blocks = [
        # Page 0 ends mid-sentence in CJK; Page 1 starts unindented
        PageBlockInput(
            page_index=0,
            block_id="p0-b1",
            block_type="body",
            text="江南烟雨朦胧之中，古老的书肆静静伫立在运河之畔",
            bbox=(0.1, 0.78, 0.9, 0.92),
        ),
        PageBlockInput(
            page_index=1,
            block_id="p1-b0",
            block_type="body",
            text="等待着远方归来的藏书家与学者。",
            bbox=(0.1, 0.10, 0.9, 0.22),
            indent_ratio=0.0,
        ),
        # Page 1 ends with a Latin hyphenated word split
        PageBlockInput(
            page_index=1,
            block_id="p1-b2",
            block_type="body",
            text="The nineteenth-century archi-",
            bbox=(0.1, 0.80, 0.9, 0.92),
        ),
        PageBlockInput(
            page_index=2,
            block_id="p2-b0",
            block_type="body",
            text="val catalogue preserved every marginal note.",
            bbox=(0.1, 0.08, 0.9, 0.20),
            indent_ratio=0.0,
        ),
        # Page 2 ends with terminal punctuation -> should NOT merge with Page 3
        PageBlockInput(
            page_index=2,
            block_id="p2-b1",
            block_type="body",
            text="这一章节在此正式结束。",
            bbox=(0.1, 0.80, 0.9, 0.90),
        ),
        PageBlockInput(
            page_index=3,
            block_id="p3-b0",
            block_type="body",
            text="新的一段从这里开始。",
            bbox=(0.1, 0.10, 0.9, 0.20),
            indent_ratio=0.08,
        ),
    ]

    report = analyze_cross_page_continuity(blocks)
    assert report.total_pages == 4
    assert len(report.paragraph_merges) == 2

    cjk_merge = report.paragraph_merges[0]
    assert cjk_merge.from_page == 0
    assert cjk_merge.to_page == 1
    assert cjk_merge.join_style == "cjk_direct"
    assert "运河之畔等待着" in cjk_merge.merged_preview

    latin_merge = report.paragraph_merges[1]
    assert latin_merge.from_page == 1
    assert latin_merge.to_page == 2
    assert latin_merge.join_style == "dehyphenate"
    assert "archival catalogue" in latin_merge.merged_preview


def test_multipage_table_stitching_deduplicates_repeated_headers() -> None:
    blocks = [
        PageBlockInput(
            page_index=0,
            block_id="p0-t1",
            block_type="table",
            text="表 1 历代刻本统计",
            table_rows=(
                ("朝代", "刻本数", "存世状态"),
                ("宋代", "12", "善本"),
                ("元代", "18", "善本"),
            ),
        ),
        PageBlockInput(
            page_index=1,
            block_id="p1-cap",
            block_type="caption",
            text="表 1 续表",
        ),
        PageBlockInput(
            page_index=1,
            block_id="p1-t1",
            block_type="table",
            text="续表",
            table_rows=(
                ("朝代", "刻本数", "存世状态"),
                ("明代", "64", "多见"),
                ("清代", "120", "常见"),
            ),
        ),
        PageBlockInput(
            page_index=2,
            block_id="p2-t1",
            block_type="table",
            text="Continued",
            table_rows=(("民国", "45", "铅印"),),
        ),
    ]

    report = analyze_cross_page_continuity(blocks)
    assert len(report.stitched_tables) == 1
    tbl = report.stitched_tables[0]
    assert tbl.page_indices == (0, 1, 2)
    assert tbl.column_count == 3
    assert tbl.repeated_headers_removed == 1
    assert tbl.total_data_rows == 5
    assert "repeated_header_deduplicated" in tbl.reasons


def test_cross_page_footnote_linking_and_orphan_detection() -> None:
    blocks = [
        PageBlockInput(
            page_index=0,
            block_id="p0-b1",
            block_type="body",
            text="参见《四库全书总目》[1] 以及晚清刻本①，另有孤立引用[9]。",
        ),
        PageBlockInput(
            page_index=0,
            block_id="p0-fn1",
            block_type="footnote",
            text="[1] 中华书局影印本，1965年。",
        ),
        # Note ① overflows to next page!
        PageBlockInput(
            page_index=1,
            block_id="p1-fn1",
            block_type="footnote",
            text="① 见上海古籍出版社校点本。\n[12] 这是一条未被引用的尾注。",
        ),
    ]

    report = analyze_cross_page_continuity(blocks)
    by_marker = {(f.marker, f.status): f for f in report.footnote_links}

    assert ("1", "linked_same_page") in by_marker
    assert ("1", "linked_cross_page") in by_marker
    assert by_marker[("1", "linked_cross_page")].cross_page_distance == 1
    assert ("9", "orphan_callout") in by_marker
    assert ("12", "unreferenced_note") in by_marker
    assert report.continuity_score < 100.0


def test_running_header_clusters_and_pagination_anomalies() -> None:
    blocks = [
        {"page_index": 0, "block_id": "p0-h", "block_type": "header", "text": "第一章 江南旧事"},
        {"page_index": 0, "block_id": "p0-f", "block_type": "footer", "text": "- 10 -"},
        {"page_index": 1, "block_id": "p1-h", "block_type": "header", "text": "第一章 江南旧事"},
        {
            "page_index": 1,
            "block_id": "p1-f",
            "block_type": "footer",
            "text": "- 10 -",
        },  # duplicate!
        {"page_index": 2, "block_id": "p2-h", "block_type": "header", "text": "第一章 江南旧事"},
        {"page_index": 2, "block_id": "p2-f", "block_type": "footer", "text": "- 14 -"},  # skipped!
        {
            "page_index": 3,
            "block_id": "p3-b",
            "block_type": "body",
            "text": "正文无页码",
        },  # missing!
    ]

    report = analyze_cross_page_continuity(blocks)
    kinds = [a.kind for a in report.pagination_anomalies]
    assert "duplicate_folio" in kinds
    assert "skipped_folio" in kinds
    assert "missing_folio" in kinds
    assert report.running_header_clusters.get("第一章 江南旧事") == 3
    serialized = report.to_dict()
    assert serialized["summary"]["pagination_anomaly_count"] == 3

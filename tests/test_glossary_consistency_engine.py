"""Unit tests for the SQLite-backed glossary and terminology consistency engine."""

from __future__ import annotations

import json
from pathlib import Path

from scribeforge.domain.glossary_consistency_engine import (
    BookTextBlock,
    apply_glossary_fixes_to_blocks,
    export_glossary_to_csv,
    import_glossary_from_file,
    scan_book_glossary_consistency,
)
from scribeforge.storage.commercial_store import CommercialEditorialStore


def test_glossary_scan_exact_regex_and_cjk_homoglyphs(tmp_path: Path) -> None:
    store = CommercialEditorialStore(tmp_path / "book.db")
    store.initialize()

    store.upsert_glossary_term(
        1,
        canonical_term="辩证法",
        aliases=["辨证法"],
        category="concept",
        match_mode="cjk_variant",
    )
    store.upsert_glossary_term(
        1,
        canonical_term="ScribeForge",
        aliases=[r"scribe[\s_-]?forge"],
        category="general",
        match_mode="regex",
        case_sensitive=False,
    )

    blocks = [
        BookTextBlock(page_index=0, block_id="p0-b0", text="黑格尔的辨证法与瓣证法常被混排。"),
        BookTextBlock(
            page_index=1, block_id="p1-b0", text="Welcome to scribe_forge and ScribeForge."
        ),
        BookTextBlock(page_index=2, block_id="p2-b0", text="   "),
    ]

    summary = scan_book_glossary_consistency(store, 1, blocks, persist=True)
    assert summary.terms_checked == 2
    assert summary.blocks_scanned == 3
    assert summary.hits_found == 3  # 辨证法, 瓣证法, scribe_forge
    assert summary.pages_affected == (0, 1)
    assert len(summary.persisted_occurrences) == 3

    applied = apply_glossary_fixes_to_blocks(store, 1, blocks)
    assert applied.applied_occurrence_count == 3
    assert applied.modified_block_count == 2
    assert applied.updated_blocks[0].text == "黑格尔的辩证法与辩证法常被混排。"
    assert applied.updated_blocks[1].text == "Welcome to ScribeForge and ScribeForge."

    # Rollback batch in SQLite
    reverted = store.rollback_occurrence_batch(1, applied.batch_token)
    assert reverted == 3


def test_glossary_csv_and_json_round_trip_with_utf8_bom(tmp_path: Path) -> None:
    store = CommercialEditorialStore(tmp_path / "io.db")
    store.initialize()
    store.upsert_glossary_term(
        1,
        canonical_term="胡适之",
        aliases=["胡適之", "胡适"],
        category="person",
        match_mode="exact",
        notes="现代学者",
    )

    csv_path = tmp_path / "glossary.csv"
    exported = export_glossary_to_csv(store, 1, csv_path, include_utf8_bom=True)
    assert exported == 1
    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf")

    # Import into project 2 from CSV
    imported_csv = import_glossary_from_file(store, 2, csv_path)
    assert len(imported_csv) == 1
    assert imported_csv[0].canonical_term == "胡适之"
    assert imported_csv[0].aliases == ("胡適之", "胡适")

    # Import into project 3 from JSON
    json_path = tmp_path / "glossary.json"
    json_path.write_text(
        json.dumps(
            {
                "terms": [
                    {
                        "canonical_term": "戊戌变法",
                        "aliases": ["戊戍变法", "戌戊变法"],
                        "category": "concept",
                        "match_mode": "cjk_variant",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    imported_json = import_glossary_from_file(store, 3, json_path)
    assert len(imported_json) == 1
    assert imported_json[0].canonical_term == "戊戌变法"

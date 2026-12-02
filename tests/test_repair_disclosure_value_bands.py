"""Repairing a pre-fix ProPublica import gives the bands a fresh import stores.

Legacy rows are written the way tools/ingest_propublica_disclosures.py wrote
them before the 2026-12-02 fix (its value table is copied below from that
version), from the real ProPublica responses in tests/fixtures/propublica_disclosures/.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from scripts import repair_disclosure_value_bands as repair
from tools import ingest_propublica_disclosures as importer

FIXTURES = Path(__file__).parent / "fixtures" / "propublica_disclosures"
SLUGS = ("mccord-antoine", "fitzhugh-peter", "macdermott-colin", "allende-pedro", "arata-brian")

pytestmark = pytest.mark.real_fixture

# tools/ingest_propublica_disclosures.py VALUE_CATEGORIES before the fix.
PRE_FIX_TABLE = {
    1: (0, 1_000), 2: (1_001, 15_000), 3: (15_001, 50_000), 4: (50_001, 100_000),
    5: (100_001, 250_000), 6: (250_001, 500_000), 7: (500_001, 1_000_000),
    8: (1_000_001, 5_000_000), 9: (5_000_001, 25_000_000), 10: (25_000_001, 50_000_000),
    11: (50_000_001, 100_000_000), 12: (100_000_001, 250_000_000), 15: (250_000_001, 500_000_000),
}

LEGACY_SCHEMA = """
    CREATE TABLE financial_disclosures (
        id INTEGER PRIMARY KEY AUTOINCREMENT, appointee_id INTEGER, name TEXT NOT NULL,
        slug TEXT UNIQUE, title TEXT, agency TEXT, confirmation_status TEXT,
        net_worth_low INTEGER, net_worth_high INTEGER, holdover INTEGER DEFAULT 0,
        in_cabinet INTEGER DEFAULT 0, profile_id TEXT, fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE disclosure_assets (
        id INTEGER PRIMARY KEY AUTOINCREMENT, disclosure_id INTEGER REFERENCES financial_disclosures(id),
        entity_name TEXT, entity_id INTEGER, asset_type TEXT, value_low INTEGER, value_high INTEGER,
        income_type TEXT, income_amount TEXT, line_no TEXT
    );
    CREATE TABLE disclosure_positions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, disclosure_id INTEGER REFERENCES financial_disclosures(id),
        organization TEXT, position_title TEXT, start_date TEXT, end_date TEXT, line_no TEXT
    );
    CREATE TABLE disclosure_documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT, disclosure_id INTEGER REFERENCES financial_disclosures(id),
        doc_id INTEGER, form_type TEXT, doc_url TEXT, file TEXT
    );
    CREATE TABLE corrections (
        id INTEGER PRIMARY KEY AUTOINCREMENT, table_name TEXT NOT NULL, record_id INTEGER NOT NULL,
        field_name TEXT NOT NULL, old_value TEXT, new_value TEXT, reason TEXT NOT NULL,
        corrected_by TEXT, correction_type TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        record_key TEXT
    );
"""


def _load(slug):
    return importer.parse_appointee(json.loads((FIXTURES / f"{slug}.json").read_text()))


def _write_legacy_import(db_path):
    db = sqlite3.connect(db_path)
    db.executescript(LEGACY_SCHEMA)
    for slug in SLUGS:
        info, entries, _ = _load(slug)
        disclosure_id = db.execute(
            "INSERT INTO financial_disclosures (name, slug) VALUES (?, ?)", (info["name"], slug)
        ).lastrowid
        for entry in entries:
            if entry.get("dsid") == 1 and entry.get("metadata"):
                continue
            low, high = PRE_FIX_TABLE.get(entry.get("value_category_id"), (None, None))
            db.execute(
                "INSERT INTO disclosure_assets (disclosure_id, entity_name, value_low, value_high, line_no) "
                "VALUES (?, ?, ?, ?, ?)",
                (disclosure_id, entry.get("description", ""), low, high, entry.get("line_no")),
            )
    db.commit()
    db.close()


def _bands(db_path):
    db = sqlite3.connect(db_path)
    rows = db.execute("""
        SELECT f.slug, a.line_no, a.entity_name, a.value_low, a.value_high, a.value_label, a.value_category_id
        FROM disclosure_assets a JOIN financial_disclosures f ON f.id = a.disclosure_id
        ORDER BY f.slug, a.id
    """).fetchall()
    db.close()
    return rows


def _legacy_rows(db_path):
    db = sqlite3.connect(db_path)
    rows = db.execute("SELECT id, value_low, value_high FROM disclosure_assets ORDER BY id").fetchall()
    db.close()
    return rows


@pytest.fixture
def legacy_db(tmp_path):
    path = tmp_path / "investigation.db"
    _write_legacy_import(path)
    return path


def test_repaired_rows_match_a_fresh_import(legacy_db, tmp_path):
    fresh_db = tmp_path / "fresh.db"
    for slug in SLUGS:
        info, entries, documents = _load(slug)
        importer._ingest_one(slug, info, entries, documents, db_path=fresh_db)

    repair.main(["--db", str(legacy_db), "--apply", "--backup", str(tmp_path / "backup.db")])

    assert _bands(legacy_db) == _bands(fresh_db)


def test_dry_run_reports_changes_without_writing(legacy_db, tmp_path, capsys):
    fresh_db = tmp_path / "fresh.db"
    for slug in SLUGS:
        info, entries, documents = _load(slug)
        importer._ingest_one(slug, info, entries, documents, db_path=fresh_db)
    before = _legacy_rows(legacy_db)
    fresh = _legacy_rows(fresh_db)
    assert len(fresh) == len(before)
    differing = sum(1 for old, new in zip(before, fresh) if old[1:] != new[1:])

    repair.main(["--db", str(legacy_db), "--json"])

    summary = json.loads(capsys.readouterr().out)
    assert summary["rows_with_changed_band"] == differing > 0
    assert _legacy_rows(legacy_db) == before
    db = sqlite3.connect(legacy_db)
    assert "value_category_id" not in {row[1] for row in db.execute("PRAGMA table_info(disclosure_assets)")}
    db.close()


def test_changed_columns_are_logged_as_corrections(legacy_db, tmp_path):
    repair.main(["--db", str(legacy_db), "--apply", "--backup", str(tmp_path / "backup.db")])

    db = sqlite3.connect(legacy_db)
    options_id = db.execute(
        "SELECT a.id FROM disclosure_assets a JOIN financial_disclosures f ON f.id = a.disclosure_id "
        "WHERE f.slug = 'mccord-antoine' AND a.entity_name LIKE 'Anduril Industries, stock options%'"
    ).fetchone()[0]
    logged = db.execute(
        "SELECT field_name, old_value, new_value, correction_type, reason FROM corrections "
        "WHERE table_name = 'disclosure_assets' AND record_id = ? ORDER BY field_name",
        (options_id,),
    ).fetchall()
    db.close()

    assert [row[:4] for row in logged] == [
        ("value_high", "25000000", "500000", "factual_error"),
        ("value_low", "5000001", "250001", "factual_error"),
    ]
    assert "value_category_id 9" in logged[0][4]


def test_second_apply_changes_nothing(legacy_db, tmp_path, capsys):
    repair.main(["--db", str(legacy_db), "--apply", "--backup", str(tmp_path / "first.db")])
    after_first = _bands(legacy_db)
    db = sqlite3.connect(legacy_db)
    corrections_after_first = db.execute("SELECT COUNT(*) FROM corrections").fetchone()[0]
    db.close()
    capsys.readouterr()

    repair.main(["--db", str(legacy_db), "--apply", "--backup", str(tmp_path / "second.db"), "--json"])

    summary = json.loads(capsys.readouterr().out)
    db = sqlite3.connect(legacy_db)
    corrections_after_second = db.execute("SELECT COUNT(*) FROM corrections").fetchone()[0]
    db.close()
    assert summary["rows_updated"] == 0
    assert _bands(legacy_db) == after_first
    assert corrections_after_second == corrections_after_first


def test_backup_holds_the_pre_repair_rows(legacy_db, tmp_path):
    before = _legacy_rows(legacy_db)
    backup = tmp_path / "backup.db"

    repair.main(["--db", str(legacy_db), "--apply", "--backup", str(backup)])

    assert _legacy_rows(backup) == before
    assert _legacy_rows(legacy_db) != before


def test_apply_without_backup_is_refused(legacy_db):
    before = _legacy_rows(legacy_db)

    with pytest.raises(SystemExit):
        repair.main(["--db", str(legacy_db), "--apply"])

    assert _legacy_rows(legacy_db) == before


def test_apply_without_a_corrections_table_is_refused(legacy_db, tmp_path):
    db = sqlite3.connect(legacy_db)
    db.execute("DROP TABLE corrections")
    db.commit()
    db.close()
    before = _legacy_rows(legacy_db)
    backup = tmp_path / "backup.db"

    with pytest.raises(SystemExit):
        repair.main(["--db", str(legacy_db), "--apply", "--backup", str(backup)])

    assert _legacy_rows(legacy_db) == before
    assert not backup.exists()


def test_apply_refuses_to_overwrite_an_existing_backup(legacy_db, tmp_path):
    backup = tmp_path / "backup.db"
    backup.write_bytes(b"earlier backup")
    before = _legacy_rows(legacy_db)

    with pytest.raises(SystemExit):
        repair.main(["--db", str(legacy_db), "--apply", "--backup", str(backup)])

    assert _legacy_rows(legacy_db) == before
    assert backup.read_bytes() == b"earlier backup"

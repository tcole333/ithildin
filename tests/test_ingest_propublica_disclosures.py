"""ProPublica Trump-team disclosure import stores the value bands the filings show.

Fixtures in tests/fixtures/propublica_disclosures/ are ProPublica appointee page
data, saved unmodified on 2026-12-02 from
https://projects.propublica.org/trump-team-financial-disclosures/appointees/<slug>/__data.json
Expected bands are read from the OGE Form 278e PDFs those pages link to on
DocumentCloud: McCord 26495196, Fitzhugh 26495598, MacDermott 26495861,
Allende 26101969 (nominee report, ProPublica document 68), and Arata 26101293
(2025 new entrant report, document 127) and 28684656 (2026 annual, document 4694).
"""

from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path

import pytest

from tools import ingest_propublica_disclosures as importer

FIXTURES = Path(__file__).parent / "fixtures" / "propublica_disclosures"

pytestmark = pytest.mark.real_fixture


def _load(slug):
    return importer.parse_appointee(json.loads((FIXTURES / f"{slug}.json").read_text()))


def _ingest(db_path, slug, *, profile_id=None, entries=None):
    info, fixture_entries, documents = _load(slug)
    return importer._ingest_one(
        slug, info, fixture_entries if entries is None else entries, documents,
        profile_id=profile_id, db_path=db_path,
    )


def _asset(db_path, slug, description, *, line_no=None):
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    query = """
        SELECT a.* FROM disclosure_assets a
        JOIN financial_disclosures f ON f.id = a.disclosure_id
        WHERE f.slug = ? AND a.entity_name = ?
    """
    params = [slug, description]
    if line_no is not None:
        query += " AND a.line_no = ?"
        params.append(line_no)
    rows = db.execute(query, params).fetchall()
    db.close()
    assert len(rows) == 1, f"expected one row for {description!r}, got {len(rows)}"
    return rows[0]


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "investigation.db"


@pytest.mark.parametrize(
    ("slug", "description", "line_no", "low", "high", "label"),
    [
        ("mccord-antoine", "Anduril Industries, stock options (value not readily ascertainable)", "1",
         250_001, 500_000, "$250,001 - $500,000"),
        ("mccord-antoine", "Anduril Industries, restricted stock units", "2",
         15_001, 50_000, "$15,001 - $50,000"),
        ("mccord-antoine", "Anduril Industries, ESPP account", "4",
         1_001, 15_000, "$1,001 - $15,000"),
        ("mccord-antoine", "401k", "5.1",
         50_001, 100_000, "$50,001 - $100,000"),
        ("fitzhugh-peter", "Palantir Technologies Inc. Class A Common Stock (PLTR)", "9",
         100_001, 250_000, "$100,001 - $250,000"),
        ("fitzhugh-peter", "Amazon.com, Inc. (AMZN)", "1",
         50_001, 100_000, "$50,001 - $100,000"),
        ("macdermott-colin", "Deloitte, cash balance pension plan", "1",
         15_001, 50_000, "$15,001 - $50,000"),
        ("allende-pedro", "Apple, Inc. (AAPL)", "2",
         50_001, 100_000, "$50,001 - $100,000"),
        ("allende-pedro", "Palantir Technologies Inc. Class A Common Stock (PLTR)", "3",
         15_001, 50_000, "$15,001 - $50,000"),
    ],
)
def test_stored_band_matches_the_filing(db_path, slug, description, line_no, low, high, label):
    _ingest(db_path, slug)

    row = _asset(db_path, slug, description, line_no=line_no)

    assert (row["value_low"], row["value_high"], row["value_label"]) == (low, high, label)


def test_rows_the_filing_gives_no_value_carry_no_band(db_path):
    _ingest(db_path, "mccord-antoine")

    salary = _asset(db_path, "mccord-antoine", "Anduril Industries (Defense Technology)")
    pension = _asset(
        db_path, "mccord-antoine",
        "Fairfax County Public Schools, defined benefit plan (value not readily ascertainable)",
    )

    for row in (salary, pension):
        assert (row["value_low"], row["value_high"], row["value_label"]) == (None, None, None)
        assert row["value_category_id"] == 12
    assert (salary["income_type"], salary["income_amount"]) == ("Salary", "499793")


def test_liability_rows_keep_their_part_amount_and_terms(db_path):
    _ingest(db_path, "mccord-antoine")

    mortgage = _asset(db_path, "mccord-antoine", "Navy Federal Credit Union", line_no="3")

    assert mortgage["oge_part"] == 8
    assert (mortgage["value_low"], mortgage["value_high"]) == (500_001, 1_000_000)
    assert "Mortgage on Personal Residence" in mortgage["metadata"]


def test_rows_record_the_document_they_came_from(db_path):
    _ingest(db_path, "allende-pedro")

    palantir = _asset(
        db_path, "allende-pedro", "Palantir Technologies Inc. Class A Common Stock (PLTR)", line_no="3",
    )
    db = sqlite3.connect(db_path)
    document = db.execute(
        "SELECT form_type, file FROM disclosure_documents WHERE disclosure_id = ? AND doc_id = ?",
        (palantir["disclosure_id"], palantir["doc_id"]),
    ).fetchone()
    db.close()

    assert palantir["doc_id"] == 68
    assert document == ("278", "Allende, Pedro  final278")


def test_same_account_in_two_reports_keeps_each_reports_band(db_path):
    _ingest(db_path, "arata-brian")

    db = sqlite3.connect(db_path)
    rows = db.execute(
        "SELECT doc_id, value_label FROM disclosure_assets WHERE entity_name = 'savings account' "
        "ORDER BY doc_id"
    ).fetchall()
    db.close()

    assert rows == [(127, "$15,001 - $50,000"), (4694, "$50,001 - $100,000")]


def test_liability_band_missing_from_propublicas_table_keeps_its_amount_text(db_path):
    result = _ingest(db_path, "arata-brian")

    loan = _asset(db_path, "arata-brian", "Alliant Credit Union")

    assert result["metadata_conflicts"] == []
    assert (loan["value_category_id"], loan["value_low"], loan["value_label"]) == (12, None, None)
    assert "amount: $10,001 - $15,000" in loan["metadata"]


@pytest.mark.parametrize(
    "slug", ["mccord-antoine", "fitzhugh-peter", "macdermott-colin", "allende-pedro", "arata-brian"],
)
def test_real_filings_decode_without_unknown_codes_or_amount_conflicts(db_path, slug):
    result = _ingest(db_path, slug)

    assert result["unknown_value_categories"] == {}
    assert result["metadata_conflicts"] == []


@pytest.mark.parametrize(
    ("category_id", "low", "high", "label"),
    [
        # Bounds from ProPublica's own low/high tables; ids are not in band order.
        (1, 0, 1_000, "None (or less than $1,001)"),
        (2, 1_001, 15_000, "$1,001 - $15,000"),
        (3, 50_001, 100_000, "$50,001 - $100,000"),
        (4, 100_001, 250_000, "$100,001 - $250,000"),
        (5, 15_001, 50_000, "$15,001 - $50,000"),
        (6, 500_001, 1_000_000, "$500,001 - $1,000,000"),
        (7, 25_000_001, 50_000_000, "$25,000,001 - $50,000,000"),
        (8, 1_000_001, 5_000_000, "$1,000,001 - $5,000,000"),
        (9, 250_001, 500_000, "$250,001 - $500,000"),
        (10, 1_000_001, None, "Over $1,000,000"),
        (11, 50_000_001, None, "Over $50,000,000"),
        (12, None, None, None),
        (13, 15_001, 25_000, "$15,001 - $25,000"),
        (14, 25_001, 50_000, "$25,001 - $50,000"),
        (15, 5_000_001, 25_000_000, "$5,000,001 - $25,000,000"),
    ],
)
def test_value_category_decodes_to_propublica_band(category_id, low, high, label):
    assert importer.value_band(category_id) == (low, high, label)


def test_unknown_category_is_reported_and_stored_without_a_band(db_path):
    _, entries, _ = _load("mccord-antoine")
    entries = copy.deepcopy(entries)
    espp = next(e for e in entries if e["description"] == "Anduril Industries, ESPP account")
    espp["value_category_id"] = 99

    result = _ingest(db_path, "mccord-antoine", entries=entries)

    row = _asset(db_path, "mccord-antoine", "Anduril Industries, ESPP account")
    assert result["unknown_value_categories"] == {99: 1}
    assert (row["value_low"], row["value_high"], row["value_category_id"]) == (None, None, 99)


def test_liability_amount_text_that_contradicts_the_category_is_reported(db_path):
    _, entries, _ = _load("mccord-antoine")
    entries = copy.deepcopy(entries)
    mortgage = next(
        e for e in entries
        if e["description"] == "Navy Federal Credit Union" and e["line_no"] == "3"
    )
    mortgage["value_category_id"] = 9

    result = _ingest(db_path, "mccord-antoine", entries=entries)

    assert result["metadata_conflicts"] == [("3", "$500,001 - $1,000,000", "$250,001 - $500,000")]


def test_liability_amount_written_without_spaces_is_not_a_conflict():
    # Liability text as ProPublica serves it for vance-jd, document 6883, part 8 line 1.
    entry = {
        "metadata": "type: Mortgage, amount: $250,001-$500,000, year-incurred: 2014, rate: 3.88%, term: 30 years",
        "value_category_id": 9,
    }

    assert importer.metadata_band_conflict(entry) is None


def test_reingest_keeps_the_profile_an_appointee_was_first_filed_under(db_path):
    _ingest(db_path, "mccord-antoine", profile_id=None)
    _ingest(db_path, "fitzhugh-peter", profile_id="tech-right")

    _ingest(db_path, "mccord-antoine", profile_id="swoop-search")
    _ingest(db_path, "fitzhugh-peter", profile_id="swoop-search")

    db = sqlite3.connect(db_path)
    profiles = dict(db.execute("SELECT slug, profile_id FROM financial_disclosures"))
    db.close()
    assert profiles == {"mccord-antoine": None, "fitzhugh-peter": "tech-right"}


def test_existing_database_gains_new_columns_and_keeps_other_rows(db_path):
    db = sqlite3.connect(db_path)
    db.executescript("""
        CREATE TABLE financial_disclosures (
            id INTEGER PRIMARY KEY AUTOINCREMENT, appointee_id INTEGER, name TEXT NOT NULL,
            slug TEXT UNIQUE, title TEXT, agency TEXT, confirmation_status TEXT,
            net_worth_low INTEGER, net_worth_high INTEGER, holdover INTEGER DEFAULT 0,
            in_cabinet INTEGER DEFAULT 0, profile_id TEXT,
            fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE disclosure_assets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            disclosure_id INTEGER REFERENCES financial_disclosures(id),
            entity_name TEXT, entity_id INTEGER, asset_type TEXT, value_low INTEGER,
            value_high INTEGER, income_type TEXT, income_amount TEXT, line_no TEXT
        );
        CREATE TABLE disclosure_positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            disclosure_id INTEGER REFERENCES financial_disclosures(id),
            organization TEXT, position_title TEXT, start_date TEXT, end_date TEXT, line_no TEXT
        );
        CREATE TABLE disclosure_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            disclosure_id INTEGER REFERENCES financial_disclosures(id),
            doc_id INTEGER, form_type TEXT, doc_url TEXT, file TEXT
        );
        INSERT INTO financial_disclosures (id, name, slug) VALUES (1, 'Earlier Filer', 'earlier-filer');
        INSERT INTO disclosure_assets (disclosure_id, entity_name, value_low, value_high, line_no)
            VALUES (1, 'Earlier holding', 15001, 50000, '1');
    """)
    db.commit()
    db.close()

    _ingest(db_path, "mccord-antoine")

    db = sqlite3.connect(db_path)
    asset_columns = {row[1] for row in db.execute("PRAGMA table_info(disclosure_assets)")}
    earlier = db.execute(
        "SELECT entity_name, value_low, value_high, value_category_id FROM disclosure_assets "
        "WHERE disclosure_id = 1"
    ).fetchall()
    db.close()
    assert {"value_category_id", "value_label", "oge_part", "doc_id", "metadata", "endnote"} <= asset_columns
    assert earlier == [("Earlier holding", 15001, 50000, None)]
    assert _asset(db_path, "mccord-antoine", "401k", line_no="5.1")["value_label"] == "$50,001 - $100,000"


def test_column_another_process_added_first_is_not_an_error(db_path):
    importer._get_db(db_path).close()
    db = sqlite3.connect(db_path)

    importer._add_column(db, "disclosure_assets", "value_label", "TEXT")

    columns = [row[1] for row in db.execute("PRAGMA table_info(disclosure_assets)")]
    db.close()
    assert columns.count("value_label") == 1

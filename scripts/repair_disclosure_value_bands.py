#!/usr/bin/env python3
"""Re-decode disclosure_assets value bands written by the pre-fix ProPublica importer.

Before the 2026-12-02 fix, tools/ingest_propublica_disclosures.py decoded ProPublica's
value_category_id codes with a table that assumed the codes were in band order.
Every code it knew was still stored as its own (value_low, value_high) pair, so
the code, and the band the filing shows, can be recovered exactly from the
stored pair. Rows whose code the old table lacked (13, 14, unknown) were stored
without a band; they cannot be recovered here and need a re-ingest.

The default dry run opens the database read-only and reports what would change.
--apply requires --backup PATH and a `corrections` table. It copies the database
to the backup path first, before taking the write lock, so other writers wait
only for the update itself. Then, in one transaction, it re-plans, updates every
legacy row, fills value_category_id and value_label, and logs each changed column
in `corrections`. Rows that already carry a value_category_id (fresh imports or
an earlier repair) are never touched, so a second run changes nothing.

Usage:
    uv run python scripts/repair_disclosure_value_bands.py [--db PATH] [--json]
    uv run python scripts/repair_disclosure_value_bands.py --db PATH --apply --backup PATH
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from tools.ingest_propublica_disclosures import (  # noqa: E402
    VALUE_CATEGORIES,
    _add_missing_columns,
)

# (value_low, value_high) the pre-fix importer stored for each ProPublica code.
LEGACY_STORED_BANDS = {
    (0, 1_000): 1,
    (1_001, 15_000): 2,
    (15_001, 50_000): 3,
    (50_001, 100_000): 4,
    (100_001, 250_000): 5,
    (250_001, 500_000): 6,
    (500_001, 1_000_000): 7,
    (1_000_001, 5_000_000): 8,
    (5_000_001, 25_000_000): 9,
    (25_000_001, 50_000_000): 10,
    (50_000_001, 100_000_000): 11,
    (100_000_001, 250_000_000): 12,
    (250_000_001, 500_000_000): 15,
}
LEGACY_BAND_OF = {code: band for band, code in LEGACY_STORED_BANDS.items()}

REASON = "ProPublica value_category_id {code} mis-decoded by the pre-fix importer; filing band: {label}"


def _band_text(low, high):
    if low is None and high is None:
        return "no value"
    if high is None:
        return f"${low:,}+"
    return f"${low:,} - ${high:,}"


def _columns(db, table):
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def plan_repair(db):
    """Return (changes, summary) for legacy rows; reads only."""
    has_code = "value_category_id" in _columns(db, "disclosure_assets")
    legacy_filter = "value_category_id IS NULL AND " if has_code else ""
    rows = db.execute(
        "SELECT id, disclosure_id, value_low, value_high FROM disclosure_assets "
        f"WHERE {legacy_filter}value_low IS NOT NULL ORDER BY id"
    ).fetchall()

    changes = []
    unrecognized = Counter()
    by_code = defaultdict(lambda: {"rows": 0, "filers": set()})
    for asset_id, disclosure_id, low, high in rows:
        code = LEGACY_STORED_BANDS.get((low, high))
        if code is None:
            unrecognized[(low, high)] += 1
            continue
        band = VALUE_CATEGORIES[code]
        changes.append((asset_id, low, high, code, band))
        by_code[code]["rows"] += 1
        by_code[code]["filers"].add(disclosure_id)

    summary = {
        "legacy_rows_with_band": len(rows),
        "rows_to_relabel": len(changes),
        "rows_with_changed_band": sum(1 for _, low, high, _, band in changes if (low, high) != band[:2]),
        "filers_with_changed_band": len({
            disclosure_id for code, info in by_code.items()
            if LEGACY_BAND_OF[code] != VALUE_CATEGORIES[code][:2]
            for disclosure_id in info["filers"]
        }),
        "unrecognized_bands": {_band_text(*k): n for k, n in unrecognized.items()},
        "by_code": [
            {
                "code": code,
                "stored": _band_text(*LEGACY_BAND_OF[code]),
                "filing": VALUE_CATEGORIES[code].label or "no value",
                "changed": LEGACY_BAND_OF[code] != VALUE_CATEGORIES[code][:2],
                "rows": info["rows"],
                "filers": len(info["filers"]),
            }
            for code, info in sorted(by_code.items())
        ],
    }
    return changes, summary


def _has_table(db, name):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def apply_repair(db, changes, corrected_by):
    """Update legacy rows and log changed columns, all in the caller's transaction."""
    if not _has_table(db, "corrections"):
        raise RuntimeError("no corrections table: refusing to repair without an audit trail")
    _add_missing_columns(db)
    updated = 0
    for asset_id, old_low, old_high, code, band in changes:
        cursor = db.execute(
            "UPDATE disclosure_assets SET value_low = ?, value_high = ?, "
            "value_category_id = ?, value_label = ? "
            "WHERE id = ? AND value_category_id IS NULL AND value_low = ? AND value_high = ?",
            (band.low, band.high, code, band.label, asset_id, old_low, old_high),
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"disclosure_assets row {asset_id} changed since planning; nothing applied")
        updated += 1
        reason = REASON.format(code=code, label=band.label or "no value")
        for field, old, new in (("value_low", old_low, band.low), ("value_high", old_high, band.high)):
            if old == new:
                continue
            db.execute(
                "INSERT INTO corrections (table_name, record_id, field_name, old_value, new_value, "
                "reason, corrected_by, correction_type) VALUES ('disclosure_assets', ?, ?, ?, ?, ?, ?, ?)",
                (asset_id, field, str(old), None if new is None else str(new), reason, corrected_by,
                 "factual_error"),
            )
    return updated


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", type=Path,
                        default=Path(os.environ.get("ITHILDIN_DB_PATH", PROJECT_ROOT / "investigation.db")))
    parser.add_argument("--apply", action="store_true", help="write the repair (default: dry run)")
    parser.add_argument("--backup", type=Path, help="copy the database here before applying (required)")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    args = parser.parse_args(argv)

    if not args.db.exists():
        parser.error(f"database not found: {args.db}")

    if not args.apply:
        db = sqlite3.connect(f"{args.db.resolve().as_uri()}?mode=ro", uri=True)
        _, summary = plan_repair(db)
        db.close()
        _print(summary, args.json, applied=False)
        return 0

    if args.backup is None:
        parser.error("--apply requires --backup PATH")
    if args.backup.exists():
        parser.error(f"backup path already exists: {args.backup}")

    db = sqlite3.connect(str(args.db), isolation_level=None)
    db.execute("PRAGMA busy_timeout=5000")
    if not _has_table(db, "corrections"):
        db.close()
        parser.error("the database has no corrections table; refusing to repair without an audit trail")
    _copy_database(args.db, args.backup)
    locked_at = time.monotonic()
    db.execute("BEGIN IMMEDIATE")  # no other writer from here until COMMIT
    try:
        changes, summary = plan_repair(db)
        summary["rows_updated"] = apply_repair(
            db, changes, os.environ.get("ITHILDIN_AGENT_RUN_ID") or "repair_disclosure_value_bands"
        )
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    finally:
        db.close()
    summary["write_lock_seconds"] = round(time.monotonic() - locked_at, 2)
    summary["backup"] = str(args.backup)
    _print(summary, args.json, applied=True)
    return 0


def _copy_database(source_path, backup_path):
    source = sqlite3.connect(str(source_path))
    backup = sqlite3.connect(str(backup_path))
    try:
        source.backup(backup)
    finally:
        backup.close()
        source.close()


def _print(summary, as_json, *, applied):
    if as_json:
        print(json.dumps(summary, indent=2))
        return
    verb = "Updated" if applied else "Would update"
    print(f"{verb} {summary['rows_to_relabel']:,} legacy rows; "
          f"{summary['rows_with_changed_band']:,} change band "
          f"({summary['filers_with_changed_band']:,} filers).")
    for item in summary["by_code"]:
        mark = "CHANGED" if item["changed"] else "same"
        print(f"  code {item['code']:>2}: stored {item['stored']:>28} -> filing {item['filing']:>28}"
              f"  {item['rows']:>6,} rows {item['filers']:>5,} filers  {mark}")
    if summary["unrecognized_bands"]:
        print(f"  Not recognised (left untouched): {summary['unrecognized_bands']}")
    if applied:
        print(f"Backup written to {summary['backup']}; write lock held "
              f"{summary['write_lock_seconds']} s")


if __name__ == "__main__":
    sys.exit(main())

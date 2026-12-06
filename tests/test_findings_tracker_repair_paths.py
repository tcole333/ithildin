"""Audited repair paths: set-status, multi-field correction and spec batch filing."""

import sqlite3

import pytest

from tools import findings_tracker, lead_tracker, name_resolver


@pytest.fixture
def fresh_db(monkeypatch, tmp_path):
    db_path = tmp_path / "repair.db"
    for module in (lead_tracker, findings_tracker):
        monkeypatch.setattr(module, "DB_PATH", db_path)
        monkeypatch.setattr(module, "_schema_initialized", False)
    monkeypatch.setattr(name_resolver, "resolve_canonical", lambda name: name)
    lead_tracker.get_db().close()
    return db_path


def _file_finding(claim_type="direct_quote", confidence="confirmed"):
    ref = "COURTLISTENER:repair-fixture-1"
    return findings_tracker.add_finding(
        target_name="Repair Fixture LLC",
        summary="Repair Fixture LLC filed its annual report.",
        source_datasets=["courtlistener"],
        evidence_ids=[ref],
        source_quotes={ref: {"quote": "Repair Fixture LLC filed its annual report."}},
        claim_type=claim_type,
        confidence=confidence,
        profile_id="test",
    )


def _row(db_path, finding_id):
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone()
    db.close()
    return row


def _corrections(db_path, finding_id):
    db = sqlite3.connect(db_path)
    rows = db.execute(
        "SELECT field_name, old_value, new_value FROM corrections "
        "WHERE table_name = 'findings' AND record_id = ? ORDER BY id",
        (finding_id,),
    ).fetchall()
    db.close()
    return rows


def test_mistaken_dispute_can_be_reverted_with_an_audit_row(fresh_db):
    finding_id = _file_finding()
    findings_tracker.dispute_finding(finding_id, "premise looked wrong", corrected_by="agent")

    changed = findings_tracker.set_finding_status(
        finding_id, "unverified", "premise was right after all", corrected_by="agent"
    )

    row = _row(fresh_db, finding_id)
    assert changed is True
    assert row["verification_status"] == "unverified"
    assert row["verified_by"] is None and row["verified_at"] is None
    assert _corrections(fresh_db, finding_id)[-1] == (
        "verification_status", "disputed", "unverified"
    )


def test_set_status_will_not_verify_or_resurrect_a_retraction(fresh_db):
    finding_id = _file_finding()
    with pytest.raises(ValueError, match="verify or retract"):
        findings_tracker.set_finding_status(finding_id, "verified", "skip the gates")
    findings_tracker.retract_finding(finding_id, "withdrawn", corrected_by="agent")
    with pytest.raises(ValueError, match="retracted"):
        findings_tracker.set_finding_status(finding_id, "unverified", "bring it back")


def test_legacy_record_with_unparseable_sources_is_repaired_in_one_correction(fresh_db):
    finding_id = _file_finding(claim_type="paraphrase", confidence="high")
    db = sqlite3.connect(fresh_db)
    db.execute("UPDATE findings SET source_datasets = NULL, confidence = 'confirmed' WHERE id = ?",
               (finding_id,))
    db.commit()
    db.close()
    with pytest.raises(ValueError):
        findings_tracker.update_finding(finding_id, "summary", "new text", "fix summary")

    effective = findings_tracker.correct_finding_fields(
        finding_id,
        {"source_datasets": ["courtlistener"], "summary": "Corrected summary.", "confidence": "high"},
        "repair legacy provenance and summary",
        corrected_by="agent",
    )

    row = _row(fresh_db, finding_id)
    assert effective == "high"
    assert row["summary"] == "Corrected summary."
    assert row["confidence"] == "high"
    fields = {field for field, _old, _new in _corrections(fresh_db, finding_id)}
    assert {"source_datasets", "summary", "confidence"} <= fields


def test_multi_field_correction_applies_the_cap_to_the_end_state_once(fresh_db):
    finding_id = _file_finding()
    findings_tracker.correct_finding_fields(
        finding_id, {"claim_type": "synthesis", "confidence": "confirmed"}, "reclassify",
    )
    row = _row(fresh_db, finding_id)
    assert (row["claim_type"], row["confidence"], row["confidence_requested"]) == (
        "synthesis", "medium", "confirmed"
    )


def _spec_entry(local_copy, quote, key="row"):
    ref = "https://example.gov/filing/holders.htm"
    return {
        "key": key,
        "target_name": "Holder Fixture LP",
        "summary": "Holder Fixture LP reported 9.64% of the issuer.",
        "evidence_ids": [ref],
        "source_quotes": {ref: {"quote": quote}},
        "source_datasets": ["edgar"],
        "claim_type": "direct_quote",
        "confidence": "confirmed",
        "profile_id": "test",
        "local_paths": {ref: str(local_copy)},
    }


@pytest.fixture
def holders_table(tmp_path):
    path = tmp_path / "holders.htm"
    path.write_text(
        "<table><tr><td>Holder Fixture LP (7)</td><td>15,463,722</td><td>9.64</td></tr>"
        "<tr><td>Other Holder plc</td><td>9,906,941</td><td>6.18</td></tr></table>"
        "<p>The holders below acquired shares &amp; warrants in the offering.</p>",
        encoding="utf-8",
    )
    return path


def test_batch_files_rendered_table_rows_and_prose_quotes(fresh_db, holders_table):
    spec = [
        _spec_entry(holders_table, "Holder Fixture LP (7) | 15,463,722 | 9.64", key="table"),
        _spec_entry(holders_table, "acquired shares & warrants in the offering", key="prose"),
    ]
    results = findings_tracker.add_findings_from_spec(spec, agent_run_id="test-run")

    assert [r["key"] for r in results] == ["table", "prose"]
    assert [list(r["quote_checks"].values()) for r in results] == [["words"], ["exact"]]
    assert _row(fresh_db, results[0]["id"])["agent_run_id"] == "test-run"


def test_batch_with_one_bad_quote_writes_nothing(fresh_db, holders_table):
    spec = [
        _spec_entry(holders_table, "Holder Fixture LP (7) | 15,463,722 | 9.64", key="good"),
        _spec_entry(holders_table, "Holder Fixture LP (7) | 15,463,722 | 60.73", key="bad"),
    ]
    with pytest.raises(ValueError, match="bad: quote not found"):
        findings_tracker.add_findings_from_spec(spec)
    db = sqlite3.connect(fresh_db)
    assert db.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0
    db.close()


def test_batch_dry_run_rolls_back(fresh_db, holders_table):
    spec = [_spec_entry(holders_table, "Other Holder plc | 9,906,941 | 6.18")]
    results = findings_tracker.add_findings_from_spec(spec, dry_run=True)
    assert len(results) == 1
    db = sqlite3.connect(fresh_db)
    assert db.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0
    db.close()

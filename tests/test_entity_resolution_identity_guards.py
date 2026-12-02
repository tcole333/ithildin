"""Explicit identity evidence must survive every matching path.

That covers jurisdiction, identifiers such as an EIN, and the numbers, Roman
numerals, ordinals and Jr/Sr markers that tell the members of a series apart.
"""

import json
import sys

import pytest
from rapidfuzz import fuzz

from tools import entity_resolution, lead_tracker
from tools.entity_resolution import (
    DEFAULT_MATCH_THRESHOLD,
    EntityResolutionAmbiguity,
    distinguishing_tokens_differ,
    normalize_entity_name,
    resolve_or_create_entity,
)


@pytest.fixture
def entities(tmp_path, monkeypatch):
    monkeypatch.setattr(lead_tracker, "DB_PATH", tmp_path / "entities.db")
    monkeypatch.setattr(lead_tracker, "_schema_initialized", False)
    db = lead_tracker.get_db()
    yield db
    db.close()


def seed_alias(db):
    original = resolve_or_create_entity(db, "Example Holdings LLC", entity_type="llc", jurisdiction="Delaware", ein="11-1111111")
    variant = resolve_or_create_entity(db, "Example  Holdings LLC", entity_type="llc", jurisdiction="Delaware", ein="11-1111111")
    assert variant.action == "fuzzy" and variant.entity_id == original.entity_id
    return original.entity_id


@pytest.mark.parametrize("backfill", [True, False])
def test_alias_does_not_override_conflicting_jurisdiction_or_ein(entities, backfill):
    original_id = seed_alias(entities)
    florida = resolve_or_create_entity(entities, "Example  Holdings LLC", entity_type="llc", jurisdiction="Florida", ein="22-2222222", backfill=backfill)
    assert florida.entity_id != original_id
    assert tuple(entities.execute("SELECT jurisdiction,ein FROM entities WHERE id=?", (florida.entity_id,)).fetchone()) == ("Florida", "22-2222222")
    assert tuple(entities.execute("SELECT jurisdiction,ein FROM entities WHERE id=?", (original_id,)).fetchone()) == ("Delaware", "11-1111111")


def test_alias_ein_guard_applies_even_without_jurisdiction(entities):
    original_id = seed_alias(entities)
    separate = resolve_or_create_entity(entities, "Example  Holdings LLC", entity_type="llc", ein="22-2222222")
    assert separate.entity_id != original_id


def test_exact_identity_conflict_requires_review(entities):
    original_id = seed_alias(entities)
    with pytest.raises(EntityResolutionAmbiguity, match="conflicts"):
        resolve_or_create_entity(entities, "Example Holdings LLC", entity_type="llc", jurisdiction="Delaware", ein="22-2222222")
    assert entities.execute("SELECT ein FROM entities WHERE id=?", (original_id,)).fetchone()[0] == "11-1111111"


def test_compatible_ein_punctuation_still_resolves_alias(entities):
    original_id = seed_alias(entities)
    match = resolve_or_create_entity(entities, "Example  Holdings LLC", entity_type="llc", jurisdiction="Delaware", ein="111111111")
    assert match.entity_id == original_id and match.action == "alias"


def test_person_alias_cannot_swallow_an_organization(entities):
    person = resolve_or_create_entity(entities, "Alex Example", entity_type="person")
    entities.execute("INSERT INTO name_aliases(canonical_name,alias,alias_type,entity_id) VALUES ('Alex Example','Example Group','person_variant',?)", (person.entity_id,))
    organization = resolve_or_create_entity(entities, "Example Group", entity_type="corporation")
    assert organization.entity_id != person.entity_id
    assert entities.execute("SELECT entity_type FROM entities WHERE id=?", (organization.entity_id,)).fetchone()[0] == "corporation"


# ── Numbers, years, Roman numerals, ordinals and Jr/Sr ──────────────────────


def fuzzy_score(name_a, name_b):
    return fuzz.token_sort_ratio(normalize_entity_name(name_a), normalize_entity_name(name_b))


def insert_entity(db, name):
    return db.execute("INSERT INTO entities (name, entity_type) VALUES (?, 'unknown')", (name,)).lastrowid


def alias_count(db):
    return db.execute("SELECT COUNT(*) FROM name_aliases").fetchone()[0]


@pytest.mark.parametrize(("name_a", "name_b"), [
    pytest.param("Valar Global Fund II LP", "Valar Global Fund III LP", id="roman"),
    pytest.param("Example Fund IV", "Example Fund VI", id="roman-reordered-letters"),
    pytest.param("Example Growth Opportunities Fund", "Example Growth Opportunities Fund V", id="roman-five"),
    pytest.param("Gratitude America 2017 disclosure", "Gratitude America 2019 disclosure", id="year"),
    pytest.param("Jane Doe No. 4", "Jane Doe No. 14", id="number"),
    pytest.param("Trust dated August 30, 1994", "Trust dated August 31, 1994", id="day-of-month"),
    pytest.param("Trust dated 3/4/2005", "Trust dated 4/3/2005", id="swapped-date-parts"),
    pytest.param("First Amended Agreement", "Second Amended Agreement", id="ordinal-word"),
    pytest.param("1st Amended Agreement", "2nd Amended Agreement", id="numeric-ordinal"),
    pytest.param("Robert Example Jr", "Robert Example Sr", id="generational"),
    pytest.param("Example Fund III", "Example Fund", id="numeral-on-one-side"),
])
def test_designator_disagreement_is_detected(name_a, name_b):
    assert distinguishing_tokens_differ(name_a, name_b)


@pytest.mark.parametrize(("name_a", "name_b"), [
    pytest.param(
        "International Charitable Interests III, dated August 30, 1994",
        "International Charitable Interests III dated August 30 1994",
        id="punctuation",
    ),
    pytest.param("Example Fund III Inc.", "Example Fund III Inc", id="inc-period"),
    pytest.param("Smith & Jones Trust II", "Smith and Jones Trust II", id="ampersand"),
    pytest.param("The Example Trust II", "Example Trust II", id="leading-the"),
    pytest.param("Trust dated 08/30/1994", "Trust dated 8/30/1994", id="leading-zero"),
    pytest.param("Trust dated 08-30-1994", "Trust dated 8/30/1994", id="date-separator"),
    pytest.param("Doe v. Example Holdings", "Doe vs. Example Holdings", id="versus"),
    pytest.param("Doe versus Example Holdings", "Doe v. Example Holdings", id="versus-spelled-out"),
    pytest.param("Example Fund-II", "EXAMPLE FUND II", id="hyphen-and-case"),
    pytest.param("University of Hawai'i Foundation", "University of Hawaii Foundation", id="apostrophe-in-word"),
    pytest.param("Partnership on A.I.", "Partnership on AI", id="dotted-initialism"),
    pytest.param("Series A-1 Preferred", "Series A1 Preferred", id="hyphen-in-designator"),
])
def test_harmless_spelling_differences_are_not_designator_disagreements(name_a, name_b):
    assert not distinguishing_tokens_differ(name_a, name_b)


@pytest.mark.parametrize(("existing", "incoming"), [
    pytest.param("International Charitable Interests II", "International Charitable Interests III", id="ici"),
    pytest.param(
        "International Charitable Interests II dated August 30, 1994",
        "International Charitable Interests III dated August 30, 1994",
        id="ici-dated",
    ),
    pytest.param("Valar Global Fund III LP", "Valar Global Fund II LP", id="valar"),
    pytest.param(
        "Gratitude America 2017 donor-side IPI disclosure",
        "Gratitude America 2019 donor-side IPI disclosure",
        id="gratitude-year",
    ),
    pytest.param("Jane Doe No. 4 v. Example Defendant", "Jane Doe No. 14 v. Example Defendant", id="jane-doe"),
    pytest.param(
        "Example Capital Growth Opportunities Fund", "Example Capital Growth Opportunities Fund V", id="fund-v"
    ),
    pytest.param(
        "Example Family Trust II under Agreement dated 3/4/2005 for the Benefit of Descendants",
        "Example Family Trust II under Agreement dated 4/3/2005 for the Benefit of Descendants",
        id="swapped-date-parts",
    ),
])
def test_series_members_resolve_to_separate_entities_without_alias(entities, existing, incoming):
    # Each pair clears the auto-match threshold, so only the designator guard keeps it apart.
    assert fuzzy_score(existing, incoming) >= DEFAULT_MATCH_THRESHOLD
    seeded = resolve_or_create_entity(entities, existing)

    resolved = resolve_or_create_entity(entities, incoming)

    assert resolved.action == "created"
    assert resolved.entity_id != seeded.entity_id
    assert alias_count(entities) == 0


@pytest.mark.parametrize(("existing", "incoming"), [
    pytest.param(
        "International Charitable Interests III, dated August 30, 1994",
        "International Charitable Interests III dated August 30 1994",
        id="punctuation",
    ),
    pytest.param("Valar Global Fund III Inc.", "Valar Global Fund III Inc", id="inc-period"),
    # token_sort_ratio clears 97 for "&" vs "and", or a dropped "The", only on long names.
    pytest.param(
        "Smith & Jones Family Charitable Lead Annuity Trust II under Agreement dated August 30, 1994 "
        "for the Benefit of Descendants",
        "Smith and Jones Family Charitable Lead Annuity Trust II under Agreement dated August 30, 1994 "
        "for the Benefit of Descendants",
        id="ampersand",
    ),
    pytest.param(
        "The Smith Family Charitable Lead Annuity Trust II under Agreement dated August 30, 1994",
        "Smith Family Charitable Lead Annuity Trust II under Agreement dated August 30, 1994",
        id="leading-the",
    ),
    pytest.param("Doe v. Example Holdings", "Doe vs. Example Holdings", id="versus"),
    pytest.param("University of Hawai'i Foundation", "University of Hawaii Foundation", id="apostrophe-in-word"),
    pytest.param(
        "Example Holdings Series A-1 Preferred", "Example Holdings Series A1 Preferred", id="hyphen-in-designator"
    ),
])
def test_harmless_variants_of_numbered_names_still_match(entities, existing, incoming):
    seeded = resolve_or_create_entity(entities, existing)

    resolved = resolve_or_create_entity(entities, incoming)

    assert resolved.action == "fuzzy"
    assert resolved.entity_id == seeded.entity_id
    alias = entities.execute("SELECT entity_id FROM name_aliases WHERE alias = ?", (incoming,)).fetchone()
    assert alias is not None and alias["entity_id"] == seeded.entity_id


def test_fuzzy_match_falls_through_past_rejected_series_members(entities):
    label = "Example Family Foundation {} donor-side IPI disclosure worksheet"
    incoming = label.format(2019)
    earlier_years = [label.format(year) for year in range(2013, 2019)]
    same_year_variant = "Example Family Foundation 2019 donor-side IPIs disclosures worksheets"
    # Every earlier year outscores the same-year variant, which still clears the threshold.
    assert DEFAULT_MATCH_THRESHOLD <= fuzzy_score(incoming, same_year_variant) < min(
        fuzzy_score(incoming, name) for name in earlier_years
    )
    for name in earlier_years:
        insert_entity(entities, name)
    variant_id = insert_entity(entities, same_year_variant)

    resolved = resolve_or_create_entity(entities, incoming)

    assert resolved.action == "fuzzy"
    assert resolved.entity_id == variant_id


def test_duplicate_scan_does_not_offer_series_members_as_merge_candidates(entities, tmp_path, monkeypatch):
    for name in (
        "Valar Global Fund II LP",
        "Valar Global Fund III LP",
        "Northwind Trading Partners",
        "Northwind Trading Partner",
    ):
        insert_entity(entities, name)
    entities.commit()
    report = tmp_path / "scan.json"
    monkeypatch.setattr(entity_resolution, "DB_PATH", lead_tracker.DB_PATH)
    monkeypatch.setattr(sys, "argv", ["entity_resolution.py", "scan", "--output", str(report)])

    entity_resolution.main()

    pairs = {
        frozenset((candidate["entity_a_name"], candidate["entity_b_name"]))
        for candidate in json.loads(report.read_text())["candidates"]
    }
    assert frozenset(("Northwind Trading Partners", "Northwind Trading Partner")) in pairs
    assert frozenset(("Valar Global Fund II LP", "Valar Global Fund III LP")) not in pairs

# OGE 278e value bands in `disclosure_assets`: defect, impact and correction plan

Date: 2026-12-02. Branch `codex/oge-value-bands-fix`, local and not pushed:
importer fix `2dfcfe85` (with `bff46b27` and `7280cd24`), repair script
`5b075107`, and review fixes in a later commit. Counts about the live database
were read before the repair through `file:...?mode=ro&immutable=1`.

**Update, 2026-12-02: steps 1 and 2 have been applied to the live
`investigation.db`** with the user's go-ahead: the bands were repaired at 16:45
UTC and the 130 findings were corrected, disputed or retracted at 21:03 UTC
(see "Step 1: applied" and "Step 2: applied" below). Step 3 has not been done.

## Summary

- `tools/ingest_propublica_disclosures.py` decoded ProPublica's numeric
  `value_category_id` with a table that assumed the codes run in band order.
  They do not. Code 9 is $250,001-$500,000 (stored as $5,000,001-$25,000,000),
  code 5 is $15,001-$50,000 (stored as $100,001-$250,000), and code 12 means the
  filing shows no value (stored as $100,000,001-$250,000,000).
- **62,266 of 135,150 asset rows (46.1%) carry a wrong band, across 1,435 of the
  1,472 filers.** 19,217 of those are rows the filing gives no value (salaries,
  parent accounts, "value not readily ascertainable" items, and $10,001-$15,000
  liabilities, which ProPublica also codes 12) shown as $100,000,001-$250,000,000,
  a band that does not exist on Form 278e. 1,389 filers have at least one.
- The same table fed the tool's `appointee` command, so agents reading its
  output got the same wrong values as agents reading the database.
- Not affected: `financial_disclosures.net_worth_low/high` (ProPublica's own
  totals), `disclosure_positions`, `disclosure_documents`.
- **130 findings quote or build on the wrong values**: 129 in `tech-right`,
  created 2026-03-05/06, plus one in `parlatore` that cites one of them. 102 are
  `direct_quote` and 11 carry confidence `confirmed`. Before step 2 all were
  `unverified` and none had a dispute or correction. One more (#4703) is unsure.
  The list is in `affected_findings.md`.
- Recommended order:
  1. Run the tested in-place repair (seconds, exact, backed up). Done.
  2. Correct or dispute the 130 findings. Done: 11 corrected in place, 8
     retracted, 111 disputed, and 9 replacement findings (#16778-#16786) that
     quote the filings.
  3. Decide separately whether to refresh from ProPublica. Not done.

## Cause and evidence

ProPublica's codes come from its own lookup table. The correct meaning of each
code was established three independent ways:

1. **ProPublica's front end.** The site's app bundle carries the label table and
   the low/high functions it uses to render values and compute net worth
   (read 2026-12-02). The fixed importer copies them.
2. **The filings.** The OGE 278e PDFs behind the reported cases, fetched from
   DocumentCloud, match the corrected decoding on every row checked: McCord
   (26495196), Fitzhugh (26495598), MacDermott (26495861), Allende nominee report
   (26101969) and Arata (26101293, 28684656). These responses are the test fixtures.
3. **ProPublica's own text.** Liability rows repeat their amount in a metadata
   string ("type: Mortgage on Personal Residence, amount: $500,001 - $1,000,000,
   ..."). In ProPublica's data refetched on 2026-12-02 (1,462 of the 1,472 filers; 10
   slugs now return 404), all 2,420 liability rows whose code carries a band (744
   filers) state exactly the decoded label. They cover every code the old table
   got wrong except 12-14, and none contradicts it. ProPublica codes
   $10,001-$15,000 liabilities as 12, a band its value table lacks.

| Code | Old importer stored | Filing shows | Rows | Filers | Status |
|---:|---|---|---:|---:|---|
| 1 | $0 - $1,000 | None (or less than $1,001) | 13,310 | 572 | correct |
| 2 | $1,001 - $15,000 | $1,001 - $15,000 | 48,505 | 1,305 | correct |
| 3 | $15,001 - $50,000 | $50,001 - $100,000 | 8,419 | 958 | understated |
| 4 | $50,001 - $100,000 | $100,001 - $250,000 | 7,380 | 846 | understated |
| 5 | $100,001 - $250,000 | $15,001 - $50,000 | 19,440 | 1,253 | overstated |
| 6 | $250,001 - $500,000 | $500,001 - $1,000,000 | 2,493 | 483 | understated |
| 7 | $500,001 - $1,000,000 | $25,000,001 - $50,000,000 | 155 | 37 | understated about 50x |
| 8 | $1,000,001 - $5,000,000 | $1,000,001 - $5,000,000 | 2,523 | 303 | correct |
| 9 | $5,000,001 - $25,000,000 | $250,001 - $500,000 | 3,874 | 646 | overstated about 20x |
| 10 | $25,000,001 - $50,000,000 | Over $1,000,000 | 303 | 51 | floor raised from $1M to $25M |
| 11 | $50,000,001 - $100,000,000 | Over $50,000,000 | 189 | 34 | upper bound invented |
| 12 | $100,000,001 - $250,000,000 | no value | 19,217 | 1,389 | invented |
| 13, 14 | (not in old table: no band) | $15,001 - $25,000; $25,001 - $50,000 | see below | | missing |
| 15 | $250,000,001 - $500,000,000 | $5,000,001 - $25,000,000 | 796 | 108 | overstated about 20x |

8,546 rows have no band. Nearly all are employment agreements (part 3),
compensation sources (part 4) and gifts (part 9), which carry no value code.
Codes 13 and 14 ($15,001-$25,000 and $25,001-$50,000), which the old table
lacked, occur only in Donald Trump's annual reports: 11 rows in today's
ProPublica data, and at most 4 of the March no-band rows. Their labels come from
ProPublica's table alone; the reports' text layer is poor OCR and they were not
confirmed against the PDFs.

### Other import defects, fixed in the same commit

- Every non-position row went into `disclosure_assets` without its Form 278e
  part, so liabilities, agreements, compensation sources, transactions and gifts
  look like holdings. McCord's mortgage, for example, sits there as a
  "$250,001 - $500,000" row named "Navy Federal Credit Union" (the filing says a
  $500,001 - $1,000,000 mortgage). Justin Overbaugh's six "defense holdings" at
  "$100,001 - $250,000" each are sales on his 278-T of 2025-09-24, each
  $15,001 - $50,000 (DocumentCloud 26495382); his nominee report lists none of
  them. Matching the March rows to today's
  ProPublica data by line and description, about 6,874 of them are transactions
  (part 7) and 2,099 are liabilities (part 8), all carrying bands. Another 1,815
  are agreements, 5,127 compensation sources and 20 gifts. 2,835 rows matched more
  than one part and 5,763 no longer appear.
- No document id per row. ProPublica's appointee pages now merge several reports
  per filer (nominee, annual, 278-T), so a re-import without one mixes reports.
- Agreement text, liability terms and endnotes were dropped.
- A re-ingest overwrote `profile_id` with whatever profile was active.
- The importer ignored `ITHILDIN_DB_PATH`, so it could not be pointed at a copy.

The fixed importer stores `value_category_id`, `value_label`, `oge_part`,
`doc_id`, `metadata` and `endnote` (existing tables gain the columns in place),
keeps an appointee's profile on re-ingest, honours `ITHILDIN_DB_PATH`, and warns
on an unknown code or on liability amount text that contradicts the decoded band.

## Before and after: sample

| Filer | Line | Asset | Code | Stored | Filing |
|---|---|---|---:|---|---|
| Antoine McCord | 1 | Anduril Industries, stock options (value not readily ascertainable) | 9 | $5,000,001 - $25,000,000 | $250,001 - $500,000 |
| Antoine McCord | 3 | Anduril Industries (Defense Technology) [salary $499,793] | 12 | $100,000,001 - $250,000,000 | no value |
| Pedro Allende | 1 | Amazon.com, Inc. (AMZN) | 9 | $5,000,001 - $25,000,000 | $250,001 - $500,000 |
| Colin MacDermott | 1 | Deloitte, cash balance pension plan | 5 | $100,001 - $250,000 | $15,001 - $50,000 |
| Peter Fitzhugh | 9 | Palantir Technologies Inc. Class A Common Stock (PLTR) | 4 | $50,001 - $100,000 | $100,001 - $250,000 |
| Peter Fitzhugh | 1 | Amazon.com, Inc. (AMZN) | 3 | $15,001 - $50,000 | $50,001 - $100,000 |
| Clark Minor | 4 | Palantir Technologies, 401(k) | 12 | $100,000,001 - $250,000,000 | no value |
| Justin P. Overbaugh | 3 | PALANTIR TECHNOLOGIES INC CL A | 5 | $100,001 - $250,000 | $15,001 - $50,000 |
| Samuel Corcos | 3 | Levels Health Inc. (Health technology) | 7 | $500,001 - $1,000,000 | $25,000,001 - $50,000,000 |
| Emil George Michael | 161.1 | Belgard Capital Fund LLC | 7 | $500,001 - $1,000,000 | $25,000,001 - $50,000,000 |
| Emil George Michael | 164.1 | Uber Technologies, Inc. (UBER) | 15 | $250,000,001 - $500,000,000 | $5,000,001 - $25,000,000 |
| Emil George Michael | 177.1 | Uber Technologies, Inc. (UBER) | 11 | $50,000,001 - $100,000,000 | Over $50,000,000 |

## Findings that quote the wrong values

A read-only audit of `findings` and `finding_evidence` (all 16,723 findings)
covered several things:

- every dollar expression, in each format agents used ("$5-25M", "$100M-250M",
  "up to $250M range", "umbrella tier", sums, and text damaged by the earlier
  currency-stripping defect);
- findings that cite the disclosures or name a filer;
- findings that cite an affected finding.

Each quoted value was tied to the named filer's row and compared with both the
stored band and the filing band. Full table: `affected_findings.md`.

- **130 affected, 1 unsure.** By profile: 129 `tech-right` and 1 `parlatore`
  (#11054, which relies on #5252).
- **By claim type:** 102 `direct_quote`, 13 `synthesis`, 12 `paraphrase`,
  3 `inference`. By confidence: 109 high, 11 confirmed, 9 medium, 1 low.
- **Confirmed** (all also `direct_quote`): #5870 (Clark Minor) and ten Kenneth
  Howery findings (#5623, #5627, #5628, #5629, #5633, #5638, #5653, #5656, #5657,
  #5675).
- **Provenance:** all are `unverified` and `unchecked`, and none has a dispute,
  correction or relation. Their 166 evidence rows all have an empty
  `source_quote`.
- **Damaged text:** 10 have currency-stripped text (#5213, #5214, #5215, #5216,
  #5225, #5227, #5229, #5232, #5236, #11054).
- **Built on other affected findings:** #5239, #5290, #5291, #5420, #5656,
  #5657, #5675, #11054.

Claims whose substance, not just a number, falls with the corrected bands:

- **#5211**: Antoine McCord "holds $100M-$250M in Anduril Industries stock",
  options "$5M-$25M"; "holdings dwarf all other DHS appointee defense tech
  holdings combined". The $100M-$250M rows are his salary and his 401(k)
  account, which carry no value. The options are $250,001-$500,000 and the RSUs
  $15,001-$50,000.
- **#5220, #5239**: Justin Overbaugh "holds $600K-$1.5M across 6 defense
  contractors". They are 2025-09-24 sales of $15,001-$50,000 each.
- **#5235, #5290, #5291**: Energy Secretary Chris Wright "holds $1.2B-$2.95B in
  fossil fuel assets". ProPublica's net worth for him is $71.1M-$129.6M; the sum
  rests on rows such as Liberty Energy stored at $5,000,001-$25,000,000 (filing:
  $250,001-$500,000).
- **#5623, #5629, #5656, #5657, #5675**: Kenneth Howery's "$500M-1B" Bitcoin,
  "$1.5B-3.5B+" Bank of America liabilities and "extreme leverage". Each
  $250M-$500M row is $5,000,001-$25,000,000 in the filing.
- **#5212**: Joseph Alm "$100M-$250M in Tesla stock". In the filing, Tesla RSUs
  are $500,001-$1,000,000 and the 401(k) $250,001-$500,000.
- **#5276, #5993**: syntheses saying appointees "retain stock holdings exceeding
  $100M" and that DOGE operatives "hold estimated $250M+".

Corrections checked against the PDFs:

| Finding | Quoted | Filing (DocumentCloud id) |
|---|---|---|
| #5211 McCord | Anduril $100M-$250M; options $5M-$25M; RSUs $100K-$250K | salary and 401(k) parent: no value; options $250,001-$500,000; RSUs $15,001-$50,000 (26495196) |
| #5212 Alm | Tesla $100M-$250M; 401(k) and RSUs $5M-$25M | Tesla RSUs $500,001-$1,000,000; 401(k) $250,001-$500,000; salary and parent: no value (26495395) |
| #5217 Obadal | Anduril $10M-$50M; each RSU line $5M-$25M | vested and unvested RSUs $250,001-$500,000 each (25971920) |
| #5220 Overbaugh | six defense stocks held at $100K-$250K each | all six are sales on 2025-09-24 (278-T), $15,001-$50,000 each; not holdings (26495382) |
| #5870, #5944 Minor | Palantir 401(k) and salary $100M-$250M; FID 500 Index $250K-$500K | 401(k) parent and salary: no value; FID 500 Index $500,001-$1,000,000; PLTR $1,000,001-$5,000,000 correct (26101964) |

The audit also found that findings taken from PDFs or news agree with the
filings: Stephen Miller's Palantir $100,001-$250,000 (#4627, #4775), Emil
Michael (#6991-#6999), Phelan (#16599) and Trump/GEO (#12514-#12516).

Blind spots: only `findings` and `finding_evidence` were searched. Leads, lead
notes, reports, dossiers and published content may repeat these values; values
written in words, and bands stripped down to "K-K", can be missed.

## Correction plan (steps 1 and 2 applied; step 3 not done)

### Step 1: applied 2026-12-02

- **Pre-checks.** No process had the database open (`lsof`), no worker process
  was running, and worker heartbeats were last seen in March, so the queue was not
  paused. The read-only dry run on the live file matched the counts below exactly.
- **Run.** `--apply` relabelled 126,604 rows and corrected 62,266 bands across
  1,435 filers. The write lock was held 1.43 s, and 124,343 audit rows went into
  `corrections` (16:45:47-16:45:49 UTC).
- **Verified afterwards:**
  - 0 legacy rows left, and a second dry run finds nothing.
  - Row counts are unchanged (135,150 assets, 16,723 findings).
  - The five reported cases read as in the "Filing" column.
  - `PRAGMA quick_check` is ok on the live file and the backup.
  - The file is now 337 MB.
- **Backup.**
  `~/ithildin-snapshots/investigation-20261202-pre-band-repair.db` (290,537,472
  bytes; sha256 `9634d966b6d94970e242500573b59a53de1dd76cebf7497a26e94e267b32afc2`,
  recorded beside it). It holds the pre-repair values; for example, McCord's
  options are still stored there as $5,000,001-$25,000,000.

The plan as written before the run:

Why it is exact: the old table gave each code its own stored pair, so every row
with a band maps back to one code. ProPublica's codes have not moved since the March
import: of the March rows that still appear in its data (refetched for all 1,472
filers on 2026-12-02), 120,671 carry the same code today and 12 differ. All 12 are
single-row edits by ProPublica (for example Frank Bisignano's Fiserv lines), not a
renumbering.

```bash
uv run python scripts/repair_disclosure_value_bands.py --db /Users/travcole/projects/osint-research/investigation.db
```

```bash
uv run python scripts/repair_disclosure_value_bands.py --db /Users/travcole/projects/osint-research/investigation.db --apply --backup ~/ithildin-snapshots/investigation.db.pre-band-repair-20261202
```

Before applying, pause the worker queue (`uv run python scripts/queue_tools.py
pause`) and make sure no interactive session is writing. Then run the dry run
again: the counts here were read with `immutable=1` while the WAL file was empty,
and the script's own read-only dry run is the authoritative count.

`--apply` refuses without a `corrections` table or if the backup path exists. It
copies the database to the backup path first, before taking the write lock. Then
in one transaction it re-plans, re-decodes the 126,604 rows that have a band,
fills `value_category_id` and `value_label`, and logs every changed column in
`corrections` (`table_name='disclosure_assets'`, `correction_type='factual_error'`,
a reason naming the code and the filing band, and
`corrected_by='repair_disclosure_value_bands'`).

Rehearsed twice on copies of today's database:
- 62,266 bands changed across 1,435 filers; nothing unrecognised;
  `PRAGMA quick_check` ok.
- The write lock was held 1.5 s. Other tools wait 5 s for the lock before
  failing, which is why the queue should be paused anyway.
- A second run changes nothing.

Trade-off to decide: the per-column log adds 124,343 rows to `corrections`
(14,447 today). The file grew from 290 MB to 337 MB, mostly from those rows, and
`findings_tracker.py stats` will show the larger total. The backup, the script
and the stored `value_category_id` already make the change reproducible, so a
single summary entry would also be defensible. The script currently logs per
column.

Until this branch is merged, other checkouts still run the old importer, and an
`ingest` from one of them writes old-table bands again. After merging, run the
dry run once more and expect 0 rows.

What step 1 does not do: legacy rows keep NULL `oge_part`, `doc_id`, `metadata`
and `endnote`, so liabilities and 278-T transactions stay indistinguishable from
holdings until step 3. Codes 13 and 14 stay without a band, and the 12 rows
ProPublica has since edited keep their March code.

Checks after applying:

```bash
sqlite3 /Users/travcole/projects/osint-research/investigation.db "SELECT COUNT(*) FROM disclosure_assets WHERE value_category_id IS NULL AND value_low IS NOT NULL;"
```

(expect 0), and the five reported cases above read as in the "Filing" column.
To undo, the backup is a complete copy. Each changed row can also be reversed
from `corrections` and `value_category_id` without discarding other sessions'
later writes.

### Step 2: applied 2026-12-02

- **Method.** The changes went in as a batch through the tracker's own
  functions (`add_finding`, `update_finding`, `retract_finding`,
  `dispute_finding`, `relate_findings`), with
  `corrected_by='claude:oge-value-bands-fix'`. The replacement findings carry
  `agent_run_id='oge-value-bands-fix-2026-12-02'`. The batch was rehearsed on a
  full copy, including a second run that changed nothing, and applied to the
  live file at 21:02-21:03 UTC.
- **Why most findings are disputed rather than corrected.** `correct`
  re-validates the whole record. It accepted 12 of the 130 and refused 118 for
  defects in the records' own provenance:
  - 83 carry the unsupported source token `propublica`;
  - 30 are `direct_quote` with no source quote;
  - 5 cite local files that do not exist, or a URL stored as a file.

  Repairing that provenance would mean changing two fields at once (claim type
  and sources), which `correct` cannot do. The refused findings were therefore
  disputed with the filing bands in the reason, as the plan allowed.
- **Outcome:**

  | Action | Count | Findings |
  |---|---:|---|
  | Corrected in place (summary or detail) | 11 | #5641, #5654, #5690, #5760, #5769, #5773, #5949, #5952, #5958, #5962, #5967 |
  | Retracted | 8 | #5211, #5220, #5235, #5239, #5290, #5629, #5653, #5993 |
  | Disputed | 111 | the other 111 in `affected_findings.md` |
  | Replacement findings | 9 | #16778-#16786 |

- **Replacement findings.** Each one quotes the filing PDF on DocumentCloud
  through a page-anchored URL, and every quote was checked against
  DocumentCloud's text layer. All are `direct_quote`, confidence `confirmed`,
  status `unverified`, profile `tech-right`.

  | New | Filer | DocumentCloud | Relation |
  |---|---|---|---|
  | #16778 | McCord | 26495196 | supersedes #5211 |
  | #16779 | Obadal | 25971920 | supersedes #5217; contradicts #5237 |
  | #16780 | Overbaugh | 26495382 (278-T) | supersedes #5220, #5225 |
  | #16781 | Minor | 26101964 | supersedes #5870; contradicts #5215, #5238, #5944 |
  | #16782 | Alm | 26495395 | supersedes #5212; contradicts #5730 |
  | #16783 | Cao | 25971548 | supersedes #5222; contradicts #5252, #11054 |
  | #16784 | Brazell | 26101885 | contradicts #5261, #5420 |
  | #16785 | Howery | 25971902 | contradicts #5623, #5626, #5627, #5656, #5657 |
  | #16786 | Wright | 25971298 | supersedes #5235; contradicts #5290, #5291 |

- **Dependencies recorded:** 19 `depends_on` relations.
  - #5239 depends on #5217, #5219 and #5220.
  - #5290 depends on #5235, #5240, #5242, #5251, #5257, #5269 and #5278.
  - #5291 depends on #5235 and #5290.
  - #5420 depends on #5261.
  - #5656 depends on #5623 and #5627.
  - #5657 depends on #5623 and #5626.
  - #5675 depends on #5627.
  - #11054 depends on #5252.
- **Changes from the plan below:**
  - #5276 and #5291 were disputed, not retracted. Most of each (the
    revolving-door counts; the Thiel-network and still-employed patterns) does
    not depend on the bands. One sentence in each does.
  - A ninth replacement, #16786, was added for Wright. His filing values his
    Liberty Energy stock at over $50,000,000 (line 6). Retracting the
    "$1.2B-$2.95B" total without a replacement would have lost a real conflict.
  - Derived findings point to the findings they were built on with
    `depends_on`. Their `contradicts` relation comes from a replacement finding,
    except for #5675: no replacement addresses its crypto total.
- **What the filings changed beyond the numbers:**
  - Overbaugh's six "defense holdings" are 278-T sales on 09/24/2025. His
    nominee report does not list them.
  - Brazell's SAIC line is salary and bonus. Her SAIC arrangement says the
    accrued dividends are below the Part 2 reporting threshold.
  - Howery's Bitcoin and SpaceX lines and Wright's Liberty Energy line include
    the open-ended "Over $50,000,000" band. The filings therefore set floors but
    no ceilings: about $90 million across Howery's five Bitcoin lines, more than
    $100 million across his two SpaceX lines.
  - Cao's CACI items are higher in the filing than the findings said.
- **Side effect:** editing #5654 and #5690 triggered the tracker's cap for
  `synthesis`, which lowered their confidence from high to medium. Both changes
  are logged as `refinement` corrections.
- **Writes:**
  - 132 rows in `corrections`: 11 field corrections, 2 confidence caps, 8
    retractions and 111 disputes.
  - 43 rows in `finding_relations`.
  - 9 findings with 19 evidence rows.
  - No connection or lead note was touched: none of the retracted findings has
    a connection or a lead.
- **Verified afterwards:**
  - Every finding is in its intended state.
  - The corrected text no longer holds the old values.
  - No `{R-...}` placeholder is left in any reason.
  - `PRAGMA quick_check` is ok.
  - Findings: 16,770 (max id 16,786). Statuses: 171 disputed, 313 retracted.
- **Backup** taken immediately before:
  `~/ithildin-snapshots/investigation-20261202-pre-findings-fix.db` (338,493,440
  bytes; sha256 `9271c692884933b6896a7e7d848cbae0f2310779019d607e8a8cc699d30ffd15`,
  recorded beside it). Each change can also be reversed from `corrections`.
- **Not done:**
  - The 119 retracted or disputed findings keep their original text, flagged by
    their status. Correcting that text in place would first need their
    provenance repaired (claim type and source token in one step), which the
    tracker cannot do.
  - #4703 (unsure) was left alone.

The plan as written before the run:

- **Default per finding:** `uv run python tools/findings_tracker.py correct <id>
  --field summary|detail --value '<text with the filing band>' --reason '<code,
  filing band, DocumentCloud id, line>' --correction-type factual_error`.
  - `correct` will probably refuse most of them. It re-validates the whole
    record, and these 130 have no source quotes although 102 are `direct_quote`.
    It refused legacy findings with that defect in November; not re-tested here.
  - In that case use `dispute <id> --reason '<what is wrong and the filing
    band>'`.
  - Where the corrected statement is still worth keeping, file a replacement
    finding with the PDF as evidence and an exact quote, then
    `relate <new> <old> --type supersedes`.
- **Retract, don't edit,** where the claim itself rests on the wrong value:
  #5211, #5220, #5235, #5239, #5276, #5290, #5291, #5629, #5653, #5993.
- **Derived findings** (#5420, #5656, #5657, #5675, #11054): dispute with
  `--contradicted-by` pointing at the corrected finding.
- **Shell quoting:** write currency text in single quotes or through a JSON
  driver calling the `tools.findings_tracker` functions. zsh expands `$` inside
  double quotes; that is how 10 of these findings were damaged in the first
  place.
- **Batching:** 130 findings is a batch job. Dry-run the batch, then apply it in
  one approved pass.

### Step 3, optional and separate: refresh from ProPublica

`ingest-all --force` with the fixed importer re-fetches every appointee (about
25 minutes at one request per second) and adds part, document, metadata and
endnote. It is a data refresh, not only a fix, because ProPublica's data has
changed since the March import: 5,763 March rows no longer
appear; document ids were renumbered (Allende's nominee report was 55, now 68);
rows identical across reports are listed once, under the latest report
(Allende's Amazon line now appears only under his 2026 annual report); new
reports add rows (today's pages hold about 211,600 non-position rows for these
filers against 135,150 imported); and 10 slugs return 404 (`ingest-all` skips
them, so their March rows stay and only step 1 corrects them). Back up first and
point it at a copy before the live file:

```bash
sqlite3 "file:/path/to/copy/investigation.db?mode=ro" "SELECT slug FROM financial_disclosures ORDER BY id;" > slugs.txt
```

```bash
ITHILDIN_DB_PATH=/path/to/copy/investigation.db uv run python tools/ingest_propublica_disclosures.py ingest-all slugs.txt --force
```

Nothing references `disclosure_assets.id` (checked `finding_evidence`,
`connection_evidence` and finding text), so new row ids are harmless. Step 1's
audit rows would then point at deleted ids; ids are never reused.

The fixed importer keeps each appointee's existing `profile_id` on re-ingest,
including none: all 1,472 are NULL today and stay unscoped, whatever profile is
active. That is deliberate, so a refresh never re-scopes the data. If you would
rather let unscoped rows take the active profile, the upsert can use
`COALESCE(financial_disclosures.profile_id, excluded.profile_id)` instead.

## Verification

- 48 tests (`tests/test_ingest_propublica_disclosures.py`: 40,
  `tests/test_repair_disclosure_value_bands.py`: 8) on five real ProPublica
  responses whose bands were read from the PDFs. With the old table restored,
  32 of the 40 importer tests fail.
- Repair rehearsed on a full copy of the live database (above).
- Full suite run on `2dfcfe85`: 6,549 passed, 269 skipped (opt-in live-data
  tests), 0 failed. The later commits add the repair script and touch only
  the importer's display, amount comparison and column migration. Nothing else
  imports either file, and the 48 targeted tests pass on the final tree.
- An independent code review found no way the repair could corrupt or partly
  update the database. It checked atomicity, the backup with an unflushed WAL
  and open readers, the guards, and idempotence on WAL-mode copies. Its points
  are fixed: the backup moved before the write lock, the repair refuses without
  `corrections`, a column added concurrently is tolerated, and `ingest-all` now
  counts its warnings. It also confirmed codes 7, 11 and 15 against ProPublica's
  rendered pages.
- Not tested: the read-only `stats` path (it calls ProPublica first) and
  `ITHILDIN_DB_PATH` handling.

## Follow-ups not done here

- Income bands: ProPublica's `income_category_id` is still not stored (only exact
  income amounts are). Its decoding table is in the same bundle.
- Liabilities of $10,001 - $15,000 arrive as code 12; their amount survives only
  in the stored metadata text.
- The findings audit did not search leads, lead notes, reports, dossiers or
  published content; the same wrong values may sit there.
- The 118 findings that `correct` refused keep their wrong text under a dispute
  or retraction. Their text could be corrected in place only after a provenance
  repair, which needs changing claim type and source token together. The
  tracker cannot do that today; it would take a tracker change or audited
  direct SQL.
- Wright's other energy holdings were not restated: #16786 covers his Liberty
  Energy lines only. A fresh tally from the repaired `disclosure_assets` rows
  would replace the retracted totals in #5235 and #5290.

# Report — SPARC4 ingestion test into `dev`, 2026-12-08

Pre-production check: backfill SPARC4 from `/mnt/sparc4/` into schema `dev`
from the last ingested night forward, halting on any error that prevents a
file from being ingested.

## Starting point

The `observation_manager` service last wrote to `dev` on 2026-11-22
(night 20261121) and was no longer running. Disk-vs-DB comparison per night
(`*.fits` under `win_sparc4acs1..4/<night>/`; `acs5` is an empty, unmounted
directory):

| nights | disk | in `dev` before | cause |
|---|---|---|---|
| 20261122, 1126, 1127, 1201, 1207 | 8,486 | 0 | service stopped after 2026-11-22 |
| `20271207` (acs3/acs4 only) | 556 | 0 | **misdated folder** — headers say `DATE-OBS 2026-12-07`; it holds channels 3–4 of night 20261207 |
| 20261113, 1114, 1115 | 8,252 | 0 | insert bug, see Finding 1 |
| 20261010, 1011, 1012 | 5,756 | 0 | no log mentions these nights — service downtime |

`*testes` / `*_tests` / `*TESTES` folders are skipped by design and were not
counted.

## What was run

Each night ran in its own transient unit (`lnapgdb-ingest-sparc4-<night>`,
`MemoryMax=32G`) as
`observation_manager --test --db_schema dev -n 12 --test_images '/mnt/sparc4/win_sparc4acs*/<night>/*.fits'`,
newest first. A driver stopped after any night with non-zero exit, DB count
≠ disk count, or any ERROR/CRITICAL/Traceback line. Logs:
`~/logs/ingest_sparc4_<night>.log`, `~/logs/ingest_sparc4_driver_status.log`.

## Result — no blocking error

| night | disk | rows in `dev` (primary ⋈ sparc4) | ERROR/CRITICAL | wall time |
|---|---|---|---|---|
| 20261207 + 20271207 | 1,067 | 1,067 | 0 | 3m18s |
| 20261201 | 5,980 | 5,980 | 0 | 19m |
| 20261127 | 833 | 833 | 0 | 2m36s |
| 20261126 | 821 | 821 | 0 | 2m36s |
| 20261122 | 341 | 341 | 0 | 1m05s |
| **total** | **9,042** | **9,042** | **0** | |

Integrity over the 9,042 new rows: 0 primary rows without a `sparc4` child,
0 `sparc4` rows without a primary, 0 duplicate `FILENAME`, 0 null `UTDATE`.
12 rows have null `ra_deg` — their RA/DEC/OBJECT cards are blank, which the
validation policy handles as designed.

## Findings

1. **Mixed-instrument batches lose a whole batch (service mode).**
   `observation_manager`'s watch loop collects new files from all
   instruments into one batch; `insertdb.insert_batch` routes the whole batch
   to the child table named by `primary_df['INSTRUME'].iloc[0]`
   (`insertdb.py:155`), and `data_collector` builds `instrument_df` as the
   column union of all records. When Cam1 and SPARC4 files land in the same
   cycle, SPARC4 rows are sent to `dev.sparc4` carrying Cam1-only columns
   (`READMODE`, `READTIME`, `DETECTOR`, `PLATESCL`) and every row fails with
   `UndefinedColumn` — the row-by-row fallback reuses the same columns, so it
   cannot recover. This is how 20261113–15 (8,252 files) were lost on
   2026-11-16 10:08 (`~/logs/observation_manager_20261123_081042.log`).
   `--test_images` runs are immune because they pass one instrument. **This
   blocks a production rollout of service mode**: fix by grouping by
   `INSTRUME` before insert, or by dropping all-null foreign columns per group.
2. **New SPARC4 header keys absent from `sparc4.json`:** `WPPOSSEQ`,
   `SDKVRSN`, `HWSYNC` (plus known `TFOCSTAT`) on all 9,042 files — dropped
   with a WARNING. Not blocking; values are lost until modelled.
3. **`COMMENT = 'Any comment'` placeholder** written into all 9,042 rows (open
   decision 2 in `HANDOFF-model-validation.md`, still open).
4. **Misdated `20271207` folders** on acs3/acs4. Ingested as-is, so
   `raw_path` for those 556 rows contains `/20271207/`; any query that derives
   the night from `raw_path` will misplace them. Worth having the instrument
   team rename the folder before production.

## Not done (outside the requested window)

The interior gaps 20261010–12 and 20261113–15 (14,008 files) were not
ingested. Both can be backfilled with the same procedure; 13–15 Nov is only
safe via `--test_images` until Finding 1 is fixed.

No temporary data was written under `/ssdsto1/data/mnt`.

## Part 2 (same day) — batching fix, gap backfill, daily report

### Batching fix (Finding 1) — uncommitted, `lnapgdb/insertdb.py`

`insert_batch` now resolves the child table per row (`_instrument_table`),
groups rows by instrument, and writes each group with its all-null columns
dropped (`dropna(axis=1, how='all')`), all in one transaction with one id
allocation. `_insert_row_by_row` resolves the table per row the same way.
The return contract `(bool, int)` is unchanged. Dropping all-null columns
stores exactly the same NULLs: `dev.sparc4`/`dev.cam1` have no server
defaults.

Tested live on the exact failing input: one batch of 1,960 SPARC4 + 366 Cam1
frames of 20261113 → 1,960 rows in `sparc4`, 366 in `cam1`, 0 errors. Repeated
with 20261115 (SPARC4 2,368 + Cam1 207), 0 errors.

### Gaps backfilled

| night | files | in `dev` | errors |
|---|---|---|---|
| 20261113 (+ Cam1 366) | 1,960 | 1,960 | 0 |
| 20261114 | 3,924 | 3,924 | 0 |
| 20261115 (+ Cam1 207) | 2,368 | 2,368 | 0 |
| 20261010 | 3,988 | 3,988 | 0 |
| 20261011 | 1,608 | 1,608 | 0 |
| 20261012 | 160 | 160 | 0 |

Every SPARC4 night on disk from 20261005 to 20261207 is now in `dev`
(test folders excluded).

### Keywords pending DXU CCB approval

`WPPOSSEQ`, `SDKVRSN`, `HWSYNC`, `TFOCSTAT`: kept out of the model by
decision of the user (added to the headers without DXU CCB consultation);
ignored with a warning, listed in `config/config.json` →
`reporting.ccb_pending_keywords.sparc4` and reported in their own section.

### Daily SPARC4 ingestion report — uncommitted

- `data_collector.py`: `_IssueRecorder` logger proxy captures each file's
  WARNING/ERROR/CRITICAL messages inside the worker (with `stacklevel` bumped
  so log lines still name the real caller); `normalise_issue()`;
  `DataCollector.last_results`.
- `insertdb.py`: `last_insert_failures` (file, instrument, reason).
- `observation_manager.py`: `record_ingest_issues()` appends
  `~/logs/ingest_issues/<instrument>_<night>.jsonl` (batch summary,
  aggregated warnings, complete rejected/insert-failed records) from both the
  test path and the service loop; never raises.
- `ingest_report.py` (new): disk vs DB (read-only) vs JSONL → `.txt`/`.html`
  (+ `.csv` of missing files) in `~/logs/ingest_reports/`; `--send` e-mails
  via SMTP STARTTLS with `credentials/smtp.json`.
- `deploy/systemd/lnapgdb-sparc4-report.{service,timer}`: daily 16:30.
  **Not installed** — waiting for `credentials/smtp.json` and a test e-mail.

Verified: py_compile; `--help` of both CLIs; report for 20261207 →
"OK: 1067/1067" with the misdated `20271207` folders adopted and flagged; an
end-to-end run (re-ingest of 20261012 with `HOME` redirected to a scratch
dir, every insert failing on the unique `FILENAME`) produced 1 batch, 9
aggregate and 160 insert_failed records with the exact DB reason, and the
report rendered them, the CCB section included. That test consumed 160 ids of
`dev.primary_table_id_seq` and inserted nothing. No e-mail has been sent.

Known limitations: a timer catch-up run (`Persistent=true`) reports
"yesterday" relative to the catch-up day; a misdated folder dated in the past
is not detected; the empty, unmounted `win_sparc4acs5` shows as "no folder"
in every report; the pre-existing multi-line f-strings (e.g.
`insertdb.py` "Successfully committed") are a SyntaxError on Python < 3.12
although `pyproject.toml` claims `>=3.10`.

Temporary test data under `/ssdsto1/data/mnt` was removed after this report
was written.

## Part 3 (2026-12-09) — renamed folder, filename fallback, first e-mail

- Overnight, acs4's misdated folder `20271207` was renamed to `20261207` on
  disk (acs3's is still `20271207`). The 278 acs4 rows kept the old
  `raw_path`, so the report showed them as missing.
- `ingest_report.py` now looks up unmatched disk files by `FILENAME`: a hit is
  "ingested under a different path" — counted as ingested, listed in its own
  section and in the CSV (status `moved`), and makes the status ATTENTION
  ("N stale database paths"). Verified on the stale state: 1067/1067, 278
  moved; 20261201 unchanged (OK 5980/5980).
- `dev.primary_table.raw_path` fixed for those 278 rows
  (`/win_sparc4acs4/20271207/` → `/win_sparc4acs4/20261207/`) in one guarded
  transaction (exactly 278 rows, every new path present on disk, no clash).
  The report is now OK 1067/1067. The same fix is needed for acs3 once its
  folder is renamed — the report will flag it.
- `credentials/smtp.json` filled in by the user (Gmail app password, mode 600);
  login verified; first report e-mailed with `--send` for 20261207.
- Timer still not installed.

## Part 4 (2026-12-09) — night-folder policy, header-scan fallback

- **Policy (user decision): misnamed night folders are not ingested and the
  error is reported.** `config/config.json` → `instruments.sparc4.enforce_night_folder: true`.
  `data_collector.check_night_folder()` rejects a file under the SPARC4 raw
  root whose nearest `YYYYMMDD` folder is missing, not a valid date, in the
  future, or inconsistent with DATE-OBS (must be N or N+1 UT). Enforced in
  `process_file` (both service and `--test_images`), logged CRITICAL, so it
  reaches the issue log.
- End-to-end test (`--test_images` on `win_sparc4acs3/20271207`, `HOME` in a
  scratch dir): 278 collected, 0 valid, 278 rejected with "misnamed night
  folder … date 2027-12-07 is in the future", nothing inserted; DB unchanged.
- Report: misnamed folders are no longer counted into the night; they get the
  section "Misnamed night folders (not ingested by policy)" (files, how many
  are in the DB anyway, reason) and make the status ATTENTION. 20261207 is now
  "ATTENTION: 789/789" with acs3/20271207 (278 files, 278 in DB, ingested
  before the policy) listed.
- Header-scan fallback: with no issue log for the night the report reads the
  primary headers (8 threads) and fills the CCB-pending / unknown-keyword
  sections with the ingestion's own model test; sections that need the issue
  log say "Not available". 20261207: 789 headers in ~70 s, the four
  CCB-pending keywords on all 789. 20261201: 5,980 headers in ~20 min.
- Report re-sent for 20261207.
- Gap: rejections of a misnamed folder are logged under the folder's own name
  (`sparc4_20271207.jsonl`), which the night's report does not read, so it
  shows the rule violation from disk but not the ingestion-time rejections.
- Open: the 278 acs3 rows ingested from `20271207` before the policy remain
  in `dev`.

## Part 5 (2026-12-09) — first real night with the full chain: 20261208

- Decision (user): leave the 278 acs3 rows from `20271207` in `dev`; fix their
  `raw_path` once acs3's folder is renamed (same fix as acs4 in Part 3).
- 20261208 ingested with `--test_images` (night-folder rule and issue capture
  active, real `~/logs`): 9,164/9,164 (acs1 1,208, acs2 2,748, acs3 2,620,
  acs4 2,588), every row with its `sparc4` child, 0 ERROR/CRITICAL, ~31 min.
  Wrote `~/logs/ingest_issues/sparc4_20261208.jsonl`.
- Report built from that issue log in 5.6 s (no header scan) and e-mailed:
  "20261208 OK: 9164/9164 ingested, 0 failed". Content: 4 defaults substituted
  on every file (EXTEND, ORIGIN, PI-COI, COMMENT='Any comment'), RA/DEC blank on
  16 files, PROPID/OBSERVER blank on 4, the four CCB-pending keywords on all
  9,164 files, no unclassified keywords, no violations, acs3/20271207 listed as
  a future-dated anomaly.

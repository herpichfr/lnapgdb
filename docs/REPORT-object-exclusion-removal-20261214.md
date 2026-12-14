# OBJECT no longer used in ingestion; RA/DEC 0/0 kept as a position (2026-12-14)

## Decision

- OBJECT is never used in ingestion, neither to set OBSTYPE nor to keep test
  or other unwanted frames out of the database.
- SPARC4 ingests every frame inside a correctly named night folder
  (`<channel>/YYYYMMDD/`), focus and test frames included. The night-folder
  check (`enforce_night_folder`) is unchanged.
- The only OBJECT-based filtering left is in the legacy sync
  (lna-legacy-data-sync). It never copies Cam1 test, calagem and foco/focus
  frames to the synced directory, so they never reach ingestion.
- `RA` and `DEC` keep the header text. `ra_deg`/`dec_deg` are NULL only
  when the value is void or non-conformant. A header 0/0 (`00:00:00` with
  `00:00:00`, `+00:00:00` or `-00:00:00`) is conformant, since the telescope
  can point there, and is stored as 0.0/0.0.

This supersedes the SPARC4 focus/test exclusion added on 2026-12-11.

## Code changes

- `config/config.json`: the SPARC4 `exclude` entry is removed. No instrument
  has exclusion rules.
- `lnapgdb/data_collector.py`: `resolve_exclusion_rules()` and
  `exclusion_reason()` match OBSTYPE only. An `object_patterns` key is
  ignored with a WARNING.
- `lnapgdb/coords.py`: a declination `-00:00:00` (parsed as -0.0) is stored
  as 0.0. Otherwise the conversion is unchanged: 0/0 already gave 0.0/0.0.
- Tests: `tests/test_exclusion.py` rewritten, `tests/test_coords.py` added,
  the sample-file test in `tests/test_process_file.py` now expects the file
  to be ingested. 77 tests pass. LOCAL_QWEN review of the code diff: PASS.
- `README.md`: the `ra_deg`/`dec_deg` paragraph and the "Exclusion rules"
  section describe the new behaviour.

## Data changes on dev

### ra_deg/dec_deg of 0/0 rows (changed and restored)

A first version of this change stored a header 0/0 as NULL. On dev,
55,051 rows were set to NULL (SPARC4 `00:00:00.00`/`00:00:00.00` 50,192;
Cam1 `00:00:00`/`00:00:00` 4,859). On the user's correction (0,0 is a
position the telescope can point to) the rule was removed and
`DB_SCHEMA=dev python -m lnapgdb.model --backfill-coords` restored them:
55,051 rows converted, 57 skipped (non-conformant values such as
`15:39:3,`). dev now has 50,192 SPARC4 and 4,859 Cam1 rows at 0.0/0.0, as
before, none of them -0.0. The rows with NULL `ra_deg`/`dec_deg` have a void
RA/DEC (2,133) or a non-conformant one.

### SPARC4 frames that the old rules kept out

All `.fits` files under `/mnt/sparc4/*/*/` were listed (1,747,503; 1,713,594
in YYYYMMDD folders) and compared with `dev.primary_table.raw_path`. From
20260917 onwards (dev's SPARC4 coverage) 8,241 were not in dev; 1,278 of
them are the night 20261213, left to the 09:00 watcher. The other 6,963 plus
the 283 test frames of 20260916 (7,246 files) were ingested on 2026-12-14
07:55–08:19 in the transient unit `lnapgdb-sparc4-reingest`
(`observation_manager --instrument sparc4 --db_schema dev --test -n 16`,
MemoryMax 24G, peak 14G):

| | Files |
|---|---|
| Wanted | 7,246 |
| In dev after the run | 7,246 |
| OBSTYPE FOCUS | 4,274 |
| OBSTYPE OBJECT | 2,972 (3,182 of all 7,246 have "foc" or "test" in OBJECT) |
| ERROR / CRITICAL in the log | 0 |

The 4,274 FOCUS frames match the 4,274 focus rows deleted on 2026-12-11.
dev SPARC4 now has 240,027 rows in both `primary_table` and `sparc4`.

## Not done

- 1,472,572 SPARC4 frames in night folders from 20260601 to 20260915 were
  never in dev (dev's SPARC4 data start on 20260916). Backfilling them waits
  for a decision.

## Temporary data removed

`/ssdsto1/data/mnt/sparc4_reingest` (file lists, the ingest log, the code
diff and the run script) was removed after this report was written.

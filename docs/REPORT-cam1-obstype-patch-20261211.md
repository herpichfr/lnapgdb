# Report: Cam1 frame types (OBSTYPE) for the synced BC060 data, and removal of excluded frames

Date: 2026-12-11. Database schema: `dev`. Code: lnapgdb `915ec24` (branch
`dev`); lna-legacy-data-sync `0e24c0f` (frame-type rules in the sync) and
`52446af` (the patch tool), branch `main`.

## Purpose

Cam1 headers carry no frame-type keyword, so every Cam1 row in `dev` had a blank
OBSTYPE (item SYN-01 of the Cam1 compatibility plan,
`docs/dms/20261210_BC060_PLA_Cam1-Data-Model-Compatibility_v01.md`). Decision
D4 accepted deriving the type from the object name as a first approach. This
report records how the rules were settled through three dry runs, how they
were built into the BC060 sync, and how they were applied once to the 70,617
frames already synced and ingested. The frames the rules exclude (test,
centring and focus) were then removed from the database and the sync target.

## Summary

- The rules are keyed by instrument (`INSTRUME` = Cam1), not by telescope or
  site, because ZE060 shares its instruments with BC060. They read OBJECT
  first, then the file name, then EXPTIME. They are in
  `frame_type_rules.py` of lna-legacy-data-sync.
- Result over the 70,617 synced Cam1 frames: OBJECT 48,753; FLAT 11,498;
  ZERO 8,023; DARK 1,074; blank (unresolved) 92; excluded 1,177 (focus 901,
  centring 145, test 131).
- The sync (`bc060_pipeline.py`) now writes OBSTYPE and a
  `HIERARCH SYNC TYPERULE` card into every copy, and it does not copy excluded
  frames: it records them in its state database as `EXCLUDED`. The 09:30 and
  15:00 timer runs use this code from 2026-12-11.
- Applied live on 2026-12-11 from 17:09 to 18:45:
  - OBSTYPE and the rule card were written into 69,440 copies under
    `/mnt/sto01/bc060`, without changing the data checksum or the file times;
  - 69,440 rows in `dev.primary_table` were updated;
  - the 1,177 excluded frames were deleted from `dev` and from
    `/mnt/sto01/bc060`, and set to `EXCLUDED` in the state database.
- The raw data in `/mnt/bc060` was only read.
- Every check after the live run passed (see "Verification").

## Rules (version 3)

Rules are tried in this order; the first that matches decides. A "calibration
word" is one of bias|baias|bais|zero, flat, dark, or comp|arc|lamp|neon|hena.
The zero-exposure limit is the camera minimum, EXPTIME <= 1e-5 s.

| Rule | Reads | Condition | Result |
|---|---|---|---|
| E1 | OBJECT | contains "test" (covers "teste") | excluded (test) |
| E2 | OBJECT | contains "calagem" or a variant `cala[gj]e` (centring on a bright star) | excluded (centring) |
| E3 | OBJECT | exactly ls, NO_OBJ, "no obj" or noobj | excluded (centring) |
| E4 | OBJECT | matches foco or focus, with no bias/flat/dark word | excluded (focus) |
| C1 | OBJECT | a bias word, zero exposure | ZERO |
| C2 | OBJECT | a bias word, EXPTIME > 1e-5 s | DARK |
| C3 | OBJECT | contains flat, EXPTIME > 1e-5 s | FLAT |
| C4 | OBJECT | contains dark, EXPTIME > 1e-5 s | DARK |
| C6 | OBJECT | a comp word, EXPTIME > 1e-5 s | COMP |
| U1 | OBJECT or file name | a flat, dark or comp word with zero exposure | blank, logged |
| E5 | file name, IMAGE | OBJECT blank or not a calibration word, file name matches foco or focus | excluded (focus) |
| F1–F5 | file name, IMAGE | OBJECT not a calibration word, file name has one: the file name wins, as in C1–C6 | ZERO, DARK, FLAT or COMP |
| O2 | OBJECT | acq or acq_* (acquisition frame) | OBJECT, with the OBJECT value cleared |
| O1 | OBJECT | any other name | OBJECT, value kept |
| B1, B2 | file name | OBJECT blank: as C1–C6, or an acq file name | as C1–C6, or OBJECT |
| U3 | — | OBJECT blank and no class from the file name | blank, logged |

Decisions behind the rules, all taken by the user on 2026-12-10 and 2026-12-11:

- A bias frame with an exposure above the camera minimum is a dark.
- Test frames are never loaded. The sync logs them and does not copy them.
- Centring frames (calagem) and frames named ls or NO_OBJ are logged and
  ignored.
- Focus frames are excluded.
- An acquisition frame (acq) is science without a target name and can be
  ingested.
- The object name wins, also over a zero exposure and for the test
  exclusion. The exception is a target name on a frame whose file name has a
  calibration word: there the file name wins. These are observers who did
  not update OBJECT (F1–F5 and E5, 557 frames).
- The value for science frames is OBJECT.
- There are no naming conventions to rely on. The rules must expect
  anything, and every frame is logged.

Every frame gets one log record (rule, class, action, flags). The level is
DEBUG for routine frames, INFO for cleared acquisition frames and calibrations
decided by OBJECT alone, and WARNING for exclusions, unresolved frames,
file-name overrides, bias names that become DARK, and target names with zero
exposure.

## Dry runs

All three were read-only. They classified the `dev` rows, and a sample of
nights was checked against the synced and raw headers.

| Class | v1 (2026-12-10) | v2 (2026-12-10) | v3 (2026-12-11) |
|---|---:|---:|---:|
| OBJECT | 48,212 | 49,310 | 48,753 |
| FLAT | 11,516 | 11,264 | 11,498 |
| ZERO | 8,167 | 7,853 | 8,023 |
| DARK | 63 | 1,022 | 1,074 |
| FOCUS | 913 | 800 | — (excluded) |
| Blank (unresolved) | 1,746 | 92 | 92 |
| Excluded | — | 276 | 1,177 |
| Total | 70,617 | 70,617 | 70,617 |

- v1 used a bias limit of 1e-3 s and had no exclusions. Its 1,746 unresolved
  frames, mostly bias-named frames with an exposure and teste_* frames, became
  the observer questions answered above.
- v2 applied those answers.
- v3 added the focus exclusion and the file-name override. From v2 to v3:
  - the 800 FOCUS frames became excluded;
  - 557 OBJECT frames moved to ZERO (170), FLAT (234), DARK (52) or
    excluded focus (101);
  - nothing else changed.
- In v3, the class from the files agreed with the class from the database for
  all 1,809 frames of the 6 nights checked.

Rule counts in v3:

| Rule | Frames | Rule | Frames |
|---|---:|---|---:|
| O1 | 48,745 | E4 | 800 |
| C3 | 11,264 | E2 | 144 |
| C1 | 7,853 | E1 | 131 |
| C2 | 1,011 | E5 | 101 |
| F3 | 234 | E3 | 1 |
| F1 | 170 | U1 | 92 |
| F4 | 52 | C4 | 11 |
| O2 | 8 | | |

Flags in v3:
- 1,011 bias names became DARK.
- 557 frames were decided by the file name over OBJECT.
- 24 frames have a target name with zero exposure; they stay OBJECT.
- 92 flat-named frames with zero exposure are unresolved.
- 2,038 frames have test or calagem only in the file name, not in OBJECT.
  Under the rule that the object name wins, they are ingested.

## Sync change and its test

Commit `0e24c0f` in lna-legacy-data-sync made four changes:
- It adds `frame_type_rules.py`, a port of the v3 rules. It gave no
  difference on the 70,617 dry-run inputs.
- `adapt_headers` writes OBSTYPE and `HIERARCH SYNC TYPERULE`. For an
  acquisition frame it also blanks OBJECT and keeps the original in
  `HIERARCH OBJ OBJECT`.
- Excluded frames are not copied: the state database records them as
  `EXCLUDED`, and later runs skip them. They keep their slot in the
  run-number sequence, so the names of frames already synced do not change.
- The source, target and state-database paths can be overridden from the
  environment. ZE060 will need this, because its data will be on a different
  mount point.

Test on scratch copies of 5 raw nights (26abr03, 26abr06, 26abr09, 26abr15,
26dez08) with a separate state database:

- 811 frames: 762 copied and 49 excluded, as in v3.
- File names were identical to the existing `/mnt/sto01` copies. Headers were
  identical apart from the intended cards. DATASUM was identical.
- The 8 acquisition frames were cleared.
- A second run did nothing.

## Patch tool and its tests

`tools/patch_obstype.py` (lna-legacy-data-sync `52446af`) has three
subcommands. Each is a dry run unless `--live` is given.

- `files`
  - Re-classifies every synced copy from its own header with
    `frame_type_rules`. The class must match the v3 row (action, OBSTYPE,
    rule, OBJECT) before anything is written.
  - Writes the cards in place, then recomputes CHECKSUM. It requires DATASUM
    to be unchanged, and it restores atime and mtime.
  - The restored mtime matters because the Cam1 watcher selects new files by
    mtime.
- `db`: updates `dev.primary_table` in one transaction and checks the counts
  before it commits.
- `delete`:
  - backs up the excluded rows and the state database;
  - deletes the rows (the `dev.cam1` rows go with them by cascade);
  - sets the state to `EXCLUDED`;
  - unlinks the copies.

Tests on copies of 40 frames (`copytest*`):

- A dry run reported 34 to change and 6 excluded.
- Three live runs each wrote the 34. Three of the files needed an extra header
  block in those copies.
- Two more live runs on the patched copies found nothing to change, so the
  tool is idempotent.
- In a negative test, two CSV rows were altered (a wrong rule and a wrong
  OBSTYPE) and one copy was given a bad DATASUM. The tool reported 2
  mismatches and 1 error and wrote none of those three files.
- An abort test, run without `--allow-partial` on the partial copy set,
  stopped before writing anything because the files on disk did not match
  the CSV.

## Live run, 2026-12-11

Each step ran in its own transient unit (`cam1-obstype-live-*`), outside the
09:00–16:00 Cam1 ingest window.

| Step | Time | Result |
|---|---|---|
| Dry run, `files` | 2,858 s | 70,617 files, 69,440 to change, 1,177 excluded, 0 mismatches, 0 errors, 0 block growth; 1 state-database row per excluded file |
| `files --live --workers 16` | 17:09–18:41 (92 min) | 69,440 changed, 0 mismatches, 0 errors, 0 block growth; excluded files only listed |
| `db --live` | seconds | 69,440 rows updated (OBJECT cleared on 8, OBSTYPE blank on 92); committed |
| `delete --live` | 18:42–18:45 | preflight: 1,177 rows in each table, 1 state row per file, 0 file problems; backups written; 1,177 rows deleted (Cam1 70,617 → 69,440); 1,177 state rows set to `EXCLUDED`; 1,177 copies unlinked |

The unit reached its 8 GB memory limit during the `files` step, with 433 MB of
swap in use. It finished without errors.

## Verification

Checked after the three steps by the agent that ran them and again by me:

- `dev.primary_table` Cam1 rows: 69,440; `dev.cam1`: 69,440.
- OBSTYPE in `dev`: OBJECT 48,753, FLAT 11,498, ZERO 8,023, DARK 1,074,
  blank 92, matching v3.
- The 8 acquisition rows have a blank OBJECT.
- None of the 1,177 excluded paths is left in `dev` or on disk.
- Every path in `dev` exists on disk.
- `/mnt/sto01/bc060` holds exactly 69,440 FITS files.
- State database: SYNCED 69,440; EXCLUDED 1,177, all without a target path;
  CORRUPT 16 (unchanged).
- On 200 random files (seed 20261211), each compared with its own state just
  before the live run:
  - mtime, atime, size and mode are unchanged;
  - OBSTYPE, TYPERULE and OBJECT match v3;
  - DATASUM is unchanged, and CHECKSUM and DATASUM both verify.
- On 5 further random files I checked: OBSTYPE and TYPERULE are as expected,
  and the mtimes still date from the sync on 2026-12-09 and 2026-12-10.

Not yet seen: a Cam1 watcher run (09:00) and a sync timer run (09:30) after
the patch. Because the mtimes are unchanged, the watcher should not take the
patched files as new. The sync treats `EXCLUDED` as already processed, so it
should not copy the excluded frames again when it re-walks the last three
nights.

## Backups kept

- `/ssdsto1/data/mnt/obstype_patch/backup/`:
  - `primary_table_excluded_20261211_184438.csv` and
    `cam1_excluded_20261211_184438.csv` (the 1,177 deleted rows);
  - `pipeline_state_20261211_184438.db` (the state database before the
    deletion).
- `/ssdsto1/data/mnt/sparc4_focus_backup_20261211/` and
  `/ssdsto1/data/mnt/sparc4_test_backup_20261211/`: the 4,274 SPARC4 focus
  rows and 2,649 SPARC4 test rows deleted the same day (see
  `docs/REPORT-instrument-usage-20261211.md`).

They are kept until the user confirms they can go. The 1,177 deleted Cam1
copies can be made again from `/mnt/bc060` if they are ever needed.

## Caveats

- The rules depend on how observers named frames, and there is no
  convention. Frames whose type is not in the object or file name are
  classed OBJECT.
- 92 frames have a blank OBSTYPE (U1).
- ZE060 frames will go through the same Cam1 rules. Its observers are mostly
  the same people, but its naming has not been looked at yet.
- Backlog item BKP-01, re-reading the rounded CCDTEMP, was deferred to the
  production schema and was not part of this work.

## Temporary data removed

After this report was written, these were deleted:
- the dry-run outputs (`/ssdsto1/data/mnt/obstype_dryrun/`, v1 to v3);
- the sync test (`/ssdsto1/data/mnt/lna-sync-obstype-test/`);
- the sync worktree (`/ssdsto1/data/mnt/lna-sync-obstype/`), whose branch was
  merged into `main`;
- the copy tests, dry-run and live logs under
  `/ssdsto1/data/mnt/obstype_patch/`, all but `backup/`.

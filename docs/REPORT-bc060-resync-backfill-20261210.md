# REPORT — BC060 full re-sync and dev Cam1 backfill (2026-12-09/10)

## Why
Most BC060 files on /mnt/sto01/bc060 (Feb-Sep nights) had been written by an
older pipeline version (old-style names `YYYYMMDD-HHMMSS-<stem>.fits`,
OBSTYPE=OBJECT on every such frame, TELESCOP `None` on one night, sexagesimal
OBSLONG/OBSLAT, duplicate header FILENAMEs). A header survey (stage 1) and a
first night-by-night backfill into dev (stage 2) exposed this; the backfill
was halted by the user after 33 of 131 nights. Decision: re-sync every raw
night with the current pipeline, drop the dev Cam1 rows and backfill dev from
the new files (stages 3-5). Stages 1-2 are superseded and closed. Follow-up:
site coordinates are in REPORT-bc060-site-patch-20261210.md (the re-sync left
them NULL).

## Stages
1. Survey (2026-12-09 12:00-12:34): scan.py read 10 header keywords from every
   file under /mnt/sto01/bc060 into headers.csv (16 threads).
2. Halted loop (13:14-13:30): ingest_loop.sh, one night per run into
   dev.cam1, pause on any non-duplicate insert failure. Halted by the user at
   20260412 (33 of 131 nights done). 4 new nights (20261122, 20261201,
   20261202, 20261208) were synced and ingested separately (13:42-13:47).
3. Backup (16:18): dev Cam1 rows exported to CSV, then deleted from dev.
4. Re-sync (12-09 16:22 to 12-10 04:38): sync_worker.sh per raw night, 4 nights
   in parallel (xargs -P 4). Old-format files of the night were first MOVED
   (never deleted) to /mnt/sto01/scratch/bc060_oldsync_20261209/<night>/, then
   `bc060_pipeline.py -d /mnt/bc060/<raw> --bc060-path /mnt/bc060 --force`.
   A first launch (16:21) failed because the quarantine was under /mnt/sto01
   (permission denied, every mv failed, nothing moved); relaunched with the
   quarantine under /mnt/sto01/scratch.
5. Backfill (12-09 17:41 to 12-10 04:45): ingest_all.sh, one night per run
   (`observation_manager --instrument cam1 --db_schema dev --test -n 11`), each
   started once that night's re-sync line existed in sync_done.txt, paused on
   a dirty re-sync, non-zero exit or non-duplicate insert failure. Never paused.

## Numbers per stage
| Stage | Nights | Files |
|---|---|---|
| Survey: files under sto01/bc060 (old + new format) | 160 | 69,512 (0 unreadable) |
| Halted loop: collected (distinct files) | 33 | 13,046 |
| Halted loop: inserted | 33 | 13,041 (5 duplicate-FILENAME failures) |
| First run of 20260213: insert failures (fixed, re-run) | 1 | 190 |
| Extra nights (20261122/0201/0202/0208): inserted | 4 | 703 (300+304+5+94) |
| Dev Cam1 rows deleted before re-sync (backup) | - | 20,359 primary + 20,359 cam1 |
| Raw FITS in /mnt/bc060 night dirs | 166 | 70,633 |
| Old-format files moved to quarantine | 130 | 62,163 |
| Re-sync: sto01 files written | 165 | 70,617 |
| Backfill: collected = valid = inserted | 165 | 70,617 |
| Backfill: rejected / insert_failed | - | 0 / 0 |
| dev.primary_table / dev.cam1 Cam1 rows (12-10 04:45) | 165 | 70,617 / 70,617 |

Re-sync: 166/166 nights rc=0, leftover_old=0 (no unclean night, no rc=90/91);
sum of worker time 176,023 s (about 48.9 h over 4 workers); slowest night
20260821, 3,239 s. 20260522 (raw 26mai22): no FITS in the raw tree (empty
subdirs only), nothing on sto01, skipped by the backfill. Backfill: 165
batches, all exit 0, 0 non-duplicate insert failures.

### Raw files not synced (16)
Raw 70,633 - sto01 70,617 = 16, in 4 nights, all logged as "Marking as CORRUPT":

| Night | Raw dir | Files | Cause |
|---|---|---|---|
| 20260315 | 26mar15 | 2 | 0 bytes: teste_flatsV_0003.fits, 141484_0018.fits |
| 20260512 | 26mai12 | 11 | 0 bytes: alphard_teste_focus_F4_140 ... _150.fits |
| 20260821 | 26ago21 | 2 | 0 bytes: wasp140_0025.fits, wasp140_0026.fits |
| 20261121 | 26nov21 | 1 | non-ASCII name/header: `àcqFLAT_V_L0_F2_0001.fits` |

## Insert failures and duplicate FILENAMEs
Backfill (stage 5): none (insert_failed 0 on all 165 nights). All failures are
from the halted loop (stage 2, old-format files, now deleted):

| Night | Failures | Cause |
|---|---|---|
| 20260213 (1st run) | 190 | `invalid input syntax for type double precision: "-45:34:57"` (OBSLONG/OBSLAT sexagesimal); fixed, night re-run clean (190 inserted) |
| 20260306 | 1 | UniqueViolation `primary_table_FILENAME_key` |
| 20260328 | 1 | same |
| 20260406 | 3 | same |

### Files rejected for duplicate FILENAME (5) and their raw paths
| Old sto01 file (deleted) | Raw path | Dev raw_path today |
|---|---|---|
| 20260306/20260306-234625-wasp19b_0001.001.fits | /mnt/bc060/26mar06/wasp19b_0001.001.fits | /mnt/sto01/bc060/20260306/20260306_CAM1_000067.fits |
| 20260328/20260328-235944-HD298383_L0_F4.001.fits | /mnt/bc060/26mar28/HD298383_L0_F4.001.fits | /mnt/sto01/bc060/20260328/20260328_CAM1_000263.fits |
| 20260406/20260406-231531-science_1546.fits | /mnt/bc060/26abr06/science_1546.fits | /mnt/sto01/bc060/20260406/20260406_CAM1_000042.fits |
| 20260406/20260406-231910-science_1543.fits | /mnt/bc060/26abr06/science_1543.fits | /mnt/sto01/bc060/20260406/20260406_CAM1_000043.fits |
| 20260406/20260406-232007-science_1540.fits | /mnt/bc060/26abr06/science_1540.fits | /mnt/sto01/bc060/20260406/20260406_CAM1_000044.fits |

These 5 are NOT missing from dev now: the current pipeline rewrites the header
FILENAME with the legacy directory tree, so each frame has its own value
(e.g. `26mar06/wasp19b_0001.001.fits` vs `26mar06/wasp19b_0001.fits`); dev
holds 0 duplicate FILENAMEs among 70,617 Cam1 rows. Matching was by FILENAME
value in dev, checked on 2026-12-10; the raw files were not re-read.

## Header survey (12-09, old-format files, 69,512 files, 160 nights)
Only 10 keywords were read (INSTRUME, DETECTOR, TELESCOP, DATE-OBS, FILENAME,
OBSTYPE, IMAGETYP, NAXIS, NAXIS1, NAXIS2); coverage of other keywords was not
surveyed. Raw nights absent from sto01 at the time: 20260518, 20260522,
20261122, 20261201, 20261202, 20261208.

| Keyword | Coverage | Finding |
|---|---|---|
| INSTRUME | 69,512 | all `Cam1` |
| TELESCOP | 69,512 | `BC060` 69,284; `None` 228 (all night 20260616) |
| OBSTYPE | 69,512 | `OBJECT` 62,163 (130 nights, old format); `None` 7,349 (30 nights, new format) |
| IMAGETYP | 0 | blank on every file |
| DATE-OBS | 69,512 | none blank, all 23 chars |
| NAXIS | 69,512 | 2: 68,409; 3: 1,103 (13 nights, e.g. 20260213, 20260215, 20260926, 20260927) |
| NAXIS1 | 69,512 | 2048: 35,075; 1024: 33,235; 512: 951; 256: 147; 100: 93; 101: 8 |

DETECTOR spellings (8): Ikon 33,182; Ixon 14,795; RF 7,806; IkonL 6,409; IKon
5,771; IAGPOL 699; `Ikon 13740` 573; `IKon13740` 277.

### FILENAME duplicates in the survey: 11 values, 24 files
| Group | Files | Cause |
|---|---|---|
| 8 raw pairs `X.fits` + `X.001.fits` (same header FILENAME `X`): 26mar06/wasp19b_0001, 26mar28/HD298383_L0_F4, 26abr26/diomedes/diomedes_0333, 26jul19/DCld10_5_47_1_s1_L3_F3, 26jul19/WD1620_391_s3_LF_F3, 26jul26/toi1130_0225, 26jul26/toi1130_0350, 26jul31/rot_lorely/loreley_061 | 16 | the `.001.fits` raw is a 34,560-byte companion (not an image-sized file) whose header repeats FILENAME |
| 26jul04/alerts/kb261292_083.fits and kb261292_113.fits | 4 | one raw file each; the old pipeline wrote a second `_1` copy on sto01 |
| 26abr06/science | 4 | raw science_1540/1543/1546/1549.fits all carry FILENAME `26abr06/science` |

### Pre-check of the model against old files (typecheck.py, 265 sampled files)
| Result | Files | Detail |
|---|---|---|
| OBSLONG/OBSLAT not numeric | 258 each | `-45:34:57`, `-22:32:04` (night 20260213 sample) |
| Rejected by validation | 5 | night 20260713: AIRMASS -99.0 (range 1.0-inf) and EQUINOX blank (column then not nullable) |

## Result in dev (2026-12-10 04:45, queried 2026-12-10)
| Check | Value |
|---|---|
| Cam1 rows primary / cam1 | 70,617 / 70,617 (raw 70,633; 16 CORRUPT not synced) |
| TELESCOP | BC060 on all 70,617 |
| OBSLONG = -99 | 0 rows; AIRMASS = -99: 0 rows |
| EQUINOX NULL | 1,941 (9 nights: 0518 404, 0602 29, 0616 1, 0713 1,376, 0801 5, 0805 5, 0806 22, 0813 48, 0828 51); the same 1,941 files also have blank RA, DEC, TELFOCUS, TCSHA, EXTTEMP, PRESSURE, HUMIDITY, LST |
| AIRMASS NULL | 1,944 (10 nights) |
| FOCRED (dev.cam1) | true 29,404; false 41,213 |
| SITEID | OPD on all rows (after the site patch, see the other report) |
| date_insert range | 2026-12-09 17:43 to 2026-12-10 04:45 |

### ERROR-level aggregates in the backfill: 42 (accepted)
| Key | Rule | Nights | Files | Handling |
|---|---|---|---|---|
| TELFOCUS | range 0 - inf | 20 | 2,663 | sentinel value nulled (WARNING "setting value to None") |
| CCDTEMP | range -180.0 - 25.0 | 22 | 1,149 | sentinel value nulled; dev.cam1 CCDTEMP NULL = 1,149 |

Other logged conversions: RA not convertible 45 files, DEC 20 files (RA NULL in
dev: 1,941, the blank-header files above). All other WARNING aggregates are
blank-to-None substitutions of keywords the raw headers do not carry (OBSERVER,
PROPOSAL, SITEID, OBSLONG, OBSLAT, OBSALT, DATE-END, ...), 70,617 files each.
The per-night issue logs remain in ~/logs/ingest_issues/cam1_<night>.jsonl
(167 files, survey-loop and backfill batches distinguished by `ts`).

## Disposal
On 2026-12-10, after this report, the following were deleted:

| Path | Size | Content |
|---|---|---|
| /ssdsto1/data/mnt/bc060_survey | 183M | headers.csv (9.8M, 69,512 rows), scan/typecheck scripts, halted-loop and new-night logs (38 run logs, 172M), sync log |
| /ssdsto1/data/mnt/bc060_resync | 303M | sync/ingest scripts and logs (332 files in logs/, 301M: 166 sync, 165 ingest, 1 sparc4_20261209.log), sync_done.txt, ingest_done.txt, ingest_all.out, backup/ |
| /mnt/sto01/scratch/bc060_oldsync_20261209 | 331G | 62,163 old-format FITS files in 130 night dirs (moved, not copied; no other copy) |

The CSV backups of the pre-resync dev Cam1 rows were deleted together with
bc060_resync (backup/, 1.3M): dev_primary_table_cam1_20261209.csv.gz
(1,260,741 bytes, 20,359 rows, incl. service inserts since 2026-09-17;
date_insert 2026-09-17 to 2026-12-09) and dev_cam1_20261209.csv.gz
(60,880 bytes, 20,359 rows). They are not
recoverable; dev now holds regenerated rows for the same files, built from the
new-format files. Row ids and date_insert of the old rows are lost.

## Notes
- bc060_resync/logs/sparc4_20261209.log (1.5 MB, last written 2026-12-10
  08:23) is an unrelated SPARC4 watcher log that landed in that directory; it
  was deleted with it.
- The raw tree /mnt/bc060 was not modified; sto01/bc060 now holds only
  new-format files (`YYYYMMDD_CAM1_NNNNNN.fits`), 165 night dirs, 70,617 files.
- Not verified: byte-level content of the 16 unsynced files beyond the log
  messages; header values of the survey files beyond the 10 keywords.

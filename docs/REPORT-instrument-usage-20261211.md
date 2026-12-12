# Report: SPARC4 and Cam1 usage, science-grade files, 2026-06-01 to 2026-12-10

Date: 2026-12-11. Database schema: `dev`. Code baseline: `e5f9d47` (branch `dev`).

## Purpose

A rough measure of how the two instruments with data in the database have been
used: how many files are science grade, how many are calibrations, how many are
test, focus or centring frames that are (or will be) dropped, and how much
science exposure time each instrument collected. Engineering nights are left
out. Two periods are given: from 2026-09-17, the first regular SPARC4 night, so
that both instruments are compared over the same calendar; and from 2026-06-01.

## Summary

- Over the common period 2026-09-17 to 2026-12-10 (85 calendar nights),
  SPARC4 was used on 51 non-engineering nights and took science on 30; Cam1
  was used on 32 and took science on 17.
- Science-grade share of the files: SPARC4 44.4 % (43.2 % with an object
  name plus 1.2 % with a blank one, which the user counts as science), Cam1
  30.3 %. Calibrations
  are the rest almost entirely (54.2 % and 66.6 %); dropped test, focus and
  centring frames are 1.4 % and 3.0 %.
- On a night with science, both instruments collect about the same exposure
  time: 2.1 h (SPARC4) and 2.2 h (Cam1). SPARC4 had science on almost twice
  as many nights: 63.1 h against 37.6 h in total.
- Cam1 was much more productive from June to August (76 % to 87 % science
  files, 68 h to 114 h of science exposure per month) than from September on
  (24 % or less, except October). From 2026-06-01, Cam1 totals 32,697 science
  files and 288.6 h of science exposure on 69 nights.
- SPARC4 from June to August has only test folders (commissioning): 11
  engineering nights, 21,191 files, none ingested.
- Many regular nights have calibrations only: 21 of 51 for SPARC4 (among
  them 20260917 and 20260918 with about 14,000 files) and 15 of 32 for Cam1
  over the common period. The headers do not say why (weather is the likely
  cause).

## Data and method

Sources:

- SPARC4: every row of `dev.primary_table` with INSTRUME `SPARC4` (238,567
  rows after the backfill below), using OBSTYPE, OBJECT, EXPTIME, PROPID and
  `raw_path`; plus a count of the files in the `*test*` night folders of
  `/mnt/sparc4/win_sparc4acs*/`, which the night-folder rule keeps out of the
  database.
- Cam1: the 70,617 rows of `dev.cam1`. OBSTYPE is NULL in the database for all
  of them, so the frame type comes from the v3 rule table of the OBSTYPE dry
  run (SYN-01 of `docs/dms/20261210_BC060_PLA_Cam1-Data-Model-Compatibility_v01.md`),
  with the user decisions of 2026-12-10/11 (below). The figures are what the
  database will hold once that rule table is applied; nothing was written.

The night is the `YYYYMMDD` folder of `raw_path`.

### File classes

| Class | SPARC4 | Cam1 |
|---|---|---|
| Science grade | OBSTYPE OBJECT with a non-blank OBJECT that is not a test, focus or centring name | Rule-table class OBJECT |
| Science, OBJECT name blank | OBSTYPE OBJECT with a blank OBJECT | none |
| Calibration | OBSTYPE ZERO, FLAT or DARK | Rule-table class ZERO, FLAT or DARK |
| Dropped: test | OBJECT contains `test` (also `teste`) | Same, by OBJECT only |
| Dropped: centring | OBJECT `calagem`, `ls` or `NO_OBJ` | Same |
| Dropped: focus | OBSTYPE FOCUS, or OBJECT contains `foco` or `focus` | OBJECT `foco`/`focus`, or a target name with a focus file name |
| Unresolved | none | Flat-named frames with zero exposure (type left blank) |

Cam1 rules decided by the user: the object name wins over the file name,
except that a target name on a file named bias, flat or dark is a mis-set
calibration and follows the file name; a bias longer than 1e-5 s (the camera
minimum) is a DARK; `acq` frames are science with no object name; test,
centring and focus frames are logged and never loaded. The same test, centring
and focus rules were applied to SPARC4 OBJECT names for these statistics.

### Engineering nights

A night is an engineering night, and is left out of the statistics, if any of
these holds:

- PROPID is `Engineering` or `Engenharia` for at least half of its files;
- PROPID ends in `-000` (for example `OP2026B-000`, `OPD2026_000`) for at
  least half of its files; the user confirmed on 2026-12-11 that these are
  engineering proposal IDs;
- at least half of its files are test, focus or centring frames;
- SPARC4 only: the night has files only in a `*test*` folder.

### Science exposure

The sum of EXPTIME over the science files of a night. SPARC4 records one
exposure on up to four channels, each as its own file, so for SPARC4 the night
value is the largest per-channel sum. For the same reason SPARC4 file counts
are up to four times its exposure counts; the shares and the hours are
comparable between instruments, the file counts are not.

## Common period: 2026-09-17 to 2026-12-10 (85 calendar nights)

| | SPARC4 | Cam1 |
|---|---|---|
| First and last night with files | 20260917 / 20261210 | 20260917 / 20261208 |
| Engineering nights (excluded below) | 8 (24,882 files in the database, 9,539 in test folders) | 1 (596 files in the database, 0 in test folders) |
| Non-engineering nights with files | 51 (60.0% of 85 calendar nights) | 32 (37.6% of 85 calendar nights) |
| Nights with science files | 30 (35.3%) | 17 (20.0%) |
| Files | 213,685 | 7,285 |
| Science grade | **92,368 (43.2%)** | **2,210 (30.3%)** |
| Science, OBJECT name blank | 2,522 (1.2%) | 0 (0.0%) |
| Calibration (ZERO, FLAT, DARK) | 115,836 (54.2%) | 4,854 (66.6%) |
| Dropped: test, focus, centring | 2,959 (1.4%): test 1,497, focus 1,462, centring 0 | 221 (3.0%): test 81, focus 133, centring 7 |
| Frame type unresolved | 0 | 0 |
| Files in small test folders of regular nights (not ingested) | 3,110 | 0 |
| Science exposure | 63.1 h (2.1 h per science night) | 37.6 h (2.2 h per science night) |

## From 2026-06-01: 2026-06-01 to 2026-12-10 (193 calendar nights)

| | SPARC4 | Cam1 |
|---|---|---|
| First and last night with files | 20260622 / 20261210 | 20260602 / 20261208 |
| Engineering nights (excluded below) | 19 (24,882 files in the database, 30,730 in test folders) | 4 (1,222 files in the database, 0 in test folders) |
| Non-engineering nights with files | 51 (26.4% of 193 calendar nights) | 94 (48.7% of 193 calendar nights) |
| Nights with science files | 30 (15.5%) | 69 (35.8%) |
| Files | 213,685 | 44,327 |
| Science grade | **92,368 (43.2%)** | **32,697 (73.8%)** |
| Science, OBJECT name blank | 2,522 (1.2%) | 0 (0.0%) |
| Calibration (ZERO, FLAT, DARK) | 115,836 (54.2%) | 10,655 (24.0%) |
| Dropped: test, focus, centring | 2,959 (1.4%): test 1,497, focus 1,462, centring 0 | 883 (2.0%): test 101, focus 686, centring 96 |
| Frame type unresolved | 0 | 92 |
| Files in small test folders of regular nights (not ingested) | 3,110 | 0 |
| Science exposure | 63.1 h (2.1 h per science night) | 288.6 h (4.2 h per science night) |

## By month (non-engineering nights; Science includes SPARC4 files with a blank OBJECT)

### SPARC4

| Month | Engineering nights | Nights | Science nights | Files | Science | Calibration | Dropped | Science hours |
|---|---|---|---|---|---|---|---|---|
| 2026-06 | 1 | 0 | 0 | 0 | 0 (-) | 0 | 0 | 0.0 |
| 2026-07 | 8 | 0 | 0 | 0 | 0 (-) | 0 | 0 | 0.0 |
| 2026-08 | 2 | 0 | 0 | 0 | 0 (-) | 0 | 0 | 0.0 |
| 2026-09 | 0 | 13 | 10 | 90,825 | 39,665 (43.7%) | 50,328 | 832 | 20.6 |
| 2026-10 | 5 | 15 | 7 | 46,119 | 29,981 (65.0%) | 15,586 | 552 | 20.1 |
| 2026-11 | 3 | 18 | 11 | 55,390 | 24,208 (43.7%) | 29,867 | 1,315 | 21.0 |
| 2026-12 | 0 | 5 | 2 | 21,351 | 1,036 (4.9%) | 20,055 | 260 | 1.4 |

### Cam1

| Month | Engineering nights | Nights | Science nights | Files | Science | Calibration | Dropped | Science hours |
|---|---|---|---|---|---|---|---|---|
| 2026-06 | 2 | 18 | 15 | 9,808 | 7,486 (76.3%) | 1,766 | 485 | 67.6 |
| 2026-07 | 0 | 22 | 21 | 14,907 | 12,919 (86.7%) | 1,839 | 149 | 113.7 |
| 2026-08 | 1 | 16 | 14 | 11,935 | 10,027 (84.0%) | 1,859 | 28 | 69.6 |
| 2026-09 | 0 | 16 | 8 | 2,569 | 612 (23.8%) | 1,883 | 74 | 7.0 |
| 2026-10 | 1 | 8 | 6 | 2,290 | 1,445 (63.1%) | 845 | 0 | 23.3 |
| 2026-11 | 0 | 11 | 3 | 2,415 | 194 (8.0%) | 2,074 | 147 | 7.0 |
| 2026-12 | 0 | 3 | 2 | 403 | 14 (3.5%) | 389 | 0 | 0.4 |

## Engineering nights left out

| Instrument | Night | Files in the database | Files in test folders | Science files | Reason |
|---|---|---|---|---|---|
| Cam1 | 20260602 | 30 | 0 | 0 | PROPID Engineering; at least half test, focus or centring |
| Cam1 | 20260603 | 345 | 0 | 310 | PROPID Engineering |
| Cam1 | 20260829 | 251 | 0 | 0 | PROPID Engineering |
| Cam1 | 20261012 | 596 | 0 | 255 | PROPID Engineering |
| SPARC4 | 20260622 | 0 | 5 | 0 | test folder only |
| SPARC4 | 20260701 | 0 | 3 | 0 | test folder only |
| SPARC4 | 20260715 | 0 | 24 | 0 | test folder only |
| SPARC4 | 20260716 | 0 | 732 | 0 | test folder only |
| SPARC4 | 20260722 | 0 | 7,055 | 0 | test folder only |
| SPARC4 | 20260723 | 0 | 898 | 0 | test folder only |
| SPARC4 | 20260726 | 0 | 1,026 | 0 | test folder only |
| SPARC4 | 20260727 | 0 | 3,200 | 0 | test folder only |
| SPARC4 | 20260729 | 0 | 1,519 | 0 | test folder only |
| SPARC4 | 20260818 | 0 | 3,616 | 0 | test folder only |
| SPARC4 | 20260825 | 0 | 3,113 | 0 | test folder only |
| SPARC4 | 20261002 | 0 | 11 | 0 | test folder only |
| SPARC4 | 20261007 | 1,600 | 3,202 | 8 | PROPID ending in -000; test folder only; at least half test, focus or centring |
| SPARC4 | 20261008 | 1,596 | 40 | 316 | PROPID ending in -000; at least half test, focus or centring |
| SPARC4 | 20261013 | 488 | 0 | 0 | at least half test, focus or centring |
| SPARC4 | 20261020 | 7,538 | 320 | 6,885 | PROPID ending in -000 |
| SPARC4 | 20261111 | 7,834 | 208 | 0 | PROPID ending in -000 |
| SPARC4 | 20261112 | 5,826 | 235 | 0 | PROPID ending in -000 |
| SPARC4 | 20261123 | 0 | 5,523 | 0 | test folder only |

## SPARC4 backfill done for this report

The SPARC4 nights 20260924 to 20260928 and 72 files of 20260918 were on disk
but not in `dev` (36,690 files). A sample of 150 passed validation, so they were
ingested on 2026-12-11 from 08:35 to 10:48 with `observation_manager --test
--db_schema dev -n 12 --test_images` per night, in the transient unit
`lnapgdb-sparc4-backfill`. Result: database count equal to disk count on every
night, 0 ERROR and 0 CRITICAL. The night 20261210 (3,924 files) came in through
the 09:00 service. Not in `dev`: 20260916 (519 files, regular folder, before
the first regular night).

## Decisions taken after the first issue (2026-12-11)

- SPARC4 files of type OBJECT with a blank OBJECT count as science. SPARC4
  science is therefore 94,890 files (44.4 %) in both periods; the tables keep
  the two lines apart. The science exposure hours already included them.
- SPARC4 focus frames are excluded from ingestion, as for Cam1. The 4,274
  SPARC4 rows of type FOCUS in `dev` (all nights, including the backfilled
  ones) were deleted on 2026-12-11, leaving 234,293 SPARC4 rows in `dev`. The
  statistics already counted focus frames as dropped, so no figure changes.
- SPARC4 test frames (OBJECT containing `test`) are excluded from ingestion
  too. The 2,649 such rows in `dev` were deleted on 2026-12-11; `dev` now
  holds 231,644 SPARC4 rows. They were already counted as dropped.
- The SPARC4 night 20260916 (519 files, before the period of this report) was
  ingested on 2026-12-11 at 22:24 in the transient unit
  `lnapgdb-sparc4-20260916`. 236 files were ingested. The other 283 were
  excluded as test frames: all have the same OBJECT, ending in "test". There
  were 0 ERROR and 0 CRITICAL records. `dev` now holds 231,880 SPARC4 rows.

## Caveats

- The Cam1 classes are derived from OBJECT, the file name and EXPTIME only;
  legacy headers have no frame-type card. They are as good as the observers'
  naming.
- Nights with no files are counted as unused; the reason (weather, telescope
  time given to another instrument, downtime) is not in the data.
- Cam1 files reach the database through the BC060 sync, which skips the night
  in progress; the last Cam1 night here is 20261208.
- SPARC4 files in test folders of otherwise regular nights (3,110) are not in
  the database and are not counted as files of those nights.
- Proposal IDs carry free text in some files; none is reproduced here.

## Appendix: per-night table

| Instrument | Night | Files | Science | Science, no name | Calibration | Dropped | Unresolved | Test-folder files | Science hours | Engineering |
|---|---|---|---|---|---|---|---|---|---|---|
| Cam1 | 20260602 | 30 | 0 | 0 | 0 | 30 | 0 | 0 | 0.00 | yes |
| Cam1 | 20260603 | 345 | 310 | 0 | 35 | 0 | 0 | 0 | 5.17 | yes |
| Cam1 | 20260604 | 484 | 446 | 0 | 38 | 0 | 0 | 0 | 7.13 |  |
| Cam1 | 20260605 | 519 | 470 | 0 | 49 | 0 | 0 | 0 | 7.47 |  |
| Cam1 | 20260606 | 592 | 551 | 0 | 20 | 0 | 21 | 0 | 8.74 |  |
| Cam1 | 20260607 | 622 | 587 | 0 | 35 | 0 | 0 | 0 | 9.35 |  |
| Cam1 | 20260608 | 603 | 565 | 0 | 38 | 0 | 0 | 0 | 8.93 |  |
| Cam1 | 20260609 | 172 | 79 | 0 | 93 | 0 | 0 | 0 | 3.13 |  |
| Cam1 | 20260610 | 87 | 0 | 0 | 86 | 1 | 0 | 0 | 0.00 |  |
| Cam1 | 20260611 | 54 | 54 | 0 | 0 | 0 | 0 | 0 | 1.76 |  |
| Cam1 | 20260614 | 93 | 0 | 0 | 93 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260616 | 278 | 221 | 0 | 0 | 57 | 0 | 0 | 1.22 |  |
| Cam1 | 20260617 | 964 | 319 | 0 | 265 | 380 | 0 | 0 | 3.90 |  |
| Cam1 | 20260618 | 136 | 60 | 0 | 76 | 0 | 0 | 0 | 0.59 |  |
| Cam1 | 20260619 | 1,514 | 1,359 | 0 | 155 | 0 | 0 | 0 | 4.54 |  |
| Cam1 | 20260620 | 169 | 0 | 0 | 166 | 3 | 0 | 0 | 0.00 |  |
| Cam1 | 20260621 | 2,096 | 1,973 | 0 | 73 | 0 | 50 | 0 | 7.66 |  |
| Cam1 | 20260626 | 275 | 135 | 0 | 96 | 44 | 0 | 0 | 0.19 |  |
| Cam1 | 20260627 | 491 | 263 | 0 | 228 | 0 | 0 | 0 | 0.99 |  |
| Cam1 | 20260628 | 659 | 404 | 0 | 255 | 0 | 0 | 0 | 1.97 |  |
| Cam1 | 20260702 | 661 | 627 | 0 | 34 | 0 | 0 | 0 | 6.77 |  |
| Cam1 | 20260703 | 410 | 375 | 0 | 35 | 0 | 0 | 0 | 3.82 |  |
| Cam1 | 20260704 | 388 | 354 | 0 | 34 | 0 | 0 | 0 | 5.90 |  |
| Cam1 | 20260705 | 315 | 281 | 0 | 34 | 0 | 0 | 0 | 4.68 |  |
| Cam1 | 20260706 | 674 | 621 | 0 | 53 | 0 | 0 | 0 | 5.41 |  |
| Cam1 | 20260707 | 417 | 346 | 0 | 71 | 0 | 0 | 0 | 1.92 |  |
| Cam1 | 20260708 | 585 | 517 | 0 | 68 | 0 | 0 | 0 | 5.31 |  |
| Cam1 | 20260709 | 635 | 567 | 0 | 68 | 0 | 0 | 0 | 7.59 |  |
| Cam1 | 20260710 | 702 | 636 | 0 | 66 | 0 | 0 | 0 | 8.01 |  |
| Cam1 | 20260711 | 177 | 93 | 0 | 84 | 0 | 0 | 0 | 1.33 |  |
| Cam1 | 20260712 | 67 | 0 | 0 | 67 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260713 | 1,376 | 1,299 | 0 | 70 | 7 | 0 | 0 | 4.33 |  |
| Cam1 | 20260717 | 665 | 372 | 0 | 257 | 36 | 0 | 0 | 3.18 |  |
| Cam1 | 20260718 | 758 | 463 | 0 | 266 | 29 | 0 | 0 | 7.83 |  |
| Cam1 | 20260719 | 719 | 432 | 0 | 260 | 27 | 0 | 0 | 5.82 |  |
| Cam1 | 20260725 | 353 | 288 | 0 | 65 | 0 | 0 | 0 | 1.60 |  |
| Cam1 | 20260726 | 1,644 | 1,583 | 0 | 61 | 0 | 0 | 0 | 4.45 |  |
| Cam1 | 20260727 | 1,444 | 1,380 | 0 | 64 | 0 | 0 | 0 | 7.36 |  |
| Cam1 | 20260728 | 895 | 861 | 0 | 34 | 0 | 0 | 0 | 8.25 |  |
| Cam1 | 20260729 | 268 | 208 | 0 | 33 | 27 | 0 | 0 | 3.45 |  |
| Cam1 | 20260730 | 1,026 | 989 | 0 | 37 | 0 | 0 | 0 | 8.65 |  |
| Cam1 | 20260731 | 728 | 627 | 0 | 78 | 23 | 0 | 0 | 7.99 |  |
| Cam1 | 20260801 | 947 | 873 | 0 | 74 | 0 | 0 | 0 | 9.48 |  |
| Cam1 | 20260802 | 934 | 857 | 0 | 56 | 0 | 21 | 0 | 9.50 |  |
| Cam1 | 20260805 | 273 | 204 | 0 | 69 | 0 | 0 | 0 | 2.76 |  |
| Cam1 | 20260806 | 337 | 218 | 0 | 119 | 0 | 0 | 0 | 3.62 |  |
| Cam1 | 20260807 | 117 | 0 | 0 | 117 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260808 | 400 | 283 | 0 | 117 | 0 | 0 | 0 | 5.21 |  |
| Cam1 | 20260809 | 381 | 263 | 0 | 118 | 0 | 0 | 0 | 5.86 |  |
| Cam1 | 20260810 | 376 | 241 | 0 | 135 | 0 | 0 | 0 | 5.17 |  |
| Cam1 | 20260813 | 594 | 504 | 0 | 70 | 20 | 0 | 0 | 5.18 |  |
| Cam1 | 20260818 | 1,014 | 941 | 0 | 70 | 3 | 0 | 0 | 6.30 |  |
| Cam1 | 20260821 | 819 | 724 | 0 | 95 | 0 | 0 | 0 | 1.23 |  |
| Cam1 | 20260822 | 1,594 | 1,531 | 0 | 63 | 0 | 0 | 0 | 6.14 |  |
| Cam1 | 20260823 | 2,539 | 2,475 | 0 | 64 | 0 | 0 | 0 | 3.94 |  |
| Cam1 | 20260826 | 189 | 0 | 0 | 189 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260827 | 788 | 532 | 0 | 251 | 5 | 0 | 0 | 4.55 |  |
| Cam1 | 20260828 | 633 | 381 | 0 | 252 | 0 | 0 | 0 | 0.69 |  |
| Cam1 | 20260829 | 251 | 0 | 0 | 251 | 0 | 0 | 0 | 0.00 | yes |
| Cam1 | 20260904 | 56 | 40 | 0 | 16 | 0 | 0 | 0 | 0.03 |  |
| Cam1 | 20260906 | 7 | 0 | 0 | 7 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260908 | 64 | 0 | 0 | 64 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260909 | 61 | 0 | 0 | 61 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260915 | 33 | 0 | 0 | 33 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260916 | 171 | 15 | 0 | 156 | 0 | 0 | 0 | 0.05 |  |
| Cam1 | 20260917 | 229 | 0 | 0 | 229 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260918 | 358 | 0 | 0 | 358 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260919 | 356 | 15 | 0 | 308 | 33 | 0 | 0 | 1.51 |  |
| Cam1 | 20260920 | 312 | 0 | 0 | 312 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20260924 | 27 | 0 | 0 | 26 | 1 | 0 | 0 | 0.00 |  |
| Cam1 | 20260925 | 31 | 23 | 0 | 8 | 0 | 0 | 0 | 0.06 |  |
| Cam1 | 20260926 | 181 | 171 | 0 | 10 | 0 | 0 | 0 | 0.05 |  |
| Cam1 | 20260927 | 245 | 235 | 0 | 10 | 0 | 0 | 0 | 0.05 |  |
| Cam1 | 20260928 | 238 | 55 | 0 | 175 | 8 | 0 | 0 | 3.17 |  |
| Cam1 | 20260929 | 200 | 58 | 0 | 110 | 32 | 0 | 0 | 2.03 |  |
| Cam1 | 20261005 | 19 | 0 | 0 | 19 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20261006 | 63 | 0 | 0 | 63 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20261007 | 451 | 66 | 0 | 385 | 0 | 0 | 0 | 0.28 |  |
| Cam1 | 20261012 | 596 | 255 | 0 | 262 | 79 | 0 | 0 | 3.51 | yes |
| Cam1 | 20261015 | 99 | 11 | 0 | 88 | 0 | 0 | 0 | 0.15 |  |
| Cam1 | 20261017 | 226 | 144 | 0 | 82 | 0 | 0 | 0 | 3.86 |  |
| Cam1 | 20261018 | 493 | 410 | 0 | 83 | 0 | 0 | 0 | 8.71 |  |
| Cam1 | 20261019 | 524 | 461 | 0 | 63 | 0 | 0 | 0 | 5.96 |  |
| Cam1 | 20261020 | 415 | 353 | 0 | 62 | 0 | 0 | 0 | 4.39 |  |
| Cam1 | 20261101 | 73 | 0 | 0 | 73 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20261103 | 277 | 157 | 0 | 120 | 0 | 0 | 0 | 6.30 |  |
| Cam1 | 20261104 | 131 | 0 | 0 | 131 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20261105 | 96 | 2 | 0 | 94 | 0 | 0 | 0 | 0.01 |  |
| Cam1 | 20261106 | 164 | 35 | 0 | 69 | 60 | 0 | 0 | 0.74 |  |
| Cam1 | 20261111 | 102 | 0 | 0 | 102 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20261113 | 366 | 0 | 0 | 366 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20261115 | 207 | 0 | 0 | 207 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20261119 | 368 | 0 | 0 | 305 | 63 | 0 | 0 | 0.00 |  |
| Cam1 | 20261121 | 331 | 0 | 0 | 307 | 24 | 0 | 0 | 0.00 |  |
| Cam1 | 20261122 | 300 | 0 | 0 | 300 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20261201 | 304 | 0 | 0 | 304 | 0 | 0 | 0 | 0.00 |  |
| Cam1 | 20261202 | 5 | 5 | 0 | 0 | 0 | 0 | 0 | 0.01 |  |
| Cam1 | 20261208 | 94 | 9 | 0 | 85 | 0 | 0 | 0 | 0.36 |  |
| SPARC4 | 20260622 | 0 | 0 | 0 | 0 | 0 | 0 | 5 | 0.00 | yes |
| SPARC4 | 20260701 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 0.00 | yes |
| SPARC4 | 20260715 | 0 | 0 | 0 | 0 | 0 | 0 | 24 | 0.00 | yes |
| SPARC4 | 20260716 | 0 | 0 | 0 | 0 | 0 | 0 | 732 | 0.00 | yes |
| SPARC4 | 20260722 | 0 | 0 | 0 | 0 | 0 | 0 | 7,055 | 0.00 | yes |
| SPARC4 | 20260723 | 0 | 0 | 0 | 0 | 0 | 0 | 898 | 0.00 | yes |
| SPARC4 | 20260726 | 0 | 0 | 0 | 0 | 0 | 0 | 1,026 | 0.00 | yes |
| SPARC4 | 20260727 | 0 | 0 | 0 | 0 | 0 | 0 | 3,200 | 0.00 | yes |
| SPARC4 | 20260729 | 0 | 0 | 0 | 0 | 0 | 0 | 1,519 | 0.00 | yes |
| SPARC4 | 20260818 | 0 | 0 | 0 | 0 | 0 | 0 | 3,616 | 0.00 | yes |
| SPARC4 | 20260825 | 0 | 0 | 0 | 0 | 0 | 0 | 3,113 | 0.00 | yes |
| SPARC4 | 20260917 | 7,605 | 0 | 0 | 7,605 | 0 | 0 | 0 | 0.00 |  |
| SPARC4 | 20260918 | 6,472 | 0 | 0 | 6,460 | 12 | 0 | 0 | 0.00 |  |
| SPARC4 | 20260919 | 7,400 | 1,000 | 0 | 6,252 | 148 | 0 | 0 | 1.07 |  |
| SPARC4 | 20260920 | 7,625 | 0 | 12 | 7,613 | 0 | 0 | 0 | 0.00 |  |
| SPARC4 | 20260921 | 9,038 | 2,608 | 40 | 6,276 | 114 | 0 | 104 | 1.34 |  |
| SPARC4 | 20260922 | 446 | 0 | 12 | 434 | 0 | 0 | 0 | 0.00 |  |
| SPARC4 | 20260924 | 1,079 | 0 | 0 | 1,067 | 12 | 0 | 128 | 0.00 |  |
| SPARC4 | 20260925 | 3,119 | 1,984 | 0 | 1,063 | 72 | 0 | 0 | 3.69 |  |
| SPARC4 | 20260926 | 11,196 | 8,207 | 12 | 2,869 | 108 | 0 | 0 | 6.01 |  |
| SPARC4 | 20260927 | 8,520 | 6,902 | 0 | 1,520 | 98 | 0 | 0 | 2.72 |  |
| SPARC4 | 20260928 | 12,704 | 9,864 | 0 | 2,728 | 112 | 0 | 608 | 3.34 |  |
| SPARC4 | 20260929 | 9,797 | 6,020 | 0 | 3,713 | 64 | 0 | 296 | 0.25 |  |
| SPARC4 | 20260930 | 5,824 | 2,992 | 12 | 2,728 | 92 | 0 | 0 | 2.20 |  |
| SPARC4 | 20261002 | 0 | 0 | 0 | 0 | 0 | 0 | 11 | 0.00 | yes |
| SPARC4 | 20261005 | 764 | 0 | 0 | 764 | 0 | 0 | 61 | 0.00 |  |
| SPARC4 | 20261007 | 1,600 | 0 | 8 | 4 | 1,588 | 0 | 3,202 | 0.00 | yes |
| SPARC4 | 20261008 | 1,596 | 0 | 316 | 0 | 1,280 | 0 | 40 | 0.03 | yes |
| SPARC4 | 20261010 | 3,988 | 28 | 0 | 3,920 | 40 | 0 | 0 | 0.92 |  |
| SPARC4 | 20261011 | 1,608 | 0 | 0 | 1,600 | 8 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261012 | 160 | 0 | 0 | 160 | 0 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261013 | 488 | 0 | 0 | 0 | 488 | 0 | 0 | 0.00 | yes |
| SPARC4 | 20261020 | 7,538 | 1,863 | 5,022 | 109 | 544 | 0 | 320 | 0.90 | yes |
| SPARC4 | 20261021 | 18,197 | 17,097 | 0 | 1,096 | 4 | 0 | 0 | 1.45 |  |
| SPARC4 | 20261022 | 260 | 0 | 0 | 248 | 12 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261023 | 1,063 | 0 | 0 | 1,063 | 0 | 0 | 528 | 0.00 |  |
| SPARC4 | 20261024 | 1,075 | 0 | 12 | 1,063 | 0 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261025 | 1,409 | 0 | 0 | 1,397 | 12 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261026 | 5,537 | 2,611 | 2,302 | 604 | 20 | 0 | 643 | 8.04 |  |
| SPARC4 | 20261027 | 309 | 56 | 0 | 229 | 24 | 0 | 11 | 0.49 |  |
| SPARC4 | 20261028 | 265 | 0 | 0 | 265 | 0 | 0 | 260 | 0.00 |  |
| SPARC4 | 20261029 | 1,067 | 0 | 0 | 1,067 | 0 | 0 | 1 | 0.00 |  |
| SPARC4 | 20261030 | 7,999 | 6,700 | 12 | 1,055 | 232 | 0 | 0 | 3.20 |  |
| SPARC4 | 20261031 | 2,418 | 1,163 | 0 | 1,055 | 200 | 0 | 0 | 5.95 |  |
| SPARC4 | 20261101 | 278 | 0 | 0 | 266 | 12 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261102 | 1,140 | 532 | 0 | 604 | 4 | 0 | 0 | 0.68 |  |
| SPARC4 | 20261103 | 2,620 | 536 | 16 | 1,980 | 88 | 0 | 0 | 1.04 |  |
| SPARC4 | 20261104 | 924 | 0 | 0 | 924 | 0 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261105 | 4,544 | 0 | 0 | 4,524 | 20 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261106 | 4,376 | 208 | 0 | 3,920 | 248 | 0 | 0 | 2.24 |  |
| SPARC4 | 20261107 | 605 | 0 | 0 | 597 | 8 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261110 | 617 | 0 | 0 | 601 | 16 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261111 | 7,834 | 0 | 0 | 7,786 | 48 | 0 | 208 | 0.00 | yes |
| SPARC4 | 20261112 | 5,826 | 0 | 0 | 5,810 | 16 | 0 | 235 | 0.00 | yes |
| SPARC4 | 20261113 | 1,960 | 140 | 12 | 1,696 | 112 | 0 | 0 | 0.31 |  |
| SPARC4 | 20261114 | 3,924 | 2,048 | 0 | 1,816 | 60 | 0 | 0 | 4.12 |  |
| SPARC4 | 20261115 | 2,368 | 0 | 20 | 2,324 | 24 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261116 | 15,282 | 12,848 | 0 | 2,263 | 171 | 0 | 0 | 5.76 |  |
| SPARC4 | 20261117 | 9,352 | 5,624 | 12 | 3,300 | 416 | 0 | 0 | 5.06 |  |
| SPARC4 | 20261119 | 5,036 | 2,176 | 4 | 2,728 | 128 | 0 | 436 | 1.80 |  |
| SPARC4 | 20261121 | 369 | 0 | 20 | 341 | 8 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261122 | 341 | 0 | 0 | 341 | 0 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261123 | 0 | 0 | 0 | 0 | 0 | 0 | 5,523 | 0.00 | yes |
| SPARC4 | 20261126 | 821 | 0 | 0 | 821 | 0 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261127 | 833 | 0 | 12 | 821 | 0 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261201 | 5,980 | 0 | 0 | 5,904 | 76 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261207 | 1,067 | 0 | 0 | 1,067 | 0 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261208 | 9,164 | 1,024 | 0 | 7,964 | 176 | 0 | 0 | 1.41 |  |
| SPARC4 | 20261209 | 1,216 | 0 | 12 | 1,200 | 4 | 0 | 0 | 0.00 |  |
| SPARC4 | 20261210 | 3,924 | 0 | 0 | 3,920 | 4 | 0 | 34 | 0.00 |  |

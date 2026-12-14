# Plan: Changes Required to Make Cam1 Data Compatible with the LNA DXU Header Data Model

## Document control

| Field | Value |
|---|---|
| Document identifier | Not assigned |
| Title | Plan: Changes Required to Make Cam1 Data Compatible with the LNA DXU Header Data Model |
| File name | `20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md` |
| Version | 02 (matches `v02` in the file name) |
| Status | Draft |
| Author | Herpich F. R. |
| Institution | Brazilian National Laboratory for Astrophysics (LNA) |
| Effective date | 2026-12-14 |
| Review interval | At the end of each phase of section 8, at each decision of section 7, or at least every six months until all changes are closed |
| Classification | Internal |
| Related documents | `20261214_ROBOPD_ICD_Cam1-Header-Keywords_v02.md` (the keyword dictionary and validation rules this plan refers to); `20261214_ROBOPD_ICD_Cam2-Header-Keywords_v01.md` and `20261214_ROBOPD_ICD_Cam4-Header-Keywords_v01.md` (sibling ICDs for Cam2 and Cam4, same model and sync rules); `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` (sibling ICD for SPARC4); `20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md` (ingestion pipeline); `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` (DXU header standard); `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` (naming standard); `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` (DMS guidelines) |

This plan lists, keyword by keyword, how far the Cam1 data are from the LNA
DXU header data model (the primary table model plus the Cam1 model), and the
changes needed to close the distance: in the camera acquisition software, in
the legacy sync pipeline, in the models, in the ingestion and the database, and
in the data already stored. Cam1 is used at the BC060 and at the ZE060, so the
plan is written for the instrument; its evidence is the BC060 data of
2026-12-10 (section 1.4). Each change has a rationale, a priority, an owner
role, an acceptance criterion and its dependencies. The open decisions and a
phased plan close the document. The keyword dictionary, the validation rules
and the conformance checklist are in the ICD
`20261214_ROBOPD_ICD_Cam1-Header-Keywords_v02.md`.

## Revision history

| Version | Date | Author | Change description |
|---|---|---|---|
| 01 | 2026-12-10 | Herpich F. R. | Initial issue, draft. Same day: decision D4 taken; BKP-01 deferred to the production schema. 2026-12-11: SYN-01 in the sync and the OBSTYPE part of BKP-02 and BKP-03 done on dev; test, centring and focus frames excluded (see `docs/REPORT-cam1-obstype-patch-20261211.md`). |
| 02 | 2026-12-14 | Herpich F. R. | Decoupled from the telescope (System code ROBOPD); Cam1 legacy data may come from BC060 or ZE060; status of the sync items updated to lna-legacy-data-sync 0a53488; Cam2 and Cam4 share the model and the sync rules, see their ICDs. |

### Versioning of this document

This document follows the `vNN` rule of section 4 of
`20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md`. A new issue raises the
version to `vNN+1` in both the file name and the Version field of the document
control table, updates the date block of the file name and the effective date,
and adds one row to the revision history. The new issue is uploaded to the DMS
as a new version of the same DMS file, never as a separate document.

## 1. Purpose, scope and conventions

### 1.1 Purpose

To give the owners of the Cam1 data chain one agreed list of what must change
so that Cam1 data satisfy the DXU model at the source, not only after repair,
and so that the data already ingested are corrected.

### 1.2 Scope

In scope: the Cam1 raw frames and synced files of each telescope that carries
Cam1 (`/mnt/bc060` and `/mnt/sto01/bc060`, `/mnt/ze060` and
`/mnt/sto01/ze060`), the models `models/primary_table.csv` and
`models/cam1.csv` (and their JSON), `lnapgdb` ingestion and database schema
`dev` (and the other schemas that follow `dev`), and `lna-legacy-data-sync`
(`bc060_pipeline.py`). Out of scope: other instruments of the telescopes
(IAGPOL as an instrument, CAM IV), the `Lhires` folder, pixel-data quality and
photometric or astrometric calibration, pre-2000 data, and changes to the DXU
standard itself except where a Cam1 need is stated.

### 1.3 Conventions

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY have the following
meaning in this document:

| Word | Meaning |
|---|---|
| MUST, MUST NOT | An absolute requirement or prohibition |
| SHOULD, SHOULD NOT | A strong recommendation; a deviation needs a reason that the author can state |
| MAY | A permitted option |

Priorities: **P1** a change needed for the data to satisfy the model or to stop
a loss or corruption of data; **P2** a change needed for full DXU compliance;
**P3** an improvement. Owner roles are defined in section 1.5 and are roles,
not persons; the assignment of people is a decision of the LNA management.
Durations in section 8 are the author's estimates, not commitments.

### 1.4 Baseline and evidence

| Item | Value |
|---|---|
| `lnapgdb` | git commit `e09a764`, branch `dev` (`8a537fa` plus the CCDTEMP step of `sync_schema`, see ING-01); the survey and the database counts were taken before the step was run on dev on 2026-12-10 |
| `lna-legacy-data-sync` | git commit `b7455d7`, branch `main`, clean working tree |
| Database | schema `dev`, read-only queries on 2026-12-10, 70,617 Cam1 rows (`primary_table` joined to `cam1` on `id`) |
| Header survey | 4,888 raw and synced file pairs, all 165 nights with synced data, 5 to 30 per night, header reads only (details in the ICD, section 2.7); percentages from the survey are indicative, counts from the database are full counts |
| Logs | `~/logs/ingest_issues/cam1_<night>.jsonl` (165 files, backfill of 2026-12-09/10) and `~/logs/bc060_pipeline` |
| Reports | `docs/REPORT-bc060-resync-backfill-20261210.md`, `docs/REPORT-bc060-site-patch-20261210.md` |
| This issue (2026-12-14) | `lnapgdb` dev commit `739c8e1`; `lna-legacy-data-sync` main commit `0a53488` (the sync status recorded in sections 4.2 and 8) |

The database, survey, log and report rows of this table are the BC060 snapshot
of 2026-12-10; they were not re-surveyed for this issue.

### 1.5 Owner roles

| Role | Responsibility |
|---|---|
| Standards owner | Maintains the DXU header standard and the model CSVs, and decides changes of keywords, vocabularies and mandatory flags |
| Cam1 software maintainer | Maintains the Cam1 acquisition software (camera control and TCS interface) at the BC060 and the ZE060 |
| Sync maintainer | Maintains `lna-legacy-data-sync` and its timer |
| Ingestion developer | Maintains `lnapgdb` (models loader, validator, `sync_schema`, reports) |
| Database administrator | Applies schema changes to the schemas `dev`, `cyc`, `prod` |
| Observatory operations | The OPD staff and observers: observation plans, calendars, filter and instrument naming, data transfer |

## 2. Summary of the current state

### 2.1 What Cam1 data look like today

| Fact | Value |
|---|---|
| Scope of the figures | BC060 data of the 2026-12-10 snapshot (section 1.4); no ZE060 frame was found in /mnt/ze060 at the 2026-12-14 sync |
| Raw files in night directories | 70,633 (398.4 GB, 166 night directories, 2026-02-13 to 2026-12-08) |
| Files synced and ingested | 70,617 (165 nights); 16 raw files are CORRUPT (0 bytes or non-ASCII name) and not synced |
| Rejected by the ingestion | 0 of 70,617 |
| Model keywords (74) by origin in the raw header | 35 present under the model name; 14 present under another name (synonyms handled by the sync); 25 not produced by the camera at all |
| Of the 25 not produced | 12 are filled by the sync with real values (INSTMODE, FOCRED, SITEID, OBSLONG, OBSLAT, OBSALT, PROPID, PI-COI, FILENAME, MJD-END, CHECKSUM, DATASUM); 13 are written blank (PROPOSAL, OBSTYPE, DATEFILE, UTTIME, UTDATE, TCSDATE, WEIGHT, BLANK, DATE-END, TIMESYS, OBID, PRODCATG, BUNIT) |
| Model keywords NULL on all rows | 14, the 13 above plus OBSERVER (the sync moves the raw text to a HIERARCH card) |
| Ingestion issue aggregates (backfill) | 42 ERROR aggregates, all range violations of sentinels: TELFOCUS 2,663 files (20 nights) and CCDTEMP 1,149 files (22 nights), both set to NULL; WARNING aggregates for every blank card; 45 RA and 20 DEC values not convertible to degrees |
| `OBSTYPE` | NULL on all 70,617 rows although it is `mandatory y` |
| EQUINOX NULL | 1,941 rows (frames without telescope-control data) |

### 2.2 The three layers compared

| Layer | What it does for Cam1 | Limit |
|---|---|---|
| (1) Camera acquisition software | Writes the frame with Andor-style cards, text numbers with decimal commas, a composite INSTRUME, no site, no OBSTYPE, placeholders and sentinels for missing values | Not under LNA data-model control; changing it is the target state but needs the software maintainer |
| (2) Sync pipeline | Renames keywords, converts types, splits INSTRUME, writes site, PROPID, PI-COI, FOCRED, FILENAME, checksums | Repairs only what it was coded to repair; cannot know OBSTYPE; keeps sentinels and spelling variants; drops EXTEND |
| (3) DXU model and ingestion | Refuses a file only for a missing mandatory card, a non-nullable keyword without value, an unreadable file or a wrong INSTRUME; everything else is nulled with a log entry | Cannot tell a wrong but well-formed value from a right one (DETECTOR, FILTER, RA 00:00:00) |

## 3. Gap analysis, keyword by keyword

How to read: column (1) is what the Cam1 acquisition software writes in the
raw header, (2) what the sync repairs, (3) what the model requires and the
ingestion result. "Gap" classes: MISSING (not written), MISNAMED (written
under another name), FORMAT (wrong text format), TYPE (wrong FITS type),
SENTINEL (placeholder number for "no value"), SPELLING (inconsistent
spellings), BLANK (blank card), DUPLICATE, SEMANTICS (the card means something
else than the model says), STRUCTURE (FITS structure) and OK (no gap). The last
column gives the change identifiers of section 4. Counts: "n/4,888" are
survey files, bare counts are database rows of 70,617.

### 3.1 Structure and provenance

| ID | Keyword | (1) Camera writes | (2) Sync repairs | (3) Model and ingestion result | Gap | Change |
|---|---|---|---|---|---|---|
| G01 | SIMPLE, BITPIX, BSCALE, BZERO, NAXIS, NAXIS1, NAXIS2 | Present; BITPIX 16, BSCALE 1, BZERO 32768 as integers; sizes from the data | Keeps; BZERO converted to float | OK. SIMPLE, BITPIX, BSCALE, BZERO are `n` in the model (the standard says `y`); NAXIS* are `y` | OK | MOD-02 |
| G02 | NAXIS3 | Present on 215/4,888 (kinetic cubes, NAXIS = 3 on 1,103 rows) | Keeps | Not in the model; ignored (legacy) | OK (not modelled) | MOD-06 |
| G03 | EXTEND | `T` on 4,888/4,888 | Dropped by the rewrite: 0/4,888 synced headers have it | `n`, default `T` (standard: `y`); WARNING "missing, substituting default" on all 70,617 files | STRUCTURE | SYN-02, CAM-07, MOD-02 |
| G04 | DATE | Present, `YYYY-MM-DDTHH:MM:SS`; equals DATE-OBS cut to seconds on 4,888/4,888 | Keeps | `n` (standard: `y`); model says "Date the file was written", the card is the exposure start | SEMANTICS | CAM-06, MOD-04, D8 |
| G05 | CHECKSUM, DATASUM | Absent | Written by astropy at write time; copy verified; CHECKSUM recomputed by the 2026-12-10 site patch | `y`, non-nullable; present on all rows; 10 DATASUM values are shared by several files (423 rows share 4294705147) | OK | CAM-07 |
| G06 | FILENAME | No FILENAME card; IMAGE holds the name without directory or extension | Builds `<raw sub-path>/<file name>.fits` | `y`, non-nullable; unique on all 70,617 rows today. The old sync wrote duplicates (24 files in 11 values, e.g. `X.fits` and `X.001.fits`, 4 `science` frames); not unique by rule | OK (DUPLICATE risk) | CAM-07 |
| G07 | ORIGIN | Absent, except `NOAO-IRAF FITS Image Kernel July 2003` on 6/4,888 (files saved through IRAF) | Default `LNA` if absent; keeps the IRAF text | 168 rows hold the IRAF string, the other 70,449 hold `LNA`; the model says "Who delivers the data" | SEMANTICS | SYN-08 |
| G08 | COMMENT | Two standard FITS comment cards | Keeps | Column holds 26 distinct truncated fragments of the card text; cause in the ingestion, not in the header | OK (ingestion defect) | ING-03 |
| G09 | File validity | 16 raw files unusable: 15 of 0 bytes, 1 with a non-ASCII name (`26nov21`) | Marks CORRUPT, does not sync | Not seen by the ingestion | MISSING data | BKP-06, CAM-07 |

### 3.2 Instrument, detector and telescope

| ID | Keyword | (1) Camera writes | (2) Sync repairs | (3) Model and ingestion result | Gap | Change |
|---|---|---|---|---|---|---|
| G10 | INSTRUME | Composite, 24 spellings in the sample: `Cam1+Ikon`, `Cam1+Ixon + Pol`, `Cam1+IKon+RF`, `Cam1+ IAGPOL + iXon 4335 + RF`, `Cam1+Ikon 13740`, ... (order of tokens and case vary) | First token `Cam1`; raw kept in `INST INSTRUME` | `y`; run restricted to `Cam1`; OK after the sync | FORMAT | CAM-04 |
| G11 | DETECTOR | Blank on 4,831/4,888; `DZ936_FS,BR` on 57 (also in HEAD) | Overwritten by the token after `Cam1+`, spelling kept | `y`, non-nullable. 7 spellings in the DB: Ikon 36,678; Ixon 19,912; IkonL 6,407; IKon 5,771; IAGPOL 999; `Ikon 13740` 573; `IKon13740` 277. The token disagrees with CCDSERN: serial 4335 (iXon) with Ikon/IKon on 5,654 rows, serial 13740 (iKon) with Ixon on 284 rows | SPELLING, wrong value | SYN-04, CAM-04, MOD-03, D5 |
| G12 | INSTMODE | Absent | `PHOTOPOLARIMETRY` when a `POL` token exists, else `PHOTOMETRY` | `y`. The 999 rows whose INSTRUME names `IAGPOL` instead of `Pol` are written PHOTOMETRY | MISSING, wrong value | SYN-04, CAM-04 |
| G13 | TELESCOP | `0.60m(BC)` 2,957/4,888; `0.60m(BC) focal reducer` 1,899; `1.60m focal reducer` 32 (a typo); the first survey of the old sync also found `None` on 228 files of one night | BC060 on all BC060 files (WARNING when unmapped; per-telescope profile of the sync since 0a53488 maps `Zeiss` to ZE060); raw kept in `TEL TELESCOP` | `n`; BC060 on 70,617 rows | SPELLING | CAM-04 |
| G14 | FOCRED | Absent; encoded in TELESCOP (`focal reducer`) or an `RF` token of INSTRUME | Derived | `n`; true 29,404, false 41,213. PLATESCL and FOCRED disagree on 3,828 rows (FOCRED true, PLATESCL 0.34) and PLATESCL is 0.36 on 233 rows | MISSING, inconsistent | SYN-09, CAM-09 |
| G15 | PLATESCL | Present (0.34, 0.68, 0.36) | Converts | `n`, non-nullable, range 0 to inf; OK in format | OK | CAM-09 |
| G16 | CCDSERN, NFRAMES, ACSVRSN | `SERNO`, `FRMCNT`, `DLLVER` | Synonyms | Present on all rows. ACSVRSN holds the Andor SDK DLL version 2.102.30024.0, the model description names the S4ACS software | MISNAMED | CAM-04, MOD-04 |

### 3.3 Observation program and type

| ID | Keyword | (1) Camera writes | (2) Sync repairs | (3) Model and ingestion result | Gap | Change |
|---|---|---|---|---|---|---|
| G17 | OBSTYPE | Absent (no OBSTYPE, no IMAGETYP) | Writes a blank card | `y`; allowed OBJECT, ZERO, FLAT, DARK, FOCUS, COMP. Blank card passes the presence check; NULL on all 70,617 rows with a WARNING each | MISSING | SYN-01, CAM-01, MOD-01, D4 |
| G18 | OBJECT | Free text, 323 distinct values in the DB; calibration frames named `bias`, `Bias`, `BIAS`, `baias`, `BAIS`, `flat`, `FLAT`, `dflat`, `foco` | Keeps (ASCII) | `n`; the only source from which OBSTYPE can be inferred (flat 10,160 and bias 8,659 rows by exact lower-case name) | SPELLING | SYN-01 |
| G19 | FILTER | Wheel labels F0..F4 or names; blank on 324/4,888; spellings `Clear`/`clear`, `Metano`/`METANO`/`metano`/`ch4`, `Vv`, `Ha_narrow#1`, `Ha_wide#2`, `1` | Keeps; blank stays blank | `y`, nullable: NULL on 2,002 rows (39 nights); 21 distinct non-null values | BLANK, SPELLING | CAM-09, SYN-07, MOD-05, D9 |
| G20 | PROPID, PI-COI, PROPOSAL | Absent | PROPID and PI-COI from the OPD calendar; PROPOSAL blank | `PROPID` `y`: `UNKNOWN` on 973 rows (6 nights), `Engineering` on 1,386; PI-COI `UNKNOWN` on 973; PROPOSAL NULL | MISSING | CAM-05, BKP-07 |
| G21 | OBSERVER | Free text of the observers, absent on 120/4,888 files | Moves it to the HIERARCH card `OPER OBSERVER`; OBSERVER blank | `n`; NULL on all rows (personal names, so a data-protection decision) | MISNAMED | SYN-07, CAM-05, D6 |

### 3.4 Site, time and pointing

| ID | Keyword | (1) Camera writes | (2) Sync repairs | (3) Model and ingestion result | Gap | Change |
|---|---|---|---|---|---|---|
| G22 | SITEID, OBSLONG, OBSLAT, OBSALT | Absent. (Earlier sync versions produced `-99` and sexagesimal text such as `-45:34:57`; the latter broke 190 inserts on 20260213 until the validator learned to convert it) | Constants OPD, -45.5825, -22.534444444444446, 1864.0 | `n`, ranges -180..180, -90..90, 0..inf; OPD and the constants on all 70,617 rows (after the 2026-12-10 site patch) | MISSING | CAM-05 |
| G23 | DATE-OBS | `YYYY-MM-DDTHH:MM:SS.sss` on 4,888/4,888; equals FRAME | Keeps; MJD-OBS recomputed from it | `y`, non-nullable; OK. The time scale is not declared (TIMESYS blank); JD minus DATE-OBS is -0.77 s median (range -2.07 to -0.29 s over 600 pairs), consistent with UTC. 12 values repeat (companion frames) | OK (scale undeclared) | CAM-06, D8 |
| G24 | UTDATE, UTTIME, DATE-END, DATEFILE, TCSDATE, TIMESYS | Absent | Blank cards | `n`; NULL on all rows; UTDATE, UTTIME, DATE-END and TIMESYS can be derived from DATE-OBS and EXPTIME | MISSING | SYN-06, CAM-06 |
| G25 | MJD-OBS, MJD-END | `JD` text (5 decimals) | MJD-OBS from DATE-OBS; MJD-END = MJD-OBS + EXPTIME/86400 | `n`; present on all rows | MISNAMED | CAM-04 |
| G26 | EXPTIME, TEXPTIME | `EXPTIME` and `EXPOSURE` as text with a decimal comma (`1,50000`); bias frames at `0,00001` | Converts both to float | `n`; OK after the sync. 8,141 rows at or below 1e-4 s and 24 rows at 0 | TYPE, FORMAT | CAM-02 |
| G27 | RA, DEC | Sexagesimal text `HH:MM:SS` and `+-DD:MM:SS`; `00:00:00` when no pointing (4,886 rows); blank on 91/4,888; DEC with a stray final dot (2,496 rows); RA with a stray dot or comma (81 rows) | Keeps the text | `y`, nullable string; the model description says "deg". `ra_deg` NULL on 1,986 rows and `dec_deg` NULL on 1,961 (1,941 blank, 45 RA and 20 DEC unconvertible). The `00:00:00` placeholder converts to 0 degrees and is stored as a real position | FORMAT, SENTINEL | CAM-03, CAM-08, SYN-05, MOD-04 |
| G28 | EQUINOX | `EPOCH` `2000.0`; `0000.0` on 613/4,888; blank on 91; a date `19/06/26` on 3 rows | Keeps | `n`; `0000.0` on 4,884 rows (no pointing); NULL on 1,941; text on 3 | MISNAMED, SENTINEL | CAM-03, SYN-05 |
| G29 | AIRMASS | Text `1.150`; blank on 91 | Converts to float | `n`, range 1..inf; 1.0 on 3,180 rows and 1.043 on 14,884 rows (repeated control-system values); NULL on 1,944 | TYPE, suspect values | CAM-10 |
| G30 | TCSHA, LST | `HA` as `[-]H:MM:SS`, `ST` as `HH:MM:SS`; non-time text such as `TEMP=9,4` (3 rows) and `WS_DEFAULT=OFF` (3 rows) | Keeps | `n`, free string; the garbage is stored | MISNAMED, FORMAT | CAM-08, SYN-05 |
| G31 | TELFOCUS | `FOCUSVAL` text; `-9999999` on 279/4,888 | Converts to integer; keeps the sentinel | `n`, range 0..inf: ERROR plus WARNING, NULL, on 2,663 rows (20 nights); blank on 1,941 more | SENTINEL | CAM-03, SYN-03, ING-05, D3 |

### 3.5 Environment and detector settings

| ID | Keyword | (1) Camera writes | (2) Sync repairs | (3) Model and ingestion result | Gap | Change |
|---|---|---|---|---|---|---|
| G32 | PRESSURE, EXTTEMP, HUMIDITY | `W-BAR`, `W-TEMP` with decimal comma, `W-HUM`; value 1 on a stuck sensor; blank on 91 | Synonyms, converts | `n`; value 1.0 on 242 (PRESSURE), 90 (EXTTEMP) and 25 (HUMIDITY) rows, inside the model ranges, so accepted; NULL on 1,941 | MISNAMED, suspect values | CAM-04, CAM-10, SYN-10 |
| G33 | CCDTEMP | `TEMP` text with decimal comma; `-999` on 80/4,888 | Converts to float; since 0a53488 (2026-12-14) writes -999 as NULL; before, kept the sentinel | Range -180..25: ERROR plus WARNING, NULL, on 1,149 rows (22 nights). The DB column `dev.cam1."CCDTEMP"` was `integer` although the model says `float`, so the values stored up to 2026-12-10 are rounded (-59.8 stored as -60, -58.5 as -59); since commit `e09a764` the column is `double precision` (run on dev 2026-12-10) and new values keep their decimals, but the stored values stay rounded until BKP-01 | SENTINEL, TYPE (DB) | CAM-03, SYN-03, ING-01, BKP-01 |
| G34 | GAIN, RDNOISE, VSHIFT, PREAMP, HBIN, VBIN, READTIME | Text numbers; VSHIFT is `76,95` on one camera and `12.9E-06` on the other | Converts | OK in type. VSHIFT differs by six orders of magnitude between the cameras (76.95 and 1.29e-05) with no unit in the raw header; the model gives ms | TYPE, SEMANTICS | CAM-02, MOD-04 |
| G35 | EMGAIN, VCLKAMP | `EMREALGN` 0; `VCLKAMP` integer 0 | Synonym; text `0` | VCLKAMP is `string` with a description that lists Normal, +1..+4 | MISNAMED, SEMANTICS | CAM-04, MOD-04 |

### 3.6 Sentinels and placeholders in one table

| Keyword (raw name) | Value written | Where it ends | Files affected |
|---|---|---|---|
| CCDTEMP (`TEMP`) | -999 | NULL. Written as NULL by the sync since 0a53488 (2026-12-14); before that, NULL by the range rule (ERROR logged) | 1,149 rows; 80/4,888 (files synced before 0a53488) |
| TELFOCUS (`FOCUSVAL`) | -9999999 | NULL (range rule, ERROR logged) | 2,663 rows; 279/4,888 |
| OBSLONG | -99 (old sync only) | Replaced by the site constants | Historical; 0 now |
| RA, DEC | `00:00:00` | Stored as a position (0 deg) | 4,886 rows |
| EQUINOX (`EPOCH`) | `0000.0` | Stored | 4,884 rows |
| AIRMASS | 1.000, 1.043 repeated | Stored | 3,180 and 14,884 rows |
| PRESSURE, EXTTEMP, HUMIDITY | 1 | Stored | 242, 90, 25 rows |
| UNSTTEMP (not modelled) | -999 | Ignored | 4,808/4,888 |

### 3.7 Directory and naming gaps

| ID | Topic | Finding | Change |
|---|---|---|---|
| G36 | Night folder versus DATE-OBS | Folder `YYYYMMDD` is the local night. DATE-OBS has the same date on 25,194 rows, the next date on 45,418 and another date on 5 rows (20260514: 1 frame dated 2026-04-22; 20260611: 4 frames dated 2026-06-10). A SPARC4-style rule would refuse those 5 | ING-04, D1 |
| G37 | Raw folder names | `yyMMMdd` with Portuguese months; non-night folders `Lhires` (116 `.fit` files), `lixo`, `remoto_BC`, `remoto_CAMIV` | None (sync ignores them) |
| G38 | File names | Free in raw (`science_1546.fits`); one name with a non-ASCII character; companions `X.001.fits` (8 pairs) with a 101 x 101 frame and the same IMAGE and FRAME | CAM-07 |
| G39 | Observer night logs | 9 `.txt` night logs sit in the raw night folders (for example `obslog_noite26set20.txt`); they are not parsed and are a possible source of OBSTYPE, OBSERVER and FILTER | SYN-01, D4 |
| G40 | Standard workbook versus models | The workbook `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` (sheets `primary` and `cam1`) is behind the models: CCDTEMP integer with range -80..25 (model float, -180..25, since 2026-09-23), EXTTEMP -20..40 (model -60..60), OBSTYPE list without COMP, UTDATE Float (model string); `Default` column holds examples | MOD-07 |

## 4. Required changes

Every change has a priority (section 1.3), an owner role (section 1.5), an
acceptance criterion that can be checked, and the changes it depends on. "dev"
means the schema `dev`; every database change MUST be repeated on the schemas
that follow `dev` after it is accepted there.

### 4.1 (i) Camera and acquisition software (target state, preferred)

Changes at the source remove the need for repair later. They are preferred
because the data then satisfy the model without interpretation. They are
slower, because the software is outside the control of the data chain.

| ID | Change | Rationale | Pri. | Owner | Acceptance criterion | Depends on |
|---|---|---|---|---|---|---|
| CAM-01 | The software MUST write OBSTYPE with one of OBJECT, ZERO, FLAT, DARK, FOCUS, COMP, set from the image type the observer selects (bias = ZERO, shutter-closed dark = DARK) | G17: no frame carries the type; the keyword is mandatory in the standard | P1 | Cam1 software maintainer | On a test night, 100 % of frames have OBSTYPE in the vocabulary and the ingestion logs no OBSTYPE blank-value aggregate for the night | D4 |
| CAM-02 | The software MUST write numeric values as FITS numbers, with a decimal point and the unit of the model, never as text: EXPTIME, EXPOSURE, TEMP, UNSTTEMP, GAIN, RDNOISE, VSHIFT, HBIN, VBIN, AIRMASS, JD, FOCUSVAL, W-BAR, W-TEMP, W-HUM. VSHIFT MUST use one unit on both cameras | G26, G34: text with decimal comma and mixed units are repaired only by the sync | P2 | Cam1 software maintainer | On a test night, astropy returns int or float (not str) for each of these cards on 100 % of frames; VSHIFT values of the two cameras are in the same unit | |
| CAM-03 | The software MUST NOT write sentinels or placeholders (-999, -9999999, `00:00:00` pointing, EPOCH `0000.0`, weather value 1). An unavailable value is written as a blank (undefined) card | G27 to G33, section 3.6: placeholders are stored as real values or become ERROR entries | P1 | Cam1 software maintainer | On a test night, no frame has TEMP = -999, FOCUSVAL = -9999999, RA = `00:00:00` with EPOCH `0000.0`, or PRESSURE below 500; the ingestion log has no range ERROR for CCDTEMP or TELFOCUS | D3 |
| CAM-04 | The software SHOULD write the model keywords under their model names: INSTRUME `Cam1` only; DETECTOR from a controlled list consistent with SERNO; TELESCOP of the telescope that carries the camera (`BC060` or `ZE060`); FOCRED (T/F); INSTMODE; CCDTEMP, TEXPTIME, EMGAIN, CCDSERN, NFRAMES, ACSVRSN, EQUINOX, MJD-OBS, LST, TCSHA, TELFOCUS, PRESSURE, EXTTEMP, HUMIDITY | G10 to G16, G25, G30 to G32, G35: 14 model keywords arrive under another name and 3 arrive in a form the sync must split | P2 | Cam1 software maintainer | On a test night, every one of these keywords is present in the raw header with the model type, and the sync mapping rules for them are not exercised | D5 |
| CAM-05 | The software or the observation plan SHOULD supply SITEID, OBSLONG, OBSLAT, OBSALT, PROPID, PI-COI, PROPOSAL and OBSERVER in the header | G20 to G22: the sync takes them from constants and the OPD calendar | P2 | Cam1 software maintainer; Observatory operations | A test night has these keywords with real values in the raw header | D6 |
| CAM-06 | The software SHOULD write TIMESYS `UTC` (after confirming the clock, decision D8), UTDATE, UTTIME, DATE-END, and DATE as the time the file was written | G04, G23, G24 | P2 | Cam1 software maintainer | On a test night, DATE-OBS, UTDATE, UTTIME and TIMESYS agree and DATE is later than DATE-END | D8 |
| CAM-07 | The software SHOULD write EXTEND, CHECKSUM and DATASUM, a unique FILENAME card, ASCII file names and no 0-byte files (an aborted exposure MUST NOT leave an empty file) | G03, G05, G06, G09, G38 | P2 | Cam1 software maintainer | A test night has the three cards on all frames; 0 files of 0 bytes; names match `^[A-Za-z0-9._-]+$` | |
| CAM-08 | The telescope-control interface MUST write RA, DEC, TCSHA and LST in full format (`HH:MM:SS.s`, `+-DD:MM:SS.s`, `[-]HH:MM:SS`) without truncation and without status text in the field | G27, G28, G30: 81 RA and 2,496 DEC values truncated, 6 values with text such as `TEMP=9,4` and `WS_DEFAULT=OFF` | P1 | Cam1 software maintainer | A test night has 0 RA, DEC, HA or ST values that fail the pattern of the ICD checklist C11; dev `ra_deg` NULL count equals the blank RA count | |
| CAM-09 | The software SHOULD take FILTER from the filter-wheel table (one spelling per filter, never blank on an OBJECT frame) and keep PLATESCL consistent with FOCRED | G14, G19: 2,002 blank FILTER, 21 spellings, 4,061 rows with inconsistent plate scale | P2 | Cam1 software maintainer; Observatory operations | A test night has 0 blank FILTER on OBJECT frames; FILTER values are in the agreed list; PLATESCL 0.34 only with FOCRED F and 0.68 only with FOCRED T | D9 |
| CAM-10 | The telescope-control and weather interfaces SHOULD stop writing frozen values (AIRMASS repeated, PRESSURE 1) and write a blank when the source is unavailable | G29, G32 | P3 | Cam1 software maintainer | A test night has no run of identical AIRMASS values across more than 10 frames with different RA and DEC | CAM-03 |

### 4.2 (ii) Legacy sync pipeline (`bc060_pipeline.py`, interim)

The sync is the interim repair layer for the data already in the raw trees and
for new data until the camera changes. Status 2026-12-14: the sync runs one
profile per telescope (BC060 and ZE060: paths, state database, site, calendar
columns, telescope fallback) since commits 40922d2 and 0a53488 of
`lna-legacy-data-sync`. Each rule below MUST log what it
changed, at WARNING level, with the file name, so that the repair can be
audited, and MUST NOT modify the raw tree.

| ID | Change | Rationale | Pri. | Owner | Acceptance criterion | Depends on |
|---|---|---|---|---|---|---|
| SYN-01 | Derive OBSTYPE from OBJECT, IMAGE and the file name (bias, baias, bais, zero to ZERO; flat, dflat, domeflat, skyflat to FLAT; dark to DARK; foco, focus to FOCUS; comparison-lamp names to COMP) with EXPTIME as a check, and OBJECT for everything else. A frame that matches no rule MUST be left blank and logged as UNRESOLVED, never set to OBJECT by default. Status 2026-12-11: in the sync (rule table v3, keyed by INSTRUME); test, centring and focus frames are excluded and not copied; 92 frames stay blank. The observer review and the 300-frame sample check are not done | G17, G18: only source of the type; 8,739 bias-like and 11,376 flat-like names exist | P1 | Sync maintainer | The rule table is reviewed by an observer; on a 300-frame random sample from all nights 0 frames are mislabelled; the count of UNRESOLVED frames per night is logged; the ingestion shows no OBSTYPE ERROR | D4 |
| SYN-02 | Keep EXTEND (write `EXTEND = T`) in the rewritten primary HDU | G03: raw has it, the synced file loses it | P2 | Sync maintainer | `fits.getheader` of 100 new synced files has EXTEND; the ingestion logs no "EXTEND is missing" WARNING | |
| SYN-03 | Replace sentinels and placeholders by blank before writing: CCDTEMP -999, TELFOCUS -9999999 (status 2026-12-14: CCDTEMP part done in the sync by 0a53488, TELFOCUS part open) | G31, G33, section 3.6: today the ingestion logs ERROR for them | P2 | Sync maintainer | New synced files have 0 CCDTEMP = -999 and 0 TELFOCUS = -9999999 and the ingestion logs 0 range ERRORs for these keys | D3 |
| SYN-04 | Normalize INSTRUME tokens: DETECTOR from a controlled list, using SERNO to decide when the token disagrees (log it); treat the token `IAGPOL` as the polarimeter (INSTMODE PHOTOPOLARIMETRY, not as DETECTOR) | G11, G12: 7 spellings, 5,938 rows where token and serial disagree, 999 rows with IAGPOL as detector | P1 | Sync maintainer | New synced files: DETECTOR has only the agreed names; DETECTOR agrees with CCDSERN on 100 %; 0 DETECTOR `IAGPOL` | D5 |
| SYN-05 | Repair text values: strip a final stray dot or comma from RA and DEC; set RA, DEC to blank when `00:00:00` comes with EPOCH `0000.0`; set EQUINOX to blank for `0000.0` and for a date-like value; set TCSHA and LST to blank when not `[-]H:MM:SS` | G27, G28, G30 | P2 | Sync maintainer | New synced files: 0 RA or DEC with a trailing dot or comma, 0 `00:00:00` pairs with EPOCH `0000.0`, 0 non-time TCSHA or LST; the RA, DEC blank count equals the count of frames without TCS data | |
| SYN-06 | Derive UTDATE, UTTIME, DATE-END from DATE-OBS and EXPTIME, and set TIMESYS `UTC`, once decision D8 confirms the scale | G24 | P2 | Sync maintainer | New synced files have the four keywords and `UTDATE` equals `DATE-OBS[:10]` | D8 |
| SYN-07 | Copy the raw OBSERVER text to OBSERVER if decision D6 allows; map FILTER spellings to the agreed list (Clear for clear, one name for Metano, METANO, metano, ch4) | G19, G21 | P3 | Sync maintainer | New synced files have OBSERVER non-blank when the raw card exists; FILTER has only agreed spellings | D6, D9 |
| SYN-08 | Set ORIGIN to `LNA` and keep the raw ORIGIN of IRAF-saved files in a HISTORY card | G07 | P3 | Sync maintainer | No synced file has ORIGIN other than `LNA` | |
| SYN-09 | Log a WARNING when PLATESCL and FOCRED disagree (PLATESCL 0.34 with FOCRED true, 0.36) | G14: 4,061 rows | P3 | Sync maintainer | The sync log lists the frames; the count of disagreeing frames per night is reported in the sync log | |
| SYN-10 | Set PRESSURE to blank when it is below 500 mb, and blank the three weather keywords of a frame whose three values are all 1; the rule set is closed by decision D12 | G32 | P3 | Sync maintainer | New synced files: 0 PRESSURE below 500; the rule is documented in the sync README | D12 |
| SYN-11 | Report the 0-byte and non-ASCII raw files of each night (list in the sync log summary and in the daily digest; status 2026-12-14: the per-telescope list `<telescope>_corrupt_files.tsv` is written by the sync in 0a53488, the digest part and the check of the 16 known files are not verified) | G09: the 16 files are logged but not reported | P3 | Sync maintainer | The 16 known files appear in a report; a new 0-byte file appears in the next day's report | |

### 4.3 (iii) Models (`models/cam1.csv`, `models/primary_table.csv`)

The CSV files are the source; the JSON files are regenerated from them with
`resources/build_json_tables.py`. Changes that touch a primary-model keyword
affect every instrument and MUST be agreed with the standards owner.

| ID | Change | Rationale | Pri. | Owner | Acceptance criterion | Depends on |
|---|---|---|---|---|---|---|
| MOD-01 | After SYN-01 and CAM-01 are in place and back-processing BKP-02 is done, set OBSTYPE `Nullable` to FALSE in `primary_table.csv` so that a blank type refuses the file | G17: today a blank card passes the presence check | P2 | Standards owner; Ingestion developer | Regenerated JSON has `nullable: false` for OBSTYPE; a test file with a blank OBSTYPE is refused; all ingested rows have OBSTYPE | SYN-01, BKP-02, D4 |
| MOD-02 | Restore `mandatory y` for SIMPLE, BSCALE, BZERO, BITPIX, EXTEND and DATE as in the DXU standard, after the data satisfy them | G01, G03, G04: the six are `n` pending the standardization of the observatory headers | P2 | Standards owner | CSV and JSON show `y` for the six; 100 % of Cam1 synced files have the six cards; the standard xlsx and the model CSV agree on the mandatory column | SYN-02, BKP-02, D2 |
| MOD-03 | Add an `allowed_values` list to DETECTOR in `cam1.csv` with the controlled names | G11: case-sensitive enumeration refuses or nulls the variants | P2 | Standards owner | JSON has the list; a file with `IKon13740` is not accepted as is | SYN-04, D5 |
| MOD-04 | Correct descriptions that do not match Cam1 data: RA and DEC (sexagesimal or decimal text, not degrees), ACSVRSN (camera SDK version), VCLKAMP, DATE (exposure start or file write), VSHIFT (unit) | G04, G16, G27, G34, G35 | P3 | Standards owner | The CSV and the standard xlsx carry the new descriptions | D8 |
| MOD-05 | Add an `allowed_values` list to FILTER in `cam1.csv` (optional) | G19 | P3 | Standards owner | JSON has the list | D9 |
| MOD-06 | Add an optional integer NAXIS3 (kinetic cube length) to the primary model or to `cam1.csv` | G02: 1,103 rows have a cube; the number of frames is not queryable | P3 | Standards owner | The keyword exists and is populated from the headers of cubes | D11 |
| MOD-07 | Bring the sheets `primary` and `cam1` of the DXU standard workbook in line with the models (CCDTEMP float -180..25, EXTTEMP -60..60, OBSTYPE with COMP, UTDATE string, `range:` wording, `Default` versus `Example` columns) and issue the workbook as a new version | G40: the workbook and the models disagree on 4 keywords | P3 | Standards owner | A keyword-by-keyword comparison of the workbook sheets and the CSV files shows 0 differences in mandatory, type, nullable and allowed values | MOD-02 |

### 4.4 (iv) Ingestion and database (`lnapgdb`, `sync_schema`)

| ID | Change | Rationale | Pri. | Owner | Acceptance criterion | Depends on |
|---|---|---|---|---|---|---|
| ING-01 | Done (commit `e09a764`, run on dev 2026-12-10). Retype `dev.cam1."CCDTEMP"` from integer to double precision through an idempotent step of `sync_schema` in `lnapgdb/model.py`, then run `--sync-schema` on dev. Commit `e09a764` adds such a step (`lnapgdb/model.py:_sync_ccdtemp`, called from `sync_schema` after `_sync_file_identity`; it retypes every smallint, integer or bigint CCDTEMP column of the schema: sparc4, cam1, echarpe) and it was run on dev on 2026-12-10; the three columns are now `double precision` (read-only check of `information_schema`, 2026-12-10). The values stored before the run stay rounded, see BKP-01 | G33: the model was widened to float on 2026-09-23 (commit 978d08a) but `create_all` never alters a column, so the column stayed integer and values were rounded on insert | P1 | Ingestion developer; Database administrator | `information_schema` reports `double precision` for the column; a second run of `--sync-schema` changes nothing; a new frame with TEMP -59,8 is stored as -59.8 | |
| ING-02 | Done (commit `e09a764`). Keep `sync_schema` able to alter the instrument tables, not only `primary_table`, and document every retype in its docstring | Before commit `e09a764` the schema steps touched `primary_table` only; `_sync_ccdtemp` finds the tables in `information_schema` | P2 | Ingestion developer | The function applies ING-01 to `cam1` (and `sparc4`, `echarpe`) and the docstring lists the step | ING-01 |
| ING-03 | Fix the ingestion of the COMMENT keyword: store the full text of the commentary cards (joined) or leave the column NULL | G08: 26 distinct truncated fragments (for example `1A&A...376..3`) in all 70,617 rows | P3 | Ingestion developer | A new row has a COMMENT that equals the joined card text, or NULL, by decision; no truncated fragments | |
| ING-04 | Apply a night-folder rule to Cam1 according to decision D1 (config `enforce_night_folder` and the option chosen) | G36 | P2 | Ingestion developer | The chosen rule is in `config/config.json` and in `data_collector.py` tests; the 5 off-date frames are handled as decided | D1 |
| ING-05 | Report declared sentinels (per keyword, in the model or the config) as a WARNING "sentinel, set to NULL" instead of ERROR | G31, G33: 42 ERROR aggregates that are expected | P3 | Ingestion developer | The ingestion issue log has no ERROR aggregate for CCDTEMP -999 or TELFOCUS -9999999; other out-of-range values stay ERROR | D3 |
| ING-06 | Add cross-field WARNINGs for legacy instruments: DETECTOR versus CCDSERN, PLATESCL versus FOCRED, OBSTYPE versus OBJECT text | G11, G14, G17 | P3 | Ingestion developer | The checks run on the 70,617 rows and report 0 disagreements after back-processing | BKP-03 |
| ING-07 | Apply ING-01 and ING-02 to the schemas that follow `dev` | Same defect elsewhere | P2 | Database administrator | The column type is `double precision` in every schema that holds Cam1 rows | ING-01 |

### 4.5 (v) Back-processing of existing data (sto01 and the database)

The method for in-place changes is the one of the 2026-12-10 site patch
(`docs/REPORT-bc060-site-patch-20261210.md`): a dry run first; a test on
scratch copies that compares the data-unit checksum and the header diff; the
ingestion watcher stopped during the run; file modification times kept; CHECKSUM
recomputed; the database updated by `raw_path` in one transaction with a
count check; a sample verification after the run. In dev this is preferred to a
full re-sync (the re-sync of 2026-12-09/10 took about 49 hours of worker time).
For the schemas that follow dev, the choice is decision D7.

| ID | Change | Rationale | Pri. | Owner | Acceptance criterion | Depends on |
|---|---|---|---|---|---|---|
| BKP-01 | After ING-01, update `dev.cam1."CCDTEMP"` for the 70,617 rows from the CCDTEMP value in the synced files (the files carry the decimals; -999 stays NULL) | G33: the values stored before the retype of 2026-12-10 are still rounded; the re-read from the synced files has not been done | P1; deferred on 2026-12-10: not done on dev, done on the production schema when it is loaded | Ingestion developer | `SELECT count(*) FROM dev.cam1 WHERE "CCDTEMP" <> round("CCDTEMP")` is greater than 0 and equals the number of synced files whose header CCDTEMP is not an integer; the NULL count stays 1,149 | ING-01 (done) |
| BKP-02 | Patch the headers of the 70,617 synced files in place for the deterministic repairs: EXTEND, OBSTYPE (SYN-01 rules), DETECTOR and INSTMODE (SYN-04), UTDATE, UTTIME, DATE-END, TIMESYS (SYN-06), OBSERVER (D6), ORIGIN, the text repairs of SYN-05, and sentinels to blank (SYN-03). Status 2026-12-11: OBSTYPE done on dev, with the 69,440 files patched and the 1,177 excluded frames removed; the other cards are open | Gaps G03, G07, G11, G12, G17, G24, G27, G28, G30, G31, G33 for the data already stored | P1 | Sync maintainer | Per file: header diff is limited to the intended cards, data unit checksum unchanged, `CHECKSUM` verifies; totals: patched = 70,617, errors = 0; the watcher ingests nothing | SYN-01 to SYN-06, D2 to D6 |
| BKP-03 | Update the database rows by `raw_path` for the same keywords, and reset the `ra_deg` and `dec_deg` of the rows whose RA or DEC changed | Keeps the database equal to the files | P1 | Ingestion developer | Updated rows = patched files; reconciliation BKP-04 finds 0 differences | BKP-02 |
| BKP-04 | Reconcile every model keyword of every synced file with its database row (a full header-to-database comparison, run in chunks, header reads only) | Detects drift between the files and the database; the same comparison guards later patches | P1 | Ingestion developer | 0 differences over the 74 model keywords for 70,617 rows (or an explained list) | BKP-03 |
| BKP-05 | Clean the COMMENT column after ING-03 | G08 | P3 | Ingestion developer | The column has the agreed content on all rows | ING-03 |
| BKP-06 | Recover or discard the 16 CORRUPT raw files: ask the observers for a new copy of the 15 empty files and the renamed copy of the non-ASCII one, then sync them | G09 | P2 | Observatory operations; Sync maintainer | Each of the 16 files is either synced and ingested or recorded as discarded with a reason | |
| BKP-07 | Fill PROPID and PI-COI for the 973 rows with `UNKNOWN` (6 nights) and review the 1,386 `Engineering` rows | G20 | P3 | Observatory operations | The 6 nights have a PROPID in the calendar file and the rows are updated | D10 |
| BKP-08 | If the night-folder rule of D1 refuses the 5 off-date frames (20260514 one frame, 20260611 four), correct their DATE-OBS from the file times or the logs, or record them as accepted exceptions | G36 | P3 | Observatory operations; Ingestion developer | Each of the 5 frames is corrected or listed as an exception | D1 |

## 5. Order and dependencies

| Step | Changes | Why this order |
|---|---|---|
| 1 | D1 to D12 decided as far as they block (section 7); ING-01 (done: commit `e09a764`, run on dev 2026-12-10) | ING-01 stopped the loss of data and needed no decision |
| 2 | SYN-01 to SYN-06, SYN-08 (new frames repaired from the next timer run) | New frames then arrive correct while old ones are patched |
| 3 | BKP-01, then BKP-02, BKP-03, BKP-04 | Back-processing uses the same rules as the sync; one rule table serves both |
| 4 | MOD-01, MOD-02, MOD-03, ING-04 | Constraints are tightened only after the data satisfy them |
| 5 | CAM-01 to CAM-10, in parallel from step 1 | Slow and external; each delivered change removes a sync rule |
| 6 | Remove the Cam1 sync rules that the camera now makes redundant; ING-05, ING-06 | Last, because the rules are the safety net |

## 6. Verification queries for the acceptance criteria

All are read-only. They count rows of `dev.primary_table` joined to `dev.cam1`
on `id`.

| Criterion | Query (shape) | Expected after the plan |
|---|---|---|
| OBSTYPE populated | `... WHERE "OBSTYPE" IS NULL` | 0, or the UNRESOLVED list |
| OBSTYPE in vocabulary | `... WHERE "OBSTYPE" NOT IN ('OBJECT','ZERO','FLAT','DARK','FOCUS','COMP')` | 0 |
| DETECTOR names | `SELECT "DETECTOR", count(*) ... GROUP BY 1` | Only the agreed names |
| DETECTOR versus serial | `... GROUP BY "CCDSERN","DETECTOR"` | One detector name per serial |
| Sentinels gone | `... WHERE "CCDTEMP" < -180 OR "TELFOCUS" < 0` | 0 (the columns hold NULL) |
| Placeholders gone | `... WHERE "RA" = '00:00:00' AND "EQUINOX" = '0000.0'` | 0 |
| CCDTEMP type | `SELECT data_type FROM information_schema.columns WHERE table_schema = 'dev' AND table_name = 'cam1' AND column_name = 'CCDTEMP'` | `double precision` |
| UTC fields | `... WHERE "UTDATE" IS NULL OR "TIMESYS" IS NULL` | 0 |
| EXTEND present in files | header read of a random sample | 100 % |
| File and row identity | `SELECT count(*), count(DISTINCT raw_path)` | 70,617 plus new frames, equal |

## 7. Open decisions

Each decision has an owner, the options and, where the author has one, a
recommendation. Until a decision is taken the dependent changes of section 4
wait. BKP-01 is not blocked (ING-01 is done) but was deferred to the production
schema on 2026-12-10 (see BKP-01). Status 2026-12-14: the sync implements
option (b) of D3 for CCDTEMP only; no decision is closed by this issue.

| ID | Decision | Options | Recommendation | Decides | Blocks |
|---|---|---|---|---|---|
| D1 | Night-folder rule for Cam1 (SPARC4 uses `enforce_night_folder`) | (a) Enforce as for SPARC4 (folder name `YYYYMMDD`, valid, not in the future, DATE-OBS date equal to the folder date or the next day): refuses 5 of 70,617 frames today (20260514: 1; 20260611: 4). (b) Do not enforce (today). (c) Enforce only the folder name (valid date, not in the future), no DATE-OBS comparison. (d) Enforce on the raw side in the sync, as a WARNING | (c) now, and (a) after BKP-08 corrects or excepts the 5 frames | Standards owner with the Ingestion developer | ING-04, BKP-08 |
| D2 | Re-enable `mandatory y` for SIMPLE, BSCALE, BZERO, BITPIX, EXTEND, DATE | (a) After SYN-02 and BKP-02, for all instruments. (b) After the observatory standardization of all headers. (c) Keep `n` for legacy instruments only (an exception list in the model) | (a) for the five structural keywords; DATE after D8 | Standards owner | MOD-02 |
| D3 | Sentinel policy at the source | (a) The camera writes a blank card (target). (b) The sync converts sentinels to blank (interim). (c) The ingestion treats declared sentinels as blank without an ERROR. (d) Keep the range rule as is | (a) and (b); keep the range rule as the safety net and add (c) only if sentinels persist | Standards owner | CAM-03, SYN-03, ING-05 |
| D4 | OBSTYPE: who derives it, the vocabulary and the unresolved case | Derivation by: the camera (target), the sync rule table (interim), the observers' night logs. Vocabulary is the standard's (OBJECT, ZERO, FLAT, DARK, FOCUS, COMP); bias maps to ZERO. Unresolved frames: left NULL, or set to OBJECT | Camera as target; sync rule table reviewed by an observer as interim; unresolved stay NULL until MOD-01. Decided 2026-12-10: derivation from the object name (SYN-01) is accepted as the first approach, with the reservation that for legacy data the object name does not always reflect the frame type; hence the observer review, the sample check of SYN-01 and NULL for unresolved frames are kept | Standards owner with Observatory operations | CAM-01, SYN-01, MOD-01 |
| D5 | DETECTOR names and their link to serial numbers | One name per camera: for example `iKon` (serial 13740) and `iXon` (serial 4335), and whether `IkonL` is a different camera from `Ikon` (both carry serial 13740) | A list agreed with the observatory, then the allowed-values list of MOD-03 | Standards owner with Observatory operations | SYN-04, MOD-03, CAM-04 |
| D6 | Is the observers' name stored in the database | (a) In OBSERVER (personal data in the database). (b) Only in the file (HIERARCH `OPER OBSERVER`). (c) Replaced by a code | To be decided by the data-protection owner of LNA; (b) until then | LNA management | SYN-07, CAM-05, BKP-02 |
| D7 | Back-processing method for the schemas that follow dev | (a) In-place patch as in dev. (b) Full re-sync and re-ingestion (about 49 hours of worker time and 398 GB of rewrite for the 70,617 files) | (a) if the patch tests pass; (b) if the production data differ from dev | Sync maintainer with the Database administrator | BKP-02, BKP-03 |
| D8 | Time scale and the meaning of DATE | Confirm that DATE-OBS is UTC (JD agrees within 2.1 s); declare TIMESYS `UTC`; keep DATE as the exposure start or make it the file-write time | Confirm with the camera clock source, then TIMESYS `UTC` and DATE as the file-write time | Cam1 software maintainer with the Standards owner | SYN-06, CAM-06, MOD-02, MOD-04 |
| D9 | FILTER vocabulary | One spelling for each filter; whether F0..F4 wheel labels are kept as filter names; the methane filter name | An agreed list from the observatory; labels F0..F4 resolved to filter names through the wheel table when it exists | Observatory operations | CAM-09, SYN-07, MOD-05 |
| D10 | PROPID for the nights with `UNKNOWN` and for `Engineering` | Take codes from the OPD records, or keep as is | From the OPD records | Observatory operations | BKP-07 |
| D11 | Model the cube length NAXIS3 | Add an optional keyword to the primary model, to the Cam1 model, or leave out | To the primary model if another instrument needs it | Standards owner | MOD-06 |
| D12 | Treatment of frozen weather and telescope-control values | Blank them in the sync, flag them only, or leave them | Flag only until the source is fixed (CAM-10); blank PRESSURE below 500 mb | Cam1 software maintainer with the Standards owner | SYN-10, CAM-10 |

## 8. Phased plan

Durations are the author's estimates in working weeks after approval of this
plan, for planning only. Phases overlap where the table says so.

| Phase | Weeks | Content | Exit criterion |
|---|---|---|---|
| 0. Decisions | 1 to 2 | Take D1 to D5 and D7 to D9; list the people for each role of section 1.5 | The decision table has an outcome for each blocking decision |
| 1. Non-breaking repairs | 1 to 4 | ING-01 and ING-02 on dev (done: commit `e09a764`, run on dev 2026-12-10); SYN-01 to SYN-06 and SYN-08 in the sync, tested on scratch copies of three nights; CAM-01 to CAM-10 requested from the software maintainer; status 2026-12-14: the CCDTEMP part of SYN-03 and the corrupt-file list of SYN-11 are done in the sync (0a53488) | `CCDTEMP` is double precision (met on dev 2026-12-10); the sync writes OBSTYPE, EXTEND, DETECTOR, UTC fields on the test nights; the camera change requests have owners and dates |
| 2. Back-processing in dev | 4 to 7 | BKP-02 to BKP-04 (BKP-01 deferred to production; stop the watcher, patch 70,617 files in place, update the rows, reconcile); BKP-06; ING-07 on the other schemas | Reconciliation shows 0 differences; the verification queries of section 6 meet their expected result for dev |
| 3. Tightening | 7 to 9 | MOD-01, MOD-02, MOD-03, ING-04; BKP-05, BKP-07, BKP-08 | OBSTYPE not nullable, the six structural keywords mandatory again, the night-folder rule active; the ingestion accepts all Cam1 data of dev without WARNING for them |
| 4. Camera software | 2 to 16 (parallel) | Delivery of CAM-01 to CAM-10 by the Cam1 software maintainer, test night per delivery | Each delivered change passes its test night; the matching sync rule is switched to log-only |
| 5. Retirement of repairs | After phase 4 | Remove the Cam1 sync rules that the camera makes redundant; ING-05, ING-06; review of this plan | A night of data passes through the sync with 0 repairs logged |

## 9. Limits of this analysis

- Header statistics come from a sample of 4,888 of 70,617 files (6.9 %, capped
  per night); full counts come from the database and are labelled as such. A
  keyword value that occurs on a fraction of a percent of the files may have
  been missed in the sample.
- The meaning of the Andor parameters (section 4.5 of the ICD) follows the
  Andor SDK naming and was not checked against the Cam1 acquisition software;
  the software itself was not examined, only its output.
- The statement that DATE-OBS is UTC rests on the agreement of JD and FRAME
  within 2.1 s over 600 file pairs; the clock source was not examined.
- The serial-number to camera-name association (13740 to iKon, 4335 to iXon)
  comes from the strings the observers typed in INSTRUME, not from an
  equipment register.
- The cause of the truncated RA and DEC strings and of the status text in the
  HA and ST cards was not investigated.
- The cause of the truncated COMMENT fragments in the database was not
  investigated.
- The checksum behavior of the ingestion on a mismatched CHECKSUM was not
  tested.
- The sheets `primary` and `cam1` of the DXU standard workbook were compared
  with the models by reading the workbook directly (mandatory, type, nullable,
  allowed values, default); the other sheets were not read. The file
  `resources/LNA-DXU-Header-standards-mandatory.csv`, named in the request for
  this analysis, does not exist in the repository and was not compared.
- The sibling documents `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` and
  `20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md` appeared in
  `docs/dms` while this plan was being written; they are referenced by name
  and their content was not reviewed for this plan.
- The type of the CCDTEMP columns was read from `information_schema` after the run of 2026-12-10; a second run of `--sync-schema` on dev made no change (idempotent); the storage of a new fractional temperature was not tested for this plan, and the stored values were not re-read from the files (BKP-01).
- Non-night folders such as `Lhires` and pre-2000 data are out of scope.
- The statistics are those of the BC060 data of 2026-12-10. No ZE060 frame was
  found in /mnt/ze060 at the 2026-12-14 sync, so no ZE060 data are in the
  evidence of this plan.

## 10. References

| Document | File name | Purpose |
|---|---|---|
| Cam1 header keyword ICD | `20261214_ROBOPD_ICD_Cam1-Header-Keywords_v02.md` | Keyword dictionary, mapping, validation rules and conformance checklist |
| Cam2 header keyword ICD | `20261214_ROBOPD_ICD_Cam2-Header-Keywords_v01.md` | Sibling ICD for Cam2; same model and sync rules |
| Cam4 header keyword ICD | `20261214_ROBOPD_ICD_Cam4-Header-Keywords_v01.md` | Sibling ICD for Cam4; same model and sync rules |
| SPARC4 header keyword ICD | `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` | Sibling ICD for SPARC4 at PE160 |
| Header ingestion pipeline | `20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md` | Description of the ingestion pipeline |
| LNA DXU header standards | `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` | Standard of the primary and instrument header keywords |
| Document Naming Dictionary & Standard | `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` | Naming formula, System and DocType codes |
| Guidelines for Producing, Versioning and Storing Documents in the LNA DMS | `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` | Layout of this document and versioning rules |
| BC060 re-sync and dev backfill report | `docs/REPORT-bc060-resync-backfill-20261210.md` (lnapgdb repository) | Numbers of the 2026-12-09/10 re-sync and backfill |
| BC060 site-coordinate patch report | `docs/REPORT-bc060-site-patch-20261210.md` (lnapgdb repository) | Method of the in-place patch reused in section 4.5 |
| Sync pipeline documents | `README.md`, `REPORT.md`, `bc060_pipeline.py`, `frame_type_rules.py` (lna-legacy-data-sync repository, commit `0a53488`) | Sync behavior, timer, known issues |
| Models, validator and schema sync | `models/*.csv`, `models/*.json`, `lnapgdb/data_collector.py`, `lnapgdb/model.py`, `config/config.json` (lnapgdb repository) | Baseline of the gap analysis |

## Appendix A. Glossary

| Term | Definition |
|---|---|
| BC060 | The 0.60 m Boller & Chivens telescope of the OPD |
| ZE060 | The 0.60 m Zeiss telescope of the OPD |
| Cam1 | Photometric Camera #1 at the BC060 and the ZE060 (Andor iKon and iXon CCD cameras, optional polarimeter module and focal reducer) |
| CORRUPT | State of a raw file that the sync cannot copy: 0 bytes, unreadable, or non-ASCII |
| dev, cyc, prod | Database schemas of development, cycle and production; the model changes are applied to dev first |
| DXU | The LNA data exchange header standard and its database of observation headers |
| FOCRED | The focal-reducer flag of the primary model |
| HIERARCH card | FITS card whose keyword contains a space, such as `OPER OBSERVER` |
| Legacy instrument | An instrument whose out-of-model keywords the ingestion ignores (`legacy: true`) |
| Night folder | The directory named after the observing night, `yyMMMdd` raw and `YYYYMMDD` synced |
| OBSTYPE | The image-type keyword of the primary model |
| OPD | Observatorio do Pico dos Dias |
| raw_path | Absolute path of the synced file; the identity of a database row |
| Sentinel | A placeholder number meaning "no value", for example -999 or -9999999 |
| Sync | The `bc060_pipeline.py` copy of raw nights to the synced tree of a telescope (`/mnt/sto01/bc060` or `/mnt/sto01/ze060`) with adapted headers |
| UNRESOLVED | A frame to which no OBSTYPE rule applies |

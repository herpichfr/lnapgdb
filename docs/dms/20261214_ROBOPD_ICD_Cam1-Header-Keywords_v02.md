# Interface Control Document: DXU Header Keywords of the Cam1 Camera

## Document control

| Field | Value |
|---|---|
| Document identifier | Not assigned |
| Title | Interface Control Document: DXU Header Keywords of the Cam1 Camera |
| File name | `20261214_ROBOPD_ICD_Cam1-Header-Keywords_v02.md` |
| Version | 02 (matches `v02` in the file name) |
| Status | Draft |
| Author | Herpich F. R. |
| Institution | Brazilian National Laboratory for Astrophysics (LNA) |
| Effective date | 2026-12-14 |
| Review interval | At each change of the DXU header standard, of the Cam1 acquisition software, of the legacy sync pipeline or of the Cam1 and primary data models, or at least annually |
| Classification | Internal |
| Related documents | `20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md` (plan of the changes that make Cam1 data compatible with the model); `20261214_ROBOPD_ICD_Cam2-Header-Keywords_v01.md` (sibling ICD for Cam2, same model and sync rules); `20261214_ROBOPD_ICD_Cam4-Header-Keywords_v01.md` (sibling ICD for Cam4, same model and sync rules); `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` (sibling ICD for SPARC4 at PE160); `20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md` (the ingestion pipeline); `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` (DXU header standard); `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` (naming standard); `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` (DMS guidelines) |

This document is the interface control document for the FITS header of the
raw frames of the Cam1 photometric camera of the Observatorio do Pico dos Dias
(OPD). Cam1 is used at the 60 cm Boller & Chivens telescope (BC060) and at the
60 cm Zeiss telescope (ZE060). The ICD is therefore written for the instrument,
not for a telescope: the items that depend on the telescope are given per
telescope in section 2.1. It defines what a Cam1 file must carry so that the
LNA DXU ingestion (the `lnapgdb` package) accepts it into the database,
describes what the camera writes today and what the legacy sync pipeline
changes, and lists every keyword of the data model and every other keyword
found in the headers. The plan to close the gaps between the three is in
`20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md`. The data described
are the BC060 data of the 2026-12-10 snapshot (section 1.4).

## Revision history

| Version | Date | Author | Change description |
|---|---|---|---|
| 01 | 2026-12-10 | Herpich F. R. | Initial issue, draft. |
| 02 | 2026-12-14 | Herpich F. R. | Decoupled from the telescope: Cam1 is used on BC060 and ZE060, so the ICD is instrument-specific (System code ROBOPD); telescope-dependent items (raw and synced trees, site cards, TELESCOP, calendar columns) are given per telescope; sync behaviour updated to lna-legacy-data-sync 0a53488 (telescope profiles, CCDTEMP -999 written as NULL, corrupt-file list, Cam1 rule set shared with Cam2 and Cam4, KL4040 detector exclusion). |

### Versioning of this document

This document follows the `vNN` rule of section 4 of
`20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md`. A new issue raises the
version to `vNN+1` in both the file name and the Version field of the document
control table, updates the date block of the file name and the effective date,
and adds one row to the revision history. The new issue is uploaded to the DMS
as a new version of the same DMS file, never as a separate document.

## 1. Purpose, scope and conventions

### 1.1 Purpose

This ICD:

- defines the header contract between the Cam1 data producers (the camera
  acquisition software and, for legacy data, the legacy sync pipeline) and
  the DXU ingestion;
- gives, for every keyword of the primary model and of the Cam1 model, its
  mandatory flag, datatype, nullability, default, allowed values and the
  values observed in the data; and
- gives a conformance checklist that lets anyone produce or convert a Cam1
  file so that it ingests successfully.

### 1.2 Scope and audience

The ICD covers the raw frames written by Cam1 into the raw tree of each
telescope that carries it (`/mnt/bc060` and `/mnt/ze060`, section 2.1), the
adapted copies in the synced tree of that telescope (`/mnt/sto01/bc060` and
`/mnt/sto01/ze060`) that the ingestion reads, and the rows of those files in
the `primary_table` and `cam1` tables of the database. It is written for the
maintainers of the camera software, of `lna-legacy-data-sync` and of
`lnapgdb`, and for the people who convert or reprocess Cam1 data. It does not
cover the other instruments of the telescopes (for example the IAGPOL
polarimeter on its own raw tree), the SPARC4 camera (see the sibling ICD) or
the pixel data.

Cam1 is a legacy instrument for the ingestion (`instruments.cam1.legacy: true`
in `config/config.json`): only keywords of the model are tracked, and a header
keyword outside the model is ignored (logged at DEBUG level only, never
reported, never an ATTENTION). The out-of-model keywords of section 4.5 are
therefore documented but not enforced.

### 1.3 Conventions

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY have the following
meaning in this document:

| Word | Meaning |
|---|---|
| MUST, MUST NOT | An absolute requirement or prohibition |
| SHOULD, SHOULD NOT | A strong recommendation; a deviation needs a reason that the author can state |
| MAY | A permitted option |

Normative statements are the ones in sections 6 and 7 and the "Mand." column of
section 4. Everything else is descriptive and reports what was found on
2026-12-10. Statements about the ingestion describe the behavior of the code at
the baseline of section 1.4.

Table conventions of section 4: "Mand." is the `mandatory` flag of the model
JSON (`y` means the card must be present in the header, otherwise the file is
refused; `n` means optional). "Nullable" is the `nullable` flag; a JSON entry
without the flag is nullable. "Allowed values / range" is the `allowed_values`
field as the validator reads it. Counts in the "Observed" column are rows of
`dev.primary_table` joined to `dev.cam1` on `id` (70,617 rows, BC060 data of
the snapshot of section 1.4) unless stated otherwise.

### 1.4 Baseline and data snapshot

| Item | Value |
|---|---|
| `lnapgdb` software | git commit `e09a764`, branch `dev` (`8a537fa` plus the CCDTEMP step of `sync_schema`, which retypes the CCDTEMP column to double precision; it does not affect the rules of this document) |
| `lna-legacy-data-sync` software | git commit `b7455d7`, branch `main`, working tree clean on 2026-12-10 |
| Models | `models/primary_table.json` (55 keywords), `models/cam1.json` (19 keywords); the CSV sources `models/primary_table.csv` and `models/cam1.csv` agree with the JSON on every field |
| Database | schema `dev` of database `lnapgdb`, read-only SELECT queries on 2026-12-10: 70,617 Cam1 rows (ids 256238 to 326854) |
| Header survey | 4,888 files, raw and synced pair for each, from all 165 nights that have synced data, 5 to 30 per night, header reads only, 0 read errors (section 2.7) |
| Data covered | Nights 2026-02-13 to 2026-12-08 |
| This issue | `lnapgdb` dev commit `739c8e1`; `lna-legacy-data-sync` main commit `0a53488` (the sync behaviour described in sections 2, 3 and 5) |

The database, survey and data rows of this table are the BC060 snapshot of
2026-12-10. They were not re-surveyed for this issue, and no ZE060 data were
surveyed.

## 2. Data description

### 2.1 Instrument and detectors

| Item | Description |
|---|---|
| Instrument | Cam1, "Photometric Camera #1" (`config/config.json`), a CCD camera driven by Andor camera software (SDK DLL version 2.102.30024.0 in every header). The observers choose its configuration through the INSTRUME string, for example `Cam1+Ikon`, `Cam1+Ixon + Pol`, `Cam1+RF+Pol+Ixon` |
| Detectors | Two cameras identified by serial number: 13740 (named iKon / iKon-L by the observers; frames mostly 2048 x 2048) and 4335 (named iXon; frames mostly 1024 x 1024). BC060 snapshot of 2026-12-10: 70,617 files, serial 13740 on 44,336 and serial 4335 on 26,281. EM gain is 0 on every file |
| Modes | BC060 snapshot: PHOTOMETRY on 50,551 files, PHOTOPOLARIMETRY (a `Pol` token in INSTRUME) on 20,066 files; FOCRED true on 29,404 files, false on 41,213 |
| Frame sizes (NAXIS1 x NAXIS2) | BC060 snapshot: 2048 x 2048: 35,167; 1024 x 1024: 34,248; 512 x 512: 951; 256 x 256: 147; 100 x 100: 93; 101 x 101: 8; 128 x 128: 3 |

Telescopes that carry Cam1

| Telescope | Description | Raw tree | Synced tree | TELESCOP in the synced file | Calendar columns (PROPID, PI-COI) |
|---|---|---|---|---|---|
| BC060 | 0.60 m Boller & Chivens reflector of the OPD, LNA | `/mnt/bc060` | `/mnt/sto01/bc060` | BC060 (raw `0.60m(BC)` and variants) | `PropID-BC060`, `PrincipalInvestigatorIAG` |
| ZE060 | 0.60 m Zeiss telescope of the OPD, LNA | `/mnt/ze060` | `/mnt/sto01/ze060` | ZE060 (raw `Zeiss`) | `PropID-ZE060`, `PrincipalInvestigatorZ60` |

Both telescopes get the same OPD site cards: SITEID `OPD`, OBSLONG -45.5825,
OBSLAT -22.534444444444446, OBSALT 1864.0 m. The focal reducer (FOCRED) stays a
telescope property: it is derived from the raw TELESCOP or INSTRUME as in
section 3.2. The plate scale follows it: 0.34 arcsec/pixel without it, 0.68
with it (PLATESCL).

### 2.2 File format

The statistics of this section are those of the BC060 data of the 2026-12-10
snapshot. Each Cam1 file is a FITS file with one HDU, the primary HDU (300 of
300 synced files checked have no extension HDU).
`BITPIX` is 16, `BZERO` is 32768 and `BSCALE` is 1 (unsigned 16-bit data).
`NAXIS` is 2 on 69,514 files; it is 3 on 1,103 files, which are kinetic series
(a cube of 3 to 200 frames, `NAXIS3`, `NUMKIN`, `KCT` in the header). The model
has no `NAXIS3`. The raw header has 109 cards on average (sample); the synced
header has 155. The ingestion reads the header of the primary HDU only. Pixel
data are never read by this ICD's tools.

### 2.3 Raw data layout and file names

The layout is the same on each telescope: a raw root, then one directory per
night. The figures are those of the BC060 data of the 2026-12-10 snapshot.

| Item | Description |
|---|---|
| Raw root | `<raw root>`: `/mnt/bc060` on BC060, `/mnt/ze060` on ZE060 (section 2.1) |
| Night directory | `<yyMMMdd>`, with the two-digit year, the Portuguese three-letter month abbreviation in lower case (jan, fev, mar, abr, mai, jun, jul, ago, set, out, nov, dez) and the two-digit day. Examples: `26dez08`, `26abr06`. The year is read as 20yy. BC060 snapshot: 166 night directories exist (2026-02-13 to 2026-12-08); 165 hold FITS files, `26mai22` holds only empty sub-directories |
| Other entries of the root | BC060: `Lhires` (116 `.fit` files in sub-directories named like `14fev18`; another instrument or epoch, not Cam1), `lixo`, `remoto_BC`, `remoto_CAMIV` (empty). They are not night directories and are not synced |
| Layout inside a night | Free: files directly in the night directory or in one to three levels of observer-named sub-directories such as `science`, `bias`, `flat`, `alerts`, `diomedes`. BC060 snapshot: 47,716 files directly in the night directory; 81 distinct first-level sub-directory names, 22,917 files in them |
| File names | Chosen by the observer in the camera software, for example `bias_L0_F0_0001.fits`, `science_1546.fits`, `wasp19b_0001.fits`. Extension `.fits` on all 70,633 BC060 files. The same image can have a companion `X.001.fits` (8 pairs) with the same IMAGE and FRAME cards and another frame size (101 x 101) |
| Other files | BC060: 9 observer night-log text files (names such as `obslog_noite26set20.txt`, `noite26jun17.txt`) and one file named `yes` sit among the frames; they are not FITS and are ignored |
| Volume | BC060 snapshot: 70,633 FITS files, 398.4 GB. Of these, 16 are not synced (section 2.5) |

The initial ZE060 sync of 2026-12-14 found no Cam1 frame in /mnt/ze060 (all
7,982 synced frames are Cam2). Cam1 frames taken on ZE060 later are synced to
/mnt/sto01/ze060 with the same rules.

### 2.4 Synced data layout and file names

| Item | Description |
|---|---|
| Synced root | `<synced root>`: `/mnt/sto01/bc060` on BC060 (the `BC060_PATH` of the ingestion), `/mnt/sto01/ze060` on ZE060 |
| Night directory | `<YYYYMMDD>`, for example `20260213`. It is the night of the raw directory, not the date in DATE-OBS. BC060 snapshot: an evening frame has DATE-OBS of the next UTC day (45,418 frames of 70,617 carry the date after the folder, 25,194 the same date, 5 another date) |
| File name | `<YYYYMMDD>_CAM1_<seq>.fits`, with `<seq>` a six-digit run number (`000001` and up) unique within the night. The run number follows the order of DATE-OBS (then of the raw path) at the time of first sync and is stored in the pipeline state database of the telescope, so a re-sync reproduces the same names. The instrument code `CAM1` is the first INSTRUME token, upper-cased, alphanumerics only, at most 6 characters |
| Volume | BC060 snapshot: 70,617 files in 165 night directories, 398.6 GB; per night 5 to 2,539 files (median 337) |
| Sub-directories | None; all files of a night are directly in the night directory |
| Other files | None; the tree holds only `.fits` files |

The initial ZE060 sync of 2026-12-14 found no Cam1 frame in /mnt/ze060 (all
7,982 synced frames are Cam2). Cam1 frames taken on ZE060 later are synced to
/mnt/sto01/ze060 with the same rules.

Frames per night of BC060 (folder month, dev database, 2026-12-10 snapshot):

| Month of night folder | Nights | Frames |
|---|---|---|
| 2026-02 | 6 | 973 |
| 2026-03 | 20 | 9,836 |
| 2026-04 | 23 | 7,502 |
| 2026-05 | 18 | 6,757 |
| 2026-06 | 20 | 10,183 |
| 2026-07 | 22 | 14,907 |
| 2026-08 | 17 | 12,186 |
| 2026-09 | 16 | 2,569 |
| 2026-10 | 9 | 2,886 |
| 2026-11 | 11 | 2,415 |
| 2026-12 | 3 | 403 |
| Total | 165 | 70,617 |

### 2.5 Files that are not synced

A raw file is marked CORRUPT in the pipeline state database and is not copied
when it is 0 bytes long, when it cannot be read as FITS, or when its name or
header cannot be written as ASCII. On the BC060 data of 2026-12-10 there are 16
such files in 4 nights: 2 (`26mar15`), 11 (`26mai12`), 2 (`26ago21`), all 0
bytes, and 1 (`26nov21`), whose name starts with a non-ASCII character. Files
outside the night directories are not processed (section 2.3).

Since `lna-legacy-data-sync` 0a53488 each such file is also appended to
`~/logs/<telescope>_pipeline/<telescope>_corrupt_files.tsv` with the run number
it leaves unused, and does not keep its night from being marked completed.

The sync also excludes frames whose INSTRUME names the KEPLER KL4040 test
detector (sync rule D1, not to be confused with decision D1 of the plan). This
does not concern Cam1.

### 2.6 File identity rules

- The identity of a file in the database is its `raw_path`, the absolute path
  of the synced file (`<synced root>/<night>/<night>_CAM1_<seq>.fits`).
  `raw_path` is unique (constraint `primary_table_raw_path_key`). Re-ingesting
  the same path is a duplicate and inserts nothing.
- `FILENAME` is not unique and is not an identity. The sync writes it as the
  raw sub-path under the raw root plus the raw file name (for example
  `26abr03/bias_L0_F0_0001.fits`), which is unique across the 70,617 rows of
  dev today; legacy data may legitimately repeat it (`X.fits` and `X.001.fits`).
- A file that is moved or renamed after ingestion is a different `raw_path`
  and would be ingested again. Synced files MUST NOT be renamed or moved.
- The 2026-12-10 site patch rewrote four site cards and CHECKSUM of every
  synced file in place with the modification time kept, so that the watcher
  does not re-ingest them; a later in-place edit SHOULD do the same and
  SHOULD update the database row of the same `raw_path`.

### 2.7 Survey scope

The keyword statistics of sections 4 and 5 that are not database counts come
from header reads of 4,888 BC060 file pairs (raw file and its synced copy, matched
through the pipeline state database): all 165 nights with synced data, at most
30 files per night chosen at random (fixed seed), every file of a night with 30
or fewer files, 0 read errors. This is 6.9 % of the 70,617 synced files. The
sampling is per night, not proportional, so small nights weigh more than in the
full data: percentages from the survey are indicative; full counts come from
the database and are labelled as such. Headers were read with astropy
(`ignore_missing_end`, header only).

## 3. Processing chain

### 3.1 From the camera to the database

| Step | What happens | When |
|---|---|---|
| 1. Acquisition | The camera software writes the raw frame to `<raw root>/<yyMMMdd>/...` | During the night |
| 2. Sync | `bc060_pipeline.py --telescope <BC060 or ZE060>` (units `bc060-sync` and `ze060-sync`, one profile per telescope with its paths, state database, site and calendar columns) walks the raw root of the telescope, adapts the header of every FITS file to the model and writes `<YYYYMMDD>_CAM1_<seq>.fits` to `<synced root>/<YYYYMMDD>/` through SSD staging, then verifies DATASUM and the checksum of the copy | Timer at 09:30 and 15:00 |
| 3. Ingestion | `lnapgdb-ingest@cam1` (the observation manager, `--instrument cam1`) scans `/mnt/sto01/bc060` for new `.fits`, `.fit`, `.fts` files, validates the primary-HDU header against `primary_table.json` and `cam1.json` and inserts into `primary_table` and `cam1` | Timer 09:00, window 09:00 to 16:00 |
| 4. Report | A daily digest of the ingestion issues is built and sent | 16:30 |

Rules of the sync: the night in progress (folder date equal to or after
today) is skipped, so a night is synced from the next day; the folders of the
last 3 nights are walked again on every run so that late files are picked up,
and files already synced are not copied again. The raw tree is read-only for
the sync; it never modifies, moves or deletes a raw file.

### 3.2 What the sync decides

| Topic | Decision |
|---|---|
| TELESCOP | The telescope profile of the sync sets the value. On BC060 the first space-separated word of the raw value is looked up in {BC060: BC060, IAG, 0.60m(BC); PE160: PE160}; on ZE060 the raw value `Zeiss` is written as ZE060. An unmapped or blank value is written as the telescope of the profile with a WARNING in the sync log, because each legacy root holds the data of one telescope. Raw values seen on BC060: `0.60m(BC)` (2,957 of 4,888 sampled files), `0.60m(BC) focal reducer` (1,899), `1.60m focal reducer` (32) |
| FOCRED | True when the raw TELESCOP has the word `reducer` or the raw INSTRUME has an `RF` token (any case); otherwise false |
| INSTRUME, DETECTOR, INSTMODE | The raw INSTRUME is split at `+`. The first token (`Cam1`) becomes INSTRUME. The first later token that is not `RF` or `POL` becomes DETECTOR, with its spelling kept. A `POL` token gives INSTMODE `PHOTOPOLARIMETRY`, otherwise `PHOTOMETRY`. The raw string is kept in the card `INST INSTRUME` |
| Site | SITEID `OPD`, OBSLONG -45.5825, OBSLAT -22.534444444444446, OBSALT 1864.0 are written on every frame of either telescope, because the raw headers carry no site cards |
| PROPID, PI-COI | Looked up by night in the OPD semester calendar of the telescope profile: on BC060 `Schedule_BC060_<year><A or B>-Full.csv` with the columns `PropID-BC060` and `PrincipalInvestigatorIAG`; on ZE060 the columns `PropID-ZE060` and `PrincipalInvestigatorZ60`. Semester A is March to August, B is September to December, and January and February belong to the B of the previous year. `UNKNOWN` when the night or the calendar is missing |
| OBSERVER | The model OBSERVER is written blank. The raw text is kept in the card `OPER OBSERVER` |
| OBSTYPE | Derived by the OBSTYPE rule set of the sync (`frame_type_rules.py`, keyed by INSTRUME and shared by Cam1, Cam2 and Cam4) from OBJECT, IMAGE and the file name; a frame that matches no rule is left blank. The 2026-12-10 statistics of section 4 predate this rule |
| FILENAME | Raw sub-path plus raw file name, prefixed by the raw night directory (section 2.6) |
| Sentinels | CCDTEMP -999 and a FILTER of the text `None` are written as NULL (a blank card) by the sync, CCDTEMP since 40922d2; before, it was written as -999 and became NULL only at ingestion through the range rule. TELFOCUS -9999999 is still written as a number and becomes NULL at ingestion through the range rule (section 6). The old site sentinel OBSLONG -99 no longer occurs because the site cards are written |
| Blank EQUINOX | Frames taken without telescope-control data have blank EPOCH, RA and DEC, so EQUINOX is blank and the column is nullable |
| Dropped files | 0-byte, unreadable or non-ASCII-named files are CORRUPT and not synced (section 2.5) |

### 3.3 What the ingestion does with the legacy flag

The Cam1 entry of `config/config.json` has `legacy: true` and no
`enforce_night_folder`. Consequences: header keywords outside the models are
ignored at DEBUG level; the night-folder rule that SPARC4 uses is not applied
to Cam1 (this is open decision D1 of section 7 of the plan document); the
keywords `SIMPLE`, `BSCALE`, `BZERO`, `BITPIX`, `EXTEND` and `DATE` are
temporarily `mandatory n` in the models, pending the standardization of the
observatory headers, although the DXU header standard lists them as mandatory.
Cam1 synced headers lack `EXTEND`.

## 4. Keyword dictionary

### 4.1 Groups and counts

The dictionary covers every keyword of the two models and every other keyword
found in a synced header of the BC060 survey. A keyword has one row.

| Group | Source of the row | Keywords | Section |
|---|---|---|---|
| Primary model | `models/primary_table.json` | 55 | 4.2 |
| Cam1 model | `models/cam1.json` | 19 | 4.3 |
| Model keywords that never carry a value | 14 of the 74 above, NULL on all 70,617 rows | 14 (subset) | 4.4 |
| Out-of-model keywords in synced headers | header survey, 4,888 files | 87 | 4.5 |
| Cards of the raw file that the sync drops | header survey | 1 model keyword (`EXTEND`) and the blank-keyword cards of 6 IRAF-saved files | 4.6 |

Synced headers hold 160 distinct keywords: 73 of the 74 model keywords
(`EXTEND` is the one missing) and the 87 out-of-model keywords. Raw headers
hold 120 distinct keywords (including the blank keyword): 35 model keywords
and 85 others. The 74 model keywords are the 55 of `primary_table.json`
(`INSTRUME` and `FILENAME` among them, which `lnapgdb/model.py` does not turn
into columns from the JSON because the polymorphic identity and the base table
already define them) and the 19 of `cam1.json`.

### 4.2 Primary model keywords (`models/primary_table.json`, 55)

Mandatory flags that differ from the DXU header standard
(`LNA-DXU-Header-standards-primary.csv`): SIMPLE, BSCALE, BZERO, BITPIX, EXTEND
and DATE are `y` in the standard and `n` in the model (temporary, pending the
standardization of the observatory headers); WEIGHT is `p` in the standard and
`n` in the model. Nullable flags and all other mandatory flags agree. Other
differences between the sheets `primary` and `cam1` of the workbook
`20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` and the models: CCDTEMP
(workbook integer, range -80 to 25; model float, -180 to 25), EXTTEMP
(workbook -20 to 40; model -60 to 60), OBSTYPE (the workbook list lacks COMP)
and UTDATE (workbook Float; model string). The workbook spells ranges
`between:a,b`, the models `range:a,b`; the meaning is the same. The workbook
column `Default` holds example values, which the model CSV keeps in a separate
`Example` column.

| Keyword | Mand. | Datatype | Nullable | Default | Allowed values / range | Description | Observed (dev, 70,617 rows) |
|---|---|---|---|---|---|---|---|
| `SIMPLE` | n | boolean | no | `T` | T/F (true/false/1/0/yes/no) | Standard FITS (NOST-100-2.0) | present 70,617 (100.0%); 1 distinct: True (70,617). Present in raw. |
| `BSCALE` | n | integer | yes | - | - | Linear factor in scaling equation | present 70,617 (100.0%); range 1..1; 1 distinct: 1 (70,617). Raw int 1. |
| `BZERO` | n | float | yes | - | - | value = fits-value*BSCALE+BZERO | present 70,617 (100.0%); range 32768.0..32768.0; 1 distinct: 32768.0 (70,617). Raw int 32768 (unsigned 16-bit convention). |
| `BUNIT` | n | string | yes | - | - | Physical unit of array values | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync; not in raw. |
| `BITPIX` | n | integer | yes | - | - | # bits storing pix values | present 70,617 (100.0%); range 16..16; 1 distinct: 16 (70,617). 16 on every file. |
| `NAXIS` | y | integer | no | - | - | # of axes in frame | present 70,617 (100.0%); range 2..3; 2 distinct: 2 (69,514); 3 (1,103). NAXIS = 3 (kinetic-series cube, NAXIS3 not modelled) on 1,103 rows. |
| `NAXIS1` | y | integer | no | - | - | # of pixels/row | present 70,617 (100.0%); range 100..2048; 7 distinct: 2048 (35,167); 1024 (34,248); 512 (951); 256 (147); 100 (93); 101 (8); 128 (3). Frame sizes seen: 2048, 1024, 512, 256, 128, 101, 100. |
| `NAXIS2` | y | integer | no | - | - | # of rows (also # of scan lines) | present 70,617 (100.0%); range 100..2048; 7 distinct: 2048 (35,167); 1024 (34,248); 512 (951); 256 (147); 100 (93); 101 (8); 128 (3) |
| `EXTEND` | n | boolean | yes | `T` | T/F (true/false/1/0/yes/no) | Extensions may be present | present 70,617 (100.0%); 1 distinct: True (70,617). Raw cards carry EXTEND = T, but the sync rewrite drops it: 0 of 4,888 sampled synced headers have the card, so the default T is substituted at ingestion with a WARNING on all 70,617 rows. |
| `PROPID` | y | string | no | `UNKNOWN` | - | The identification code assigned to each observing run by the Science Committee | present 70,617 (100.0%); 24 distinct; top: OI2026A-006 (12,721); OI2026A-026 (9,181); OI2026A-022 (7,257); OI2026A-034 (7,067). From the OPD calendar; UNKNOWN on 973 rows (6 nights), Engineering on 1,386. |
| `PROPOSAL` | n | string | yes | - | - | Through where the proposal was received | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync. |
| `OBSERVER` | n | string | yes | - | - | Name of the observer | NULL on all 70,617 rows (blank in every synced header). The sync blanks this card and keeps the raw text in HIERARCH `OPER OBSERVER`. |
| `OBJECT` | n | string | yes | - | - | Target as given by the user | present 70,617 (100.0%); 323 distinct; top: flat (5,105); bias (4,350); FLAT (3,070); Bias (2,648). Free text from the observer; many spellings of calibration names (bias/Bias/BIAS/baias, flat/FLAT/dflat, foco). |
| `ORIGIN` | n | string | yes | `LNA` | - | Who delivers the data | present 70,617 (100.0%); 2 distinct: LNA (70,449); NOAO-IRAF FITS Image Kernel July 2003 (168). LNA is the sync default; the other value comes from the raw header of 168 files that carry IRAF cards (IRAF-TLM, DATAMAX, DATAMIN). |
| `TELESCOP` | n | string | yes | - | - | Telescope name | present 70,617 (100.0%); 1 distinct: BC060 (70,617). Raw values are 0.60m(BC), 0.60m(BC) focal reducer, 1.60m focal reducer; the sync maps all to BC060, and the ZE060 raw value `Zeiss` to ZE060. |
| `SITEID` | n | string | yes | - | - | Observatory/Site | present 70,617 (100.0%); 1 distinct: OPD (70,617). Written by the sync; raw has no site cards. |
| `OBSLONG` | n | float | yes | - | range -180 to 180 | Observatory East Longitude (DEG, -180 to 180) | present 70,617 (100.0%); range -45.5825..-45.5825; 1 distinct: -45.5825 (70,617). Written by the sync (site constants of the sync, the same for BC060 and ZE060). |
| `OBSLAT` | n | float | yes | - | range -90 to 90 | Observatory North Latitude (DEG, -90 to 90) | present 70,617 (100.0%); range -22.534444444444446..-22.534444444444446; 1 distinct: -22.534444444444446 (70,617). Written by the sync (site constants of the sync, the same for BC060 and ZE060). |
| `OBSALT` | n | float | yes | - | range 0 to inf | Observatory elevation above sea level (m) | present 70,617 (100.0%); range 1864.0..1864.0; 1 distinct: 1864.0 (70,617). Written by the sync (site constants of the sync, the same for BC060 and ZE060). |
| `INSTRUME` | y | string | no | - | - | Instrument used | present 70,617 (100.0%); 1 distinct: Cam1 (70,617). Raw value is a composite such as Cam1+Ikon or Cam1+RF+Pol+Ixon (24 spellings in the sample); the sync keeps the first token. |
| `OBSTYPE` | y | string | yes | - | OBJECT, ZERO, FLAT, DARK, FOCUS, COMP | Image type: OBJECT, ZERO, FLAT, DARK, FOCUS | NULL on all 70,617 rows (blank in every synced header). Blank card on every synced file (raw has neither OBSTYPE nor IMAGETYP); each file logs a blank-value WARNING and the column is NULL. |
| `FILENAME` | y | string | no | - | - | Original file name | present 70,617 (100.0%); 70,617 distinct; min 26abr03/bias_L0_F0_0001.fits; max 26set29/teste_flat_V_medio_003.fits. Relative legacy directory plus file name, e.g. 26abr03/bias_L0_F0_0001.fits; no raw FILENAME card exists. Unique on all rows. |
| `DATEFILE` | n | string | yes | - | - | File creation date | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync. |
| `DATE-OBS` | y | string | no | - | - | Exposure start | present 70,617 (100.0%); 70,605 distinct; min 2026-02-13T21:41:05.945; max 2026-12-09T01:29:49.853. Format YYYY-MM-DDTHH:MM:SS.sss on all rows; 12 values repeat (24 rows: X.fits and X.001.fits companions). |
| `UTTIME` | n | string | yes | - | - | UTC time at start of observation | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync. |
| `UTDATE` | n | string | yes | - | - | UTC date at start of observation (YYYY-MM-DD) | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync. |
| `EXPTIME` | n | float | yes | - | - | Exposure time (s) | present 70,617 (100.0%); range 0.0..1200.0; 126 distinct; top: 60.0 (8,901); 1e-05 (8,116); 10.0 (7,287). Source: raw EXPTIME text with decimal comma. 8,141 rows <= 1e-4 s (bias frames at 1e-05); 24 rows equal 0. |
| `RA` | y | string | yes | - | - | Pointing (deg) (J2000.0) | present 68,676 (97.3%), NULL 1,941; 473 distinct; top: 00:00:00 (4,886); 13:33:53 (2,420); 17:50:58 (2,290); 21:29:00 (1,916). Sexagesimal HH:MM:SS text although the model description says deg. Placeholder 00:00:00 on 4,886 rows (EQUINOX 0000.0 on 4,884); blank card on 1,941 rows; 81 rows end in a stray dot or comma (e.g. 15:39:3,) and 45 of them give no ra_deg. |
| `DEC` | y | string | yes | - | - | Pointing (deg) (J2000.0) | present 68,676 (97.3%), NULL 1,941; 499 distinct; top: 00:00:00 (4,886); -67:54:00 (2,420); -34:20:21 (2,290); -58:50:10 (1,916). Sexagesimal text. Placeholder 00:00:00 on 4,886 rows; blank on 1,941; 2,496 rows end in a stray dot (e.g. 11:49:09.), which converts; 20 rows with a trailing comma (e.g. 19:51:54,) give no dec_deg. |
| `EQUINOX` | n | string | yes | - | - | Standard FK5 epoch | present 68,676 (97.3%), NULL 1,941; 3 distinct: 2000.0 (63,789); 0000.0 (4,884); 19/06/26 (3). Source: raw EPOCH. 0000.0 is the no-pointing placeholder; 19/06/26 is a date on 3 rows; NULL where EPOCH is blank (nullable since 2026-12-09). |
| `TELFOCUS` | n | integer | yes | - | range 0 to inf | Telescope focus position (arbitrary units) | present 66,013 (93.5%), NULL 4,604; range 0..25000; 626 distinct. Source: raw FOCUSVAL. Sentinel -9999999 on 2,663 rows is nulled by the range rule (ERROR plus WARNING logged); blank on 1,941 more rows; 37 rows equal 0. |
| `TCSHA` | n | string | yes | - | - | TCS hour angle: HH:MM:SS | present 68,676 (97.3%), NULL 1,941; 23,840 distinct; min -0:00:00; max TEMP=9,4. Source: raw HA, [-]H:MM:SS. 3 rows hold non-time text (e.g. TEMP=9,4). |
| `TCSDATE` | n | string | yes | - | - | TCS local date (isot) | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync. |
| `EXTTEMP` | n | float | yes | - | range -60 to 60 | Temperature (deg C), weather tower | present 68,676 (97.3%), NULL 1,941; range 1.0..23.7; 172 distinct; top: 12.6 (1,975); 12.7 (1,729); 12.9 (1,337). Source: raw W-TEMP. Value 1.0 on 90 rows (suspect: failed sensor reading). |
| `AIRMASS` | n | float | yes | - | range 1 to inf | Airmass at start of observation | present 68,673 (97.2%), NULL 1,944; range 1.0..3.211; 1,531 distinct. Raw text such as 1.150. Exactly 1.0 on 3,180 rows and 1.043 on 14,884 rows (repeated telescope-control values). |
| `PRESSURE` | n | float | yes | - | range 0 to inf | Barometric pressure (mb), weather tower | present 68,676 (97.3%), NULL 1,941; range 1.0..767.3; 142 distinct; top: 760.3 (2,057); 759.1 (1,570); 759.9 (1,562). Source: raw W-BAR. Value 1.0 on 242 rows (suspect: failed sensor reading). |
| `HUMIDITY` | n | float | yes | - | range 0 to 100 | Relative humidity (%), weather tower | present 68,676 (97.3%), NULL 1,941; range 1.0..100.0; 72 distinct; top: 94.0 (3,251); 93.0 (2,957); 88.0 (2,750). Source: raw W-HUM. Value 1.0 on 25 rows (suspect: failed sensor reading). |
| `WEIGHT` | n | float | yes | - | - | This is the median over all pixels of the weight map | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync. |
| `BLANK` | n | integer | yes | - | - | Value used for NULL pixels | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync. |
| `DATE` | n | string | yes | - | - | Date the file was written | present 70,617 (100.0%); 70,613 distinct; min 2026-02-13T21:41:05; max 2026-12-09T01:29:49. Raw DATE equals DATE-OBS truncated to seconds on all 4,888 sampled files, so it is the exposure start, not the file-write date of the model description. |
| `DATAMAX` | n | float | yes | - | - | Maximal pixel value | present 110 (0.2%), NULL 70,507; range 2782.0..64369.0; 110 distinct; top: 3900.0 (1); 6270.0 (1); 8374.0 (1). Only on 110 rows (files saved through IRAF); blank elsewhere. |
| `DATAMIN` | n | float | yes | - | - | Minimal pixel value | present 110 (0.2%), NULL 70,507; range 383.0..2611.0; 89 distinct; top: 387.0 (4); 441.0 (4); 440.0 (4). Only on 110 rows (files saved through IRAF); blank elsewhere. |
| `TEXPTIME` | n | float | yes | - | - | The arithmetic sum of the integration time of all exposures included in this product (s). | present 70,617 (100.0%); range 0.0..1200.0; 126 distinct; top: 60.0 (8,901); 1e-05 (8,116); 10.0 (7,287). Source: raw EXPOSURE text with decimal comma. |
| `MJD-OBS` | n | float | yes | - | - | MJD at exposure start (d) | present 70,617 (100.0%); range 61084.90354103009..61383.06238255787; 70,605 distinct. Recomputed by the sync from DATE-OBS (astropy, UTC); raw JD is the fallback. |
| `MJD-END` | n | float | yes | - | - | MJD at exposure end (d) | present 70,617 (100.0%); range 61084.903547974536..61383.06469737269; 70,605 distinct. Computed by the sync as MJD-OBS + EXPTIME/86400. |
| `DATE-END` | n | string | yes | - | - | Exposure end | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync. |
| `TIMESYS` | n | string | yes | - | - | Time system used | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync; DATE-OBS time scale is not declared. |
| `LST` | n | string | yes | - | - | LST at start (s) | present 68,676 (97.3%), NULL 1,941; 44,967 distinct; min 00:00:01; max WS_DEFAULT=OFF. Source: raw ST. 3 rows hold non-time text (WS_DEFAULT=OFF). |
| `PI-COI` | n | string | yes | `UNKNOWN` | - | Name of the PI/Co-I | present 70,617 (100.0%); 20 distinct (personal names, not reproduced); UNKNOWN on 973 rows |
| `OBID` | n | integer | yes | - | - | Observation Block ID run number | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync. |
| `PRODCATG` | n | string | yes | - | - | Data product category | NULL on all 70,617 rows (blank in every synced header). Written blank by the sync. |
| `CHECKSUM` | y | string | no | - | - | HDU checksum | present 70,617 (100.0%); 70,615 distinct; min 00oZ10mX00mX00mX; max ZZZebYZbZYZbbYZb. Computed by astropy when the sync writes the file; recomputed by the 2026-12-10 site patch. 70,615 distinct. |
| `DATASUM` | y | string | no | - | - | Data unit checksum | present 70,617 (100.0%); 70,163 distinct; min 1000060791; max 999935129. Computed by astropy at write time; 70,163 distinct (10 values shared by several files). |
| `COMMENT` | n | string | yes | - | - | - | present 70,617 (100.0%); 26 distinct; top: 1A&A...376..3 (51,468);  2001A&A...376..3 (5,178); de: 2001A&A...376..3 (3,911); e: 2001A&A...376..3 (2,674). Standard FITS comment cards (2 per file). The column holds truncated fragments of the card text (26 distinct): an ingestion artefact, not a header defect. |
| `FOCRED` | n | boolean | yes | - | T/F (true/false/1/0/yes/no) | Focal reducer used | present 70,617 (100.0%); 2 distinct: False (41,213); True (29,404). Derived by the sync: reducer token in TELESCOP or RF token in INSTRUME. |

### 4.3 Cam1 model keywords (`models/cam1.json`, 19)

| Keyword | Mand. | Datatype | Nullable | Default | Allowed values / range | Description | Observed (dev, 70,617 rows) |
|---|---|---|---|---|---|---|---|
| `INSTMODE` | y | string | yes | - | - | Technique used during the observation | present 70,617 (100.0%); 2 distinct: PHOTOMETRY (50,551); PHOTOPOLARIMETRY (20,066). Computed by the sync from the INSTRUME tokens (Pol token gives PHOTOPOLARIMETRY); raw has no INSTMODE. |
| `FILTER` | y | string | yes | - | - | Filter name | present 68,615 (97.2%), NULL 2,002; 21 distinct; top: R (16,685); I (14,530); F2 (8,904); Clear (7,108). Raw FILTER blank on 2,002 rows (39 nights). Spelling variants: Clear/clear, Metano/METANO/metano/ch4, Vv, Ha_narrow#1, Ha_wide#2, wheel labels F0..F4. |
| `CCDSERN` | n | string | yes | - | - | CCD serial number | present 70,617 (100.0%); 2 distinct: 13740 (44,336); 4335 (26,281). Source: raw SERNO. 13740 and 4335 only. |
| `NFRAMES` | n | integer | yes | - | - | Number of frames in sequence | present 70,617 (100.0%); range 1..1; 1 distinct: 1 (70,617). Source: raw FRMCNT. |
| `ACQMODE` | n | string | yes | - | - | Acquisition mode | present 70,617 (100.0%); 2 distinct: Single (69,400); Kinetics (1,217). Single or Kinetics. |
| `PREAMP` | n | string | yes | - | - | Pre-amplifier gain | present 70,617 (100.0%); 5 distinct: 4x (33,982); 5.1x (20,034); 1x (12,458); 2.5x (2,639); 2x (1,504). Raw text with unit suffix (1x, 2x, 2.5x, 4x, 5.1x). |
| `VSHIFT` | n | float | yes | - | - | Vertical shift speed (ms) | present 70,617 (100.0%); range 1.29e-05..76.95; 2 distinct: 76.95 (44,336); 1.29e-05 (26,281). Raw text, sometimes decimal comma (76,95) or exponent (12.9E-06); the sync converts to float. |
| `EMGAIN` | n | integer | yes | - | range 0 to inf | Electron multiplier gain | present 70,617 (100.0%); range 0..0; 1 distinct: 0 (70,617). Source: raw EMREALGN; 0 on every row. |
| `VBIN` | n | integer | yes | - | - | Vertical binning (pix) | present 70,617 (100.0%); range 1..2; 2 distinct: 1 (60,611); 2 (10,006). Raw text, converted to integer. |
| `HBIN` | n | integer | yes | - | - | Horizontal binning (pix) | present 70,617 (100.0%); range 1..2; 2 distinct: 1 (60,611); 2 (10,006). Raw text, converted to integer. |
| `CCDTEMP` | n | float | yes | - | range -180 to 25 | CCD temperature (deg C) | present 69,468 (98.4%), NULL 1,149; range -72..-51; 14 distinct: -60 (41,277); -59 (23,103); -61 (2,518); -52 (919); -62 (511); -70 (335); -57 (253); -58 (249); -64 (140); -68 (110); -71 (47); -69 (4). Source: raw TEMP text with decimal comma. Sentinel -999 on 1,149 rows: the sync writes -999 as NULL since 0a53488; the rows of the snapshot were synced before that and are nulled by the range rule. The dev column was integer although the model says float, so the values stored up to 2026-12-10 are rounded (verified: -59.8 stored as -60, -58.5 as -59); since commit `e09a764` the column is double precision (run on dev 2026-12-10) and new values keep their decimals, but the stored values have not yet been re-read from the files (BKP-01 of `20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md`), so the distinct values above are the rounded ones. |
| `VCLKAMP` | n | string | yes | - | - | Clock amplitude: Normal, +1, +2, +3, +4 | present 70,617 (100.0%); 1 distinct: 0 (70,617). Raw integer 0 stored as text 0; the model description lists Normal, +1..+4. |
| `GAIN` | n | float | yes | - | - | Specifies the detector sensitivity in number of electrons per data | present 70,617 (100.0%); range 0.7..20.0; 11 distinct: 1.0 (33,977); 0.7 (19,925); 3.7 (8,983); 7.9 (2,094); 3.6 (2,082); 1.9 (1,504); 20.0 (894); 1.5 (545); 7.7 (462); 9.9 (146); 2.0 (5). Raw text, converted to float. |
| `RDNOISE` | n | float | yes | - | - | Specifies the detector readout noise in electrons | present 70,617 (100.0%); range 5.7..38.5; 13 distinct: 5.9 (33,977); 5.7 (19,925); 17.4 (6,415); 8.1 (2,568); 20.5 (2,094); 9.7 (1,973); 7.1 (1,504); 33.9 (894); 6.3 (545); 38.5 (462); 14.4 (146); 17.2 (109). Raw text, converted to float. |
| `ACSVRSN` | n | string | yes | - | - | S4ACS software version | present 70,617 (100.0%); 1 distinct: 2.102.30024.0 (70,617). Source: raw DLLVER (Andor SDK DLL version, not the S4ACS software the description names). |
| `DETECTOR` | y | string | no | - | - | Name of the detector | present 70,617 (100.0%); 7 distinct: Ikon (36,678); Ixon (19,912); IkonL (6,407); IKon (5,771); IAGPOL (999); Ikon 13740 (573); IKon13740 (277). Derived by the sync from the INSTRUME tokens (raw DETECTOR blank on 4,831 of 4,888 sampled files). 7 spellings. Serial 4335 carries Ikon/IKon on 5,654 rows and serial 13740 carries Ixon on 284 rows, so the token disagrees with CCDSERN. |
| `READMODE` | n | string | yes | - | - | Readout Mode | present 70,617 (100.0%); 1 distinct: Image (70,617). Image on every row. |
| `READTIME` | n | float | yes | - | - | Pixel readout time | present 70,617 (100.0%); range 2e-07..1e-06; 3 distinct: 1e-06 (63,589); 3.333333e-07 (6,561); 2e-07 (467). Raw float (s). |
| `PLATESCL` | n | float | no | - | range 0 to inf | Plate scale in arcsec/pixel | present 70,617 (100.0%); range 0.34..0.68; 3 distinct: 0.34 (45,041); 0.68 (25,343); 0.36 (233). Raw 0.34 (0.60m(BC)), 0.68 (focal reducer), 0.36 (1.60m focal reducer, 233 rows). 3,828 rows have FOCRED true with 0.34. |

### 4.4 Model keywords that never carry a value

These 14 keywords are in the model, are written as blank cards by the sync
(the raw headers do not carry them) and are NULL on all 70,617 rows: `BUNIT`,
`PROPOSAL`, `OBSERVER`, `OBSTYPE`, `DATEFILE`, `UTTIME`, `UTDATE`, `TCSDATE`,
`WEIGHT`, `BLANK`, `DATE-END`, `TIMESYS`, `OBID`, `PRODCATG`. Of them `OBSTYPE`
is `mandatory y`: the blank card satisfies the presence check, so the files
ingest, but every row has NULL where the DXU standard requires one of OBJECT,
ZERO, FLAT, DARK, FOCUS, COMP. `DATAMAX` and `DATAMIN` are populated on 110 rows
only (files saved through IRAF) and `EXTEND` is absent from the synced files
(substituted at ingestion).

| Keyword | Can be derived from existing data | Source |
|---|---|---|
| `OBSTYPE` | Yes, by rule | OBJECT and IMAGE text (bias, flat, dflat, foco) and EXPTIME; not reliable without a rule table |
| `OBSERVER` | Yes | Raw OBSERVER text, preserved in `OPER OBSERVER` (personal names) |
| `UTDATE`, `UTTIME`, `DATE-END`, `TIMESYS` | Yes | DATE-OBS (appears to be UTC) and EXPTIME |
| `DATEFILE` | Partly | Raw DATE is the exposure start, not the file-creation date; the file system time is the only other source |
| `PROPOSAL` | Partly | The OPD semester calendar, which has no such column |
| `TCSDATE`, `WEIGHT`, `BLANK`, `OBID`, `PRODCATG`, `BUNIT` | No / by definition | Not produced by the camera. `BUNIT` could be set to `adu` (the model example) and `PRODCATG` to a constant by decision |

### 4.5 Out-of-model keywords in synced headers (87)

The ingestion ignores these under the legacy policy (DEBUG log only). 84 come
from the camera software or the telescope control system and are also in the
raw files; 3 are `HIERARCH` cards (keyword with a space) added by the sync to
preserve legacy values. The meanings of the Andor parameters follow the Andor
SDK naming and have not been checked against the LNA camera software.
"Files with it" and "Blank" count the 4,888 surveyed synced files.

| Keyword | Files with it (of 4,888) | In raw too | FITS type | Blank | Observed values | Meaning |
|---|---|---|---|---|---|---|
| `NAXIS3` | 215 | yes | int | 0 | 9 distinct; 3..200 | Length of the third axis: number of frames of a kinetic-series cube (NAXIS = 3) |
| `HEAD` | 4,888 | yes | str | 4,831 | DZ936_FS,BR (57) | Camera head model string written by the camera software; blank on most files |
| `ACT` | 227 | yes | float | 0 | 37 distinct; 0.1334..16.0134 | Accumulation cycle time (s) (Andor camera-software parameter) |
| `KCT` | 227 | yes | float | 0 | 37 distinct; 0.1334..17.42011 | Kinetic cycle time (s) (Andor camera-software parameter) |
| `NUMACC` | 227 | yes | int | 0 | 1 (226); 2 (1) | Number of accumulations (Andor camera-software parameter) |
| `NUMKIN` | 227 | yes | int | 0 | 10 distinct; 1..200 | Number of kinetic-series frames (Andor camera-software parameter) |
| `IMGRECT` | 4,888 | yes | str | 0 | 1, 2048, 2048, 1 (3,199); 1, 1024,1024, 1 (1,689) | Image rectangle of the readout (hstart, hend, vend, vstart) as configured |
| `SUBRECT` | 4,888 | yes | str | 0 | 1, 2048,2048,1 (3,176); 1, 1024,1024,1 (1,674); 768, 1279,1279,768 (23); 451, 650,600,401 (11); 385, 640,640,385 (2); 257, 768,768,257 (2) | Sub-image rectangle after binning |
| `DATATYPE` | 4,882 | yes | str | 0 | Counts (4,882) | Label of the data units (Andor camera-software parameter) |
| `XTYPE` | 4,888 | yes | str | 0 | Pixel number (4,888) | X-axis calibration type (Andor camera-software parameter) |
| `XUNIT` | 4,888 | yes | int | 0 | 0 (4,888) | X-axis unit code (Andor camera-software parameter) |
| `RAYWAVE` | 4,888 | yes | float | 0 | 0.0 (4,888) | Rayleigh wavelength, spectroscopy field (Andor camera-software parameter) |
| `CALBWVNM` | 4,888 | yes | int | 0 | 0 (4,888) | Calibration wavelength, spectroscopy field (Andor camera-software parameter) |
| `TRIGGER` | 4,888 | yes | str | 0 | Internal (4,888) | Trigger mode (Andor camera-software parameter) |
| `CALIB` | 4,888 | yes | str | 0 | 0.,1.,0.,0. (4,888) | X-axis calibration polynomial coefficients (Andor camera-software parameter) |
| `DLLVER` | 4,888 | yes | str | 0 | 2.102.30024.0 (4,888) | Andor SDK DLL version; source of ACSVRSN |
| `EXPOSURE` | 4,888 | yes | str | 0 | 100 distinct; top 0,00001 (830); 60,00000 (622) | Exposure time as text with decimal comma (s); source of TEXPTIME |
| `TEMP` | 4,888 | yes | str | 0 | 14 distinct; top -59,8 (2,445); -59,1 (1,433) | CCD temperature (deg C) as text with decimal comma; source of CCDTEMP; -999 means not available |
| `OPERATN` | 4,888 | yes | int | 0 | 4 (4,888) | Operation code (Andor camera-software parameter) |
| `EMREALGN` | 4,888 | yes | int | 0 | 0 (4,888) | Real EM gain; source of EMGAIN |
| `OUTPTAMP` | 4,888 | yes | str | 0 | High Sensitivity (2,403); Conventional (1,526); High Capacity (796); Electron Multiplying (163) | Output amplifier / readout path (Andor camera-software parameter) |
| `SERNO` | 4,888 | yes | str | 0 | 13740 (3,199); 4335 (1,689) | Camera serial number; source of CCDSERN (13740 = iKon family, 4335 = iXon family, as named by the observers in INSTRUME) |
| `UNSTTEMP` | 4,888 | yes | str | 0 | 17 distinct; top -999 (4,808); -55,9 (33) | Unstabilised CCD temperature as text with decimal comma; -999 means not available |
| `BLCLAMP` | 4,888 | yes | bool | 0 | False (4,888) | Baseline clamp flag (Andor camera-software parameter) |
| `PRECAN` | 4,888 | yes | int | 0 | 0 (4,888) | Pre-scan setting (Andor camera-software parameter) |
| `FLIPX` | 4,888 | yes | int | 0 | 0 (4,888) | Horizontal flip flag (Andor camera-software parameter) |
| `FLIPY` | 4,888 | yes | int | 0 | 0 (4,888) | Vertical flip flag (Andor camera-software parameter) |
| `CNTCVTMD` | 4,888 | yes | int | 0 | 0 (4,888) | Count-convert mode (Andor camera-software parameter) |
| `CNTCVT` | 4,888 | yes | int | 0 | 0 (4,888) | Count-convert flag (Andor camera-software parameter) |
| `DTNWLGTH` | 4,888 | yes | float | 0 | 500.0 (4,888) | Detection wavelength (nm) (Andor camera-software parameter) |
| `SNTVTY` | 4,888 | yes | float | 0 | 0.0 (4,888) | Sensitivity (Andor camera-software parameter) |
| `SPSNFLTR` | 4,888 | yes | int | 0 | 0 (4,888) | Spurious-noise filter (Andor camera-software parameter) |
| `THRSHLD` | 4,888 | yes | float | 0 | 0.0 (4,888) | Photon-counting threshold (Andor camera-software parameter) |
| `PCNTENLD` | 4,888 | yes | int | 0 | 0 (4,888) | Photon-counting enable flag (Andor camera-software parameter) |
| `NSETHSLD` | 4,888 | yes | int | 0 | 0 (4,888) | Number of photon-counting thresholds (Andor camera-software parameter) |
| `PTNTHLD1` | 4,888 | yes | float | 0 | 0.0 (4,888) | Photon-counting threshold 1 (Andor camera-software parameter) |
| `PTNTHLD2` | 4,888 | yes | float | 0 | 0.0 (4,888) | Photon-counting threshold 2 (Andor camera-software parameter) |
| `PTNTHLD3` | 4,888 | yes | float | 0 | 0.0 (4,888) | Photon-counting threshold 3 (Andor camera-software parameter) |
| `PTNTHLD4` | 4,888 | yes | float | 0 | 0.0 (4,888) | Photon-counting threshold 4 (Andor camera-software parameter) |
| `AVGFTRMD` | 4,888 | yes | int | 0 | 0 (4,888) | Averaging-filter mode (Andor camera-software parameter) |
| `AVGFCTR` | 4,888 | yes | int | 0 | 1 (4,888) | Averaging-filter factor (Andor camera-software parameter) |
| `FRMCNT` | 4,888 | yes | int | 0 | 1 (4,888) | Frame count; source of NFRAMES |
| `PORTMODE` | 4,888 | yes | int | 0 | -1 (4,888) | Port mode (Andor camera-software parameter) |
| `LSHEIGHT` | 4,888 | yes | int | 0 | 0 (4,888) | Andor camera-software parameter |
| `LSSPEED` | 4,888 | yes | float | 0 | 0.0 (4,888) | Andor camera-software parameter |
| `LSALTDIR` | 4,888 | yes | int | 0 | 0 (4,888) | Andor camera-software parameter |
| `LSCTRL` | 4,888 | yes | int | 0 | 0 (4,888) | Andor camera-software parameter |
| `LSDIR` | 4,888 | yes | int | 0 | 0 (4,888) | Andor camera-software parameter |
| `FKSMODE` | 4,888 | yes | int | 0 | 0 (4,888) | Fast-kinetics storage mode (Andor camera-software parameter) |
| `FKTMODE` | 4,888 | yes | int | 0 | 0 (4,888) | Fast-kinetics trigger mode (Andor camera-software parameter) |
| `USERTXT1` | 4,888 | yes | str | 4,888 | always blank | User text field 1 (Andor camera-software parameter); always blank |
| `USERTXT2` | 4,888 | yes | str | 4,888 | always blank | User text field 2 (Andor camera-software parameter); always blank |
| `USERTXT3` | 4,888 | yes | str | 4,888 | always blank | User text field 3 (Andor camera-software parameter); always blank |
| `USERTXT4` | 4,888 | yes | str | 4,888 | always blank | User text field 4 (Andor camera-software parameter); always blank |
| `FRAME` | 4,888 | yes | str | 0 | 4,888 distinct; top 2026-02-14T03:12:51.133 (1); 2026-02-13T23:57:44.536 (1) | Exposure start time written by the camera software (identical to DATE-OBS on every sampled file) |
| `ESHTMODE` | 4,888 | yes | int | 0 | 0 (4,888) | Electronic-shutter mode (Andor camera-software parameter) |
| `PREAMPGAINTEXT` | 4,888 | yes | str | 4,888 | always blank | Pre-amplifier gain text (Andor camera-software parameter); always blank |
| `SPECTROGRAPHSERIAL` | 4,888 | yes | str | 4,888 | always blank | Spectrograph serial number (Andor camera-software parameter); always blank |
| `SHAMROCKISACTIVE` | 4,888 | yes | int | 0 | 0 (4,888) | Spectrograph (Shamrock) active flag (Andor camera-software parameter) |
| `SPECTROGRAPHNAME` | 4,888 | yes | str | 4,888 | always blank | Spectrograph name (Andor camera-software parameter); always blank |
| `SPECTROGRAPHISACTIVE` | 4,888 | yes | int | 0 | 0 (4,888) | Spectrograph active flag (Andor camera-software parameter) |
| `IRIGDATAAVAILABLE` | 4,888 | yes | int | 0 | 0 (4,888) | IRIG time-stamp data available flag (Andor camera-software parameter) |
| `IRIGDATA` | 4,888 | yes | str | 4,888 | always blank | IRIG time-stamp data (Andor camera-software parameter); always blank |
| `PIVENABLE` | 4,888 | yes | int | 0 | 0 (4,888) | PIV mode enable flag (Andor camera-software parameter) |
| `EXTENDEDDYNAMICRANGE` | 4,888 | yes | int | 0 | 0 (4,888) | Extended dynamic range flag (Andor camera-software parameter) |
| `MILLISECONDS` | 4,888 | yes | int | 0 | 0 (4,888) | Millisecond time-stamp flag (Andor camera-software parameter) |
| `DIRECTIRISPRESENT` | 4,888 | yes | int | 0 | 0 (4,888) | Direct iris present flag (Andor camera-software parameter) |
| `DIRECTIRISPOS` | 4,888 | yes | int | 0 | 0 (4,888) | Direct iris position (Andor camera-software parameter) |
| `SIDEIRISPRESENT` | 4,888 | yes | int | 0 | 0 (4,888) | Side iris present flag (Andor camera-software parameter) |
| `SIDEIRISPOS` | 4,888 | yes | int | 0 | 0 (4,888) | Side iris position (Andor camera-software parameter) |
| `CAMGAIN` | 4,888 | yes | str | 0 | 4x (2,158); 1x (1,241); 5.1x (1,239); 2x (148); 2.5x (102) | Pre-amplifier gain label as text (duplicates PREAMP) |
| `EPOCH` | 4,888 | yes | str | 91 | 2000.0 (4,184); 0000.0 (613) | Equinox of RA/DEC written by the telescope control system; source of EQUINOX; 0000.0 when no pointing data |
| `JD` | 4,888 | yes | str | 91 | 4,797 distinct; top 2461085.63392 (1); 2461085.49842 (1) | Julian date of the exposure as text; source of MJD-OBS when DATE-OBS is absent |
| `ST` | 4,888 | yes | str | 91 | 4,649 distinct; top 13:12:21 (3); 17:21:40 (3) | Local sidereal time as HH:MM:SS; source of LST |
| `HA` | 4,888 | yes | str | 91 | 2,551 distinct; top 01:11:47 (272); 01:11:49 (211) | Hour angle as [-]H:MM:SS; source of TCSHA |
| `IMAGE` | 4,888 | yes | str | 0 | 4,043 distinct; top bias_0009 (11); bias_004 (11) | Image name written by the camera software, without directory or extension |
| `LAMINA` | 1,688 | yes | str | 0 | 16 distinct; top L0 (1,111); LF (68) | Waveplate position label (L0..LF); meaning inferred from the name, not verified; present on 1,688 sampled files |
| `LAM-POS` | 1,688 | yes | str | 0 | 16 distinct; top 0 (1,111); 15 (68) | Waveplate position number; present on the same files as LAMINA |
| `FIL-POS` | 1,688 | yes | str | 0 | 2 (522); 4 (470); 3 (250); 0 (237); 1 (209) | Filter-wheel position number (matches the F0..F4 labels of FILTER); present on the same files as LAMINA |
| `FOCUSVAL` | 4,888 | yes | str | 91 | 349 distinct; top -9999999 (279); 25000 (274) | Telescope focus value as text; source of TELFOCUS; -9999999 means not available |
| `W-BAR` | 4,888 | yes | str | 91 | 141 distinct; top 759,9 (140); 758,5 (126) | Barometric pressure (mb) as text with decimal comma; source of PRESSURE |
| `W-TEMP` | 4,888 | yes | str | 91 | 152 distinct; top 14,9 (141); 15,1 (124) | External temperature (deg C) as text with decimal comma; source of EXTTEMP |
| `W-HUM` | 4,888 | yes | str | 91 | 71 distinct; top 100 (284); 99 (241) | Relative humidity (%) as text; source of HUMIDITY |
| `INST INSTRUME` | 4,888 | no (sync) | str | 0 | 24 distinct; top Cam1+Ikon (2,038); Cam1+Ixon + Pol (381) | HIERARCH card written by the sync: the raw INSTRUME string, preserved |
| `OPER OBSERVER` | 4,888 | no (sync) | str+blank | 120 | 112 distinct values (personal names, not reproduced) | HIERARCH card written by the sync: the raw OBSERVER text, preserved (personal names; values not reproduced here) |
| `TEL TELESCOP` | 4,888 | no (sync) | str | 0 | 0.60m(BC) (2,957); 0.60m(BC) focal reducer (1,899); 1.60m focal reducer (32) | HIERARCH card written by the sync: the raw TELESCOP string, preserved |
| `IRAF-TLM` | 6 | yes | str | 0 | 2026-06-28T23:02:23 (2); 2026-06-27T21:32:24 (1); 2026-06-27T21:32:18 (1); 2026-06-28T22:34:26 (1); 2026-06-28T22:37:30 (1) | IRAF last-modification time stamp; present on files that passed through IRAF |

### 4.6 Raw cards dropped by the sync

| Card | Where | Effect |
|---|---|---|
| `EXTEND` | Raw files carry `EXTEND = T`; 0 of 4,888 synced headers have it | The ingestion logs a WARNING and substitutes the default `T` on every file |
| Blank keyword (`        ` with a value) | 6 raw files saved through IRAF | Not present in the synced copy; no model effect |

## 5. Raw keyword to synced keyword mapping

`bc060_pipeline.py --telescope <BC060 or ZE060>` (`adapt_headers`) reads the
raw header, builds the new
header, and writes the file with checksums. Rules in order:

1. Original INSTRUME, OBSERVER and TELESCOP are copied to the `HIERARCH` cards
   `INST INSTRUME`, `OPER OBSERVER` and `TEL TELESCOP`.
2. INSTRUME, DETECTOR, OBSERVER, TELESCOP, FOCRED, the four site cards, PROPID,
   PI-COI and FILENAME are set from the rules of section 3.2.
3. For every keyword of the primary model and of the Cam1 model (CHECKSUM and
   DATASUM excepted): if the card is absent and a synonym card exists, the
   value is taken from the synonym; else if the keyword is nullable or has a
   default, a card with the default (or blank) is written; else the file fails
   (a non-nullable keyword without default; in practice only PLATESCL, because
   the sync sets INSTRUME, DETECTOR and FILENAME itself).
4. Every model value is converted to the model datatype. Text numbers with a
   decimal comma are accepted. A value that cannot be converted is written
   blank, with a WARNING in the sync log; no replacement value is invented.
5. MJD-OBS is recomputed from DATE-OBS; MJD-END is set to MJD-OBS plus
   EXPTIME/86400 when it is absent and both inputs are known.
6. A new primary HDU is written with the original pixel data and
   `checksum=True` (CHECKSUM and DATASUM added), verified on the copy.

Raw keywords and what becomes of them (counts from the 4,888 sampled raw files):

| Raw keyword | Raw files with the card (of 4,888) | Raw blank | Synced keyword(s) | Transformation by `bc060_pipeline.py` |
|---|---|---|---|---|
| `INSTRUME` | 4,888 | 0 | INSTRUME; DETECTOR; INSTMODE; FOCRED; `INST INSTRUME` | Split at `+`; first token is INSTRUME; first later token that is not RF/POL is DETECTOR (spelling kept); POL token gives INSTMODE PHOTOPOLARIMETRY else PHOTOMETRY; RF token sets FOCRED true; raw string kept in `INST INSTRUME` |
| `TELESCOP` | 4,888 | 0 | TELESCOP; FOCRED; `TEL TELESCOP` | First word looked up in {BC060: BC060, IAG, 0.60m(BC); PE160: PE160} (ZE060 profile: `Zeiss` gives ZE060); unmapped or blank gives the telescope of the profile with a WARNING; word `reducer` sets FOCRED true; raw string kept in `TEL TELESCOP` |
| `OBSERVER` | 4,768 | 0 | `OPER OBSERVER`; OBSERVER (blank) | Raw text moved to `OPER OBSERVER`; the model card OBSERVER is written with the model default, blank |
| `DETECTOR` | 4,888 | 4,831 | DETECTOR | Overwritten by the token derived from INSTRUME (raw DETECTOR is blank on most files) |
| `HEAD` | 4,888 | 4,831 | HEAD | Kept as is (out of model) |
| `DATE-OBS` | 4,888 | 0 | DATE-OBS | Kept; coerced to text; also parsed with astropy (UTC) to recompute MJD-OBS |
| `FRAME` | 4,888 | 0 | DATE-OBS (only if DATE-OBS absent) | Synonym; not used when DATE-OBS exists; kept as FRAME |
| `DATE` | 4,888 | 0 | DATE | Kept; coerced to text |
| `EXPTIME` | 4,888 | 0 | EXPTIME | Text with decimal comma converted to float (`1,50000` becomes 1.5) |
| `EXPOSURE` | 4,888 | 0 | TEXPTIME | Synonym; text with decimal comma converted to float; used only because TEXPTIME is absent in raw |
| `TEMP` | 4,888 | 0 | CCDTEMP | Synonym; text with decimal comma converted to float; -999 is written as NULL since 40922d2 (before that it was kept and nulled at ingestion) |
| `EMREALGN` | 4,888 | 0 | EMGAIN | Synonym; converted to integer |
| `SERNO` | 4,888 | 0 | CCDSERN | Synonym; kept as text |
| `FRMCNT` | 4,888 | 0 | NFRAMES | Synonym; converted to integer |
| `DLLVER` | 4,888 | 0 | ACSVRSN | Synonym; kept as text |
| `EPOCH` | 4,888 | 91 | EQUINOX | Synonym; kept as text (`2000.0`, `0000.0`, blank) |
| `JD` | 4,888 | 91 | MJD-OBS | Synonym; JD minus 2400000.5 only if DATE-OBS cannot be parsed; otherwise MJD-OBS is recomputed from DATE-OBS |
| `ST` | 4,888 | 91 | LST | Synonym; kept as text |
| `HA` | 4,888 | 91 | TCSHA | Synonym; kept as text |
| `FOCUSVAL` | 4,888 | 91 | TELFOCUS | Synonym; converted to integer; -9999999 is kept (nulled at ingestion) |
| `W-BAR` | 4,888 | 91 | PRESSURE | Synonym; text with decimal comma converted to float |
| `W-TEMP` | 4,888 | 91 | EXTTEMP | Synonym; text with decimal comma converted to float |
| `W-HUM` | 4,888 | 91 | HUMIDITY | Synonym; converted to float |
| `IMAGE` | 4,888 | 0 | IMAGE (not mapped) | FILENAME is built from the raw file name and sub-path, not from IMAGE |
| `RA` | 4,888 | 91 | RA | Kept as text (sexagesimal) |
| `DEC` | 4,888 | 91 | DEC | Kept as text (sexagesimal) |
| `AIRMASS` | 4,888 | 91 | AIRMASS | Text converted to float |
| `OBJECT` | 4,888 | 0 | OBJECT | Kept; transliterated to ASCII |
| `FILTER` | 4,888 | 324 | FILTER | Kept; blank stays blank |
| `GAIN` | 4,888 | 0 | GAIN | Text converted to float |
| `RDNOISE` | 4,888 | 0 | RDNOISE | Text converted to float |
| `VSHIFT` | 4,888 | 0 | VSHIFT | Text with decimal comma or exponent converted to float |
| `PREAMP` | 4,888 | 0 | PREAMP | Kept as text |
| `READMODE` | 4,888 | 0 | READMODE | Kept as text |
| `READTIME` | 4,888 | 0 | READTIME | Float kept |
| `HBIN` | 4,888 | 0 | HBIN | Text converted to integer |
| `VBIN` | 4,888 | 0 | VBIN | Text converted to integer |
| `ACQMODE` | 4,888 | 0 | ACQMODE | Kept as text |
| `PLATESCL` | 4,888 | 0 | PLATESCL | Converted to float; the sync fails the file if the keyword is missing, because the column is not nullable |
| `VCLKAMP` | 4,888 | 0 | VCLKAMP | Raw integer 0 written as the text 0 |
| `SIMPLE` | 4,888 | 0 | SIMPLE | Kept |
| `BITPIX` | 4,888 | 0 | BITPIX | Kept |
| `BSCALE` | 4,888 | 0 | BSCALE | Kept |
| `BZERO` | 4,888 | 0 | BZERO | Converted to float |
| `NAXIS` | 4,888 | 0 | NAXIS | Kept; NAXIS1, NAXIS2 (and NAXIS3) written by astropy from the data |
| `EXTEND` | 4,888 | 0 | (dropped) | The card is present in raw but absent from every sampled synced header; the ingestion substitutes the default T |
| `COMMENT` | 4,888 | 0 | COMMENT | Kept (2 standard FITS comment cards) |
| `ORIGIN` | 6 | 0 | ORIGIN | Kept when present (IRAF-saved files); otherwise the model default LNA |
| `DATAMAX` | 4 | 0 | DATAMAX | Kept when present (IRAF-saved files); otherwise blank |
| `DATAMIN` | 4 | 0 | DATAMIN | Kept when present (IRAF-saved files); otherwise blank |
| `OBSTYPE` | 0 | 0 | OBSTYPE | Absent in raw (no IMAGETYP either); set by the OBSTYPE rule set of the sync (section 3.2); blank when no rule applies |

Model keywords that the camera does not write and that the sync fills with a
constant, a calendar value or blank: ORIGIN (LNA), the four site cards, PROPID,
PI-COI, FOCRED, INSTMODE, FILENAME, MJD-END, CHECKSUM, DATASUM and the 14 keywords of
section 4.4. Every other raw card is copied unchanged (section 4.5).

## 6. Validation rules

The rules below are those of `lnapgdb/data_collector.py` at the baseline of
section 1.4. They are normative for a Cam1 file: a file that breaks a rule
marked "refused" is not ingested and is listed in the failed-files log of the
instrument.

| No. | Rule | Result when broken |
|---|---|---|
| V1 | The file MUST open as FITS and its primary HDU header MUST be readable. Extension suffixes `.fits`, `.fit`, `.fts` are scanned | Refused ("Error opening file") |
| V2 | INSTRUME MUST be present and not blank. A Cam1 run accepts only INSTRUME equal to `Cam1`, compared in lower case | Refused |
| V3 | A model file `models/<instrument>.json` MUST exist for the INSTRUME | Refused |
| V4 | Every keyword with `mandatory y` MUST be present as a card. A blank value counts as present. Mandatory keywords: NAXIS, NAXIS1, NAXIS2, PROPID, INSTRUME, OBSTYPE, FILENAME, DATE-OBS, RA, DEC, CHECKSUM, DATASUM (primary); INSTMODE, FILTER, DETECTOR (Cam1) | Refused ("mandatory ... missing from the header") |
| V5 | A value that is blank, whitespace, undefined or absent is replaced by the declared default; without default it becomes NULL if the keyword is nullable; otherwise the file is refused | Refused only for a non-nullable keyword with no default |
| V6 | Values MUST convert to the declared datatype: `string` text; `integer` through `int()`; `float` through `float()` (a decimal comma does not convert); `boolean` accepts T/F, true/false, 1/0, yes/no, any case | Warning and fallback of V5 |
| V7 | `range:min,max` is inclusive; `inf` is allowed. A value outside the range is logged as ERROR and replaced as in V5 (NULL for the nullable keywords). Ranges: OBSLONG -180..180; OBSLAT -90..90; OBSALT 0..inf; TELFOCUS 0..inf; EXTTEMP -60..60; AIRMASS 1..inf; PRESSURE 0..inf; HUMIDITY 0..100; EMGAIN 0..inf; CCDTEMP -180..25; PLATESCL 0..inf | ERROR logged; NULL; this is how the TELFOCUS sentinel -9999999 ends as NULL; CCDTEMP -999 no longer reaches this rule on files synced by 40922d2 (section 3.2) |
| V8 | An enumerated `allowed_values` list is compared after conversion and is case sensitive. OBSTYPE MUST be one of OBJECT, ZERO, FLAT, DARK, FOCUS, COMP | ERROR logged and NULL (OBSTYPE is nullable) |
| V9 | OBSLAT and OBSLONG written as sexagesimal text are converted to decimal degrees (WARNING) when the result is inside the range | Warning only |
| V10 | A keyword absent from the header that has a declared default gets the default (WARNING). Defaults: SIMPLE T, EXTEND T, PROPID UNKNOWN, ORIGIN LNA, PI-COI UNKNOWN | Warning only |
| V11 | After V10 a non-nullable keyword still without a value refuses the file. Non-nullable: SIMPLE, NAXIS, NAXIS1, NAXIS2, PROPID, INSTRUME, FILENAME, DATE-OBS, CHECKSUM, DATASUM (primary); DETECTOR, PLATESCL (Cam1) | Refused |
| V12 | A header keyword in neither model is ignored: DEBUG log for Cam1 (legacy), WARNING for non-legacy instruments | None |
| V13 | `ra_deg` and `dec_deg` are derived from RA and DEC. A bare number is decimal degrees; sexagesimal RA is hours and is multiplied by 15; DEC outside -90..90 gives NULL. An unparseable value gives NULL and a WARNING and does not refuse the file | Warning only |
| V14 | The identity of the row is `raw_path`, unique. FILENAME is a label | Duplicate raw_path inserts nothing |
| V15 | Night-folder rule (SPARC4 only today): a folder named exactly eight digits, a valid date not in the future, and a DATE-OBS date equal to the folder date or the day after. Not applied to Cam1 (open decision) | Refused where applied |

Not checked by the ingestion: that RA/DEC are plausible, that OBJECT agrees with
OBSTYPE, that DETECTOR agrees with CCDSERN, that PLATESCL agrees with FOCRED,
that DATE-OBS is UTC, and the value of a CHECKSUM against the data (the
ingestion stores the card; whether a mismatch is treated as an error was not
tested).

## 7. Conformance checklist

A Cam1 file (or a converted legacy file) is ready for ingestion when every
item is true. The items marked "target" are the requirements of the DXU
standard that the legacy data do not yet meet; they are listed in the plan
document.

| No. | Check | Needed to ingest | Target |
|---|---|---|---|
| C1 | One FITS primary HDU, readable, ASCII file name, size above 0 bytes, extension `.fits` | Yes | |
| C2 | The file sits under the synced root of its telescope (`/mnt/sto01/bc060/` or `/mnt/sto01/ze060/`) `<YYYYMMDD>/` and is named `<YYYYMMDD>_CAM1_<seq>.fits` with `<seq>` unique in the night | Yes (identity is the path) | |
| C3 | INSTRUME is exactly `Cam1` (any case) | Yes | |
| C4 | DETECTOR is a non-blank string | Yes | One spelling per camera (`iKon`, `iKonL`, `iXon`) consistent with CCDSERN |
| C5 | INSTMODE and FILTER cards present (FILTER MAY be blank) | Yes | FILTER non-blank; one spelling per filter |
| C6 | NAXIS, NAXIS1, NAXIS2 present integers; PLATESCL a positive float | Yes | |
| C7 | PROPID present (a calendar code or `UNKNOWN`) | Yes | A real code |
| C8 | OBSTYPE card present | Yes | Value in OBJECT, ZERO, FLAT, DARK, FOCUS, COMP |
| C9 | FILENAME present, non-blank | Yes | Unique and traceable to the raw file |
| C10 | DATE-OBS present, `YYYY-MM-DDTHH:MM:SS.sss` | Yes | Declared UTC (TIMESYS) |
| C11 | RA and DEC cards present (blank allowed) | Yes | Sexagesimal `HH:MM:SS.s` and `+-DD:MM:SS.s` or decimal degrees; no placeholder 00:00:00; no truncated text |
| C12 | CHECKSUM and DATASUM cards present (written by astropy `checksum=True`) and valid | Yes (presence) | Valid |
| C13 | Numeric keywords are numbers, with a decimal point, in the range of the model; unknown values are blank, never a sentinel | Out-of-range values become NULL | No sentinel written |
| C14 | OBSLONG, OBSLAT, OBSALT, SITEID present with the values of section 3.2 | No (nullable) | Yes |
| C15 | SIMPLE, BITPIX, BSCALE, BZERO, EXTEND, DATE present | No (temporarily optional) | Yes |
| C16 | TELESCOP equals the telescope of the file (`BC060` or `ZE060`); FOCRED true or false | No (nullable) | Yes |
| C17 | Frame is not a duplicate of an ingested raw_path | Yes | |
| C18 | Night folder equals the date of DATE-OBS or the day before (night-folder rule) | Not applied to Cam1 | Pending decision |

Quick self-check of a file, header only:

```text
python3 -c "from astropy.io import fits; h=fits.getheader('FILE.fits',0); \
print([k for k in ('INSTRUME','DETECTOR','INSTMODE','FILTER','NAXIS','NAXIS1','NAXIS2','PLATESCL','PROPID','OBSTYPE','FILENAME','DATE-OBS','RA','DEC','CHECKSUM','DATASUM') if k not in h])"
```

The command lists the mandatory or non-nullable keywords the header lacks; an
empty list means that V4 and V11 are satisfied apart from the values.

## 8. References

| Document | File name | Purpose |
|---|---|---|
| Plan for Cam1 data-model compatibility | `20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md` | Gaps between camera, sync and model, and the changes that close them |
| Cam2 header keyword ICD | `20261214_ROBOPD_ICD_Cam2-Header-Keywords_v01.md` | Sibling ICD for Cam2; same model and sync rules |
| Cam4 header keyword ICD | `20261214_ROBOPD_ICD_Cam4-Header-Keywords_v01.md` | Sibling ICD for Cam4; same model and sync rules |
| SPARC4 header keyword ICD | `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` | Sibling ICD for SPARC4 at PE160 |
| Header ingestion pipeline | `20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md` | Description of the ingestion pipeline |
| LNA DXU header standards | `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` | Standard of the primary and instrument header keywords (sheets `primary` and `cam1`) |
| Document Naming Dictionary & Standard | `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` | Naming formula, System and DocType codes |
| Guidelines for Producing, Versioning and Storing Documents in the LNA DMS | `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` | Layout of this document and versioning rules |
| BC060 re-sync and dev backfill report | `docs/REPORT-bc060-resync-backfill-20261210.md` (lnapgdb repository) | Numbers of the 2026-12-09/10 re-sync and backfill |
| BC060 site-coordinate patch report | `docs/REPORT-bc060-site-patch-20261210.md` (lnapgdb repository) | In-place patch of the site cards |
| Data models and validator | `models/primary_table.json`, `models/cam1.json`, `lnapgdb/data_collector.py`, `config/config.json` (lnapgdb repository) | Source of sections 4 and 6 |
| Sync pipeline | `bc060_pipeline.py`, `frame_type_rules.py`, `README.md` (lna-legacy-data-sync repository, commit `0a53488`) | Source of sections 2, 3 and 5 |

## Appendix A. Glossary

| Term | Definition |
|---|---|
| BC060 | The 0.60 m Boller & Chivens telescope of the OPD |
| ZE060 | The 0.60 m Zeiss telescope of the OPD |
| Cam1 | Photometric Camera #1 used at the BC060 and the ZE060 (Andor iKon and iXon CCD cameras, optional polarimeter module and focal reducer) |
| CORRUPT | State of a raw file that the sync cannot copy: 0 bytes, unreadable, or non-ASCII |
| DXU | The LNA data exchange header standard and its database of observation headers |
| Focal reducer (RF) | Optical element that shortens the focal length; recorded as FOCRED |
| HIERARCH card | FITS card whose keyword is longer than 8 characters or contains a space, such as `INST INSTRUME` |
| ICD | Interface Control Document |
| Legacy instrument | An instrument whose out-of-model keywords the ingestion ignores (`legacy: true`) |
| Night | The observing night; the folder date, not the date of DATE-OBS |
| OPD | Observatorio do Pico dos Dias |
| raw_path | Absolute path of the synced file; the identity of a database row |
| Sentinel | A placeholder number meaning "no value", for example -999 or -9999999 |
| Sync | The `bc060_pipeline.py` copy of raw nights to the synced tree of a telescope (`/mnt/sto01/bc060` or `/mnt/sto01/ze060`) with adapted headers |
| Synced file | The adapted copy in the synced tree of a telescope that the ingestion reads |

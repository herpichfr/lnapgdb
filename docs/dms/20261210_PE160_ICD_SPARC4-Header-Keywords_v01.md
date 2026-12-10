# SPARC4 Raw Data: DXU Header-Keyword Interface Control Document

## Document control

| Field | Value |
|---|---|
| Document identifier | Not assigned |
| Title | SPARC4 Raw Data: DXU Header-Keyword Interface Control Document |
| File name | `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` |
| Version | 01 (matches `v01` in the file name) |
| Status | Draft |
| Author | Herpich F. R. |
| Institution | Brazilian National Laboratory for Astrophysics (LNA) |
| Effective date | 2026-12-10 |
| Review interval | At each change of the SPARC4 or primary header-keyword model, of the ingestion validator or of the DXU standard, or at least annually |
| Classification | Internal |
| Related documents | `20261210_BC060_ICD_Cam1-Header-Keywords_v01.md` (Cam1 header-keyword ICD); `20261210_BC060_PLA_Cam1-Data-Model-Compatibility_v01.md` (Cam1 data-model compatibility plan); `20261210_ROBOPD_INF_Header-Ingestion-Pipeline_v01.md` (header ingestion pipeline); `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` (DXU header standard); `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` (naming standard); `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` (DMS usage guideline) |

This document is the interface control document (ICD) between the SPARC4
instrument team, which writes the FITS headers of the raw frames, and the LNA
database team, which ingests those headers into the LNA database (lnapgdb).
It lists every header keyword that the ingestion software knows for SPARC4,
every keyword that real SPARC4 frames carry outside that set, the rules by
which the ingestion validates each value, and the conditions under which a
file is refused. It is written so that a SPARC4 file that follows it ingests
without warnings or refusals.

## Revision history

| Version | Date | Author | Change description |
|---|---|---|---|
| 01 | 2026-12-10 | Herpich F. R. | Initial issue, draft. |

### Versioning of this document

This document follows the `vNN` rule of the LNA DMS usage guideline
(`20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md`, section 4). A new issue
raises the version to `vNN+1` in both the file name and the Version field of
the document control table, updates the date block of the file name and the
effective date, and adds one row to the revision history. The new issue is
uploaded to the DMS as a new version of the same DMS file, never as a separate
document. Document identifier, status and review interval are completed when
the DXU CCB assigns them.

## 1. Purpose, scope and conventions

### 1.1 Purpose

This document defines:

- the data produced by SPARC4 as seen by the database: file format, directory
  layout, file naming, night-folder rule and file identity (section 2);
- the dictionary of header keywords for SPARC4 raw frames, with datatype,
  allowed values and the values observed in real data (section 3);
- the validation rules the ingestion applies to each header (section 4);
- a conformance checklist for the instrument team and the list of deviations
  found in current data (section 5); and
- the change-control route for new or changed keywords (section 6).

### 1.2 Scope and audience

The audience is the SPARC4 instrument and software team, the LNA database
team and the DXU CCB (the board that controls the LNA data-exchange header
standard). The document covers raw (unprocessed) SPARC4 frames written to the
SPARC4 raw-data root. It does not cover processed frames (the model has
keywords reserved for them, such as `WEIGHT`), the Cam1 instrument (see
`20261210_BC060_ICD_Cam1-Header-Keywords_v01.md`) or the internal design of the
ingestion pipeline (see `20261210_ROBOPD_INF_Header-Ingestion-Pipeline_v01.md`).

### 1.3 Conventions

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY have the following
meaning in this document:

| Word | Meaning |
|---|---|
| MUST, MUST NOT | An absolute requirement or prohibition: a file that breaks it is refused or loses data at ingestion |
| SHOULD, SHOULD NOT | A strong recommendation; a deviation needs a reason that the author can state, and it produces a warning or a NULL at ingestion |
| MAY | A permitted option |

Statements about the behavior of the ingestion describe the software of
section 1.4. Items marked "Recommendation of this document" are proposals that
the software does not enforce and that the DXU CCB has not yet decided.
Keyword names are written in `code` style. "Card" means one 80-character
keyword record of the FITS header.

### 1.4 Software and data baseline

| Item | Value |
|---|---|
| Software | lnapgdb, git commit `e09a764`, branch `dev` (`8a537fa` plus the CCDTEMP step of `sync_schema`; working tree clean at the start of the work) |
| Models described | `models/primary_table.json` (55 keywords) and `models/sparc4.json` (69 keywords), kept in step with `models/primary_table.csv` and `models/sparc4.csv` |
| Validator described | `lnapgdb/data_collector.py` (functions `process_file`, `validate_data`, `_validate_value`, `get_allowed_values`, `_is_absent`, `_default_for`, `check_night_folder`) and `lnapgdb/coords.py` |
| Configuration described | `config/config.json`, entry `instruments.sparc4` |
| Database observed | schema `dev` (development), tables `dev.primary_table` joined to `dev.sparc4` on `id`, read-only queries on 2026-12-10 |
| Raw data observed | SPARC4 raw-data mounts, read-only, 2026-12-10 |

The database is the development schema. Production may differ. The observed
values quoted in section 3 come from the 197,953 SPARC4 frames in the
development schema (nights 20260917 to 20261209) and from a header
survey of the raw data on disk (section 3.1).

## 2. Data description

### 2.1 Instrument

SPARC4 (Simultaneous Polarimeter and Rapid Camera for Surveys) is a
four-channel imager and polarimeter on the 1.6 m Perkin-Elmer telescope
(`TELESCOP = PE160`) of the Pico dos Dias Observatory (`SITEID = OPD`), Brazil.
The four channels observe the same field simultaneously, each with its own
camera and its own acquisition control software (ACS), and write their frames
independently. In the file tree the channels are the mounts
`win_sparc4acs1` to `win_sparc4acs4`. A fifth mount, `win_sparc4acs5`, exists
but is empty and unused.

| Channel | Band (model description) | Raw-data mount | File-name channel tag | CCD serial (`CCDSERN`, observed) | Frames in the development database |
|---|---|---|---|---|---|
| 1 | g | `win_sparc4acs1` | `s4c1` | 14364 | 31,641 |
| 2 | r | `win_sparc4acs2` | `s4c2` | 9915 | 63,760 |
| 3 | i | `win_sparc4acs3` | `s4c3` | 9916 | 51,474 |
| 4 | z | `win_sparc4acs4` | `s4c4` | 9917 | 51,078 |

In every one of the 197,953 database rows the channel of the mount, the `s4c<N>`
tag of the file name and the `CHANNEL` keyword agree (acs1 = CHANNEL 1: 31,641; acs2 = CHANNEL 2: 63,760; acs3 = CHANNEL 3: 51,474; acs4 = CHANNEL 4: 51,078).

Observing modes, as observed in `INSTMODE`: `PHOT` (photometry, no waveplate,
`WPSEL = None`) and `POLAR` (polarimetry, waveplate L2 or L4 in the beam).
Header values of the observatory site are constant in all frames:
`OBSLONG = -45.5825`, `OBSLAT = -22.534`, `OBSALT = 1864` (m).

### 2.2 File format

- Format: FITS (NOST 100-2.0), one file per frame per channel, extension `.fits`.
- HDUs: a single primary HDU holding a two-dimensional image. All
  2,865 headers read in the survey of section 3.1 have exactly
  one HDU, so SPARC4 raw files have no extension. The ingestion reads only the
  header of the primary HDU (`hdul[0].header`); it never reads pixel data.
- Pixel format: `BITPIX = 16`, `BSCALE = 1`, `BZERO = 32768` (unsigned 16-bit
  integers), `NAXIS = 2`.
- Header length in the survey: 103 to 106 cards
  (three 2880-byte blocks, 8640 bytes, for the sampled frames).
- Integrity cards: `CHECKSUM` and `DATASUM` are present in every sampled
  header and are mandatory in the model. The collector opens the file with
  checksum verification on; a mismatch is reported by the FITS library as a
  warning and does not by itself refuse the file.
- Frame geometry observed in the development database:

| `NAXIS1` x `NAXIS2` (pix) | `VBIN` x `HBIN` | File size (bytes) | Frames | Share |
|---|---|---|---|---|
| 1024 x 1024 | 1 x 1 | 2,108,160 | 180,028 | 90.9% |
| 512 x 512 | 2 x 2 | 535,680 | 17,309 | 8.7% |
| 128 x 128 | 2 x 2 | 43,200 | 368 | 0.2% |
| 256 x 256 | 2 x 2 | 141,120 | 248 | 0.1% |

The file sizes are those of an unprocessed frame: header of 8640 bytes plus the
image padded to a multiple of 2880 bytes; they agree with the sizes found on
disk (below). Of the 2 x 2 binned frames, nearly all use the electron-multiplying
output amplifier at 10 MHz (`EMMODE = Electron Multiplying`, `READRATE = 10`); the
128 x 128 and 256 x 256 frames are sub-array readouts (`INITLIN` and
`INITCOL` 385 and 257 respectively).

### 2.3 Data volume and rates

On disk, counted on 2026-12-10 by listing the four mounts (read-only):

| Item | Value |
|---|---|
| `.fits` files under the four mounts | 1,741,326 |
| Files in night folders `YYYYMMDD` | 1,707,451 in 145 night folders (20260601 to 20261209) |
| Files per channel in night folders | acs1 217,588; acs2 532,137; acs3 484,644; acs4 473,082 |
| Files in folders that are not night folders (test or temporary folders such as `20261119testes`, `20260825_tests`, `_temp`) | 33,875 in 32 folders; not ingested by the watcher |
| Files per night, all channels | min 4, median 4,545, max 81,446 |
| File sizes on `win_sparc4acs1` (measured, 225,635 files) | 2,108,160 B: 221,655, 141,120 B: 1,898, 535,680 B: 1,085, 43,200 B: 989; total 0.47 TB |

The raw volume of the four mounts is estimated at about
3.6 TB (the mean file size of acs1 times the
number of files; only acs1 was measured by size).

In the development database (frames ingested from night 20260917 to
20261209):

| Item | Value |
|---|---|
| Frames | 197,953 in 51 nights |
| Volume (from file sizes of the frame geometries above) | about 389 GB |
| Frames per night, all channels | min 160, median 1,960, mean 3,881, max 18,197 |
| Volume per night | min 0.34 GB, median 4.13 GB, mean 7.62 GB, max 32.22 GB |
| Frames per channel and night | min 40, median 424.5, max 12,113 |
| Frames per channel and UT hour | median 60, 95th percentile 797, max 6,739 (about 1.9 frames/s) |

Frames of one night arrive as series (cycles of a sequence); a high-cadence
series produces thousands of small frames per channel per hour. Exposure time
(`EXPTIME`) ranges from 1e-05 s (written for all ZERO frames and for some frames
of other types) to 600 s for object frames. For scale, the ingestion of one night of 5,980 frames took 19 minutes
with 12 worker processes (`docs/REPORT-sparc4-dev-ingest-20261208.md` in the
lnapgdb repository).

### 2.4 Directory layout and file naming

```text
$SPARC4_PATH/win_sparc4acs<N>/<YYYYMMDD>/<YYYYMMDD>_s4c<N>_<seq>[_<type>].fits
```

`$SPARC4_PATH` is the raw-data root of the ingestion host (configuration key
`instruments.sparc4.raw_data_directory`); on the host used for this document it
is `/mnt/sparc4`. Examples (real names):

```text
/mnt/sparc4/win_sparc4acs1/20261207/20261207_s4c1_000001_zero.fits
/mnt/sparc4/win_sparc4acs2/20261207/20261207_s4c2_000147_zero.fits
```

| Element | Rule | Observed |
|---|---|---|
| `win_sparc4acs<N>` | one mount per channel, `<N>` = 1 to 4 | acs1 to acs4 |
| `<YYYYMMDD>` (folder) | night folder: the local calendar date of the start of the night, exactly eight digits | 145 night folders |
| `<YYYYMMDD>` (file) | same date as the folder | equal to the folder date in all but 606 files (605 in folder 20261107 carry the date 20261108; 1 in 20260703 carries 20260707) |
| `s4c<N>` | channel tag, equal to the mount number | all files |
| `<seq>` | six-digit frame counter of the channel and night, starting at 000001 | six digits in all files in night folders |
| `_<type>` | optional free label of the observer or the ACS (for example `zero`, `dflat`, an object name) | 1,741,326 files; the label is not interpreted by the ingestion |
| extension | `.fits` (the watcher also accepts `.fit` and `.fts`, case-insensitive) | `.fits` only |

Folders that are not exactly eight digits (test folders such as `*testes`,
`*_tests`, `*TESTES`, `_temp`, and the `today` shortcut) are skipped by the
watcher by design. A file in such a folder that is handed explicitly to the
ingestion is refused by the night-folder rule of section 2.5.

### 2.5 Night-folder rule

Configuration key `instruments.sparc4.enforce_night_folder` is `true`.
Function `check_night_folder` refuses a SPARC4 file at ingestion (CRITICAL,
"misnamed night folder") when any of these holds:

1. no parent folder of the file below the raw-data root is named with exactly
   eight digits ("not a YYYYMMDD folder");
2. the eight digits are not a valid calendar date;
3. the folder date is later than today (local date of the ingestion host);
4. the `DATE-OBS` header value (read from its first ten characters, `YYYY-MM-DD`)
   parses and its date is neither the folder date N nor N+1.

Rule 4 expresses the UTC-3 observatory time: an observation made in local night N
has a UT date N (evening before 21:00 local) or N+1 (after 21:00 local). A
missing or unparseable `DATE-OBS` skips rule 4 only. A refused file is not
inserted; it is listed in the issue log of its night
(`~/logs/ingest_issues/sparc4_<night>.jsonl`, record type `rejected`) and in
the failed-files log, and the daily report shows it. In the header survey of
section 3.1.1, 2,865 files were checked against rule 4 and one violates it
(`20260703/20260707_s4c2_001937_dark.fits`, `DATE-OBS` 2026-07-07; section 5.2, D14);
in the database no frame violates it.
One real case has occurred: on 2026-12-08 the acs3 and acs4 folders of night
20261207 had been created as `20271207`; the folder rule would refuse the files
of such a folder (the date lies in the future), so a misnamed folder MUST be
renamed by the instrument team before ingestion. The folders `20271207` are not
present on disk now.

### 2.6 File identity

The identity of a frame in the database is its absolute path on the ingestion
host (`raw_path`), which carries a unique index (`primary_table_pkey`). The header keyword
`FILENAME` is stored as a plain attribute and MAY repeat between nights or
channels; in the development database there are 197,953 distinct
paths and 197,953 distinct `FILENAME` values for 197,953 frames, and
`FILENAME` equals the file name of the path in 197,953 of them. A
file already stored under the same path is not inserted again and is reported
as an insert failure. Therefore:

- a file MUST NOT be moved or renamed after it has been ingested;
- a file MUST NOT be rewritten in place with other content under the same path;
- the `FILENAME` card SHOULD equal the real file name.

## 3. Keyword dictionary

### 3.1 How to read the tables

The dictionary has four groups. The counts are those of lnapgdb `e09a764`.

| Group | Section | Source | Keywords |
|---|---|---|---|
| (a) Primary (shared) model keywords | 3.2 | `models/primary_table.json` | 55 |
| (b) SPARC4 instrument model keywords | 3.3 | `models/sparc4.json` | 69 |
| (c) Keywords present in headers but outside the model | 3.4 | header survey | 4 ignored engineering keywords; 0 other unclassified |
| (d) Model keywords never seen in a real SPARC4 header | 3.5 | header survey and database | 21 of the 124 model keywords |

A SPARC4 header is validated against the union of groups (a) and (b). When a
keyword is in both models the primary model takes it; there is no such keyword
today.

Columns of the tables of groups (a) and (b):

| Column | Meaning |
|---|---|
| Keyword | FITS keyword (also the column name in the database) |
| Mand. | `y`: the card MUST be present in the header, whatever its value, or the file is refused. `n`: optional. `n (temp.)`: temporarily optional (see below). `n (processed frames only)`: only processed frames carry it |
| Type | Declared datatype: `string`, `integer`, `float` or `boolean`; coercion rules in section 4.4 |
| Null. | `y`: a blank, missing or invalid value is stored as NULL (with a WARNING); `n`: it is not allowed to be NULL, and the file is refused unless the model has a default |
| Default | Value substituted by the validator when the card is absent, blank or invalid; `-` when the model declares none |
| Allowed values / range | How the validator interprets the model's `allowed_values`; see section 4.5 for the notation. Text matches are exact and case-sensitive |
| Description (model) | Text of the model |
| Observed in dev database | Values stored for the 197,953 SPARC4 frames of the development schema (nights 20260917 to 20261209): minimum .. maximum for numbers, distinct values with counts for enumerations and short lists, and the share of rows that are not NULL. A NULL in the database may mean an absent card, a blank card, or a value nulled because it violated the model; the next column separates the first two |
| Header survey | Share of the 2,865 surveyed headers (section 3.1.1) in which the card is present, and in which it is present but blank (an empty string or an undefined value). `absent` means the card was never found |

Rules of the mandatory flag, in force since 2026-12-10: `y` means the card
must be present in the header or the file is refused (section 4.2). `SIMPLE`,
`BSCALE`, `BZERO`, `BITPIX`, `EXTEND` and `DATE` are temporarily `n` (the model
declares them `n`) pending the standardization of headers across the
observatory; SPARC4 headers do not carry `EXTEND` or `DATE` today (section 5.2).
`WEIGHT` applies only to processed frames and is `n` for raw data.

Ranges removed on 2026-12-10: the ranges of `INSTROT`, `GMIR`, `WPANG`,
`CALWANG`, `ANALANG`, `INITLIN`, `INITCOL`, `FINALLIN`, `FINALCOL` and `WPPOS`
were removed from the SPARC4 model because the instrument team has not
confirmed them. These ten keywords are validated for datatype only until the
team supplies confirmed ranges (section 6). Their observed ranges are
reported in the tables as information, not as a rule.

#### 3.1.1 Survey scope

| Item | Value |
|---|---|
| Method | Header of the primary HDU of selected files read with astropy (`ignore_missing_end`, header only, no pixel data), read-only, 2026-12-10 |
| Population | all `*.fits` files in night folders (`YYYYMMDD`) of the four SPARC4 mounts; test and temporary folders excluded |
| Coverage | every night folder of every channel: 577 channel-nights in 145 nights (20260601 to 20261209) |
| Sample | 2,865 headers; 1 to 23 per channel-night (median 3), spread evenly over the numbered sequence of each channel-night |
| Per channel | acs1 680; acs2 810; acs3 661; acs4 714 |
| Unreadable files | 0 |
| Keywords found | 107 distinct (see section 3.4 for those outside the model) |

The survey is a sample, not a census: percentages are indicative and rare
conditions can be missed. The database columns are complete counts for the
197,953 ingested frames. The survey covers June to December 2026; the database
holds the nights from 20260917, so the two populations differ (early nights
include engineering and test acquisitions).

### 3.2 Group (a): primary (shared) model keywords

These 55 keywords are shared by all instruments (`models/primary_table.json`).
`OBSTYPE` accepts `COMP` although the DXU standard sheet lists only
`OBJECT, ZERO, FLAT, DARK, FOCUS`; SPARC4 does not use `COMP`.

| Keyword | Mand. | Type | Null. | Default | Allowed values / range (as validated) | Description (model) | Observed in dev database | Header survey: present / blank % |
|---|---|---|---|---|---|---|---|---|
| `SIMPLE` | n (temp.) | boolean | n | `T` | logical T or F | Standard FITS (NOST-100-2.0) | T (197,953); non-NULL 100% | 100 / 0 |
| `BSCALE` | n (temp.) | integer | y | - | any value of the datatype | Linear factor in scaling equation | 1 (197,953); non-NULL 100% | 100 / 0 |
| `BZERO` | n (temp.) | float | y | - | any value of the datatype | value = fits-value*BSCALE+BZERO | 32768 (197,953); non-NULL 100% | 100 / 0 |
| `BUNIT` | n | string | y | - | any value of the datatype | Physical unit of array values | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `BITPIX` | n (temp.) | integer | y | - | any value of the datatype | # bits storing pix values | 16 (197,953); non-NULL 100% | 100 / 0 |
| `NAXIS` | y | integer | n | - | any value of the datatype | # of axes in frame | 2 (197,953); non-NULL 100% | 100 / 0 |
| `NAXIS1` | y | integer | n | - | any value of the datatype | # of pixels/row | 1024 (180,028); 512 (17,309); 128 (368); 256 (248); non-NULL 100% | 100 / 0 |
| `NAXIS2` | y | integer | n | - | any value of the datatype | # of rows (also # of scan lines) | 1024 (180,028); 512 (17,309); 128 (368); 256 (248); non-NULL 100% | 100 / 0 |
| `EXTEND` | n (temp.) | boolean | y | `T` | logical T or F | Extensions may be present | T (197,953); non-NULL 100%; default substituted (card absent from headers) | absent (0/2,865) |
| `PROPID` | y | string | n | `UNKNOWN` | any value of the datatype | The identification code assigned to each observing run by the Science Committee | 30 distinct; top: OP2026B-017 (38,044); OP2026B-019 (29,666); OP2026B-004 (18,197); OP2026B-018 (15,938); non-NULL 100%; UNKNOWN (default for blank): 2,722 | 100 / 18.7 |
| `PROPOSAL` | n | string | y | - | any value of the datatype | Through where the proposal was received | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `OBSERVER` | n | string | y | - | any value of the datatype | Name of the observer | free text, 53 distinct values (names; not listed); non-NULL 97.6% | 100 / 15.8 |
| `OBJECT` | n | string | y | - | any value of the datatype | Target as given by the user | 59 distinct; e.g. DOMEFLAT (70,535); ZERO (45,167); non-NULL 94.3% | 100 / 10.4 |
| `ORIGIN` | n | string | y | `LNA` | any value of the datatype | Who delivers the data | LNA (197,953); non-NULL 100%; default substituted (card absent from headers) | absent (0/2,865) |
| `TELESCOP` | n | string | y | - | any value of the datatype | Telescope name | PE160 (197,953); non-NULL 100% | 100 / 0 |
| `SITEID` | n | string | y | - | any value of the datatype | Observatory/Site | OPD (197,953); non-NULL 100% | 100 / 0 |
| `OBSLONG` | n | float | y | - | -180 to 180 inclusive (range:-180,180) | Observatory East Longitude (DEG, -180 to 180) | -45.5825 (197,953); non-NULL 100% | 100 / 0 |
| `OBSLAT` | n | float | y | - | -90 to 90 inclusive (range:-90,90) | Observatory North Latitude (DEG, -90 to 90) | -22.534 (197,953); non-NULL 100% | 100 / 0 |
| `OBSALT` | n | float | y | - | >= 0 (range:0,inf) | Observatory elevation above sea level (m) | 1864 (197,953); non-NULL 100% | 100 / 0 |
| `INSTRUME` | y | string | n | - | any value of the datatype | Instrument used | SPARC4 (197,953); non-NULL 100% | 100 / 0 |
| `OBSTYPE` | y | string | y | - | one of: OBJECT, ZERO, FLAT, DARK, FOCUS, COMP (exact match) | Image type: OBJECT, ZERO, FLAT, DARK, FOCUS | OBJECT (77,481); FLAT (70,935); ZERO (45,167); FOCUS (4,166); DARK (204); non-NULL 100% | 100 / 0.7 |
| `FILENAME` | y | string | n | - | any value of the datatype | Original file name | 197,953 distinct; non-NULL 100% | 100 / 0 |
| `DATEFILE` | n | string | y | - | any value of the datatype | File creation date | 197,950 distinct; non-NULL 100% | 100 / 0 |
| `DATE-OBS` | y | string | n | - | any value of the datatype | Exposure start | 189,864 distinct; non-NULL 100% | 100 / 0 |
| `UTTIME` | n | string | y | - | any value of the datatype | UTC time at start of observation | 189,828 distinct; non-NULL 100% | 100 / 0 |
| `UTDATE` | n | string | y | - | any value of the datatype | UTC date at start of observation (YYYY-MM-DD) | 52 distinct; e.g. 2026-10-22 (17,317); 2026-11-16 (11,846); non-NULL 80.5% | 100 / 0 |
| `EXPTIME` | n | float | y | - | any value of the datatype | Exposure time (s) | 1e-05 .. 600; non-NULL 100% | 100 / 0 |
| `RA` | y | string | y | - | any value of the datatype | Pointing (deg) (J2000.0) | sexagesimal strings (see ra_deg/dec_deg); non-NULL 99.9% | 100 / 1.8 |
| `DEC` | y | string | y | - | any value of the datatype | Pointing (deg) (J2000.0) | sexagesimal strings (see ra_deg/dec_deg); non-NULL 99.9% | 100 / 1.8 |
| `EQUINOX` | n | string | y | - | any value of the datatype | Standard FK5 epoch | 2000.0 (197,953); non-NULL 100% | 100 / 0 |
| `TELFOCUS` | n | integer | y | - | >= 0 (range:0,inf) | Telescope focus position (arbitrary units) | 0 .. 35300; non-NULL 96.1% | 100 / 0.9 |
| `TCSHA` | n | string | y | - | any value of the datatype | TCS hour angle: HH:MM:SS | 9,572 distinct; non-NULL 99.989% | 100 / 0 |
| `TCSDATE` | n | string | y | - | any value of the datatype | TCS local date (isot) | 14,646 distinct; non-NULL 99.989% | 100 / 0 |
| `EXTTEMP` | n | float | y | - | -60 to 60 inclusive (range:-60,60) | Temperature (deg C), weather tower | 6.2 .. 21.7; non-NULL 99.9% | 100 / 0.1 |
| `AIRMASS` | n | float | y | - | >= 1 (range:1,inf) | Airmass at start of observation | 1 .. 2.547; non-NULL 99.989% | 100 / 0 |
| `PRESSURE` | n | float | y | - | >= 0 (range:0,inf) | Barometric pressure (mb), weather tower | 751.8 .. 766.9; non-NULL 99.972% | 100 / 0.1 |
| `HUMIDITY` | n | float | y | - | 0 to 100 inclusive (range:0,100) | Relative humidity (%), weather tower | 69 .. 100; non-NULL 99.970% | 100 / 0.1 |
| `WEIGHT` | n (processed frames only) | float | y | - | any value of the datatype | This is the median over all pixels of the weight map | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `BLANK` | n | integer | y | - | any value of the datatype | Value used for NULL pixels | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `DATE` | n (temp.) | string | y | - | any value of the datatype | Date the file was written | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `DATAMAX` | n | float | y | - | any value of the datatype | Maximal pixel value | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `DATAMIN` | n | float | y | - | any value of the datatype | Minimal pixel value | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `TEXPTIME` | n | float | y | - | any value of the datatype | The arithmetic sum of the integration time of all exposures included in this product (s). | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `MJD-OBS` | n | float | y | - | any value of the datatype | MJD at exposure start (d) | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `MJD-END` | n | float | y | - | any value of the datatype | MJD at exposure end (d) | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `DATE-END` | n | string | y | - | any value of the datatype | Exposure end | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `TIMESYS` | n | string | y | - | any value of the datatype | Time system used | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `LST` | n | string | y | - | any value of the datatype | LST at start (s) | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `PI-COI` | n | string | y | `UNKNOWN` | any value of the datatype | Name of the PI/Co-I | UNKNOWN (197,953); non-NULL 100%; default substituted (card absent from headers) | absent (0/2,865) |
| `OBID` | n | integer | y | - | any value of the datatype | Observation Block ID run number | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `PRODCATG` | n | string | y | - | any value of the datatype | Data product category | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `CHECKSUM` | y | string | n | - | any value of the datatype | HDU checksum | 197,949 distinct; non-NULL 100% | 100 / 0 |
| `DATASUM` | y | string | n | - | any value of the datatype | Data unit checksum | 197,947 distinct; non-NULL 100% | 100 / 0 |
| `COMMENT` | n | string | y | - | any value of the datatype | (none in model) | 0 of 197,953 rows non-NULL | 15.5 / 0 |
| `FOCRED` | n | boolean | y | - | logical T or F | Focal reducer used | 0 of 197,953 rows non-NULL | absent (0/2,865) |

Notes on group (a):

- `RA` and `DEC` are declared `string`. SPARC4 writes sexagesimal text
  (`HH:MM:SS.ss`, `+/-DD:MM:SS.ss`); the ingestion also derives the numeric
  columns `ra_deg` and `dec_deg` (section 4.7). Observed in the database:
  `ra_deg` 0.00 .. 354.27, `dec_deg` -73.18 .. 58.00.
- `DATE-OBS` is UT in ISO form `YYYY-MM-DDThh:mm:ss.ffffff` in all 197,953 rows
  and drives the night-folder rule (section 2.5). `UTDATE` equals the date part of
  `DATE-OBS` in every row where it is stored.
- `ORIGIN` and `PI-COI` are not written by SPARC4; every row carries the
  model default. `EXTEND` is not written either (section 3.5).
- `CCDSERN` and `EQUINOX` are written as integer and float cards; they are
  accepted because the string coercion converts them (section 4.4).
- `OBSERVER` holds personal names; its values are deliberately not listed in
  this document.
- `COMMENT` is declared `string`; free-text COMMENT cards were found only in
  the early nights (20260601 to 20260822); the database holds none.

### 3.3 Group (b): SPARC4 instrument model keywords

These 69 keywords are specific to SPARC4 (`models/sparc4.json`). Boolean keywords are
written as FITS logical values `T` and `F`.

| Keyword | Mand. | Type | Null. | Default | Allowed values / range (as validated) | Description (model) | Observed in dev database | Header survey: present / blank % |
|---|---|---|---|---|---|---|---|---|
| `INSTMODE` | y | string | y | - | any value of the datatype | Technique used during the observation | POLAR (126,237); PHOT (71,716); non-NULL 100% | 100 / 0 |
| `SYNCMODE` | n | string | y | - | one of: SYNC, ASYNC (exact match) | Synchronization across channels at start of acq | SYNC (174,137); ASYNC (23,816); non-NULL 100% | 100 / 0 |
| `INSTROT` | n | float | y | - | any value of the datatype (range removed 2026-12-10) | Instrument rotator angle in degrees | 0 (195,984); 270 (1,948); non-NULL 99.989% | 100 / 0 |
| `FILTER` | y | string | y | - | any value of the datatype | Filter name | CLEAR (197,953); non-NULL 100% | 100 / 0 |
| `CHANNEL` | n | integer | y | - | one of: 1, 2, 3, 4 (exact match) | Instrument channel: 1 (g), 2 (r), 3 (i), 4 (z) | 2 (63,760); 3 (51,474); 4 (51,078); 1 (31,641); non-NULL 100% | 100 / 0 |
| `CHANNEL1` | n | boolean | y | - | logical T or F | Channel 1 is on (T) or off (F) | T (197,953); non-NULL 100% | 100 / 0 |
| `CHANNEL2` | n | boolean | y | - | logical T or F | Channel 2 is on (T) or off (F) | T (197,953); non-NULL 100% | 100 / 0 |
| `CHANNEL3` | n | boolean | y | - | logical T or F | Channel 3 is on (T) or off (F) | T (197,953); non-NULL 100% | 100 / 0 |
| `CHANNEL4` | n | boolean | y | - | logical T or F | Channel 4 is on (T) or off (F) | T (197,953); non-NULL 100% | 100 / 0 |
| `CCDSERN` | n | string | y | - | any value of the datatype | CCD serial number | 9915 (63,760); 9916 (51,474); 9917 (51,078); 14364 (31,641); non-NULL 100% | 100 / 0 |
| `NCYCLES` | n | integer | y | - | >= 1 (range:1,inf) | Number of cycles | 1 .. 2000 (24 distinct); non-NULL 100% | 100 / 0 |
| `CYCLIND` | n | integer | y | - | >= 1 (range:1,inf) | Cycle index | 1 .. 300; non-NULL 100% | 100 / 0 |
| `NSEQ` | n | integer | y | - | 1 to 16 inclusive (range:1,16) | Number of sequences in one cycle | 1 (88,374); 16 (86,402); 8 (22,689); 4 (488); non-NULL 100% | 100 / 0 |
| `SEQINDEX` | n | integer | y | - | 1 to 16 inclusive (range:1,16) | Sequence index in the cycle | 1 .. 16 (16 distinct); non-NULL 100% | 100 / 0 |
| `NFRAMES` | n | integer | y | - | any value of the datatype | Number of frames in sequence | 1 .. 1500; non-NULL 100% | 100 / 0 |
| `FRAMEIND` | n | integer | y | - | any value of the datatype | Frame index in sequence | 1 .. 1001; non-NULL 100% | 100 / 0 |
| `ACQMODE` | n | string | y | - | any value of the datatype | Acquisition mode | Kinetics (197,953); non-NULL 100% | 100 / 0 |
| `PREAMP` | n | string | y | - | any value of the datatype | Pre-amplifier gain | Gain 2 (126,732); Gain 1 (71,221); non-NULL 100% | 100 / 0 |
| `READRATE` | n | float | y | - | one of: 0.1, 1, 10, 20, 30 (exact match) | Readout rate (MHz) | 1 (176,281); 10 (17,833); 0.1 (3,839); non-NULL 100% | 100 / 0 |
| `VSHIFT` | n | float | y | - | any value of the datatype | Vertical shift speed (ms) | 4.33 (197,953); non-NULL 100% | 100 / 0 |
| `TRIGGER` | n | string | y | - | one of: Internal, External (exact match) | Trigger mode | Internal (197,953); non-NULL 100% | 100 / 0 |
| `EMMODE` | n | string | y | - | one of: Electron Multiplying, Conventional (exact match) | Output amplifier mode | Conventional (180,120); Electron Multiplying (17,833); non-NULL 100% | 100 / 0 |
| `EMGAIN` | n | integer | y | - | >= 0 (range:0,inf) | Electron multiplier gain | 2 (180,120); 200 (17,833); non-NULL 100% | 100 / 0 |
| `VBIN` | n | integer | y | - | any value of the datatype | Vertical binning (pix) | 1 (180,028); 2 (17,925); non-NULL 100% | 100 / 0 |
| `HBIN` | n | integer | y | - | any value of the datatype | Horizontal binning (pix) | 1 (180,028); 2 (17,925); non-NULL 100% | 100 / 0 |
| `INITLIN` | n | integer | y | - | any value of the datatype (range removed 2026-12-10) | Initial line (pix) | 1 (197,337); 385 (368); 257 (248); non-NULL 100% | 100 / 0 |
| `INITCOL` | n | integer | y | - | any value of the datatype (range removed 2026-12-10) | Initial column (pix) | 1 (197,337); 385 (368); 257 (248); non-NULL 100% | 100 / 0 |
| `FINALLIN` | n | integer | y | - | any value of the datatype (range removed 2026-12-10) | Final line (pix) | 1024 (197,337); 640 (368); 768 (248); non-NULL 100% | 100 / 0 |
| `FINALCOL` | n | integer | y | - | any value of the datatype (range removed 2026-12-10) | Final column (pix) | 1024 (197,337); 640 (368); 768 (248); non-NULL 100% | 100 / 0 |
| `SHUTTER` | n | string | y | - | one of: Open, Closed (exact match) | Shutter mode | Open (154,986); Closed (42,967); non-NULL 100% | 100 / 0 |
| `COOLER` | n | boolean | y | - | logical T or F | CCD cooler on: T or F | T (197,951); F (2); non-NULL 100% | 100 / 0 |
| `CCDTEMP` | n | float | y | - | -180 to 25 inclusive (range:-180,25) | CCD temperature (deg C) | -66 .. 20; non-NULL 100% | 100 / 0 |
| `TGTEMP` | n | integer | y | - | -80 to 25 inclusive (range:-80,25) | CCD target temperature (deg C) | -60 (171,589); -25 (17,101); -10 (248); non-NULL 95.4% | 100 / 2.0 |
| `TEMPST` | n | string | y | - | one of: TEMPERATURE_OFF, TEMPERATURE_NOT_REACHED, TEMPERATURE_NOT_STABILIZED, TEMPERATURE_STABILIZED (exact match) | CCD temperature status | TEMPERATURE_STABILIZED (159,750); TEMPERATURE_NOT_STABILIZED (35,000); TEMPERATURE_NOT_REACHED (3,201); TEMPERATURE_OFF (2); non-NULL 100% | 100 / 0 |
| `FRAMETRF` | n | boolean | y | - | logical T or F | Frame transfer on: T or F | F (141,471); T (56,482); non-NULL 100% | 100 / 0 |
| `VCLKAMP` | n | string | y | - | any value of the datatype | Clock amplitude: Normal, +1, +2, +3, +4 | Normal (197,953); non-NULL 100% | 100 / 0 |
| `GAIN` | n | float | y | - | any value of the datatype | Specifies the detector sensitivity in number of electrons per data | 0.77 .. 16.2 (13 distinct); non-NULL 100% | 100 / 0 |
| `RDNOISE` | n | float | y | - | any value of the datatype | Specifies the detector readout noise in electrons | 3 .. 82.5 (19 distinct); non-NULL 100% | 100 / 0 |
| `EFFRON` | n | float | y | - | any value of the datatype | Specifies the median over all pixels of the effective readout noise | 0 of 197,953 rows non-NULL | absent (0/2,865) |
| `GFOC` | n | float | y | - | >= 0 (range:0,inf) | Guiding focus position (mm) | 7 (111,022); 17 (66,654); 2.5 (14,207); 18.22 (2,756); 15 (2,306); 7.805 (872); 7.598 (128); 7.5 (8); non-NULL 100% | 100 / <0.1 |
| `GMIR` | n | float | y | - | any value of the datatype (range removed 2026-12-10) | Rotation angle of the guiding mirror (deg) | 0 .. 344.4; non-NULL 99.999% | 100 / <0.1 |
| `ACSVRSN` | n | string | y | - | any value of the datatype | S4ACS software version | v1.57.1 (122,537); v1.57.2 (75,416); non-NULL 100% | 100 / 0 |
| `ICSVRSN` | n | string | y | - | any value of the datatype | S4ICS software version | v1.0.12 (119,042); v1.1.1 (71,373); non-NULL 96.2% | 100 / 0.7 |
| `GUIVRSN` | n | string | y | - | any value of the datatype | S4GUI software version | v1.2.1 (151,928); v1.3.0 (21,128); v1.3.1 (17,427); v1.2.2 (7,470); non-NULL 100% | 100 / 0 |
| `CTRLINTE` | n | string | y | - | one of: S4GUI, S4GEI (exact match) | Graphical control interface of ACS | S4GUI (197,953); non-NULL 100% | 100 / 0 |
| `ACSMODE` | n | boolean | y | - | logical T or F | ACS: real (T) or simulated (F) | T (197,953); non-NULL 100% | 100 / 0 |
| `WPROMODE` | n | boolean | y | - | logical T or F | Waveplate rotator: real (T) or simulated (F) | T (197,953); non-NULL 100% | 100 / 0.1 |
| `WPSEMODE` | n | boolean | y | - | logical T or F | Waveplate selector: real (T) or simulated (F) | T (197,953); non-NULL 100% | 100 / <0.1 |
| `ANMODE` | n | boolean | y | - | logical T or F | Analyzer: real (T) or simulated (F) | T (197,953); non-NULL 100% | 100 / <0.1 |
| `CALWMODE` | n | boolean | y | - | logical T or F | Calibration wheel: real (T) or simulated (F) | T (197,953); non-NULL 100% | 100 / <0.1 |
| `GMIRMODE` | n | boolean | y | - | logical T or F | Guiding mirror: real (T) or simulated (F) | T (197,953); non-NULL 100% | 100 / <0.1 |
| `GFOCMODE` | n | boolean | y | - | logical T or F | Guiding focuser: real (T) or simulated (F) | T (197,953); non-NULL 100% | 100 / <0.1 |
| `TCSMODE` | n | boolean | y | - | logical T or F | TCS: real (T) or simulated (F) | T (197,953); non-NULL 100% | 100 / 0 |
| `WPROSTAT` | n | string | y | - | one of: READY, ACK, BUSY, ERROR, TIMEOUT, NONE (exact match) | Waveplate rotator status | READY (126,237); NONE (71,716); non-NULL 100% | 100 / 0.1 |
| `WPSESTAT` | n | string | y | - | one of: READY, ACK, BUSY, ERROR, TIMEOUT, NONE (exact match) | Waveplate selector status | READY (197,953); non-NULL 100% | 100 / 0.1 |
| `ANSTAT` | n | string | y | - | one of: READY, ACK, BUSY, ERROR, TIMEOUT, NONE (exact match) | Analyzer status | READY (197,953); non-NULL 100% | 100 / 0.1 |
| `CALWSTAT` | n | string | y | - | one of: READY, ACK, BUSY, ERROR, TIMEOUT, NONE (exact match) | Calibration wheel status | READY (197,953); non-NULL 100% | 100 / 0.1 |
| `GMIRSTAT` | n | string | y | - | one of: READY, ACK, BUSY, ERROR, TIMEOUT, NONE (exact match) | Guiduing mirror status | READY (197,925); BUSY (28); non-NULL 100% | 100 / 0.1 |
| `GFOCSTAT` | n | string | y | - | one of: READY, ACK, BUSY, ERROR, TIMEOUT, NONE (exact match) | Guiding focuser status | READY (197,953); non-NULL 100% | 100 / 0.1 |
| `WPSEL` | n | string | y | - | one of: None, L2, L4 (exact match) | Waveplate: half-wave (L2), quarter-wave (L4) | None (71,716); L2 (70,247); L4 (55,990); non-NULL 100% | 100 / <0.1 |
| `WPSELPO` | n | float | y | - | -5 to 165 inclusive (range:-5,165) | Waveplate selector position (mm) | 80 (71,716); 160 (70,247); 0 (55,990); non-NULL 100% | 100 / <0.1 |
| `WPPOS` | n | integer | y | - | any value of the datatype (range removed 2026-12-10) | Waveplate idx position from 1 to 16, 0 if none | 0 .. 16 (17 distinct); non-NULL 99.0% | 100 / 0.1 |
| `WPANG` | n | float | y | - | any value of the datatype (range removed 2026-12-10) | Waveplate position angle (deg) | 0 .. 360; non-NULL 100% | 100 / 0.2 |
| `CALW` | n | string | y | - | one of: POLARIZER, DEPOLARIZER, CLEAR, SPARE, CLOSED (exact match) | Selected element in calibration wheel | CLEAR (183,746); POLARIZER (14,207); non-NULL 100% | 100 / <0.1 |
| `CALWANG` | n | float | y | - | any value of the datatype (range removed 2026-12-10) | Calibration wheel position angle (deg) | 0 (143,078); 359.994 (40,668); 72 (8,766); 71.994 (5,441); non-NULL 100% | 100 / 1.0 |
| `ASEL` | n | boolean | y | - | logical T or F | Savart prism analyzer selected | T (126,237); F (71,716); non-NULL 100% | 100 / <0.1 |
| `ANALANG` | n | float | y | - | any value of the datatype (range removed 2026-12-10) | Analyzer position angle (deg) | 28.788 (89,509); 0 (61,376); 28.794 (36,728); 0.006 (10,340); non-NULL 100% | 100 / <0.1 |
| `ACQERROR` | n | boolean | y | - | logical T or F | Acquisition error - see comments | F (197,953); non-NULL 100% | 100 / 0 |
| `RADESYS` | n | string | y | - | any value of the datatype | Reference system | 0 of 197,953 rows non-NULL | absent (0/2,865) |

Notes on group (b):

- The CCD temperature `CCDTEMP` is declared `float` with range -180 to 25 in the
  model. Its column in the development database was `integer` until commit
  `e09a764` retyped it to `double precision` (run on dev 2026-12-10), so a
  fractional temperature is no longer rounded; all 2,865 surveyed cards are
  integers (-65 .. 20), so the survey shows no rounding. The standard workbook
  still declares `integer` between -80 and 25 against the model's `float`,
  -180 to 25; this mismatch is open (section 6).
- `WPSEL` takes the text value `None` (no waveplate); it is the string
  "None", not an absent value, and it is in the allowed list.
- `READRATE` is `float` and its allowed list holds numbers (`0.1,1,10,20,30`);
  the header value `1` and `1.0` are equal.
- `TGTEMP` and `ICSVRSN` are sometimes blank (section 5.2).

### 3.4 Group (c): keywords present in headers but outside the model

A header keyword that is in neither model is dropped and is not stored. The
validator logs it at WARNING, except for the keywords listed in
`instruments.sparc4.ignored_keywords` of the configuration, which are dropped
silently (log level DEBUG, no entry in the issue log or in the daily report).

#### 3.4.1 Ignored engineering keywords

`WPPOSSEQ`, `SDKVRSN`, `HWSYNC` and `TFOCSTAT` were added to the SPARC4
headers by the instrument software without consulting the DXU CCB. By decision
of the DB team they are ignored silently until the CCB decides whether to adopt
them in the standard. They are not stored in the database.

| Keyword | Type in header | Meaning (card comment) | Present in survey | Nights seen | Values seen (count) |
|---|---|---|---|---|---|
| `WPPOSSEQ` | string | Selected waveplate positions | 1,021 / 2,865 (35.6%); 4 blank | 20260818 to 20261209 | None (606); 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16 (193); 1 (138); 1,2,3,4,9,10,11,12 (47); 1,2,3,4 (19); ... |
| `SDKVRSN` | string | Camera SDK version | 1,021 / 2,865 (35.6%) | 20260818 to 20261209 | 2.104.30000.0 (1,004); 2.104.30181.0 (17) |
| `HWSYNC` | logical | Acquisition synchronization by hardware | 1,021 / 2,865 (35.6%) | 20260818 to 20261209 | F (995); T (26) |
| `TFOCSTAT` | string | Telescope focus status | 2,865 / 2,865 (100.0%); 5 blank | 20260601 to 20261209 | READY (2,758); NONE (66); BUSY (36) |

`TFOCSTAT` is present in every surveyed frame from the first night on disk;
the other three appear from 20260818. The two
ingestion nights of 2026-12-08 and 2026-12-09 recorded all four keys on every
frame (9,164 and 1,216 frames) in the issue logs written before the keywords were
placed on the ignore list.

#### 3.4.2 Other unclassified keywords

No other keyword outside the model was found in the 2,865 surveyed headers. The issue logs of the ingested nights list no other keyword as "not defined". The header cards `HISTORY` (and `COMMENT` outside the model) were not found.

Any keyword that is not in the model and not on the ignore list would be
logged at WARNING on every frame that carries it, reach the issue log and the
daily report, and be dropped.

### 3.5 Group (d): model keywords never seen in a real SPARC4 header

None of the 21 keywords below was found in any of the 2,865 surveyed headers.
They are in the model because the primary model is shared with other
instruments and with processed data. Their effect when the card is absent is
given by the rules of section 4.2.

| Keyword | Model | Mand. | Default | Effect when absent | Database (dev) |
|---|---|---|---|---|---|
| `BUNIT` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `EXTEND` | primary | n | `T` | default `T` substituted (WARNING) | 197,953 of 197,953 non-NULL (T 197,953) |
| `PROPOSAL` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `ORIGIN` | primary | n | `LNA` | default `LNA` substituted (WARNING) | 197,953 of 197,953 non-NULL (LNA 197,953) |
| `WEIGHT` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `BLANK` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `DATE` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `DATAMAX` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `DATAMIN` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `TEXPTIME` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `MJD-OBS` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `MJD-END` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `DATE-END` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `TIMESYS` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `LST` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `PI-COI` | primary | n | `UNKNOWN` | default `UNKNOWN` substituted (WARNING) | 197,953 of 197,953 non-NULL (UNKNOWN 197,953) |
| `OBID` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `PRODCATG` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `FOCRED` | primary | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `EFFRON` | SPARC4 | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |
| `RADESYS` | SPARC4 | n | - | stored as NULL, no message | 0 of 197,953 non-NULL |

### 3.6 Differences between the models and the DXU standard sheet

The DXU standard is the spreadsheet `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx`
(sheets `primary` and `sparc4`). The models in lnapgdb were derived from it and
differ in the following points. The DXU CCB decides which side is corrected
(section 6).

| Keyword | DXU standard sheet | lnapgdb model |
|---|---|---|
| `SIMPLE`, `BSCALE`, `BZERO`, `BITPIX`, `EXTEND`, `DATE` | mandatory `y` | `n` (temporary, pending observatory header standardization) |
| `WEIGHT` | mandatory `p` (processed) | `n` |
| `OBSTYPE` | `OBJECT,ZERO,FLAT,DARK,FOCUS` | adds `COMP` |
| `UTDATE` | `Float`, "UTC at start (s)" | `string`, date `YYYY-MM-DD` |
| `EXTTEMP` | between -20 and 40 | range -60 to 60 |
| `PROPID`, `PI-COI` | `Default` column holds examples (`OP2025B-001`, `SCIENTIST`) | default `UNKNOWN` for both |
| `CCDTEMP` (SPARC4 sheet) | `integer`, between -80 and 25 | `float`, range -180 to 25 |
| Ten keywords of section 3.1 (SPARC4 sheet) | ranges listed | ranges removed on 2026-12-10 |

For all other rows of the two sheets (mandatory flag, datatype, enumerations
and ranges) the models are identical to the standard. The `Default` column of
the sheet holds example values for most keywords; the model keeps a default
only for `SIMPLE`, `EXTEND`, `PROPID`, `ORIGIN` and `PI-COI`.

## 4. Validation rules applied at ingestion

The rules below are implemented in `lnapgdb/data_collector.py` and
`lnapgdb/coords.py` (baseline of section 1.4). A "file" is one FITS file; a
"card" is one header keyword. Validation is per file: one refused file never
blocks the others.

### 4.1 Order of the checks

1. The file is opened and the primary header read. A file that cannot be
   opened is refused (ERROR, "Error opening file").
2. `INSTRUME` is read. A missing or blank `INSTRUME` refuses the file (CRITICAL).
   Its lower-cased value selects the model: `SPARC4` selects
   `models/sparc4.json`; an instrument without a model refuses the file.
   When a run is restricted to one instrument (the SPARC4 ingestion unit is),
   a file whose `INSTRUME` names another instrument is refused (ERROR).
3. Night-folder rule (section 2.5), because `enforce_night_folder` is `true`
   for SPARC4. A misnamed folder refuses the file (CRITICAL).
4. Mandatory presence: every keyword with mandatory `y` in either model MUST
   have a card in the header, with any value, blank included. Each missing one
   is logged (CRITICAL) and the file is refused, whatever its default or
   nullable setting.
5. Each card is validated against the primary model, or else the SPARC4 model,
   by the rules of sections 4.2 to 4.6. A card in neither model is dropped
   (WARNING, or DEBUG for the ignored keywords of section 3.4.1).
6. Defaults are applied to model keywords that have no card at all.
7. Required check: a keyword that is not nullable and still has no value
   refuses the file (CRITICAL).
8. `ra_deg`, `dec_deg` and `raw_path` are added (section 4.7).
9. The record is inserted. The database can still refuse a validated file (for
   example a duplicate `raw_path`); that is recorded as `insert_failed`.

### 4.2 Outcome table

| Situation | Result stored | Log level | File |
|---|---|---|---|
| Value valid for the type, in range or in the allowed list | the coerced value | DEBUG | ingested |
| Card blank or undefined (section 4.3), key has a default | the default | WARNING | ingested |
| Card blank or undefined, no default, key nullable | NULL | WARNING | ingested |
| Card blank or undefined, no default, key not nullable | none | CRITICAL | refused |
| Value cannot be converted to the type, outside the range, or not in the allowed list, key has a default | the default | ERROR then WARNING | ingested |
| Same violation, no default, key nullable | NULL | ERROR then WARNING | ingested |
| Same violation, no default, key not nullable | none | ERROR then CRITICAL | refused |
| Card absent, key mandatory `y` | none | CRITICAL | refused |
| Card absent, key not mandatory, key has a default | the default | WARNING | ingested |
| Card absent, key not mandatory, no default, key nullable | NULL (column left empty) | no message | ingested |
| Card absent, key not mandatory, no default, key not nullable | none | CRITICAL | refused |
| Keyword in neither model | not stored | WARNING | ingested |
| Keyword on the ignore list (`WPPOSSEQ`, `SDKVRSN`, `HWSYNC`, `TFOCSTAT`) | not stored | DEBUG (silent) | ingested |
| Misnamed night folder | none | CRITICAL | refused |
| `INSTRUME` missing, blank or unknown | none | CRITICAL | refused |

Keywords that are mandatory and not nullable and have no default (refused if
blank or invalid): `NAXIS`, `NAXIS1`, `NAXIS2`, `INSTRUME`, `FILENAME`, `DATE-OBS`, `CHECKSUM`, `DATASUM`.
`PROPID` is mandatory and not nullable but has the default `UNKNOWN`, so a
blank `PROPID` is ingested with `UNKNOWN` and a WARNING. `SIMPLE` is not
nullable and has the default `T`.

The 14 keywords with mandatory `y` are: `NAXIS`, `NAXIS1`, `NAXIS2`, `PROPID`, `INSTRUME`, `OBSTYPE`, `FILENAME`, `DATE-OBS`, `RA`, `DEC`, `CHECKSUM`, `DATASUM`, `INSTMODE`, `FILTER`.

### 4.3 Absent values

A value is absent, and follows the blank rows of section 4.2, when the card
holds an undefined value (a card with no value field), an empty string, or a
string of blanks. Text such as `None`, `NULL`, `N/A` or `UNKNOWN` is a real
string value, not an absent one: it is accepted by a `string` keyword, stored
as written, and rejected by a numeric or logical keyword (a violation).
`WPSEL` legitimately takes the text `None`.

A model default that is itself blank counts as no default. A default that
cannot be converted to the keyword datatype is reported (WARNING) and ignored.

### 4.4 Datatype coercion

The value of a card is converted to the model datatype before the range or list
check.

| Model type | Conversion | Accepted | Becomes a violation |
|---|---|---|---|
| `string` | text of the value | any card; a number is written as text (integer `9915` becomes `9915`, float `2000.0` becomes `2000.0`, logical `T` becomes `True`) | never |
| `integer` | integer conversion | integer cards; numeric text without a decimal point (`12`); a float card is truncated toward zero without any message (`2.9` becomes `2`); a logical card becomes 1 or 0 | text such as `1.5`, `N/A` or `abc` |
| `float` | float conversion | integer and float cards; numeric text (including `nan` and `inf`) | non-numeric text |
| `boolean` | logical parse | FITS logical `T` or `F`; text `t`, `true`, `1`, `yes`, `f`, `false`, `0`, `no`, in any case | an integer card `0` or `1`, any other text |

The consequences for the instrument software: logical keywords MUST be written
as FITS logicals (`T`, `F`), not as integers; integer keywords SHOULD be written
as integers, because a fractional float is silently truncated; numeric keywords
MUST NOT carry placeholder text.

### 4.5 How ranges and enumerations are written in the model

The model column `allowed_values` (CSV column `Allowed_Values`) holds one of:

| Notation | Meaning | Example in the model |
|---|---|---|
| empty | no constraint beyond the datatype | `INSTMODE` |
| `range:min,max` | the value MUST satisfy min <= value <= max; both bounds are converted to the keyword datatype; a bound containing `inf` (any case) is infinite | `range:-180,180` (`OBSLONG`), `range:0,inf` (`OBSALT`) |
| comma list `A,B,C` | the value MUST equal one of the items; items are trimmed and converted to the keyword datatype; an item that cannot be converted is dropped with a WARNING; if none is left the keyword is unconstrained; a text match is exact and case-sensitive | `SYNC,ASYNC` (`SYNCMODE`), `0.1,1,10,20,30` (`READRATE`) |
| `true,false` on a boolean keyword | ignored: a boolean keyword always accepts exactly T and F | `CHANNEL1` |

A malformed `range:` (not two bounds, or a bound that does not convert) is
reported with a WARNING on every file and treated as no constraint. The text
`range:` at the start of the cell (any case) selects the range notation; an
enumeration item MUST NOT contain a comma.

### 4.6 Observatory coordinates in sexagesimal form

For `OBSLAT` and `OBSLONG` only, a card that is text or a number outside the
range is retried as a sexagesimal angle (`DD:MM:SS.ss` or `DD MM SS.ss`, the
sign applying to the whole value). If the result is inside the model range the
decimal degrees are stored with a WARNING; otherwise the violation rules of
section 4.2 apply. SPARC4 writes decimal degrees (`OBSLONG = -45.5825`,
`OBSLAT = -22.534`) in every surveyed frame, so this path is not used.

### 4.7 Derived columns

For every file the ingestion adds `raw_path` (absolute path) and the numeric
columns `ra_deg` and `dec_deg`, derived from the raw `RA` and `DEC` cards:

- a sexagesimal `RA` (`HH:MM:SS.ss`, colon or space separated) is hours and is
  multiplied by 15; a bare number is taken as degrees; the result is reduced
  modulo 360;
- `DEC` is sexagesimal or a bare number, in degrees; a value outside -90 to +90
  gives NULL;
- an empty value, one of the texts `n/a`, `unknown`, `---`, or any other text
  that cannot be parsed gives NULL; except for an empty string, the failure is
  also reported with a WARNING;
- the placeholder `00:00:00.00` is a valid coordinate and gives
  `ra_deg = 0`, `dec_deg = 0`.

A blank `RA` or `DEC` never refuses a file (both are nullable).

### 4.8 Where the outcomes are reported

| Output | Content |
|---|---|
| Issue log `~/logs/ingest_issues/sparc4_<night>.jsonl` | per night and batch: counts (collected, valid, rejected, inserted, insert_failed), aggregated WARNING and ERROR messages by keyword with counts and sample files, one complete record per refused file (`rejected`, with its messages) and per database refusal (`insert_failed`, with the reason) |
| Failed-files log | the paths of refused files |
| Daily ingestion report (`lnapgdb/ingest_report.py`) | disk against database against issue log, per night |

## 5. Conformance checklist and known deviations

### 5.1 Requirements on the instrument team

| ID | Requirement | If it is broken |
|---|---|---|
| R01 | A SPARC4 raw file MUST be a valid FITS file with one primary HDU holding a two-dimensional image, and MUST be complete when it appears in the night folder | file refused |
| R02 | `INSTRUME` MUST be present, non-blank and `SPARC4` | file refused |
| R03 | The 14 mandatory cards of section 4.2 MUST be present in every header, with a value of the right type | file refused |
| R04 | `NAXIS`, `NAXIS1`, `NAXIS2`, `INSTRUME`, `FILENAME`, `DATE-OBS`, `CHECKSUM`, `DATASUM` MUST be non-blank and valid | file refused |
| R05 | `DATE-OBS` MUST be UT in the form `YYYY-MM-DDThh:mm:ss[.ffffff]` and its date MUST be the night-folder date N or N+1 | file refused |
| R06 | A file MUST be stored as `<root>/win_sparc4acs<N>/<YYYYMMDD>/<YYYYMMDD>_s4c<N>_<seq>[_<type>].fits`, with a valid, not future, night folder, `<N>` equal to the channel, a six-digit `<seq>` and the file extension `.fits` | file refused (folder rule) or not found by the watcher |
| R07 | A file MUST NOT be moved, renamed or rewritten after it was written | duplicate path refused by the database, or stale data |
| R08 | Logical keywords MUST be FITS logicals `T` or `F` | NULL + WARNING (or refused for a non-nullable keyword) |
| R09 | Numeric keywords MUST be numbers; they MUST NOT carry text such as `N/A` | NULL + WARNING |
| R10 | Keywords with an allowed list MUST use a listed value, with exactly the listed spelling and case | NULL + WARNING |
| R11 | `OBSTYPE` MUST be one of `OBJECT`, `ZERO`, `FLAT`, `DARK`, `FOCUS`, `COMP` | NULL + WARNING |
| R12 | A new keyword, or a changed name, type, unit, range or list, MUST be approved by the DXU CCB before it is written to a header (section 6) | the keyword is dropped with a WARNING |
| R13 | `INSTMODE` MUST be `PHOT` or `POLAR` and `FILTER` MUST name the filter in use | not enforced by the model; a wrong value is stored unflagged |
| S01 | `PROPID` SHOULD be the code assigned by the Science Committee | default `UNKNOWN` and a WARNING per frame |
| S02 | `OBSERVER` and `OBJECT` SHOULD be filled for science frames | NULL + WARNING |
| S03 | `RA` and `DEC` SHOULD carry the pointing of the telescope for OBJECT and FOCUS frames; for other frames they SHOULD be left blank rather than set to `00:00:00.00` (recommendation of this document, to be confirmed by the DXU CCB) | NULL + WARNING if blank; coordinate (0, 0) if the placeholder is used |
| S04 | `EXTEND` and `DATE` SHOULD be written (`DATE` as the file-writing time in ISO form, like `DATEFILE`) | a default `T` for `EXTEND` and a WARNING per frame; `DATE` stored as NULL |
| S05 | Keywords that are known and cheap to fill (`TELFOCUS`, `TGTEMP`, `ICSVRSN`, the status and mode keywords, the weather keywords) SHOULD NOT be blank | NULL + WARNING |
| S06 | `FILENAME` SHOULD equal the file name | stored as written; the database identity is the path |
| S07 | `CHECKSUM` and `DATASUM` SHOULD be valid for the written file | warning of the FITS library only |
| S08 | A card SHOULD keep one datatype across nights (for example `CCDSERN` is an integer card today and a text keyword in the model) | accepted by coercion; a change of type can break it |
| M01 | Optional keywords MAY be left absent; they are stored as NULL without a message (unless the model has a default) | none |

Checklist to run before a night folder is released to the ingestion:

- [ ] The folder is named `YYYYMMDD`, is a valid date and is not in the future.
- [ ] The `DATE-OBS` date of every file is the folder date or the day after.
- [ ] Every file is named `<YYYYMMDD>_s4c<N>_<seq>[_<type>].fits` and sits under the mount of channel `<N>`.
- [ ] Every header has the 14 mandatory cards, and `INSTRUME = SPARC4`.
- [ ] `NAXIS`, `NAXIS1`, `NAXIS2`, `DATE-OBS`, `FILENAME`, `CHECKSUM`, `DATASUM`, `INSTRUME` are non-blank.
- [ ] Logical keywords are `T` or `F`; no numeric keyword holds text.
- [ ] Enumerated keywords hold only listed values.
- [ ] `PROPID`, `OBSERVER`, `OBJECT`, `RA` and `DEC` are filled for science frames.
- [ ] No keyword outside sections 3.2 and 3.3 is added without a CCB decision.
- [ ] No test or temporary file is left in a night folder (test folders are named `*testes`, `*_tests`, `_temp` and are not ingested).

### 5.2 Deviations in current data

Counts in the "database" column are complete counts over the 197,953 frames of
the development schema (nights 20260917 to 20261209); counts in the "survey"
column come from the 2,865 sampled headers of all nights on disk (section 3.1.1).

| ID | Deviation | Database | Survey | Effect | Rule |
|---|---|---|---|---|---|
| D01 | `RA` and `DEC` blank | 216 frames (FOCUS 88, OBJECT 107, ZERO 21) | 53 (1.8%) | NULL + WARNING; `ra_deg`, `dec_deg` NULL | S03 |
| D02 | `RA` and `DEC` set to the placeholder `00:00:00.00` | 42,643 frames (FLAT 29,884, ZERO 12,719, DARK 40) | 316 (11.0%) | stored; `ra_deg = dec_deg = 0` | S03 |
| D03 | `PROPID` blank | 2,722 frames stored as `UNKNOWN` | 537 (18.7%) | default `UNKNOWN` + WARNING | S01 |
| D04 | `OBSERVER` blank | 4,678 | 454 (15.8%) | NULL + WARNING | S02 |
| D05 | `OBJECT` blank | 11,372 (FOCUS 3,472, OBJECT 7,856, DARK 44) | 299 (10.4%) | NULL + WARNING | S02 |
| D06 | `EXTEND` not written | all 197,953 frames get the default `T` | absent in all 2,865 | default + WARNING per frame | S04 |
| D07 | `DATE` not written | NULL in all frames | absent in all 2,865 | NULL, no message | S04 |
| D08 | `ORIGIN` and `PI-COI` not written | all frames get `LNA` and `UNKNOWN` | absent in all 2,865 | default + WARNING per frame | M01 |
| D09 | Four engineering keywords outside the model (`WPPOSSEQ`, `SDKVRSN`, `HWSYNC`, `TFOCSTAT`) | not stored | `TFOCSTAT` 2,865; `SDKVRSN`, `HWSYNC`, `WPPOSSEQ` 1,021 each | dropped, silent | R12 |
| D10 | `COMMENT` cards (free text) | none stored | 443 files, nights up to 20260822 | stored if present; none in the database window | M01 |
| D11 | Header type differs from model type: `CCDSERN` integer card (model string), `EQUINOX` float card (model string) | stored as text (`9915`, `2000.0`) | all 2,865 | accepted by coercion | S08 |
| D12 | `CCDTEMP`: standard workbook `integer`, -80 to 25; model `float`, -180 to 25; database column `double precision` since `e09a764` (it was `integer`) | all values integer | all integer | stored as written; a fractional value is no longer rounded; workbook and model still disagree | open item |
| D13 | `UTDATE` NULL in rows inserted on 2026-09-23 at 10:01, before commit `bb8ed55` (11:18) changed the column from a number to a text date | 38,514 frames of nights 20260917 to 20260922 | `UTDATE` present in all 2,865 headers | database history, not a header fault: the headers carry it | none (database backfill) |
| D14 | File in a night folder that does not match its `DATE-OBS` | 0 frames in the database | 1 file: `20260703/20260707_s4c2_001937_dark.fits` (`DATE-OBS` 2026-07-07) | would be refused by the folder rule | R05, R06 |
| D15 | Folder date and file-name date differ by one day | 605 frames of folder 20261107 are named 20261108 (`DATE-OBS` 2026-11-08, accepted as N+1) | not in the sample | accepted | R06 |
| D16 | Misdated folders `20271207` (acs3, acs4) reported on 2026-12-08 | the 556 frames were first ingested under that folder name; the folders were renamed and all 1,067 frames of night 20261207 are now stored under the correct folder, none under `2027...` | not on disk now | the folder rule would have refused them (date in the future) | R06 |
| D17 | Test and temporary folders under the mounts | not ingested | 33,875 files in 32 folders (disk listing) | skipped by the watcher | R06 |

Other keywords that are sometimes blank (all nullable; each gives NULL and one
WARNING per frame):

| Keyword | Frames with NULL in database | Blank in survey |
|---|---|---|
| `TELFOCUS` | 7,789 | 25 (0.9%) |
| `TGTEMP` | 9,015 | 56 (2.0%) |
| `ICSVRSN` | 7,538 | 20 (0.7%) |
| `WPPOS` | 1,926 | 3 (0.1%) |
| `INSTROT` | 21 | 0 (0.0%) |
| `GMIR` | 1 | 1 (0.0%) |
| `EXTTEMP` | 148 | 4 (0.1%) |
| `PRESSURE` | 56 | 4 (0.1%) |
| `HUMIDITY` | 60 | 4 (0.1%) |
| `AIRMASS` | 21 | 0 (0.0%) |
| `TCSHA` | 21 | 0 (0.0%) |
| `TCSDATE` | 21 | 0 (0.0%) |
| `GFOC` | 0 | 1 (0.0%) |
| `WPANG` | 0 | 5 (0.2%) |
| `CALWANG` | 0 | 29 (1.0%) |
| `ANALANG` | 0 | 1 (0.0%) |
| `OBSTYPE` | 0 | 20 (0.7%) |
| `WPROSTAT` | 0 | 3 (0.1%) |
| `WPSESTAT` | 0 | 3 (0.1%) |
| `ANSTAT` | 0 | 3 (0.1%) |
| `CALWSTAT` | 0 | 3 (0.1%) |
| `GMIRSTAT` | 0 | 3 (0.1%) |
| `GFOCSTAT` | 0 | 3 (0.1%) |
| `WPROMODE` | 0 | 3 (0.1%) |
| `WPSEMODE` | 0 | 1 (0.0%) |
| `ANMODE` | 0 | 1 (0.0%) |
| `CALWMODE` | 0 | 1 (0.0%) |
| `GMIRMODE` | 0 | 1 (0.0%) |
| `GFOCMODE` | 0 | 1 (0.0%) |
| `WPSEL` | 0 | 1 (0.0%) |
| `WPSELPO` | 0 | 1 (0.0%) |
| `CALW` | 0 | 1 (0.0%) |
| `ASEL` | 0 | 1 (0.0%) |

Keywords with no NULL in the database and no blank card in the survey are omitted from this table.

## 6. Change control

### 6.1 Principle

The SPARC4 header is an interface between the instrument and the LNA data
system. A new, renamed, retyped or re-ranged keyword MUST go through the DXU
CCB before the instrument software writes it to a header. Until it is approved
and modelled, the database does not store it: it is dropped (WARNING) or, if
the DB team has put it on the ignore list, dropped silently. Writing a keyword
first and asking afterwards, as happened with the four engineering keywords of
section 3.4.1, loses its values.

### 6.2 Route

| Step | Who | What |
|---|---|---|
| 1 | Instrument team | Sends the DXU CCB a proposal: keyword name (at most 8 characters of A-Z, 0-9, `-`, `_`), datatype, unit, allowed values or range, mandatory and nullable settings, default, description, an example value and the instruments concerned |
| 2 | DXU CCB | Decides (approve, change, reject) and records the decision in a new version of `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` |
| 3 | LNA DB team | Updates `models/sparc4.csv` (or `primary_table.csv`), regenerates the JSON with `resources/build_json_tables.py`, adds the database column (`lnapgdb/model.py`, `sync_schema`) and commits the change |
| 4 | LNA DB team | Issues a new version of this ICD (`vNN+1`) with the keyword in section 3 |
| 5 | Instrument team | Enables the keyword in the headers, only after step 4 |

A keyword the DB team has put on the ignore list
(`instruments.sparc4.ignored_keywords` in `config/config.json`) is a temporary
measure that keeps the reports clean; it is not an approval.

### 6.3 Open items for the DXU CCB

| ID | Item |
|---|---|
| C01 | Adopt or reject `WPPOSSEQ`, `SDKVRSN`, `HWSYNC`, `TFOCSTAT` (sections 3.4.1 and D09) |
| C02 | Confirm ranges for `INSTROT`, `GMIR`, `WPANG`, `CALWANG`, `ANALANG`, `INITLIN`, `INITCOL`, `FINALLIN`, `FINALCOL`, `WPPOS` (removed on 2026-12-10) |
| C03 | `CCDTEMP`: datatype (standard `integer`, model `float`, database `double precision` since `e09a764`) and range |
| C04 | End of the temporary `n` for `SIMPLE`, `BSCALE`, `BZERO`, `BITPIX`, `EXTEND`, `DATE`, and their writing by SPARC4 (`EXTEND` and `DATE` are not written today) |
| C05 | Treatment of `RA` and `DEC` for frames without pointing (D01, D02) |
| C06 | Differences of section 3.6: `UTDATE` type, `EXTTEMP` range, `COMP` in `OBSTYPE`, defaults of `PROPID` and `PI-COI` |
| C07 | `ORIGIN`, `PI-COI`, `PROPOSAL`, `BUNIT`, `TIMESYS` and the other keywords of section 3.5: whether SPARC4 writes them |

## 7. References

| Document | File name | Purpose |
|---|---|---|
| Document Naming Dictionary & Standard | `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` | Naming formula, System and DocType codes, version control rules |
| Guidelines for Producing, Versioning and Storing Documents in the LNA DMS | `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` | Layout of the document-control block, versioning and upload of this document |
| LNA DXU Header Standards | `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` | The DXU header-keyword standard (sheets `primary` and `sparc4`); a CSV export of the primary sheet is `LNA-DXU-Header-standards-primary.csv` |
| Cam1 Header-Keyword ICD | `20261210_BC060_ICD_Cam1-Header-Keywords_v01.md` | Companion ICD for the Cam1 instrument of the 60 cm telescope |
| Cam1 Data-Model Compatibility Plan | `20261210_BC060_PLA_Cam1-Data-Model-Compatibility_v01.md` | Plan for the Cam1 data model against the shared model |
| Header Ingestion Pipeline | `20261210_ROBOPD_INF_Header-Ingestion-Pipeline_v01.md` | Description of the pipeline that reads, validates and stores the headers |
| Primary header model | `models/primary_table.json` (and `.csv`), lnapgdb `e09a764` | Source of group (a) of section 3 |
| SPARC4 header model | `models/sparc4.json` (and `.csv`), lnapgdb `e09a764` | Source of group (b) of section 3 |
| Ingestion configuration | `config/config.json`, lnapgdb `e09a764` | `instruments.sparc4`: raw root, `enforce_night_folder`, `ignored_keywords` |
| Header validator | `lnapgdb/data_collector.py` and `lnapgdb/coords.py`, lnapgdb `e09a764` | Source of the rules of section 4 |
| File watcher | `lnapgdb/file_watcher.py`, lnapgdb `e09a764` | Night-folder discovery and accepted extensions of section 2.4 |
| SPARC4 development ingestion report | `docs/REPORT-sparc4-dev-ingest-20261208.md`, lnapgdb `e09a764` | Backfill results and the findings on engineering keywords and misdated folders |

## Appendix A. Glossary

| Term | Definition |
|---|---|
| ACS | Acquisition control software of one SPARC4 channel; there is one per channel, hence the mounts `win_sparc4acsN` |
| Card | One 80-character keyword record of a FITS header |
| CCB | Change control board; the DXU CCB approves changes to the LNA data-exchange header standard |
| Channel | One of the four simultaneous optical paths and cameras of SPARC4 (1 to 4) |
| Default | Value the validator substitutes when a keyword is absent, blank or invalid and the model declares one |
| DXU | The LNA data-exchange header standard, kept in the spreadsheet `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` |
| DMS | Document Management System, here the LNA deployment of Teedy with the AI processor |
| FITS | Flexible Image Transport System, the file format of the raw frames |
| HDU | Header and data unit of a FITS file; SPARC4 raw files have only the primary HDU |
| Ignored keyword | A header keyword outside the model that is on the configured ignore list and is dropped silently |
| Ingestion | The process that reads FITS headers, validates them and inserts them into the LNA database |
| lnapgdb | The LNA software that performs the ingestion and holds the models |
| Mandatory keyword | A model keyword whose card must be present in the header; otherwise the file is refused |
| Model | The JSON description of the keywords of the primary table or of an instrument (`models/*.json`) |
| Night folder | A folder named `YYYYMMDD` that holds the frames of one local observing night |
| Nullable | A keyword whose blank or invalid value may be stored as NULL |
| OPD | Pico dos Dias Observatory |
| PE160 | The 1.6 m Perkin-Elmer telescope of the OPD |
| Refused file | A file that fails a mandatory check and is not inserted into the database |
| `raw_path` | Absolute path of the raw file on the ingestion host; the identity of a frame in the database |
| SPARC4 | Simultaneous Polarimeter and Rapid Camera for Surveys |
| TCS | Telescope control system |
| UT | Universal Time |
| Validator | The code of `lnapgdb/data_collector.py` that checks each header against the models |
| vNN | The two-digit version block of a file name, `v01` to `v99` |

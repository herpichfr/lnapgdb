# Report — STELES (SOAR): layout, header conversion and ingestion into `dev`, 2026-12-26

Follows `docs/REPORT-steles-survey-20261225.md`. Telescope SOAR, instrument
`steles`, treated as legacy (model keywords only, unknown keys ignored).

## Archive layout

`/mnt/sto01/SOAR/raw` holds raw frames only; everything else goes to
`/mnt/sto01/SOAR/reduced`. The owner moved the night folders up from
`SOAR/steles/` and created `raw/` and `reduced/`; then:

- `<night>/raw/*.fits` → `raw/<night>/` (29 frames);
- `<night>/{intermediary_files,plots,products,products_normalized,reports}` →
  `reduced/<night>/` (98 files), subfolder names kept.

Same filesystem, so every move is a rename; the md5 of all 127 files was
compared before and after: identical. The night folders first kept their
`YYYY-MM-DD` names; the owner then had them renamed to `YYYYMMDD` (in `raw/`
and `reduced/`), the pattern the file watcher looks for; md5 again identical.
The 5 flats of other nights in `raw/20260928` (survey) stay where they are;
raw_path is the identity in the database.

## Decisions (owner, 2026-12-26)

- INSTRUME `STELES` (new card); TELESCOP `SOAR`.
- DATE-OBS from UTSHUT, which is Chile local time (America/Santiago) → UTC.
- PROPID copied from the original PROPOSAL (the SOAR proposal ID); blank stays
  blank, so ingestion stores the model default `UNKNOWN` (3 frames).
- PROPOSAL `SPV Engineering` (original kept in `HIERARCH ORIG PROPOSAL`) and
  ORIGIN `LNA` (new card) in every frame — decided after the first
  conversion, applied by the converter's upgrade pass (below).
- OBSTYPE upper case, `BIAS` → `ZERO` (the model's values; the check is
  case-sensitive).
- NAXIS1/NAXIS2 read by lnapgdb from the main data extension (first
  ImageHDU): 1139 × 4096.
- CHECKSUM/DATASUM added to every HDU.
- RA/DEC left as written (sexagesimal); lnapgdb fills ra_deg/dec_deg.
- TELFOCUS: negative values are legitimate (SOAR writes −1281 … −941), so
  the primary model makes it `float` without a range.
- Missing values are left blank (old-template zero placeholders).
- Header MJD replaced by the MJD of DATE-OBS.
- PI-COI `Felipe Navarete`.
- SOAR site: OBSLAT `-30:14:16.41`, OBSLONG `-70:44:01.11` (30° 14' 16.41" S,
  70° 44' 01.11" W); no altitude given.
- Every non-primary HDU0 keyword becomes a `steles` column; HIERARCH cards do
  not.
- Headers converted IN PLACE (authorised exception, as for T80S), with the
  rule: an existing card is never simply altered — its original is first
  copied to `HIERARCH ORIG <KEY>`, then the value changes.

## lnapgdb changes

- `models/steles.csv/.json`: 68 columns — shared INSTMODE, DETECTOR, CCDTEMP
  plus 65 STELES keys (every non-primary HDU0 key, names as written by
  STELES). `steles` added to the INSTRUME list of those shared rows in the
  other models.
- `models/primary_table.csv/.json`: TELFOCUS `float`, no range.
- `lnapgdb/model.py`: `Steles` ORM class; `_sync_telfocus` (TELFOCUS →
  double precision) called by `sync_schema`.
- `lnapgdb/fits_io.py`: `image_header()` handles an empty primary followed by
  plain ImageHDUs: a copy of HDU0 with NAXIS/NAXISn of the first ImageHDU with
  data. CompImageHDU and single-HDU paths unchanged.
- `config/config.json`: `steles` instrument (`legacy: true`, `$STELES_PATH`,
  `$STELES_FAILED_PATH`), added to `reporting.instruments`.
  `credentials/env.sh`: STELES_PATH=/mnt/sto01/SOAR/raw/,
  STELES_FAILED_PATH=/ssdsto1/data/steles/.
- `resources/adapt_data_steles.py`: the converter (dry run unless `--apply`).
  Card-level editing of HDU0; extension headers get only CHECKSUM/DATASUM;
  data units copied as is. Before replacing a file it verifies: data units
  byte-identical, extension cards identical apart from the checksums, every
  lost HDU0 card has its `HIERARCH ORIG` copy with the original value, all
  checksums valid. Temporary file in the same folder, mode/owner/mtime kept,
  `os.replace`. Idempotent (HISTORY marker). It also adds FILENAME (mandatory
  in the primary model, not written by STELES).
- Upgrade pass: a frame converted before the PROPOSAL/ORIGIN decision comes
  out UPGRADED: in HDU0 PROPOSAL is changed (with its `HIERARCH ORIG` copy),
  ORIGIN and a HISTORY card are added and the HDU0 CHECKSUM/DATASUM (written
  by the converter) are resealed; extensions stay byte for byte.
- Tests: `tests/test_adapt_steles.py` (34), `tests/test_fits_io_multiext.py`
  (4), two `_sync_telfocus` tests in `tests/test_sync_schema.py`. Suite without
  `test_shared_root.py`: 220 passed.

## Rename and upgrade (later the same day)

- Night folders renamed to `YYYYMMDD` (see Archive layout).
- Upgrade pass in the transient unit `steles-header-upgrade` (log
  `~/logs/steles_header_upgrade.log`): 29 of 29 UPGRADED, 0 FAIL. Checked
  against a full copy taken before the run: mtime kept; extension headers and
  data identical; checksums valid; the only HDU0 cards replaced are PROPOSAL
  (with its ORIG copy), CHECKSUM and DATASUM; PROPID unchanged.
- dev patched in place, one transaction, instead of re-ingesting: for the 29
  rows raw_path (new folder names), PROPOSAL `SPV Engineering`, CHECKSUM and
  DATASUM taken from the upgraded headers. ORIGIN was already `LNA` (model
  default). raw_path set = the 29 files on disk.

## Header conversion

What the converter writes to HDU0:
- Changed, with `HIERARCH ORIG` copy: TELESCOP and MJD (29 frames), OBSTYPE
  (2: `object`, `BIAS`), ST_CHNNL (2: `red`).
- Old template (2 frames, `q20w_R_0021/0024`): JD and DATEOBS placeholders,
  and the zeros of AIRMASS, HUMIDITY, OUTTEMP, INTTEMP, ATPRESS, TELFOCUS,
  SIDEREAL, WDATE, WINDSP, WINDIR, PARALL become blank.
- Added: INSTRUME, DATE-OBS, MJD-OBS, TIMESYS, PROPID, PI-COI, OBSLAT,
  OBSLONG, INSTMODE `SPECTROSCOPY`, CCDTEMP (← CCDTEM), EXTTEMP (← OUTTEMP),
  PRESSURE (← ATPRESS), EQUINOX (← EPOCH), LST (← SIDEREAL), TCSHA (← HA),
  FILENAME, HISTORY marker.

Run in the transient unit `steles-header-convert` (log
`~/logs/steles_header_convert.log`): 29 of 29 CONVERTED, 0 FAIL. Checked
independently against a full copy taken before the run: mtime and mode kept;
data units byte-identical; extension cards identical apart from
CHECKSUM/DATASUM; astropy checksums valid in every HDU; every HDU0 card that
changed has its `HIERARCH ORIG` copy. DATE-OBS agrees with the TCS clock
(DATE + UT) within 176 s in every frame.

## Database (`dev`)

- `create_all` created table `dev.steles`.
- TELFOCUS could not be retyped while the web application's views
  `archive.primary_table`, `_auth`, `_member` depended on it. With the
  owner's approval: one transaction dropped those three views and retyped
  `dev.primary_table."TELFOCUS"` to double precision. Then
  `wuilna-observations/backend/database/lnapgdb/archive_views.sql` was re-run
  (its documented procedure when lnapgdb adds an instrument table).
  - Every earlier grant is still there.
  - The script also created views for the instrument tables that had none
    (cam3, camiv, cassegrain, coude, lhiresiii, meade40, musicos, splusinst,
    steles), with SELECT for wuilna_ro and wuilna_sql.
  - `archive.primary_table` shows 161,193 released rows, as before.
  - The search_path of the two roles was already `archive`, so the script's
    ALTER ROLE warnings are harmless.
- `--sync-schema` then completed (TELFOCUS already double precision).
- The `archive` and `public` schemas still have an integer TELFOCUS: not
  synced.

Ingestion: transient unit `steles-ingest-dev`, `observation_manager
--instrument steles --db_schema dev --test -n 8` on the 29 frames.
- Result: 29 processed, 29 inserted, 0 failed, no ERROR or CRITICAL.
- WARNINGs only:
  - blank values;
  - sexagesimal OBSLAT/OBSLONG stored as −30.23789 / −70.73364;
  - the ORIGIN default `LNA`;
  - the PROPID default `UNKNOWN` (3 frames).
- primary_table went from 325,809 to 325,838 rows. raw_path set = the 29 files
  on disk.
- OBSTYPE: OBJECT 6, FLAT 19, COMP 3, ZERO 1.
- PROPID: SO2026V-000 8, SO2026V-003 5, SO2026V-034 7, SO2026V-300 6,
  UNKNOWN 3.
- Example `sci_B_0101`:
  - DATE-OBS 2026-10-09T23:43:42.682, MJD-OBS 61322.988688;
  - NAXIS 1139 × 4096;
  - TELFOCUS −1279.47;
  - ra_deg 344.4264, dec_deg −29.6266.

## Open items

- The first ingestion ran while the folders were `YYYY-MM-DD`, so its
  ingest-issues record is filed under night `unknown`
  (`~/logs/ingest_issues/steles_unknown.jsonl`).
- No automatic ingestion yet: the folders now match the watcher, but no
  `lnapgdb-ingest@steles` timer is set up, and new frames would first need
  `resources/adapt_data_steles.py --apply`.
- Extension headers still carry the original values (e.g. TELESCOP
  `SOAR telescope`, OBSTYPE `BIAS`); lnapgdb reads HDU0 only.
- ST_SLITW/ST_SLITH are kept as strings with units (`0.8 arcsec`, `none`).
- README/ICD for the steles model and converter.

## Temporary data

The pre-conversion copy of the 29 frames
(`/ssdsto1/data/mnt/steles_raw_backup`, 517 MB) and the comparison lists were
removed after these checks. The converter's own test copies
(`/ssdsto1/data/mnt/steles_conv_test`) had already been removed.

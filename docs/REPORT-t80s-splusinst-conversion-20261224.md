# Report — T80S raw headers converted to the `splusinst` model, 2026-12-24

Goal: make the T80S raw frames ingestible by lnapgdb as telescope `T80S`,
instrument `SPLUSINST`, with `/mnt/sto01/T80S/raw` as the only copy of the
T80S raw data. Headers were updated **in place** (user-authorized exception to
the read-only rule for source trees); no image or header was duplicated.

## What changed

| component | change |
|---|---|
| `models/splusinst.csv/.json` | new model, 16 columns: shared INSTMODE, FILTER, CCDSERN, DETECTOR, CCDTEMP, PLATESCL, FWHEEL, SHUTTER, RADESYS; own INSTEMP, M1TEMP, M2TEMP, FOCUSOFF, PARANG, DOMESLIT, DOMETRK. Shared rows in the other CSVs list `splusinst`. |
| `lnapgdb/model.py` | `SplusInst` table; `sync_schema` now adds `primary_table."FOCEXP"` and drops NOT NULL on every `PLATESCL` column. |
| `config/config.json` | `splusinst` instrument, `legacy: true` (keys outside the model ignored), paths from `$SPLUSINST_PATH` / `$SPLUSINST_FAILED_PATH` (set in `credentials/env.sh`). |
| `lnapgdb/fits_io.py` | new: discovery accepts `.fits .fit .fts`, their `.fz` forms and bare `.fz`; the image header is read from HDU1 when HDU0 is an empty primary in front of a `CompImageHDU`, with EXTEND copied from HDU0 (silences the EXTEND warning). Used by `data_collector`, `file_watcher`, `database_checker`, `ingest_report`. |
| `resources/adapt_data_t80s.py` | new converter (below). |
| robo43 `instruments/t80s.toml` | `matches = { TELESCOP = ["T80", "T80S"], INSTRUME = ["T80Cam", "SPLUSINST"] }`. |
| `resources/get_raw_T80S_imgs.sh` | after a download into `/mnt/sto01/T80S/raw`, runs the converter on the new files (`--apply --log ~/logs/t80s_header_convert.log`); any other target folder is left alone. |

## Converter

`adapt_data_t80s.py PATHS... [--apply] [--log F] [--jobs N]`, dry run by
default. It edits the header of the compressed HDU1 card by card and never
recompresses the data. Before writing it checks that the decompressed pixels
match ZDATASUM (or, for the rescued frames, that the table DATASUM is valid).
It writes fresh ZHECKSUM/ZDATASUM and table CHECKSUM/DATASUM: the original
compressed-HDU checksums were wrong in every original sampled. Every file
needed more header space than it had (8–11 free cards against ~21 needed), so
each was written to a temp file in the same folder, re-verified, and moved
over the original with `os.replace`, keeping mode, owner and mtime. A file
already holding `INSTRUME=SPLUSINST` and `HISTORY adapt_data_t80s:` is skipped
(ALREADY).

Mapping: TELESCOP `T80`→`T80S`, INSTRUME `T80Cam`→`SPLUSINST` (originals kept
as `HIERARCH TEL TELESCOP` / `HIERARCH INS INSTRUME`); OBSTYPE from IMAGETYP
(`sky-flat`→FLAT); INSTMODE=PHOTOMETRY; PROPID by night-folder year (2021
→ S2021B-EXP, 2025 → S2025AB-10, 2026 → S2026AB-07, 2027 → S2027AB-01);
PI-COI=`Fabio R Herpich`; PLATESCL=0.55; DETECTOR from `T80S DET NAME`;
SHUTTER OPEN/CLOSE→Open/Closed; CCDTEMP, INSTEMP, M1TEMP, M2TEMP, FOCUSOFF,
PARANG, DOMESLIT, DOMETRK from the HIERARCH T80S cards; OBSLAT/OBSLONG/OBSALT
from GEO*; OBSERVER from `TEL OPER` when absent.

## Archive survey (before conversion)

6,042 frames (2021: 202, 2025: 4,028, 2026: 1,812), all 9648×9340,
fpack-compressed, written by Chimera (`TELESCOP=T80`, `INSTRUME=T80Cam`,
detector `e2V CCD290-99`). 48 frames of night 20261024 were rescued from cam01
(`CHM_ID`, `HISTORY rescued from cam01`) and lacked CHECKSUM, DATASUM and
`T80S INS TEMP`; a 49th rescued frame arrived later.

## Tests

| suite | result |
|---|---|
| lnapgdb `test_adapt_t80s`, `test_compressed_fits`, `test_sync_schema`, `test_models`, validation, process_file, exclusion | 164 passed |
| robo43 `tests/test_fits_io_read_header.py` (t80s auto-detection for raw and converted headers) | 8 passed |
| converter on 28 scratch copies (4 nights) | `checksum=True` without warnings, pixels identical to the originals, only the expected keys changed; second run ALREADY |
| downloader hook on a scratch copy | converted, then ALREADY; non-archive folder skipped |

## Archive conversion

| run | unit | files | CONVERTED | ALREADY | FAILED |
|---|---|---|---|---|---|
| 2026-12-24 14:01–16:31 | `t80s-archive-apply` (`--jobs 4`) | 6,113 | 6,113 | 0 | 0 |
| 2026-12-24 14:28 | downloader hook (`-o MC0039 -n 20261024`) | 35 | 35 | 0 | 0 |
| 2026-12-24 16:32 | `t80s-archive-catchup` | 6,148 | 0 | 6,148 | 0 |

49 converted frames have no INSTEMP (the rescued frames). Log:
`~/logs/t80s_header_convert.log`.

Spot check after conversion, 12 random frames (3 each from 2021, 2025,
early 2026 and 20261024, bias and object, two rescued): checksums verify,
`DataCollector.process_file(..., expected_instrument='splusinst')` returns no
error and logs no warning, and TELESCOP, INSTRUME, OBSTYPE, PROPID, PI-COI,
PLATESCL, DETECTOR, SHUTTER, DOMESLIT carry the expected values.

## Schema sync on `dev`

`python3 -m lnapgdb.model -s dev --sync-schema` created cam3, camiv,
cassegrain, coude, lhiresiii, meade40, musicos and splusinst (17 columns);
`primary_table."FOCEXP"` is boolean, nullable; `PLATESCL` is nullable in all
9 tables holding it; `primary_table` kept its 319,661 rows.

## Ingestion into `dev`, 2026-12-25

`config.json` `reporting.instruments` now lists `splusinst`. Both runs used
`observation_manager --instrument splusinst --db_schema dev --test -n 8
--test_images ...` in a transient unit (`MemoryMax=24G`), with the service's
environment (`credentials/env.sh`).

| run | unit | files | inserted | failed | ERROR/WARNING lines | wall time |
|---|---|---|---|---|---|---|
| trial, night 20211015 | `lnapgdb-ingest-t80s-trial` | 48 | 48 | 0 | 0 | 3 s |
| backlog, the other 209 nights | `lnapgdb-ingest-t80s-backlog` | 6,100 | 6,100 | 0 | 0 | 4.5 min (peak 12.3 GB) |

20211015 was left out of the backlog glob because a repeated `raw_path`
violates `primary_table_raw_path_key` and is logged as a failure.

Check after the runs: the 6,148 `raw_path` values of the `TELESCOP='T80S'`
rows equal the 6,148 files under `/mnt/sto01/T80S/raw/*/*.fits.fz` (none
missing either way); `dev.splusinst` holds 6,148 rows; `primary_table` went
from 319,661 to 325,809 rows. PROPID: S2021B-EXP 202, S2025AB-10 4,028,
S2026AB-07 1,918 (by night folder, so frames of night 20251231 taken after
midnight UT carry the 2025 PROPID). OBSTYPE by DATE-OBS year: 2021 FLAT 14,
OBJECT 88, ZERO 100; 2025 FLAT 159, OBJECT 2,389, ZERO 1,428; 2026 FLAT 77,
OBJECT 1,291, ZERO 602. A sampled row carries SPLUSINST, PI-COI, CHECKSUM,
INSTMODE PHOTOMETRY, FILTER, DETECTOR, PLATESCL 0.55 and the environment keys.
Logs: `~/logs/lnapgdb_ingest_splusinst_backlog.log` (no failed-files log was
created).

## Copies outside the archive removed

| copy | check | result |
|---|---|---|
| `/ssdsto1/data/T80S` (2,186 files) | byte comparison with the archive | 2,186 identical → deleted |
| `/hddsto1/data/T80S` (2,186 files, 177 GB) | archive counterpart: byte-identical, or same HDU0 bytes and same HDU1 data-unit sha256 with the archive copy converted | 1,915 identical, 271 same data with converted header, 0 missing/different → deleted |

The weekly `backup_storage.sh` (rsync `/ssdsto1`→`/hddsto1`, no `--delete`)
cannot bring them back, since its source copy is gone.

## Open

- New T80S frames are ingested by the downloader, not by a watcher service
  (decided 2026-12-25). A `lnapgdb-ingest@splusinst` watcher would scan only
  the most recently modified night folder, while one download also writes
  bias and skyflats into other nights' folders, and it could pick a frame up
  before its header is converted (rejected as T80Cam, never retried).
  `get_raw_T80S_imgs.sh` now runs `IngestImages` after `ConvertHeaders`:
  the files it copied into the archive are ingested into `dev` in a
  transient unit `lnapgdb-ingest-t80s-<stamp>`, log and file list under
  `~/logs/lnapgdb_ingest_splusinst/`; success needs every file processed,
  `failed on 0 records` and no ERROR line, otherwise the run is flagged and
  the file list kept. Tested: non-archive target skipped; a frame already in
  `dev` rejected as duplicate and flagged, DB unchanged (test entries removed
  from the issue logs). The success path will be exercised by the next real
  download.
- `splusinst` has no `enforce_night_folder`.
- README/ICD entries for `splusinst`.

Scratch folders under `/ssdsto1/data/mnt` (`t80s_convert_test`,
`t80s_survey`, `t80s_local_verify`, `t80s_hdd_verify`) were removed once this
report was written.

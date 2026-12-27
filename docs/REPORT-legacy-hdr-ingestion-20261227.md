# Legacy header-only (.hdr) ingestion — 2026-12-27

Goal: let lnapgdb ingest the headers that `lna-legacy-data-sync`
(`legacy_header_sync.py`) writes from the QNAP legacy archive (`/mnt/legacy`)
as `<target>/<tel>/YYYY/YYYYMMDD/<night>_<CODE>_<run>.hdr`.

## Starting point

- No row of `dev`, `public` or `archive` came from `/mnt/legacy`; no `.hdr`
  existed under `/mnt/sto01`. Only test output existed
  (`/ssdsto1/data/mnt/legacy_sync_test`, 6,351 `.hdr`, written 2026-12-24).
- `DataCollector.process_file` on those 6,351 files: all opened (astropy warns
  "File may have been truncated" on every file, since a `.hdr` has no data
  unit); all were rejected: 6,326 for missing CHECKSUM/DATASUM (mandatory,
  non-null in `primary_table`), 25 for INSTRUME `UNKNOWN` (no model).
- With placeholder checksums all 6,326 passed validation. The new legacy
  models were not flagged `legacy` in `config/config.json`, so their unknown
  keys were reported as issues.

## Decision (user)

CHECKSUM/DATASUM of a legacy row are computed by the sync from the source
frame: DATASUM is the checksum of the original primary data unit; CHECKSUM is
the HDU checksum of the adapted header (as written to the `.hdr`) followed by
that data unit. The `.hdr` concatenated with the source data unit (zero-padded
to 2880 bytes) is a FITS file whose checksums verify.

## Changes

lnapgdb (branch dev):

- `lnapgdb/fits_io.py`: `HEADER_ONLY_SUFFIX`, `is_header_only()`,
  `open_header_only()` (no checksum verification, the truncation warning
  silenced for `.hdr` only); `read_image_header()` uses it for `.hdr`.
  `FITS_EXTENSIONS`/`has_fits_extension()` unchanged, so the watcher, checker
  and report keep ignoring `.hdr`.
- `lnapgdb/data_collector.py`: `process_file()` opens a `.hdr` with
  `open_header_only()`.
- `config/config.json`: entries for cam3, camiv, cassegrain, coude, lhiresiii,
  meade40 and musicos (`legacy: true`, `failed_directory`
  `$LEGACY_FAILED_PATH`); `credentials/env.sh` defines `LEGACY_FAILED_PATH`.
- `tests/test_fits_io_hdr.py` (5 tests). Suite: 241 passed (without
  `tests/test_shared_root.py`).

lna-legacy-data-sync (branch legacy-header-sync, uncommitted):

- `legacy_header_sync.py`: `_open_source()` (shared decompressor detection),
  `ones_sum()`, `encode_checksum()`, `hdu_checksum()`, `data_size()`,
  `data_checksum()` (chunked, streamed), `sum_data()` run on `--workers`
  threads for the frames that may be adapted (dry runs included); `adapt()`
  writes DATASUM and CHECKSUM at the end of the header and checks them on
  read-back; a truncated or unreadable data unit makes the frame `FAILED`
  (retried by later runs, listed in `<tel>_not_synced.tsv`); a differing
  source DATASUM is logged as a warning.
- `tests/test_legacy_checksums.py`; one assertion changed in
  `tests/test_legacy_header_sync.py`; README wording. Suite: 286 passed.

## Real-data test

Sync run (transient unit `legacy-hdr-cksum-test`, `--workers 8`) of four
nights into a scratch target with its own state DB:

| Night | Result | Time |
|---|---|---|
| PE/2024/24jul23 | SYNCED 116 | 2 s |
| BC/2025/25fev09 | SYNCED 44, IGNORED 44 | 6 s |
| ZE/2024/24nov12 | SYNCED 219 | 7 s |
| ZE/2023/23jun19 (Meade40) | SYNCED 35 | 2 s |

Independent verification (unit `legacy-hdr-cksum-verify`):

- 414/414 `.hdr` + source data unit (decompressed with gzip/bz2, offset and
  size from astropy) verify with `fits.open(checksum=True)`:
  `verify_checksum() == 1` and `verify_datasum() == 1`, no checksum warning.
- Compared with the 2026-12-24 test output (389 twins by FILENAME): same card
  set and order apart from CHECKSUM/DATASUM. Value differences: SYNC TYPERULE
  345 and OBSTYPE 229 (the frame-type rules were updated at 10:48 on
  2026-12-24, after that test ran at 09:18), TELFOCUS 135 (int → float, the
  model change of 2026-12-26). None comes from the checksum change.
- `DataCollector.collect_data()` on the 389 frames with a model: 389 valid,
  0 rejected, no warnings; CHECKSUM/DATASUM never null; the 25 `UNKNOWN`
  frames are rejected (no model), as expected.
- Insert test into `dev` (`primary_table` + coude, lhiresiii, meade40, cam2)
  inside one transaction with negative ids, then rolled back: 389 rows
  accepted (LhiresIII 219, Coude 91, Cam2 44, Meade40 35); 0 rows left after
  the rollback; no sequence value consumed.

## Open items

- `.hdr` already written before this change have no checksums; `--force` is
  needed to rewrite them (only the scratch test folders, nothing in
  `/mnt/sto01`).
- Every selected frame is now read and decompressed in full; the four nights
  above took 2–7 s each, but the throughput of a full-archive sync over NFS
  is not measured.
- Frames that end EXCLUDED, PENDING_MODEL or UNCLASSIFIED are also read;
  the last two are re-read on every retry.
- Extensions are not summed (an empty primary with data in extensions gets
  DATASUM 0); random-groups files are not supported.
- INSTRUME `UNKNOWN` frames have no model and are rejected at ingestion.
- No bulk ingestion runner exists yet for `/mnt/sto01/<tel>/YYYY/YYYYMMDD`
  (the file watcher only scans `<root>/YYYYMMDD`); ingestion runs through
  `observation_manager --test --test_images` until one is written, after the
  full sync.
- 2026 legacy frames of BC060/ZE060 may duplicate Cam1 frames already
  ingested from `/mnt/sto01/bc060` (different `raw_path`, so both would be
  inserted): to settle before the full sync is ingested.

## Temporary data

`/ssdsto1/data/mnt/legacy_hdr_cksum_test` (scratch target, state DB, logs,
scripts) was removed after this report was written.

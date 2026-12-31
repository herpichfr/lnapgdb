# Design: PNG stamps for raw frames (lnapgdb)

Date: 2026-12-30, updated 2026-12-31 with the decisions of section 9. Branch: dev. The worker is written; section 10 says how it differs.

A "stamp" here is a small PNG picture of one raw frame: a thumbnail (long side 256 px) shown on hover, and a preview (long side 1024 px). Legacy header-only frames get the thumbnail only, for now. Frames smaller than that are never enlarged.

## 0. Read this first: size

The earlier "20-30 GB" figure counted thumbnails only, and too high. Previews are much bigger: noisy 8-bit images barely compress. Measured on 29 real frames: preview about 600 kB (range 75 kB to 1 MB), thumbnail about 37 kB.

| Set | Frames | Thumbs | Thumbs + previews |
|---|---|---|---|
| dev, reachable now | 84k | 3 GB | 55-70 GB |
| SPARC4 (from Feb 2027) | 250k | 9 GB | 160-200 GB |
| legacy 2010-2026 (upper bound) | 4.1M | 150 GB | about 2.3 TB (not made for now) |

/mnt/sto01 has 5.7 TB free and also holds processed data. Decided: thumbnails only for legacy frames; previews are decided later. Live frames of dev and SPARC4 get both.

The legacy row comes from the header survey (4.09M files; some will be excluded and get no row). 1991-2009 is not counted.

## 1. Where stamps are made

**Recommendation: a separate worker. The database is its queue.** It looks for rows of `primary_table` that have no stamp row, and makes them. Ingestion code does not change at all.

Why:
- Every insert path is covered without a hook in each: watcher, `--test_images`, `retry_missing`, the STELES daily job, manual `insertdb`, a future legacy loader.
- Ingestion cannot get slower or fail because of a picture. The ingest service has a time window (09:00-16:00), a runtime limit and a memory limit; a full T80S frame is 90 Mpx.
- Backfill and live work are the same code.
- A crash loses nothing. The missing row is found again next time.

Rejected:
- Inside `observation_manager` after `insert_batch()`: adds latency, shares memory and the time window, misses other paths.
- Fire-and-forget subprocess: no retry, no record, same cgroup (the memory group systemd kills together).
- File watcher on the raw roots: would stamp files that were refused, and misses header-only legacy rows.

Running it:
- New module `lnapgdb/stamps.py`, script `lnapgdb-stamps`.
- `deploy/systemd/lnapgdb-stamps.service` (oneshot) and `.timer` (every 10 minutes). A new frame has its stamp within about 10 minutes.
- Two "lanes", each with its own database lock (an advisory lock: a named lock held in PostgreSQL): `live` (raw_path not ending `.hdr`) and `legacy` (`.hdr`). A second run of a lane sees the lock and exits.
- Each batch is taken newest first (`id` descending) and the query is repeated per batch. So new frames jump ahead of a running backfill.

## 2. The table

`<schema>.raw_stamp`, defined in a new `lnapgdb/stamp_model.py` on its own MetaData, like `raw_problem` in `processed_model.py`. No change to `primary_table`, so no archive view is dropped.

| Column | Type | Meaning |
|---|---|---|
| raw_path | text PK | stable across raw re-syncs |
| raw_id | int NULL, FK primary_table(id) ON DELETE SET NULL, indexed | current row |
| status | text NOT NULL, CHECK | `ok`, `error`, `missing`, `no_image` |
| error | text | short reason, first line only |
| attempts | smallint NOT NULL | tries so far |
| thumb_path, preview_path | text | relative to the stamps root |
| thumb_sha256, preview_sha256 | text | |
| thumb_width, thumb_height, preview_width, preview_height | smallint | |
| black, white | double precision | stretch limits, in image units |
| recipe | smallint NOT NULL | version of the image rules |
| src_path | text | file the pixels came from (for `.hdr`: the legacy file) |
| src_size | bigint | |
| src_mtime | timestamptz | |
| made_at | timestamptz NOT NULL | |

No row means "not done yet".

Creation: `lnapgdb-stamps --create-table -s dev`. It runs create_all for this table only, then `REVOKE ALL` from `wuilna_ro` and `wuilna_sql` (the web roles), as `load_processed.revoke_access` does. No grants until the production exposure plan. Note: `model.py --reset-db` cannot drop `primary_table` while this foreign key exists (same as the processed tables).

Work query, in words:
1. rows of `primary_table` with no `raw_stamp` row for their raw_path;
2. plus stamp rows with `raw_id` NULL whose raw_path is back (after a re-sync). If file size and mtime are unchanged and the recipe is current, only set `raw_id`; else remake;
3. plus `error` rows caused by I/O, while attempts < 3.

The portal can join on `raw_id`.

## 3. Names and layout

    $LNAPGDB_STAMPS_PATH/<tel>/<YYYY>/<YYYYMMDD>/<stem>_<hash>_thumb.png
    $LNAPGDB_STAMPS_PATH/<tel>/<YYYY>/<YYYYMMDD>/<stem>_<hash>_preview.png

- `<tel>`: TELESCOP in lower case, only `a-z0-9`; `unknown` if empty. Today: bc060, ze060, pe160, t80s, soar.
- Night: `not_archived.night_date(raw_path, DATE-OBS)`. If none: `<tel>/unknown/`.
- `<stem>`: raw file name without extensions, ASCII, at most 80 characters.
- `<hash>`: first 12 hex digits of sha256(raw_path).

This is collision-free: FILENAME repeats in legacy data, and `X.fits` / `X.fits.fz` share a stem, but raw_path is unique. It is stable across re-syncs because only raw_path and the night enter it. The database stores relative paths, so the root can move.

Config (tracked, no literal paths):

    "stamps": {"directory": "$LNAPGDB_STAMPS_PATH",
               "legacy_archive_directory": "$LEGACY_ARCHIVE_PATH",
               "schemas": ["dev"]}

The two variables go in `credentials/env.sh` (values `/mnt/sto01/stamps` and `/mnt/legacy`). The worker refuses to start if the stamps variable is unset, if the stamps root lies inside a raw or legacy root, or if it holds one (the night folders would then mix with the raw ones). The root itself is never created by the worker: with the share not mounted, stamps would land on the system disk. Without `LEGACY_ARCHIVE_PATH` the legacy lane is skipped.

Writes are atomic: temporary file in the target folder, then rename.

When things change:
- **Raw file changed** (size or mtime differ): remake, same names. Found at re-sync (above) or by `--check-changed`, a manual stat-only pass (not built yet). The portal should put the sha256 in the URL so browsers drop old copies.
- **Raw row deleted**: `raw_id` becomes NULL. Files stay. Nothing is deleted automatically. `--prune` (not built yet; dry run unless `--apply`) would remove stamps whose raw_path has been gone from `primary_table`.
- **Raw file renamed**: new row, new stamp. The old one is pruned later.
- **Recipe changed**: `--remake-older-recipe`, run by hand.

## 4. Image rules

Source trees are only ever opened for reading. No temporary file is written near them.

| Case | Rule |
|---|---|
| 2D | as it is |
| cube with NAXIS3 = 1 | drop the axis |
| cube with NAXIS3 > 1 | one plane: the middle one (index N//2). Cheap, and no blur from drift. 4D or more: first index of the higher axes |
| `.fits.fz` | the compressed image HDU; astropy decompresses it |
| multi-extension (STELES: empty HDU0, two amplifiers) | cut each amp to DATASEC, subtract the median of its BIASSEC (cosmetic, removes the step between amps), place by DETSEC. Without these cards: side by side |
| other multi-extension | the first image HDU with data; never mask or table extensions |
| 2D spectrum (echelle, long slit) | treated as any image |
| 1D spectrum | line plot, min/max per column; 1024x512 and 256x128. Very rare (1 in 80k legacy sample) |
| no image data | `no_image` |

**Header-only `.hdr` (legacy).** Thumbnail only, no preview file.
- Pixels are in `$LEGACY_ARCHIVE_PATH/<FILENAME>`.
- Catch: the sync writes FILENAME through `unidecode` (accents removed; `legacy_header_sync.py`, the `header["FILENAME"]` line). Such a name may not exist on disk. So: try it as is; else match each folder and file name by its unidecoded form. No single match: `missing`.
- Read as the sync does for DATASUM: decompress (gzip, bzip2, `.Z` through `gzip -dc`), skip the source file's own header up to END, read the data bytes. Take BITPIX, NAXISn, BZERO, BSCALE, BLANK from the `.hdr`. This also works for headers astropy would reject.
- Check the bytes against the `.hdr` DATASUM. A mismatch is an `error` ("source differs from header"). It costs little because all bytes are read anyway.

**Numbers.**
- Apply BZERO/BSCALE and convert to float32 before any arithmetic, so 16- and 32-bit integers cannot overflow. Block sums use float64.
- BLANK, NaN and infinity are ignored in the limits and painted black. All blank: `no_image`. A constant image: all black, status `ok`.

**Shrinking.** Average whole pixel blocks first, then one Pillow BOX resize to the exact size. Long side 1024 for the preview; the thumbnail is made from the preview.

**Stretch (recipe 1).** The look of the raw stamps of robo43 (`src/make_thumb.py`): linear grey between two percentiles.
- black = 5th percentile, white = 95th percentile of the pixels of the preview-size image. NaN and BLANK are left out.
- Overscan and prescan strips must not set the limits. They stay in the picture, drawn black.
  - With a TRIMSEC or DATASEC card that fits the image, only those pixels count. STELES amplifiers are already cut to DATASEC.
  - Without one (T80S), a column or row is left out when its median is below the median of the medians by more than 5 x 1.4826 x MAD of the medians, and by more than 3 times the pixel noise and more than 1 count. The last two conditions keep the soft edges of bias, dark and vignetted frames. If a quarter or more of the columns (or rows) would go, none goes.
- output = clip((v - black) / (white - black), 0, 1) on 8 bits. If white <= black, white = black + 1.
- Same limits for thumbnail and preview. For legacy frames the preview-size image is made in memory and only used for the limits and the thumbnail.
- Picture only: no colour bar, title, labels or axes.
- A 1D spectrum is a line plot; black and white are then its minimum and maximum.

The recipe number is stored per stamp. A later recipe is applied with `--remake-older-recipe`.

**Orientation.** FITS row 1 at the bottom, as DS9 shows it. No rotation, no mirroring, no WCS (sky coordinate solution), for every instrument. "North up" is for solved processed frames only.

**PNG.** 8-bit greyscale, compression level 6, no timestamps (same input gives the same bytes).

The sizes below were measured with the first recipe (asinh), which was not adopted.

Preview size by option (mean of the 29 frames):

| Option | kB |
|---|---|
| PNG, 1024 px (proposed) | 600 |
| PNG, 1024 px, 64 grey levels | 450 |
| PNG, 1024 px, 32 grey levels | 365 |
| PNG, 512 px | 140 |
| JPEG quality 90, 1024 px | 380 |
| WebP quality 85, 1024 px | 300 |

## 5. Command and backfill

    lnapgdb-stamps --create-table -s dev
    lnapgdb-stamps --run     [--lane live|legacy] [--limit N]    # timer
    lnapgdb-stamps --backfill [--lane ...] [--root DIR ...] [--nprocs 4]
                   [--retry-errors] [--dry-run]
    lnapgdb-stamps --remake-older-recipe
    lnapgdb-stamps --status

Not built yet: `--max-mbps`, `--check-changed`, `--prune`.

- `--backfill` is `--run` without a limit. Batches of 200. Results are saved per batch.
- Resumable: the table is the state. Kill it and start again.
- `--root` filters by raw_path prefix.
- Load: `--nprocs` default 2 (timer), 4 suggested for backfill; Nice=10.
- Unreachable root: probe each root with a timeout before a batch (in a subprocess; the NFS mounts are "hard" and can hang). Skip it and write no rows. SPARC4 is skipped this way until February 2027.
- Never reads `/mnt/bc060`: no dev row points there. Refuse any raw_path under it as a guard.

Backfill runs in its own unit:

    systemd-run --user --unit=lnapgdb-stamps-backfill --collect \
      -p MemoryMax=8G -p MemorySwapMax=4G -p Nice=10 \
      -p WorkingDirectory=$HOME/Dropbox/lnapgdb \
      --setenv=TMPDIR=/ssdsto1/data/tmp \
      /bin/bash -c '. credentials/env.sh && exec $HOME/py313/bin/python -m lnapgdb.stamps --backfill --root /mnt/sto01 --nprocs 4'

Time estimates. Rendering measured: about 0.1-0.4 s per small frame, about 1.5-2 s per T80S frame, one process. NFS write time and cold-read speed were not measured; the table assumes 0.5 s and 2.5 s.

| Set | 1 process | 4 processes |
|---|---|---|
| 84k reachable | about 15 h | about 4-5 h |
| SPARC4 250k | about 35 h | about 10 h (peak link speed unknown) |
| legacy 4.1M (about 8 TB compressed to read) | 2-3 weeks | about 5 days, if the QNAP keeps up |

Run one night per instrument first and correct these numbers.

## 6. Errors

- A bad frame gets `status = error` and a short reason. The run goes on. Ingestion is never touched.
- I/O errors are retried by later runs, at most 3 times. Other errors only with `--retry-errors`.
- File gone while its root is reachable: `missing`.
- Root unreachable: no row, so it is picked up later.
- A worker process killed (memory): redo that batch one frame at a time to find the culprit.
- `not_archived` lists files that were refused and have no `primary_table` row. They get no stamps. Stamp failures are not written there: the frame is archived.
- `raw_problem` is not written by the stamp worker. robo43 excludes frames listed there, and a failed picture is not a verdict. A `raw_stamp` error is only a hint; `--status` can list errors for a person to check. Frames already in `raw_problem` are still tried.

## 7. Dependencies

Already in the py313 environment: numpy 2.3.5, astropy 7.2.0, Pillow 12.0.0, Unidecode 1.4.0. Add `pillow` and `Unidecode` to `pyproject.toml`. No matplotlib, scipy or OpenCV needed. (`pyproject.toml` and `config/config.json` already have uncommitted edits; merge with care.)

## 8. Tests and phases

Tests use small synthetic FITS files only, no network, temporary files under `/ssdsto1/data/tmp`:
- sizes 256/1024, aspect kept, never enlarged;
- orientation (a bright pixel at FITS (1,1) lands bottom left);
- uint16 with BZERO, int32 extremes, NaN, BLANK, all blank, constant;
- cube N = 1 and N > 1; `.fz`; two-amp DETSEC assembly; 1D;
- `.hdr` plus a gzip source with an accented name; DATASUM mismatch;
- names stable and collision-free; source files unchanged;
- re-sync relink; unreachable root writes no row; one bad file does not stop a batch;
- opt-in PostgreSQL tests in a throwaway schema (`LNAPGDB_PG_TESTS=1`): table, FK SET NULL, no web grants.

Phases:
0. Your answers below; agree the recipe with robo43.
1. Image core (file to PNG) with tests.
2. Table and command; create in dev; one night per instrument; look at the pictures.
3. Timer for the live lane; backfill the 84k.
4. Legacy lane, once `.hdr` rows are in the database.
5. SPARC4 backfill, February 2027.
6. Web exposure (separate plan).

## 9. Questions and answers (2026-12-31)

1. **Disk space.** Legacy previews alone would be about 2 TB of the 5.7 TB free. Answer: legacy frames get the thumbnail only for now; previews are decided later. Live frames of dev and SPARC4 get both.
2. **Who may see stamps?** Answer: stamps are public. There is no proprietary-period restriction and the web server may serve the stamps folder directly. The web database roles (`wuilna_ro`, `wuilna_sql`) still get no access to `raw_stamp` until the production exposure plan.
3. **Which look?** Answer: the raw stamp maker of robo43 gives good stamps. Recipe 1 follows `src/make_thumb.py` (section 4).
4. **Where?** Answer: `/mnt/sto01/stamps`, through the variable `LNAPGDB_STAMPS_PATH`.

## 10. Implementation notes (2026-12-31)

Files: `lnapgdb/stamp_model.py`, `lnapgdb/stamps.py`, `tests/test_stamps.py`, `deploy/systemd/lnapgdb-stamps.{service,timer}`.

- An error that a later run retries starts with `I/O: ` in the `error` column. There is no extra column.
- A write error on the stamps root stops the run and writes no row for the batch. It is not a fault of the frame.
- `--retry-errors` also takes the `missing` rows.
- A run remembers the newest id of its first batch and the oldest id done. Later batches look above the first and then below the second. New frames still go first, and a long backfill does not walk again over what it has done.
- `/mnt/bc060` is refused in the code.
- STELES: the bias of BIASSEC is subtracted only when every amplifier has one.
- The timer runs the live lane only, 2000 frames at most per run. Legacy frames are stamped by a backfill started by hand.
- The thumbnail is shrunk from the preview-size pixels, then stretched.

Before the first run:

    mkdir /mnt/sto01/stamps
    # credentials/env.sh
    export LNAPGDB_STAMPS_PATH=/mnt/sto01/stamps
    export LEGACY_ARCHIVE_PATH=/mnt/legacy      # for the legacy lane

    lnapgdb-stamps --create-table -s dev

Backfill, in its own unit:

    systemd-run --user --unit=lnapgdb-stamps-backfill --collect \
      -p MemoryMax=8G -p MemorySwapMax=4G -p Nice=10 -p OOMPolicy=continue \
      -p WorkingDirectory=$HOME/Dropbox/lnapgdb \
      --setenv=TMPDIR=/ssdsto1/data/tmp \
      /bin/bash -c '. credentials/env.sh && exec $HOME/py313/bin/python -m lnapgdb.stamps --backfill --lane live --nprocs 4'

Measured on real frames (one process, stamps written to a local disk):

| Frames | Seconds per frame |
|---|---|
| Cam1, Cam2 | 0.2 |
| T80S (90 Mpx, `.fz`) | 1.0 to 2.0 |
| STELES | 0.2 to 0.3 |
| legacy, read and DATASUM check (150 test `.hdr`) | 0.2 |

All 150 real legacy frames tried were found and matched their DATASUM.

T80S raw frames have no DATASEC, BIASSEC or TRIMSEC card. Their overscan strips first set the black point, so the sky looked light and flats nearly white. Recipe 1 now takes the limits from the illuminated area (section 4). Nothing had been deployed, so the recipe number did not change.

# DESIGN: processed-data loader (`load-processed`)

Contract: robo43 `docs/CONTRACT_lnapgdb.md` v1.6 (c23231a). Design only; dev first. Status: user decisions of 2026-12-29 applied (section 11); R3–R4 accepted by robo43 (section 12); contract v1.7 merged in robo43 main (ff3b64a; `docs/CONTRACT_lnapgdb.md`), reviewed in section 12. Contract v1.6.2 is on robo43 main (220d947); v1.6.1 and v1.6.2 add documentation and the NBADCOL card only. Contract v1.9 (robo43 main a5c261a) is supported: section 12c. Contract 1.9.1 (robo43 main ff1e036) is supported: section 12d. IMAFLAGS_ISO bits (§5): hot 1, dead 2, unstable 4, saturated 8, cosmic ray 16, no data 32, non-linear 64, bad column 128, no flat 256.

## 0. Findings that shape the design

- **Disk.** PostgreSQL data is on `/` (126 GB free). T80S sources need about 0.4 TB per year (section 6). Decided: a tablespace on `/ssdsto1`, with a later move to bigger storage planned (section 6).
- **Name clash (resolved).** `dev` held robo43's old `processed_table` (103 rows), `processed_photometry`, `processed_polarimetry`, `processed_spectroscopy`, `processing_run`, `calib_master` and `calib_master_input`. Dropped on 2026-12-29 at the user's request (dump: `/ssdsto1/data/tmp/robo43_v0_dev_tables_20261229.sql`). robo43 confirmed nothing running depends on them; `db run` treats a missing `processed_table` as nothing processed.
- **In-place stages.** robo43 `astrometry` and `photometry` with `--in-place` rewrite `_proc.fits` with the same `PRODUUID` and overwrite `_cat.fits`; neither keeps a `superseded/` copy (request R1, resolved in v1.6.1).
- **robo43 reader** (`db/query.py`): `--unprocessed` reads `processed_load(manifest_uuid, status)` and treats only `status = 'loaded'` as loaded. It also excludes `ok`/`degraded` frames listed in any unloaded manifest under `--outroot`. Frames of a rejected manifest therefore stay excluded until the load is fixed. robo43 asks to be told the final table and status column names once the loader creates them.
- **robo43 trigger** already exists: `db.loader_command`, called as `<command> <manifest.json>` after each night; the exit code is only logged.
- **Privileges.** Schema `dev` default-grants SELECT to `wuilna_ro` on tables that `mypguser` creates. `wuilna_ro` has no USAGE on `dev`, so nothing is readable today.

## 1. Differences from PLAN/HANDOFF-processed (the contract supersedes them)

| Earlier plan | Now |
|---|---|
| Parallel hierarchy polymorphic on `PRODCATG`, one JSON model per category | Fixed tables per product kind, no polymorphism |
| `processed_provenance` from `PROV1..n` | Frame to raw is 1:1 (`raw_id`); inputs are listed in `processed_master_input` and `processed_polframe` |
| `product_id` + `version` | `PRODUUID` / `PRODSUPR`, `is_current` per raw frame |
| Watcher, `processed` directory layouts, multi-extension extraction, `DataCollector` policy, `insertdb` routing | Manifest-driven loader; raw ingestion code untouched |
| `DatabaseChecker` / `retry_missing` parity | `load-processed --sweep` |
| `resources/proc_tab.json`, generalised `sync_schema` | Not used |
| Source catalogues not in the DB | `processed_source` |
| Phase 0 questions Q1-Q8 | Answered by the contract |
| Fix `iagpol` / `robocam01` | Independent of this work |

## 2. Code layout, CLI, trigger

**Modules**
- `lnapgdb/processed_model.py`: `build_processed(schema)`, SQLAlchemy Core tables on their own MetaData. Not part of `build_models`, so `--reset-db` and `create_all` of the raw models never touch them. No `models/*.json`: its type vocabulary lacks `real` and `bigint`.
- `lnapgdb/load_processed.py`: reader, verifier, mapper, writer, CLI. Reuses `make_engine()` and `ensure_not_root()`.
- `lnapgdb/catalog_reader.py`: one `_cat.fits` to header cards, field centre and the CSV for COPY. No database.
- `pyproject.toml`: script `lnapgdb-load-processed` (repo prefix; the wrapper `deploy/bin/load-processed` is what robo43 calls). No new dependencies.

**CLI**
- `load-processed <manifest.json | night dir>`: loads every unloaded `manifests/*.json` of that night in `created_utc` order, then `manifest.json`.
- `--sweep`: the same for every night under the configured output roots (`<root>/<instrument>/<night>`, or `<root>/<night>`), then `--resolve`, removal of stale spool directories and a check of the free space (section 10, phase 6).
- `--create-tables -s dev`, `--resolve -s dev` (re-link raws), `--status`, `--dry-run` (verify and map, read-only).
- `--check-raw [-s schema] [--limit N] [--recheck-corrupted]` (verify `suspect` raw frames).
- `--release NAME --select ...`, `--freeze NAME`, `--drop-release NAME`, `--releases` (section 8).
- Exit codes: 0 loaded or already loaded (bad entries included, listed in `issues`), 1 rejected (structural fault), 2 usage or database error.

**Schema** = `manifest.source_schema`. It must be listed in `processed.schemas` (start with `["dev"]`). A null value needs `--schema`; a conflicting `--schema` is refused.

**Config** (`config/`, no literal paths): `"processed": {"schemas": ["dev"], "output_roots": ["$LNAPGDB_PROCESSED_ROOT"], "source_tablespace": "lnapgdb_proc"}`, with the output root variables set in `credentials/env.sh`. The tablespace is a name, not a path; without the key the partitions go to `pg_default`. An output root inside a raw root is refused.

**Trigger (recommended): robo43 `loader_command` plus a daily sweep timer.**
- `deploy/bin/load-processed` execs itself under `systemd-run --user --wait --pipe --collect -p MemoryMax=16G -p MemorySwapMax=8G`; inside the unit it sources `env.sh`, sets `TMPDIR=/ssdsto1/data/tmp` and execs the loader. robo43 needs only `db.loader_command = <that script>`.
- `deploy/systemd/lnapgdb-load-processed-sweep.{service,timer}` runs `--sweep` daily to catch failed, missed or rejected loads.
- No path unit: it does not watch recursively, and remote writes on NFS raise no inotify event.

## 3. Tables (schema `<s>`)

Types: `text`, `real`, `dp` (double precision), `int`, `bigint`, `tstz`. None of these tables has an `id` column that is a foreign key to `primary_table`, so `archive_views.sql` creates no view for them by itself.

### processed_load (names `manifest_uuid, night, loaded_at, status` are promised to robo43)
- `manifest_uuid uuid PK`, `night date NOT NULL`, `loaded_at tstz NOT NULL`, `status text CHECK (loaded|rejected)`
- `kind text DEFAULT 'night'`, `frozen boolean`, `delivery_tag text`, `staging_dir text`, `manifest_schema text`, `manifest_path text`, `manifest_sha256 text`, `created_utc tstz`, `outdir text`, `instrume text`, `telescop text`
- `pipeline jsonb`, `run jsonb`, `n_frames int`, `n_masters int`, `n_sequences int`, `n_sources bigint`, `error text`, `issues jsonb`, `loader_version text`
- Index `(night)`

### processed_pipeline (contract 8a; one row per code and settings)
- `pipeline_id int identity PK`
- Identity: `pipename, pipemode, pipever, pipegit, pipetag, pipecfg, polcfg, instpsha` (all `text`, unique together, `NULLS NOT DISTINCT`)
- `config_snapshot`, `polarimetry_config_snapshot`, `profile_snapshot` (paths), `first_manifest_uuid uuid` (no FK), `first_seen_at tstz`
- `processed_table`, `processed_catalog`, `processed_master` and `processed_polseq` point to it with `pipeline_id int NULL`, FK `ON DELETE RESTRICT`, indexed

### processed_table (names `raw_id, config_hash, proc_status, is_current` are promised)
One row per product version, plus one per failed attempt without a product.
- `id bigint identity PK`
- Raw link: `raw_id int NULL FK primary_table(id) ON DELETE SET NULL`, `instrume text`, `night date`, `rawfile text`, `rawpath text` (all NOT NULL), `instmode text`
  - `SET NULL`, not the legacy `CASCADE`: a raw re-sync must not delete products.
- Identity: `produuid uuid NULL`, `supersedes uuid`, `manifest_uuid uuid NOT NULL FK processed_load`, `manifest_created tstz NOT NULL`
- State: `config_hash text NOT NULL` (`metrics.PIPECFG`, else `pipeline.config_hash`), `proc_status text CHECK (reduced|reduced_degraded|failed)` (from ok|degraded|failed), `failflag bigint NOT NULL`, `is_current boolean NOT NULL`, `stage_reduce`, `stage_astrometry`, `stage_photometry`, `error text`
- File: `product_path text`, `checksum_sha256 text`, `file_state text` (present|deleted|kept|superseded; no CHECK, because the contract says more states may come: an unknown state is stored and reported as an issue). v1.7 deletes a replaced product, catalogue or sequence (`deleted`), keeps a replaced master (`kept`), and v1.8 (R3b) moves a pinned one (`superseded`): `product_path` then takes the entry's `moved_to`
- Provenance: `pipeline_version`, `git_sha` (PIPEGIT), `instprof`, `instpver`, `instpsha` (v1.7), `config_snapshot` and `profile_snapshot` (paths of the write-once `configs/<PIPECFG>.toml` and `profiles/<INSTPSHA>.toml`, v1.7), `date_proc tstz`, `bias_uuid`, `dark_uuid`, `flat_uuid`, `mask_uuid` (no FK; warn if the master is unknown)
- Cards as columns: see section 4; `metrics jsonb` holds the whole manifest dict
- Code (v1.9): `pipeline_id`; the module and the tag are read through it
- Stamps (v1.9): `thumb_path, thumb_sha256, thumb_width, thumb_height`, the same four for `preview_`, `stamp_stretch`, `stamp_orientation`, `stamp_file_state`
- Release: `frozen boolean NOT NULL DEFAULT false`, set when a release that holds the row is frozen. A frozen row is never deleted. Only `is_current`, `file_state`, `product_path`, the stamp columns and a NULL `raw_id` may change in it (section 8).
- Indexes: `UNIQUE (produuid) WHERE NOT frozen`; `UNIQUE (manifest_uuid, rawpath) WHERE produuid IS NULL`; `UNIQUE (rawpath) WHERE is_current`; `(raw_id, config_hash) WHERE is_current`; `(raw_id)`; `(night, instrume)`

### processed_catalog (one per catalogue version)
- `cat_uuid uuid PK`, `frame_id bigint NOT NULL FK processed_table ON DELETE CASCADE`, `is_current boolean`, `frozen boolean NOT NULL DEFAULT false`, `path`, `sha256`, `night date`, `n_sources int`, `sources_loaded boolean`
  - Several rows per product row: an in-place stage gives a new `CATUUID` under the same `PRODUUID`. Partial unique `(frame_id) WHERE is_current`.
- `fluxunit text`, `exptime real`, `imnaxis1 int`, `imnaxis2 int`, `ra_cen dp`, `dec_cen dp` (computed from the header WCS)
- Calibration cards (section 4), `cards jsonb` (whole primary header)
- Index `(dec_cen, ra_cen)`

### processed_source (partitioned)
- `PARTITION BY RANGE (night)`, monthly partitions. No per-instrument level: T80S dominates and instrument comes through the join. Older sparse data can use yearly partitions.
- PK `(cat_uuid, number, night)`, plus `frame_id`; no FK (bulk-load cost; the loader manages deletes in the same transaction)
- Index on declination zones of 1 arcmin, then RA: `ix_processed_source_zone ((floor("DEC_deg" * 60.0)::integer), "RA_deg")`. It replaced `("DEC_deg","RA_deg")` on 2026-12-31 (REPORT-cone-index-20261231.md). A cone query must name its zones as `floor("DEC_deg" * 60.0)::integer = ANY (...)` for the index to bound RA. Partial index `("GAIA_SOURCE_ID") WHERE "GAIA_SOURCE_ID" IS NOT NULL`
- Columns keep the contract names (quoted), except `night date`, `frame_id bigint`, `number int`:
  - `dp`: `RA_deg`, `DEC_deg`
  - `real`: `X_IMAGE`, `Y_IMAGE`, `ERRX_IMAGE`, `ERRY_IMAGE`, `RA_ERR_arcsec`, `DEC_ERR_arcsec`
  - `real`: `FLUX_AUTO`, `FLUXERR_AUTO`, `FLUX_APER_1..5`, `FLUXERR_APER_1..5`, `FLUX_PSF`, `FLUXERR_PSF`
  - `real`: `MAG_AUTO_CAL`, `MAG_APER_CAL_1..5`, `MAG_PSF_CAL`, `ZPSRC`, `ZPSRC_PSF`, `BP_RP_ZP`
  - `real`: `CHI2_CORE`, `CHI2_STAMP`, `SKY_FIT`, `SPREAD_PSF`, `BACKGROUND`, `FLUX_MAX`, `FWHM_IMAGE`, `FWHM`, `A_IMAGE`, `B_IMAGE`, `THETA_IMAGE`, `ELONGATION`, `ELLIPTICITY`, `FLUX_RADIUS`, `KRON_RADIUS`, `ISOAREA_IMAGE`, `SNR`
  - `int`: `FLAGS`, `FLAGS_PSF`, `IMAFLAGS_ISO`, `NIMAFLAGS_ISO`; `smallint`: `NSRC_FIT`
  - `bigint`: `GAIA_SOURCE_ID` (-1 stored as NULL); `real`: `GAIA_SEP_ARCSEC`, `REFMAG`, `REFMAGERR`
- **Not stored because derivable** (contract 5a): instrumental `MAG_*` / `MAGERR_*` (from flux and `ZPINST`) and `MAGERR_*_CAL` (from flux errors and `ZPERR` / `ZPPSFERR`). This drops 21 columns.
- NaN is stored as NULL.
- Cone search: B-tree on declination, then an exact distance filter. `q3c` is not installed; it can be added later.

### processed_master
- `uuid uuid PK`, `cal_type text CHECK (bias|dark|flat|mask|dark_current)`, `path`, `sha256`, `instrume`, `filter`, `flat_kind`, `exptime real`, `ccd_temp real`, `readout`, `config_key`, `night date`, `source_nights date[]`, `reused boolean`, `n_combine int`, `n_rejected int`, `comb_method`, `gain_e_adu real`, `read_noise_e real`, `oscan_level real`, `n_cold int`, `frac_cold real`, `is_current boolean`, `manifest_uuid`
- Index `(instrume, cal_type, night)`
- A master re-listed or copied into another night keeps its first row.

### processed_master_input
- PK `(master_uuid FK CASCADE, rawfile)`, `raw_id int NULL FK SET NULL` (indexed), `accepted boolean`

### processed_polseq (manifest `sequences`, failures included)
- `seq_id bigint identity PK`, `uuid uuid NULL UNIQUE`, `current_uuid uuid`, `is_current boolean`, `supersedes uuid`, `manifest_uuid`, `night`
- `path`, `sha256`, `instrume`, `object`, `filter`, `channel int`, `retarder`, `positions int[]`, `n_frames int`, `n_pairs int`, `beam_dx real`, `beam_dy real`, `beam_scatter real`, `theta0_deg real`, `status text`, `failflag bigint`
- From the header: `config_hash`, `polcfg`, `fluxunit`, `ebeam`, `qinst`, `uinst`, `qinsterr`, `uinsterr`, `th0err`, `polsign`, `quref`, `th0ref`, `cards jsonb`
- `attempt_no int` (phase 5): numbers the rows without a uuid or a name that share `object`, `filter`, `channel` and `positions` in one manifest; NULL for the others
- `name text` (1.9.1; last column): the product's file name. With `night` it identifies a sequence. It is the file name of `path`, else the entry's `name`; NULL for an older attempt without a file
- Indexes: `UNIQUE (night, name) WHERE is_current AND path IS NOT NULL`; `UNIQUE (manifest_uuid, name) WHERE uuid IS NULL AND name IS NOT NULL`; `UNIQUE (manifest_uuid, object, filter, channel, positions, attempt_no) NULLS NOT DISTINCT WHERE uuid IS NULL AND name IS NULL`; `(object)`

### Polarimetry children (FK `seq_id` CASCADE; contract column names, types follow the FITS TFORM; no partitioning)
| Table | PK | Columns |
|---|---|---|
| `processed_polframe` | `(seq_id, frame)` | `position, psi, dx, dy, raw_name, product_path, rawfile, product_uuid, exptime, used`, `raw_id` NULL FK SET NULL |
| `processed_polsrc` | `(seq_id, pair_id)` | `x_lower, y_lower, x_upper, y_upper, ra, dec, aper_px, q, u, v, sigma_q, sigma_u, sigma_v, p, p_err, p_debiased, theta, theta_err, k, n_pos, sigma_fit, sigma_photon, sigma_z_photon, flux_e, flux_o, snr, flags, r_centre, target`; index `(dec, ra)` |
| `processed_polaper` | `(seq_id, pair_id, aper_px)` | the same Stokes columns |
| `processed_polpos` | `(seq_id, pair_id, aper_px, frame)` | `position, psi, flux_e, err_e, flux_o, err_o, z, in_k, flags, sky_e, sky_o` |

### processed_reproc (requests to reprocess; read by robo43, request R3)
- `id bigint identity PK`, `kind text CHECK (frame|master|sequence)`, `rawpath text` (frames), `raw_id int NULL FK SET NULL`, `uuid uuid` (the bad product, catalogue, master or sequence), `night date NOT NULL`, `instrume text`
- `reason text`, `manifest_uuid uuid FK processed_load`, `requested_at tstz`, `status text CHECK (pending|done|cancelled)`, `done_manifest uuid`, `done_at tstz`
- Partial unique `(kind, rawpath, uuid) WHERE status = 'pending'`; index `(status, night)`
- Closed (`done`) by the loader when a later manifest delivers a verified file for the same frame, master or sequence. `cancelled` when there is nothing left to do again. See section 5, "Reprocessing requests".
- `done_at` is the time the request was closed or cancelled. `done_manifest` is the manifest that did it; NULL when `--check-raw` or the sweep did.

### raw_problem (raw frames found corrupt; request R4)
- `raw_path text PK` (the stable identity of a raw row: a raw re-sync keeps it), `raw_id int NULL FK primary_table ON DELETE SET NULL`
- `status text CHECK (suspect|corrupted|cleared)`, `reason text`, `failflag bigint`, `detected_by text` (loader, verifier), `manifest_uuid uuid`, `detected_at tstz`, `checked_at tstz`
- A separate table rather than a `primary_table` column: no change to the raw model or the archive views, and it survives a raw re-sync.

### processed_release and processed_release_member (section 8)
- `processed_release`: `release_id int identity PK`, `name text UNIQUE`, `description text`, `selection jsonb` (a list: the selectors of each `--release` that changed or confirmed the members), `created_at tstz`, `frozen_at tstz NULL`
- `processed_release_member`: PK `(release_id, frame_id)`, `cat_uuid uuid NULL FK processed_catalog`, plus `(release_id, seq_id)` rows for polarimetry in a sibling table `processed_release_polseq`
- `processed_polseq` has no `frozen` column. A sequence is held by its membership: a frozen release cannot be dropped, so the membership is permanent.

## 4. FITS cards: columns or JSONB

Rule: a card is a column if it is queried, filtered on, or needed to invert the calibration. Everything is also kept in JSONB.

| Where | Columns |
|---|---|
| `processed_table` | `nbadcol` (NBADCOL, smallint, NULL when absent; v1.6.2), `bunit, gain_e_adu (GAINVAL), read_noise_e (GAINRN), oscan_level, med_raw, med_bias, med_dark, med_flat, cr_npix, cr_frac, calib_fallback, astrsolv, astrrms, astrnmat, astrscl, airmass, fwhm_arcsec, sky_level, sky_rms, nsources, nsatur` |
| `processed_catalog` | `zpmeth, magsys, photomet, zpinst, zp, zperr, zprms, zpnstar, zpnxp, zpband, zpaper, zpcolnm, zpcolb, zpcolc0, zpsurfo, zpsf real[] (ZPSF00-04), zppsf, zppsferr, zppsfn, zppcolb, zppcolc0, zpps real[], aperd real[], aperr real[], apcor real[], apcore real[] (NULL element = absent), apcorn, apcormt, limmag5, psfnstar, psffwhm, psfchi2, psfhs` |

## 5. Load semantics

### Preflight (outside the transaction)
1. Accept only `schema == "robo43-manifest/1"` with `complete: true`, a night and an allowed `source_schema`. Unknown JSON keys are ignored.
2. Skip the night if `manifest.json` is absent (a run is in progress).
3. A `manifest_uuid` already `loaded` with the same manifest sha256 is a no-op; with a different sha256 it is an error.
4. For every listed file (product, catalogue, master, sequence), the candidates are the manifest path, then `<night>/superseded/<uuid>/<name>` (catalogues use `CATUUID`). Take the first whose sha256 matches, and check the header uuid against the manifest.
5. No match:
   - In an older manifest (another manifest of the night was written after it): the entry is stale and is skipped (section 12). A stale product skips the whole frame entry; a stale catalogue, master or sequence skips only itself; a stale `superseded` entry still updates its row but keeps the path.
   - In the newest manifest of the night: the entry is a bad file, handled per entry ("Bad files" below); the rest of the manifest loads.
6. A product entry without a uuid is a bad entry, handled the same way.
7. Only a structural fault rejects the whole manifest: unreadable JSON, wrong `schema`, `complete` not true, a night or `source_schema` missing, or a `manifest_uuid` already loaded with another sha256.
8. Read each catalogue into memory once and hash and parse the same bytes.
9. Create missing source partitions in a separate short transaction, so the load does not hold an exclusive lock on the parent table.

### Transaction (one per `manifest_uuid`)
`pg_advisory_xact_lock(schema, night)`, then in order: `processed_load`, masters and inputs, frames, catalogues, sources (COPY), sequences and children, `superseded`, raw resolution (of the night's rows only), commit.

On failure, roll back, then upsert `processed_load` as `rejected` with the error in a second transaction. That upsert never overwrites `loaded`. Later manifests of the night are still attempted; the order guard below keeps them safe.

### Bad files (user decision, 2026-12-29; replaces whole-manifest rejection and `--allow-incomplete`)
The manifest loads as `loaded` with the bad entries in `issues`. Each bad entry is classified:

- **Bad raw frame.** robo43 reports the frame `failed` with `HEADER_UNREADABLE` (bit 0) or `PIXELS_UNREADABLE` (bit 1): the raw file itself is unreadable. The loader inserts the failed row as usual and upserts `raw_problem` as `suspect`. A verifier (`load-processed --check-raw`, also run by the sweep) reads the raw file in full with astropy and checks `DATASUM`/`CHECKSUM` when present: confirmed → `corrupted`; readable → `cleared` (a transient NFS read error, for example). See "Raw verifier" below. robo43 excludes `suspect` and `corrupted` raw rows from its selection (request R4), so the frame drops out of the processing list.
- **Bad derivative of a good raw frame.** The product, catalogue, master or sequence file is missing or fails its sha256 or uuid check, and the raw frame is not in `raw_problem`. The entry loads from the manifest only, without file-derived rows (no sources), and a `pending` row goes into `processed_reproc`. robo43 reads pending requests and reprocesses them (request R3). The next manifest that delivers a verified file for the same frame, master or sequence closes the request ("Reprocessing requests" below).
- A bad master queues the master; frames reduced with it keep their rows and get an issue pointing at the request. A bad sequence queues the sequence.
- `INVALID_INPUT` (header `VALID = False`) is not corruption: no `raw_problem` row.

### Raw verifier (`--check-raw`)
- It reads the `suspect` rows, those checked longest ago first. `--recheck-corrupted` adds the `corrupted` ones. `--limit` counts files read. Without `-s` it does every schema of `processed.schemas`.
- Each file is read by `raw_check.py` in a process of its own, one at a time, read-only. It has 600 s. No transaction is open meanwhile.
- Every HDU is read. `DATASUM` and `CHECKSUM` are checked against the stored bytes. Compressed images are then decompressed.
- Corrupted: a sum differs, the file is shorter than its headers say, it cannot be read or decompressed, or it has no image. `reason` says which.
- Cleared: all of it was read and no sum differs.
- Nothing learnt: the file is missing, the system gave an I/O error, or there was no answer in time. The row stays `suspect`, `reason` says why (`missing`, or `missing; no raw row` when `primary_table` has no such path). A `corrupted` row keeps its reason.
- `checked_at` is the time the read started. `detected_by` stays.
- Not read, and left as they are: paths on a mount that does not answer (probed first), `/mnt/bc060`, and header-only `.hdr` rows. Their pixels are in the legacy archive and robo43 cannot process them.

### Reprocessing requests
Only a manifest created after the one that raised a request closes it. It does so in its load transaction. `--dry-run` lists what it would close.

| Kind | `done` when the manifest delivers |
|---|---|
| frame | a verified product of the same frame (same `rawpath` or `raw_id`), or a verified catalogue for a request raised by a catalogue |
| master | a verified master with the same uuid; or it lists the uuid under `superseded` and the master named in `superseded_by` is verified |
| sequence | a verified product with the same uuid, or with the same night and file name (1.9.1); or the one named in `superseded_by` |

A master is replaced only when `superseded` says so. Same `cal_type`, night and configuration is not enough: a night has several darks, and robo43 lists every master whose place another takes (§6.12).

`cancelled`, with the cause appended to `reason`:
- the raw frame is `corrupted`, or `primary_table` no longer has its path (`--check-raw`, sweep);
- a later manifest lists the frame `failed` as unreadable and `raw_problem` then holds it (load);
- a catalogue request: the catalogue is replaced and the new product has none (load);
- a master or sequence request: the replacement is itself bad and has its own request (load);
- a sequence request: the sequence is replaced and no sequence of its name is listed (load).

robo43 never does these again, or only through the newer request.

A request cancelled for its raw frame returns to `pending` when the frame can be used again: `cleared`, or back in `primary_table`. A request whose frame is cleared without having been cancelled just stays `pending`. A sequence request is cancelled when an input frame is `corrupted`. Master requests are not: robo43 builds the master without the bad frame.

### is_current and supersede
Frame identity is `rawpath`. P = `product.uuid`, C = `current_product_uuid`.

| Case | Action |
|---|---|
| P = C, not null | Upsert row P; all other rows of the frame false; P true |
| Failed attempt, C not null and different from P | Insert the failed row with `is_current=false`; C stays true. If C was never loaded, record an issue |
| C null | Insert the failed row as current; others false |

- **Order guard:** a manifest older than the current row's `manifest_created` never changes `is_current`, never overwrites a row and loads no sources.
- **Same `PRODUUID` again** (in-place stage or re-listing): update the row in place, keeping `id`. Replace the sources only if `CATUUID` changed.
- **`superseded[]`:** set `is_current=false` and `file_state` from the entry. For `superseded` (v1.8), check the entry's `sha256` against the file at `moved_to` and repoint the path there; a missing file or a mismatch is a bad file (section 5). `deleted` and `kept` leave the path as it was. Any other state is stored as given and listed in `issues`. Unknown uuids are ignored (a replaced file with no readable uuid sits under `superseded/unknown-<sha16>/` and is reported by robo43 in `warnings`).
- **Sources:** kept for current catalogues and for catalogues in a release. A superseded catalogue that is in no release has its sources deleted (the `processed_catalog` row remains with `sources_loaded=false`). A frozen catalogue keeps its sources for good. Skip COPY for a product that a later pending manifest supersedes.
- **Frozen rows:** an in-place re-stage (same `PRODUUID`) of a frozen product inserts a new `processed_table` row with the same `PRODUUID` and moves `is_current` to it; the frozen row and its catalogue stay as released. Two releases can freeze two files of one `PRODUUID`; a listing then takes the frozen row of the listed sha256. A `superseded` entry with `moved_to` does not repoint a frozen row of another sha256.
- **Sequences:** same logic with `uuid` / `current_uuid`. Masters and sequences re-listed by every manifest are upserted by uuid.

### Mapping to raw rows
1. Candidates: `primary_table` rows with `"FILENAME" = rawfile` and `INSTRUME` equal (case-insensitive). Query them in one batch, since `FILENAME` is no longer indexed.
2. Prefer `raw_path = rawpath`. Otherwise take the only candidate whose night (folder, else `DATE-OBS` - 12 h) equals the manifest night.
3. None or ambiguous: `raw_id` NULL, recorded in `issues`; the load still succeeds.
4. `--resolve` runs at the end of every load and sweep and fills NULL `raw_id` in frames, master inputs and pol frames. Master inputs are searched within `source_nights`.
5. A frozen frame row without `raw_id` (a raw re-sync removed its raw row) is filled only when a raw row has its recorded `rawpath` as `raw_path`, with the same `FILENAME` and `INSTRUME`. `raw_path` is unique, so there is at most one. A match by night is not enough. Nothing else of the row changes. `raw_id` is a link, not released content.

A NULL `raw_id` means robo43 does not see that frame as done through the table.

### not_archived
No interaction. It records raw files that were not ingested; loader failures live in `processed_load`.

## 6. Volume, partitioning, bulk load

**Inputs**
- dev T80S `OBJECT` frames per night (82 nights): median 43.5, mean 48, max 90. dev may hold only a subset.
- Sources per frame: 118k mean and 164k max in the 103 frames already in dev (aperture catalogue). The full-frame figure given is 290k.
- A S/N cut does not help: one checked catalogue has 103,712 of 103,876 sources at S/N >= 10.
- Bytes per row: about 300 heap plus 60 index, **360 B (computed, not measured)**.
- Nights per year (200 or 250) is my assumption.

| Scenario | Frames x nights x sources | Rows per year | Size per year |
|---|---|---|---|
| typical | 48 x 200 x 120k | 1.2e9 | about 0.4 TB |
| high | 90 x 250 x 150k | 3.4e9 | about 1.2 TB |
| upper | 90 x 250 x 290k | 6.5e9 | about 2.3 TB |

- Typical night: 5.8e6 rows, about 2 GB. Typical monthly partition: about 1e8 rows, 35 GB.
- The free space on `/` holds about 3.5e8 rows, roughly 60 typical nights, with nothing left for anything else.
- All other tables: under 1 GB per year.
- **Storage (decided):** tablespace `lnapgdb_proc` on `/ssdsto1` (local ext4, `/dev/sda1`, 970 GB free and shared with other data), for `processed_source` partitions and their indexes; the small tables stay in `pg_default`. It lasts about two typical years. NFS is not suitable. One-off superuser steps, run by the user:
  1. `install -d -o postgres -g postgres -m 700 /ssdsto1/pgdata/lnapgdb_proc`
  2. A drop-in for `postgresql@17-main` with `RequiresMountsFor=/ssdsto1/pgdata`, so PostgreSQL never starts without the disk.
  3. As `postgres`: `CREATE TABLESPACE lnapgdb_proc OWNER mypguser LOCATION '/ssdsto1/pgdata/lnapgdb_proc';`
- **Move to bigger storage (planned):** create a tablespace on the new disk and point new partitions at it (a setting of the loader), then move old partitions one by one with `ALTER TABLE ... SET TABLESPACE` in quiet hours (each move rewrites the partition under an exclusive lock on it only). A whole-tablespace move is faster: stop PostgreSQL, copy the directory, repoint the `pg_tblspc/<oid>` symlink, start; downtime is the copy time. Monthly partitions keep each move small. Trigger: less than 20 % free on the filesystem of the source tablespace, checked by the sweep (it warns).
- **Bulk load:** psycopg2 `copy_expert` (`COPY ... FROM STDIN`, CSV), one buffer per frame, inside the manifest transaction, with native byte order.
- **Server settings** (superuser): raise `max_wal_size` from 1 GB to 8 GB (`ALTER SYSTEM SET max_wal_size = '8GB'; SELECT pg_reload_conf();`). WAL stays on `/`; 8 GB fits the 126 GB free there.
- **Backups:** dumps should exclude source partition data; it can be reloaded from the files. Reloading needs a forced-reload option, to be added with that procedure.
- Measure load rate and bytes per row in phase 4 before choosing the final storage.

## 7. Creation and migration in dev
1. `create_all` cannot alter or replace the legacy tables. `--create-tables` must inspect first and refuse if any same-named table lacks the expected columns.
2. The seven old robo43 tables were dropped on 2026-12-29 (section 0). robo43 is asking its user to retire `db init` / `db ingest`, which created them; until then those commands must not run against dev.
3. Create the tables, then `REVOKE ALL` on them from `wuilna_ro` and `wuilna_sql`.
4. Grant SELECT on `processed_table` and `processed_load` to robo43's DB role if it is not the owner.
5. Later changes: explicit idempotent `ALTER` steps in `processed_model.py`, in the style of `sync_schema`.
6. `cyc` and `prod` were not inspected; the same commands apply with `-s` when wanted.

## 8. Archive views, web, releases
- **Exposure (decided):** none for now, in dev. Exposure is planned as part of the move to prod. Starting proposal for that plan: `archive.processed_table` and `archive.processed_catalog` for current products, joined to `primary_table` under `archive.is_released` (18-month embargo), without paths or internal ids, plus a bounded cone-search function over sources; no raw SQL console access to `processed_source`.
- **Releases (decided):** a release is a frozen, named set of products.
  - `--release NAME --select KEY=VALUE[,VALUE] ...` creates a release, or adds to one that is not frozen. `NAME` is `[a-z][a-z0-9_]{0,39}`. `--description TEXT` sets its text. `--dry-run` shows the counts.
  - Keys: `night` (`YYYYMMDD` or a range `YYYYMMDD-YYYYMMDD`), `instrument`, `programme` (`PROPID` of the raw row), `telescope` (`TELESCOP` of the raw row). Values of one key are alternatives. Different keys must all match. A frame without a raw row matches `night` and `instrument` only. A sequence matches `programme` and `telescope` when all its input frames that have a raw row match, and one at least.
  - Members are the current products with a file, their current catalogues with sources, and the current sequence products with rows. A product without a catalogue is a member without one. A bad, missing or deleted file is left out and counted. Failed attempts and masters are not members.
  - Selecting again takes the newer version: it replaces the member of the same raw path (frames) or night and name (sequences), and the member's catalogue. A member that nothing newer replaces stays.
  - `--freeze NAME` checks that the release is complete: every product, catalogue and sequence file is on disk with its recorded sha256; every released catalogue has `n_sources` rows in `processed_source`; every frame and every input frame of a sequence has a `raw_id`. Else it lists the problems and changes nothing. `--allow-unlinked` accepts NULL `raw_id` only. There is no `--force`. Stamps and masters are not checked.
  - Files are read outside the transaction. The transaction takes the night locks of the loader, checks that the members are unchanged, sets `frozen` on the product and catalogue rows and `frozen_at`, and creates the views. A frozen release never changes and cannot be dropped.
  - Views, made at freeze: `release_<name>_frames` (the product rows with their catalogue's columns), `release_<name>_sources` (sources through `cat_uuid`), and `release_<name>_sequences` when it has sequences. `is_current` and `current_uuid` are left out. File paths, `file_state` and `raw_id` show where things are now.
  - The sources view joins `night` and names the nights of its catalogues, so only their partitions are read.
  - The views are owned by the loader's role. All privileges are revoked from `wuilna_ro` and `wuilna_sql` in the freeze transaction: `dev` grants SELECT on new views to `wuilna_ro` by default. Exposure is phase 9.
  - `--drop-release NAME` removes a release that is not frozen. A superseded catalogue or sequence that was kept only for it loses its sources or rows (user decision 4). `--releases` lists the releases.
  - `processed_pinned` lists the members of every release, frozen or not. A superseded catalogue in any release keeps its sources, and a sequence keeps its rows (section 5).
  - The files must stay too: request R3 below covers in-place stages, which overwrite `_cat.fits` and rewrite `_proc.fits`.
  - `processed_load.kind` and `manifest_schema` dispatch stay as hooks for a robo43 release format, if one comes.

## 9. Test plan (synthetic data only)
- **Fixtures:** a builder writing a night tree in `tmp_path`: tiny `_cat.fits` and `_pol.fits` made with astropy, dummy product and master files, manifests with real sha256.
- **Unit (no database; the existing socket guard, plus patching `make_engine`):**
  - parsing and schema refusal
  - verification: ok, mismatch, missing, superseded fallback, stale entry
  - manifest ordering
  - `is_current` table, order guard
  - raw mapping: exact, legacy night, ambiguous, none
  - NaN and -1 to NULL, byte order
  - `failflag` with bit 31
- **Integration (opt-in, scratch schema on the real server, skipped by default):**
  - DDL and partitions
  - load twice is a no-op
  - reprocess, failed reprocess, same-`PRODUUID` rerun
  - rejection and rollback, then retry
  - two concurrent loaders
  - raw deleted then resolved
  - robo43's `--unprocessed` query returns the expected frames
  - contract 5a round trip from DB values within 1e-5 mag
  - pol `q`/`u` recomputed from `polpos`
- **Contract check:** one manifest generated by robo43's `build_manifest` on a synthetic night, stored as a fixture.

## 10. Phases
0. Done: user answers (2026-12-29, section 11); R1–R2 resolved in contract v1.6.1; old tables dropped. R3–R4 accepted; contract v1.7 final text pending; tablespace and `max_wal_size` by the user (section 6).
1. Done 2026-12-30: `processed_model.py` (16 tables), `load_processed.py --create-tables`, 60 unit tests; created in dev (owner mypguser, no grants to `wuilna_ro`/`wuilna_sql`); robo43 told. Implementation notes:
   - `processed_pinned` also lists polarimetry sequences of any release (sequence uuid as `produuid`, `cat_uuid` NULL).
   - `file_state` is on `processed_table`, `processed_catalog`, `processed_master` and `processed_polseq`; `processed_polseq` has the v1.7 provenance columns.
   - `processed_polseq` has no `frozen` column yet: decide in phase 8 (decided: none).
   - The `processed_reproc` pending index is `NULLS NOT DISTINCT`; the polseq "file name" index is an expression on `path` (on the column `name` since 1.9.1).
   - Release tables have no `ON DELETE`: released rows cannot be deleted.
   - `model.py --reset-db` on a schema with these tables now fails when it drops `primary_table` (the `raw_id` foreign keys); drop the processed tables first if a reset is ever wanted. Release views depend on those tables: drop them before, or drop with `CASCADE`.
   - Phase 4 partitions get dev's default grant to `wuilna_ro` and need their own REVOKE.
   - `--create-tables` does nothing when everything exists: later changes need explicit migration steps.
   - Migration of phase 5 (2026-12-31), needed once by a schema created before it (dev), before any sequence is loaded there:
     ```sql
     BEGIN;
     ALTER TABLE dev.processed_polseq ADD COLUMN IF NOT EXISTS attempt_no integer;
     DROP INDEX IF EXISTS dev.uq_processed_polseq_attempt;
     CREATE UNIQUE INDEX uq_processed_polseq_attempt ON dev.processed_polseq
         (manifest_uuid, object, filter, channel, positions, attempt_no)
         NULLS NOT DISTINCT WHERE uuid IS NULL;
     COMMIT;
     ```
2. Done 2026-12-30: reader, file verification, raw mapping and `--dry-run` in `load_processed.py`, 72 unit tests (`tests/test_load_processed.py`); dry run tried read-only against dev with a synthetic manifest. Implementation notes:
   - `--dry-run` takes a manifest or a night directory; `--allow-test` accepts an unfrozen manifest in `dev` only; `-s` is only for a null `source_schema` (a conflicting one is exit 2).
   - Queries run in `SET TRANSACTION READ ONLY` transactions that are rolled back; files are hashed outside them. Absent processed tables count as empty.
   - A manifest with a later one in its night directory is older: its entries that fail verification are skipped as stale (section 12, which replaces the "same path" wording of section 5, Preflight step 5). A stale product skips the whole frame entry.
   - Files are judged one by one: a catalogue that verifies is kept even when its product is a bad file.
   - A `cleared` `raw_problem` row counts as a good raw frame. Without a manifest `instrume`, only an exact `raw_path` maps a frame.
   - Wrong JSON types of a top-level section are a structural fault; one unusable entry is listed under `bad_entries` in the issues.
   - Not in the dry run: raw mapping of master inputs and pol frames (`--resolve`, phase 3), closing of pending reprocessing requests (phase 7).
   - Open for phase 3: the manifest may give no `config_hash` or `instrume` (both NOT NULL in `processed_table`); a `superseded` entry can point at a frozen row, which section 8 says is never updated.
3. Done 2026-12-30: the writer in `load_processed.py` (load, masters and inputs, frames, `superseded`, `raw_problem`, reprocessing requests, raw resolution), `--resolve`, `--status`; unit tests and 25 opt-in PostgreSQL tests in a throwaway schema (`LNAPGDB_PG_TESTS=1`, `tests/test_load_processed_pg.py`). Not yet run on a real robo43 manifest. Implementation notes:
   - A night directory and its `manifest.json` both load every unloaded manifest of the night; any other file is loaded alone. `--dry-run` of a `manifest.json` still plans that one file.
   - `config_hash`: `metrics.PIPECFG`, else `pipeline.config_hash`, else the `PIPECFG` card of a verified product. `instrume`: the manifest's, else the mapped raw row's, else the product header's. A frame still missing either is a bad entry: no row.
   - `NBADCOL` is read from the product header: robo43 does not put it in `metrics`.
   - A bad derivative whose raw frame is unmapped gets no `processed_reproc` row (robo43 would skip it). Bad masters and sequences are always queued, sequences too, although their rows come in phase 5.
   - `raw_problem.raw_path` and a frame request's `rawpath` are the mapped raw row's `raw_path`, which robo43 selects by. An older manifest does not mark a frame that has a newer current row. A `cleared` row is suspected again unless `checked_at` is later than the manifest.
   - A bad product or master is stored with the listed path and `file_state` NULL; one found under `superseded/<uuid>/` with `superseded`. A master's first row is kept; only a `file_state` NULL is healed by a later verified listing.
   - A master that a later manifest of the night supersedes is inserted with `is_current = false`.
   - A `superseded` entry changes only `is_current`, `file_state` and the path, so it may apply to a frozen row. A `deleted` pinned file is listed under `pinned_deleted`. A product row newer than the manifest is left alone.
   - `--resolve` never touches a frozen row (phase 8 changed this: section 5, "Mapping to raw rows", item 5). Requests and `raw_problem` rows, which have no file name, are linked by path, else through the frame row.
   - `n_frames`, `n_masters`, `n_sequences` count what the manifest lists; `n_sources` stays NULL until phase 4.
   - A failure other than a structural fault exits 2 and still records `rejected`. A loaded manifest is a no-op even if it was loaded with `--allow-test` and the flag is absent now.
   - Phases 4 and 5: catalogues and sequences are verified but not written, and `superseded` entries of those kinds change nothing. A manifest loaded now is not loaded again, so its catalogues and sequences need a backfill (or the dev rows must be deleted and reloaded).
4. Catalogues, partitions, COPY.
   - Code done 2026-12-30: `catalog_reader.py`, the writer in `load_processed.py`, unit tests and opt-in PostgreSQL tests (throwaway schema, real `lnapgdb_proc` tablespace). Implementation notes:
     - Each catalogue is read once. The same bytes are hashed and parsed. Its sources wait as one CSV file per catalogue under `TMPDIR` until the COPY, so only one catalogue is in memory. The files take about 0.6 kB per source (about 4 GB for a typical night).
     - A load (not `--dry-run`) refuses to start, exit 2, when the spool directory is on the filesystem of `/` or is held in memory (tmpfs: `/tmp` here), so `TMPDIR` must name a directory on a data disk.
     - The spool directories (`load_processed_<pid>_*`) are removed after each manifest and on every exit path, SIGTERM and SIGHUP included. Those of a killed loader (SIGKILL, OOM) stay; the phase 6 sweep cleans them.
     - `NUMBER`, `RA_deg` and `DEC_deg` are required. Without them, or with repeated `NUMBER`, the catalogue is a bad file and gets a reprocessing request. A missing optional column is NULL, listed once per catalogue under `missing_columns`. NaN, infinity, a Gaia id of -1 and a value the column cannot hold are NULL too, with no issue.
     - A missing partition is made in its own short transaction, with its indexes (`default_tablespace`, set for that transaction) and its own REVOKE. A rollback leaves the empty partition.
     - `processed_catalog.is_current` is per product row. A new current catalogue of a `PRODUUID` retires the others and deletes their sources, unless they are frozen or in a release.
     - A `superseded` entry deletes the sources of its catalogue unless it is frozen or in a release, whatever its `file_state` (deleted, moved or unknown): user decision 4. The row stays with `sources_loaded = false`; `file_state` and the path change as in phase 3. This widens the section 12 line that names `deleted` only.
     - An older manifest, or a product or catalogue that a later manifest of the night supersedes, gets a catalogue row with `is_current = false` and `sources_loaded = false`.
     - A known catalogue with `sources_loaded = false` that is listed again (not older, not superseded, not frozen) gets its sources.
     - A bad new catalogue does not touch the sources of the old one.
     - `processed_load.n_sources` is what that manifest copied; `--status` shows it.
     - No backfill: dev had no loads. A reload procedure is still owed (section 6, Backups): a loaded manifest is a no-op, so dropped source partitions cannot be refilled yet.
   - Real-night measurement pending (load rate and bytes per row, inside a systemd unit). Synthetic only so far: 4 catalogues of 120k sources gave 429 B per row with indexes (316 B heap) and about 54,000 rows per second.
5. Done 2026-12-31: polarimetry: `pol_reader.py`, the writer in `load_processed.py`, unit tests and opt-in PostgreSQL tests (throwaway schema). Synthetic products and one made by robo43's writer; no delivered product yet. Implementation notes:
   - Each product is read once. The same bytes are hashed and parsed. `POLSRC`, `POLAPER` and `POLPOS` go by COPY and `POLFRAME` by INSERT. Their columns stay in memory: a sequence has pairs x 10 apertures x frames rows in `POLPOS` (some thousands in the fields seen, about 1.6e5 for 1000 pairs).
   - All four tables and the key columns (`id`, `aper_px`, `frame`) are required. Without them, or with repeated keys, the file is bad. Any other missing column is NULL and listed under `missing_pol_columns`.
   - A bad file gives a row from the manifest only and a `sequence` request. It is queued also when input frames are unmapped, as a sequence has no single raw frame. A bad entry without a uuid gets no request. A bad listing of a loaded sequence keeps its rows and header columns.
   - `POLFRAME.rawfile` is mapped as in section 5, with the sequence's `instrume` and no raw path. Unmapped frames are listed under `unmapped_polframes`; `--resolve` fills them later.
   - `config_hash`, `polcfg`, `git_sha` and `instpsha` come from the entry's `metrics`, else the header. An attempt without a file has no header: `config_hash` stays NULL.
   - A product is the next version of those of its night with the same file name. When it becomes current they are current no more and lose their rows, unless they are in a release. A `superseded` entry does the same, whatever its `file_state`.
   - An attempt without a file names no file and no frame (contract section 2.3), so repeats of a sequence with the same `object`, `filter`, `channel` and `positions` cannot be told apart. Each gets its own row, numbered in `attempt_no` in manifest order. The number is not an identity across manifests.
   - A later manifest that lists an entry with those four values, attempt or product, retires all the earlier attempts that have them. A run of one repeat therefore also retires the attempt of another. To fix this robo43 would have to give the attempt's product file name in its entry. Contract 1.9.1 gives it (section 12d); the limit remains for older manifests only.
   - There is no `frozen` column: membership of any release is the guard. A released sequence with rows changes only `is_current` (and, by a `superseded` entry, `file_state` and the path). Phase 8 decides whether to add the column.
   - A listed sequence gets its rows when it has none or its sha256 changed. An older manifest, or a product that a later manifest of the night supersedes, gets no rows.
6. Done 2026-12-31: `deploy/bin/load-processed`, `--sweep`, `deploy/systemd/lnapgdb-load-processed-sweep.{service,timer}`, `processed.output_roots`; unit tests (`tests/test_load_processed_sweep.py`, stub `systemd-run`) and opt-in PostgreSQL tests; the wrapper tried once on dev with `--status`. Still to do by the user: `LNAPGDB_PROCESSED_ROOT` in `env.sh`, install the timer, set robo43 `loader_command` (README). Implementation notes:
   - The wrapper reads `env.sh` inside the unit (`--in-unit`), so no credential shows in the unit's properties, and sets `TMPDIR` after it, as `env.sh` sets its own. The sweep service calls that inner part directly: it is a unit already.
   - It exits 2 when the user systemd instance does not answer. Else the status is the one `systemd-run` reports; what it is for a loader killed for memory has not been tried.
   - Stopping the caller (robo43) does not stop the loader's unit.
   - The sweep looks one or two levels down for `YYYYMMDD` directories. A night already loaded is not reported. Its `--resolve` runs on every schema of `processed.schemas`, or on that of `-s`.
   - A root or directory that cannot be listed is skipped and gives exit 2, also an output root that does not exist yet. A dead hard mount is noticed by a probe in a subprocess (10 s); one that dies during the sweep is left to the unit's time limit.
   - Stale spools: those in `TMPDIR` older than 1 h whose process is gone.
   - The free space is that of the source tablespace (`pg_tablespace_location`; the server is this machine), else that of the spool directory.
   - The raw resolution of a load takes only the rows of its night: frames, sequences' `POLFRAME` and requests by `night`; master inputs and `raw_problem` rows by the night of the manifest that wrote them. `--resolve` stays schema-wide; one that runs while a night loads could still deadlock with it, and is then reported.
   - Known limit: robo43 replaces `manifest.json` at the end of a delivery. A sweep during a re-delivery of a night whose previous manifest was never loaded would take the replaced files for bad ones; the load of the new manifest closes those requests.
7. Done 2026-12-31: `--check-raw` (`load_processed.py`, `raw_check.py`), the lifecycle of the reprocessing requests, `--status` and `--dry-run` for them; unit tests (`tests/test_load_processed_raw.py`, synthetic files) and opt-in PostgreSQL tests (throwaway schema). No schema change and no migration. The reader was tried read-only on real raw files (T80S `.fits.fz`, SOAR, BC060, ZE060): about 1-2 s and at most 340 MB per file. No request from a real delivery yet. Implementation notes:
   - The sweep runs `--check-raw` after `--resolve`, at most 50 files (`--limit` changes it). A raw frame that is not reachable or not good does not fail the sweep. A database error does.
   - A wrong `CHECKSUM` alone makes a frame `corrupted`, also when the header was edited and the pixels are good.
   - A file that astropy reads and robo43 does not is `cleared`, and `suspect` again after the next run of robo43 that fails on it.
   - A process stuck on a dead hard mount cannot be killed. The loader does not wait for it.
   - A multi-extension file cut exactly between two HDUs is not detected.
   - A bad file of a superseded (pinned) version queues a request that robo43 skips. It stays `pending` until a later delivery of that frame.
   - A sequence whose file was never verified has no `POLFRAME` rows, so a corrupted input does not cancel its request. It stays `pending`; robo43 skips it.
8. Done 2026-12-31: releases (section 8): `--release`, `--freeze`, `--drop-release`, `--releases`, release views, frozen rows. `load_processed.py`, `processed_model.py`, unit tests (`tests/test_load_processed_releases.py`) and opt-in PostgreSQL tests (throwaway schema). No schema change and no migration. No release made in dev; no real delivery yet. Implementation notes:
   - Release commands that write need `-s`. A refused freeze exits 2.
   - A release command locks the release row, then the nights, as the loader locks its night.
   - `--resolve` now links a frozen row by its raw path (section 5). Pol frames and master inputs of released products are linked as before: they have no raw path.
   - A frozen release keeps NULL `raw_id` members only with `--allow-unlinked`. Exposure (phase 9) must expect them.
   - A release that cannot be frozen for a lost file must be dropped and made again without its night.
   - Counting the sources at freeze reads every released catalogue's rows in the index; not measured at full volume. Sources view on 2.4e6 synthetic rows in 12 partitions, 6 catalogues released in 3: 41 ms for all, 5-7 ms for one catalogue, frame or night.
9. At the move to prod: plan exposure (section 8).

**v1.9 support: done 2026-12-31** (section 12c). `processed_model.py` (17 tables), `load_processed.py`, unit tests and opt-in PostgreSQL tests (throwaway schema). Tried with manifests made by robo43's manifest and delivery writers on synthetic frames; no real night yet.
   - `--create-tables` does nothing when the tables exist, and it refuses while columns are missing. A schema of before 1.9 (dev) needs the migration below before the new loader is used on it, also with `--dry-run`.
   - The DDL gives the same columns, indexes, constraints, view and privileges as a fresh create (checked on two throwaway schemas). It can be run again. `processed_pinned` does not change.
   - Migration of dev:
     ```sql
     BEGIN;
     CREATE TABLE IF NOT EXISTS dev.processed_pipeline (
         pipeline_id integer GENERATED BY DEFAULT AS IDENTITY,
         pipename text,
         pipemode text,
         pipever text,
         pipegit text,
         pipetag text,
         pipecfg text,
         polcfg text,
         instpsha text,
         config_snapshot text,
         polarimetry_config_snapshot text,
         profile_snapshot text,
         first_manifest_uuid uuid,
         first_seen_at timestamp with time zone,
         PRIMARY KEY (pipeline_id)
     );
     CREATE UNIQUE INDEX IF NOT EXISTS uq_processed_pipeline_identity
         ON dev.processed_pipeline (pipename, pipemode, pipever, pipegit, pipetag,
                                    pipecfg, polcfg, instpsha) NULLS NOT DISTINCT;
     REVOKE ALL ON TABLE dev.processed_pipeline FROM wuilna_ro, wuilna_sql;

     ALTER TABLE dev.processed_table
         ADD COLUMN IF NOT EXISTS pipeline_id integer
             REFERENCES dev.processed_pipeline (pipeline_id) ON DELETE RESTRICT,
         ADD COLUMN IF NOT EXISTS thumb_path text,
         ADD COLUMN IF NOT EXISTS thumb_sha256 text,
         ADD COLUMN IF NOT EXISTS thumb_width integer,
         ADD COLUMN IF NOT EXISTS thumb_height integer,
         ADD COLUMN IF NOT EXISTS preview_path text,
         ADD COLUMN IF NOT EXISTS preview_sha256 text,
         ADD COLUMN IF NOT EXISTS preview_width integer,
         ADD COLUMN IF NOT EXISTS preview_height integer,
         ADD COLUMN IF NOT EXISTS stamp_stretch text,
         ADD COLUMN IF NOT EXISTS stamp_orientation text,
         ADD COLUMN IF NOT EXISTS stamp_file_state text;
     ALTER TABLE dev.processed_catalog
         ADD COLUMN IF NOT EXISTS pipeline_id integer
             REFERENCES dev.processed_pipeline (pipeline_id) ON DELETE RESTRICT;
     ALTER TABLE dev.processed_master
         ADD COLUMN IF NOT EXISTS pipeline_id integer
             REFERENCES dev.processed_pipeline (pipeline_id) ON DELETE RESTRICT;
     ALTER TABLE dev.processed_polseq
         ADD COLUMN IF NOT EXISTS pipeline_id integer
             REFERENCES dev.processed_pipeline (pipeline_id) ON DELETE RESTRICT;

     CREATE INDEX IF NOT EXISTS ix_processed_table_pipeline_id
         ON dev.processed_table (pipeline_id);
     CREATE INDEX IF NOT EXISTS ix_processed_catalog_pipeline_id
         ON dev.processed_catalog (pipeline_id);
     CREATE INDEX IF NOT EXISTS ix_processed_master_pipeline_id
         ON dev.processed_master (pipeline_id);
     CREATE INDEX IF NOT EXISTS ix_processed_polseq_pipeline_id
         ON dev.processed_polseq (pipeline_id);
     COMMIT;
     ```

**Contract 1.9.1 support: done 2026-12-31** (section 12d). `processed_model.py`, `load_processed.py`, unit tests and opt-in PostgreSQL tests (throwaway schema).
   - A schema made before 1.9.1 (dev) needs the migration below, after that of 1.9. The loader refuses to run while `name` is missing.
   - The DDL gives the same columns, indexes and constraints as a fresh create (checked on two throwaway schemas). It can be run again. The `UPDATE` changes nothing on an empty table.
   - Migration of dev:
     ```sql
     BEGIN;
     ALTER TABLE dev.processed_polseq ADD COLUMN IF NOT EXISTS name text;
     UPDATE dev.processed_polseq SET name = regexp_replace(path, '^.*/', '')
         WHERE name IS NULL AND path IS NOT NULL;
     DROP INDEX IF EXISTS dev.uq_processed_polseq_current;
     CREATE UNIQUE INDEX uq_processed_polseq_current
         ON dev.processed_polseq (night, name)
         WHERE is_current AND path IS NOT NULL;
     CREATE UNIQUE INDEX IF NOT EXISTS uq_processed_polseq_attempt_name
         ON dev.processed_polseq (manifest_uuid, name)
         WHERE uuid IS NULL AND name IS NOT NULL;
     DROP INDEX IF EXISTS dev.uq_processed_polseq_attempt;
     CREATE UNIQUE INDEX uq_processed_polseq_attempt ON dev.processed_polseq
         (manifest_uuid, object, filter, channel, positions, attempt_no)
         NULLS NOT DISTINCT WHERE uuid IS NULL AND name IS NULL;
     COMMIT;
     ```

## 11. User decisions (2026-12-29)
1. **Source storage:** tablespace on `/ssdsto1`; plan the move to bigger storage (section 6).
2. **Old robo43 tables in dev:** drop them (done the same day).
3. **Web exposure:** none for now; plan exposure when going to prod.
4. **Superseded catalogues:** delete their sources unless the catalogue is part of a release; a release is frozen and its catalogues are preserved in its view (sections 5, 8).
5. **Derivable magnitudes and errors:** left out of `processed_source`.
6. **Bad files:** a bad raw frame drops out of the processing list and is marked corrupted in the DB; a bad derivative of a good raw frame is queued for reprocessing (section 5, "Bad files").

## Requests to robo43 R3–R4 (accepted 2026-12-29; land after v1.7 is merged)
- **R3. Reprocess queue and pinned products.** (a) `db run` also selects the `pending` rows of `<schema>.processed_reproc` (frames by `rawpath`; masters and sequences by `uuid` and night) and reprocesses them. (b) A product in a frozen release (`processed_table.frozen`, or a view `processed_pinned(produuid, cat_uuid)`) is never re-staged in place: either robo43 refuses, or it treats the re-stage as a reduce re-run (new `PRODUUID`, old files under `superseded/`). Alternative if (b) is costly: in-place stages always keep the previous `_cat.fits` under `superseded/<old CATUUID>/`.
- **R4. Corrupt raw frames.** `db run` excludes raw rows whose `raw_path` is in `<schema>.raw_problem` with status `suspect` or `corrupted`.

## 12. robo43 answer and contract v1.7 (merged 2026-12-29, robo43 main ff3b64a)
- **R3a accepted:** `db run` gets an option to select `pending` `processed_reproc` rows and reprocess them from raw. robo43 only reads the table; the loader closes requests.
- **R3b accepted as "keep pinned files":** robo43 reads the view `<schema>.processed_pinned(produuid, cat_uuid)`. When a re-run replaces a pinned version, its archived files move to `<archive>/<instrument>/<night>/superseded/<uuid>/` and the manifest lists them as `superseded`; unpinned old versions are deleted. `processed_pinned` lists every member of any release, frozen or not, since a deletion cannot be undone.
- **R4 accepted:** `db run` excludes `raw_problem` rows with status `suspect` or `corrupted` and logs the count; `cleared` rows are selected again.
- robo43 `db init` / `db ingest` will be removed.
- **v1.7 changes for the loader:**
  - Processing runs in a staging area; delivery writes `_proc.fits` to an archive root as `.fits.fz` (science RICE q=16, subtractive dither 2, fixed seed; integer extensions and masters lossless). `_cat.fits` and `_pol.fits` stay uncompressed. Every file has fresh `CHECKSUM`/`DATASUM`; the manifest lists the final paths and sha256s. This replaces R2's "no .fz". The loader reads `.fz` headers with astropy (`CompImageHDU`) and verifies sha256 of the file as delivered.
  - A delivered file is never modified. A re-run after delivery starts from raw and always gives a new `PRODUUID` (`PRODSUPR` = old). Same-`PRODUUID` in-place updates (R1) therefore no longer reach the loader after delivery; the in-place path stays only as a guard.
  - A manifest with `"frozen": false` (delivery not from a committed, pushed robo43 commit) is a structural fault and is rejected.
  - Per product: store `PIPEGIT`, `PIPECFG`, `INSTPSHA` and the config and profile snapshot paths (section 3).
  - A re-run that would lose a zero point or an astrometric solution is not delivered unless forced; no loader impact.
- **Final v1.7 details:**
  - Manifest keys `frozen`, `delivery {tag, staging_dir}` (store both in `processed_load`), `superseded [{uuid, kind, path, sha256, superseded_by, file_state}]`, `refused [{rawfile, rawpath, current_product_uuid, lost, staged}]`.
  - `superseded` lists every old version the delivery replaces: the loader sets `is_current=false`, `file_state` from the entry, and deletes the sources of a catalogue whose file is `deleted` and that is in no release.
  - Replaced masters are listed with `file_state` `kept` (other products name them; masters are never removed). Agreed with robo43 on 2026-12-29; the master row stays, with `is_current=false`.
  - `refused`: frames held back because the new version lost its catalogue, zero point or astrometry. They are not in `frames`; the loader changes nothing for them and records them in `processed_load.issues`.
  - Frame `product` gains `config` and `profile` (snapshot paths); sequences gain `config`, `polarimetry_config`, `profile`; a catalogue takes its frame product's.
  - Masters are archived as lossless `<name>.<sha8>.fits.fz`; product `BIASFIL`/`FLATFIL`/`MASKFIL`/`DARKFIL` and their `*SHA` cards name that file exactly. Cold-pixel maps are archived but not listed.
  - An older manifest's entry whose file is gone or whose sha256 no longer matches is out of date and is skipped (contract §1). Only an entry of the newest manifest of the night that fails verification is a bad file (section 5).
  - Without `delivery.archive_root` a manifest has no `frozen` key and is not a delivery: refused like `frozen: false`. A `--allow-test` loader option may accept both, for dev tests only.

## 12b. Contract v1.8 (merged 2026-12-30, robo43 main 6609e82)
- Implements R3a (`robo43 db run --reprocess-queue`), R3b and R4, and removes robo43 `db init`, `db ingest`, its table models and `--reduced-schema`. robo43 writes no lnapgdb table.
- **R3a:** robo43 reads pending `processed_reproc` rows for the schema and `--instrume` (columns `id kind rawpath raw_id uuid night instrume requested_at status`, all present). A request is skipped if its raw frame is not in the raw tables, is missing on disk or is in `raw_problem`, or if a manifest already lists its uuid as superseded and the loader has not loaded it yet. robo43 never updates the row; the loader closes it when a later manifest delivers a verified file. A rebuilt master gets a new `PRODUUID` and the old one is listed as `kept`.
- **R3b:** before deleting a replaced file robo43 reads `processed_pinned` in every `source_schema` the night's manifests name; a uuid in either column means the file is moved to `<night>/superseded/<uuid>/<name>`, sha256-verified, never deleted. If the view cannot be read, every replaced file is moved and a `warnings` entry is added (fail closed).
- **R4:** `raw_problem` rows with status `suspect` or `corrupted` are left out of `db list`, `db run` and the masters `db run` builds; `cleared` rows are used. A missing `raw_problem` table only warns; a missing `processed_reproc` table is an error.
- **Loader changes:**
  - `superseded[].file_state` may be `superseded`, which carries `moved_to` (the file's present path; `sha256` describes it there; `path` stays the old location). Only that state carries `moved_to`. More states may come (section 3, no CHECK).
  - Optional top-level `warnings` (list of strings), absent unless robo43 has something to report. The loader stores it in `processed_load.issues` under `manifest_warnings` and shows it in `--status`; warnings never reject a manifest.
- **Known limits (robo43):** tested only on SQLite stubs; a pin created between robo43's pin check and the replacement is not seen; a master shared across nights is rebuilt only for the requested night.

## 12c. Contract v1.9 (robo43 main a5c261a, 2026-12-30)

### Cards
- New cards `PIPENAME`, `PIPEMODE` and `PIPETAG`. `PIPEVER` is now the release version from the git tags. Products made before 1.9 say `0.2.0.dev0`; `PIPEGIT` identifies them.
- They are in the frame `metrics`, and in new `metrics` on sequence and master entries. A master built before 1.9 has null metrics.

### Pipeline versions (contract 8a)
- The loader writes `processed_pipeline` (section 3) in the load transaction. robo43 never writes it.
- One row per (`PIPENAME, PIPEMODE, PIPEVER, PIPEGIT, PIPETAG, PIPECFG, POLCFG, INSTPSHA`). `POLCFG` is null except on sequences.
- Frames use `metrics`. A catalogue uses its frame's `metrics` with `PIPEMODE` = `photometry`. Before 1.9 there is no mode, and none is made up.
- Sequences use `metrics`, else the header cards (a 1.8 entry has no `metrics`), as `config_hash` does.
- Masters use `metrics` only. A master built before 1.9 has no card that names its code, so its `pipeline_id` is NULL. The manifest's `pipeline` block describes the run, not a reused master.
- An entry without `PIPENAME`, `PIPEVER` and `PIPEGIT` has no row (`pipeline_id` NULL): a failed attempt that wrote nothing, for example.
- The snapshot paths are the entry's `config`, `polarimetry_config` and `profile`. The first path seen is kept. The paths of each product stay on its own row too.
- A row is added when an entry whose row is written needs it. New rows are inserted in a fixed order, so two loaders cannot deadlock. A second loader waits for the first and takes its row.
- The foreign key is `RESTRICT`: this is provenance. `SET NULL` could erase it from a released row.
- A master's first row is kept, with its `pipeline_id`. An in-place update without the cards keeps the old `pipeline_id`.
- `--status` lists the versions of each load (a catalogue counts for the manifest of its frame row). `--dry-run` lists the rows it would add.

### Stamps (contract 1.1)
- The frame entry's `stamps` fill the stamp columns of its `processed_table` row. `stamps` null changes nothing.
- Each file is checked by sha256, at the listed path, then under `superseded/<product uuid>/`. PNG chunks are not read.
- A bad or missing stamp is listed under `bad_stamps`. It gives no reprocessing request and never rejects a manifest. The listed values are stored, with `stamp_file_state` NULL.
- In an older manifest a stamp that does not verify is stale, and the frame's stamps are not stored.
- `stamp_file_state` is one value for both files: `present`, `superseded` or NULL.
- `superseded[]` entries of kind `stamp` have the product's uuid, one per file. The file name of `path` tells which stamp it is. They set `stamp_file_state`. With `superseded` the path moves to `moved_to`, after the sha256 check there; a mismatch is only an issue. They change nothing else, and are not counted as a replaced version.
- On a frozen row `stamp_file_state` and the paths may change, like `product_path`: they say where the file is.

## 12d. Contract 1.9.1 (robo43 main ff1e036, 2026-12-31)
- Every sequence entry has `name`: the product's file name, `<object>_<filter>_<first raw stem>_pol.fits`. An attempt that wrote nothing has it too: it is the file it would have written.
- `processed_polseq.name` stores it. A sequence is identified by its night and `name`. Versions are matched by it.
- A later manifest that lists a name, as attempt or product, retires the earlier attempts of that name only. Two repeats of one star are now told apart.
- Only a product retires other products. An attempt never does.
- The order guard uses the name too. An attempt is not current when a newer manifest gave a current row of its name.
- `name` is the file name of `path` when there is a `path`. A different `name` in the entry is noted in `issues`; the manifest loads.
- A name listed by two attempts of one manifest: the second is a bad entry.
- Manifests before 1.9.1 have no `name`. A product takes the file name of its `path`. An attempt has none: it is numbered in `attempt_no` and matched by `object`, `filter`, `channel` and `positions`, as before.
- Rows without a name are matched by those four values from either side. A later manifest with names therefore retires all the old failed repeats of the set. A later manifest without names retires every attempt of the set.
- Indexes: the "current" index is on `name` instead of an expression on `path`, so the index and the queries use the same column. It leaves out attempts (`path IS NOT NULL`): one can be current while an older product still is. Named attempts have their own unique index. The `attempt_no` index now covers only rows without a name; it is still needed for older manifests.

## Format requests to robo43 R1–R2 (resolved in contract v1.6.1, §6 items 5–6)
- **R1. In-place stages.** Documented as is: re-running astrometry or photometry rewrites `_proc.fits` under the same `PRODUUID` (new sha256) and overwrites `_cat.fits` (new `CATUUID`), with no `superseded/` copy. Only a reduce re-run creates a new `PRODUUID` (with `PRODSUPR` and a `superseded/` copy). `db run` archives `manifest.json` before the stages and writes a new manifest at the end, so the change arrives under a new `manifest_uuid`: update the product row in place and replace its sources. A stage run outside `db run` must be followed by `robo43 manifest <night>`.
- **R2. Delivered files are final.** A manifest's path and sha256 describe the file as it stays on disk. robo43 never compresses delivered products (no `.fz` support); any later change needs a new manifest. Pre-contract nights (e.g. 20261026, compressed by relphot scripts) are not deliveries.

## Not verified
- No robo43 manifest from a real contract run was available, and no `_cat.fits` or `_pol.fits` in the contract format was opened. The manifest and catalogue writers were read in code; the pol table types come from the contract only.
- COPY rate and bytes per row are unmeasured.

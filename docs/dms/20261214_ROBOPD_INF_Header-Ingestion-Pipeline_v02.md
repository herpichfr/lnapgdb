# Header Validation and Database Ingestion Pipeline of lnapgdb

## Document control

| Field | Value |
|---|---|
| Document identifier | Not assigned |
| Title | Header Validation and Database Ingestion Pipeline of lnapgdb |
| File name | `20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md` |
| Version | 02 (matches `v02` in the file name) |
| Status | Draft |
| Author | Herpich F. R. |
| Institution | Brazilian National Laboratory for Astrophysics (LNA) |
| Effective date | 2026-12-14 |
| Review interval | At each change of the pipeline code, of the data models or of the deployed systemd units, or at least annually |
| Classification | Internal |
| Related documents | `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` (SPARC4 keyword interface); `20261214_ROBOPD_ICD_Cam1-Header-Keywords_v02.md` (Cam1 keyword interface); `20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md` (Cam1 compatibility plan); `20261214_ROBOPD_ICD_Cam2-Header-Keywords_v01.md` (Cam2 keyword interface); `20261214_ROBOPD_ICD_Cam4-Header-Keywords_v01.md` (Cam4 keyword interface); `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` (naming standard); `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` (DXU header standard); `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` (DMS guideline) |

This document describes how the lnapgdb software validates the FITS headers of
raw observation files and inserts them into the LNA observation database. It
is written for the engineers who operate, maintain and extend the pipeline:
what runs when, which rule decides the fate of each header keyword, where the
evidence of every decision is recorded, and how to change the system safely.
Every behaviour described here was read from the source code at the baseline
of section 1.3 and is cited as `file:function`. The keyword lists themselves
(which keywords each instrument carries, their meaning and their limits) are
the subject of the sibling interface documents listed above and are not
repeated here.

## Revision history

| Version | Date | Author | Change description |
|---|---|---|---|
| 01 | 2026-12-10 | Herpich F. R. | Initial issue, draft. |
| 02 | 2026-12-14 | Herpich F. R. | Cam2 and Cam4 added (legacy instruments, models and tables); the legacy synchronisation now covers BC060 and ZE060 through per-telescope profiles; instruments are not tied to a telescope; OBJECT is no longer used to exclude frames and a header 0/0 position is kept as 0.0/0.0. |

### Versioning of this document

This document follows the `vNN` rule of the DMS guideline
(`20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md`, section 4). A new issue
raises the version to `vNN+1` in both the file name and the Version field of
the document control table, updates the date block of the file name and the
effective date, and adds one row to the revision history. The new issue is
uploaded to the DMS as a new version of the same DMS file, never as a separate
document.

## 1. Purpose, scope and baseline

### 1.1 Purpose

The pipeline moves the primary-header metadata of raw FITS files from the
observatory storage into a PostgreSQL database, refusing or repairing what
does not comply with the LNA data model, and tells the operators every day
what was and was not ingested. This document defines, in one place:

- the architecture and the end-to-end data flow;
- the configuration mechanism and the data-model vocabulary;
- the complete validation policy applied to each header keyword;
- the insertion, failure-capture and reporting behaviour;
- the operating procedures (units, timeline, backfill, schema maintenance);
- the failure modes and the procedures to extend the system.

### 1.2 Scope

In scope: the repository `lnapgdb` (packages `observation_manager`,
`file_watcher`, `data_collector`, `coords`, `insertdb`, `model`,
`ingest_report`, `database_checker`, `retry_missing`, `log_utils`), the model
generator `resources/build_json_tables.py`, the CSV and JSON model files, the
configuration file and the systemd user units under `deploy/systemd/`. The
legacy synchronisation of the BC060 and ZE060 archives (`bc060_pipeline.py` in
the repository `lna-legacy-data-sync`) is described only as far as it feeds the
ingestion and shares the model files.

Out of scope: the content and meaning of the keywords of each instrument (see
the sibling interface documents), the database server administration, the
processed-data (reduced image) ingestion, and the helper scripts
`resources/adapt_data_sparc4.py` and `resources/adapt_data_bc060.py`, which are
not part of the operational pipeline and were not reviewed for this issue.

### 1.3 Baseline

| Item | Value |
|---|---|
| Repository | `lnapgdb` |
| Branch | `dev` |
| Commit | `739c8e1` (2026-12-14, "Add the Cam4 data model for the ZE060 legacy frames"), after `e653235` (Cam2 data model) and `f10d295` (2026-12-14, "Stop using OBJECT in ingestion and keep 0/0 coordinates"). The v01 baseline was `e09a764` (2026-12-10) |
| Working tree at baseline | Clean for the code and the models (checked 2026-12-14) |
| Companion repository | `lna-legacy-data-sync`, git repository, branch `main`, commit `0a53488` (2026-12-14, "Log corrupt and missing files in a per-telescope list"), working tree clean; the ZE060 profile is in commit `40922d2` |
| Python | 3.13 (virtual environment `~/py313`); the source uses f-strings with line breaks inside the replacement field (for example `data_collector.py:collect_data`), which require Python 3.12 or later although `pyproject.toml` declares `>=3.10` |
| Database | PostgreSQL; schemas `dev`, `cyc`, `prod` (and `public` for local tests) |
| Deployed units | On 2026-12-10 the user units installed in `~/.config/systemd/user` were compared with the files in `deploy/systemd/` and were identical. On 2026-12-14 the units `bc060-sync` and `ze060-sync` (timers and services) were found installed in `~/.config/systemd/user`; the ingestion units were not compared again |

Statements about the running system (installed units, schema content) were
observed read-only on 2026-12-10. At that date the schema `dev` held the
tables `primary_table`, `sparc4`, `cam1`, `echarpe` and `robocam`; the schemas
`cyc` and `prod` held no tables of this model. The tables `dev.cam2` and
`dev.cam4` (empty) are reported for this issue; they were not queried again for
this document.

The exclusion mechanism of section 5.13 was added on 2026-12-11, after the
v01 baseline. Its SPARC4 rules were removed from `config/config.json` by commit
`f10d295` on 2026-12-14, which is part of the baseline of this issue: no
instrument has an exclusion rule. The statements of section 5.13 describe the
code at this baseline.

### 1.4 Conventions

- Source references use the form `file:function`. A bare file name refers to
  the package directory `lnapgdb/lnapgdb/` of the repository; paths with a
  directory (`models/`, `config/`, `resources/`, `deploy/systemd/`) are
  relative to the repository root.
- `~` is the home directory of the observing account that runs the services.
  All log files, state files and reports live under it; none is written inside
  the repository tree except the model backups and the fallback log named in
  section 5.12.
- Credentials are never reproduced in this document. The files that hold them
  are described by role only (section 3.3).
- "Header" means the primary HDU header (`hdul[0].header`) of the FITS file;
  extension headers are not read (`data_collector.py:process_file`).
- The words MUST, MUST NOT and SHOULD are used as in the DMS guideline: MUST is
  an absolute requirement on the operator or the maintainer, SHOULD is a
  strong recommendation.

## 2. Architecture and data flow

### 2.1 Overview

Raw files are written by the instruments to network mounts. A per-instrument
service finds the new files, reads their headers in parallel worker
processes, validates every keyword against the JSON data model, and inserts
the resulting rows in batches into the primary table and the table of the
instrument. Everything that was not perfect is written to a per-night issue
log. A daily report cross-checks disk, database and issue log and e-mails one
digest.

Two properties govern the whole design:

- One run ingests exactly one instrument (`--instrument` is mandatory in
  `observation_manager.py:parse_arguments`). Instruments that share a raw
  directory are never mixed in a run.
- The identity of an ingested file is its absolute path, stored in the unique
  column `raw_path` (section 4.7). A file is inserted at most once; a repeated
  insertion fails on that constraint and is reported as a duplicate.

### 2.2 Data-flow diagram

```text
 RAW DATA SOURCES                                 LEGACY SYNC (BC060 and ZE060)
 ----------------                                 -----------------------------
 SPARC4 acquisition PCs                           BC060, ZE060 raw archives  /mnt/bc060, /mnt/ze060
   |                                                |  bc060_pipeline.py --telescope BC060|ZE060
   v                                                |  adapt headers to the model, write to SSD
 /mnt/sparc4/win_sparc4acs<N>/<YYYYMMDD>/*.fits     |  staging, copy + verify, state in SQLite
 (flat per channel; $SPARC4_PATH)                   v
                                                  /mnt/sto01/bc060/<YYYYMMDD>/*.fits   ($BC060_PATH)
                                                  /mnt/sto01/ze060/<YYYYMMDD>/*.fits   ($ZE060_PATH)
        |                                             |
        +----------------------+----------------------+
                               |
                               v
  +--------------------------------------------------------------------+
  | observation_manager  --instrument <sparc4|cam1|...>                |
  |   service mode: FileWatcher (state file, checkpoint on mtime)      |
  |                 + scan window (--scan-window, --exit-after-window) |
  |   test mode:    --test_images <paths or globs>   (manual backfill) |
  +------------------------------+-------------------------------------+
                                 | list of new file paths
                                 v
  +--------------------------------------------------------------------+
  | data_collector.DataCollector.collect_data  (ProcessPoolExecutor)   |
  |   process_file per file:                                           |
  |     open header -> INSTRUME -> expected instrument -> night-folder |
  |     rule -> model lookup -> validate_data (primary + instrument    |
  |     model) -> raw_path -> ra_deg / dec_deg (coords.py)             |
  |   returns primary_df + instrument_df, and last_results (issues)    |
  |   failed files -> <failed_directory>/failed_fits.log               |
  +------------------------------+-------------------------------------+
                                 | valid rows only
                                 v
  +--------------------------------------------------------------------+
  | insertdb.InsertDB.insert_batch                                     |
  |   one transaction: ids from sequence, primary_table, child table   |
  |   on any error: rollback -> _insert_row_by_row (one tx per file)   |
  |   failures kept in last_insert_failures                            |
  +------------------------------+-------------------------------------+
                                 v
  +--------------------------------------------------------------------+
  | PostgreSQL schema dev | cyc | prod  (git branch dev | cyc | main)  |
  |   primary_table  <-- 1:1, ON DELETE CASCADE -->  sparc4 | cam1 |    |
  |   cam2 | cam4 | robocam | echarpe  (polymorphic on INSTRUME)       |
  +--------------------------------------------------------------------+

  observation_manager.record_ingest_issues (never raises)
        v
  ~/logs/ingest_issues/<instrument>_<night>.jsonl   (batch, aggregate, rejected, insert_failed)
        v
  ingest_report  (daily, reads disk + database SELECT only + issue log)
        v
  ~/logs/ingest_reports/*.txt|html|csv  ->  one e-mailed digest (OK / ATTENTION / NO DATA / ERROR)

  Consistency tools:  database_checker (disk vs database, writes missing-files log)
                      retry_missing    (re-ingests the files of that log, one by one)
```

### 2.3 Components

| Component | Entry point | Responsibility |
|---|---|---|
| `observation_manager.py` | `lnapgdb-observation-manager`, `python -m lnapgdb.observation_manager` | Argument handling, configuration and model loading, schema selection, service loop with scan window, test-image mode, issue-log recording (`main`, `ObservationManager`, `record_ingest_issues`) |
| `file_watcher.py` | (library) | Discovery of the active night directories, mtime checkpoint, state file (`FileWatcher`) |
| `data_collector.py` | `lnapgdb-data-collector` (dry run only) | Header read, night-folder rule, per-key validation, coordinate derivation, failed-file logs (`DataCollector`, `process_file`, `validate_data`, `_validate_value`) |
| `coords.py` | (library) | Total (never raising) conversion of RA, DEC and generic angles to decimal degrees |
| `insertdb.py` | `lnapgdb-insert-db` (inserts two CSV dataframes) | Batch insertion, row-by-row fallback, failure capture (`InsertDB`) |
| `model.py` | `lnapgdb-build-model` | ORM declaration, DDL from the JSON models, `sync_schema`, `backfill_coords` |
| `resources/build_json_tables.py` | `python resources/build_json_tables.py` | CSV to JSON model generator |
| `ingest_report.py` | `lnapgdb-ingest-report`, `python -m lnapgdb.ingest_report` | Daily per-instrument reports and the e-mailed digest |
| `database_checker.py` | `lnapgdb-database-checker` | Disk versus database comparison for one night, missing-files log |
| `retry_missing.py` | `lnapgdb-retry-missing` | Re-ingestion of the files in the missing-files log |
| `log_utils.py` | (library) | Root refusal (`ensure_not_root`), log directory, logger set-up |
| `deploy/systemd/` | `systemctl --user` | Timer and service templates (section 9) |

All entry points call `log_utils.py:ensure_not_root` and exit with status 1 when
run as root or through sudo. The package resolves `config/`, `credentials/` and
`models/` relative to the location of the package on disk, so the checkout MUST
stay in place (installation is an editable install, `pip install -e .`).

### 2.4 Raw data sources

| Instrument (config key) | Raw root (variable) | Layout under the root | Producer |
|---|---|---|---|
| `sparc4` | `$SPARC4_PATH` | `win_sparc4acs<N>/<YYYYMMDD>/*.fits`, one channel directory per acquisition PC; the channel directories also hold non-night entries (for example `today`, `_temp`) that the watcher ignores | The SPARC4 acquisition software, which writes the cards of the SPARC4 model |
| `cam1` | `$BC060_PATH` | `<YYYYMMDD>/*.fits` (flat) | `bc060_pipeline.py --telescope BC060`, the legacy synchronisation (section 2.5) |
| `cam2`, `cam4` | `$ZE060_PATH` (both) | `<YYYYMMDD>/*.fits` (flat) | `bc060_pipeline.py --telescope ZE060`, the legacy synchronisation (section 2.5); no ingestion unit yet (section 12, L-18) |
| `robocam`, `echarpe`, `iagpol` | `$ROBOCAM_PATH`, `$ECHARPE_PATH`, `$IAGPOL_PATH` | Not in operation | Configured but without a deployed service (see sections 4.9 and 11.1 for the state of each) |

The two layouts are discovered without configuration
(`file_watcher.py:_find_active_directories`): if the raw root has `YYYYMMDD`
children, the newest one is the active directory (flat layout); otherwise each
immediate subdirectory is treated as a channel and its own newest `YYYYMMDD`
child becomes an active directory (nested layout). A name counts as a night
only if it is exactly eight digits.

### 2.5 The legacy synchronisation (BC060 and ZE060)

The BC060 and ZE060 raw archives (`/mnt/bc060` and `/mnt/ze060`, folders with
legacy names such as `26dez08`) are not ingested directly. The companion
repository `lna-legacy-data-sync` (`bc060_pipeline.py`) reads each legacy
night, rewrites the headers so that they comply with the data model, stages
the file on the SSD and copies it to the target of the telescope, verifying
the copy. The target of BC060 is `/mnt/sto01/bc060/<YYYYMMDD>/` (the value of
`$BC060_PATH`) and that of ZE060 is `/mnt/sto01/ze060/<YYYYMMDD>/` (the value
of `$ZE060_PATH`); these targets are what the ingestion reads. The telescope
is chosen with `--telescope BC060|ZE060` (BC060 by default). The option MUST be
given with every command: a ZE060 run without it is recorded in the BC060
state database. The behaviours that matter for the ingestion are:

- Each telescope has a profile in the `TELESCOPES` table of
  `bc060_pipeline.py`, which holds the paths and the log directory:

  | Telescope | Raw tree (read-only) | Target | State database (under `~`) | Log directory (under `~/logs`) |
  |---|---|---|---|---|
  | BC060 | `/mnt/bc060` | `/mnt/sto01/bc060` | `bc060_pipeline_db/pipeline_state.db` | `bc060_pipeline/` |
  | ZE060 | `/mnt/ze060` | `/mnt/sto01/ze060` | `ze060_pipeline_db/pipeline_state.db` | `ze060_pipeline/` |

- An instrument is not tied to a telescope: Cam1, Cam2 and Cam4 rotate
  between BC060 and ZE060, so the same `INSTRUME` can appear in both targets.
  The ingestion keys on `INSTRUME` (section 5.1), never on the telescope.
- The telescope-dependent cards are written by the synchronisation per
  telescope: `TELESCOP` (the raw `Zeiss` of ZE060 is written as ZE060), the
  site cards and `FOCRED` (set from the reducer recorded in `TELESCOP` or as
  an `RF` token of `INSTRUME`). PROPID and PI-COI come from the semester
  calendar of the telescope (`PropID-BC060` or `PropID-ZE060`, and the matching
  principal-investigator column).
- The raw `TEMP` value -999 (no stabilised reading) is written as `CCDTEMP`
  NULL, and a FILTER of the text `None` as `FILTER` NULL, for every telescope
  (`bc060_pipeline.py`, `SENTINELS`).
- The OBSTYPE rules are keyed by `INSTRUME`. Cam1, Cam2 and Cam4 share one
  rule set (`frame_type_rules.py`). The frames of the KEPLER KL4040 test
  detector are excluded by rule D1 and are not copied.
- The synchronisation still excludes frames by OBJECT (`test`, `teste`,
  centring frames, `ls`, `NO_OBJ`, `foco` and `focus`); these frames are not
  copied. This is the only place where OBJECT decides the fate of a frame; the
  ingestion does not use it (section 5.13).
- A file that is empty, unreadable, not valid FITS, or lacks `INSTRUME` or a
  required keyword is not copied. It is recorded with status `CORRUPT` or
  `FAILED` in the state database and listed in the corrupt-file list of its
  telescope, `~/logs/bc060_pipeline/bc060_corrupt_files.tsv` or
  `~/logs/ze060_pipeline/ze060_corrupt_files.tsv`. The list is append-only.
- Folders that are not night folders (for example `Lhires` and
  `Objetos_bonitos`) are ignored; each run logs them as invalid legacy folder
  formats.
- It reads the model files of this repository (`models/primary_table.json`
  and `models/<instrument>.json`; `bc060_pipeline.py:get_data_model`,
  `get_primary_model`, `coerce_to_datatype`), from `~/Dropbox/lnapgdb/models`
  unless `--models-dir` or `DBMODEL_PATH` says otherwise. A model change is
  therefore also a change of the synchronisation (section 4.4).
- It skips night folders dated today or later and re-walks the last
  `--recheck-days` nights (default 3) so that late files are still copied
  (`bc060_pipeline.py:run_pipeline`).
- It keeps its state in the SQLite database of its telescope (table above) and
  writes one log per night under the log directory of the telescope.
- It runs from the user units `bc060-sync` and `ze060-sync` (oneshot), started
  by timers at 09:30 and 15:00 for BC060 and at 09:45 and 15:15 for ZE060
  (section 9.1).
- Cam1, Cam2 and Cam4 are legacy instruments: the original legacy keywords stay
  in the header and are ignored by the ingestion (section 5.10).

### 2.6 The observation manager

`observation_manager.py:main` has two mutually exclusive working modes, chosen
by the presence of `--test_images`.

**Service mode** (no `--test_images`). The process builds a `FileWatcher` for
the directory of the selected instrument, then loops:

1. persist the watcher checkpoint (`FileWatcher.save_state`), once the watcher
   is initialised;
2. compare the local time with the scan window; outside it, sleep `--cadence`
   seconds (default 10), or, when `--exit-after-window` is set and the window
   has ended, leave the loop and exit with status 0;
3. take the next list of new files from the watcher (`FileWatcher.watch`);
4. run `DataCollector.collect_data` with about 80 percent of the CPUs
   available to the process (`DataCollector.default_service_nprocs`; the
   `--nprocs` option is ignored in this mode);
5. when at least one row is valid, run `InsertDB.insert_batch`, then
   `record_ingest_issues`; when no row is valid, record the issues and write the
   batch to the failed-files log, without the files excluded by rule (section
   5.13), which are never written there.

A collection or insertion exception is logged, the batch is written to the
failed-files log and the loop continues; the checkpoint has already advanced,
so such files are not retried by the watcher (they are found by the daily
report and re-ingested with the procedures of section 9.6).

**Test mode** (`--test_images PATH_OR_GLOB ...`). Literal paths and quoted
glob patterns (recursive `**` allowed) are expanded and de-duplicated, then
collected and inserted once with `--nprocs` processes (1 when not given). The
process then exits with status 0 whatever the outcome; only an unknown
instrument (status 2) or an empty expansion (status 1) give a non-zero status.
The same validation, insertion and issue-log code runs as in service mode; the
issue-log records carry `mode: test`. The flag `--test` is stored but has no
effect: `--test_images` alone selects the mode. This mode is the manual
backfill tool (section 9.6).

Common behaviour:

- `--instrument` is lower-cased and MUST be a key of `instruments` in the
  configuration, otherwise the run logs CRITICAL and exits with status 2.
- All models of all configured instruments are loaded at start-up
  (`ObservationManager.load_instrument_models`); a missing model file of any
  configured instrument, even one not selected, aborts the run with
  `FileNotFoundError`.
- `--watch-dir` replaces the directories taken from the configuration; the
  per-instrument restriction then no longer applies to the watcher.
- `--failed-files-log` (default `~/logs/failed_files.log`, or the environment
  variable `FAILED_FILES_LOG_PATH`) receives tab-separated lines with time,
  path and reason from `ObservationManager.write_failed_files`. The batch-level
  reasons list every path of the batch, not only the failed ones, except the
  files excluded by rule (section 5.13;
  `observation_manager.py:without_excluded`).

### 2.7 Selection of the database schema

The schema is chosen in `observation_manager.py:ObservationManager.__init__`:
the key `db_schema` of the configuration file wins when it is present
(currently `dev`); otherwise `--db_schema` (choices `public`, `dev`, `cyc`,
`prod`; default `public`) is used. The same module then compares this schema
with the schema implied by the git branch of the working directory
(`get_schema_from_branch`: `main` gives `prod`, `cyc` gives `cyc`, `dev` gives
`dev`, any other branch gives `public`). On a mismatch it logs two WARNING
lines; in an interactive terminal it asks which to use, and in a
non-interactive process (a service) it keeps the schema of the configuration
file. The precedence is not the same in every tool:

| Tool | Precedence |
|---|---|
| `observation_manager` | configuration `db_schema`, then `--db_schema` (default `public`) |
| `database_checker` | configuration `db_schema`, then `--db_schema` (default `public`) |
| `ingest_report` | `--db_schema`, then configuration `db_schema`, then `public` |
| `retry_missing` | `--db_schema` only (default `public`); the configuration value is NOT consulted |
| `model.py` (`lnapgdb-build-model`) | `--db_schema`, then the environment variable `DB_SCHEMA`, then `public` |

Operators MUST pass `--db_schema` explicitly to `retry_missing`.

### 2.8 Database layout

Each schema holds one parent table and one child table per instrument
(`model.py:build_models`):

- `primary_table` holds the keywords common to all instruments (the model
  `models/primary_table.json`) plus out-of-model columns: `id` (primary key,
  sequence), `raw_path` (unique, not null), `date_insert` (server default
  `now()`), `status_code`, `user_comment`, and the derived `ra_deg` and
  `dec_deg` (indexed). `FILENAME` and `INSTRUME` are declared in code and not
  null; `INSTRUME` is the polymorphic discriminator.
- `sparc4`, `cam1`, `cam2`, `cam4`, `robocam` and `echarpe` hold the
  instrument-specific keywords. Their primary key `id` is also a foreign key to `primary_table.id`
  with `ON DELETE CASCADE`, so deleting a primary row deletes its child row.
- The name of the child table of a row is the lower-cased header `INSTRUME`
  value (`insertdb.py:InsertDB._instrument_table`). The configuration key, the
  model file name, the ORM table name and the `INSTRUME` value therefore MUST
  be the same lower-case word.
- Column names are the FITS keywords in upper case, created case-sensitively;
  they MUST be double-quoted in SQL (for example `"DATE-OBS"`), while
  `raw_path`, `ra_deg`, `dec_deg` and `id` are lower case and unquoted.
- The ingestion never writes `status_code` or `user_comment`; they remain NULL.

The three schemas follow the git branches: `dev` for branch `dev`, `cyc` for
branch `cyc`, `prod` for branch `main`. The deployed services currently run
from the working tree of branch `dev` and write to `dev` (section 9.9).

## 3. Configuration

### 3.1 The file `config/config.json`

The file is tracked in git and MUST stay free of literal paths and secrets:
every site-specific path is a `$VARIABLE` that is resolved at run time
(section 3.2). It is read by `observation_manager`, `insertdb`, `database_checker`,
`retry_missing` and `ingest_report` (option `--config`, default `config.json`,
always looked up inside `config/`).

| Key | Level | Meaning | Used by |
|---|---|---|---|
| `db_schema` | top | Target schema (`dev`, `cyc`, `prod`); see section 2.7 for the precedence | `observation_manager`, `insertdb`, `database_checker`, `ingest_report` |
| `data_root` | top | Prefix joined to every `raw_data_directory` and `failed_directory`; `/` at baseline, so an absolute `$VARIABLE` path is unchanged | `file_watcher.py:resolve_instrument_directories`, `data_collector.py:resolve_night_folder_roots`, `DataCollector.collect_data` |
| `instruments` | top | Object keyed by the lower-case instrument key; one entry per instrument | all |
| `name` | instrument | Display name used in reports | `ingest_report.py:build_report` |
| `description` | instrument | Free text | none |
| `raw_data_directory` | instrument | Raw root, normally a `$VARIABLE`; expanded with `os.path.expandvars` | watcher, collector, reports, checker |
| `failed_directory` | instrument | Directory that receives `failed_fits.log`, also a `$VARIABLE` | `DataCollector.collect_data` |
| `model_name` | instrument | File name of the instrument model in `models/`; mandatory, its absence aborts the start-up | `ObservationManager.load_instrument_models` |
| `legacy` | instrument | Boolean. When true, header keywords outside the model are ignored silently (section 5.10) and not reported | `data_collector.py:resolve_legacy_instruments`, `ingest_report.py:build_report` |
| `enforce_night_folder` | instrument | Boolean. When true, the night-folder rule of section 5.9 is applied | `data_collector.py:resolve_night_folder_roots` |
| `ignored_keywords` | instrument | List of header keywords left out of the check (section 5.10) | `data_collector.py:resolve_ignored_keywords`, `ingest_report.py:build_report` |
| `exclude` | instrument | One object, or a list of objects, each with `obstype` (list of OBSTYPE values) and an optional `label` (text of the log message). `object_patterns` is ignored with a WARNING, because OBJECT never excludes a frame. A file that matches is kept out of the database on purpose (section 5.13) | `data_collector.py:resolve_exclusion_rules`, `ingest_report.py:build_report`, `database_checker.py:DatabaseChecker` |
| `reporting.instruments` | top | Ordered list of the instruments that the daily report covers; `--instrument` of the report MUST be a subset | `ingest_report.py:main`, `build_digest` |

State of the file at the baseline:

| Instrument key | `legacy` | `enforce_night_folder` | `ignored_keywords` | `exclude` | In `reporting.instruments` |
|---|---|---|---|---|---|
| `sparc4` | no | `true` | `WPPOSSEQ`, `SDKVRSN`, `HWSYNC`, `TFOCSTAT` | none (the focus and test rules of 2026-12-11 were removed on 2026-12-14, section 5.13) | yes |
| `cam1` | `true` | no | none | none | yes |
| `cam2`, `cam4` | `true` | no | none | none | no |
| `robocam`, `echarpe`, `iagpol` | no | no | none | none | no |

### 3.2 The `$VARIABLE` indirection and `credentials/env.sh`

`credentials/env.sh` is a shell file, ignored by git (the whole `credentials/`
directory is listed in `.gitignore`), that exports the site-specific paths.
Every systemd unit and every manual run MUST source it before starting Python
(`. credentials/env.sh`). A path whose variable is not exported keeps its
literal `$` and is treated as unresolved: the watcher reports the directory as
not existing, the night-folder rule is skipped for that instrument with a
WARNING (`data_collector.py:resolve_night_folder_roots`), and the report raises
a configuration error naming the variable (`ingest_report.py:build_report`).

Variables, by name (values are site-specific and not reproduced):

| Variable | Role |
|---|---|
| `SPARC4_PATH`, `SPARC4_FAILED_PATH` | Raw root and failed-files directory of SPARC4 |
| `BC060_PATH`, `BC060_FAILED_PATH` | Raw root (the synchronised copy, section 2.5) and failed-files directory of Cam1 |
| `ZE060_PATH`, `ZE060_FAILED_PATH` | Same, for Cam2 and Cam4 (the ZE060 target of the synchronisation, section 2.5) |
| `ROBOCAM_PATH`, `ROBOCAM_FAILED_PATH` | Same, ROBOCAM |
| `ECHARPE_PATH`, `ECHARPE_FAILED_PATH` | Same, ECHARPE |
| `IAGPOL_PATH`, `IAGPOL_FAILED_PATH` | Same, IAGPOL |

Other environment variables read by the code: `DB_SCHEMA` (`model.py`),
`FAILED_FILES_LOG_PATH` (`observation_manager.py:parse_arguments`), `TMPDIR`
(set by the units to the scratch volume). The companion synchronisation reads
`SOURCE_PATH` (`BC060_PATH` is an alias for BC060), `TARGET_SSD_DIR`,
`TARGET_NFS_DIR`, `DB_PATH`, `LOG_DIR`, `DBMODEL_PATH` and `CALENDARS_PATH`,
with the defaults of the profile of the telescope.

### 3.3 Credential and server files, by role

The directory `credentials/` is local, never committed and MUST NOT be copied
into documents, tickets or e-mails. Its files, by role:

| File | Role |
|---|---|
| `db_config.json` | Connection settings of the database (driver, account, secret, host, port, database name). Read by `insertdb.py:InsertDB._get_db_credentials` and `model.py:get_db_credentials`; the engine is built with `sqlalchemy.engine.URL.create`, so no secret is placed in a connection string |
| `smtp.json` | Settings of the outgoing mail account used by the daily digest: server and port (defaults exist), the sending account and its secret, the sender address and the recipient list. Read only by `ingest_report.py:load_smtp_config`; values are never printed. A missing or incomplete file stops `--send` after the reports were saved (exit status 2) |
| `env.sh` | The path variables of section 3.2 |
| `postgresql.conf`, `pg_hba.conf` | Copies of the database server configuration kept for reference; not read by the code |

### 3.4 Logging configuration

`log_utils.py:setup_logging` builds the logger `lnapgdb` with a console
handler (stdout) and an optional file handler, format
time, level in brackets, module and function, message. The effective level is the
requested level only when `verbose` is true, and WARNING otherwise. In
`observation_manager` this means that `--log-level` and `--debug` have no
effect unless `--verbose` is also given; the units pass
`--verbose --log-level INFO`. The default log file is `~/logs/observation_manager.log`.
`close_and_timestamp_logfile` renames the log with a closing time stamp only on
a `KeyboardInterrupt`; a stop by systemd does not trigger it.

## 4. The data model

### 4.1 Vocabulary of a model entry

A model is a JSON list; each element describes one header keyword and one
database column. The files are `models/primary_table.json` (keywords common to
all instruments) and `models/<instrument>.json`.

| Attribute | Type | Meaning | Consumed by |
|---|---|---|---|
| `colname` | string | FITS keyword, upper case; becomes the column name | all consumers |
| `mandatory` | `y` or `n` | `y`: the card MUST be present in the header, otherwise the file is refused (section 5.4). A missing attribute counts as `n` | validation only (`data_collector.py:_is_mandatory`) |
| `default_value` | string | Value substituted when the card is absent or its value is unusable; coerced to the column datatype. Absent attribute: no default | validation (`_default_for`), DDL (`Column(default=...)`, client-side only) |
| `datatype` | `string`, `integer`, `float`, `boolean` | Type of the column and of the coercion. Unknown names fall back to string in validation and in DDL | validation (`_resolve_datatype`), DDL (`model.py:map_type_to_sqlalchemy`) |
| `nullable` | boolean | Written only when false. Absent attribute means nullable. A non-nullable column that ends up without a value refuses the file | validation, DDL (`NOT NULL`) |
| `allowed_values` | string | Constraint: `range:MIN,MAX` or a comma-separated enumeration (section 5.6). Ignored for boolean columns | validation (`get_allowed_values`); DDL stores it in the column `info` only |
| `description` | string | Documentation | DDL `info` only |

`unique` is also read by the DDL code (`add_columns_from_json`) but is not
produced by the generator and appears in no model at the baseline.

### 4.2 Source of truth: CSV to JSON

The models are maintained as CSV tables, one per model, and the JSON files are
generated from them by `resources/build_json_tables.py`:

```text
python resources/build_json_tables.py                      # every models/*.csv
python resources/build_json_tables.py sparc4 cam1          # selected models
python resources/build_json_tables.py --models-path models --output-path models
python resources/build_json_tables.py --no-backup
```

CSV columns read by the generator (`build_json_tables.py:build_table`):
`KWS2026A` (keyword), `Mandatory`, `INSTRUME` (instruments associated; only
checked, a warning is printed when the model name is absent), `Default`,
`Type`, `Nullable`, `Allowed_Values`, `Comment` (becomes `description`);
`Example` is documentation. Rows without a keyword are skipped.

Generator behaviour:

- **Text sanitising** (`clean_text`): typographic quotes, dashes, the
  non-breaking space and the ellipsis are transliterated; the text is
  normalised to ASCII (accents dropped), control characters become spaces and
  runs of white space are collapsed. Each altered field prints a warning to
  standard error naming the CSV row and field; the JSON is written
  `ensure_ascii=True`.
- **Datatype**: required (a missing `Type` raises `ValueError`) and written
  lower case, because the CSVs mix `Float` and `float`.
- **Nullable**: `nullable: false` is written only when the CSV value is falsy;
  a blank cell reads as not-a-number, which is truthy, and therefore stays
  nullable.
- **Default and allowed values**: written only when the CSV cell is not empty.
- **Backups**: an existing JSON file is renamed to `<name>.json.bak` before
  being overwritten (a previous `.bak` is replaced), unless `--no-backup` is
  given. `*.bak` is ignored by git.
- The target directory is resolved relative to the repository root
  (`resources/..`).

At the baseline (checked 2026-12-10) the JSON files of `primary_table`,
`sparc4`, `cam1` and `robocam` were regenerated from their CSVs into a scratch
directory and are byte-identical to the committed files. The JSON files
`cam2.json` and `cam4.json` are byte-identical to `cam1.json` (checked
2026-12-14); they were not regenerated for this issue.
`echarpe.json` and `iagpol.json` have no CSV, carry mixed-case datatypes (`String`, `Float`, `Integer`), no
`mandatory` attribute and placeholder default values; they are not generated
and have not been brought to the current vocabulary. A model JSON MUST NOT be
edited by hand when a CSV exists: the next generation overwrites it.

### 4.3 The consumers of the model

| Consumer | Reads | Purpose |
|---|---|---|
| `model.py:add_columns_from_json` | `colname`, `datatype`, `nullable`, `default_value`, `unique`, `allowed_values`, `description` of `models/<tablename>.json` for each ORM class | Builds the DDL (column type, `NOT NULL`) |
| `observation_manager.py:ObservationManager.load_primary_model`, `load_instrument_models` | All attributes, of the primary model and of every configured instrument | Models held in memory for the run and handed to the collector as cache |
| `data_collector.py:DataCollector.get_primary_model`, `get_instrument_model` | All attributes | Disk fallback of the same models (used by `retry_missing`, `ingest_report.py:scan_headers` and on a cache miss) |
| `data_collector.py:validate_data`, `_validate_value`, `get_allowed_values` | `mandatory`, `datatype`, `nullable`, `default_value`, `allowed_values` | Validation (section 5) |
| `bc060_pipeline.py:get_data_model`, `get_primary_model`, `adapt_headers` (companion repository) | `datatype`, `nullable`, `default_value`, `description` | Makes the legacy Cam1 headers comply before they reach the ingestion |

The two consumers inside this repository read the same files independently:
DDL decides what the database can hold, validation decides what is allowed
into it. A change of a model MUST be applied to both, and the two MUST be kept
in step:

- `datatype` and `nullable` define the column; changing them in the JSON does
  not change an existing column (section 4.5);
- `mandatory`, `default_value` and `allowed_values` act only at validation; the
  `default` given to the SQLAlchemy `Column` is a client-side default that the
  ingestion path (`DataFrame.to_sql`) does not use, so the effective default is
  always the one applied in `data_collector.py:_default_for`;
- `mandatory` has no effect on the DDL; the only database-level enforcement of
  presence is `nullable: false`;
- a keyword added to a JSON model but not to the table makes every insertion
  fail on the unknown column (section 10, F-09).

### 4.4 Model files are shared with the legacy synchronisation

`bc060_pipeline.py` loads the same JSON files at every run, for both telescopes.
After a change of `models/primary_table.json` or of the model of an instrument
that it copies (`models/cam1.json`, `models/cam2.json`, `models/cam4.json`) the
synchronisation reads the new definitions at its next start (there is no cache
between runs), but files that it already copied keep their old headers; they
are corrected only by a re-sync or by an in-place patch.

### 4.5 DDL: what `build_models` and `create_all` do and do not do

`model.py:main` builds the ORM classes (`build_models(db_schema)`), adds the
columns of each JSON model to the matching class and calls
`Base.metadata.create_all`. `create_all` creates missing tables and indexes. It
never alters an existing table: a new keyword, a changed datatype or a changed
`nullable` of an existing model does not reach an existing schema. These
changes need an explicit migration (section 11.2) executed once per schema.
`--reset-db` drops all tables of the schema after an interactive
confirmation; it destroys data and MUST NOT be used on `cyc` or `prod`.

The ORM classes of the instrument tables exist for `sparc4`, `echarpe`,
`robocam`, `cam1`, `cam2` and `cam4` (`build_models`). `iagpol` has a
configuration entry and a model file but no class and no table at the baseline
(section 11.1).

### 4.6 `sync_schema`: idempotent migrations

`model.py:sync_schema` is run with `--sync-schema` on an existing schema. It
applies the migrations below, all idempotent, and touches nothing else. The
alterations, the identity change and the `"CCDTEMP"` retype run in one
transaction (a failure rolls all of them back); the two indexes are created
afterwards, outside the
transaction, with `CREATE INDEX CONCURRENTLY IF NOT EXISTS`.

| Step | Action | Condition |
|---|---|---|
| 1 | Add `ra_deg` and `dec_deg` (double precision) | `ADD COLUMN IF NOT EXISTS` |
| 2 | Retype `"UTDATE"` from double precision to varchar; the placeholder `-99` becomes NULL | Only if the column is still double precision |
| 3 | Drop NOT NULL from `"EQUINOX"` | Always safe to repeat |
| 4 | Make `raw_path` the unique identity (`_sync_file_identity`) | See below |
| 5 | Retype `"CCDTEMP"` to double precision in every base table of the schema that has it as an integer type (`_sync_ccdtemp`) | Only the tables where the column is smallint, integer or bigint; see below |
| 6 | Create the indexes `ix_primary_table_ra_deg` and `ix_primary_table_dec_deg` | `IF NOT EXISTS` |

Step 4 (`model.py:_sync_file_identity`, `_single_column_unique`):

1. If `raw_path` has no unique constraint or unique index, the table is checked
   for repeated `raw_path` values; if any exist the function raises
   `RuntimeError`, the whole transaction rolls back and nothing is changed;
2. every single-column unique constraint and then every stand-alone unique
   index on `"FILENAME"` is dropped, found in the PostgreSQL catalogs
   (`pg_constraint`, `pg_index`), whatever its name; the primary key,
   multi-column, partial and expression indexes are never touched;
3. the constraint `primary_table_raw_path_key` is added on `raw_path`, unless
   `raw_path` is already unique.

Step 5 (`model.py:_sync_ccdtemp`, called from `sync_schema` after `_sync_file_identity`, on the same transaction): the tables are read from `information_schema` (every base table of the schema with a column `"CCDTEMP"` of type smallint, integer or bigint; `sparc4`, `cam1` and `echarpe` on `dev`), not hardcoded, and each one gets `ALTER COLUMN "CCDTEMP" TYPE double precision USING "CCDTEMP"::double precision`. The models declare `CCDTEMP` as float, but `create_all` never altered the existing integer column (section 4.5), so fractional temperatures were rounded on insert. Values already stored are kept as they are: those rounded before the retype stay rounded. A column that is already double precision, real or numeric is not touched, so a second run executes nothing and prints `No integer "CCDTEMP" column found: nothing to retype.` The final message of `sync_schema` ends with "CCDTEMP is double precision."

`--backfill-coords` (`model.py:backfill_coords`) computes `ra_deg` and
`dec_deg` from the raw `RA` and `DEC` strings of existing rows, in batches of
5000 with one commit per batch; it never overwrites a populated value and a
second pass converts nothing. Every invocation of `lnapgdb-build-model` executes `create_all` first.

### 4.7 File identity is `raw_path`

`FILENAME` is not unique: the legacy Cam1 data legitimately repeat it (a file
`X.fits` and a file `X.001.fits` both carry the card `FILENAME = 'X.fits'`).
The identity of an ingested file is therefore the absolute path stored in the
unique column `raw_path`, set in `data_collector.py:process_file`
(`os.path.abspath` of the path handed to the collector). Consequences:

- a file reached through two different paths (a moved folder, a symbolic link
  to a copy) is ingested as two rows;
- a renamed or moved night folder leaves its rows with a stale `raw_path`; the
  daily report detects this by file name and flags it (section 7.4);
- the report, the checker and the duplicate message all match on `raw_path`.

### 4.8 Out-of-model columns

Columns that do not come from a model but are always present in
`primary_table`: `id`, `raw_path`, `date_insert`, `status_code`,
`user_comment`, `ra_deg`, `dec_deg` (section 2.8). Of these, the ingestion
writes `raw_path`, `ra_deg` and `dec_deg` (assigned in `process_file` for every
record, `None` when not derivable, so that all rows of a batch have the same
columns) and `id` (section 6.2). `date_insert` is filled by the database.

### 4.9 Inventory of the models at the baseline

| Model | Entries | `mandatory = y` | `nullable = false` |
|---|---|---|---|
| `primary_table` | 55 | `NAXIS`, `NAXIS1`, `NAXIS2`, `PROPID`, `INSTRUME`, `OBSTYPE`, `FILENAME`, `DATE-OBS`, `RA`, `DEC`, `CHECKSUM`, `DATASUM` | `SIMPLE`, `NAXIS`, `NAXIS1`, `NAXIS2`, `PROPID`, `INSTRUME`, `FILENAME`, `DATE-OBS`, `CHECKSUM`, `DATASUM` |
| `sparc4` | 69 | `INSTMODE`, `FILTER` | none |
| `cam1` | 19 | `INSTMODE`, `FILTER`, `DETECTOR` | `DETECTOR`, `PLATESCL` |
| `cam2`, `cam4` | 19 each | `INSTMODE`, `FILTER`, `DETECTOR` | `DETECTOR`, `PLATESCL` |
| `robocam` | 7 | `INSTMODE`, `FILTER`, `DETECTOR` | `DETECTOR` |
| `echarpe`, `iagpol` | 79, 78 | none (attribute absent) | none |

The counts of this table were checked again on 2026-12-14 against the committed
JSON files; the `cam2` and `cam4` rows were added on that date.

`OBSTYPE`, `RA` and `DEC` are mandatory but nullable: the card MUST be in the
header, and a blank value is stored as NULL. The keywords `SIMPLE`, `BSCALE`,
`BZERO`, `BITPIX`, `EXTEND` and `DATE` are deliberately `mandatory = n` for
now: the six cards are structural FITS or file-creation cards that the
observatory headers do not yet carry uniformly, so they are temporarily
optional until the headers are standardised (commit `7762519`); `WEIGHT` was
also set to `n`. `SIMPLE` and `EXTEND` have the default `T`; `PROPID` and
`PI-COI` the default `UNKNOWN`; `ORIGIN` the default `LNA`. `COMMENT` has no
default: a header without it stores NULL. The per-instrument keyword lists,
limits and descriptions are in the sibling interface documents.

## 5. Validation policy

### 5.1 Order of the checks on one file

`data_collector.py:DataCollector.process_file` runs, in this order, for each
path. The first check that fails ends the processing of the file; the file is
then "rejected": no row is produced, the reason is kept in the issue list of
the file (section 5.11) and the path is written to the failed-files log
(section 5.12). Step 4 is the one exception: a file that matches an exclusion
rule ends there as "excluded", which is not a rejection (section 5.13).

| Step | Check | Failure message (level) |
|---|---|---|
| 1 | The file opens as FITS (`fits.open(..., checksum=True)`) and the primary header is read | `Error opening file '<path>': <reason>` (ERROR) |
| 2 | The header has an `INSTRUME` card | `File '<path>' is missing 'INSTRUME' keyword in header.` (CRITICAL) |
| 3 | `INSTRUME`, lower-cased, equals the instrument of the run (`--instrument`), when one is given | `File '<path>' has INSTRUME '<value>' but this run ingests only '<instrument>'; not ingested.` (ERROR) |
| 4 | Exclusion rule of the instrument, for instruments with `exclude` (section 5.13) | Not a failure: `File '<path>' excluded from ingestion: <reason>` (WARNING, text log only); no row, no rejection |
| 5 | Night-folder rule, for instruments with `enforce_night_folder` (section 5.9) | `File '<path>' is in a misnamed night folder '<folder>' (<reason>); not ingested.` (CRITICAL) |
| 6 | A model exists for that `INSTRUME` | `File '<path>' has unknown instrument '<instrument>' in header.` (CRITICAL) |
| 7 | `validate_data` against the primary and instrument models (sections 5.2 to 5.8) | see below, then `File '<path>' failed validation and will be skipped.` (ERROR) |

After step 7 the record receives `raw_path`, `ra_deg` and `dec_deg` (section
5.8). A file that passes step 7 yields a row for the primary table and a row for
the instrument table.

Notes on step 1: the pipeline asks astropy to verify the checksum
(`checksum=True`) but does not inspect the result, and a checksum mismatch is
not a rejection reason of this pipeline. By the design of astropy a mismatch
is a warning, not an exception; this was not exercised for this issue. The
cards `CHECKSUM` and `DATASUM` are mandatory and non-nullable in the primary
model (section 4.9) and their values are stored.

The rejection of a file with no usable `INSTRUME` (steps 2 and 3) is attributed
to the instrument of the run, so that the daily report lists it under that
instrument.

```mermaid
flowchart TD
    A[path from watcher or --test_images] --> B{open header?}
    B -- no --> R[reject: ERROR]
    B -- yes --> C{INSTRUME card?}
    C -- no --> R2[reject: CRITICAL]
    C -- yes --> D{INSTRUME equals run instrument?}
    D -- no --> R3[reject: ERROR]
    D -- yes --> X{matches an exclusion rule?}
    X -- yes --> EX[excluded: WARNING, no row, not a failure]
    X -- no --> E{night-folder rule ok?}
    E -- no --> R4[reject: CRITICAL]
    E -- yes --> F{model for INSTRUME?}
    F -- no --> R5[reject: CRITICAL]
    F -- yes --> G{all mandatory cards present?}
    G -- no --> R6[reject: CRITICAL per missing card]
    G -- yes --> H[validate each header card]
    H --> I{unusable value and column not nullable?}
    I -- yes --> R7[reject: CRITICAL]
    I -- no --> J[apply defaults for absent cards]
    J --> K{non-nullable column still absent?}
    K -- yes --> R8[reject: CRITICAL]
    K -- no --> L[add raw_path, ra_deg, dec_deg]
    L --> M[row for insertdb]
```

### 5.2 Outcome table per header key

`validate_data` handles, for every card of the header, one of the cases below
(`_validate_value` for a card present in a model, `validate_data` for the
others). "Fallback" is the three-way rule of `_validate_value._fallback`:
(1) the model has a usable default: the default is stored, WARNING; (2) else
the column is nullable: NULL is stored, WARNING; (3) else the file is refused,
CRITICAL.

| Situation of the key | Outcome | Level | Message pattern (template) |
|---|---|---|---|
| In a model, value valid and within constraints | Coerced value stored | DEBUG | `Key '<k>' has value '<v>' which is within the allowed range ...` or `... in the allowed values ...` |
| In a model, value blank, undefined card or `None` | Fallback | WARNING, or CRITICAL on refusal | `Key '<k>' has a blank or missing value; substituting default value '<d>'.` or `; setting value to None.` or `... and the column is not nullable.` |
| In a model, value cannot be coerced to the datatype | Fallback | ERROR, then WARNING or CRITICAL | `Key '<k>' has value '<v>' which cannot be converted to the required datatype '<t>'. Error: <e>` then `Key '<k>' has value '<v>' which cannot be converted ...; substituting default value ...` / `; setting value to None.` |
| In a model, numeric value outside `range:` | Fallback | ERROR, then WARNING or CRITICAL | `Key '<k>' has value '<v>' which is not within the allowed range: <min> - <max>.` then the fallback message |
| In a model, value not in the enumeration | Fallback | ERROR, then WARNING or CRITICAL | `Key '<k>' has value '<v>' which is not in the allowed values: [...].` then the fallback message |
| `OBSLAT` or `OBSLONG` as a sexagesimal string, model with a range | Decimal degrees stored | WARNING | `Key '<k>' has sexagesimal value '<v>' (the model expects decimal degrees); storing it as <x>.` |
| Card absent, model entry `mandatory = y` | File refused before any value is examined | CRITICAL, one per missing card | `Key '<k>' is mandatory in the <primary or instrument> model but is missing from the header.` |
| Card absent, not mandatory, default declared | Default stored | WARNING | `Key '<k>' is missing from the header data; substituting default value '<d>'.` |
| Card absent, not mandatory, no default, column nullable | Column absent from the row, stored as NULL | none | (no message) |
| Card absent, not mandatory, no default, column not nullable | File refused | CRITICAL | `Key '<k>' is required in the primary model but is missing in the header data.` (`... instrument model ...` for the instrument table) |
| Card in neither model, not a legacy instrument, not ignored | Card dropped | WARNING | `Key '<k>' is not defined in either the primary model or the instrument model and will be ignored.` |
| Card in neither model, legacy instrument or listed in `ignored_keywords` | Card dropped | DEBUG | same message, not recorded (section 5.10) |
| Declared default cannot be coerced to the datatype | Treated as no default | WARNING | `Key '<k>' has default value '<d>' which cannot be converted to datatype '<t>'; treating as absent.` |

Points that follow from the code:

- A key that is in the primary model is validated against the primary model
  only (`validate_data` tests the primary model first). No key is in both the
  primary and the SPARC4, Cam1 or ROBOCAM model at the baseline; the unused
  `echarpe` and `iagpol` models repeat `BLANK`, `DATAMAX`, `DATAMIN` and
  `WEIGHT`.
- A refusal returns immediately (`validate_data` returns `False` at the first
  non-recoverable key), so a refused file carries the messages up to and
  including the first refusal, except that all missing mandatory cards are
  reported together.
- The mandatory check runs before any value check: a file lacking a mandatory
  card is refused whatever the nullability or default of that column.
- The non-null check (`nullable: false`) runs after the defaults, so a
  non-nullable column that has a default never refuses a file for being absent.
- The defaults for absent cards are applied after the loop over the header, for
  the primary and then the instrument model.

### 5.3 Blank, undefined and missing values

`data_collector.py:_is_absent` defines "no value": Python `None`, an astropy
undefined card (`fits.card.Undefined`) and a string that is empty or only
white space. Such a value is never coerced (otherwise `str(None)` would store
the text `None` and an empty string would be stored in a string column); it is
routed to the fallback. A blank card of a mandatory keyword is a present card:
it follows the fallback and does not trigger the mandatory refusal. The same
test applies to a declared `default_value`: a blank default means "no default".

### 5.4 The mandatory rule

For every model entry with `mandatory = y` (`_is_mandatory`, case-insensitive),
the card name MUST be among the header keys. The check is on presence of the
card, not on its value. Current keys are listed in section 4.9. `SIMPLE`,
`BSCALE`, `BZERO`, `BITPIX`, `EXTEND` and `DATE` are the six keywords that are
temporarily optional (`mandatory = n`) in the primary model; when absent they
are not refused and, where the model declares a default (`SIMPLE`, `EXTEND`),
the default is stored with a WARNING. Making them mandatory again is a model
change (section 11.2): set `Mandatory` to `y` in `models/primary_table.csv`,
regenerate, and verify against a night of real data first, because every file
without the card is refused afterwards.

### 5.5 Datatype coercion

`_resolve_datatype` maps the model `datatype`, case-insensitively, to a Python
type: `string` to `str`, `integer` to `int`, `float` to `float`, `boolean` to
`bool`; any other name, or none, to `str`. `_coerce_value` then applies:

| Datatype | Rule | Notes |
|---|---|---|
| `string` | `str(value)` | A numeric card in a string column is stored as its text |
| `integer` | `int(value)` | A numeric string with a decimal point (`'3.0'`) raises and falls to the fallback; a Python float is truncated (`3.7` becomes `3`) without a message |
| `float` | `float(value)` | Accepts numeric strings; `nan` and `inf` are accepted by the cast |
| `boolean` | `_coerce_bool` | Accepts a Python `bool`, or a string (case-insensitive, trimmed) in `t, true, 1, yes` for true and `f, false, 0, no` for false. Anything else raises (for example a number) and falls to the fallback. A FITS logical read by astropy is already a `bool` |

The coercion exceptions caught are `ValueError` and `TypeError`; a coercion
failure is an ERROR followed by the fallback.

### 5.6 Allowed values: syntax and parsing

`data_collector.py:DataCollector.get_allowed_values` turns the `allowed_values`
string into `(allowed, datatype, minmax)`.

- **Boolean columns**: the constraint is always the set {true, false}; the JSON
  string `true,false` is ignored.
- **No attribute**: unconstrained.
- **Range**: the text, after trimming and case-insensitively, starts with
  `range:` followed by exactly two comma-separated bounds, `range:MIN,MAX`. The
  bounds are inclusive. Each bound is coerced to the column datatype; a bound
  containing the letters `inf` is an infinity (the minimum becomes minus
  infinity, the maximum plus infinity), for example `range:0,inf`. Test is by
  prefix, so an enumeration whose items contain the word "range" is not
  misread.
- **Enumeration**: any other text is split on commas, each item is trimmed and
  coerced to the column datatype (so the integer enumeration `1,2,3,4` accepts
  the integer 3 and the float enumeration `0.1,1,10,20,30` accepts 10.0). An
  item that cannot be coerced is dropped with a WARNING; if none survives the
  column is unconstrained. Items are compared exactly: string enumerations are
  case-sensitive, and an item cannot contain a comma.
- **Malformed model bounds** (`range:` with other than two parts, or a bound
  that cannot be coerced, for example text on an integer column): a WARNING
  (`Key '<k>' has a malformed range specification '...'; treating as
  unconstrained.` or `... whose bounds cannot be converted to datatype '<t>';
  treating as unconstrained.`) and the key is validated with no constraint. A
  typo in a model therefore does not stop the ingestion and does not raise inside
  a worker process, but it silently removes the constraint apart from that
  WARNING; the warning reaches the issue log under the template text above.

### 5.7 `OBSLAT` and `OBSLONG` in sexagesimal form

Some observatory headers record the site coordinates as sexagesimal strings
(`-22:32:04`) instead of decimal degrees. For the keys `OBSLAT` and `OBSLONG`
only, and only when the model declares a range for them, `_validate_value`
retries a value that failed the numeric cast, or that cast but fell outside the
range, with `coords.py:angle_to_degrees`. That function accepts a bare number,
or a string of two or three numeric fields separated by colons or white space,
with a leading sign that applies to the whole value (`-22:32:04` gives
`-22.5344`), and applies no range of its own, so that the model bounds decide
(`OBSLONG` accepts -180 to 180 while a declination parser would refuse values
beyond 90). When the parsed value is inside the model range it is stored as
decimal degrees with a WARNING; otherwise the usual ERROR and fallback apply.

### 5.8 Derived coordinates `ra_deg` and `dec_deg`

After validation, `process_file` converts the raw `RA` and `DEC` cards, read
directly from the header and not from the validated values, so that the
columns are filled even when validation nulled the text:

- `coords.py:ra_to_degrees`: a number, or a string that parses as a number, is
  taken as degrees; a sexagesimal string (`HH:MM:SS.ss`, colon or space
  separated) is taken as hours and multiplied by 15; the result is reduced to
  `[0, 360)`.
- `coords.py:dec_to_degrees`: same parsing as degrees; the leading sign applies
  to the whole value; a result outside `[-90, +90]` is rejected.
- Sentinel strings (`''`, `n/a`, `unknown`, `---`, any case), `None`,
  non-finite numbers and anything unparseable give `None`. The functions never
  raise.
- A header position of 0/0 (`00:00:00` and `00:00:00`, `+00:00:00`,
  `-00:00:00`) is a real position and is stored as 0.0/0.0, never as NULL. A
  declination of `-00:00:00` is stored as 0.0 and not as -0.0
  (`coords.py:_to_degrees`, commit `f10d295`). The raw `RA` and `DEC` text is
  kept as it is in the header; `ra_deg` and `dec_deg` are NULL only when the
  value is void (blank or a sentinel) or non-conformant.
- A raw value that is present and not blank but cannot be converted gives the
  WARNING `File '<path>' has RA '<v>' which could not be converted to decimal
  degrees.` (or `DEC`), and the column is NULL. The file is never refused for a
  coordinate.
- Both keys are assigned for every record (`None` when not derivable), so that
  all rows of a batch share the same columns.

### 5.9 The night-folder rule

For instruments with `"enforce_night_folder": true` (SPARC4), a file under the
raw root is ingested only if it sits in a correctly named night folder
(`data_collector.py:check_night_folder`, `_locate_night_folder`). The nearest
parent folder, going up from the file towards the raw root, whose name is
exactly eight digits is the night folder. The file is misnamed, and refused
with CRITICAL (step 5 of section 5.1), when:

1. no parent between the file and the raw root is named `YYYYMMDD`;
2. that name is not a valid calendar date;
3. its date is later than today (local date);
4. the header `DATE-OBS` is present and parseable (its first ten characters
   `YYYY-MM-DD`) and its date is neither the folder date nor the day after it
   (the observatory is at UTC-3, so an evening observation of local night N
   carries `DATE-OBS` N or N+1). An absent or unparseable `DATE-OBS` skips this
   test.

A file that is not under the raw root is not checked. Paths are real-path
normalised, but only the directory of the file is resolved, so a symbolic link
is judged by where it sits. The rule is evaluated per file, in each worker
process, against the roots computed once per run (`resolve_night_folder_roots`:
variables expanded, joined to `data_root`, real-pathed; an instrument whose
directory is unresolved is skipped with a WARNING). It is not retroactive: rows
ingested before the rule existed stay in the database, and the daily report
counts them in the section of misnamed folders (section 7.4).

### 5.10 Legacy instruments and ignored keywords

A card that is in neither model is dropped. Whether that is logged depends on
two settings of the instrument (`validate_data(track_unknown_keys, ignored_keys)`,
set in `process_file`):

| Instrument setting | Card outside the model | Reaches the issue log and the report |
|---|---|---|
| default (non-legacy), card not in `ignored_keywords` | WARNING | Yes: aggregated under the template `Key '{key}' is not defined in either ...`; an unlisted keyword makes the instrument ATTENTION in the daily report |
| `"legacy": true` (Cam1, Cam2 and Cam4) | DEBUG | No. Only the keywords of the model are tracked; the legacy keywords that the synchronisation leaves in the header are expected |
| card name (case-insensitive) in `ignored_keywords` | DEBUG, whatever the legacy flag | No. SPARC4 uses this for the engineering keywords `WPPOSSEQ`, `SDKVRSN`, `HWSYNC` and `TFOCSTAT`, which stay outside the model pending a decision of the DXU change-control body (CCB). This is a standing, silent exclusion: the list is the only record of it |

The list applies only to cards outside the model. A listed keyword that is
also in a model is validated like any other. Placing a keyword on the list is a
configuration change that makes the pipeline stop mentioning it, so it SHOULD
be paired with a recorded decision (section 11.3).

### 5.11 Log levels and what reaches the issue log

Validation messages carry no file name. To attribute them, `process_file`
wraps the logger in `data_collector.py:_IssueRecorder`, which forwards every
call unchanged and keeps each WARNING, ERROR and CRITICAL message of that file
in the list `issues` that travels back from the worker process with the result.
Consequences:

- The recorded levels are exactly WARNING, ERROR and CRITICAL. DEBUG and INFO
  messages (accepted values, unknown keys of legacy instruments, "Header data
  validation successful.") are never recorded.
- The record is made when the message is emitted, independently of the
  configured log level and of `--verbose`: the issue log is complete even when
  the text log shows only warnings.
- Messages emitted by the collector itself, outside the per-file recorder (for
  example the notice that a batch is processed sequentially, or the failure of
  the process pool), go to the text log only.
- The WARNING of an excluded file (section 5.13) is emitted on the underlying
  logger, not on the recorder: an excluded file has no issue, so nothing of it
  is in `issues`, and the issue log carries an `excluded` record instead
  (section 7.1).

Level semantics:

| Level | Meaning in this pipeline |
|---|---|
| DEBUG | A value was accepted, or a card that is deliberately not tracked was dropped |
| INFO | Progress: batches, counts, "Header data validation successful." |
| WARNING | The file is still ingested, but information was substituted, nulled or dropped (default, NULL, unknown keyword, sexagesimal coordinate, malformed model bound, unconvertible RA or DEC) |
| ERROR | A value violated its model (coercion or constraint), or the file could not be opened or belonged to another instrument. The value is then handled by the fallback; the file is refused only if the fallback refuses it |
| CRITICAL | The file is refused (missing mandatory card, non-nullable column without a value, missing or unknown instrument, misnamed night folder) |

What the issue log stores from these messages is described in section 7.1: the
WARNING and ERROR messages are aggregated by template, and the complete message
list is kept for each rejected file.

### 5.12 Failed-file records

For every rejected file, `DataCollector.collect_data` appends the line
`<time> - <path>` to `failed_fits.log` in the `failed_directory` of the
instrument (after `data_root` and variable expansion), creating the directory.
If that directory cannot be created or written, the line goes to
`tmp/failed_fits_<instrument>.log` inside the repository with a WARNING. A
file that could not even be opened has no instrument and is filed under
`unknown`; its target, `<data_root>unknown/failed` (`/unknown/failed` at the
baseline), cannot be created by an unprivileged account, so the fallback file
`tmp/failed_fits_unknown.log` is used. A file with a missing or foreign
`INSTRUME` is filed under the instrument of the run. This log holds paths only; the reason is in the issue log. Independently,
`observation_manager` appends to `~/logs/failed_files.log` the batch-level
failures (section 2.6). A file excluded by rule (section 5.13) is written to
neither.

The command `lnapgdb-data-collector --fits_files '<glob>'` runs the collection
alone, as a dry run: it validates and discards the result, never touches the
database, and does not read the configuration (so the night-folder rule, the
exclusion rules, the legacy flag, the ignored keywords and the failed-files directories are not
applied); its failed-files log goes to `~/logs/unknown_failed`.

### 5.13 Exclusion by rule

An instrument can keep chosen frames out of the database on purpose, by the
`exclude` entry of its configuration (section 3.1). The mechanism was added on
2026-12-11 for the SPARC4 focus and test frames. Commit `f10d295` (2026-12-14)
removed those SPARC4 rules from the configuration, so no instrument has an
exclusion rule at the baseline of this issue, and new SPARC4 focus and test
frames are ingested again. OBJECT does not exclude a frame in the ingestion:
the exclusions by OBJECT (test, centring, `ls`, `NO_OBJ`, focus) remain in the
legacy synchronisation alone (section 2.5). The mechanism is generic: other
kinds of frame are added by configuration only, by OBSTYPE.

Matching (`data_collector.py:resolve_exclusion_rules`, `exclusion_reason`). Each
rule has `obstype` (a list of OBSTYPE values) and an optional `label`. A file
matches a rule when its `OBSTYPE` card, stripped and upper-cased, is in
`obstype`. OBJECT is not read. An `object_patterns` key is ignored with a
WARNING (`Exclusion rule of '<instrument>': object_patterns ignored`, followed
by the reason that OBJECT is not used to exclude frames), and a rule without
OBSTYPE values is dropped.
The raw header cards are used, before any default or fallback. The rules are
looked up by the lower-cased `INSTRUME` of the header.

Effect on a file (`DataCollector.process_file`, step 4 of section 5.1). The check
comes right after the check of the instrument of the run and before the
night-folder rule, so a focus frame in a misnamed folder is excluded, not
rejected. A matching file:

- is not inserted: the collector returns no row for it;
- is logged at WARNING, once, as
  `File '<path>' excluded from ingestion: <label> (OBSTYPE <value>)`, for
  example `File '<path>' excluded from ingestion: focus frame (OBSTYPE
  FOCUS)` for the entry `"exclude": {"label": "focus frame", "obstype":
  ["FOCUS"]}`;
- is not a failure: it is not written to `failed_fits.log` (section 5.12) nor to
  the batch-level failed-files log, it is not a rejected file and it does not
  change the status of the instrument.

Where it is counted. The result of the file carries `excluded` and `reason`
(`DataCollector.last_results`; `DataCollector.outcome_counts` gives the counts
valid, rejected and excluded of a call). The collector logs, at INFO, how many
files of the batch were excluded; the summary line of a service batch or of a
test run adds `<n> file(s) excluded by rule`; a batch with nothing to insert
says how many files were rejected and how many excluded. The issue log keeps an
`excluded` record per file and an `excluded` count in the `batch` record
(section 7.1). The daily report and the digest count them in a column and a
section of their own (sections 7.2 to 7.5).

The consistency of the other components:

| Component | Treatment of an excluded file |
|---|---|
| Watcher (`file_watcher.py`) | No change. A file is handed out once, when its modification time passes the checkpoint, whatever its outcome; an excluded file is therefore never retried by the service, exactly as a rejected one is not (L-06) |
| `database_checker` | The file is on disk and not in the database, so it would be "missing". For the files that are not in the database, the header is read and the rule applied (`data_collector.py:find_excluded`); excluded files are counted apart and left out of `missing_files_<night>.log` (section 8.1) |
| `retry_missing` | If the missing-files log still lists such a file (log written before the rule), it is logged as excluded, not retried and not written back (section 8.2) |
| `ingest_report` | Own category, not missing, not a failure, no ATTENTION (sections 7.3, 7.4) |
| `insertdb.py` | No change: excluded files never reach the dataframes |

The rule is not retroactive and the software never deletes rows. On 2026-12-11
the schema `dev` held 4274 SPARC4 rows with `OBSTYPE` `FOCUS` (210 of them also
with `foco` or `focus` in `OBJECT`; none had such an `OBJECT` with another
`OBSTYPE`), in 18 nights from 20260919 to 20261208. They were removed the same
day, by a separate explicit decision and after a CSV backup (cascade to the
child table `sparc4`; `dev` then held 234293 SPARC4 rows, none matching the
rule). The test-frame rule followed the same day: `dev` held 2649 SPARC4 rows
whose `OBJECT` contains `test` (`TEST OBJECT` 1761, `test pol` 776, `teste`
104, `test` 8; all `OBSTYPE` `OBJECT`), removed after a CSV backup; `dev` then
held 231644 SPARC4 rows. Rows that match a rule in any other schema stay until
removed the same way (section 9.8, L-17).

## 6. Insertion

### 6.1 Inputs and guarantees

`insertdb.py:InsertDB.insert_batch(primary_df, instrument_df, db_schema)` takes
the two row-aligned dataframes produced by `collect_data`: the primary frame
(model columns, `raw_path`, `ra_deg`, `dec_deg`) and the instrument frame (the
union of the instrument keys of the batch). The target table of each row is the
lower-cased `INSTRUME` (`_instrument_table`); a row without `INSTRUME` raises.
The schema is the argument, or else the configuration value, or `public`.

### 6.2 Batch insertion

In service mode and in test mode the batch is homogeneous, because the
collector refuses other instruments (section 5.1, step 3). The code nevertheless
supports a mixed batch (for example from `retry_missing`, which does not
restrict the instrument): the rows are grouped by child table and each group is
written to its own table with the columns that are not entirely null for the
group.

The sequence, in one database transaction (`engine.begin()`):

1. allocate as many ids as there are rows from the sequence of
   `primary_table.id` in one statement (`_allocate_sequence_ids`: first
   `pg_get_serial_sequence`, then the explicitly named
   `<schema>.primary_table_id_seq`); the ids are assigned to both frames by
   position;
2. append the primary frame to `primary_table` (`DataFrame.to_sql`,
   `if_exists='append'`);
3. for each instrument group, append the rows, restricted to non-empty columns,
   to the instrument table.

On success the log reads `Successfully committed <n> records (Batch mode).` and
`insert_batch` returns `(True, 0)`.

Sequence ids are consumed even when the transaction rolls back (a PostgreSQL
sequence is not transactional), so gaps in `id` are normal and carry no meaning.

### 6.3 Failure of the batch and the row-by-row fallback

Any exception in the batch transaction (a unique violation on `raw_path`, a
column that does not exist, a type or length error, a lost connection) rolls
the whole transaction back and logs
`Batch insertion failed. Reason: ... Falling back to row-by-row insertion to
isolate the bad file(s).` (WARNING). `_insert_row_by_row` then processes each
row in its own transaction: one id from the sequence, one primary row, one
instrument row. A failing row is rolled back alone and does not affect the
others; it is logged at ERROR with its `raw_path` and added to
`last_insert_failures` as `{file, instrument, reason}`. The result is
`(True, 0)` when every row was inserted (also when the batch had failed as a
whole) and `(False, n)` with `n` failed rows otherwise.

A batch of N files in which a single file is already in the database
therefore costs one failed transaction and N single-file transactions; a batch
in which every file is already present (a repeated backfill) produces N
duplicate failures (section 6.4).

### 6.4 Failure records

The reason of a failed row is the first line of the exception text, truncated
to 300 characters (SQLAlchemy appends the full statement after it). A
violation of the constraint `primary_table_raw_path_key` is prefixed `already
in the database (duplicate raw_path):`, so that repeated ingestion of a file is
recognisable. `observation_manager.py:record_ingest_issues` stores each failure
as an `insert_failed` record (section 7.1). If the insertion step itself raises,
every valid file of the batch is recorded as failed with the reason
`Insertion exception: <first line>`.

### 6.5 Transaction and idempotency notes

- Re-running an ingestion over files that are already in the database is safe:
  rows are never duplicated (the unique `raw_path`) and no row is updated; the
  attempt appears as `insert_failed` duplicates in the issue log, and a
  duplicate does not count as a failure in the report when the file is in the
  database (section 7.3).
- Insertion never updates or deletes an existing row. Correcting the content of
  an ingested file requires deleting its primary row (the child row is removed
  by the cascade) and ingesting the file again, or an explicit SQL update
  (section 9.8).
- `DataFrame.to_sql` creates a missing table on its own when `if_exists` is
  `append`. A configured instrument that has no table (`iagpol` at the baseline)
  would therefore be given a table with types inferred by pandas instead of the
  model; such an instrument MUST NOT be ingested before its class exists
  (section 11.1).
- `insertdb.py` as a command (`lnapgdb-insert-db --dataframes P.csv I.csv`)
  reads two CSV files and inserts them with the same code; the CSV round trip
  loses datatypes, so it is a diagnostic tool, not part of the pipeline.

## 7. Issue log and daily report

### 7.1 The issue log

After every collect-and-insert cycle (service batch or test run),
`observation_manager.py:record_ingest_issues` appends JSON Lines to
`~/logs/ingest_issues/<instrument>_<night>.jsonl`, one file per instrument and
night, where the night is the nearest eight-digit folder above the file
(`night_from_path`; `unknown` when there is none) and the instrument is the one
the collector attributed to the file (`unknown` when none). The function never
raises: a failure to write is logged and the ingestion continues. All records
carry `ts`, `mode` (`service` or `test`), `instrument` and `night`.

| `type` | Written | Content |
|---|---|---|
| `batch` | once per (instrument, night) per cycle | `db_schema`, `collected`, `valid`, `rejected`, `inserted`, `insert_failed`, `excluded` (`collected` counts the excluded files; `valid` and `rejected` do not) |
| `aggregate` | once per distinct (level, template, key) | `level` (WARNING, ERROR, CRITICAL), `template` (the message with the key, the offending value and the path replaced by `{key}`, `{value}`, `{file}`; model constants stay), `key`, `count`, up to 5 sample `files` and up to 5 sample `values` |
| `rejected` | once per refused file | `file` and the complete list `messages` of the file |
| `insert_failed` | once per valid file the database refused | `file`, `reason` (section 6.4) |
| `excluded` | once per file kept out of the database by an exclusion rule (section 5.13) | `file`, `reason` |

Templates are produced by `data_collector.py:normalise_issue`; only the quoted
value is replaced, never a bare substring. The files are append-only and are
not rotated by the software; a night that is ingested twice (service plus a
backfill) has records of both cycles, and the report merges them.

### 7.2 What the report does

`ingest_report.py:main` builds, for each instrument of `reporting.instruments`
(or those named by `--instrument`), one report for one night (default:
yesterday, local time) from three sources:

1. **Disk** (`survey_disk`, `list_fits`): every FITS file (`.fits`, `.fit`,
   `.fts`) under the folders named exactly the night in the instrument root,
   per channel; folders whose name is within three days of the night, or in
   the future, are tested with the night-folder rule of section 5.9 on the
   `DATE-OBS` of their first file.
2. **Database** (`query_db_paths`, `query_db_by_filename`): the `raw_path`
   values of the instrument under those folders. The session is set read-only
   and only SELECT statements are issued. The schema name is validated against
   an identifier pattern before it is interpolated.
3. **Issue log** (`load_activity`): the records of the night; records under the
   `unknown` instrument are taken only for files under the root of this
   instrument.

When there is no issue log for the night, the keywords outside the model are
obtained by a header scan of the night's files (`scan_headers`, 8 threads,
primary header only, the same test as the validation) and the sections that
only the log can fill say `Not available: no issue log for this night.`

A file on disk that is not in the database and that an exclusion rule keeps out
of it is "excluded", not "missing". It is recognised first by the `excluded`
records of the issue log and, for the files that have no record and were not
rejected or failed (never attempted), by a header check with the same rule
(`data_collector.py:find_excluded`, 8 threads, primary header only), only when
the instrument has an `exclude` rule.

### 7.3 Status of an instrument

| Status | Condition (`ingest_report.py:build_report`) |
|---|---|
| ATTENTION | At least one of: a problem building the report (raw directory missing, database query failed); a misnamed night folder holding data of the night; files on disk and not in the database ("missing", the files excluded by rule not included); files in the database under a stale path (folder renamed or moved); files rejected, or failed at insertion, and still not in the database; keywords outside the model that are not on `ignored_keywords` (never for a legacy instrument); duplicate `raw_path` rows |
| NO DATA | Nothing on disk, no issue log for the night and none of the conditions above |
| OK | Anything else |
| ERROR | The report could not be built (shown in the digest only; the other instruments are not affected) |

Defaults substituted, blanks nulled and value violations that did not refuse
the file are listed in their own sections but do not change the status. The
same holds for the files excluded by rule (section 5.13): they have their own
column and section and never make an instrument ATTENTION. A file
that was rejected or failed earlier and is now in the database is "resolved"
and no longer counts.

### 7.4 Sections of an instrument report

Summary; Problems; Ingestion activity (one row per batch record, with its
excluded count); Completeness
per channel (disk versus database, per folder, with totals; the files excluded by
rule have their own column and are not counted as missing); Misnamed night
folders; Files on disk not in the database (with the reason: `never attempted`,
`rejected: <message>` or `insert failed: <reason>`); Files excluded from
ingestion by rule (file, reason and whether the issue log or a header check found
it; capped at 50 rows, the full list is in the issue log, not in the CSV);
Ingested under a different
path (`match_moved`: a file on disk that is not in the database under its path
is looked up by file name among the stored paths, and counts as ingested if a
stored path with that name no longer exists on disk); Rejected files (cause:
`misnamed night folder` or `validation / header`); Value or constraint
violations and conversion errors; Defaults substituted and blanks nulled;
Unknown keywords not in the model (for a legacy instrument replaced by a single
explanatory section); Folder anomalies under the raw root; Other warnings and
errors. Messages are classified into these sections by `classify` from the
templates of section 5.2, so a change of a validation message text MUST be
accompanied by a change of `classify`, or the message falls into "Other".
Lists are capped at 50 rows in the body; the full list of missing and moved
files is in the CSV.

### 7.5 Digest and e-mail

`build_digest` combines the instrument reports, in the order of
`reporting.instruments`, into one digest: a status table, the full sections of
the instruments that are ATTENTION or ERROR, one line for each of the others,
and the list of attachments. The digest is OK when no instrument is flagged,
NO DATA when every instrument is, and ATTENTION otherwise. Subject patterns:

```text
[lnapgdb][<schema>] <night> OK: <k> of <n> instrument(s) with data, <in db>/<on disk> ingested
[lnapgdb][<schema>] <night> ATTENTION <flagged>/<n>: <INSTRUMENT> <in db>/<on disk> (<f> failed), ...
[lnapgdb][<schema>] <night> NO DATA: no instrument observed
```

The status table of the digest has an `excluded` column. When files were
excluded by rule, `, <n> excluded` follows the ingested count of the OK subject,
and `<n> excluded` joins the parenthesis of an ATTENTION fragment, after the
failed count.

With `--send`, the digest is sent as a multipart text and HTML message over
SMTP with STARTTLS, with the full HTML report of every instrument that is not
NO DATA attached, and its CSV when it exists. The recipient list comes from the
mail settings file (section 3.3) or from `--to`, which overrides it for tests.
Reports and digest are always saved before sending, under
`~/logs/ingest_reports/`:

| File | Content |
|---|---|
| `<instrument>_<night>_<schema>.txt`, `.html` | Report of one instrument |
| `<instrument>_<night>_<schema>_not_in_db.csv` | Missing and moved files (columns: file, channel, folder, reason, status, database_path), only when there are rows |
| `digest_<night>_<schema>.txt`, `.html` | The digest |

Exit status: 0 on success; 1 when sending failed; 2 on a usage or
configuration error, when every instrument failed, or when the mail settings
are missing or incomplete with `--send`.

Reports are rebuilt from current disk and database state each time; re-running
for a past night after a backfill shows the new state, with the previous
failures marked as resolved.

## 8. Consistency tools

### 8.1 `database_checker`

`lnapgdb-database-checker [--date YYYYMMDD] [--db_schema S]` lists the FITS
files under every configured instrument root that sit in a folder named the
night (any depth), reads the `raw_path` of the rows of that night from the
database and writes the paths that are not in the database to
`~/logs/missing_files_<night>.log` (`DatabaseChecker.run`, `missing_log_path`).
The default night is yesterday. It compares paths, not file names. A file that
is not in the database but that an exclusion rule keeps out of it (section
5.13) is not missing: for the files not in the database the header is read and
the rule applied, and the excluded ones are counted apart (console line
`Arquivos excluidos da ingestao por regra`, attribute `excluded_files`) and left
out of the log. Its console messages are in Portuguese. The schema precedence is
in section 2.7.

### 8.2 `retry_missing`

`lnapgdb-retry-missing --date YYYYMMDD --db_schema <schema>` (or
`--missing-log <file>`) reads that log and re-ingests each existing file on its
own, collecting and inserting one file at a time so that a bad file blocks
nothing. It applies the policies of the configuration (night-folder rule, exclusion
rules, legacy flag, ignored keywords) but does not restrict the instrument and does not
write the issue log.
Files that still fail are written back to the missing-files log and their
reasons appended to `<log>.errors.log`; when all succeed the log is renamed
`<log>.resolved`. A file that an exclusion rule keeps out of the database
(section 5.13) is logged as excluded, not retried, not written back and not
counted as still missing; it is counted in the final line of the run. The schema defaults to `public`: it MUST be given.

For the normal operating case, a backfill with `observation_manager
--test_images` (section 9.6) is preferred because it applies the instrument
restriction, uses parallel processing and writes the issue log that the report
reads.

## 9. Operations

### 9.1 Units

All units are systemd user units, installed in `~/.config/systemd/user` from
`deploy/systemd/` (identical at the baseline) and, for the synchronisation,
from the repository `lna-legacy-data-sync`.

| Unit | Type | Schedule | Behaviour |
|---|---|---|---|
| `lnapgdb-ingest@<instrument>.timer` | timer | Daily at 09:00, `Persistent=true` | Starts the service instance of the same name. Instances enabled: `sparc4` and `cam1` |
| `lnapgdb-ingest@<instrument>.service` | simple | Started by its timer | Working directory `~/Dropbox/lnapgdb`; sources `credentials/env.sh`, then runs `python -m lnapgdb.observation_manager --instrument <instrument> --db_schema dev --scan-window 09:00-16:00 --exit-after-window --state-file ~/.local/state/lnapgdb/watcher_<instrument>.json --verbose --log-level INFO --log-file ~/logs/lnapgdb_ingest_<instrument>.log` with the interpreter of `~/py313`. `TMPDIR` is set to the scratch volume. `Restart=on-failure` after 5 minutes, `RuntimeMaxSec=10h` as a backstop for a hung batch, `MemoryMax=24G`, `MemorySwapMax=8G`. Waits for the network |
| `lnapgdb-ingest-report.timer` | timer | Daily at 16:30, `Persistent=true` | Starts the report service |
| `lnapgdb-ingest-report.service` | oneshot | Started by its timer | Sources `credentials/env.sh`, runs `python -m lnapgdb.ingest_report --send`: yesterday, every reporting instrument, schema of the configuration |
| `bc060-sync.timer` | timer | Daily at 09:30 and 15:00, `Persistent=true` | Starts the BC060 synchronisation |
| `bc060-sync.service` | oneshot | Started by its timer | Runs `bc060_pipeline.py --telescope BC060` in `~/Dropbox/lna-legacy-data-sync`; `MemoryMax=16G`, `MemorySwapMax=4G`; `TMPDIR` on the scratch volume |
| `ze060-sync.timer` | timer | Daily at 09:45 and 15:15, `Persistent=true` | Starts the ZE060 synchronisation |
| `ze060-sync.service` | oneshot | Started by its timer | Runs `bc060_pipeline.py --telescope ZE060` in `~/Dropbox/lna-legacy-data-sync`; the two timers do not overlap |

The scan window and the exit flag make the service a daily job: it starts at
09:00, ingests until 16:00 and exits with status 0 at its next loop pass after
16:00; the timer starts it again the next morning. A restart after a crash
(5 minutes later) outside the window exits immediately without work.

### 9.2 Daily timeline

| Local time | Event |
|---|---|
| 09:00 | Both ingestion timers fire. Each watcher resumes from its state file and scans the newest night directory of its root (night N, written during the previous evening and night, on day N+1) |
| 09:00 to 16:00 | Every 10 seconds the watcher looks for files newer than its checkpoint and each new list is validated and inserted as one batch |
| 09:30 | First BC060 synchronisation of the day: nights before today are copied to the Cam1 raw root; the Cam1 watcher ingests the files as they appear |
| 09:45 | First ZE060 synchronisation of the day: nights before today are copied to the ZE060 target; Cam2 and Cam4 frames are copied, but no ingestion unit reads them yet (section 12, L-18) |
| 15:00 | Second BC060 synchronisation: late files of the last three nights are copied |
| 15:15 | Second ZE060 synchronisation: late files of the last three nights are copied |
| 16:00 | The scan window ends; both services exit |
| 16:30 | The report timer fires: report of yesterday's night (N, on day N+1) for SPARC4 and Cam1, one digest e-mailed |

### 9.3 Installing and enabling

```text
cp deploy/systemd/lnapgdb-ingest@.* deploy/systemd/lnapgdb-ingest-report.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lnapgdb-ingest@<instrument>.timer   # once for sparc4, once for cam1
systemctl --user enable --now lnapgdb-ingest-report.timer
```

Any instrument key of the configuration can be an instance of the template
(section 11.1). For the user units to run when no one is logged in, lingering
MUST be enabled for the account (`loginctl enable-linger`); this was not
checked for this issue. The units read the repository in place, so a change of
the units in `deploy/systemd/` is effective only after copying and
`daemon-reload`.

### 9.4 Monitoring

```text
systemctl --user list-timers --all
systemctl --user status lnapgdb-ingest@<instrument>.service
systemctl --user cat lnapgdb-ingest@<instrument>.service
journalctl --user -u lnapgdb-ingest@<instrument>.service --since today
tail -f ~/logs/lnapgdb_ingest_sparc4.log
```

During the window a healthy service is `active (running)` and the log shows
`Processing <n> new images.` and `Successfully committed <n> records (Batch
mode).` per batch. Outside the window the service is inactive (exited with
success) and its timer shows the next 09:00 run.

### 9.5 Files, logs and state

| Path | Written by | Content |
|---|---|---|
| `~/logs/lnapgdb_ingest_<instrument>.log` | service | Text log of the run (appended across days) |
| `~/logs/ingest_issues/<instrument>_<night>.jsonl` | `observation_manager` | Issue log (section 7.1) |
| `~/logs/ingest_reports/` | `ingest_report` | Reports and digest (section 7.5) |
| `~/logs/failed_files.log` | `observation_manager` | Batch-level failures: time, path, reason |
| `<failed_directory>/failed_fits.log` | `DataCollector` | Paths of rejected files (section 5.12) |
| `~/logs/missing_files_<night>.log`, `.errors.log`, `.resolved` | checker, retry | Section 8 |
| `~/.local/state/lnapgdb/watcher_<instrument>.json` | `FileWatcher.save_state` | Checkpoint: last modification time seen and the files at exactly that time; written atomically (temporary file and rename) |
| `~/logs/bc060_pipeline/`, `~/logs/ze060_pipeline/` and the SQLite state databases under `~` | `bc060_pipeline.py` | Synchronisation logs per night and state; the corrupt-file lists `<telescope>_corrupt_files.tsv` (section 2.5) |
| `models/*.json.bak`, `data/*.bak` | `build_json_tables.py` | Backups of overwritten models (ignored by git) |

### 9.6 Manual backfill and test runs

A night that the services did not ingest (service down, mount down, files
rejected and since repaired, an older night) is ingested with the test mode of
the observation manager. It applies exactly the validation, insertion and
issue-log code of the service, takes the files from a path or glob, and can be
repeated safely (section 6.5).

```text
. credentials/env.sh
python -m lnapgdb.observation_manager --instrument sparc4 --db_schema dev \
    --verbose --log-level INFO --test_images '/mnt/sparc4/*/20261208/*.fits' -n 16
python -m lnapgdb.observation_manager --instrument cam1 --db_schema dev \
    --verbose --log-level INFO --test_images '/mnt/sto01/bc060/<night>/*.fits' -n 16
```

(`--db_schema` is overridden by the configuration value, section 2.7;
`--verbose` is needed for the INFO lines, section 3.4; quote the glob so that
the program, not the shell, expands it.)

Because the run opens every file, it is an image-processing job under the site
operating rule: it MUST be launched in its own transient systemd unit, never
with `nohup`, `&` or a background call of the shell, so that an out-of-memory
kill cannot take down the login session. The scratch directory for temporary
data is `/ssdsto1/data/mnt`. Template (not executed for this issue):

```text
systemd-run --user --unit=lnapgdb-backfill-sparc4-20261208 --collect \
  -p MemoryMax=48G -p MemorySwapMax=16G \
  --setenv=PATH="$PATH" --setenv=VIRTUAL_ENV="$VIRTUAL_ENV" \
  --setenv=TMPDIR=/ssdsto1/data/mnt \
  --working-directory="$HOME/Dropbox/lnapgdb" \
  /bin/bash -c '. credentials/env.sh && exec "$HOME/py313/bin/python" \
    -m lnapgdb.observation_manager --instrument sparc4 --verbose \
    --log-level INFO --log-file "$HOME/logs/backfill_sparc4_20261208.log" \
    --test_images "/mnt/sparc4/*/20261208/*.fits" -n 16'
systemctl --user status lnapgdb-backfill-sparc4-20261208
journalctl --user -u lnapgdb-backfill-sparc4-20261208
```

Check the outcome with the report for that night
(`python -m lnapgdb.ingest_report --night 20261208 --instrument sparc4`, no
`--send`): the new batch record appears under Ingestion activity and files
that are now in the database are marked resolved. The test mode exits with
status 0 even when files fail, so the exit status MUST NOT be used as the
verdict.

To ingest from a checkpoint instead of a glob, the state file can be edited,
but the test mode is preferred. Deleting a state file makes the watcher start
from the newest file on disk: files already present are then never ingested by
the service (F-19).

### 9.7 Schema maintenance

Create the tables of a schema, or apply the ORM declaration to a schema that
lacks them:

```text
python -m lnapgdb.model --db_schema dev
```

Bring an existing schema up to date with the idempotent migrations of section
4.6, optionally computing the derived coordinates of old rows:

```text
python -m lnapgdb.model --db_schema dev --sync-schema --backfill-coords
```

(or `DB_SCHEMA=dev lnapgdb-build-model --sync-schema`). Before running it on
`cyc` or `prod`, take a database backup; the retyping of `"UTDATE"` and of `"CCDTEMP"` rewrites
the tables concerned. The retyping of `"CCDTEMP"` (section 4.6, step 5) was run on `dev` on 2026-12-10. If `--sync-schema` stops with "Cannot make raw_path unique", the
message names example `raw_path` values; remove or correct the duplicate rows
and run it again (nothing was changed). These commands do not process images and
are not subject to the transient-unit rule. `--reset-db` is never part of an
operating procedure.

### 9.8 Correcting or removing ingested rows

There is no update path in the pipeline. To replace the content of a file that
was ingested with wrong data: delete its `primary_table` row (the child row
follows by `ON DELETE CASCADE`) and ingest the file again with the test mode.
A stale `raw_path` after a folder rename (reported by the daily report) is
corrected with an explicit `UPDATE` on `raw_path` for the rows listed in the
CSV of the report; on `dev` the project practice is to correct already synchronised data in place
rather than to run a full re-synchronisation (production may differ).
Such statements are executed by the operator, one schema at a time, after a
`SELECT` that shows exactly the rows affected.

### 9.9 Working tree, branch and promotion

The services run the code and read the models and the configuration from the
working tree `~/Dropbox/lnapgdb`, not from an installed release. Consequences:

- the checked-out branch decides the schema suggestion of section 2.7 (a
  mismatch only produces warnings in a non-interactive run, the configuration
  wins) and uncommitted edits take effect at the next start of a service;
- models, configuration and code are read at process start; a service that is
  running keeps the old ones until it is restarted (a restart at 09:00 picks
  up the changes);
- a change of branch in the working tree changes what the next 09:00 start
  runs; the working tree MUST be on the intended branch, with no half-finished
  edit, before 09:00.

The schemas follow the branches (`dev`, `cyc`, `main`). Promotion of a change
to `cyc` or `prod` means: merge to the branch, create or migrate the schema
with `lnapgdb.model` (section 9.7) using that schema name, set `db_schema` in
the configuration of that deployment, and install the units there. At the
baseline only `dev` is deployed.

## 10. Failure modes and troubleshooting

The first place to look is the report of the night (section 7), which already
classifies most of the cases below, then the issue log, then the text log of
the service. Identifiers are used by the cross-references of this document.

| Id | Symptom | Cause | Where to see it | Action |
|---|---|---|---|---|
| F-01 | Service stops at start with `No valid directories found to monitor` and is restarted every 5 minutes | The raw root does not exist: mount missing, or the `$VARIABLE` of the instrument not exported by `credentials/env.sh` (the watcher prints `WARNING: Directory does not exist`) | service log, `systemctl --user status` | Mount the storage or fix `env.sh`; the next restart picks it up. Files written meanwhile are found by the checkpoint |
| F-02 | Start-up `FileNotFoundError: Model file for <instrument> not found` or `Model name not defined` | Any configured instrument (not only the selected one) has no `model_name` or its file is missing from `models/` | service log | Restore the model file or remove the entry from `config.json` |
| F-03 | Exit status 2, `Unknown instrument '<x>'` | `--instrument` is not a key of `instruments` | console, log | Use the configuration key, lower case |
| F-04 | Files rejected: `is in a misnamed night folder` (CRITICAL) | Folder not `YYYYMMDD`, invalid or future date, or `DATE-OBS` outside folder date and the day after | report section Rejected files and Misnamed night folders; `rejected` records | Rename the folder to the observing night (the report then shows the stale-path case F-12 for rows ingested earlier), then backfill (section 9.6) |
| F-05 | Files rejected: `Key '<k>' is mandatory in the ... model but is missing from the header` (CRITICAL) | The card is absent from the header of the instrument | report section Rejected files | Fix the producer of the header (for Cam1, Cam2 and Cam4, the synchronisation); only if the card is genuinely optional, change `Mandatory` in the CSV (section 11.2). Then backfill |
| F-06 | Files rejected: `... and the column is not nullable` or `is required in the ... model but is missing` | A non-nullable column (for example `DETECTOR`, `PLATESCL` of Cam1, `DATE-OBS`) has a blank, invalid or absent card and no default | report, `rejected` records | As F-05; or give the column a default, or make it nullable (a DDL migration, section 11.2) |
| F-07 | `insert_failed`: `already in the database (duplicate raw_path)` | The file was ingested before (repeated backfill, restart after a crash, watcher reprocessing) | report: not counted as a failure when the file is in the database | None; benign. If the file's content must change, section 9.8 |
| F-08 | `insert_failed` with another database message (value out of range, string too long, not-null violation) | A value that passed validation does not fit the column (the database type is narrower than the validation) | `insert_failed` records give the first line of the message | Correct the model and the column together (section 11.4) |
| F-09 | `insert_failed` for every file of a batch: `column "<K>" of relation "<table>" does not exist` | A keyword was added to a JSON model but the table was not altered | `insert_failed` records, service log | Add the column to the schema (section 11.2), then backfill the batches |
| F-10 | WARNING `Batch insertion failed ... Falling back to row-by-row insertion` | Any exception in the batch transaction; the batch becomes N single transactions | service log | Read the `Reason`; usually F-07 or F-09 |
| F-11 | Report: files `never attempted` in "Files on disk not in the database" | The service was down, the mount was unavailable, the file's modification time is older than the checkpoint (a copy that preserved old times), or it is in an older night that was not the active directory (limitation L-04) | report; service log for the day | Backfill the night (section 9.6) |
| F-12 | Report: `stale database paths (folder renamed/moved)` | A folder was renamed or moved after ingestion; rows keep the old `raw_path` | report section "Ingested under a different path", CSV | `UPDATE` the stored `raw_path` (section 9.8) |
| F-13 | Report: `unclassified keyword(s)`, status ATTENTION | A non-legacy instrument produced a card that is in neither model and not in `ignored_keywords` | report section Unknown keywords | Decide: add it to the model (section 11.2), list it as ignored (section 11.3), or fix the producer |
| F-14 | Report: instrument shows ERROR, or `Database query failed`, or `raw_data_directory ... has an unresolved environment variable` | `env.sh` not sourced by the unit, database unreachable, or `db_schema` not valid | digest, stderr of the report unit | Fix the unit environment or the database; re-run the report for the night |
| F-15 | No digest e-mail | The mail settings file is missing or incomplete (exit 2), the mail server refused (exit 1), or the timer did not run | `journalctl --user -u lnapgdb-ingest-report.service`, `~/logs/ingest_reports/` (the reports are saved before sending) | Fix the settings; re-run `python -m lnapgdb.ingest_report --night <N> --send` |
| F-16 | Service log shows only WARNING and above | `--verbose` missing (the level options do nothing without it) | service log | Add `--verbose` |
| F-17 | A column is NULL although the header has the card | The value was blank (expected), or violated its model: the WARNING and ERROR are in the issue log | report sections "Defaults substituted and blanks nulled" and "Value / constraint violations" | Correct the source, or the model if the constraint is wrong |
| F-18 | `ra_deg` or `dec_deg` NULL | `RA` or `DEC` blank, a sentinel, unparseable, or declination outside +/-90 | WARNING `has RA '<v>' which could not be converted` | Fix the source; `--backfill-coords` fills old rows |
| F-19 | After deleting a state file or the first start, the service ingests nothing that is already on disk | A watcher without state starts at the newest file on disk | service log `Watcher initialized. Starting point` | Backfill with the test mode instead |
| F-20 | `--sync-schema` stops: `Cannot make raw_path unique` | Rows with repeated `raw_path` exist | message with examples | Remove or correct the duplicate rows, run again |
| F-21 | After a crash, files of the last batch appear again | The checkpoint is saved after a batch is handled; a crash in the middle reprocesses it | issue log shows duplicates | None; they fail as F-07 |
| F-22 | Service killed (`MemoryMax` or `RuntimeMaxSec`) | Very large batch or hung network mount | `journalctl --user -u ...` | Backfill the night; adjust the limits in the unit |
| F-23 | Warning that the branch suggests another schema | The working tree branch does not match `db_schema` | service log at start | Check the branch; the configuration wins in a service |
| F-24 | WARNING `File '<path>' excluded from ingestion: <reason>`; the report shows files in "Files excluded from ingestion (by rule)" and an `excluded` count | An exclusion rule of the instrument (`exclude` in `config.json`, section 5.13) matched the file. No rule is configured at the baseline of this issue, so this symptom is not expected | service log, report, `excluded` records of the issue log | None. To change what is excluded, edit `exclude` (section 11.3); a file that must be ingested after all is backfilled once the rule no longer matches it (section 9.6) |

## 11. Extension procedures

All steps are executed first on the `dev` schema and on a copy of the working
tree, and verified with a backfill of a night of real data (section 9.6) and
the report, before the change is committed.

### 11.1 Add an instrument

1. Create the keyword table of the instrument as `models/<instrument>.csv` with
   the columns of section 4.2 and generate `models/<instrument>.json`
   (section 11.2, steps 2 to 4). The file name stem is the lower-case
   instrument key.
2. In `config/config.json`, add the entry under `instruments`: `name`,
   `description`, `raw_data_directory` and `failed_directory` as `$VARIABLE`s,
   `model_name`, and the flags that apply (`legacy`, `enforce_night_folder`,
   `ignored_keywords`). Add the two variables to `credentials/env.sh` (not
   committed). Add the key to `reporting.instruments` to include it in the
   digest.
3. In `model.py:build_models`, add a class for the table (primary key `id`,
   foreign key to `primary_table.id` with `ON DELETE CASCADE`, polymorphic
   identity equal to the `INSTRUME` value in lower case) and add the class to
   the list in `model.py:main`. This is mandatory: without a class, no table is
   created and the first insertion would create one with types inferred by pandas
   (section 6.5). `iagpol` has a configuration entry but no class (the classes
   of the other instruments are listed in `build_models`); it MUST NOT be
   ingested until it has one.
4. Create the table: `python -m lnapgdb.model --db_schema dev` (it does not
   alter existing tables).
5. Make sure the header `INSTRUME` card of the files, lower-cased, equals the
   configuration key; otherwise the file is rejected with step 2 or 3 of section
   5.1, or inserted into a table of another name.
6. Test with `--test_images` on a night, then enable the unit instance:
   `systemctl --user enable --now lnapgdb-ingest@<instrument>.timer`. The
   template needs no change.
7. If the raw layout differs from the two supported by the watcher (section
   2.4), extend `FileWatcher._find_active_directories`.
8. For an instrument whose files come from a synchronisation that rewrites the
   headers (as Cam1, Cam2 and Cam4), set `legacy` and decide whether the synchronisation reads
   the new model (section 4.4).

### 11.2 Add or change a keyword

1. Decide the change with the owner of the header standard. A keyword that is
   not yet part of the LNA DXU header standard
   (`20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx`) is not added to
   the model until the DXU change-control body (CCB) has decided; meanwhile it is
   either left to appear as an unclassified keyword (non-legacy) or listed in
   `ignored_keywords` (section 11.3). The process of the CCB itself is not
   described in the sources reviewed for this document.
2. Edit the CSV of the model (`models/primary_table.csv` for a keyword common to
   all instruments, `models/<instrument>.csv` otherwise): keyword, `Mandatory`
   (`y` or `n`), `INSTRUME` association, `Default` (only if a substitute is
   wanted), `Type` (`string`, `integer`, `float`, `boolean`), `Nullable`,
   `Allowed_Values` (section 5.6 syntax) and `Comment`.
3. Regenerate: `python resources/build_json_tables.py <model>`; review the
   printed sanitising warnings; `git diff models/<model>.json` MUST show only
   the intended entries (a backup `<model>.json.bak` is kept).
4. Commit the CSV and the JSON together; they MUST agree (regenerating from the
   CSV reproduces the JSON byte for byte at the baseline).
5. Migrate the schema: `create_all` does not add columns. For a new keyword, run
   `ALTER TABLE <schema>.<table> ADD COLUMN "<KEYWORD>" <type>` (with `NOT NULL`
   only if the model says `nullable: false` and the table is empty or a default
   is given), on `primary_table` or the instrument table, matching
   `model.py:map_type_to_sqlalchemy` (`string` as varchar, `integer` as
   integer, `float` as double precision, `boolean` as boolean). The migration
   SHOULD be added to `model.py:sync_schema` in the idempotent style of its
   existing steps so that `cyc` and `prod` receive it with
   `--sync-schema`; the pipeline has no generic column-adding migration.
6. If the legacy synchronisation (BC060 or ZE060) must produce the keyword,
   check `bc060_pipeline.py:adapt_headers` (section 4.4) and re-synchronise or
   patch
   the affected nights.
7. Restart the services (or wait for 09:00) so they load the new model, and
   backfill the nights that were ingested without it.
8. Update the sibling interface document of the instrument and, if the keyword
   is common, the DXU standard.

Making a mandatory keyword optional, or the reverse, changes only the CSV and
the JSON (validation), never the database; in the reverse direction every file
that lacks the card is refused afterwards, so verify first with the report of
a real night.

### 11.3 Ignore a keyword, mark an instrument legacy, enforce the night folder, exclude frames

All four are changes of `config/config.json` only and take effect at the next
start of the service and of the report:

- `ignored_keywords`: add the keyword name (case-insensitive). It applies only
  to cards outside the model (section 5.10). Record the decision (who decided,
  why, until when) in the sibling interface document; the list silences the
  keyword in the log and the report.
- `legacy`: set to `true` only for an instrument whose headers are made
  compliant by a separate process that leaves original keywords in place.
- `enforce_night_folder`: set to `true` only when the raw root has the
  `YYYYMMDD` folder discipline and its `DATE-OBS` follows the convention of the
  rule (the date of the folder or of the day after it, observatory at UTC-3,
  section 5.9); otherwise every file is rejected.
- `exclude`: to keep another kind of frame out of the database, add its OBSTYPE
  value to `obstype` of an entry, or add a second object with its own `label`
  to a list; no code change is needed (section 5.13). `object_patterns` is not
  used, because OBJECT never excludes a frame in the ingestion. Test the
  OBSTYPE value against real headers first, because every frame of that
  OBSTYPE is dropped silently. Record the decision like an ignored keyword.
  Rows already ingested are not removed (section 9.8).

### 11.4 Change a datatype or a constraint

- Constraint (`allowed_values`, `default_value`, `mandatory`): CSV, regenerate,
  commit; no database change. Existing rows are not re-validated.
- Datatype or `nullable`: CSV, regenerate, and an explicit migration of the
  column on every schema (`ALTER TABLE ... ALTER COLUMN ... TYPE ... USING ...`,
  `SET` or `DROP NOT NULL`), following the pattern of
  `sync_schema` for `"UTDATE"`, `"EQUINOX"` and `"CCDTEMP"`
  (`_sync_ccdtemp`), which are the precedent cases. Add the step to `sync_schema` so that it is idempotent. Validation uses
  the new type at the next start of the services, so the migration MUST be done
  before the restart.
- Keep the three consumers in step (section 4.3): the JSON read by the
  validation, the column created by the DDL, and the legacy synchronisation.

### 11.5 Add a schema or promote

Create the schema in the database (server administration), run
`python -m lnapgdb.model --db_schema <schema>`, set `db_schema` for that
deployment, and follow section 9.9. The ingestion never creates a schema.

## 12. Known limitations and open points

| Id | Limitation | Evidence |
|---|---|---|
| L-01 | `--log-level` and `--debug` have no effect without `--verbose` | `log_utils.py:setup_logging` |
| L-02 | A timer that fires late (`Persistent=true`, machine off at the scheduled time) reports "yesterday" relative to the day it ran. An ingestion timer that fires after 16:00 starts a service that exits at once, so that day is not ingested until a backfill | `ingest_report.py:main`; `observation_manager.py:main` loop |
| L-03 | The services run from the working tree, on whatever branch is checked out, with uncommitted edits (section 9.9) | unit `WorkingDirectory`; `get_git_branch` |
| L-04 | The watcher scans one active directory per root (flat layout) or per channel (nested layout): the `YYYYMMDD` directory with the newest directory modification time. Two nights modified within one poll interval, or a late file in an older night whose directory time is not the newest, can be missed | `file_watcher.py:_find_latest_directory`, `_find_active_directories` |
| L-05 | New files are recognised by file modification time against the checkpoint; a file copied with its old modification time after the checkpoint passed is not seen | `file_watcher.py:get_new_files` |
| L-06 | Rejected files and failed insertions are not retried by the service: the checkpoint has passed them. They are found by the daily report and recovered by a backfill. Files excluded by rule (section 5.13) are not retried either, by design | `observation_manager.py:main`, `FileWatcher` |
| L-07 | `raw_path` identity: the same file seen under another path is a new row | section 4.7 |
| L-08 | Python 3.12 or later is required by the source although `pyproject.toml` declares 3.10 | section 1.3 |
| L-09 | No generic schema migration: new columns and type changes need an explicit migration per schema (sections 4.5, 11.2). A drift between a model type and its column goes unnoticed: the integer `CCDTEMP` columns rounded fractional temperatures until `sync_schema` retyped them (commit `e09a764`, section 4.6); no other drift has a step | `model.py:sync_schema`, `_sync_ccdtemp` |
| L-10 | `echarpe.json` and `iagpol.json` are not generated from CSV, use the old vocabulary and have placeholder defaults; `iagpol` has no table class; `robocam`, `echarpe` and `iagpol` have no deployed service | section 4.9 |
| L-11 | The batch-level failed-files log lists every path of the batch, not only the failed ones (the files excluded by rule are left out) | `observation_manager.py:main` |
| L-12 | The test mode exits with status 0 whatever the outcome | `observation_manager.py:main` |
| L-13 | The empty channel directory `win_sparc4acs5` of the SPARC4 mount appears as "No folder" in every report; `--check-db` of the observation manager is a stub that only logs an error | `ingest_report.py:build_report`; `observation_manager.py:main` |
| L-14 | A float written to an integer column is truncated silently (`int(3.7)` is 3); a model bound typo removes a constraint with only a WARNING | sections 5.5, 5.6 |
| L-15 | The issue log and the reports are not rotated | section 7.1 |
| L-16 | The unit passes `--db_schema dev` but the value of the configuration file wins; changing only the unit does not change the target schema | `ObservationManager.__init__` |
| L-17 | The exclusion rule is not retroactive: it does not delete rows already ingested. The 4274 focus rows and 2649 test rows of `dev` (counts of 2026-12-11) were removed on that date by separate decisions, after CSV backups; rows that match a rule in another schema, or a rule added later, stay until removed the same way (section 9.8) | section 5.13 |
| L-18 | No ingestion unit exists for `cam2` or `cam4`. Both use the ZE060 raw root (`$ZE060_PATH`), into which Cam1 frames also rotate. A run with `--instrument cam2` or `cam4` rejects the frames of the other instruments found in that root (step 3 of section 5.1, ERROR), so the layout of the root MUST be settled before a unit is added (section 11.1) | `config/config.json`; `data_collector.py:process_file` (step 3) |

### 12.1 Not verified for this issue

- No unit, test run, report, e-mail or schema command was executed; the
  descriptions are from the source code at the baseline, from read-only
  observation of the installed units and of the `dev` schema catalog, and from
  one regeneration of the JSON models into a scratch directory.
- The behaviour of `_sync_ccdtemp` was read from the source; its run on `dev` on 2026-12-10 was not observed for this issue, only the resulting column types (read-only).
- The behaviour of astropy on a checksum mismatch (section 5.1) and the
  lingering setting of the account (section 9.3) were not checked.
- The expansion and the procedure of the DXU CCB are taken from the keyword
  policy of the project and not from a CCB document.
- `resources/adapt_data_sparc4.py`, `resources/adapt_data_bc060.py`, the
  `graveyard/` folder and the processed-data plans were not reviewed.
- The synchronisation (`bc060_pipeline.py`) was read for its model use, its
  schedule and its output folder only; its header-adaptation rules are the
  subject of the Cam1, Cam2 and Cam4 sibling documents.
- The systemd transient-unit template of section 9.6 is the site pattern
  adapted to this program; it was not executed.
- The exclusion rule of section 5.13 was tested on 2026-12-11 on a copy of the
  working tree, with the raw files of the nights 20261007 and 20261008 read only
  and insertion replaced by a stub (no row was written to any schema), and the
  report on the night 20261208 against the empty schema `public`. The service
  units, the e-mail and `retry_missing` on a real missing-files log were not
  run with the rule.
- The ZE060 part of the synchronisation (section 2.5) was read from the README
  of `lna-legacy-data-sync` at commit `0a53488`, and the profile table, the
  corrupt-file path, the sentinel and the FOCRED code of `bc060_pipeline.py`
  were read for this issue. Its header-adaptation and frame-type rules were
  not run.
- The values of `ZE060_PATH` and `ZE060_FAILED_PATH` were not inspected; only
  the names of the variables were checked in `credentials/env.sh`. The tables
  `dev.cam2` and `dev.cam4` were reported for this issue and not queried.
- No ingestion unit, test or schema command was run for `cam2` or `cam4`.

## 13. References

| Document | File name | Purpose |
|---|---|---|
| Guidelines for Producing, Versioning and Storing Documents in the LNA DMS | `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` | Layout of the document control block, versioning rule and upload procedure of this document |
| Document Naming Dictionary and Standard | `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` | Naming formula and System and DocType codes of the file name of this document |
| LNA DXU Header Standards | `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` | The header keyword standard that the data models implement |
| SPARC4 header keywords, interface control | `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` | Keywords, limits and meaning for SPARC4 (the content of `models/sparc4.csv`) |
| Cam1 header keywords, interface control | `20261214_ROBOPD_ICD_Cam1-Header-Keywords_v02.md` | Keywords, limits and meaning for Cam1 (the content of `models/cam1.csv`) |
| Cam1 data model compatibility plan | `20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md` | How the legacy Cam1 headers are brought into the model |
| Cam2 header keywords, interface control | `20261214_ROBOPD_ICD_Cam2-Header-Keywords_v01.md` | Keywords, limits and meaning for Cam2 (the content of `models/cam2.csv`) |
| Cam4 header keywords, interface control | `20261214_ROBOPD_ICD_Cam4-Header-Keywords_v01.md` | Keywords, limits and meaning for Cam4 (the content of `models/cam4.csv`) |
| lnapgdb README | `README.md` (repository `lnapgdb`) | Installation, commands, scheduled ingestion, daily report; source pointer only |
| SPARC4 dev ingestion report | `docs/REPORT-sparc4-dev-ingest-20261208.md` | Record of the first dev ingestion; pointer only |
| BC060 reports | `docs/REPORT-bc060-site-patch-20261210.md`, `docs/REPORT-bc060-resync-backfill-20261210.md` | Record of the BC060 site patch and the re-synchronisation; pointer only |
| Object exclusion removal report | `docs/REPORT-object-exclusion-removal-20261214.md` | Record of the removal of OBJECT from ingestion and of the 0/0 coordinate rule (commit `f10d295`); pointer only |
| Model validation working note | `docs/HANDOFF-model-validation.md` | Working note of the validation rewrite; not controlled, not tracked by git; pointer only |
| lna-legacy-data-sync | `README.md`, `REPORT.md` (repository `lna-legacy-data-sync`) | The legacy synchronisation that feeds Cam1; pointer only |
| Configuration and units | `config/config.json`, `deploy/systemd/lnapgdb-ingest@.service`, `lnapgdb-ingest@.timer`, `lnapgdb-ingest-report.service`, `lnapgdb-ingest-report.timer` | The deployed configuration and unit templates described in sections 3 and 9 |

## Appendix A. Glossary

| Term | Definition |
|---|---|
| Active directory | The `YYYYMMDD` directory that the watcher currently scans (section 2.4) |
| Aggregate | A record of the issue log that counts the messages of one level, template and key |
| ATTENTION, OK, NO DATA, ERROR | Statuses of an instrument in the daily report (section 7.3) |
| Batch | The list of new files handed by the watcher, or by a test run, to one collection and one insertion |
| CCB | Change-control body for the LNA DXU header standard; the expansion of the acronym and its procedure are not given in the sources reviewed |
| Checkpoint | The highest file modification time seen by the watcher, with the files at exactly that time, kept in the state file |
| Child table | The table of one instrument, one row per row of `primary_table` |
| Collector | `DataCollector`, the component that reads headers and validates them |
| Digest | The single daily e-mail that summarises all instruments |
| DXU | The LNA header standard family named in the standard file `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` |
| Excluded file | A file kept out of the database on purpose by an `exclude` rule; not a rejection, not a failure, not "missing" (section 5.13) |
| Fallback | The three-way rule applied to an unusable value: default, NULL or refusal (section 5.2) |
| Ignored keyword | A header card outside the model, named in `ignored_keywords`, dropped without a WARNING (section 5.10) |
| Issue log | The JSON Lines files `~/logs/ingest_issues/<instrument>_<night>.jsonl` |
| Legacy instrument | An instrument flagged `legacy` whose out-of-model cards are ignored silently (Cam1, Cam2, Cam4) |
| Mandatory | Model attribute `y`: the card MUST be in the header (section 5.4) |
| Model | The JSON description of the keywords and columns of the primary table or of an instrument table |
| Night folder | A folder named `YYYYMMDD` holding the files of one observing night |
| Primary table | The parent table, with the keywords common to all instruments and the out-of-model columns |
| `raw_path` | The absolute path of the raw file; the unique identity of an ingested row |
| Rejected file | A file refused by validation; no row is produced |
| Scan window | The local-time interval in which the service processes new files |
| Schema | A PostgreSQL schema (`dev`, `cyc`, `prod`, `public`) holding one copy of the tables |
| Service mode, test mode | The two modes of `observation_manager` (section 2.6) |
| State file | The JSON checkpoint of a watcher |
| Telescope profile | The settings of one telescope in the synchronisation: raw tree, target, state database and log directory (BC060, ZE060; section 2.5) |
| Transient unit | A systemd unit created on demand with `systemd-run`, used for manual jobs that open many images |
| Watcher | `FileWatcher`, the component that discovers new files by modification time |

## Appendix B. Command-line options of the main tools

`observation_manager` (`python -m lnapgdb.observation_manager`):

| Option | Meaning |
|---|---|
| `--instrument NAME` | Mandatory. The one instrument of the run |
| `--config FILE` | Configuration file inside `config/` (default `config.json`) |
| `--db_schema S` | `public`, `dev`, `cyc` or `prod`; overridden by `db_schema` of the configuration |
| `--test_images PATH_OR_GLOB ...` | Test mode: ingest these files once and exit |
| `--nprocs N`, `-n N` | Processes of the test mode (default 1); ignored by the service |
| `--watch-dir DIR ...` | Watch these directories instead of the configured root |
| `--cadence SECONDS` | Poll interval (default 10) |
| `--scan-window HH:MM-HH:MM` | Local-time window of the service (default 10:00-16:00); start MUST be earlier than the end |
| `--exit-after-window` | Exit after the window ends instead of waiting for the next day |
| `--state-file FILE` | Watcher checkpoint file; without it the watcher starts from the newest file at each start |
| `--avoid_work_hours` | Passed to the watcher as `exclude_today_dir`; no practical effect (the watcher sets the option true in every case, and the active directories have eight-digit names) |
| `--log-file FILE`, `--log-level L`, `--verbose`, `--debug` | Logging (section 3.4) |
| `--failed-files-log FILE` | Batch-level failed-files log |
| `--test`, `--check-db`, `--date`, `--storage_dirs` | Accepted; no operational effect |

`ingest_report` (`python -m lnapgdb.ingest_report`): `--night YYYYMMDD` (default
yesterday), `--instrument NAME ...` (subset of `reporting.instruments`),
`--db_schema S`, `--config FILE`, `--send`, `--to ADDRESS ...` (recipients, for
tests).

`lnapgdb.model` (`lnapgdb-build-model`): `--db_schema S`, `--sync-schema`,
`--backfill-coords`, `--reset-db` (destructive, interactive).

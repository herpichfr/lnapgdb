# 🌌 LNADB – LNA Observations Database
Postgresql database for LNA observations

## 📖 About the Project

O **BancoINA** is a system designed for the storage, organization, and management of astronomical data in the **FITS (Flexible Image Transport System)** format.

The project aims to facilitate the ingestion, querying, and retrieval of astronomical data while preserving the metadata required for scientific research and long-term data management.


## ✨ Features

- Import FITS files
- Automatic extraction of FITS headers
- Storage of metadata in PostgreSQL
- Query and retrieval of stored data
- Visualization of file information



## 🛠 Technologies

- Python
- PostgreSQL



## 📂 Project Structure

```text
lnapgdb/
│
├── config/
├── credentials/
├── data/
├── figures/
├── lnapgdb/         # installable Python package (was "src/")
├── models/
├── resources/
├── tests/          # pytest suite (no database or network)
├── venv/
├── LICENSE
├── pyproject.toml
├── README.md
└── ...
```



## 🚀 Getting Started

### 1. Clone the repository

```bash
git clone https://github.com/herpichfr/lnapgdb.git
```

### 2. Navigate to the project directory

```bash
cd lnapgdb
```
### 3. Create and activate a virtual environment

```bash
python3 -m venv venv
source venv/bin/activate
```

> ⚠️ Do not create the virtual environment or run any of the commands below
> as `root`, and never invoke them with `sudo`. The tool refuses to start
> when it detects either, since it writes logs and inserts data on behalf of
> the regular observing account, not `root`.

### 4. Install the package

Installing in **editable** mode is the supported method, since the tool
resolves `config/`, `credentials/` and `models/` relative to the location of
the `lnapgdb/` package on disk — keep the git checkout in place after
installing.

```bash
pip install -e .
```

This reads all dependencies from `pyproject.toml` and also installs a set of
console commands onto your `PATH` (inside the virtualenv):

- `lnapgdb-observation-manager`
- `lnapgdb-data-collector`
- `lnapgdb-database-checker`
- `lnapgdb-insert-db`
- `lnapgdb-retry-missing`
- `lnapgdb-build-model`
- `lnapgdb-ingest-report`

`pip install -r requirements.txt` still works too — it simply runs the same
editable install.

### 5. Configure the database

- Create the PostgreSQL database.

- Import the SQL schema (if available).

- Configure the required environment variables.

- Add machine-specific credentials to `credentials/db_config.json` (this
  directory is gitignored and never committed).

- `primary_table` carries two derived, indexed columns in addition to the
  raw `RA`/`DEC` header strings: `ra_deg` and `dec_deg`, decimal degrees
  (double precision), populated automatically during collection. `RA` and
  `DEC` always keep the header text; `ra_deg`/`dec_deg` are NULL only when the
  value is void or cannot be parsed. A header 0/0 (`00:00:00`/`00:00:00`,
  `+00:00:00` or `-00:00:00`) is conformant, since the telescope can point
  there, and is stored as 0.0/0.0. On a
  schema created fresh with `lnapgdb-build-model` they are already present.
  On an existing schema, run the one-time migration instead:

  ```bash
  DB_SCHEMA=dev lnapgdb-build-model --sync-schema --backfill-coords
  ```

  `--sync-schema` idempotently adds the columns and their indexes (safe to
  re-run); `--backfill-coords` computes `ra_deg`/`dec_deg` for rows that
  predate the change (also safe to re-run).

### 6. Run the project

```bash
lnapgdb-observation-manager --instrument sparc4
# equivalent to: python -m lnapgdb.observation_manager --instrument sparc4
```

Either `--instrument` or `--source` is required (they are mutually
exclusive). `--instrument` ingests exactly **one** instrument (a key of
`instruments` in `config/config.json`), so data from different instruments are
never mixed. When watching, all the raw directories of that instrument are
monitored (see below). Files whose `INSTRUME` header resolves to another
instrument are rejected, logged as an error and reported, never inserted. An
unknown instrument or source aborts the run with exit code 2. Frames that an instrument's
`exclude` rule keeps out of the database are neither inserted nor failures
(no instrument has one at present): see "Exclusion rules" below.

**Shared raw roots (`sources`).** CAM1, CAM2 and CAM4 can each be written to
either 60 cm root (`$BC060_PATH`, `$ZE060_PATH`) at any moment, a camera
change in the middle of a night included. The top-level `sources` section of
`config/config.json` names those roots and the instruments that can show up in
them; the `INSTRUME` header of each file (normalised by the sync to `Cam1`,
`Cam2` or `Cam4`) tells which one a file belongs to, whatever the root:

```json
"sources": {
  "bc060": {"raw_data_directory": "$BC060_PATH", "failed_directory": "$BC060_FAILED_PATH",
            "instruments": ["cam1", "cam2", "cam4"]},
  "ze060": {"raw_data_directory": "$ZE060_PATH", "failed_directory": "$ZE060_FAILED_PATH",
            "instruments": ["cam1", "cam2", "cam4"]}
}
```

The raw roots of an instrument are its own `raw_data_directory`, if it has
one (SPARC4, ECHARPE, ...: they behave as before), plus the root of every
source that lists it; `lnapgdb/sources.py` resolves them for every consumer
(watcher, collector, report, database checker). `config/` holds `$VARIABLES`
only, never a literal path.

- `--source bc060` (or `ze060`) watches that root and ingests every file whose
  `INSTRUME` is one of the instruments of the source, each validated with its
  own camera's model, `legacy` flag, `ignored_keywords` and `exclude` rules and
  inserted for its camera. A file with any other `INSTRUME`, or none, is
  rejected as an error (reported under `unknown`), never inserted.
- A frame that fails is logged (`failed_fits.log`) in the `failed_directory` of
  **its camera**, whatever the root it came from: a failing Cam1 frame of the
  ZE060 root goes to `$BC060_FAILED_PATH`. A frame of no camera goes to the
  `failed_directory` of its source.
- `--instrument cam1` stays available for manual runs: it scans all the roots
  of CAM1 and skips, silently, a file whose `INSTRUME` is a sibling (an
  instrument that shares any root with it: DEBUG, plus one INFO line with the
  count). It is not an error, not rejected, and never reaches the failed-files
  log, the issue log or the report. An `INSTRUME` that is none of them is
  rejected. Known limit of that manual mode: with several roots the watcher
  keeps a single modification-time checkpoint for all of them.
- `ingest_report` stays per camera: a camera's files on disk are those of all
  its roots whose `INSTRUME` is not a sibling's, so the report of CAM4 does not
  count the CAM2 files as missing. It reads the issue log by `INSTRUME` (not by
  ingestion unit), and costs one header read per file for the instruments that
  have siblings (SPARC4 is read as before); a file that cannot be opened or has
  no `INSTRUME` stays in the survey of all of them.
- `database_checker` scans each root once, and `retry_missing` routes every
  file by its own `INSTRUME`.

```bash
python -m lnapgdb.observation_manager --instrument sparc4 --db_schema dev --test --test_images '/mnt/sparc4/*/20261208/*.fits' -n 16
python -m lnapgdb.observation_manager --instrument cam1 --db_schema dev --test --test_images '/mnt/sto01/bc060/<night>/*.fits' -n 16
python -m lnapgdb.observation_manager --source ze060 --db_schema dev --test --test_images '/mnt/sto01/ze060/<night>/*.fits' -n 16
```

### 📄 Logs

All log files (main run logs, failed-file logs, missing-file reports, etc.)
are written to a `logs/` folder in the **home directory of the user running
the code** (`~/logs`), which is created automatically if it doesn't exist
yet. Log files are never written inside the package/installation directory.

### Scheduled ingestion (`lnapgdb-ingest@.service` / `.timer`)

`deploy/systemd/lnapgdb-ingest@.{service,timer}` is a template with one
instance per instrument that has a raw root of its own (`sparc4`). The timer
starts `lnapgdb-ingest@sparc4.timer` at 09:00; the service watches the
instrument's raw-data root and stops scanning at 16:00
(`--scan-window 09:00-16:00 --exit-after-window`). It resumes from its
checkpoint at the next start (`--state-file
~/.local/state/lnapgdb/watcher_<instrument>.json`), so files written while the
service was down are not skipped. Ingestion writes to schema `dev`.

Install (the service reads `credentials/env.sh` for the raw-data mount points):

```bash
cp deploy/systemd/lnapgdb-ingest@.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lnapgdb-ingest@sparc4.timer
```

The 60 cm roots use the second template,
`deploy/systemd/lnapgdb-ingest-source@.{service,timer}`, with one instance per
**source** (`bc060`, `ze060`): it runs `observation_manager --source %i`, so
each root unit ingests any of CAM1, CAM2 and CAM4 found there. Same window
(09:00-16:00), same `Restart`/memory settings, checkpoint
`~/.local/state/lnapgdb/watcher_<source>.json` and log
`~/logs/lnapgdb_ingest_<source>.log`. Source names never collide with
instrument names. Do not run `lnapgdb-ingest@cam1/cam2/cam4` together with
them: both would ingest the same files.

```bash
cp deploy/systemd/lnapgdb-ingest-source@.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lnapgdb-ingest-source@bc060.timer lnapgdb-ingest-source@ze060.timer
```

A root unit that starts with no state file skips what is already on disk (no
backfill); to continue from the checkpoint of the unit it replaces, copy
`watcher_cam1.json` to `watcher_bc060.json` (same root, same format) while the
old unit is stopped.

The three options used here are new in `observation_manager`:
`--scan-window HH:MM-HH:MM` (default `10:00-16:00`, the local-time window in
which new files are processed), `--exit-after-window` (exit cleanly once the
window has ended instead of waiting for the next one) and `--state-file PATH`
(JSON checkpoint file; without it the watcher starts from the newest file as
before).

#### STELES daily ingestion (`lnapgdb-ingest-steles`)

`deploy/systemd/lnapgdb-ingest-steles.{service,timer}` runs
`resources/ingest_steles_daily.py` once a day, at 09:30. The job lists
`$STELES_PATH/<YYYYMMDD>/*.fits`, takes the files that have no STELES row in
schema `dev`, converts their headers **in place**
(`resources/adapt_data_steles.py`, the exception authorised for
`/mnt/sto01/SOAR/raw`), ingests them with `observation_manager --test` and
checks that each one now has a row. A file modified less than 15 minutes ago
(`--settle-minutes`) may still be being copied and is left for the next run.
The job exits with status 1, leaving the unit failed, when a conversion fails,
a converted file has no row or the ingestion returns an error.

STELES has no `lnapgdb-ingest@` instance: the frames must be converted before
they are ingested, and the watcher ingests continuously from 09:00 to 16:00,
so a frame copied in during the day would be ingested unconverted.

Install:

```bash
cp deploy/systemd/lnapgdb-ingest-steles.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lnapgdb-ingest-steles.timer
```

To run it by hand, start with a dry run, which reads the files and the database
but converts and ingests nothing:

```bash
. credentials/env.sh   # $STELES_PATH
python resources/ingest_steles_daily.py --dry-run
systemctl --user start lnapgdb-ingest-steles.service   # the real run
```

The job logs to the journal (`journalctl --user -u lnapgdb-ingest-steles`) and
to `~/logs/steles_daily_ingest.log`; the log of `observation_manager` goes to
`~/logs/lnapgdb_ingest_steles.log`. A `--db-schema` other than the `db_schema`
of `config/config.json` is accepted only with `--dry-run`, because
`observation_manager` writes to the schema set in that file.

### Files not archived (`not_archived` table)

`<schema>.not_archived` lists the files that were seen but not ingested, for
whatever reason (rejected, excluded as test/focus/bad, corrupted, duplicate
`.fits`/`.fits.gz`, refused by the database), so that the raw data can be
sanitised later without searching the logs. Text files and observers' notes
(`.txt`, `.log`, `.cfg`, documents, editor leftovers, files with no extension)
are left out. The table is for background queries only: no archive view or web
page exposes it.

Columns: `name`, `location` (directory), `year`, `month`, `day` (of the night,
empty when it cannot be told) and `reason`; one row per (`location`, `name`),
holding the latest reason.

Create it once per schema, before the first run (`python -m lnapgdb.model -s
dev`). `observation_manager` (service and `--test_images` runs),
`retry_missing` and the STELES daily job then feed it as they run, and remove
the rows of the files they ingest. A failure to write it is only a warning.
What was logged before, or by the other sync tools, is loaded by hand:

```bash
python -m lnapgdb.not_archived load-issues --dir ~/logs/ingest_issues
python -m lnapgdb.not_archived load-pipeline \
    --state ~/ze060_pipeline_db/pipeline_state.db --logs ~/logs/ze060_pipeline
python -m lnapgdb.not_archived load-legacy --state ~/legacy_sync_db/legacy_sync.db
python -m lnapgdb.not_archived prune   # drop the files now in primary_table
```

`load-issues` leaves out, and removes from the table, the logged files that no
longer exist (e.g. renamed by a later sync). Files under a mount that does not
answer or is not mounted are kept. `--no-exists-check` skips the check.

Each command takes `--schema` (the `db_schema` of `config/config.json`
overrides it) and `--dry-run`, which prints the counts and five sample rows
without connecting to the database. Every load ends with a prune.

```sql
SELECT reason, count(*) FROM dev.not_archived GROUP BY reason ORDER BY 2 DESC;
```

#### Disk sweep

The watcher skips some files silently (older night folders, files present
before its first start, other extensions such as `.fits.gz`). `sweep` walks the
raw roots of every source and instrument of the config file and records each
file that is neither in `primary_table` nor already in `not_archived`, as
`never ingested (found by the sweep)` or `not a FITS file (found by the
sweep)`. A reason recorded before is kept. It also removes the rows of files
that are gone, and prunes.

```bash
. credentials/env.sh   # raw-data mount points
python -m lnapgdb.not_archived sweep --dry-run          # count only
python -m lnapgdb.not_archived sweep
python -m lnapgdb.not_archived sweep --root /some/dir   # these roots only
```

A root, or a mount inside one, that does not answer or is not mounted is
skipped and its rows are kept. Hidden directories and symbolic links are not
followed. Files modified in the last `--min-age-days` (2) are left to the
ingestion. With `--dry-run` the database is not read either, so the count
includes the files already archived. More roots can be listed in an optional
`sweep_roots` key of the config file (a list of `$VARIABLE` strings). The
sources and instruments named in `sweep_skip` are not swept (`robocam`, whose
folder holds processing products and has no ingestion running).

`deploy/systemd/lnapgdb-not-archived-sweep.{service,timer}` runs it on 1 March
and 1 September (the peak hosts are off from December to February). Install:

```bash
cp deploy/systemd/lnapgdb-not-archived-sweep.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lnapgdb-not-archived-sweep.timer
```

### Processed data loader (`load-processed`)

`python -m lnapgdb.load_processed` loads what robo43 delivers (a night
directory with its `manifest.json`) into the processed tables; see
`docs/DESIGN-processed-loader.md` for the tables and the load rules. It is
started in two ways: by robo43 after each night, and by a daily sweep that
loads whatever that missed.

Set the root of the delivered nights (robo43 `delivery.archive_root`) in
`credentials/env.sh`; `processed.output_roots` of `config/config.json` names
the variable:

```bash
export LNAPGDB_PROCESSED_ROOT=/path/to/delivered/nights
```

**The wrapper** `deploy/bin/load-processed` runs the loader in a transient
systemd user unit (`lnapgdb-load-processed-<night>-<time>-<pid>`,
`MemoryMax=16G`, `MemorySwapMax=8G`, `TMPDIR=/ssdsto1/data/tmp`), after reading
`credentials/env.sh` of its own repository. It takes the loader's arguments,
waits, and returns its exit status: 0 loaded or already loaded, 1 manifest
rejected, 2 usage or database error, or no user systemd instance. A job that
runs without a login session needs `loginctl enable-linger`.

To have robo43 call it, set in the robo43 configuration used for the deliveries
(an absolute path: robo43 runs no shell, so `~` and `$VARIABLES` are not
expanded):

```toml
[db]
loader_command = "/absolute/path/to/lnapgdb/deploy/bin/load-processed"
```

robo43 calls `<loader_command> <manifest.json>`, waits for it and only logs the
exit status.

**The daily sweep** `deploy/systemd/lnapgdb-load-processed-sweep.{service,timer}`
runs `load-processed --sweep` at 14:00 (up to 30 minutes later). It loads every
unloaded manifest of every night under the output roots, skips the nights
without a `manifest.json` and the roots that do not answer, goes on after a
night that fails, runs `--resolve`, removes the `load_processed_*` directories
that killed loaders left in `TMPDIR` and warns when the disk of the source
tablespace has less than 20 % free. The unit is left failed when a manifest is
rejected, something fails or a path is skipped, an output root that does not
exist yet included.

Install (the service expects the repository in `~/Dropbox/lnapgdb`):

```bash
cp deploy/systemd/lnapgdb-load-processed-sweep.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lnapgdb-load-processed-sweep.timer
```

By hand:

```bash
deploy/bin/load-processed --status
deploy/bin/load-processed /path/to/night          # one night
systemctl --user start lnapgdb-load-processed-sweep.service
journalctl --user -u lnapgdb-load-processed-sweep
```

The output of the wrapper goes to the terminal (or to the caller), not to the
journal.

#### Releases

A release is a named set of products, their catalogues and polarimetry
sequences. Once frozen it never changes, and its files and sources are kept.

```bash
deploy/bin/load-processed --release dr1 -s dev --dry-run \
    --select night=20260101-20260131 instrument=SPLUSINST
deploy/bin/load-processed --release dr1 -s dev --description "First release" \
    --select night=20260101-20260131 instrument=SPLUSINST
deploy/bin/load-processed --releases -s dev
deploy/bin/load-processed --freeze dr1 -s dev --dry-run
deploy/bin/load-processed --freeze dr1 -s dev
deploy/bin/load-processed --drop-release dr1 -s dev   # only if not frozen
```

`--select` takes `night=` (nights or ranges), `instrument=`, `programme=`
(`PROPID`) and `telescope=`. Values are separated by commas. Running
`--release` again adds to the release and takes newer versions.

`--freeze` refuses a release with a missing or changed file, a catalogue
without all its sources, or a frame (or sequence input) without a raw frame.
`--allow-unlinked` accepts the last one. It then makes the views `release_dr1_frames`,
`release_dr1_sources` and, with polarimetry, `release_dr1_sequences`. The web
roles have no access to them.

### 📧 Daily ingestion report

`python -m lnapgdb.ingest_report` (or `lnapgdb-ingest-report`) builds the
ingestion report of every instrument listed in `reporting.instruments` of
`config/config.json` (SPARC4 and CAM1) for one night and, with `--send`,
e-mails ONE daily digest of all of them. For each instrument it cross-checks
the raw files on disk, the rows in the database (read only) and the issue log
that `observation_manager` writes to
`~/logs/ingest_issues/<instrument>_<night>.jsonl`, and always saves its report
as `.txt` and `.html` (plus a `.csv` of the files missing from the database,
or recorded there under a different path) in `~/logs/ingest_reports/`, next to
the digest (`digest_<night>_<schema>.txt` and `.html`).

```bash
. credentials/env.sh   # raw-data mount points
python -m lnapgdb.ingest_report                              # yesterday, all reporting instruments, build and save only
python -m lnapgdb.ingest_report --night 20261207 --instrument sparc4 cam1 --db_schema dev
python -m lnapgdb.ingest_report --night 20261207 --send --to me@example.org   # e-mail to a test recipient
```

Options: `--night YYYYMMDD` (default yesterday), `--instrument NAME [NAME ...]`
(default: every instrument in `reporting.instruments`, in that order; each name
must be listed there), `--db_schema`, `--config`, `--send`, `--to` (overrides
the recipients in `smtp.json`). The e-mail is always the digest, also when a
single `--instrument` is given. Its body has a status table with one row per
instrument, the full detail of the instruments that need attention, one line
for each of the others and the list of attachments (the full HTML report of
each instrument with data, plus its `.csv` when present). The subject stays
short however many instruments are reported, e.g.
`[lnapgdb][dev] 20261207 OK: 2 of 2 instrument(s) with data, 2131/2131 ingested`
or `[lnapgdb][dev] 20261207 ATTENTION 1/2: SPARC4 1060/1067 (2 failed)`. An
instrument is `OK`, `ATTENTION` when a file is missing, rejected or failed to
insert, or a keyword appears that is neither in the model nor on the
instrument's `ignored_keywords` list, `NO DATA` when it did not observe (no file on disk and no issue log
for the night; the whole digest is `NO DATA` when every instrument is), or
`ERROR` when its report could not be built (this never prevents the others
from being reported). A misnamed night folder (see below) whose files are dated on the
reported night (e.g. `20271207` for `20261207`) is not counted in that night:
it gets its own section, with how many of its files are in the database
anyway, and turns the status to `ATTENTION`; misnamed folders of other nights
are listed under the folder anomalies. A file already in the database but under a
different `raw_path` (folder renamed or moved after ingestion) is found by its
file name among the stored `raw_path`s (the `FILENAME` card is not unique: the
legacy data repeat it, e.g. `X.fits` and `X.001.fits`; the identity of an
ingested file is its unique `raw_path`), counted as ingested, listed in its own
section and turns the status to `ATTENTION` until the stored `raw_path` is
updated. Of several rows with the same file name only one whose stored path no
longer exists on disk is taken, each at most once.

The `ignored_keywords` list of an instrument in `config/config.json` (SPARC4:
`WPPOSSEQ`, `SDKVRSN`, `HWSYNC`, `TFOCSTAT`, engineering keywords) leaves the
listed header keywords out of the check entirely, until further notice: outside
the model they are ignored at ingestion (DEBUG, never a WARNING, so they never
reach the issue log) and are neither reported nor make the instrument
`ATTENTION`. When the night has no issue log, the
header keywords outside the model are taken from a scan of the primary headers
of the night's files (marked as such in the report), and the sections that only
the issue log can fill say "Not available: no issue log for this night".

An instrument with `"legacy": true` in `config/config.json` (CAM1, CAM2 and
CAM4, with all their variations) is made model-compatible by a separate sync
pipeline that leaves the original legacy keywords in the header, so only its
data-model keywords are tracked. Its header keywords outside the model are
ignored silently at ingestion (logged at DEBUG, never a WARNING, so they do not
reach the issue log); in the report the two keyword sections are replaced by a
single "Keywords outside the model" note and these keywords never make the
instrument `ATTENTION`. SPARC4 and any other non-legacy instrument keep the
behaviour described above.

#### Night-folder policy

An instrument with `"enforce_night_folder": true` in `config/config.json`
(SPARC4) only ingests files that sit under its `raw_data_directory` in a
correctly named night folder: the nearest parent folder is named `YYYYMMDD`,
is a valid date, is not in the future, and the `DATE-OBS` of the header (when
present) is that date or the following one (OPD is UTC-3). Any other file is
rejected with a CRITICAL message "is in a misnamed night folder" (recorded in
the issue log as a rejected file, listed with the cause "misnamed night
folder" in the report). Files outside the raw directory are not checked.

#### Exclusion rules (frames kept out of the database)

An instrument can have an `"exclude"` entry in `config/config.json` that keeps
chosen frames out of the database on purpose. It is one object, or a list of
objects, each with `"obstype"` (list of OBSTYPE values, compared upper-cased)
and an optional `"label"` that names the rule in the log. A file matches when
its OBSTYPE is listed. OBJECT is never used to classify or exclude a frame:
an `"object_patterns"` key is ignored with a WARNING.

No instrument has rules at present. SPARC4 ingests every frame in a correctly
named night folder, focus and test frames included. The Cam1 frames that must
stay out (test, calagem, focus) are never copied to the synced directory by
the legacy sync, so they never reach ingestion. A rule would look like this:

```json
"exclude": {"label": "focus frame", "obstype": ["FOCUS"]}
```

A matching file is not inserted and is logged at WARNING with the reason, for
example `File '<path>' excluded from ingestion: focus frame (OBSTYPE FOCUS)`.
It is not a failure: it is not written to `failed_fits.log` nor to
`failed_files.log`, it is not a rejection and it never makes an instrument
`ATTENTION`. Where totals are reported it is a category of its own:

- the run summaries of `observation_manager` (service and `--test_images`) and
  of the collector say how many files were excluded;
- the issue log has one `excluded` record per file (with the reason) and an
  `excluded` count in each `batch` record;
- the daily report has an `excluded` column in the completeness table and in
  the digest, a section "Files excluded from ingestion (by rule)" and, for the
  files on disk that are not in the database, finds the excluded ones by the
  issue log and, failing that, by their header, so they are never listed as
  missing. They are not in the CSV.

The watcher does not retry an excluded file (nor a rejected one): files are
handed out once, by modification time. `lnapgdb-database-checker` does not list
an excluded file as missing (it counts it apart) and `lnapgdb-retry-missing`
does not retry it. To exclude more kinds of frame (test or centring frames, for
example) add an OBSTYPE value or a pattern, or another object with its own
`label` in a list, to `config/config.json`; no code change is needed. Rows
ingested before a rule existed stay in the database. The dry-run command
`lnapgdb-data-collector` does not read the configuration, so it applies no
exclusion.

Sending needs `credentials/smtp.json` (gitignored; never commit it). Without
it, or if a key is missing, `--send` saves the report files, then fails with a
message and a non-zero exit status.

```json
{
  "host": "smtp.gmail.com",
  "port": 587,
  "username": "sender@example.org",
  "password": "<google app password>",
  "from": "sender@example.org",
  "to": ["recipient1@example.org", "recipient2@example.org"]
}
```

`host` and `port` default to `smtp.gmail.com` and `587` (STARTTLS). For Gmail
the password must be an app password, not the account password.

To send the digest every day at 16:30 (after the 09:00-16:00 ingestion window),
install the user timer from `deploy/systemd/`. It reports every instrument in
`reporting.instruments`; to add one to the digest, add its name there:

```bash
mkdir -p ~/.config/systemd/user
cp deploy/systemd/lnapgdb-ingest-report.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lnapgdb-ingest-report.timer
systemctl --user list-timers lnapgdb-ingest-report.timer
```

### T80S raw downloader (`resources/get_raw_T80S_imgs.sh`)

Fetches the T80S raw frames of an object for the given nights from the T80S
server (`jgetlist.py` query over ssh, files pulled with scp), with the bias
frames of that night and the previous nine and the skyflats closest in time
for the observed filters. Frames copied into the archive (`$SPLUSINST_PATH`)
have their headers converted in place to the `splusinst` model
(`resources/adapt_data_t80s.py`) and are then ingested into `dev` in a
transient systemd unit (logs in `~/logs/t80s_header_convert.log` and
`~/logs/lnapgdb_ingest_splusinst/`). A download into another directory
(`-d`) is neither converted nor ingested.

Site settings are read from `credentials/env.sh` (never committed):

| variable | meaning |
|---|---|
| `T80S_REMOTE` | ssh host (alias in `~/.ssh/config`) of the T80S server |
| `T80S_REMOTE_ENV` | shell commands run on the server before `jgetlist.py` (its config and environment) |
| `T80S_REMOTE_IMAGES` | root of the night folders of raw images on the server |
| `SPLUSINST_PATH` | local T80S raw archive (also the `splusinst` raw directory) |
| `LNAPGDB_PYTHON` | Python interpreter with lnapgdb installed |
| `LNAPGDB_TMPDIR` | `TMPDIR` of the ingestion unit |

```bash
resources/get_raw_T80S_imgs.sh -o MC0087 -n 20261024            # one night
resources/get_raw_T80S_imgs.sh -o MC0087 -l nights.txt --dry-run # list only
```

### Tests

```bash
pip install -e '.[test]'
python -m pytest
```

The suite in `tests/` needs no database, network or `/mnt` access: a fixture
makes any socket connection fail the test. It covers:
- the validation rules of `DataCollector.validate_data`;
- that every model JSON parses, and that each one with a CSV is regenerated
  byte for byte by `resources/build_json_tables.py`;
- the exclusion rules of `config/config.json`;
- an end-to-end `process_file` run on `data/20260218_s4c1_000016.fits`.

---

## 📁 FITS Format

This project uses the FITS (Flexible Image Transport System) format, the standard format in astronomy for storing scientific images and observational data.

The metadata contained in FITS headers are automatically extracted and stored in a PostgreSQL database, enabling efficient querying and organization of astronomical observations.



## 🎯 Objectives

- Preserve scientific metadata.
- Facilitate data access for researchers.
- Provide a scalable platform for managing astronomical datasets.


## 📌 Roadmap

- [x] FITS file import
- [x] Automatic metadata extraction
- [ ] Support for multiple observatories


## 📄 Licença

This project is licensed under the **LNA General License Agreement v1**.

For more information, see the `LICENSE` file.


Developed for **BancoINA**, a system for storing and managing astronomical metadata extracted from FITS files.


---

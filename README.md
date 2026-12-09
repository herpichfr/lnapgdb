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
  (double precision), populated automatically during collection. On a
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
lnapgdb-observation-manager
# equivalent to: python -m lnapgdb.observation_manager
```

### 📄 Logs

All log files (main run logs, failed-file logs, missing-file reports, etc.)
are written to a `logs/` folder in the **home directory of the user running
the code** (`~/logs`), which is created automatically if it doesn't exist
yet. Log files are never written inside the package/installation directory.

### 📧 Daily ingestion report

`python -m lnapgdb.ingest_report` (or `lnapgdb-ingest-report`) builds the
ingestion report of one instrument for one night and, with `--send`, e-mails
it. It cross-checks the raw files on disk, the rows in the database (read
only) and the issue log that `observation_manager` writes to
`~/logs/ingest_issues/<instrument>_<night>.jsonl`, and always saves the report
as `.txt` and `.html` (plus a `.csv` of the files missing from the database,
or recorded there under a different path) in `~/logs/ingest_reports/`.

```bash
. credentials/env.sh   # raw-data mount points
python -m lnapgdb.ingest_report                              # yesterday, SPARC4, build and save only
python -m lnapgdb.ingest_report --night 20261207 --instrument sparc4 --db_schema dev
python -m lnapgdb.ingest_report --night 20261207 --send --to me@example.org   # e-mail to a test recipient
```

Options: `--night YYYYMMDD` (default yesterday), `--instrument` (must be listed
in `reporting.instruments` of `config/config.json`), `--db_schema`, `--config`,
`--send`, `--to` (overrides the recipients in `smtp.json`). The subject reads
`[lnapgdb][SPARC4][dev] 20261207 OK: 1067/1067 ingested, 0 failed`, with
`ATTENTION` instead of `OK` when a file is missing, rejected or failed to
insert, or a keyword appears that is neither in the model nor listed as
pending. A misnamed night folder (see below) whose files are dated on the
reported night (e.g. `20271207` for `20261207`) is not counted in that night:
it gets its own section, with how many of its files are in the database
anyway, and turns the status to `ATTENTION`; misnamed folders of other nights
are listed under the folder anomalies. A file already in the database but under a
different `raw_path` (folder renamed or moved after ingestion) is found by its
`FILENAME`, counted as ingested, listed in its own section and turns the status
to `ATTENTION` until the stored `raw_path` is updated.

`reporting.ccb_pending_keywords` in `config/config.json` lists, per instrument,
the header keywords added without DXU CCB approval: they stay out of the model
and are reported in their own section. When the night has no issue log, the
header keywords outside the model are taken from a scan of the primary headers
of the night's files (marked as such in the report), and the sections that only
the issue log can fill say "Not available: no issue log for this night".

#### Night-folder policy

An instrument with `"enforce_night_folder": true` in `config/config.json`
(SPARC4) only ingests files that sit under its `raw_data_directory` in a
correctly named night folder: the nearest parent folder is named `YYYYMMDD`,
is a valid date, is not in the future, and the `DATE-OBS` of the header (when
present) is that date or the following one (OPD is UTC-3). Any other file is
rejected with a CRITICAL message "is in a misnamed night folder" (recorded in
the issue log as a rejected file, listed with the cause "misnamed night
folder" in the report). Files outside the raw directory are not checked.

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

To send the report every day at 16:30 (after the 10:00-16:00 ingestion window),
install the user timer from `deploy/systemd/`:

```bash
mkdir -p ~/.config/systemd/user
cp deploy/systemd/lnapgdb-sparc4-report.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lnapgdb-sparc4-report.timer
systemctl --user list-timers lnapgdb-sparc4-report.timer
```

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

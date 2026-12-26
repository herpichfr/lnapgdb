#!/usr/bin/env python3
"""
Daily ingestion-analysis digest: one report per night for all instruments.

For every instrument of config 'reporting.instruments' (or those named with
--instrument) it cross-checks three sources for the night: the raw files on
disk, the rows in the database (SELECT only) and the issue log written by
observation_manager (<log dir>/ingest_issues/<instrument>_<night>.jsonl), and
renders a plain-text and an HTML report of the instrument. The instruments are
then summarised in ONE digest (status table, the detail of the instruments
that need attention, a line for each of the others). Per-instrument reports
and digest are always saved under <log dir>/ingest_reports/; with --send the
digest is also e-mailed (multipart text+HTML, SMTP over STARTTLS, settings in
credentials/smtp.json), with the full HTML report of every instrument that has
data (and its CSV, when present) attached. An instrument whose report cannot
be built shows as ERROR in the digest and never prevents the others.

    python -m lnapgdb.ingest_report [--night YYYYMMDD] [--instrument sparc4 cam1]
                                    [--db_schema dev] [--send] [--to ADDR ...]

NOTE: an instrument with "legacy": true in its config entry only has its
data-model keywords tracked; header keywords outside the model are never
reported and never make it ATTENTION.

NOTE: files that an exclusion rule of the instrument's config entry ("exclude")
keeps out of the database on purpose are their own category: they are not
"missing", not failures and never make an instrument ATTENTION. They come from
the 'excluded' records of the issue log and, for the files not in the log, from
a header check of the files on disk that are not in the database.

NOTE: an instrument may have several raw roots (CAM1, CAM2 and CAM4 can each be
in the BC060 root and in the ZE060 root, see lnapgdb.sources): its report
surveys all of them. Instruments sharing a root (any of them) are siblings; for
an instrument with siblings only, the files on disk are those whose header
INSTRUME is not a sibling's (see drop_sibling_files()), so one instrument's
report never counts another's files as missing. The issue log and the report
are keyed by the INSTRUME of each file, not by the root nor by the ingestion
unit that wrote them.

Status of an instrument: OK, ATTENTION, NO DATA (nothing on disk, no issue log
and nothing flagged for the night) or ERROR (report could not be built).

Exit status: 0 on success, 1 when sending the e-mail failed, 2 on a usage or
configuration problem or when every instrument failed (including a missing or
incomplete credentials/smtp.json with --send; the report files are saved
before that is checked).
"""

import os
import re
import csv
import io
import ssl
import sys
import json
import html
import smtplib
import logging
import argparse
import time
import traceback
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import text

try:
    from .log_utils import get_log_dir, ensure_not_root
    from .insertdb import InsertDB
    from .file_watcher import resolve_instrument_directories
    from .data_collector import (DataCollector, check_night_folder,
                                 resolve_exclusion_rules, find_excluded,
                                 resolve_shared_directory_siblings)
    from .fits_io import (FITS_EXTENSIONS, has_fits_extension,
                          read_image_header)
except ImportError:
    # Allow running this file directly without the package having been
    # installed, by putting the repo root on sys.path and importing lnapgdb
    # as a regular top-level package instead.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from lnapgdb.log_utils import get_log_dir, ensure_not_root
    from lnapgdb.insertdb import InsertDB
    from lnapgdb.file_watcher import resolve_instrument_directories
    from lnapgdb.data_collector import (DataCollector, check_night_folder,
                                        resolve_exclusion_rules, find_excluded,
                                        resolve_shared_directory_siblings)
    from lnapgdb.fits_io import (FITS_EXTENSIONS, has_fits_extension,
                                 read_image_header)


SAMPLE_LIMIT = 5
BODY_LIST_CAP = 50
HEADER_SCAN_WORKERS = 8
# A date-named folder within this many days of the reported night is checked
# against the night-folder rule (future-dated folders are always checked).
MISNAMED_SCAN_DAYS = 3
NO_LOG = 'Not available: no issue log for this night.'
SCAN_NOTE = '(from a header scan: no issue log for this night)'
DEFAULT_SMTP_HOST = 'smtp.gmail.com'
DEFAULT_SMTP_PORT = 587

_NIGHT_RE = re.compile(r'^\d{8}$')
_DATE_PREFIX_RE = re.compile(r'^\d{8}')
_SCHEMA_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


class ReportError(Exception):
    """A usage or configuration problem; reported on stderr, exit status 2."""


class SendError(ReportError):
    """The report was built and saved but the e-mail could not be sent."""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog='python -m lnapgdb.ingest_report',
        description='Build the ingestion report of each reported instrument '
                    'for one night and (optionally) e-mail one digest of '
                    'them all.')
    parser.add_argument('--night', default=None,
                        help='Night to report, YYYYMMDD (default: yesterday, '
                             'local time).')
    parser.add_argument('--instrument', nargs='+', default=None,
                        help='Instrument(s) to report (default: every '
                             "instrument in config 'reporting.instruments'). "
                             'Each must be listed there. The e-mail is always '
                             'the digest of the instruments reported.')
    parser.add_argument('--db_schema', default=None,
                        help="Database schema (default: config's db_schema).")
    parser.add_argument('--config', default='config.json',
                        help='Config file name inside config/ (default: '
                             'config.json).')
    parser.add_argument('--send', action='store_true',
                        help='E-mail the digest using credentials/smtp.json. '
                             'Without it the reports are only built and saved.')
    parser.add_argument('--to', nargs='+', default=None,
                        help='Recipient address(es), overriding "to" in '
                             'credentials/smtp.json (for testing).')
    return parser.parse_args(argv)


def load_config(root_dir, config_name):
    path = os.path.join(root_dir, 'config', config_name)
    try:
        with open(path, 'r') as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise ReportError(f"cannot load config file '{path}': {e}")


# --------------------------------------------------------------------------
# Disk
# --------------------------------------------------------------------------

def _subdirs(path):
    """(name, path) of the real (non-symlink) subdirectories of `path`."""
    try:
        with os.scandir(path) as entries:
            return sorted((e.name, e.path) for e in entries
                          if e.is_dir(follow_symlinks=False))
    except OSError:
        return []


def list_fits(folder):
    """Every FITS file under `folder`, recursively, sorted."""
    files = []
    stack = [str(folder)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    elif (entry.is_file(follow_symlinks=False)
                          and has_fits_extension(entry.name, FITS_EXTENSIONS)):
                        files.append(os.path.normpath(entry.path))
        except OSError:
            continue
    return sorted(files)


def scan_root(root):
    """
    List the directories at depth <= 2 under the instrument's raw root.

    Returns (entries, channels): entries is [(channel, name, path)], where
    channel is the first-level directory (e.g. 'win_sparc4acs1') or '' for a
    first-level directory that is itself date-like (flat layout); channels is
    the list of first-level directories that are not date-like.

    # NOTE: first-level directories whose name starts with eight digits are
    # never descended into: they are nights (or odd siblings of nights), and
    # listing their contents would mean walking every night of a flat layout.
    """
    entries = []
    channels = []
    for name, path in _subdirs(root):
        if _DATE_PREFIX_RE.match(name):
            entries.append(('', name, path))
        else:
            channels.append(name)
            for sub, subpath in _subdirs(path):
                entries.append((name, sub, subpath))
    return entries, channels


def _first_fits(folder):
    """First FITS file of `folder` (names sorted, files before subfolders), or None."""
    try:
        with os.scandir(folder) as entries:
            entries = sorted(entries, key=lambda e: e.name)
    except OSError:
        return None
    for entry in entries:
        if (entry.is_file(follow_symlinks=False)
                and has_fits_extension(entry.name, FITS_EXTENSIONS)):
            return os.path.normpath(entry.path)
    for entry in entries:
        if entry.is_dir(follow_symlinks=False):
            found = _first_fits(entry.path)
            if found:
                return found
    return None


def _file_obs_date(path):
    """UT date (DATE-OBS) of one FITS file, or None."""
    if not path:
        return None
    try:
        value = read_image_header(path).get('DATE-OBS')
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except Exception:
        return None


def survey_disk(root, night, today):
    """
    Collect the night's folders and the folder anomalies under `root`.

    Returns a dict:
      folders    - [{'channel','folder','path','files'}] for the folders named
                   exactly `night`
      misnamed   - [{'channel','folder','path','files','reason','obs_date'}]
                   misnamed folders (see data_collector.check_night_folder)
                   whose first file's DATE-OBS is the night or the following
                   UT day: they hold data of this night but are not ingested
                   and never counted into the night's totals
      anomalies  - [{'kind','channel','folder','files','note'}]
      channels   - first-level channel directories

    # NOTE: the rule applied is the ingestion's own, check_night_folder(),
    # fed with the DATE-OBS of the first file of the folder. Only date-named
    # folders that are future-dated or within MISNAMED_SCAN_DAYS of the night
    # are examined: reading the first header of every folder of the root
    # would be needless traffic on the network mounts. A misnamed folder
    # whose data belongs to another night is reported as an anomaly only.
    """
    night_date = datetime.strptime(night, '%Y%m%d').date()
    entries, channels = scan_root(root)

    folders = []
    misnamed = []
    anomalies = []

    for channel, name, path in entries:
        if name == night:
            folders.append({'channel': channel, 'folder': name, 'path': path,
                            'files': list_fits(path)})
            continue

        if _NIGHT_RE.match(name):
            try:
                folder_date = datetime.strptime(name, '%Y%m%d').date()
            except ValueError:
                continue
            future = folder_date > today
            if (not future and
                    abs((folder_date - night_date).days) > MISNAMED_SCAN_DAYS):
                continue
            first = _first_fits(path)
            obs_date = _file_obs_date(first)
            ok, reason = check_night_folder(
                first or os.path.join(path, 'x.fits'), root,
                obs_date.isoformat() if obs_date else None, today)
            if ok:
                continue
            files = list_fits(path)
            if obs_date in (night_date, night_date + timedelta(days=1)):
                misnamed.append({'channel': channel, 'folder': name,
                                 'path': path, 'files': files,
                                 'reason': reason, 'obs_date': obs_date})
                continue
            where = (f"DATE-OBS of its first file is {obs_date}"
                     if obs_date else "DATE-OBS could not be read")
            anomalies.append({
                'kind': 'future-dated folder' if future else 'misnamed folder',
                'channel': channel, 'folder': name, 'files': len(files),
                'note': f"{reason}; {where}: not counted in the report of "
                        f"night {night}"})
        elif name.startswith(night):
            anomalies.append({
                'kind': 'non-standard folder name', 'channel': channel,
                'folder': name, 'files': len(list_fits(path)),
                'note': 'not ingested by design (name is not exactly the '
                        'night)'})

    return {'folders': folders, 'misnamed': misnamed, 'anomalies': anomalies,
            'channels': channels}


def drop_sibling_files(files, siblings, workers=HEADER_SCAN_WORKERS):
    """
    `files` without those whose header INSTRUME (lower case) is one of
    `siblings`: the other instruments that share a raw directory with the
    instrument of the report (see
    data_collector.resolve_shared_directory_siblings()), in any of its roots.
    Their files belong to the report of that instrument, and are not missing
    from this one: this keeps only the files of the instrument, plus those
    nobody owns. Order is kept. Every file is read once, one header only (see
    fits_io.image_header()), no checksum, on `workers` threads (network
    mount).

    # NOTE: a file that cannot be opened or that has no INSTRUME is kept: its
    # owner cannot be told, so it stays in the survey of every instrument
    # sharing the root, as it would without this filter. So does a file whose
    # INSTRUME is none of the siblings (it is rejected by every run).
    """
    def instrument_of(path):
        try:
            return str(read_image_header(path).get('INSTRUME') or '').lower()
        except Exception:
            return ''

    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        with ThreadPoolExecutor(max_workers=workers) as pool:
            instruments = list(pool.map(instrument_of, files))
    return [f for f, inst in zip(files, instruments) if inst not in siblings]


def scan_headers(files, workers=HEADER_SCAN_WORKERS):
    """
    Header scan standing in for the issue log: which header keys of `files`
    are outside the data model.

    Returns {'keys': {key: {'count', 'sample'}}, 'read': int,
             'unreadable': int, 'skipped': int}. A key is outside the model
    under EXACTLY the ingestion's test (DataCollector.validate_data): not in
    the primary model and not in the model of the file's INSTRUME. `skipped`
    counts files without a usable INSTRUME (rejected at ingestion before any
    key is looked at). Every file is read once, one header only (see
    fits_io.image_header()), no checksum, on `workers` threads (network
    mount).
    """
    primary = DataCollector.get_primary_model()
    models = {}

    def model_of(name):
        if name not in models:
            inst_model = DataCollector.get_instrument_model(name)
            models[name] = (set(primary) | set(inst_model)
                            if inst_model else None)
        return models[name]

    def read(path):
        try:
            header = read_image_header(path)
            return path, set(header.keys()), str(header.get('INSTRUME') or '')
        except Exception:
            return path, None, ''

    keys = {}
    read_ok = unreadable = skipped = 0
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for path, header_keys, inst in pool.map(read, files):
                if header_keys is None:
                    unreadable += 1
                    continue
                read_ok += 1
                known = model_of(inst.lower()) if inst else None
                if known is None:
                    skipped += 1
                    continue
                for key in header_keys - known:
                    entry = keys.setdefault(key, {'count': 0, 'sample': path})
                    entry['count'] += 1
    return {'keys': keys, 'read': read_ok, 'unreadable': unreadable,
            'skipped': skipped}


# --------------------------------------------------------------------------
# Database (SELECT only)
# --------------------------------------------------------------------------

def _like_escape(value):
    return (value.replace('!', '!!').replace('%', '!%').replace('_', '!_'))


def _as_roots(roots):
    """`roots` (one root, str or Path, or an iterable of them) as a list."""
    if isinstance(roots, (str, os.PathLike)):
        return [roots]
    return list(roots)


def query_db_paths(config, schema, instrument, roots, folder_names):
    """
    raw_path of every row of `instrument` whose file lives in one of the
    folders named `folder_names` under one of `roots` (a root or a list of
    them: an instrument can have several). Read-only.
    """
    if not _SCHEMA_RE.match(schema):
        raise ReportError(f"invalid database schema name '{schema}'")

    clauses = []
    params = {'inst': instrument.lower()}
    for j, root in enumerate(_as_roots(roots)):
        prefix = _like_escape(str(root).rstrip('/'))
        for i, name in enumerate(folder_names):
            # '/<root>/<channel>/<night>/...' and the flat '/<root>/<night>/...'
            params[f'a{j}_{i}'] = f"{prefix}/%/{_like_escape(name)}/%"
            params[f'b{j}_{i}'] = f"{prefix}/{_like_escape(name)}/%"
            clauses.append(f"raw_path LIKE :a{j}_{i} ESCAPE '!' "
                           f"OR raw_path LIKE :b{j}_{i} ESCAPE '!'")

    query = text(
        f'SELECT raw_path FROM {schema}.primary_table '
        f'WHERE lower("INSTRUME") = :inst AND ({" OR ".join(clauses)})')

    db = InsertDB(config=config,
                  args=SimpleNamespace(db_schema=schema),
                  logger=logging.getLogger('lnapgdb.ingest_report'))
    with db.engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        rows = conn.execute(query, params).fetchall()
    return [os.path.normpath(r[0]) for r in rows if r[0]]


def query_db_by_filename(config, schema, instrument, filenames):
    """
    {file name: [raw_path, ...]} of the rows of `instrument` whose raw_path
    ends in one of the file names `filenames` (basenames), wherever that path
    points; the paths of a name are normalised, distinct and sorted. Read-only.

    # NOTE: matched on the basename of raw_path, not on the FILENAME card:
    # FILENAME is not unique (legacy data repeats it, X.fits and X.001.fits
    # both carry 'X.fits'), so it does not identify a file; raw_path does.
    # The same file name can also sit under several paths, hence the lists.
    """
    if not _SCHEMA_RE.match(schema):
        raise ReportError(f"invalid database schema name '{schema}'")
    if not filenames:
        return {}

    query = text(
        f'SELECT raw_path FROM {schema}.primary_table '
        "WHERE lower(\"INSTRUME\") = :inst "
        "AND substring(raw_path from '[^/]+$') = ANY(:names)")

    db = InsertDB(config=config,
                  args=SimpleNamespace(db_schema=schema),
                  logger=logging.getLogger('lnapgdb.ingest_report'))
    with db.engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        rows = conn.execute(query, {'inst': instrument.lower(),
                                    'names': list(filenames)}).fetchall()
    by_name = {}
    for r in rows:
        if r[0]:
            by_name.setdefault(os.path.basename(r[0]), set()).add(
                os.path.normpath(r[0]))
    return {name: sorted(paths) for name, paths in by_name.items()}


def match_moved(unmatched, by_name):
    """
    {path on disk: stale raw_path in the database} for the files of
    `unmatched` (on disk, raw_path not in the database) that were evidently
    ingested under another path (folder renamed or moved), given
    `by_name` = query_db_by_filename().

    The same file name can have several rows, so a candidate counts only if
    its stored path no longer exists on disk and no other file already claimed
    it; of several candidates the first in path order is taken, and the files
    are matched in path order, so the outcome is deterministic. A file with no
    such candidate is not moved: it is missing.
    """
    moved = {}
    claimed = set()
    for path in sorted(unmatched):
        for candidate in by_name.get(os.path.basename(path), ()):
            if candidate in claimed or os.path.exists(candidate):
                continue
            moved[path] = candidate
            claimed.add(candidate)
            break
    return moved


# --------------------------------------------------------------------------
# Issue log (JSON Lines written by observation_manager.record_ingest_issues)
# --------------------------------------------------------------------------

def _safe_name(value):
    return re.sub(r'[^A-Za-z0-9_.-]', '_', value)


def load_activity(instrument, folder_names, roots):
    """
    Read the issue-log records of the night's folders.

    Returns {'found': bool, 'records': [...], 'bad_lines': int}. `found` is
    False when no JSONL file exists for the night at all.

    # NOTE: files whose header could not be read have no instrument and are
    # logged under 'unknown_<night>.jsonl'. Only their rejected/insert_failed
    # records are taken, and only those located under one of this
    # instrument's roots (also the files of a source with no usable INSTRUME).
    """
    log_dir = get_log_dir() / 'ingest_issues'
    records = []
    bad = 0
    found = False
    root_prefixes = tuple(str(r).rstrip('/') + '/' for r in _as_roots(roots))

    for name in folder_names:
        for source in (instrument, 'unknown'):
            path = log_dir / f'{_safe_name(source)}_{name}.jsonl'
            if not path.exists():
                continue
            if source == instrument:
                found = True
            with open(path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        bad += 1
                        continue
                    if source != instrument and not (
                            record.get('type') in ('rejected', 'insert_failed')
                            and os.path.abspath(
                                str(record.get('file', ''))).startswith(
                                    root_prefixes)):
                        continue
                    records.append(record)

    return {'found': found, 'records': records, 'bad_lines': bad}


def merge_aggregates(records):
    """Merge the 'aggregate' records of all batches: (level, template, key)."""
    merged = {}
    for r in records:
        if r.get('type') != 'aggregate':
            continue
        entry = merged.setdefault(
            (r['level'], r['template'], r.get('key')),
            {'count': 0, 'files': [], 'values': []})
        entry['count'] += r.get('count', 0)
        for f in r.get('files', []):
            if f not in entry['files'] and len(entry['files']) < SAMPLE_LIMIT:
                entry['files'].append(f)
        for v in r.get('values', []):
            if v not in entry['values'] and len(entry['values']) < SAMPLE_LIMIT:
                entry['values'].append(v)
    return merged


def classify(level, template):
    """Map an aggregated (level, message template) to a report category."""
    if 'is not defined in either the primary model' in template:
        return 'unknown_key'
    if "is missing from the header data; substituting default value" in template:
        return 'default_missing'
    if 'has a blank or missing value;' in template:
        return 'blank'
    has_value = "has value '{value}' which" in template
    if has_value and ('; substituting default value' in template
                      or '; setting value to None' in template):
        return 'violation_outcome'
    if has_value and level == 'ERROR' and (
            'is not within the allowed range' in template
            or 'is not in the allowed values' in template):
        return 'range_violation'
    if has_value and level == 'ERROR' and (
            'cannot be converted to the required datatype' in template):
        return 'conversion_error'
    if 'failed validation and will be skipped' in template:
        return 'file_rejected'
    return 'other'


def action_text(template):
    """Short description of what happened to a value, from its template."""
    m = re.search(r"substituting default value '(.*)'", template)
    if m:
        return f"default substituted ('{m.group(1)}')"
    if 'setting value to None' in template:
        return 'set to None'
    return ''


def _short(value, limit=160):
    value = '' if value is None else str(value)
    return value if len(value) <= limit else value[:limit - 3] + '...'


def reject_reason(messages):
    """The most telling message of a rejected file."""
    for wanted in ('CRITICAL', 'ERROR'):
        for m in messages:
            if m.get('level') == wanted and 'failed validation' not in m.get('message', ''):
                return m['message']
    return messages[-1]['message'] if messages else 'rejected (no message recorded)'


def reject_cause(messages):
    """Cause of a rejection: the misnamed-folder policy or anything else."""
    if any('is in a misnamed night folder' in m.get('message', '')
           for m in messages):
        return 'misnamed night folder'
    return 'validation / header'


# --------------------------------------------------------------------------
# Report model
# --------------------------------------------------------------------------

def section(title, lines=None, headers=None, rows=None, empty=None):
    return {'title': title, 'lines': lines or [], 'headers': headers,
            'rows': rows or [], 'empty': empty}


def build_report(config, root_dir, night, instrument, schema, now):
    reporting = config.get('reporting', {})
    allowed = [i.lower() for i in reporting.get('instruments', [])]
    if instrument not in allowed:
        raise ReportError(
            f"instrument '{instrument}' is not enabled for reporting "
            f"(config 'reporting.instruments' = {allowed})")
    ignored_kw = {
        str(k).upper()
        for name, data in config.get('instruments', {}).items()
        if name.lower() == instrument
        for k in data.get('ignored_keywords') or []}

    display = instrument.upper()
    legacy = any(bool(data.get('legacy'))
                 for name, data in config.get('instruments', {}).items()
                 if name.lower() == instrument)
    for name, data in config.get('instruments', {}).items():
        if name.lower() == instrument:
            display = data.get('name', display)

    # NOTE: every raw root of the instrument (its own raw_data_directory and
    # the root of each source listing it), each once.
    roots = []
    root_exists = {}
    for name, path, exists in resolve_instrument_directories(config):
        if name.lower() != instrument:
            continue
        if '$' in str(path):
            raise ReportError(
                f"raw_data_directory of '{instrument}' has an unresolved "
                f"environment variable ({path}); source credentials/env.sh "
                "first")
        if path not in root_exists:
            roots.append(path)
        root_exists[path] = exists
    if not roots:
        raise ReportError(f"instrument '{instrument}' has no raw_data_directory "
                          "in the config")

    problems = []
    today = now.date()

    # ---- disk -----------------------------------------------------------
    disk = {'folders': [], 'misnamed': [], 'anomalies': [], 'channels': []}
    for root in roots:
        if not root_exists[root]:
            problems.append(f"Raw data directory is not available: {root}")
            continue
        surveyed = survey_disk(root, night, today)
        for key in ('folders', 'misnamed', 'anomalies'):
            disk[key].extend(surveyed[key])
        disk['channels'].extend(c for c in surveyed['channels']
                                if c not in disk['channels'])
    siblings = resolve_shared_directory_siblings(config).get(instrument)
    if siblings:
        # NOTE: a root is shared with other instruments: keep only the files
        # that are not theirs. A misnamed folder left with no file of this
        # instrument is not its anomaly. The file counts of the 'anomalies'
        # (folders of other nights) are not filtered.
        for f in disk['folders']:
            f['files'] = drop_sibling_files(f['files'], siblings)
        for m in disk['misnamed']:
            m['files'] = drop_sibling_files(m['files'], siblings)
        disk['misnamed'] = [m for m in disk['misnamed'] if m['files']]

    folder_names = sorted({f['folder'] for f in disk['folders']} | {night})
    disk_files = {}
    for f in disk['folders']:
        for path in f['files']:
            disk_files[path] = (f['channel'], f['folder'])

    # ---- database -------------------------------------------------------
    db_paths = None
    try:
        db_paths = query_db_paths(config, schema, instrument, roots, folder_names)
    except ReportError:
        raise
    except Exception as e:
        first_line = (str(e).strip().splitlines() or [type(e).__name__])[0]
        problems.append(f"Database query failed: {_short(first_line, 300)}")
    db_set = set(db_paths) if db_paths is not None else None

    # NOTE: a folder renamed or moved after ingestion leaves its rows with the
    # old raw_path. Files on disk that are not among the night's raw_paths are
    # looked up by file name among the raw_paths of the database (file names
    # repeat across folders, see match_moved()): a hit means the file is
    # already ingested, only its stored path is stale.
    moved = {}
    if db_set is not None:
        unmatched = sorted(set(disk_files) - db_set)
        if unmatched:
            try:
                by_name = query_db_by_filename(
                    config, schema, instrument,
                    sorted({os.path.basename(p) for p in unmatched}))
                moved = match_moved(unmatched, by_name)
            except ReportError:
                raise
            except Exception as e:
                first_line = (str(e).strip().splitlines() or [type(e).__name__])[0]
                problems.append("Database query by filename failed: "
                                f"{_short(first_line, 300)}")
    stale_paths = set(moved.values())

    # NOTE: misnamed folders are not part of the night's totals; only how
    # many of their files were ingested before the policy existed is looked
    # up, by raw_path.
    misnamed = disk['misnamed']
    misnamed_in_db = {}
    if misnamed and db_set is not None:
        try:
            misnamed_db = set(query_db_paths(
                config, schema, instrument, roots,
                sorted({m['folder'] for m in misnamed})))
            for m in misnamed:
                misnamed_in_db[m['path']] = sum(
                    1 for p in m['files'] if p in misnamed_db)
        except ReportError:
            raise
        except Exception as e:
            first_line = (str(e).strip().splitlines() or [type(e).__name__])[0]
            problems.append("Database query for misnamed folders failed: "
                            f"{_short(first_line, 300)}")

    # ---- issue log ------------------------------------------------------
    activity = load_activity(instrument, folder_names, roots)
    records = activity['records']
    aggregates = merge_aggregates(records)
    rejected = {}
    insert_failed = {}
    excluded_log = {}
    for r in records:
        if r.get('type') == 'rejected':
            rejected[os.path.normpath(os.path.abspath(str(r['file'])))] = r
        elif r.get('type') == 'insert_failed':
            insert_failed[os.path.normpath(os.path.abspath(str(r['file'])))] = r
        elif r.get('type') == 'excluded':
            excluded_log[os.path.normpath(os.path.abspath(str(r['file'])))] = r
    batches = [r for r in records if r.get('type') == 'batch']

    # ---- completeness ---------------------------------------------------
    n_disk = len(disk_files)
    if db_set is not None:
        in_db = {p for p in disk_files if p in db_set} | set(moved)
        missing = sorted(set(disk_files) - db_set - set(moved))
        db_only = sorted(db_set - set(disk_files) - stale_paths)
        duplicates = len(db_paths) - len(db_set)
    else:
        in_db, missing, db_only, duplicates = set(), [], [], 0
    n_in_db = len(in_db)

    # NOTE: a file on disk and not in the database that an exclusion rule keeps
    # out of it is not missing: it is its own category. The ingestion's own
    # record (issue log) is taken first; the files it does not cover (never
    # attempted, e.g. a night not ingested yet) are checked by their header
    # with the same rule. Files rejected or that failed at insertion are
    # never excluded ones.
    excluded = {p: (excluded_log[p].get('reason', ''), 'issue log')
                for p in missing if p in excluded_log}
    exclusion_rules = resolve_exclusion_rules(config)
    if exclusion_rules.get(instrument):
        candidates = [p for p in missing
                      if p not in excluded and p not in rejected
                      and p not in insert_failed]
        for p, reason in find_excluded(
                candidates, {instrument: exclusion_rules[instrument]}).items():
            excluded[p] = (reason, 'header check')
    missing = [p for p in missing if p not in excluded]
    n_excluded = len(excluded)

    unresolved_rejected = ({p: r for p, r in rejected.items()
                            if db_set is None
                            or not (p in db_set or p in moved)})
    unresolved_failed = ({p: r for p, r in insert_failed.items()
                          if db_set is None
                          or not (p in db_set or p in moved)})
    resolved = ((len(rejected) - len(unresolved_rejected))
                + (len(insert_failed) - len(unresolved_failed)))
    n_failed = len(set(unresolved_rejected) | set(unresolved_failed))

    reasons = {}
    for p in missing:
        if p in unresolved_failed:
            reasons[p] = f"insert failed: {unresolved_failed[p].get('reason', '')}"
        elif p in unresolved_rejected:
            reasons[p] = ("rejected: "
                          + _short(reject_reason(unresolved_rejected[p].get('messages', [])), 300))
        else:
            reasons[p] = 'never attempted'

    def root_of(path):
        for r in roots:
            if path.startswith(str(r).rstrip('/') + '/'):
                return r
        return None

    def rel(path):
        try:
            return os.path.relpath(path, str(root_of(path) or roots[0]))
        except ValueError:
            return path

    def rel_db(path):
        if root_of(path) is not None:
            return rel(path)
        return path

    # ---- categorised aggregates ----------------------------------------
    by_kind = {}
    for (level, template, key), agg in aggregates.items():
        by_kind.setdefault(classify(level, template), []).append(
            (level, template, key, agg))

    unknown = by_kind.get('unknown_key', [])

    # NOTE: legacy instrument ("legacy": true in its config entry): keys outside
    # the model are never reported, so those of old issue logs are dropped and
    # the header scan (which only looks for them) is skipped.
    if legacy:
        unknown = []

    # NOTE: without any issue log for the night the keys outside the model
    # come from a scan of the primary headers of the night's files instead.
    scan = None
    if not legacy and not activity['found'] and disk_files:
        started = time.monotonic()
        scan = scan_headers(sorted(disk_files))
        scan['seconds'] = time.monotonic() - started
        unknown = [(None, None, key, {'count': v['count'],
                                      'files': [v['sample']], 'values': []})
                   for key, v in scan['keys'].items()]
    # NOTE: keywords on the instrument's "ignored_keywords" list are left out
    # of the check entirely, also when an old issue log or the header scan
    # still has them.
    unclassified = [u for u in unknown
                    if (u[2] or '').upper() not in ignored_kw]

    # ---- status / subject -----------------------------------------------
    attention = []
    n_misnamed_files = sum(len(m['files']) for m in misnamed)
    if problems:
        attention.append('problems')
    if misnamed:
        attention.append(
            f"{len(misnamed)} misnamed night folder"
            f"{'' if len(misnamed) == 1 else 's'} ({n_misnamed_files} files)")
    if missing:
        attention.append(f"{len(missing)} missing")
    if moved:
        attention.append(f"{len(moved)} stale database paths "
                         "(folder renamed/moved)")
    if unresolved_rejected:
        attention.append(f"{len(unresolved_rejected)} rejected")
    if unresolved_failed:
        attention.append(f"{len(unresolved_failed)} insert failures")
    if unclassified:
        attention.append(f"{len(unclassified)} unclassified keyword(s)")
    if duplicates:
        attention.append(f"{duplicates} duplicate DB rows")
    # NOTE: NO DATA = the instrument did not observe that night: nothing on
    # disk and no issue log. Anything flagged (misnamed folders, problems,
    # a rejection logged under 'unknown') stays ATTENTION.
    if attention:
        status = 'ATTENTION'
    elif n_disk == 0 and not activity['found']:
        status = 'NO DATA'
    else:
        status = 'OK'

    if db_set is None:
        subject_tail = f"database query failed ({n_disk} files on disk)"
    else:
        subject_tail = (f"{n_in_db}/{n_disk} ingested, {n_failed} failed"
                        + (f", {n_excluded} excluded" if n_excluded else ''))
    subject = f"[lnapgdb][{display}][{schema}] {night} {status}: {subject_tail}"

    # ---- sections -------------------------------------------------------
    sections = []

    summary = [
        f"Night {night}, instrument {display}, schema {schema}.",
        (f"{n_in_db} of {n_disk} files on disk are in the database; "
         f"{len(missing)} missing; {len(unresolved_rejected)} rejected and "
         f"{len(unresolved_failed)} insert failures not yet resolved."
         if db_set is not None else
         f"{n_disk} files on disk; database state unknown."),
        f"Status: {status}" + (f" ({'; '.join(attention)})" if attention else '.'),
    ]
    if n_excluded:
        summary.append(f"{n_excluded} file(s) on disk are excluded from "
                       "ingestion by the exclusion rules of the instrument: "
                       "not missing, not failures.")
    if moved:
        summary.append(f"{len(moved)} of the files in the database are "
                       "recorded under a different path than where they are "
                       "now (folder renamed or moved).")
    if resolved:
        summary.append(f"{resolved} file(s) were rejected or failed earlier but "
                       "are now in the database.")
    if duplicates:
        summary.append(f"{duplicates} database row(s) repeat a raw_path.")
    sections.append(section('Summary', lines=summary))

    if problems:
        sections.append(section('Problems', lines=problems))

    # activity
    if not activity['found']:
        sections.append(section(
            'Ingestion activity',
            lines=["No ingestion activity recorded for this night (no issue "
                   f"log '{_safe_name(instrument)}_{night}.jsonl'): was the "
                   "service down, or was the night ingested before the issue "
                   "log existed?"]))
    else:
        rows = [[b.get('ts', ''), b.get('mode', ''), b.get('night', ''),
                 b.get('collected', 0), b.get('valid', 0), b.get('rejected', 0),
                 b.get('excluded', 0),
                 b.get('inserted', 0), b.get('insert_failed', 0)]
                for b in sorted(batches, key=lambda b: b.get('ts', ''))]
        lines = []
        if activity['bad_lines']:
            lines.append(f"{activity['bad_lines']} unreadable line(s) in the "
                         "issue log were skipped.")
        sections.append(section(
            'Ingestion activity', lines=lines,
            headers=['time', 'mode', 'folder', 'collected', 'valid',
                     'rejected', 'excluded', 'inserted', 'insert failed'],
            rows=rows, empty='No batch records.'))

    # completeness
    # groups: (channel, folder) ->
    #   [on disk, on disk and in db, db rows, excluded by rule]
    groups = {}
    for p, (channel, folder) in disk_files.items():
        g = groups.setdefault((channel, folder), [0, 0, 0, 0])
        g[0] += 1
        if p in in_db:
            g[1] += 1
            g[2] += 1
        elif p in excluded:
            g[3] += 1
    for p in db_only:
        parts = Path(rel(p)).parts
        folder = next((x for x in parts[:-1] if x in folder_names), parts[-2])
        channel = parts[0] if parts[0] != folder else ''
        groups.setdefault((channel, folder), [0, 0, 0, 0])[2] += 1
    rows = []
    for (channel, folder), (d, i, n_rows, x) in sorted(groups.items()):
        rows.append([channel or '.', folder, d,
                     n_rows if db_set is not None else '?',
                     x if db_set is not None else '?',
                     (d - i - x) if db_set is not None else '?'])
    rows.append(['TOTAL', '', n_disk,
                 (len(db_set - stale_paths) + len(moved)
                  if db_set is not None else '?'),
                 n_excluded if db_set is not None else '?',
                 len(missing) if db_set is not None else '?'])
    lines = []
    lacking = []
    held = {m['channel']: m['folder'] for m in misnamed}
    for ch in disk['channels']:
        if not any(f['channel'] == ch for f in disk['folders']):
            suffix = (f" (data found only in misnamed folder {held[ch]})"
                      if ch in held else '')
            lacking.append(f"{ch}{suffix}")
    if lacking:
        lines.append(f"No '{night}' folder on: {', '.join(lacking)}.")
    if db_only:
        lines.append(f"{len(db_only)} database row(s) of this night point to "
                     "files that are not on disk.")
    sections.append(section('Completeness per channel (disk vs database)',
                            lines=lines,
                            headers=['channel', 'folder', 'on disk',
                                     'in database', 'excluded', 'missing'],
                            rows=rows))

    # misnamed folders
    rows = [[m['channel'] or '.', m['folder'], len(m['files']),
             misnamed_in_db.get(m['path'], '?'),
             f"{m['reason']}; DATE-OBS of its first file is "
             f"{m['obs_date']} (night {night})"]
            for m in misnamed]
    sections.append(section(
        'Misnamed night folders (not ingested by policy)',
        lines=["These folders hold data of this night but their name breaks "
               "the night-folder rule (enforce_night_folder): their files "
               "are rejected at ingestion and are not counted above. Files "
               "already in the database were ingested before the policy "
               "existed."] if rows else [],
        headers=['channel', 'folder', 'files', 'in database', 'reason'],
        rows=rows, empty='None.'))

    # missing files
    miss_rows = [[rel(p), reasons[p]] for p in missing]
    lines = []
    if len(miss_rows) > BODY_LIST_CAP:
        lines.append(f"Showing {BODY_LIST_CAP} of {len(miss_rows)}; the full "
                     "list is in the attached CSV.")
    elif miss_rows:
        lines.append("Also in the attached CSV.")
    sections.append(section('Files on disk not in the database', lines=lines,
                            headers=['file', 'reason'],
                            rows=miss_rows[:BODY_LIST_CAP], empty='None.'))

    # excluded by rule
    exc_rows = [[rel(p), excluded[p][0], excluded[p][1]]
                for p in sorted(excluded)]
    lines = []
    if exc_rows:
        lines.append("These files are kept out of the database on purpose by "
                     "the exclusion rules of the instrument ('exclude' in "
                     "the config): they are not missing and not failures, "
                     "and are not in the CSV.")
        if len(exc_rows) > BODY_LIST_CAP:
            lines.append(f"Showing {BODY_LIST_CAP} of {len(exc_rows)}; "
                         "the full list is in the issue log.")
    sections.append(section('Files excluded from ingestion (by rule)',
                            lines=lines,
                            headers=['file', 'reason', 'found by'],
                            rows=exc_rows[:BODY_LIST_CAP], empty='None.'))

    # moved
    moved_rows = [[rel(p), rel_db(moved[p])] for p in sorted(moved)]
    lines = []
    if moved_rows:
        lines.append("The raw_path of these rows in the database is stale and "
                     "should be updated to the current location.")
        if len(moved_rows) > BODY_LIST_CAP:
            lines.append(f"Showing {BODY_LIST_CAP} of {len(moved_rows)}; the "
                         "full list is in the attached CSV.")
        else:
            lines.append("Also in the attached CSV.")
    sections.append(section(
        'Ingested under a different path (folder renamed or moved)',
        lines=lines, headers=['file', 'path recorded in database'],
        rows=moved_rows[:BODY_LIST_CAP], empty='None.'))

    # rejected
    rej_rows = [[rel(p), r.get('instrument', ''),
                 reject_cause(r.get('messages', [])),
                 _short(reject_reason(r.get('messages', [])), 200)]
                for p, r in sorted(unresolved_rejected.items())]
    lines = []
    if len(rej_rows) > BODY_LIST_CAP:
        lines.append(f"Showing {BODY_LIST_CAP} of {len(rej_rows)}.")
    sections.append(section('Rejected files (failed validation)', lines=lines,
                            headers=['file', 'instrument', 'cause', 'reason'],
                            rows=rej_rows[:BODY_LIST_CAP],
                            empty='None.' if activity['found'] else NO_LOG))

    # violations
    rows = []
    for kind, label in (('range_violation', 'out of range / not allowed'),
                        ('conversion_error', 'conversion error')):
        for level, template, key, agg in by_kind.get(kind, []):
            rows.append([key, label, agg['count'],
                         '; '.join(_short(v, 60) for v in agg['values']),
                         rel(agg['files'][0]) if agg['files'] else ''])
    rows.sort(key=lambda r: -r[2])
    sections.append(section('Value / constraint violations and conversion errors',
                            headers=['key', 'kind', 'count', 'sample values',
                                     'sample file'],
                            rows=rows,
                            empty='None.' if activity['found'] else NO_LOG))

    # defaults and blanks
    rows = []
    for kind, label in (('default_missing', 'missing from header'),
                        ('blank', 'blank or missing value'),
                        ('violation_outcome', 'invalid value (see violations)')):
        for level, template, key, agg in by_kind.get(kind, []):
            rows.append([key, label, action_text(template), agg['count']])
    rows.sort(key=lambda r: -r[3])
    sections.append(section('Defaults substituted and blanks nulled',
                            headers=['key', 'cause', 'action', 'count'],
                            rows=rows,
                            empty='None.' if activity['found'] else NO_LOG))

    # unclassified
    scan_lines = []
    if scan is not None:
        scan_lines = [
            f"{SCAN_NOTE}: {scan['read']} header(s) read in "
            f"{scan['seconds']:.0f} s, {scan['unreadable']} unreadable"
            + (f", {scan['skipped']} without a usable INSTRUME"
               if scan['skipped'] else '') + '.']
    scanned = activity['found'] or scan is not None
    rows = [[u[2], u[3]['count'], rel(u[3]['files'][0]) if u[3]['files'] else '']
            for u in sorted(unclassified, key=lambda u: -u[3]['count'])]
    sections.append(section(
        'Unknown keywords not in the model (unclassified)',
        lines=(["Keywords absent from the model and not on the instrument's "
                "ignored_keywords list: they need a decision."]
               if rows else []) + scan_lines,
        headers=['keyword', 'files', 'sample file'],
        rows=rows, empty='None.' if scanned else NO_LOG))

    # NOTE: legacy instrument: the keyword section above (empty by
    # construction) gives way to a single explanatory one.
    if legacy:
        del sections[-1:]
        sections.append(section('Keywords outside the model', lines=[
            'Legacy instrument: only data-model keywords are tracked; header '
            'keywords outside the model are ignored and not reported.']))

    # anomalies
    rows = [[a['kind'], a['channel'] or '.', a['folder'], a['files'], a['note']]
            for a in disk['anomalies']]
    sections.append(section('Folder anomalies under the raw root',
                            headers=['kind', 'channel', 'folder', 'files', 'note'],
                            rows=rows, empty='None.'))

    # other
    rows = []
    for level, template, key, agg in by_kind.get('other', []):
        rows.append([level, key or '', agg['count'], _short(template, 200)])
    rows.sort(key=lambda r: -r[2])
    if rows:
        sections.append(section('Other warnings and errors',
                                headers=['level', 'key', 'count', 'message'],
                                rows=rows))

    csv_rows = [[rel(p), disk_files[p][0], disk_files[p][1], reasons[p],
                 'missing', ''] for p in missing]
    csv_rows += [[rel(p), disk_files[p][0], disk_files[p][1],
                  'ingested under a different path', 'moved',
                  rel_db(moved[p])] for p in sorted(moved)]

    return {'subject': subject, 'status': status, 'sections': sections,
            'csv_rows': csv_rows, 'night': night, 'instrument': instrument,
            'display': display, 'schema': schema,
            'generated': now.strftime('%Y-%m-%d %H:%M:%S'),
            'summary': {
                'n_disk': n_disk,
                'n_in_db': n_in_db if db_set is not None else None,
                'n_missing': len(missing), 'n_failed': n_failed,
                'n_excluded': n_excluded,
                'n_moved': len(moved), 'n_misnamed_files': n_misnamed_files,
                'n_unclassified': len(unclassified),
                'attention': list(attention), 'has_log': activity['found']}}


# --------------------------------------------------------------------------
# Digest
# --------------------------------------------------------------------------

def _display_name(config, instrument):
    display = instrument.upper()
    for name, data in config.get('instruments', {}).items():
        if name.lower() == instrument:
            display = data.get('name', display)
    return display


def _report_stem(report):
    return (f"{_safe_name(report['instrument'])}_{report['night']}_"
            f"{_safe_name(report['schema'])}")


def has_attachment(report):
    """Whether the digest carries the full report of this instrument."""
    return report['status'] != 'NO DATA'


def _digest_short(display, report):
    """Subject fragment of an ATTENTION / ERROR instrument."""
    if report is None:
        return f"{display} error"
    s = report['summary']
    in_db = '?' if s['n_in_db'] is None else s['n_in_db']
    extra = []
    if s['n_failed']:
        extra.append(f"{s['n_failed']} failed")
    if s['n_excluded']:
        extra.append(f"{s['n_excluded']} excluded")
    return (f"{display} {in_db}/{s['n_disk']}"
            + (f" ({', '.join(extra)})" if extra else ''))


def build_digest(reports, errors, night, schema, now, config):
    """
    One digest of the per-instrument `reports` (build_report results) and of
    `errors` ({instrument: message} of the instruments whose report could not
    be built). Same shape as a report, so render_text / render_html apply.

    # NOTE: instruments are listed in the order of config
    # 'reporting.instruments'; any other is appended after them.
    """
    by_inst = {r['instrument']: r for r in reports}
    known = list(by_inst) + [i for i in errors if i not in by_inst]
    configured = [str(i).lower() for i in
                  config.get('reporting', {}).get('instruments', [])]
    order = ([i for i in configured if i in known]
             + [i for i in known if i not in configured])

    entries = []
    for inst in order:
        report = by_inst.get(inst)
        entries.append({
            'report': report,
            'display': (report['display'] if report
                        else _display_name(config, inst)),
            'status': report['status'] if report else 'ERROR',
            'message': errors.get(inst, '')})
    flagged = [e for e in entries if e['status'] in ('ATTENTION', 'ERROR')]
    quiet = [e for e in entries if e['status'] in ('OK', 'NO DATA')]
    n = len(entries)

    # ---- sections -------------------------------------------------------
    rows = []
    for e in entries:
        if e['report'] is None:
            rows.append([e['display'], 'ERROR', '-', '-', '-', '-', '-', '-',
                         _short(e['message'])])
            continue
        s = e['report']['summary']
        rows.append([e['display'], e['status'], s['n_disk'],
                     '?' if s['n_in_db'] is None else s['n_in_db'],
                     s['n_excluded'], s['n_missing'], s['n_failed'],
                     s['n_unclassified'],
                     _short('; '.join(s['attention']))])
    sections = [section('Status by instrument',
                        headers=['instrument', 'status', 'on disk', 'ingested',
                                 'excluded', 'missing', 'failed',
                                 'unclassified keys', 'notes'],
                        rows=rows)]

    for e in flagged:
        if e['report'] is None:
            sections.append(section(f"{e['display']} · Report could not be built",
                                    lines=[e['message']]))
            continue
        for sec in e['report']['sections']:
            if not sec['lines'] and not sec['rows']:
                continue
            sections.append(dict(sec, title=f"{e['display']} · {sec['title']}"))

    lines = []
    for e in quiet:
        if e['status'] == 'OK':
            s = e['report']['summary']
            lines.append(f"{e['display']}: OK — {s['n_in_db']}/{s['n_disk']} "
                         "files ingested"
                         + (f" ({s['n_excluded']} excluded by rule)."
                            if s['n_excluded'] else '.'))
        else:
            lines.append(f"{e['display']}: no data for this night.")
    if lines:
        sections.append(section('Instruments without issues', lines=lines))

    lines = []
    for e in entries:
        report = e['report']
        if report is None or not has_attachment(report):
            continue
        stem = _report_stem(report)
        names = [f"{stem}.html"]
        if report['csv_rows']:
            names.append(f"{stem}_not_in_db.csv")
        lines.append(f"{e['display']}: {', '.join(names)}")
    if lines:
        sections.append(section('Attachments', lines=lines))

    # ---- status / subject -------------------------------------------------
    head = f"[lnapgdb][{schema}] {night}"
    if flagged:
        status = 'ATTENTION'
        subject = (f"{head} ATTENTION {len(flagged)}/{n}: "
                   + ', '.join(_digest_short(e['display'], e['report'])
                               for e in flagged))
    elif all(e['status'] == 'NO DATA' for e in entries):
        status = 'NO DATA'
        subject = f"{head} NO DATA: no instrument observed"
    else:
        status = 'OK'
        ok = [e['report']['summary'] for e in entries if e['status'] == 'OK']
        n_exc = sum(s['n_excluded'] for s in ok)
        subject = (f"{head} OK: {len(ok)} of {n} instrument(s) with data, "
                   f"{sum(s['n_in_db'] for s in ok)}/"
                   f"{sum(s['n_disk'] for s in ok)} ingested"
                   + (f", {n_exc} excluded" if n_exc else ''))

    return {'subject': subject, 'status': status, 'sections': sections,
            'csv_rows': [], 'night': night, 'instrument': 'digest',
            'display': 'Digest', 'schema': schema,
            'generated': now.strftime('%Y-%m-%d %H:%M:%S')}


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

def render_text(report):
    out = [report['subject'], f"Generated {report['generated']}", '']
    for n, sec in enumerate(report['sections'], 1):
        out.append(f"== {n}. {sec['title']} ==")
        out.extend(sec['lines'])
        if sec['headers']:
            if sec['rows']:
                table = [[str(h) for h in sec['headers']]] + [
                    ['' if c is None else str(c) for c in row]
                    for row in sec['rows']]
                widths = [max(len(r[i]) for r in table)
                          for i in range(len(sec['headers']))]
                for k, row in enumerate(table):
                    out.append('  ' + '  '.join(
                        c.ljust(w) for c, w in zip(row, widths)).rstrip())
                    if k == 0:
                        out.append('  ' + '  '.join('-' * w for w in widths))
            elif sec['empty']:
                out.append(sec['empty'])
        out.append('')
    return '\n'.join(out)


def render_html(report):
    colour = {'OK': '#1a7f37', 'NO DATA': '#57606a'}.get(report['status'],
                                                           '#cf222e')
    e = html.escape
    parts = [
        '<!DOCTYPE html><html><head><meta charset="utf-8">',
        f"<title>{e(report['subject'])}</title>",
        '<style>body{font-family:Arial,Helvetica,sans-serif;font-size:14px;'
        'color:#1f2328}h1{font-size:18px}h2{font-size:15px;margin:22px 0 6px;'
        'border-bottom:1px solid #d0d7de}table{border-collapse:collapse}'
        'th,td{border:1px solid #d0d7de;padding:3px 8px;text-align:left;'
        'vertical-align:top;font-size:13px}th{background:#f6f8fa}'
        'td.num{text-align:right}p{margin:4px 0}</style></head><body>',
        f'<h1 style="color:{colour}">{e(report["subject"])}</h1>',
        f'<p>Generated {e(report["generated"])}</p>',
    ]
    for n, sec in enumerate(report['sections'], 1):
        parts.append(f"<h2>{n}. {e(sec['title'])}</h2>")
        for line in sec['lines']:
            parts.append(f"<p>{e(line)}</p>")
        if sec['headers']:
            if sec['rows']:
                parts.append('<table><tr>' + ''.join(
                    f'<th>{e(str(h))}</th>' for h in sec['headers']) + '</tr>')
                for row in sec['rows']:
                    cells = []
                    for c in row:
                        cls = ' class="num"' if isinstance(c, int) else ''
                        cells.append(f'<td{cls}>{e("" if c is None else str(c))}</td>')
                    parts.append('<tr>' + ''.join(cells) + '</tr>')
                parts.append('</table>')
            elif sec['empty']:
                parts.append(f"<p>{e(sec['empty'])}</p>")
    parts.append('</body></html>')
    return '\n'.join(parts)


def render_csv(report):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(['file', 'channel', 'folder', 'reason', 'status',
                     'database_path'])
    writer.writerows(report['csv_rows'])
    return buf.getvalue()


def save_report(report):
    """Write the .txt, .html (and .csv when files are missing or moved); return paths."""
    out_dir = get_log_dir() / 'ingest_reports'
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _report_stem(report)
    paths = {'txt': out_dir / f'{stem}.txt', 'html': out_dir / f'{stem}.html'}
    paths['txt'].write_text(render_text(report), encoding='utf-8')
    paths['html'].write_text(render_html(report), encoding='utf-8')
    if report['csv_rows']:
        paths['csv'] = out_dir / f'{stem}_not_in_db.csv'
        paths['csv'].write_text(render_csv(report), encoding='utf-8')
    return paths


def save_digest(digest):
    """Write the digest .txt and .html; return their paths."""
    out_dir = get_log_dir() / 'ingest_reports'
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"digest_{digest['night']}_{_safe_name(digest['schema'])}"
    paths = {'txt': out_dir / f'{stem}.txt', 'html': out_dir / f'{stem}.html'}
    paths['txt'].write_text(render_text(digest), encoding='utf-8')
    paths['html'].write_text(render_html(digest), encoding='utf-8')
    return paths


# --------------------------------------------------------------------------
# E-mail
# --------------------------------------------------------------------------

def load_smtp_config(root_dir, to_override):
    """
    Read credentials/smtp.json. Required keys: username, password, from, and
    to (unless --to is given); host/port default to smtp.gmail.com:587.
    Values are never printed.
    """
    path = Path(root_dir) / 'credentials' / 'smtp.json'
    if not path.exists():
        raise ReportError(
            f"--send needs {path}, which does not exist. Create it with the "
            "keys host, port, username, password, from, to (see README).")
    try:
        with open(path, 'r') as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise ReportError(f"cannot read {path}: {type(e).__name__}")
    if not isinstance(data, dict):
        raise ReportError(f"{path} must contain a JSON object")

    to = to_override or data.get('to')
    if isinstance(to, str):
        to = [to]
    to = [a.strip() for item in (to or []) for a in str(item).split(',') if a.strip()]

    missing = [k for k in ('username', 'password', 'from') if not data.get(k)]
    if not to:
        missing.append('to')
    if missing:
        raise ReportError(f"{path} is incomplete: missing or empty key(s): "
                          f"{', '.join(missing)}")
    try:
        port = int(data.get('port') or DEFAULT_SMTP_PORT)
    except (TypeError, ValueError):
        raise ReportError(f"{path}: 'port' must be an integer")
    return {'host': data.get('host') or DEFAULT_SMTP_HOST, 'port': port,
            'username': data['username'], 'password': data['password'],
            'from': data['from'], 'to': to}


ATTACHMENT_TYPES = {'.html': ('text', 'html'), '.csv': ('text', 'csv')}


def build_digest_message(digest, digest_paths, attachments, smtp_conf):
    """
    multipart/alternative (text + HTML) message of the digest, with each path
    of `attachments` attached under its own file name.
    """
    msg = EmailMessage()
    msg['Subject'] = digest['subject']
    msg['From'] = smtp_conf['from']
    msg['To'] = ', '.join(smtp_conf['to'])
    msg.set_content(digest_paths['txt'].read_text(encoding='utf-8'))
    msg.add_alternative(digest_paths['html'].read_text(encoding='utf-8'),
                        subtype='html')
    for path in attachments:
        path = Path(path)
        maintype, subtype = ATTACHMENT_TYPES.get(
            path.suffix.lower(), ('application', 'octet-stream'))
        msg.add_attachment(path.read_bytes(), maintype=maintype,
                           subtype=subtype, filename=path.name)
    return msg


def send_message(msg, smtp_conf):
    try:
        with smtplib.SMTP(smtp_conf['host'], smtp_conf['port'], timeout=60) as smtp:
            smtp.ehlo()
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
            smtp.login(smtp_conf['username'], smtp_conf['password'])
            smtp.send_message(msg, from_addr=smtp_conf['from'],
                              to_addrs=smtp_conf['to'])
    except (smtplib.SMTPException, OSError) as e:
        # NOTE: the exception text is the server's answer; the password is
        # never part of it and is never logged anywhere in this module.
        raise SendError(f"sending the report failed: {type(e).__name__}: {e}")


def main(argv=None):
    ensure_not_root()
    args = parse_args(argv)
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    try:
        night = args.night or (date.today() - timedelta(days=1)).strftime('%Y%m%d')
        if not _NIGHT_RE.match(night):
            raise ReportError(f"--night must be YYYYMMDD, got '{night}'")
        try:
            datetime.strptime(night, '%Y%m%d')
        except ValueError:
            raise ReportError(f"--night '{night}' is not a valid date")

        config = load_config(root_dir, args.config)
        schema = args.db_schema or config.get('db_schema') or 'public'

        allowed = [str(i).lower() for i in
                   config.get('reporting', {}).get('instruments', [])]
        if not allowed:
            raise ReportError("config 'reporting.instruments' is empty")
        if args.instrument is None:
            instruments = allowed
        else:
            instruments = []
            for name in (i.lower() for i in args.instrument):
                if name not in allowed:
                    raise ReportError(
                        f"instrument '{name}' is not enabled for reporting "
                        f"(config 'reporting.instruments' = {allowed})")
                if name not in instruments:
                    instruments.append(name)

        # NOTE: one instrument failing (any exception) must never prevent
        # the digest: it is recorded in `errors` and shows as ERROR.
        now = datetime.now()
        reports = []
        errors = {}
        saved = {}
        for inst in instruments:
            try:
                report = build_report(config, root_dir, night, inst, schema, now)
                saved[inst] = save_report(report)
                reports.append(report)
            except ReportError as e:
                errors[inst] = str(e)
            except Exception as e:
                first_line = (str(e).strip().splitlines() or [''])[0]
                errors[inst] = f"{type(e).__name__}: {first_line}"
                traceback.print_exc()

        digest = build_digest(reports, errors, night, schema, now, config)
        digest_paths = save_digest(digest)

        print(digest['subject'])
        for inst, paths in saved.items():
            for kind, path in paths.items():
                print(f"saved {inst} {kind}: {path}")
        for kind, path in digest_paths.items():
            print(f"saved digest {kind}: {path}")
        for inst, message in errors.items():
            print(f"lnapgdb.ingest_report: {inst}: {_short(message, 300)}",
                  file=sys.stderr)

        if args.send:
            smtp_conf = load_smtp_config(root_dir, args.to)
            attachments = []
            for report in reports:
                if has_attachment(report):
                    paths = saved[report['instrument']]
                    attachments.append(paths['html'])
                    if 'csv' in paths:
                        attachments.append(paths['csv'])
            msg = build_digest_message(digest, digest_paths, attachments,
                                       smtp_conf)
            send_message(msg, smtp_conf)
            print(f"sent to: {', '.join(smtp_conf['to'])}")
        return 2 if errors and not reports else 0
    except SendError as e:
        print(f"lnapgdb.ingest_report: {e}", file=sys.stderr)
        return 1
    except ReportError as e:
        print(f"lnapgdb.ingest_report: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

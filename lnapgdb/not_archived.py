#!/usr/bin/env python3
"""
The not_archived table: one row per file that was seen but not ingested, with
the reason, to be queried later when sanitising the raw data. Text files and
observers' notes are left out. It is not part of the archive: no view and no
web page reads it.

observation_manager, retry_missing and the STELES daily job record their
refusals as they run. The load-* commands read what was already logged:

    python -m lnapgdb.not_archived load-issues --dir ~/logs/ingest_issues
    python -m lnapgdb.not_archived load-pipeline --state DB --logs DIR
    python -m lnapgdb.not_archived load-legacy --state DB [--root /mnt/legacy]
    python -m lnapgdb.not_archived record --from FILE|- (lines: path<TAB>reason)
    python -m lnapgdb.not_archived prune

sweep walks the raw roots and records the files that nothing else listed (the
watcher skips some silently); a systemd timer runs it every six months:

    python -m lnapgdb.not_archived sweep [--root DIR ...]

Every load ends with a prune, which removes the rows of files that are in
primary_table. load-issues also leaves out, and removes, the files that no
longer exist (renamed or deleted since they were logged). With --dry-run
nothing connects to the database.
"""

import os
import re
import csv
import sys
import json
import time
import logging
import sqlite3
import argparse
import threading
from collections import Counter
from contextlib import closing
from datetime import date
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import create_engine, delete, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

try:
    from .log_utils import ensure_not_root
    from .model import build_models, get_db_credentials
    from .ingest_report import reject_reason, _like_escape
    from .fits_io import has_fits_extension, is_header_only
    from .sources import resolve_sources, iter_instrument_directories
except ImportError:
    # Allow running this file directly without the package having been
    # installed, by putting the repo root on sys.path and importing lnapgdb
    # as a regular top-level package instead.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from lnapgdb.log_utils import ensure_not_root
    from lnapgdb.model import build_models, get_db_credentials
    from lnapgdb.ingest_report import reject_reason, _like_escape
    from lnapgdb.fits_io import has_fits_extension, is_header_only
    from lnapgdb.sources import resolve_sources, iter_instrument_directories

REPO_ROOT = Path(__file__).resolve().parents[1]

TEXT_NOTE_EXTENSIONS = frozenset(
    'txt log md rst cfg ini conf csv tsv dat lis list doc docx odt rtf pdf '
    'xls xlsx ods html htm xml json yaml yml sh py cl par lnk'.split())

REASON_LIMIT = 1000
BATCH = 1000
NO_REASON = '(reason not recorded)'
NEVER_INGESTED = 'never ingested (found by the sweep)'
NOT_FITS = 'not a FITS file (found by the sweep)'
_PACKED_RE = re.compile(r'\.(gz|bz2|z)$', re.IGNORECASE)

# NOTE: the legacy night folders are named with Portuguese months.
_MONTHS = {name: number for number, name in enumerate(
    'jan fev mar abr mai jun jul ago set out nov dez'.split(), start=1)}
_NIGHT_RE = re.compile(r'\d{8}')
_YEAR_RE = re.compile(r'19[789]\d|20\d\d')
_LEGACY_RE = re.compile(rf'(\d\d)({"|".join(_MONTHS)})(\d\d)', re.IGNORECASE)
_ISO_DATE_RE = re.compile(r'\s*(\d{4})-(\d\d)-(\d\d)')
_EXCLUDED_LINE_RE = re.compile(
    r'\[\w+\] Excluded \((.*)\), not copied: (.+?)\s*$')


def is_text_or_note(name):
    """
    True for the files that are not wanted in the table: text and documents,
    editor leftovers and scratch files with no extension.
    """
    name = os.path.basename(str(name))
    if name.endswith('~') or (name.startswith('#') and name.endswith('#')):
        return True
    if '.' not in name:
        return True
    extension = name.rsplit('.', 1)[1].lower()
    return not extension or extension in TEXT_NOTE_EXTENSIONS


def _date(year, month, day):
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _legacy_date(match, year_hint):
    """
    The date of a yyMMMdd or ddMMMyy folder name: the reading that agrees with
    `year_hint` (a YYYY folder of the same path), else the first one that is a
    past date, yyMMMdd being tried first.
    """
    first, month, last = match.groups()
    month = _MONTHS[month.lower()]
    candidates = []
    for yy, dd in ((int(first), int(last)), (int(last), int(first))):
        found = _date((1900 if yy >= 70 else 2000) + yy, month, dd)
        if found and found <= date.today():
            candidates.append(found)
    for found in candidates:
        if found.year == year_hint:
            return found
    return candidates[0] if candidates else None


def night_date(path, fallback_date=None):
    """
    (year, month, day) of the night of a file, from its folders: the nearest
    YYYYMMDD one, else a legacy yyMMMdd/ddMMMyy one, else `fallback_date`
    (ISO 'YYYY-MM-DD...', e.g. DATE-OBS), else (None, None, None).
    """
    folders = list(reversed(Path(str(path)).parts[:-1]))
    for part in folders:
        if _NIGHT_RE.fullmatch(part):
            found = _date(int(part[:4]), int(part[4:6]), int(part[6:]))
            if found:
                return found.year, found.month, found.day
    year_hint = next((int(p) for p in folders if _YEAR_RE.fullmatch(p)), None)
    for part in folders:
        match = _LEGACY_RE.fullmatch(part)
        if match:
            found = _legacy_date(match, year_hint)
            if found:
                return found.year, found.month, found.day
    match = _ISO_DATE_RE.match(str(fallback_date or ''))
    if match:
        found = _date(*(int(group) for group in match.groups()))
        if found:
            return found.year, found.month, found.day
    return None, None, None


def _clean(value):
    """`value` as text PostgreSQL accepts: no NUL, no undecodable bytes."""
    value = str(value).replace('\x00', '')
    return value.encode('utf-8', 'backslashreplace').decode('utf-8')


def _key(path):
    """(location, name) of a file, as stored in the table."""
    location, name = os.path.split(os.path.abspath(str(path)))
    return _clean(location), _clean(name)


def make_row(path, reason, fallback_date=None):
    """The row of one refused file, or None for a text file or a note."""
    location, name = _key(path)
    if is_text_or_note(name):
        return None
    year, month, day = night_date(os.path.abspath(str(path)), fallback_date)
    reason = _clean(reason).strip()[:REASON_LIMIT]
    return {'name': name, 'location': location, 'year': year, 'month': month,
            'day': day, 'reason': reason or NO_REASON}


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------

@lru_cache(maxsize=None)
def _table(schema):
    return build_models(schema).NotArchived.__table__


def make_engine():
    creds = get_db_credentials()
    return create_engine(URL.create(
        drivername=creds.get('driver', 'postgresql'),
        username=creds.get('username') or creds.get('user'),
        password=creds['password'], host=creds['host'], port=creds['port'],
        database=creds['database']))


def record(engine, schema, rows):
    """
    Upsert `rows` (make_row) in one transaction, the last one of a file
    winning. Returns the number of files written.
    """
    unique = {(row['location'], row['name']): row for row in rows if row}
    rows = list(unique.values())
    if not rows:
        return 0
    statement = insert(_table(schema))
    statement = statement.on_conflict_do_update(
        index_elements=['location', 'name'],
        set_={column: statement.excluded[column]
              for column in ('reason', 'year', 'month', 'day')})
    with engine.begin() as conn:
        for i in range(0, len(rows), BATCH):
            conn.execute(statement, rows[i:i + BATCH])
    return len(rows)


def forget(engine, schema, paths):
    """Delete the rows of the files `paths`; returns how many there were."""
    keys = sorted({_key(path) for path in paths})
    if not keys:
        return 0
    table = _table(schema)
    deleted = 0
    with engine.begin() as conn:
        for i in range(0, len(keys), BATCH):
            deleted += conn.execute(delete(table).where(
                tuple_(table.c.location, table.c.name).in_(
                    keys[i:i + BATCH]))).rowcount
    return deleted


def prune(engine, schema):
    """Delete the rows of the files that are in primary_table."""
    if not re.fullmatch(r'[A-Za-z_]\w*', schema):
        raise ValueError(f'invalid schema name: {schema!r}')
    statement = text(
        f'DELETE FROM {schema}.not_archived n '
        f'USING {schema}.primary_table p '
        "WHERE p.raw_path = n.location || '/' || n.name")
    with engine.begin() as conn:
        return conn.execute(statement).rowcount


# --------------------------------------------------------------------------
# Hooks of the ingestion jobs
# --------------------------------------------------------------------------

def _warn(logger, schema, error):
    # NOTE: the type only: the message can name the server and the user.
    (logger or logging.getLogger('lnapgdb.not_archived')).warning(
        f'Could not update {schema}.not_archived ({type(error).__name__}); '
        'the ingestion is not affected. Has the table been created '
        f'(python -m lnapgdb.model -s {schema})?')


def update(schema, rows=(), archived=(), engine=None, logger=None):
    """
    Record the refused `rows` and forget the `archived` paths, on `engine` or
    on one made for the call.

    # NOTE: never raises: this is bookkeeping and must not stop an ingestion.
    """
    try:
        rows = [row for row in rows if row]
        archived = list(archived)
        if not rows and not archived:
            return
        own = None
        if engine is None:
            engine = own = make_engine()
        try:
            record(engine, schema, rows)
            forget(engine, schema, archived)
        finally:
            if own is not None:
                own.dispose()
    except Exception as e:
        _warn(logger, schema, e)


def _is_duplicate(reason):
    """An insert refused because the file is already in the database."""
    return ('duplicate raw_path' in reason
            or 'primary_table_raw_path_key' in reason)


def _failures(insert_failures):
    return {os.path.abspath(str(failure['file'])): str(failure.get('reason', ''))
            for failure in insert_failures}


def rows_from_results(last_results, last_insert_failures=()):
    """
    Rows of one collect+insert cycle, from DataCollector.last_results and
    InsertDB.last_insert_failures. Files of another instrument sharing the
    directory and files already in the database are not refusals.
    """
    failed = _failures(last_insert_failures)
    rows = []
    for result in last_results:
        path = str(result['file'])
        if result.get('foreign'):
            continue
        if result.get('excluded'):
            reason = f"excluded: {result.get('reason') or NO_REASON}"
        elif not result.get('valid'):
            messages = result.get('issues')
            reason = (reject_reason(messages) if messages
                      else result.get('reason') or reject_reason([]))
        else:
            error = failed.get(os.path.abspath(path))
            if error is None or _is_duplicate(error):
                continue
            reason = f'insert failed: {error}'
        rows.append(make_row(path, reason))
    return [row for row in rows if row]


def record_cycle(schema, last_results, insert_failures=(), insert_error=None,
                 engine=None, logger=None):
    """
    update() for one collect+insert cycle. `insert_error` is the exception
    raised by the insertion step, if any. Never raises.
    """
    try:
        if insert_error is not None:
            error = (str(insert_error).strip().splitlines()
                     or [type(insert_error).__name__])[0]
            insert_failures = [{'file': r['file'], 'reason': error}
                               for r in last_results if r.get('valid')]
        failed = _failures(insert_failures)
        archived = []  # inserted now, or in the database already
        for result in last_results:
            if result.get('valid'):
                error = failed.get(os.path.abspath(str(result['file'])))
                if error is None or _is_duplicate(error):
                    archived.append(result['file'])
        rows = rows_from_results(last_results, insert_failures)
    except Exception as e:
        _warn(logger, schema, e)
        return
    update(schema, rows, archived, engine, logger)


# --------------------------------------------------------------------------
# Loaders of what was already logged
# --------------------------------------------------------------------------

def _mount_points():
    """The mount points but '/', mounted or only listed in /etc/fstab."""
    points = set()
    for table in ('/proc/mounts', '/etc/fstab'):
        try:
            with open(table, encoding='utf-8', errors='replace') as f:
                for line in f:
                    fields = line.split()
                    if (len(fields) > 1 and not fields[0].startswith('#')
                            and fields[1].startswith('/')):
                        points.add(fields[1].replace('\\040', ' ').rstrip('/'))
        except OSError:
            continue
    points.discard('')
    return points


def _mount_root(path, points):
    """
    The directory to probe before looking for `path`: its deepest mount point,
    else its first two components.
    """
    parents = Path(os.path.abspath(str(path))).parents
    for parent in parents:
        if str(parent) in points:
            return str(parent)
    return str(parents[max(len(parents) - 3, 0)])


def _responds(root, timeout):
    """
    True when `root` is a directory with something in it that answers within
    `timeout` seconds. An empty mount point is a share that is not mounted.
    """
    answer = []

    def probe():
        try:
            if os.path.isdir(root):
                with os.scandir(root) as entries:
                    answer.append(next(entries, None) is not None)
        except OSError:
            pass

    # NOTE: a daemon thread, not an executor: stat on a dead hard NFS mount
    # never returns, and executor workers are joined at exit.
    thread = threading.Thread(target=probe, daemon=True)
    thread.start()
    thread.join(timeout)
    return answer == [True]


def path_state(paths, timeout=5.0):
    """
    {path: True (exists), False (missing) or None (cannot be told: its mount
    does not answer, is not mounted or cannot be read)}.
    """
    points = _mount_points()
    responsive, listings, state = {}, {}, {}
    for path in paths:
        root = _mount_root(path, points)
        if root not in responsive:
            responsive[root] = _responds(root, timeout)
        if not responsive[root]:
            state[path] = None
            continue
        location, name = os.path.split(os.path.abspath(str(path)))
        if location not in listings:
            try:
                listings[location] = set(os.listdir(location))
            except (FileNotFoundError, NotADirectoryError):
                listings[location] = set()
            except OSError:
                listings[location] = None
        names = listings[location]
        state[path] = None if names is None else name in names
    return state


def _latest_issues(directory):
    """{path: latest refusal record} of the ingest_issues JSON Lines files."""
    latest = {}
    for log in sorted(Path(directory).glob('*.jsonl')):
        with open(log, encoding='utf-8', errors='replace') as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if (entry.get('type') not in ('rejected', 'insert_failed',
                                              'excluded')
                        or not entry.get('file')):
                    continue
                key = os.path.abspath(entry['file'])
                if key not in latest or entry.get('ts', '') >= latest[key].get('ts', ''):
                    latest[key] = entry
    return latest


def rows_from_issue_logs(directory, exists=None):
    """
    Rows of the ingest_issues JSON Lines files; the latest record wins. With
    `exists` (see path_state), the files known to be missing are left out.
    """
    rows = []
    for path, entry in _latest_issues(directory).items():
        if exists is not None and exists.get(path) is False:
            continue
        reason = entry.get('reason') or NO_REASON
        if entry['type'] == 'rejected':
            if entry.get('messages'):
                reason = reject_reason(entry['messages'])
        elif entry['type'] == 'excluded':
            reason = f'excluded: {reason}'
        elif _is_duplicate(reason):
            continue
        else:
            reason = f'insert failed: {reason}'
        rows.append(make_row(path, reason))
    return [row for row in rows if row]


def _query_state(state_db, query):
    """Read a sync state database, read-only."""
    uri = f'file:{quote(os.path.abspath(state_db))}?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        return conn.execute(query).fetchall()


def rows_from_pipeline_state(state_db, log_dir):
    """
    Rows of the files a bc060/ze060 pipeline did not sync. Its state has no
    reason: it comes from the corrupt-file list and from the night logs.
    """
    excluded, corrupt = {}, {}
    for log in sorted(Path(log_dir).glob('*.log')):
        with open(log, encoding='utf-8', errors='replace') as f:
            for line in f:
                match = _EXCLUDED_LINE_RE.search(line)
                if match:
                    excluded[match.group(2)] = match.group(1)
    for listing in sorted(Path(log_dir).glob('*_corrupt_files.tsv')):
        with open(listing, encoding='utf-8', errors='replace') as f:
            for entry in csv.DictReader(f, delimiter='\t',
                                        quoting=csv.QUOTE_NONE):
                corrupt[entry.get('src_path')] = entry.get('reason')
    rows = []
    for path, status in _query_state(
            state_db,
            "SELECT src_path, status FROM files WHERE status != 'SYNCED'"):
        first, second = ((excluded, corrupt) if status == 'EXCLUDED'
                         else (corrupt, excluded))
        detail = first.get(path) or second.get(path) or NO_REASON
        rows.append(make_row(path, f'{status}: {detail}'))
    return [row for row in rows if row]


def rows_from_legacy_state(state_db, root='/mnt/legacy'):
    """Rows of the files the legacy header sync did not sync."""
    rows = []
    for src_path, night, status, reason in _query_state(
            state_db, 'SELECT src_path, night, status, reason FROM files '
                      "WHERE status != 'SYNCED'"):
        row = make_row(os.path.join(root, src_path),
                       f'{status}: {reason or NO_REASON}')
        if not row:
            continue
        night = str(night or '')
        found = (_date(int(night[:4]), int(night[4:6]), int(night[6:]))
                 if _NIGHT_RE.fullmatch(night) else None)
        if found:
            row.update(year=found.year, month=found.month, day=found.day)
        rows.append(row)
    return rows


def rows_from_tsv(stream):
    """
    Rows (make_row) of the `path<TAB>reason` lines of `stream`. Blank lines and
    lines starting with '#' are skipped; a line without a tab is skipped with
    a printed warning naming its line number.
    """
    rows = []
    for number, line in enumerate(stream, 1):
        line = line.rstrip('\r\n')
        if not line.strip() or line.startswith('#'):
            continue
        path, tab, reason = line.partition('\t')
        if not tab:
            print(f'Line {number}: no tab between path and reason; skipped.')
            continue
        row = make_row(path, reason)
        if row:
            rows.append(row)
    return rows


def synced_paths(state_db, root=None):
    """
    Source paths a sync state marks SYNCED: their old rows are dropped, since
    prune cannot see them (primary_table holds the copy, not the source).
    """
    paths = [path for (path,) in _query_state(
        state_db, "SELECT src_path FROM files WHERE status = 'SYNCED'")]
    return [os.path.join(root, path) for path in paths] if root else paths


# --------------------------------------------------------------------------
# Disk sweep
# --------------------------------------------------------------------------

def sweep_roots(config):
    """
    The raw roots of every source and instrument of `config`, resolved as in
    lnapgdb.sources, plus those of the optional 'sweep_roots' list. Roots with
    an unset $VARIABLE, repeats and roots inside another one are left out, as
    are the roots of the sources and instruments named in 'sweep_skip'.
    """
    skip = {str(name).lower() for name in config.get('sweep_skip') or []}
    # NOTE: dropped before anything else, so that a skipped root never hides
    # another one nested in it.
    config = dict(config, **{
        section: {name: entry
                  for name, entry in (config.get(section) or {}).items()
                  if str(name).lower() not in skip}
        for section in ('sources', 'instruments')})
    roots = [source['directory']
             for source in resolve_sources(config).values()]
    for _, own in iter_instrument_directories(config):
        roots.extend(own)
    for entry in config.get('sweep_roots') or []:
        entry = os.path.expandvars(entry)
        if entry:
            roots.append(os.path.normpath(
                os.path.join(config.get('data_root', ''), entry)))
    roots = list(dict.fromkeys(root for root in roots if '$' not in root))
    return [root for root in roots
            if not any(root != other
                       and root.startswith(other.rstrip('/') + '/')
                       for other in roots)]


def _is_fits_like(name):
    """A FITS or .hdr name, compressed or not."""
    name = _PACKED_RE.sub('', name)
    return has_fits_extension(name) or is_header_only(name)


def sweep_rows(root, archived, known, now, min_age_days=2, mounts=(),
               skipped=None, timeout=10.0):
    """
    (rows, seen) of the files under `root`: the rows to add, and the
    'location/name' of every file there. No row for a file that is in
    `archived` (raw_path strings) or already in `known` ('location/name'),
    younger than `min_age_days` at `now`, or a text file or note.

    What is not looked into is appended to `skipped`, so that its rows are
    not taken for vanished files: hidden directories, symbolic links, mounts
    of `mounts` that do not answer and whatever cannot be read.
    """
    rows, seen = [], set()
    skipped = [] if skipped is None else skipped
    newest = now - min_age_days * 86400
    folders = [os.path.abspath(str(root))]
    while folders:
        folder = folders.pop()
        try:
            with os.scandir(folder) as listing:
                entries = list(listing)
        except OSError as e:
            print(f'Cannot scan {folder}: {type(e).__name__}', flush=True)
            skipped.append(folder)
            continue
        for entry in entries:
            path = entry.path
            # NOTE: probed before any stat, which would hang on a dead mount.
            if path in mounts and not _responds(path, timeout):
                print(f'{path}: skipped, not reachable', flush=True)
                skipped.append(path)
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.startswith('.'):
                        skipped.append(path)
                    else:
                        folders.append(path)
                    continue
                key = '/'.join(_key(path))
                seen.add(key)
                if entry.is_symlink():
                    skipped.append(path)
                    continue
                if (not entry.is_file(follow_symlinks=False)
                        or path in archived or key in known
                        or is_text_or_note(entry.name)
                        or entry.stat(follow_symlinks=False).st_mtime > newest):
                    continue
            except OSError as e:
                print(f'Cannot read {path}: {type(e).__name__}', flush=True)
                skipped.append(path)
                continue
            rows.append(make_row(path, NEVER_INGESTED
                                 if _is_fits_like(entry.name) else NOT_FITS))
    return rows, seen


def load_recorded(engine, schema, root):
    """(archived raw_path, known 'location/name') of the files under `root`."""
    if not re.fullmatch(r'[A-Za-z_]\w*', schema):
        raise ValueError(f'invalid schema name: {schema!r}')
    root = root.rstrip('/')
    params = {'root': root, 'under': _like_escape(root) + '/%'}
    with engine.connect() as conn:
        archived = {path for (path,) in conn.execute(text(
            f'SELECT raw_path FROM {schema}.primary_table '
            "WHERE raw_path LIKE :under ESCAPE '!'"), params)}
        known = {f'{location}/{name}' for location, name in conn.execute(text(
            f'SELECT location, name FROM {schema}.not_archived '
            "WHERE location = :root OR location LIKE :under ESCAPE '!'"),
            params)}
    return archived, known


def sweep(args, schema):
    """The sweep command; returns the exit status."""
    if args.root:
        roots = [os.path.abspath(root) for root in args.root]
    else:
        with open(REPO_ROOT / 'config' / args.config) as f:
            roots = sweep_roots(json.load(f))
    if not roots:
        print('No root to sweep (is credentials/env.sh sourced?)')
        return 1

    mounts = _mount_points()
    try:
        engine = None if args.dry_run else make_engine()
        for root in roots:
            if not _responds(root, 10.0):
                print(f'{root}: skipped, not reachable', flush=True)
                continue
            print(f'{root}: scanning', flush=True)
            archived, known = ((set(), set()) if engine is None
                               else load_recorded(engine, schema, root))
            skipped = []
            rows, seen = sweep_rows(root, archived, known, time.time(),
                                    args.min_age_days, mounts, skipped)
            below = tuple(path + '/' for path in skipped)
            vanished = [path for path in known - seen
                        if path not in skipped and not path.startswith(below)]
            removed = 0
            if engine is not None:
                record(engine, schema, rows)
                removed = forget(engine, schema, vanished)
            print(f'{root}: {len(seen)} file(s) seen, {len(rows)} new row(s), '
                  f'{removed} vanished row(s) removed', flush=True)
        if engine is None:
            print('Dry run: the database was neither read nor written.')
        else:
            print(f'Pruned: {prune(engine, schema)}.')
    except SQLAlchemyError as e:
        # NOTE: the type only: the message can name the server and the user.
        print(f'Database operation failed: {type(e).__name__} (has the table '
              f'been created? python -m lnapgdb.model -s {schema})')
        return 1
    return 0


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def parse_args(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--schema', '-s', default='public',
                        help='Database schema (default: public); db_schema of '
                             'the config file overrides it.')
    common.add_argument('--config', default='config.json',
                        help='Configuration file in config/')
    common.add_argument('--dry-run', action='store_true',
                        help='Read and count only; no database connection.')

    parser = argparse.ArgumentParser(
        description='Maintain the not_archived table.')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('prune', parents=[common],
                        help='Delete the rows of files now in primary_table')
    issues = commands.add_parser(
        'load-issues', parents=[common],
        help='Load the ingest_issues JSON Lines files')
    issues.add_argument('--dir', required=True)
    issues.add_argument('--no-exists-check', action='store_true',
                        help='Also load the files that no longer exist')
    pipeline = commands.add_parser(
        'load-pipeline', parents=[common],
        help='Load a bc060/ze060 pipeline state')
    pipeline.add_argument('--state', required=True)
    pipeline.add_argument('--logs', required=True)
    legacy = commands.add_parser(
        'load-legacy', parents=[common],
        help='Load the legacy header sync state')
    legacy.add_argument('--state', required=True)
    legacy.add_argument('--root', default='/mnt/legacy')
    walk = commands.add_parser(
        'sweep', parents=[common],
        help='Record the files of the raw roots that nothing else listed')
    walk.add_argument('--root', nargs='+', action='extend',
                      help='Directories to sweep (default: the raw roots of '
                           'the config file)')
    walk.add_argument('--min-age-days', type=float, default=2,
                      help='Leave younger files to the ingestion (default: 2)')
    record = commands.add_parser(
        'record', parents=[common],
        help='Record the refused files listed in a path<TAB>reason file')
    record.add_argument('--from', dest='source', required=True,
                        help="File of path<TAB>reason lines, or '-' for stdin")
    return parser.parse_args(argv)


def resolve_schema(config_name, schema):
    """As observation_manager does: db_schema of the config file wins."""
    with open(REPO_ROOT / 'config' / config_name) as f:
        return json.load(f).get('db_schema') or schema


def summarise(rows):
    """Print the counts per kind of reason and a few rows."""
    kinds = Counter(
        re.sub(r"'[^']*'|/\S+|\d+", '*', row['reason'].split(':')[0])[:80]
        for row in rows)
    print(f'{len(rows)} row(s)')
    for kind, count in kinds.most_common():
        print(f'{count:8d}  {kind}')
    for row in rows[:5]:
        print(row)


def load_issues(args):
    """(rows, paths to forget) of load-issues."""
    if not os.path.isdir(args.dir):
        raise FileNotFoundError(args.dir)
    if args.no_exists_check:
        return rows_from_issue_logs(args.dir), []
    exists = path_state(_latest_issues(args.dir))
    vanished = [path for path, found in exists.items() if found is False]
    points = _mount_points()
    unreachable = {_mount_root(path, points)
                   for path, found in exists.items() if found is None}
    print(f'Skipped as vanished: {len(vanished)}. '
          f'Unreachable roots (files kept): {len(unreachable)}.')
    return rows_from_issue_logs(args.dir, exists), vanished


def load(args):
    """(rows, paths to forget) of one load-* command."""
    if args.command == 'load-issues':
        return load_issues(args)
    if args.command == 'load-pipeline':
        if not os.path.isdir(args.logs):
            raise FileNotFoundError(args.logs)
        return (rows_from_pipeline_state(args.state, args.logs),
                synced_paths(args.state))
    if args.command == 'record':
        if args.source == '-':
            return rows_from_tsv(sys.stdin), []
        with open(args.source, encoding='utf-8') as f:
            return rows_from_tsv(f), []
    return (rows_from_legacy_state(args.state, args.root),
            synced_paths(args.state, args.root))


def main(argv=None):
    args = parse_args(argv)
    ensure_not_root()
    schema = resolve_schema(args.config, args.schema)
    print(f'Using database schema: {schema}')
    if args.command == 'sweep':
        return sweep(args, schema)

    rows, stale = [], []  # to write, to delete
    if args.command != 'prune':
        try:
            rows, stale = load(args)
        except (OSError, sqlite3.Error) as e:
            print(f'Cannot read the input: {type(e).__name__}: {e}')
            return 1
        summarise(rows)
    if args.dry_run:
        print('Dry run: the database was not touched.')
        return 0

    try:
        engine = make_engine()
        written = record(engine, schema, rows)
        forgotten = forget(engine, schema, stale)
        pruned = prune(engine, schema)
    except SQLAlchemyError as e:
        # NOTE: the type only: the message can name the server and the user.
        print(f'Database operation failed: {type(e).__name__} (has the table '
              f'been created? python -m lnapgdb.model -s {schema})')
        return 1
    print(f'Written: {written}. Pruned: {pruned + forgotten}.')
    return 0


if __name__ == '__main__':
    sys.exit(main())

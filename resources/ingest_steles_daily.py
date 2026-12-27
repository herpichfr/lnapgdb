#!/bin/python

"""
Daily one-shot ingestion of the STELES (SOAR) raw frames into lnapgdb.

The new frames of $STELES_PATH/<YYYYMMDD>/*.fits, i.e. those without a STELES
row in the database under their path, are converted in place with
resources/adapt_data_steles.py and then ingested with
lnapgdb.observation_manager (--test mode, on that explicit list of files). The
database is queried again at the end: a converted frame without a row is a
failure. A file modified less than --settle-minutes ago is left for the next
run, since it may still be being copied. The frames the converter skips or
fails on are recorded in the not_archived table (see lnapgdb.not_archived).

Why not the watcher service (lnapgdb-ingest@): the frames must be converted
BEFORE they are ingested, and the watcher ingests continuously through its
09:00-16:00 window, so a frame copied in during the day would be ingested
unconverted.

The conversion changes raw files IN PLACE. This is the exception authorised by
the owner for /mnt/sto01/SOAR/raw (see resources/adapt_data_steles.py).

--dry-run reads the files and the database and writes nothing but its log.

The exit status is 1 if any conversion FAILed, if any convertible file has no
row after the ingestion, or if the job or observation_manager failed;
otherwise 0.

Date of creation: 2026-12-27
"""

import argparse
import collections
import logging
import os
import re
import subprocess
import sys
import time
from json import load
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO_ROOT), str(REPO_ROOT / 'resources')]

import adapt_data_steles as converter  # noqa: E402
from lnapgdb import not_archived  # noqa: E402
from lnapgdb.log_utils import (  # noqa: E402
    ensure_not_root, get_log_dir, setup_logging)
from lnapgdb.model import get_db_credentials  # noqa: E402

SCHEMAS = ('dev', 'cyc', 'prod', 'public')
INGESTIBLE = ('CONVERTED', 'UPGRADED', 'ALREADY')
NIGHT_DIR = re.compile(r'\d{8}')
# NOTE: the files go on the command line, so their number per run is bounded.
BATCH = 500


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description='Convert, in place, and ingest the new STELES raw frames '
        'under $STELES_PATH.')
    parser.add_argument('--dry-run', action='store_true',
                        help='Convert and ingest nothing; log what would '
                        'happen.')
    parser.add_argument('--db-schema', choices=SCHEMAS, default='dev',
                        help='Database schema (default: dev).')
    parser.add_argument('--settle-minutes', type=float, default=15,
                        help='Leave files modified less than this many '
                        'minutes ago for the next run (default: 15).')
    parser.add_argument('--nprocs', type=int, default=4,
                        help='Processes used by the ingestion (default: 4).')
    return parser.parse_args(argv)


def list_frames(root, settle_minutes, now=None):
    """
    (ready, settling): the .fits files of the 8-digit night folders of `root`,
    split on whether they were last modified at least `settle_minutes` ago.
    """
    now = time.time() if now is None else now
    root = os.path.abspath(root)
    ready, settling = [], []
    for night in sorted(os.listdir(root)):
        folder = os.path.join(root, night)
        if not NIGHT_DIR.fullmatch(night) or not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if (name.startswith('.') or not name.endswith('.fits')
                    or not os.path.isfile(path)):
                continue
            recent = now - os.path.getmtime(path) < settle_minutes * 60
            (settling if recent else ready).append(path)
    return ready, settling


def not_in_db(files, db_paths):
    """The `files` whose real path is not that of any of `db_paths`."""
    known = {os.path.realpath(path) for path in db_paths}
    return [path for path in files if os.path.realpath(path) not in known]


def ingestible_files(outcomes):
    """The files of {path: converter outcome} that can be ingested."""
    return [path for path, outcome in outcomes.items()
            if outcome in INGESTIBLE]


def exit_code(failed, missing, returncodes):
    """1 if a conversion failed, a file is missing or a run returned non-0."""
    return 1 if failed or missing or any(returncodes) else 0


def config_schema():
    """db_schema of config/config.json, which overrides --db_schema."""
    with open(REPO_ROOT / 'config' / 'config.json') as f:
        return load(f).get('db_schema')


def query_raw_paths(schema):
    """raw_path of every STELES row of `schema`."""
    if schema not in SCHEMAS:
        raise ValueError(f'unknown schema: {schema}')
    creds = get_db_credentials()
    engine = create_engine(URL.create(
        drivername=creds.get('driver', 'postgresql'),
        username=creds.get('username') or creds.get('user'),
        password=creds['password'], host=creds['host'], port=creds['port'],
        database=creds['database']))
    try:
        with engine.connect() as connection:
            rows = connection.execute(text(
                f'SELECT raw_path FROM {schema}.primary_table '
                'WHERE "INSTRUME" = \'STELES\''))
            return [row[0] for row in rows]
    finally:
        engine.dispose()


def ingest(files, schema, nprocs, log_file):
    """Run observation_manager on `files`, in batches; the return codes."""
    codes = []
    for i in range(0, len(files), BATCH):
        command = [
            sys.executable, '-m', 'lnapgdb.observation_manager',
            '--instrument', 'steles', '--db_schema', schema, '--test',
            '-n', str(nprocs), '--test_images', *files[i:i + BATCH],
            '--verbose', '--log-level', 'INFO', '--log-file', log_file]
        # NOTE: no stdin, so that it can never stop at a question.
        codes.append(subprocess.run(
            command, cwd=REPO_ROOT, stdin=subprocess.DEVNULL).returncode)
    return codes


def run(args, logger, log_dir):
    """The job itself; returns the exit status."""
    root = os.environ.get('STELES_PATH')
    if not root:
        logger.error('STELES_PATH is not set (source credentials/env.sh)')
        return 1
    if not os.path.isdir(root):
        logger.error(f'STELES_PATH is not a directory: {root}')
        return 1
    forced = config_schema()
    if not args.dry_run and forced and forced != args.db_schema:
        logger.error(f"config/config.json sets db_schema '{forced}', which "
                     'observation_manager uses: cannot ingest into '
                     f"'{args.db_schema}'")
        return 1

    ready, settling = list_frames(root, args.settle_minutes)
    for path in settling:
        logger.info(f'settling\t{path}')
    new = not_in_db(ready, query_raw_paths(args.db_schema))
    logger.info(f'{len(ready) + len(settling)} file(s) listed, {len(new)} '
                f'new, {len(settling)} settling')
    if not new:
        logger.info('nothing new')

    outcomes, refused = {}, []
    for path in new:
        outcome, reason = converter.process_file(
            path, apply=not args.dry_run)[:2]
        outcomes[path] = outcome
        logger.log(logging.ERROR if outcome == 'FAIL' else logging.INFO,
                   '\t'.join(filter(None, (outcome, path, reason))))
        if outcome not in INGESTIBLE:
            refused.append((path, f'conversion {outcome}: {reason}'))

    if not args.dry_run:
        not_archived.update(
            args.db_schema,
            (not_archived.make_row(*entry) for entry in refused),
            logger=logger)

    files = ingestible_files(outcomes)
    codes, missing = [], []
    if files and not args.dry_run:
        codes = ingest(files, args.db_schema, args.nprocs,
                       str(log_dir / 'lnapgdb_ingest_steles.log'))
        if any(codes):
            logger.error(f'observation_manager returned {codes}')
        missing = not_in_db(files, query_raw_paths(args.db_schema))
        for path in missing:
            logger.error(f'missing from the database\t{path}')

    count = collections.Counter(outcomes.values())
    ingested = 0 if args.dry_run else len(files) - len(missing)
    logger.info(
        f"SUMMARY{' (dry run)' if args.dry_run else ''}: new={len(new)} "
        f"settling={len(settling)} converted={count['CONVERTED']} "
        f"upgraded={count['UPGRADED']} already={count['ALREADY']} "
        f"skipped={count['SKIP']} failed={count['FAIL']} "
        f'ingested={ingested} missing={len(missing)}')
    return exit_code(count['FAIL'], missing, codes)


def main(argv=None):
    args = parse_args(argv)
    ensure_not_root()
    log_dir = get_log_dir()
    logger = setup_logging(
        logger_name='steles_daily_ingest', verbose=True,
        logfile=str(log_dir / 'steles_daily_ingest.log'))
    try:
        return run(args, logger, log_dir)
    except SQLAlchemyError as e:
        # NOTE: the type only: the message can name the server and the user.
        logger.error(f'database query failed: {type(e).__name__}')
        return 1


if __name__ == '__main__':
    sys.exit(main())

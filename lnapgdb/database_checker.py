#!/bin/env python3

import os
import argparse
import logging
from json import load
from pathlib import Path
from datetime import datetime, timedelta
from sqlalchemy import text

try:
    from .log_utils import setup_logging, get_log_dir, ensure_not_root
    from .insertdb import InsertDB
    from .file_watcher import resolve_instrument_directories
    from .data_collector import resolve_exclusion_rules, find_excluded
    from .fits_io import FITS_EXTENSIONS, has_fits_extension
except ImportError:
    # Allow running this file directly without the package having been
    # installed, by putting the repo root on sys.path and importing lnapgdb
    # as a regular top-level package instead.
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from lnapgdb.log_utils import setup_logging, get_log_dir, ensure_not_root
    from lnapgdb.insertdb import InsertDB
    from lnapgdb.file_watcher import resolve_instrument_directories
    from lnapgdb.data_collector import resolve_exclusion_rules, find_excluded
    from lnapgdb.fits_io import FITS_EXTENSIONS, has_fits_extension


def default_check_date():
    """Return the default night (YYYYMMDD) checked when no date is given: yesterday."""
    return (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")


def missing_log_path(date):
    """
    Path of the missing-files log for a given night (YYYYMMDD). Written by
    DatabaseChecker.run() and read back by retry_missing.py, which uses this
    same function to locate the file and re-attempt ingestion of exactly the
    files it lists.
    """
    return get_log_dir() / f"missing_files_{date}.log"


def _like_escape(value):
    return value.replace('!', '!!').replace('%', '!%').replace('_', '!_')


class DatabaseChecker:
    def __init__(self, directories=None, config=None, db=None, date=None,
                 extensions=None, schema="public"):
        if config:
            # NOTE: an instrument has one directory per raw root (its own and
            # that of every source listing it) and instruments share roots
            # (CAM1, CAM2 and CAM4 are all in the BC060 and ZE060 roots): each
            # directory is scanned once, or its files would be listed (and
            # retried) once per instrument and root. The files are not
            # attributed to an instrument here: a file is missing or not by its
            # raw_path, and retry_missing.py routes each one by its INSTRUME.
            self.directories = list(dict.fromkeys(
                full_path for _, full_path, exists in resolve_instrument_directories(config)
                if exists
            ))
        else:
            self.directories = [Path(d) for d in (directories or [])]

        self.db = db
        self.schema = schema
        # NOTE: files that an exclusion rule of the config keeps out of the
        # database are not "missing"; see run().
        self.exclusion_rules = resolve_exclusion_rules(config)
        self.excluded_files = {}
        self.extensions = extensions or set(FITS_EXTENSIONS)

        # Default to yesterday if no date is provided
        self.date = date or default_check_date()

    def _fast_scan_fits(self, directory_path):
        """Recursively find FITS files using the high-performance os.scandir."""
        files = []
        stack = [str(directory_path)]

        while stack:
            current_dir = stack.pop()
            try:
                with os.scandir(current_dir) as entries:
                    for entry in entries:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            if has_fits_extension(entry.name, self.extensions):
                                files.append(entry.path)
            except OSError as e:
                print(f"Warning: Could not read directory {current_dir}: {e}")

        return files

    def _find_date_directories(self, root_directory):
        """
        Recursively locate every directory named exactly self.date under
        root_directory, regardless of nesting depth. This covers both flat
        layouts (root/YYYYMMDD, e.g. bc060) and nested ones (root/channel/
        YYYYMMDD, e.g. sparc4's per-camera mounts) without needing to know
        the layout ahead of time.
        """
        matches = []
        stack = [str(root_directory)]

        while stack:
            current_dir = stack.pop()
            try:
                with os.scandir(current_dir) as entries:
                    for entry in entries:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        if entry.name == self.date:
                            matches.append(Path(entry.path))
                        else:
                            stack.append(entry.path)
            except OSError as e:
                print(f"Warning: Could not read directory {current_dir}: {e}")

        return matches

    def scan_files(self):
        """Recursively scans all active raw directories for the target date."""
        files = []

        for directory in self.directories:
            date_directories = self._find_date_directories(directory)

            if not date_directories:
                print(f"No '{self.date}' directory found under: {directory}")
                continue

            for date_directory in date_directories:
                files.extend(self._fast_scan_fits(date_directory))

        return files

    def get_registered_files(self):
        """
        Fetch the raw_path of every file already ingested for this date: the
        rows whose raw_path lies in a folder named exactly the date, under one
        of the scanned directories ('<dir>/<date>/...' or
        '<dir>/<channel>/<date>/...'). The identity of an ingested file is its
        raw_path (unique); FILENAME is not unique and is not used. The paths
        are returned normalised, to be compared with the normalised disk paths.
        """
        if not self.directories:
            return set()

        date = _like_escape(self.date)
        params = {}
        clauses = []
        for i, directory in enumerate(self.directories):
            prefix = _like_escape(str(directory).rstrip('/'))
            params[f'a{i}'] = f"{prefix}/%/{date}/%"
            params[f'b{i}'] = f"{prefix}/{date}/%"
            clauses.append(f"raw_path LIKE :a{i} ESCAPE '!' "
                           f"OR raw_path LIKE :b{i} ESCAPE '!'")

        query = text(
            f"SELECT raw_path FROM {self.schema}.primary_table "
            f"WHERE {' OR '.join(clauses)}")

        with self.db.engine.connect() as conn:
            result = conn.execute(query, params).fetchall()

        return {os.path.normpath(row[0]) for row in result if row[0]}

    def run(self):
        """
        Scan disk, cross-reference against the DB, and log whichever files
        are missing. A file that is not in the DB but that an exclusion rule
        of the config keeps out of it (found by its header, see
        data_collector.find_excluded) is not missing: it is counted apart
        (self.excluded_files, {file: reason}) and left out of the log.
        Returns the path to the missing-files log written (the
        same path retry_missing.py resolves via missing_log_path()), or None
        if there was nothing to report.
        """
        files = self.scan_files()

        if not files:
            print(f"Nenhum arquivo local encontrado no disco para a data: {
                  self.date}")
            return None

        print(f"Avaliando {len(
            files)} arquivos no disco. Buscando no banco de dados schema '{self.schema}'...")

        db_files = self.get_registered_files()

        # Cross-reference by raw_path, the identity of an ingested file in the
        # DB (FILENAME is not unique)
        missing_files = [
            file for file in files
            if os.path.normpath(os.path.abspath(file)) not in db_files]

        self.excluded_files = find_excluded(missing_files, self.exclusion_rules)
        if self.excluded_files:
            missing_files = [file for file in missing_files
                             if file not in self.excluded_files]
            print(f"Arquivos excluidos da ingestao por regra (nao sao "
                  f"faltantes): {len(self.excluded_files)}")

        print(f"Arquivos faltantes: {len(missing_files)}")

        if missing_files:
            log_name = missing_log_path(self.date)

            # Log to file for batch processing/retry
            with open(log_name, "w", encoding="utf-8") as f:
                for file in missing_files:
                    f.write(f"{file}\n")

            print(f"Log de arquivos faltando salvo em: {log_name}")
            return str(log_name)
        else:
            print(
                "✅ Sucesso! Todos os arquivos do disco estão presentes no banco de dados"
                + (" (exceto os excluidos por regra)." if self.excluded_files
                   else "."))
            return None


def parse_arguments():
    parser = argparse.ArgumentParser(
        description='Check whether all raw FITS files for a given night were ingested into the DB.')
    parser.add_argument('--config', type=str, default='config.json',
                        help='Path to the configuration file')
    parser.add_argument('--db_schema', type=str, default='public',
                        choices=['public', 'dev', 'cyc', 'prod'],
                        help='Database schema to check')
    parser.add_argument('--date', type=str,
                        help='Night to check, format YYYYMMDD. Defaults to yesterday.')
    parser.add_argument('--log-file', type=str,
                        default=str(get_log_dir() / 'database_checker.log'),
                        help='Path to the log file')
    parser.add_argument('--log-level', type=str, default='INFO',
                        help='Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)')
    parser.add_argument('--debug', action='store_true',
                        help='Enable debug mode (sets log level to DEBUG)')
    return parser.parse_args()


def main():
    ensure_not_root()

    args = parse_arguments()

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root_dir, 'config', args.config), 'r') as f:
        config = load(f)

    db_schema = config.get('db_schema') or args.db_schema

    level_map = {
        'DEBUG': logging.DEBUG, 'INFO': logging.INFO, 'WARNING': logging.WARNING,
        'ERROR': logging.ERROR, 'CRITICAL': logging.CRITICAL,
    }
    log_level_int = logging.DEBUG if args.debug else level_map.get(
        args.log_level.upper(), logging.INFO)

    logger = setup_logging(
        logger_name="lnapgdb.database_checker",
        loglevel=log_level_int,
        logfile=args.log_file,
        verbose=True,
    )

    # Reuse InsertDB purely for its credential loading / engine setup, so
    # the checker never has to duplicate (and risk drifting from) how the
    # ingestion process connects to Postgres. This opens a short-lived,
    # read-only-usage connection - it does not insert anything.
    db = InsertDB(config=config, args=args, logger=logger)

    checker = DatabaseChecker(
        config=config,
        db=db,
        date=args.date,
        schema=db_schema,
    )
    checker.run()


if __name__ == "__main__":
    main()

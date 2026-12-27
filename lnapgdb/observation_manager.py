#!/bin/python3

"""
Observation Manager

Create the database manager, which should be able to gather the new images from within a set of directories (whose could be defined in a config file)
Decide if we go for a config file or if we just use environment variables to set the directories to be monitored
The manager must be able to handle a large number of directories and images within
The code needs to keep track of the images that have already been processed
The list of new images at any given moment should be handled to the data_collector.py, which will extract the metadata, validate them and return as a pandas df
Finally, the manager handles the df to the insertdb.py module for database insertion

Copyright (c) 2026, LNA - Laboratório Nacional de Astrofísica, Brazil. All rights reserved.
"""

import os
import re
import glob
import json
from json import load
import time
import argparse
import logging
import subprocess
from datetime import datetime
from pathlib import Path

try:
    from .log_utils import setup_logging, get_log_dir, ensure_not_root, close_and_timestamp_logfile
    from .data_collector import DataCollector, normalise_issue
    from .insertdb import InsertDB
    from .file_watcher import FileWatcher
    from .sources import resolve_sources
    from . import not_archived
    # from .database_checker import DatabaseChecker
except ImportError:
    # Allow running this file directly (e.g. `python3 observation_manager.py`)
    # without the package having been installed, by putting the repo root on
    # sys.path and importing lnapgdb as a regular top-level package instead.
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from lnapgdb.log_utils import setup_logging, get_log_dir, ensure_not_root, close_and_timestamp_logfile
    from lnapgdb.data_collector import DataCollector, normalise_issue
    from lnapgdb.insertdb import InsertDB
    from lnapgdb.file_watcher import FileWatcher
    from lnapgdb.sources import resolve_sources
    from lnapgdb import not_archived


def parse_arguments():
    parser = argparse.ArgumentParser(description='Observation Manager')
    parser.add_argument('--storage_dirs', nargs='*', default=[],
                        help='Root directories to monitor for new images')
    parser.add_argument('--config', type=str, default='config.json',
                        help='Path to the configuration file')
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--instrument', type=str,
                        help="The single instrument (a key of config "
                             "'instruments', e.g. sparc4, cam1) this run "
                             "ingests; files whose INSTRUME header resolves "
                             "to another instrument are rejected and "
                             "reported, never inserted (except those of an "
                             "instrument sharing its raw directory, which are "
                             "skipped silently). All the raw roots of the "
                             "instrument are watched")
    target.add_argument('--source', type=str,
                        help="A raw root shared by several instruments (a key "
                             "of config 'sources', e.g. bc060, ze060): "
                             "watches that root and ingests every file whose "
                             "INSTRUME is one of the instruments listed by "
                             "the source, each with its own model and "
                             "settings. A file with another INSTRUME, or "
                             "none, is rejected and reported, never inserted")
    parser.add_argument('--db_schema', type=str,
                        default='public',
                        choices=['public', 'dev', 'cyc', 'prod'],
                        help='Database schema to use for insertion')
    parser.add_argument('--nprocs', '-n', type=int, default=None,
                        help='Number of processes to use for parallel processing of '
                             '--test_images. Ignored when running as a service (watching '
                             'directories): that mode always tries to use ~80%% of the '
                             'available CPUs, falling back to single-file processing if '
                             'that fails. If not given here, --test_images defaults to '
                             'single-file processing.')
    parser.add_argument('--test', action='store_true',
                        help='Run in test mode (processes a predefined set of test images)')
    parser.add_argument('--watch-dir', nargs='+',
                        help='Directories to watch for new images')
    parser.add_argument('--cadence', type=int, default=10,
                        help='Time interval (in seconds) to check for new images')
    parser.add_argument('--avoid_work_hours', action='store_true',
                        help="Stop watching directories during the night.")
    parser.add_argument('--scan-window', type=str, default='10:00-16:00',
                        help="Local-time window HH:MM-HH:MM in which the "
                             "service processes new files; outside it the "
                             "service waits (default: 10:00-16:00)")
    parser.add_argument('--exit-after-window', action='store_true',
                        help="Exit cleanly once the scan window has ended "
                             "for the day instead of waiting for the next "
                             "one (for a systemd timer that starts the "
                             "service every morning)")
    parser.add_argument('--state-file', type=str, default=None,
                        help="JSON file where the watcher keeps its "
                             "checkpoint, so a restarted service resumes "
                             "where it stopped instead of skipping the files "
                             "written while it was down")
    parser.add_argument("--check-db", action="store_true",
                        help="Check if FITS files are already inserted in the database.")
    parser.add_argument("--date", type=str, help="Data no formato YYYYMMDD")
    parser.add_argument("--test_images", nargs="+",
                        help="List of test images to process in test mode. "
                             "Accepts literal file paths and/or quoted glob "
                             "patterns (e.g. '/mnt/sparc4/*/20260829/*.fits'), "
                             "which are expanded internally so the shell never "
                             "has to expand large file lists itself.")
    parser.add_argument('--log-level', type=str, default='WARNING',
                        help='Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)')
    parser.add_argument('--log-file', type=str,
                        default=str(get_log_dir() / 'observation_manager.log'),
                        help='Path to the log file')
    parser.add_argument('--failed-files-log', type=str,
                        default=os.environ.get(
                            'FAILED_FILES_LOG_PATH',
                            str(get_log_dir() / 'failed_files.log')),
                        help='Path to the file recording failed FITS files')
    parser.add_argument('--debug', action='store_true',
                        help='Enable debug mode (sets log level to DEBUG)')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='Enable verbose logging')

    args = parser.parse_args()
    if args.instrument is not None:
        args.instrument = args.instrument.strip().lower()
    if args.source is not None:
        args.source = args.source.strip().lower()
    try:
        start_text, end_text = args.scan_window.split('-')
        args.scan_start = datetime.strptime(start_text.strip(), '%H:%M').time()
        args.scan_end = datetime.strptime(end_text.strip(), '%H:%M').time()
    except ValueError:
        parser.error(f"--scan-window must look like HH:MM-HH:MM, got {args.scan_window!r}")
    if args.scan_start >= args.scan_end:
        parser.error("--scan-window start must be earlier than its end")
    return args


def get_git_branch():
    try:
        branch = subprocess.check_output(
            ['git', 'rev-parse', '--abbrev-ref', 'HEAD'],
            stderr=subprocess.DEVNULL
        ).decode('utf-8').strip()
        return branch
    except Exception:
        return "dev"


def get_schema_from_branch(branch):
    if branch == 'main':
        return 'prod'
    elif branch == 'cyc':
        return 'cyc'
    elif branch == 'dev':
        return 'dev'
    elif '_dev' in branch:
        return 'public'
    else:
        return 'public'


_NIGHT_DIR_RE = re.compile(r'^\d{8}$')
_ISSUE_SAMPLE_LIMIT = 5


def night_from_path(path):
    """
    Night (YYYYMMDD) of a raw file: the nearest path component above the file
    whose name is exactly eight digits, or 'unknown' when there is none.
    """
    for part in reversed(Path(str(path)).parts[:-1]):
        if _NIGHT_DIR_RE.match(part):
            return part
    return 'unknown'


def without_excluded(files, collector):
    """
    `files` without those that `collector` (DataCollector, or None) kept out
    of the database by an exclusion rule, or that belong to another instrument
    sharing the raw directory (collector.foreign_files): they are not
    failures, so they never go to the failed-files log.
    """
    excluded = {r['file'] for r in getattr(collector, 'last_results', [])
                if r.get('excluded')}
    excluded.update(getattr(collector, 'foreign_files', []))
    return [f for f in files if f not in excluded]


def excluded_note(collector):
    """' N file(s) excluded by rule.' for a run summary, '' when none."""
    n = collector.outcome_counts()['excluded'] if collector else 0
    return f" {n} file(s) excluded by rule." if n else ''


def record_ingest_issues(manager, mode, db_schema, collector,
                         inserter=None, insert_error=None):
    """
    Append what one collect+insert cycle found to the per-instrument/night
    JSON Lines files read by lnapgdb.ingest_report:
    <log dir>/ingest_issues/<instrument>_<night>.jsonl.

    Per (instrument, night) present in the batch it writes one 'batch'
    summary, the AGGREGATED warning/error messages ('aggregate': keyed by
    level, message template and header key, with a count and a few sample
    files/values) and one COMPLETE record per rejected file ('rejected'),
    per file the database refused ('insert_failed') and per file kept out of
    the database by an exclusion rule ('excluded', with its reason). An
    excluded file is neither rejected nor failed, and counts in 'excluded' of
    the 'batch' summary.

    `collector` supplies DataCollector.last_results; `inserter` (InsertDB)
    supplies last_insert_failures, and is None when no insertion was attempted.
    `insert_error` is the exception raised by the insertion step, if any.

    The same refusals are recorded in the not_archived table (see
    lnapgdb.not_archived), in test_images mode too since it inserts for real,
    and the rows of the files inserted now are removed from it.

    # NOTE: Never raises. This is bookkeeping for a report and must not be
    # able to stop or fail an ingestion.
    """
    try:
        ts = datetime.now().isoformat(timespec='seconds')

        insert_failures = {}
        if insert_error is not None:
            error_text = (str(insert_error).strip().splitlines()
                          or [type(insert_error).__name__])[0][:300]
        elif inserter is not None:
            for failure in inserter.last_insert_failures:
                insert_failures[os.path.abspath(str(failure['file']))] = \
                    failure['reason']

        groups = {}
        for result in collector.last_results:
            instrument = result.get('instrument') or 'unknown'
            night = night_from_path(result['file'])
            groups.setdefault((instrument, night), []).append(result)

        out_dir = get_log_dir() / 'ingest_issues'
        out_dir.mkdir(parents=True, exist_ok=True)

        for (instrument, night), results in groups.items():
            common = {'ts': ts, 'mode': mode, 'instrument': instrument,
                      'night': night}
            valid = [r for r in results if r['valid']]
            excluded = [r for r in results if r.get('excluded')]
            rejected = [r for r in results
                        if not r['valid'] and not r.get('excluded')]

            failed = []
            for r in valid:
                if insert_error is not None:
                    failed.append((r['file'], f"Insertion exception: {error_text}"))
                elif os.path.abspath(str(r['file'])) in insert_failures:
                    failed.append((r['file'], insert_failures[
                        os.path.abspath(str(r['file']))]))

            inserted = (len(valid) - len(failed)
                        if inserter is not None and insert_error is None else 0)

            records = [dict(common, type='batch', db_schema=db_schema,
                            collected=len(results), valid=len(valid),
                            rejected=len(rejected), inserted=inserted,
                            insert_failed=len(failed),
                            excluded=len(excluded))]

            aggregates = {}
            for r in results:
                for issue in r['issues']:
                    template, key, value = normalise_issue(
                        issue['message'], r['file'])
                    agg = aggregates.setdefault(
                        (issue['level'], template, key),
                        {'count': 0, 'files': [], 'values': []})
                    agg['count'] += 1
                    if (r['file'] not in agg['files']
                            and len(agg['files']) < _ISSUE_SAMPLE_LIMIT):
                        agg['files'].append(r['file'])
                    if (value is not None and value[:200] not in agg['values']
                            and len(agg['values']) < _ISSUE_SAMPLE_LIMIT):
                        agg['values'].append(value[:200])
            for (level, template, key), agg in aggregates.items():
                records.append(dict(common, type='aggregate', level=level,
                                    template=template, key=key, **agg))

            for r in rejected:
                records.append(dict(common, type='rejected', file=r['file'],
                                    messages=r['issues']))
            for file, reason in failed:
                records.append(dict(common, type='insert_failed', file=file,
                                    reason=reason))
            for r in excluded:
                records.append(dict(common, type='excluded', file=r['file'],
                                    reason=r.get('reason', '')))

            safe_instrument = re.sub(r'[^A-Za-z0-9_.-]', '_', instrument)
            with open(out_dir / f'{safe_instrument}_{night}.jsonl', 'a',
                      encoding='utf-8') as f:
                for record in records:
                    f.write(json.dumps(record, ensure_ascii=False,
                                       default=str) + '\n')
    except Exception as e:
        manager.logger.error(f"Could not record ingest issues: {e}")

    not_archived.record_cycle(
        db_schema, getattr(collector, 'last_results', []),
        insert_failures=getattr(inserter, 'last_insert_failures', []),
        insert_error=insert_error,
        engine=getattr(inserter, 'engine', None), logger=manager.logger)


class ObservationManager:
    def __init__(self, args):
        self.storage_dirs = args.storage_dirs
        self.root_dir = os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))

        try:
            self.config = self.load_config(os.path.join(
                self.root_dir, 'config', args.config))
        except Exception as e:
            raise RuntimeError(f'Error loading config file: {e}')

        self.db_schema = self.config.get('db_schema') if self.config.get(
            'db_schema') else args.db_schema

        level_map = {
            'DEBUG': logging.DEBUG,
            'INFO': logging.INFO,
            'WARNING': logging.WARNING,
            'ERROR': logging.ERROR,
            'CRITICAL': logging.CRITICAL
        }

        log_level_int = logging.DEBUG if args.debug else level_map.get(
            args.log_level.upper(), logging.WARNING)

        # Ensure parent directory for main log file exists
        if args.log_file:
            log_dir = os.path.dirname(os.path.abspath(args.log_file))
            os.makedirs(log_dir, exist_ok=True)

        self.logger = setup_logging(
            loglevel=log_level_int,
            logfile=args.log_file,
            verbose=args.verbose
        )

        # Setup and validate failed files log path
        self.failed_files_log = args.failed_files_log
        if self.failed_files_log:
            failed_dir = os.path.dirname(
                os.path.abspath(self.failed_files_log))
            try:
                os.makedirs(failed_dir, exist_ok=True)
            except Exception as e:
                self.logger.error(
                    f"Could not create directory for failed files log ({failed_dir}): {e}")

        self.debug = args.debug
        self.test = args.test

        self.processed_images = set()

        self.models_dir = os.path.join(self.root_dir, 'models')
        self.primary_model = self.load_primary_model(
            self.models_dir, self.logger)
        self.instrument_models = self.load_instrument_models(
            self.config, self.models_dir, self.logger)

        self.last_check_time = time.time()
        self.cadence = args.cadence

    def write_failed_files(self, file_paths, reason="Unknown error"):
        """Directly record failed files to the designated log path."""
        if not self.failed_files_log or not file_paths:
            return

        try:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with open(self.failed_files_log, "a") as f:
                for path in file_paths:
                    f.write(f"{timestamp}\t{path}\t{reason}\n")
        except Exception as e:
            self.logger.error(f"Failed writing to failed files log ({
                              self.failed_files_log}): {e}")

    @staticmethod
    def load_config(config_path):
        with open(config_path, 'r') as f:
            return load(f)

    @staticmethod
    def load_primary_model(models_dir, logger=logging.getLogger()):
        primary_model_file = os.path.join(models_dir, 'primary_table.json')
        if os.path.exists(primary_model_file):
            logger.info(f'Loading primary model from {primary_model_file}')
            with open(primary_model_file, 'r') as f:
                primary_model_mapping = load(f)
        else:
            logger.critical(
                f'Primary model file not found: {primary_model_file}')
            raise FileNotFoundError(
                f'Primary model file not found: {primary_model_file}')

        primary_model = {}
        for col in primary_model_mapping:
            colname = col['colname']
            primary_model[colname] = col

        return primary_model

    @staticmethod
    def load_instrument_models(config, models_dir, logger=logging.getLogger()):
        instrument_models = {}

        for instrument_name, instrument_data in config.get('instruments', {}).items():
            instrument_models[instrument_name] = {}

            model_name = instrument_data.get('model_name')
            if not model_name:
                logger.critical(f'Model name not defined for {
                                instrument_name}')
                raise ValueError(f'Model name not defined for {
                                 instrument_name}')

            model_file = os.path.join(models_dir, model_name)

            if os.path.exists(model_file):
                logger.info(f'Loading model for {
                            instrument_name} from {model_file}')
                with open(model_file, 'r') as f:
                    instrument_models_mapping = load(f)
            else:
                logger.critical(f'Model file for instrument {
                                instrument_name} not found: {model_file}')
                raise FileNotFoundError(
                    f'Model file for {instrument_name} not found: {model_file}')

            if not isinstance(instrument_models_mapping, list):
                raise ValueError(f'Invalid model format for {instrument_name}')

            for col in instrument_models_mapping:
                colname = col['colname']
                instrument_models[instrument_name][colname] = col

        return instrument_models


def main():
    ensure_not_root()

    args = parse_arguments()
    observation_manager = ObservationManager(args)
    db_schema = observation_manager.db_schema

    # NOTE: a run ingests either exactly one instrument (--instrument), or
    # every instrument listed by one source (--source: a raw root shared by
    # several instruments, each file routed by its INSTRUME header).
    known_instruments = sorted(
        str(k).lower()
        for k in observation_manager.config.get('instruments', {}))
    if args.source:
        sources = resolve_sources(observation_manager.config)
        if args.source not in sources:
            observation_manager.logger.critical(
                f"Unknown source '{args.source}'; configured sources: "
                f"{sorted(sources)}")
            exit(2)
        unknown = [i for i in sources[args.source]['instruments']
                   if i not in known_instruments]
        if unknown or not sources[args.source]['instruments']:
            observation_manager.logger.critical(
                f"Source '{args.source}' lists instruments that are not "
                f"configured ({unknown}) or none at all; configured "
                f"instruments: {known_instruments}")
            exit(2)
    elif args.instrument not in known_instruments:
        observation_manager.logger.critical(
            f"Unknown instrument '{args.instrument}'; configured "
            f"instruments: {known_instruments}")
        exit(2)

    if args.watch_dir:
        watcher = FileWatcher(
            directories=args.watch_dir,
            poll_interval=args.cadence,
            exclude_today_dir=args.avoid_work_hours,
            state_file=args.state_file
        )
    else:
        watcher = FileWatcher(
            config=observation_manager.config,
            poll_interval=args.cadence,
            exclude_today_dir=args.avoid_work_hours,
            instrument=args.instrument,
            source=args.source,
            state_file=args.state_file
        )

    git_branch = get_git_branch()
    db_schema_from_branch = get_schema_from_branch(git_branch)
    if db_schema_from_branch != db_schema:
        observation_manager.logger.warning(
            f"Git branch '{git_branch}' suggests using database schema '{db_schema_from_branch}', but config specifies '{db_schema}'.")
        observation_manager.logger.warning(
            "Please select which branch you want to use:\n"
            "1 - Use schema from config file\n"
            "2 - Use schema from git branch"
        )

        if os.isatty(0):
            user_input = input("Enter 1 or 2 (default is 1): ").strip()
            if user_input == '2':
                db_schema = db_schema_from_branch
                observation_manager.logger.info(
                    f"Using database schema '{db_schema}' from git branch '{git_branch}'.")
            else:
                observation_manager.logger.info(
                    f"Using database schema '{db_schema}' from config file.")
            user_input = input("Do you want to continue? (y/n): ").strip()
            if user_input.lower() == 'n':
                observation_manager.logger.info("Exiting as per user request.")
                exit(0)
        else:
            observation_manager.logger.warning(
                "Non-interactive environment detected. Defaulting to schema from config file.")

    if args.test_images:
        expanded_images = []
        for pattern in args.test_images:
            if glob.has_magic(pattern):
                matches = glob.glob(pattern, recursive=True)
                if not matches:
                    observation_manager.logger.warning(
                        f"No files matched pattern: {pattern}")
                expanded_images.extend(matches)
            else:
                expanded_images.append(pattern)
        args.test_images = sorted(set(expanded_images))

        if not args.test_images:
            observation_manager.logger.error(
                "No test images found after expanding patterns/paths.")
            exit(1)

        # Manual runs never guess at parallelism: use exactly what the user
        # asked for with --nprocs, or fall back to single-file processing.
        test_nprocs = args.nprocs if args.nprocs else 1
        observation_manager.logger.info(
            f"Processing {len(args.test_images)} test images using {
                test_nprocs} process(es).")
        data_collector = None
        try:
            data_collector = DataCollector(
                fits_files=args.test_images,
                primary_model=observation_manager.primary_model,
                instrument_models_cache=observation_manager.instrument_models,
                db_schema=db_schema,
                nprocs=test_nprocs,
                config=observation_manager.config,
                debug=args.debug,
                logger=observation_manager.logger,
                instrument=args.instrument,
                source=args.source
            )

            p_df, i_df = data_collector.collect_data()
            observation_manager.logger.debug(
                "Data collection process finished.")

            if p_df.empty:
                counts = data_collector.outcome_counts()
                observation_manager.logger.warning(
                    "No valid data collected from test images "
                    f"({counts['rejected']} rejected, "
                    f"{counts['excluded']} excluded). Exiting.")
                record_ingest_issues(
                    observation_manager, 'test', db_schema, data_collector)
                observation_manager.write_failed_files(
                    without_excluded(args.test_images, data_collector),
                    "Data collection returned empty dataframe")
                exit(0)

            try:
                db_inserter = InsertDB(
                    config=observation_manager.config,
                    args=args,
                    logger=observation_manager.logger
                )

                inserted, error_count = db_inserter.insert_batch(
                    p_df, i_df, db_schema=db_schema
                )
            except Exception as insert_exc:
                record_ingest_issues(
                    observation_manager, 'test', db_schema, data_collector,
                    insert_error=insert_exc)
                raise

            record_ingest_issues(
                observation_manager, 'test', db_schema, data_collector,
                db_inserter)

            if inserted:
                observation_manager.logger.info(
                    f"Successfully processed test images. Inserted records, failed on {
                        error_count} records."
                    + excluded_note(data_collector)
                )
            else:
                observation_manager.logger.error(
                    f"Failed to process test images. Errors encountered: {
                        error_count}"
                )
                observation_manager.write_failed_files(
                    without_excluded(args.test_images, data_collector),
                    f"Database insertion failed on {error_count} records")

        except Exception as e:
            observation_manager.logger.error(
                f'Error processing test images: {e}')
            observation_manager.write_failed_files(
                without_excluded(args.test_images, data_collector),
                f"Exception during processing: {e}")
        exit(0)

    if not watcher.directories:
        observation_manager.logger.critical(
            'No valid directories found to monitor')
        raise ValueError('No valid directories found to monitor')

    if args.check_db:
        observation_manager.logger.error(
            "Database check functionality is not implemented yet.")

    # Running unattended (as a service): always try to use ~80% of the
    # available CPUs for data collection, since a night's worth of images
    # can be large. DataCollector itself falls back to single-file
    # processing if parallel processing fails for any reason.
    service_nprocs = DataCollector.default_service_nprocs()
    observation_manager.logger.info(
        f"Service mode: using up to {service_nprocs} parallel process(es) "
        "for data collection.")

    try:
        watcher_iter = iter(watcher.watch())

        while True:
            # Everything handed out by the previous next() has been handled
            # by now, so its checkpoint is safe to persist. Skipped until the
            # watcher has initialized, so an uninitialized (0.0) checkpoint
            # never overwrites a saved one.
            if watcher.initialized:
                watcher.save_state()

            now_time = datetime.now().time()
            if not (args.scan_start <= now_time < args.scan_end):
                if args.exit_after_window and now_time >= args.scan_end:
                    observation_manager.logger.info(
                        f"Scan window {args.scan_window} has ended; exiting.")
                    break
                time.sleep(args.cadence)
                continue

            try:
                new_images = next(watcher_iter)
            except StopIteration:
                break

            if not new_images:
                continue

            observation_manager.logger.info(
                f"Processing {len(new_images)} new images.")
            observation_manager.logger.debug(
                "Starting data collection process...")

            try:
                data_collector = DataCollector(
                    fits_files=new_images,
                    primary_model=observation_manager.primary_model,
                    instrument_models_cache=observation_manager.instrument_models,
                    db_schema=db_schema,
                    nprocs=service_nprocs,
                    config=observation_manager.config,
                    debug=args.debug,
                    logger=observation_manager.logger,
                    instrument=args.instrument,
                    source=args.source
                )

                p_df, i_df = data_collector.collect_data()
                observation_manager.logger.debug(
                    "Data collection process finished.")

            except Exception as e:
                observation_manager.logger.error(
                    f'Error collecting data from images: {e}')
                observation_manager.write_failed_files(
                    new_images, f"Collection error: {e}")
                continue

            if p_df.empty:
                # NOTE: no result at all for a non-empty batch means every
                # file belongs to another instrument sharing the raw directory
                # (already counted by the collector): nothing to warn about,
                # record or send to the failed-files log.
                if not data_collector.last_results:
                    continue
                counts = data_collector.outcome_counts()
                observation_manager.logger.warning(
                    "No valid data collected from this batch "
                    f"({counts['rejected']} rejected, "
                    f"{counts['excluded']} excluded). Skipping insertion.")
                record_ingest_issues(
                    observation_manager, 'service', db_schema, data_collector)
                observation_manager.write_failed_files(
                    without_excluded(new_images, data_collector),
                    "No valid metadata extracted")
                continue

            try:
                db_inserter = InsertDB(
                    config=observation_manager.config,
                    args=args,
                    logger=observation_manager.logger
                )

                inserted, error_count = db_inserter.insert_batch(
                    p_df, i_df, db_schema=db_schema
                )
                record_ingest_issues(
                    observation_manager, 'service', db_schema, data_collector,
                    db_inserter)

                if inserted:
                    observation_manager.logger.info(
                        f"Successfully processed batch. Inserted records, failed on {
                            error_count} records."
                        + excluded_note(data_collector)
                    )
                else:
                    observation_manager.logger.error(
                        f"Failed to process batch. Errors encountered: {
                            error_count}"
                    )
                    observation_manager.write_failed_files(
                        without_excluded(new_images, data_collector),
                        f"Batch DB insertion failed on {error_count} records")

            except Exception as e:
                observation_manager.logger.error(
                    f"Critical error during database insertion: {e}")
                record_ingest_issues(
                    observation_manager, 'service', db_schema, data_collector,
                    insert_error=e)
                observation_manager.write_failed_files(
                    without_excluded(new_images, data_collector),
                    f"Insertion exception: {e}")
                continue

    except KeyboardInterrupt:
        print("\nProgram interrupted by the user. Exiting gracefully.")
        for archived_path in close_and_timestamp_logfile(observation_manager.logger):
            print(f"Closed log file and archived it as: {archived_path}")


if __name__ == "__main__":
    main()

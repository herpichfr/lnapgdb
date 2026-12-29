#!/usr/bin/env python3
"""
This module collect the header information of a list of raw files, validate
the values against the data model defined in model.py, and format the data as
a pandas table to be used for insertion into the database.
"""

import os
import glob
import argparse
import logging
import datetime
import json
import re
import warnings
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import partial

import pandas as pd
from astropy.io import fits

try:
    from .log_utils import setup_logging, get_log_dir, ensure_not_root
    from .coords import ra_to_degrees, dec_to_degrees, angle_to_degrees
    from .sources import instrument_raw_directories, resolve_sources
    from .fits_io import (image_header, is_compressed_name, is_header_only,
                          open_header_only, read_image_header, truncation)
except ImportError:
    # Allow running this file directly without the package having been
    # installed, by putting the repo root on sys.path and importing lnapgdb
    # as a regular top-level package instead.
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from lnapgdb.log_utils import setup_logging, get_log_dir, ensure_not_root
    from lnapgdb.coords import ra_to_degrees, dec_to_degrees, angle_to_degrees
    from lnapgdb.sources import instrument_raw_directories, resolve_sources
    from lnapgdb.fits_io import (image_header, is_compressed_name,
                                 is_header_only, open_header_only,
                                 read_image_header, truncation)

logger = logging.getLogger("lnapgdb")


def parse_args():
    parser = argparse.ArgumentParser(
        description="Collect and validate FITS header data for database insertion.")
    # Added nargs='+' to safely handle both quoted glob patterns and shell-expanded file lists
    parser.add_argument(
        '--fits_files', '-f', nargs='+', required=True,
        help="List of FITS files or a glob pattern (e.g., '*.fits').")
    parser.add_argument(
        '--db_schema', '-s', default=None,
        help="Database schema to use (default: dev).")
    parser.add_argument(
        '--nprocs', '-n', type=int, default=4,
        help="Number of parallel processes to use (default: 4).")
    parser.add_argument(
        '--verbose', '-v', action='store_true',
        help="Enable verbose logging.")
    parser.add_argument(
        '--logfile', '-l', default=str(get_log_dir() / 'data_collection.log'),
        help="Log file path (default: <home>/logs/data_collection.log).")
    parser.add_argument(
        '--debug', action='store_true',
        help="Run in test mode with limited files for quick testing.")
    return parser.parse_args()


class _IssueRecorder:
    """
    Logger proxy that forwards every call to the wrapped logger unchanged and
    additionally records the WARNING/ERROR/CRITICAL messages it is asked to
    emit, as {'level', 'message'} dicts in ``self.issues``.

    # NOTE: The validation messages carry no filename or instrument, and
    # process_file() runs inside ProcessPoolExecutor workers, so the only way
    # to attribute a message to its file is to capture it in-process and ship
    # it back inside the worker's (picklable) return value. The proxy itself
    # never crosses the process boundary, only the list of plain dicts does.
    """

    _RECORDED_LEVELS = {
        'warning': 'WARNING',
        'warn': 'WARNING',
        'error': 'ERROR',
        'exception': 'ERROR',
        'critical': 'CRITICAL',
        'fatal': 'CRITICAL',
    }

    def __init__(self, logger):
        self._logger = logger
        self.issues = []

    def __getattr__(self, name):
        # Only called for attributes not found on the proxy itself, i.e.
        # everything except `_logger` and `issues`.
        if name.startswith('__'):
            raise AttributeError(name)
        attr = getattr(self._logger, name)
        level = self._RECORDED_LEVELS.get(name)
        if level is None or not callable(attr):
            return attr

        def _forward(msg, *args, **kwargs):
            try:
                text = str(msg) % args if args else str(msg)
            except (TypeError, ValueError):
                text = str(msg)
            self.issues.append({'level': level, 'message': text})
            # NOTE: +1 stack level so the log record names the real caller
            # (e.g. _validate_value) instead of this forwarding function.
            kwargs['stacklevel'] = kwargs.get('stacklevel', 1) + 1
            return attr(msg, *args, **kwargs)

        return _forward


_NIGHT_FOLDER_RE = re.compile(r'^\d{8}$')


def _locate_night_folder(path, root):
    """
    Where `path` sits relative to the raw-data `root`.

    Returns None when the file is not under `root`, else (folder, is_night):
    the nearest parent component named exactly eight digits and True, or,
    when there is none, the name of the immediate parent directory ('.' for a
    file directly in `root`) and False. Both paths are realpath-normalised;
    only the directory of `path` is resolved, so a symlinked file is judged
    by where it sits, not by where it points.
    """
    folder_dir = os.path.realpath(os.path.dirname(os.path.abspath(path)))
    rel = os.path.relpath(folder_dir, os.path.realpath(root))
    if rel == '..' or rel.startswith('..' + os.sep) or os.path.isabs(rel):
        return None
    parts = [p for p in rel.split(os.sep) if p and p != '.']
    for part in reversed(parts):
        if _NIGHT_FOLDER_RE.match(part):
            return part, True
    return (parts[-1] if parts else '.'), False


def check_night_folder(path, root, date_obs, today):
    """
    Is the night folder of the raw file `path` (under `root`) correctly named?

    Returns (ok, reason); `reason` is '' when ok. A file that is not under
    `root` is always ok. Otherwise the file is MISNAMED when:
      (a) no parent component is named YYYYMMDD ('not a YYYYMMDD folder');
      (b) that name is not a valid calendar date;
      (c) its date is after `today` (a datetime.date, local);
      (d) `date_obs` (the header's DATE-OBS, any string whose first ten
          characters are YYYY-MM-DD, or None) parses and its date is neither
          the folder date N nor N+1 (UTC-3: an evening observation on local
          night N has DATE-OBS N or N+1). An absent or unparseable DATE-OBS
          skips (d).
    """
    located = _locate_night_folder(path, root)
    if located is None:
        return True, ''
    folder, is_night = located
    if not is_night:
        return False, 'not a YYYYMMDD folder'
    try:
        folder_date = datetime.datetime.strptime(folder, '%Y%m%d').date()
    except ValueError:
        return False, f"'{folder}' is not a valid calendar date"
    if folder_date > today:
        return False, f'date {folder_date} is in the future'
    if date_obs not in (None, ''):
        try:
            obs_date = datetime.datetime.strptime(
                str(date_obs).strip()[:10], '%Y-%m-%d').date()
        except ValueError:
            return True, ''
        if obs_date not in (folder_date,
                            folder_date + datetime.timedelta(days=1)):
            return False, (f'DATE-OBS {obs_date} does not match folder date '
                           f'{folder_date}')
    return True, ''


def resolve_night_folder_roots(config):
    """
    {instrument (lower case): resolved raw root} of the instruments whose
    config entry has "enforce_night_folder": true. The roots of an instrument
    are its raw_data_directory and the root of every source listing it (see
    sources.instrument_raw_directories()), realpath-normalised: the value is
    the root as a str when the instrument has one, a list of them when it has
    several (process_file accepts both). A root that still holds an unresolved
    variable is skipped (with a warning); an instrument left with none is
    absent, which leaves it unenforced.
    """
    roots = {}
    for name, inst in ((config or {}).get('instruments') or {}).items():
        if not inst.get('enforce_night_folder'):
            continue
        resolved = []
        for raw_dir in instrument_raw_directories(config, name):
            if '$' in raw_dir:
                logger.warning(
                    f"Night-folder check skipped for '{name}': "
                    f"raw_data_directory '{raw_dir}' is not resolved.")
                continue
            resolved.append(os.path.realpath(raw_dir))
        if not resolved:
            logger.warning(
                f"Night-folder check skipped for '{name}': "
                "raw_data_directory '' is not resolved.")
            continue
        roots[name.lower()] = resolved[0] if len(resolved) == 1 else resolved
    return roots


def resolve_legacy_instruments(config):
    """
    Set of lower-cased names of the instruments whose config entry has a
    truthy "legacy". Their header keywords outside the data model are
    ignored silently (see DataCollector.validate_data(track_unknown_keys)).
    """
    return {name.lower()
            for name, inst in ((config or {}).get('instruments') or {}).items()
            if inst.get('legacy')}


def resolve_ignored_keywords(config):
    """
    {instrument (lower case): set of upper-cased header keywords} from the
    "ignored_keywords" list of each instrument's config entry. A header key on
    the list that is also outside the data model is left out of the check
    entirely: it is ignored silently (see
    DataCollector.validate_data(ignored_keys)), so it never reaches the issue
    log nor the report. Instruments without such a list are absent.
    """
    return {name.lower(): {str(k).upper() for k in inst['ignored_keywords']}
            for name, inst in ((config or {}).get('instruments') or {}).items()
            if inst.get('ignored_keywords')}


def resolve_shared_directory_siblings(config):
    """
    {instrument (lower case): set of lower-cased names of the OTHER
    instruments that share a raw directory with it}. Two instruments are
    siblings when ANY of their raw roots is the same: the roots are those of
    sources.instrument_raw_directories() (own raw_data_directory plus the root
    of every source listing the instrument), expandvars'd, joined to data_root
    and normpath'd. Instruments that share a directory with another one can
    only be told apart by the INSTRUME header of each file (see
    DataCollector.process_file(shared_siblings)). Instruments that share none
    are absent.
    """
    by_directory = {}
    for name in ((config or {}).get('instruments') or {}):
        for directory in instrument_raw_directories(config, name):
            by_directory.setdefault(directory, set()).add(name.lower())
    siblings = {}
    for group in by_directory.values():
        for name in group:
            siblings.setdefault(name, set()).update(group - {name})
    return {name: others for name, others in siblings.items() if others}


def resolve_exclusion_rules(config):
    """
    {instrument (lower case): [rule, ...]} from the "exclude" entry of each
    instrument's config entry: files matching a rule are kept out of the
    database on purpose (see exclusion_reason()). The entry is one object or
    a list of objects, each with:
      "obstype"         list of OBSTYPE values, compared upper-cased;
      "label"           optional text naming the rule in the log message
                        (default 'excluded frame').
    OBJECT is never used to exclude a frame: an "object_patterns" key is
    ignored with a WARNING. A rule is {'label', 'obstype' (set)}; a rule
    without OBSTYPE values is dropped. Instruments without a rule are
    absent. No instrument has rules at present.
    """
    rules = {}
    for name, inst in ((config or {}).get('instruments') or {}).items():
        spec = inst.get('exclude')
        if not spec:
            continue
        compiled = []
        for item in ([spec] if isinstance(spec, dict) else list(spec)):
            if not isinstance(item, dict):
                logger.warning(
                    f"Exclusion rule of '{name}' ignored: '{item}' is not an "
                    "object.")
                continue
            if item.get('object_patterns'):
                logger.warning(
                    f"Exclusion rule of '{name}': object_patterns ignored "
                    "(OBJECT is not used to exclude frames).")
            obstype = {str(o).strip().upper()
                       for o in item.get('obstype') or [] if str(o).strip()}
            if obstype:
                compiled.append({
                    'label': str(item.get('label') or 'excluded frame'),
                    'obstype': obstype})
        if compiled:
            rules[name.lower()] = compiled
    return rules


def exclusion_reason(header, instrument, exclusion_rules):
    """
    Why the file with this `header` (anything with .get(), e.g. an astropy
    header) of `instrument` (lower case) is kept out of the database, or None
    when it is not. `exclusion_rules` is resolve_exclusion_rules(). A rule
    matches when the OBSTYPE card (stripped, upper-cased) is one of its
    "obstype" values; the reason is '<label> (OBSTYPE <value>)'. OBJECT is
    not looked at.
    """
    rules = (exclusion_rules or {}).get(instrument)
    if not rules:
        return None
    obstype = str(header.get('OBSTYPE') or '').strip().upper()
    for rule in rules:
        if obstype and obstype in rule['obstype']:
            return f"{rule['label']} (OBSTYPE {obstype})"
    return None


def find_excluded(files, exclusion_rules, workers=8):
    """
    {file: reason} for the `files` whose header matches an exclusion rule
    (see exclusion_reason()), the instrument being the header's INSTRUME. Used
    by the tools that look at files on disk that are not in the database
    (database_checker, ingest_report), to tell the excluded from the missing.

    Reads one header only (see fits_io.image_header()), without checksum, on
    `workers` threads. A file whose header cannot be read is not excluded
    (ingestion rejects it).
    Returns {} at once when no rule is configured.
    """
    if not exclusion_rules or not files:
        return {}

    def check(path):
        try:
            header = read_image_header(path)
            instrument = str(header.get('INSTRUME') or '').strip().lower()
            return path, exclusion_reason(header, instrument, exclusion_rules)
        except Exception:
            return path, None

    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return {path: reason for path, reason
                    in pool.map(check, list(files)) if reason}


_KEY_PREFIX_RE = re.compile(r"Key '([^']*)'")
_HAS_VALUE_RE = re.compile(r"\bhas value '(.*?)' which")
_HAS_COORD_RE = re.compile(r"\bhas (RA|DEC) '(.*?)' which")


def normalise_issue(message, file=None):
    """
    Reduce a validation message to (template, key, value) so that messages
    that differ only in the header key, the offending value or the file path
    aggregate together.

    The header key (the leading "Key '<key>'"), the quoted offending value
    ("has value '<value>' which ...", and the RA/DEC variant) and the file
    path are replaced by {key}, {value} and {file}. key/value are None when
    the message has no such part. Constants of the data model (allowed
    ranges, default values) stay in the template on purpose: they tell
    different violations of the same key apart.

    # NOTE: only the QUOTED value is replaced, never a bare substring: a
    # value such as 'T' or '0' would otherwise also hit unrelated text.
    """
    template = message
    key = None
    value = None

    m = _KEY_PREFIX_RE.match(template)
    if m:
        key = m.group(1)
        template = "Key '{key}'" + template[m.end():]

    m = _HAS_VALUE_RE.search(template)
    if m:
        value = m.group(1)
        template = template.replace(f"'{value}'", "'{value}'")
    else:
        m = _HAS_COORD_RE.search(template)
        if m:
            key = key or m.group(1)
            value = m.group(2)
            template = template.replace(f"'{value}'", "'{value}'")

    if file:
        for path in {str(file), os.path.abspath(str(file))}:
            template = template.replace(path, '{file}')

    return template, key, value


# NOTE: Shared datatype-coercion machinery used by both get_allowed_values()
# and _validate_value() below, so the primary and instrument branches of
# validate_data() parse and coerce values identically instead of drifting
# apart (as the two branches previously did).
_DATATYPE_MAPPING = {
    'string': str,
    'integer': int,
    'float': float,
    'boolean': bool
}


def _resolve_datatype(col_model):
    """Look up the Python type for a column's declared JSON 'datatype'."""
    datatype = col_model.get('datatype', None)
    return _DATATYPE_MAPPING.get(datatype.lower(), str) if datatype else str


def _coerce_bool(value):
    """
    Coerce a header value to a proper bool.

    # NOTE: Python's bool(x) is a truthiness cast, not a parse: bool('F')
    # is True because a non-empty string is truthy. Parse common FITS
    # logical spellings explicitly instead. Raises ValueError if the value
    # cannot be interpreted as a boolean.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ('t', 'true', '1', 'yes'):
            return True
        if text in ('f', 'false', '0', 'no'):
            return False
    raise ValueError(f"Cannot coerce {value!r} to boolean.")


def _coerce_value(value, datatype):
    """
    Coerce ``value`` to ``datatype``, raising (ValueError, TypeError) on
    failure. Both exceptions are caught the same way by every caller.
    """
    if datatype == bool:
        return _coerce_bool(value)
    return datatype(value)


def _is_absent(value):
    """
    True when a header value (or a model's declared default) means "no
    value" rather than a genuine, coercible one: ``None``, an undefined
    FITS card, or a blank/whitespace-only string.

    # NOTE: FITS writes '' or an undefined card when a keyword could not be
    # filled in. An undefined card comes back from astropy as a
    # fits.card.Undefined instance -- str(value) on one is '', but it is
    # not a str, so it must be checked for explicitly and not left to the
    # str.strip() branch below to catch.
    """
    if value is None:
        return True
    if isinstance(value, fits.card.Undefined):
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _is_mandatory(col_model):
    """True when the column's model entry declares mandatory 'y'."""
    return str(col_model.get('mandatory') or '').strip().lower() == 'y'


def _default_for(key, col_model, logger):
    """
    Resolve a column's declared 'default_value' to its column datatype.

    Returns (True, coerced_default) when the model declares a usable,
    non-blank default, or (False, None) when there is no default, the
    declared default is itself blank (treated as "no default declared"),
    or the default itself cannot be coerced (logged once as a WARNING;
    never raises).
    """
    default_value = col_model.get('default_value', None)
    if _is_absent(default_value):
        return False, None

    datatype = _resolve_datatype(col_model)
    try:
        return True, _coerce_value(default_value, datatype)
    except (ValueError, TypeError):
        logger.warning(
            f"Key '{key}' has default value '{default_value}' which cannot "
            f"be converted to datatype '{datatype.__name__}'; treating as "
            f"absent."
        )
        return False, None


def _validate_value(key, value, model, logger):
    """
    Validate and coerce a single header value against its column model.

    `model` is either the primary or the instrument column-keyed dict, so
    this one helper backs both branches of validate_data() -- they must
    behave identically apart from which dict they write the result into.
    Column entries may be either shape (the raw JSON dict used by the
    primary model, or the normalised dict used by the instrument model);
    only .get() is used below, never indexing, so both work.

    Returns (ok, value):
      - ok is False only when the column is non-nullable and the value
        cannot be salvaged (missing, blank, uncoercible, or violating a
        constraint, with no usable default); the caller must fail the
        file in that case.
      - ok is True otherwise, and value is what the caller should store
        for that column -- the coerced value, None (nulled), or a
        coerced default.
    """
    col_model = model.get(key, {})
    is_nullable = col_model.get('nullable', True)
    default_value = col_model.get('default_value', None)
    allowed_values, datatype, minmax = DataCollector.get_allowed_values(
        model, key, logger)

    def _fallback(reason):
        """No usable value for `key`: apply the default, null it, or fail."""
        has_default, coerced_default = _default_for(key, col_model, logger)
        if has_default:
            logger.warning(
                f"Key '{key}' {reason}; substituting default value "
                f"'{default_value}'."
            )
            return True, coerced_default
        if is_nullable:
            logger.warning(f"Key '{key}' {reason}; setting value to None.")
            return True, None
        logger.critical(
            f"Key '{key}' {reason} and the column is not nullable.")
        return False, None

    # NOTE: A None value, an undefined FITS card (fits.card.Undefined), or
    # a blank/whitespace-only string all mean the instrument left this
    # keyword unfilled, and must stay absent (None, or be defaulted) rather
    # than reach datatype coercion below -- str(None) would otherwise
    # produce the string 'None', and '' coerces cleanly to '' on a string
    # column instead of being nulled. This is a normal condition, not a
    # conversion failure, so it is routed to _fallback() without an ERROR
    # logged above it (_fallback() logs its own WARNING/CRITICAL).
    if _is_absent(value):
        return _fallback("has a blank or missing value")

    try:
        coerced = _coerce_value(value, datatype)
    except (ValueError, TypeError) as e:
        # NOTE: OBSLAT/OBSLONG may be recorded as sexagesimal strings that
        # the direct numeric cast can't parse at all. Try that reading
        # before giving up, and store the parsed decimal-degree value if
        # it's within range: the column is double precision (the model's
        # datatype is float), so the original string could never be
        # inserted.
        if key in ("OBSLAT", "OBSLONG") and minmax:
            # NOTE: angle_to_degrees(), not dms_to_decimal(), so the model's
            # own allowed_values bounds decide the range (e.g. OBSLONG's
            # -180..180) instead of coords.py's declination-only +/-90
            # clamp silently nulling a valid longitude east/west of +/-90.
            angle_value = angle_to_degrees(value)
            if angle_value is not None and allowed_values[0] <= angle_value <= allowed_values[1]:
                logger.warning(
                    f"Key '{key}' has sexagesimal value '{value}' (the "
                    f"model expects decimal degrees); storing it as "
                    f"{angle_value}.")
                return True, angle_value
        logger.error(
            f"Key '{key}' has value '{value}' which cannot be converted to "
            f"the required datatype '{datatype.__name__}'. Error: {e}"
        )
        return _fallback(
            f"has value '{value}' which cannot be converted to the "
            f"required datatype '{datatype.__name__}'"
        )

    if minmax:
        in_range = isinstance(coerced, datatype) and allowed_values[0] <= coerced <= allowed_values[1]
        if not in_range and key in ("OBSLAT", "OBSLONG"):
            # NOTE: same angle_to_degrees() fallback as above, but for a
            # value that DID cast to a number, just not one in range (e.g.
            # a DDMMSS-style value with no separators).
            angle_value = angle_to_degrees(value)
            if angle_value is not None and allowed_values[0] <= angle_value <= allowed_values[1]:
                logger.warning(
                    f"Key '{key}' has sexagesimal value '{value}' (the "
                    f"model expects decimal degrees); storing it as "
                    f"{angle_value}.")
                return True, angle_value
        if not in_range:
            logger.error(
                f"Key '{key}' has value '{coerced}' which is not within "
                f"the allowed range: {allowed_values[0]} - {allowed_values[1]}."
            )
            return _fallback(
                f"has value '{coerced}' which is outside the allowed "
                f"range: {allowed_values[0]} - {allowed_values[1]}"
            )
        logger.debug(
            f"Key '{key}' has value '{coerced}' which is within the "
            f"allowed range: {allowed_values[0]} - {allowed_values[1]}."
        )
        return True, coerced

    if allowed_values and coerced not in allowed_values:
        logger.error(
            f"Key '{key}' has value '{coerced}' which is not in the "
            f"allowed values: {allowed_values}."
        )
        return _fallback(
            f"has value '{coerced}' which is not in the allowed values: "
            f"{allowed_values}"
        )

    logger.debug(
        f"Key '{key}' has value '{coerced}' which is in the allowed "
        f"values: {allowed_values}."
    )
    return True, coerced


class DataCollector:
    def __init__(self,
                 fits_files,
                 primary_model=None,
                 instrument_models_cache=None,
                 db_schema='dev',
                 nprocs=4,
                 logger=None,
                 verbose=False,
                 logfile=None,
                 config=None,
                failed_files_log=None,
                 debug=False,
                 instrument=None,
                 source=None
                 ):
        self.fits_files = fits_files
        # NOTE: the single instrument this run ingests (lower case), or None
        # to accept every instrument (no per-run restriction).
        self.instrument = instrument.lower() if instrument else None
        # NOTE: the source (key of config "sources", lower case) this run
        # ingests, or None. A run ingests either one instrument or the
        # instruments of one source: each file is routed by its INSTRUME.
        self.source = source.lower() if source else None
        if self.instrument and self.source:
            raise ValueError("instrument and source are mutually exclusive")
        self.db_schema = db_schema
        self.nprocs = nprocs
        self.debug = debug
        self.config = config or {}
        self.failed_files_log = failed_files_log or str(
            get_log_dir() / 'failed_fits.log')
        self.primary_model = primary_model
        self.instrument_models_cache = instrument_models_cache or {}
        self.logger = logger or setup_logging(
            logfile=logfile or str(get_log_dir() / 'data_collection.log'),
            verbose=verbose)
        self.error_log_file = str(get_log_dir() / 'failed_fits.log')

        # NOTE: Per-file outcome of the last collect_data() call, kept as an
        # attribute so collect_data()'s (primary_df, instrument_df) return
        # contract stays unchanged. One dict per input file:
        # {'file', 'instrument', 'valid', 'issues'}, 'issues' being the
        # WARNING/ERROR/CRITICAL messages captured while processing it.
        self.last_results = []
        # NOTE: files of the last collect_data() call that belong to another
        # instrument sharing the raw directory (see
        # resolve_shared_directory_siblings()). They are in none of
        # last_results, valid, failed or excluded.
        self.foreign_files = []

        # 1. Define where models should live relative to this script
        self.root_dir = os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))
        self.models_dir = os.path.join(self.root_dir, 'models')

        self.primary_model = primary_model

        # 3. Fallback for instrument models
        if instrument_models_cache is None:
            self.instrument_models_cache = {}
        else:
            self.instrument_models_cache = instrument_models_cache

    def __repr__(self):
        return f"DataCollector(fits_files='{self.fits_files}', db_schema='{self.db_schema}', nprocs={self.nprocs}, debug={self.debug})"

    @staticmethod
    def default_service_nprocs(fraction=0.8):
        """
        Number of worker processes to use for unattended (service) data
        collection: roughly `fraction` of the CPUs actually available to
        this process, with a floor of 1. Prefers the CPU affinity mask
        (accurate under cgroup/container CPU limits) and falls back to the
        total CPU count if that isn't available on this platform.
        """
        try:
            cpu_count = len(os.sched_getaffinity(0))
        except (AttributeError, NotImplementedError):
            cpu_count = os.cpu_count() or 1

        return max(1, int(cpu_count * fraction))

    @staticmethod
    def get_instrument_model(instrument_name, instrument_models_cache=None):
        """Retrieve instrument model from cache or fall back to loading from disk."""
        if not instrument_name:
            return {}

        # 1. Check cache first if provided
        if instrument_models_cache and instrument_name in instrument_models_cache:
            return instrument_models_cache[instrument_name]

        # 2. Disk fallback
        models_dir = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'models')
        instrument_json = os.path.join(models_dir, f"{instrument_name}.json")

        instrument_model_dict = {}
        if os.path.exists(instrument_json):
            with open(instrument_json, 'r') as f:
                instrument_model_mapping = json.load(f)
                for col in instrument_model_mapping:
                    colname = col['colname']
                    instrument_model_dict[colname] = {
                        'datatype': col.get('datatype', None),
                        'mandatory': col.get('mandatory', 'n'),
                        'nullable': col.get('nullable', True),
                        'allowed_values': col.get('allowed_values', None),
                        'default_value': col.get('default_value', None),
                        'description': col.get('description', '')
                    }

            # Update cache if available
            if instrument_models_cache is not None:
                instrument_models_cache[instrument_name] = instrument_model_dict

        return instrument_model_dict

    @staticmethod
    def get_primary_model(primary_model=None):
        """Retrieve primary table model or fall back to loading primary_table.json."""
        if primary_model:
            return primary_model

        models_dir = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'models')
        primary_json = os.path.join(models_dir, "primary_table.json")

        primary_model_dict = {}
        if os.path.exists(primary_json):
            with open(primary_json, 'r') as f:
                primary_model_mapping = json.load(f)
                for col in primary_model_mapping:
                    colname = col['colname']
                    primary_model_dict[colname] = col

        return primary_model_dict

    @staticmethod
    def process_file(
            file,
            primary_model=None,
            instrument_models_cache=None,
            logger=logging.getLogger(__name__),
            night_folder_roots=None,
            expected_instrument=None,
            legacy_instruments=None,
            ignored_keywords=None,
            exclusion_rules=None,
            shared_siblings=None,
            source_instruments=None,
            source=None
    ):
        """
        Process a single FITS file: extract header, validate, and return data.

        `night_folder_roots` ({instrument: raw root}, see
        resolve_night_folder_roots()) enables the night-folder rule for the
        instruments listed: a file under its root in a misnamed night folder
        is rejected (see check_night_folder()).

        `expected_instrument` (lower case), when set, restricts the run to
        that single instrument: a file whose INSTRUME header resolves to
        another instrument is rejected, before any other check, and the
        rejection is attributed to `expected_instrument`. A file with no
        INSTRUME is rejected as before, also attributed to
        `expected_instrument`. When None, every instrument is accepted.

        `legacy_instruments` (set of lower-case names, see
        resolve_legacy_instruments()) lists the instruments for which only
        data-model keywords are tracked: a header key outside the model is
        ignored without a WARNING, so it never reaches the issue log. For any
        other instrument it is logged as a WARNING.

        `ignored_keywords` ({instrument: set of upper-case names}, see
        resolve_ignored_keywords()) lists, per instrument, header keys that
        are left out of the check: outside the model they are ignored at
        DEBUG, whatever the instrument's legacy flag.

        `exclusion_rules` ({instrument: [rule, ...]}, see
        resolve_exclusion_rules()) lists, per instrument, the files kept out
        of the database on purpose (see exclusion_reason()). Right after the
        instrument checks, a matching file is logged at WARNING with the
        reason and returned as {'excluded': True, 'reason': ...}: no row, no
        'error' key, so it is neither a rejection nor a failure. When None,
        nothing is excluded.

        `shared_siblings` (set of lower-case names, i.e. the entry of
        `expected_instrument` in resolve_shared_directory_siblings()) lists the
        other instruments that share the raw directory with
        `expected_instrument`. A file whose INSTRUME is one of them belongs to
        another run: it is logged at DEBUG and returned as {'foreign': True,
        ...}, with no row and no 'error' key, so it is neither a rejection, an
        exclusion nor a failure and leaves no issue. Any other INSTRUME that
        differs from `expected_instrument` is rejected as before. When None,
        no instrument is a sibling.

        `source_instruments` (set of lower-case names, see
        resolve_sources()) puts the call in source mode: the raw directory is
        a source whose files may be of any of those instruments, so none is
        expected. A file whose INSTRUME is one of them is processed for that
        instrument, with ITS model, legacy flag, ignored keywords, exclusion
        rules and night-folder rule. A file with any other INSTRUME, or none, is
        rejected (ERROR, CRITICAL when absent) and attributed to no instrument
        ('instrument_name' None). `source` is the name of the source; it is
        carried in the 'source' key of the result of such a rejection (and of a
        file that cannot be opened) so that the failed file is logged to the
        failed_directory of the source (see collect_data()). Mutually exclusive
        with `expected_instrument`. When None, nothing changes.

        `instrument_models_cache` ({instrument: model}) is filled with each
        instrument model the first time it is loaded, so callers that pass
        the same dict avoid reloading it. When None, a fresh cache is used
        for this call only.

        A truncated file (shorter than its headers require, see
        fits_io.truncation()) is rejected before the file is opened and before
        any instrument check, with an ERROR, and the rejection is attributed
        to `expected_instrument`.

        Every returned dict carries 'issues': the WARNING/ERROR/CRITICAL
        messages emitted while processing this file, as {'level', 'message'}
        dicts (see _IssueRecorder).
        """

        if source_instruments is not None and expected_instrument:
            raise ValueError(
                "expected_instrument and source_instruments are mutually "
                "exclusive")
        if instrument_models_cache is None:
            instrument_models_cache = {}
        # NOTE: the key that routes a file with no instrument to the failed
        # directory of its source (source mode only; absent otherwise).
        of_source = ({'source': source}
                     if source_instruments is not None and source else {})

        recorder = _IssueRecorder(logger)
        logger = recorder

        logger.debug(f"Processing file: {file}")
        raw_full_filename = os.path.abspath(file)

        truncated = truncation(file)
        if truncated:
            actual, required = truncated
            logger.error(
                f"File '{file}' is truncated: {actual:,} of {required:,} bytes; "
                f"not ingested.")
            return {
                'error': True,
                'file': file,
                'instrument_name': expected_instrument,
                'issues': recorder.issues,
                **of_source
            }

        try:
            # NOTE: no checksum verification of a compressed file: it would
            # load every HDU and read the whole compressed data unit, while
            # only the header is used here. A .hdr's CHECKSUM/DATASUM cover
            # the source frame (adapted header + original data, not in the
            # file), so they cannot be verified here either.
            if is_header_only(file):
                with open_header_only(file) as hdul:
                    header = image_header(hdul)
            else:
                with fits.open(file,
                               checksum=not is_compressed_name(file)) as hdul:
                    header = image_header(hdul)
        except Exception as e:
            logger.error(f"Error opening file '{file}': {e}")
            return {
                'error': True,
                'file': file,
                'instrument_name': None,
                'issues': recorder.issues,
                **of_source
            }

        if not primary_model:
            # Load fallback primary model if not provided
            primary_model = DataCollector.get_primary_model()

        instrument = header.get('INSTRUME', None).lower(
        ) if header.get('INSTRUME', None) else None

        if instrument is None:
            logger.critical(
                f"File '{file}' is missing 'INSTRUME' keyword in header.")
            return {
                'error': True,
                'file': file,
                'instrument_name': expected_instrument,
                'issues': recorder.issues,
                **of_source
            }

        if (source_instruments is not None
                and instrument not in source_instruments):
            logger.error(
                f"File '{file}' has INSTRUME '{header.get('INSTRUME')}' which "
                f"is none of the instruments of its source "
                f"({sorted(source_instruments)}); not ingested.")
            return {
                'error': True,
                'file': file,
                'instrument_name': None,
                'issues': recorder.issues,
                **of_source
            }

        if expected_instrument and instrument in (shared_siblings or ()):
            # NOTE: logged on the wrapped logger, not on the recorder: a file
            # of an instrument that shares the raw directory is not an issue,
            # so it must not reach the aggregates of the issue log nor the
            # rejected files.
            recorder._logger.debug(
                f"File '{file}' has INSTRUME '{header.get('INSTRUME')}', "
                f"which shares this raw directory with "
                f"'{expected_instrument}'; skipped.", stacklevel=2)
            return {
                'foreign': True,
                'file': file,
                'instrument_name': instrument,
                'issues': recorder.issues
            }

        if expected_instrument and instrument != expected_instrument:
            logger.error(
                f"File '{file}' has INSTRUME '{header.get('INSTRUME')}' but "
                f"this run ingests only '{expected_instrument}'; not "
                f"ingested.")
            return {
                'error': True,
                'file': file,
                'instrument_name': expected_instrument,
                'issues': recorder.issues
            }

        reason = exclusion_reason(header, instrument, exclusion_rules)
        if reason:
            # NOTE: logged on the wrapped logger, not on the recorder: an
            # excluded file is not an issue, so it must not reach the
            # aggregates of the issue log nor the rejected files.
            recorder._logger.warning(
                f"File '{file}' excluded from ingestion: {reason}",
                stacklevel=2)
            return {
                'excluded': True,
                'file': file,
                'instrument_name': instrument,
                'reason': reason,
                'issues': recorder.issues
            }

        night_roots = (night_folder_roots or {}).get(instrument)
        if isinstance(night_roots, (str, os.PathLike)):
            night_roots = [night_roots]
        # NOTE: an instrument with several raw roots: the file is under at
        # most one of them, and check_night_folder() passes a file that is not
        # under the root it is given.
        for night_root in night_roots or ():
            ok, reason = check_night_folder(
                file, night_root, header.get('DATE-OBS'),
                datetime.date.today())
            if not ok:
                folder = _locate_night_folder(file, night_root)[0]
                logger.critical(
                    f"File '{file}' is in a misnamed night folder "
                    f"'{folder}' ({reason}); not ingested.")
                return {
                    'error': True,
                    'file': file,
                    'instrument_name': instrument,
                    'issues': recorder.issues
                }

        if instrument not in instrument_models_cache:
            # Try to load the instrument model if it's not already cached
            instrument_model = DataCollector.get_instrument_model(
                instrument_name=instrument)
            if instrument_model:
                instrument_models_cache[instrument] = instrument_model
            else:
                logger.critical(
                    f"File '{file}' has unknown instrument '{instrument}' in header.")
                return {
                    'error': True,
                    'file': file,
                    'instrument_name': instrument,
                    'issues': recorder.issues
                }
        else:
            instrument_model = instrument_models_cache.get(instrument, None)

        is_valid, primary_data, instrument_data = DataCollector.validate_data(
            header, primary_model, instrument_model, logger,
            track_unknown_keys=instrument not in (legacy_instruments or ()),
            ignored_keys=(ignored_keywords or {}).get(instrument, ()))

        # NOTE: Add out-of-model raw_path to the primary data. This needs to
        # happen here to garantee that the path is associated with the correct file
        primary_data['raw_path'] = raw_full_filename

        # NOTE: Derive numeric decimal-degree coordinates from the raw
        # RA/DEC header strings for indexed positional queries. Read from
        # header (not primary_data) so they're populated even if validation
        # dropped RA/DEC, and assign both keys unconditionally (including
        # None) so every record in the batch carries the same columns.
        ra_raw = header.get('RA')
        dec_raw = header.get('DEC')
        primary_data['ra_deg'] = ra_to_degrees(ra_raw)
        primary_data['dec_deg'] = dec_to_degrees(dec_raw)
        if ra_raw not in (None, '') and primary_data['ra_deg'] is None:
            logger.warning(
                f"File '{file}' has RA '{ra_raw}' which could not be "
                f"converted to decimal degrees.")
        if dec_raw not in (None, '') and primary_data['dec_deg'] is None:
            logger.warning(
                f"File '{file}' has DEC '{dec_raw}' which could not be "
                f"converted to decimal degrees.")

        if is_valid:
            logger.debug(f"File '{file}' passed validation successfully.")
            return {
                'primary': primary_data,
                'instrument': instrument_data,
                'instrument_name': instrument,
                'file': file,
                'issues': recorder.issues
            }
        else:  # NOTE:
            logger.error(
                f"File '{file}' failed validation and will be skipped.")
            return {
                'error': True,
                'file': file,
                'instrument_name': instrument if 'instrument' in locals() else None,
                'issues': recorder.issues
            }

    def collect_data(self):
        """Collect and validate FITS header data for database insertion."""
        new_fits_files = self.fits_files
        self.last_results = []
        self.foreign_files = []
        if not new_fits_files:
            return pd.DataFrame(), pd.DataFrame()  # Return empty DataFrames if no new files

        source_instruments = None
        if self.source:
            source_instruments = set(
                resolve_sources(self.config).get(self.source, {})
                .get('instruments', ()))

        worker = partial(self.process_file,
                         primary_model=self.primary_model,
                         instrument_models_cache=self.instrument_models_cache,
                         logger=self.logger,
                         night_folder_roots=resolve_night_folder_roots(self.config),
                         expected_instrument=self.instrument,
                         legacy_instruments=resolve_legacy_instruments(
                             self.config),
                         ignored_keywords=resolve_ignored_keywords(
                             self.config),
                         exclusion_rules=resolve_exclusion_rules(self.config),
                         shared_siblings=resolve_shared_directory_siblings(
                             self.config).get(self.instrument),
                         source_instruments=source_instruments,
                         source=self.source)

        if self.debug or len(new_fits_files) < self.nprocs or self.nprocs <= 1:
            self.logger.warning(
                "Debug mode enabled or not enough files for parallel processing. Processing sequentially.")
            data = [worker(file) for file in new_fits_files]
        else:
            self.logger.info(f"Processing {len(new_fits_files)} files using {
                             self.nprocs} parallel processes.")
            try:
                with ProcessPoolExecutor(max_workers=self.nprocs) as executor:
                    data = list(executor.map(worker, new_fits_files))
            except Exception as e:
                self.logger.warning(
                    f"Parallel processing with {self.nprocs} processes failed "
                    f"({e}). Falling back to single-file (sequential) processing."
                )
                data = [worker(file) for file in new_fits_files]

        # NOTE: a file of another instrument that shares this raw directory
        # (see process_file(shared_siblings)) is in none of the buckets below,
        # nor in last_results: it never reaches the issue log, the failed-files
        # log or the aggregates.
        self.foreign_files = [d['file'] for d in data
                              if d and d.get('foreign')]
        data = [d for d in data if not (d and d.get('foreign'))]
        if self.foreign_files:
            self.logger.info(
                f"{len(self.foreign_files)} file(s) belong to another "
                "instrument sharing this raw directory; skipped.")

        self.last_results = [
            {
                'file': d['file'],
                'instrument': d.get('instrument_name'),
                'valid': not d.get('error') and not d.get('excluded'),
                'excluded': bool(d.get('excluded')),
                'reason': d.get('reason', ''),
                'issues': d.get('issues', []),
            }
            for d in data if d
        ]

        # NOTE: Save the filenames that failed validation for later review.
        # Excluded files (see exclusion_reason()) are neither valid nor failed.
        valid_data = [d for d in data
                      if d and not d.get('error') and not d.get('excluded')]
        failed_data = [d for d in data if d and d.get('error')]
        excluded_data = [d for d in data if d and d.get('excluded')]
        self.logger.info(f"Successfully processed {len(valid_data)} files.")
        if excluded_data:
            self.logger.info(
                f"Excluded {len(excluded_data)} file(s) from ingestion by "
                "the exclusion rules of the configuration (not failures).")

        failed_dirs = {}
        if self.config:
            data_root = self.config.get("data_root", "")
            instruments = self.config.get("instruments", {})

            for name, inst_data in instruments.items():
                failed_dir = os.path.expandvars(
                    inst_data.get("failed_directory", ""))
                if failed_dir:
                    full_path = os.path.join(data_root, failed_dir)
                    failed_dirs[name.lower()] = full_path

            # NOTE: a source may name a catch-all failed_directory, for the
            # files of its root that belong to no instrument (no usable
            # INSTRUME). It never shadows an instrument of the same name.
            for name, source_data in resolve_sources(self.config).items():
                if source_data['failed_directory']:
                    failed_dirs.setdefault(name, os.path.join(
                        data_root, source_data['failed_directory']))

        # Categorize errors by instrument: the instrument of the file, which
        # is not the instrument of the run (a failing Cam1 frame of the ZE060
        # root goes to the failed_directory of Cam1). A file with no
        # instrument goes to its source, in source mode, else to 'unknown'.
        failed_by_instrument = {}
        for item in failed_data:
            inst = (item.get('instrument_name') or item.get('source')
                    or 'unknown')
            failed_by_instrument.setdefault(inst, []).append(item['file'])

        # Save in the correct directory
        for inst, files in failed_by_instrument.items():
            failed_dir = failed_dirs.get(inst)
            if not failed_dir:
                if self.config:
                    failed_dir = os.path.join(self.config.get(
                        "data_root", ""), "unknown/failed")
                else:
                    failed_dir = str(get_log_dir() / "unknown_failed")

            try:
                os.makedirs(failed_dir, exist_ok=True)
                log_path = os.path.join(failed_dir, "failed_fits.log")

                with open(log_path, "a") as f:
                    for file in files:
                        f.write(f"{datetime.datetime.now()} - {file}\n")
                self.logger.info(f"Saved failed files log to: {log_path}")
            except OSError as e:
                # The configured failed-files directory couldn't be created
                # or written to (e.g. an unresolved/invalid env var, or a
                # permissions issue on the mount). Don't reject the
                # ingestion over a logging problem: fall back to a
                # temporary local log inside this project's tmp/ directory.
                fallback_dir = os.path.join(self.root_dir, "tmp")
                fallback_log_path = os.path.join(
                    fallback_dir, f"failed_fits_{inst}.log")

                self.logger.warning(
                    f"Could not write failed files log to '{failed_dir}' "
                    f"({e}). Creating a temporary local log instead at: "
                    f"{fallback_log_path}"
                )

                os.makedirs(fallback_dir, exist_ok=True)
                with open(fallback_log_path, "a") as f:
                    for file in files:
                        f.write(f"{datetime.datetime.now()} - {file}\n")

        # Transform the list of dictionaries into two pandas DataFrames
        if not valid_data:
            return pd.DataFrame(), pd.DataFrame()

        primary_df = pd.DataFrame([d['primary'] for d in valid_data])
        instrument_df = pd.DataFrame([d['instrument'] for d in valid_data])

        return primary_df, instrument_df

    def outcome_counts(self):
        """
        {'valid', 'rejected', 'excluded'}: how many files of the last
        collect_data() call fall in each category (see last_results).
        """
        results = self.last_results
        excluded = sum(1 for r in results if r.get('excluded'))
        valid = sum(1 for r in results if r['valid'])
        return {'valid': valid, 'excluded': excluded,
                'rejected': len(results) - valid - excluded}

    @staticmethod
    def dms_to_decimal(dms_str):
        """Convert DMS (Degrees, Minutes, Seconds) string to decimal degrees."""
        # NOTE: Thin delegate over lnapgdb.coords.dec_to_degrees, which fixes
        # the sign bug this used to have (the leading '-' only applied to the
        # degrees field, so '-22:32:04' became -21.466 instead of -22.534)
        # and never raises.
        return dec_to_degrees(dms_str)

    @staticmethod
    def validate_data(
            header_data,
            primary_model,
            instrument_model,
            logger=logging.getLogger(__name__),
            track_unknown_keys=True,
            ignored_keys=()
    ):
        """
        Validate header data against primary and instrument models.

        A column whose model entry has mandatory 'y' must have its card in
        the header (a blank value counts as present and then follows the
        blank/null/default policy). A missing one is logged at CRITICAL and
        fails the file, whatever its nullable or default_value.

        A header key defined in neither model is ignored; it is logged at
        WARNING, or at DEBUG when `track_unknown_keys` is False (legacy
        instruments) or when its upper-cased name is in `ignored_keys`
        (keywords deliberately left out of the check).
        """
        primary_data = {}
        instrument_data = {}

        present = set(header_data.keys())
        missing_mandatory = [
            (key, 'primary') for key, col_model in primary_model.items()
            if _is_mandatory(col_model) and key not in present
        ] + [
            (key, 'instrument') for key, col_model in instrument_model.items()
            if _is_mandatory(col_model) and key not in present
        ]
        for key, model_name in missing_mandatory:
            logger.critical(
                f"Key '{key}' is mandatory in the {model_name} model but is "
                f"missing from the header.")
        if missing_mandatory:
            return False, primary_data, instrument_data

        for key, value in header_data.items():
            if key in primary_model:
                ok, result = _validate_value(key, value, primary_model, logger)
                if not ok:
                    return False, primary_data, instrument_data
                primary_data[key] = result

            elif key in instrument_model:
                ok, result = _validate_value(
                    key, value, instrument_model, logger)
                if not ok:
                    return False, primary_data, instrument_data
                instrument_data[key] = result
            else:
                message = (
                    f"Key '{key}' is not defined in either the primary model or "
                    f"the instrument model and will be ignored."
                )
                if track_unknown_keys and key.upper() not in ignored_keys:
                    logger.warning(message)
                else:
                    logger.debug(message)

        # NOTE: Apply model-declared defaults for columns that never showed
        # up in the header at all (as opposed to showing up with a value
        # that got nulled -- that case is already handled above, inside
        # _validate_value). This runs before the required-columns check
        # below, so a non-nullable column satisfied by its default isn't
        # reported as missing.
        for key, col_model in primary_model.items():
            if key not in primary_data:
                has_default, coerced_default = _default_for(
                    key, col_model, logger)
                if has_default:
                    logger.warning(
                        f"Key '{key}' is missing from the header data; "
                        f"substituting default value "
                        f"'{col_model.get('default_value')}'."
                    )
                    primary_data[key] = coerced_default

        for key, col_model in instrument_model.items():
            if key not in instrument_data:
                has_default, coerced_default = _default_for(
                    key, col_model, logger)
                if has_default:
                    logger.warning(
                        f"Key '{key}' is missing from the header data; "
                        f"substituting default value "
                        f"'{col_model.get('default_value')}'."
                    )
                    instrument_data[key] = coerced_default

        # NOTE: Loop through the primary model and instrument model to check if
        # there are any required keys that are missing in the header data
        for key, value in primary_model.items():
            if not value.get('nullable', True) and key not in primary_data:
                logger.critical(
                    f"Key '{key}' is required in the primary model but is missing in the header data.")
                return False, primary_data, instrument_data

        for key, value in instrument_model.items():
            if not value.get('nullable', True) and key not in instrument_data:
                logger.critical(f"Key '{
                                key}' is required in the instrument model but is missing in the header data.")
                return False, primary_data, instrument_data

        logger.info("Header data validation successful.")
        return True, primary_data, instrument_data

    @staticmethod
    def get_allowed_values(data_model, key, logger=logger):
        """
        Resolve a column's allowed-values constraint into a uniform shape.

        Returns (allowed_values, datatype, minmax):
          - minmax=True: allowed_values is a (min, max) tuple, both coerced
            to `datatype` ('inf'/'-inf' become float infinities).
          - minmax=False: allowed_values is either None (unconstrained) or
            a list of enumerated values coerced to `datatype`; elements
            that fail to coerce are dropped (logged as a WARNING) rather
            than raising.

        `data_model` may be either the raw per-column JSON dict (primary
        model) or the normalised instrument-model dict; only .get() is
        used, so both work.

        `logger` defaults to this module's own logger so the two-positional
        call form (as used before this parameter existed) keeps working;
        pass the caller's logger so these WARNINGs land in the same sink as
        the rest of a file's validation diagnostics.
        """
        col_model = data_model.get(key, {})
        datatype = _resolve_datatype(col_model)

        # NOTE: A boolean column's allowed set is always {True, False}.
        # The JSON encodes this redundantly as the string 'true,false';
        # ignore it rather than intersecting with it.
        if datatype == bool:
            return [True, False], datatype, False

        allowed_values = col_model.get('allowed_values', None)
        if allowed_values is None:
            return None, datatype, False

        # NOTE: case-insensitive *prefix* test, not the previous substring
        # test, so an enumerated value that happens to contain the letters
        # "range" isn't misparsed as a bound.
        if allowed_values.strip().lower().startswith('range:'):
            bound_str = allowed_values.split(':', 1)[1]
            parts = [p.strip() for p in bound_str.split(',')]
            if len(parts) != 2:
                logger.warning(
                    f"Key '{key}' has a malformed range specification "
                    f"'{allowed_values}'; treating as unconstrained."
                )
                return None, datatype, False

            min_val, max_val = parts
            # NOTE: A malformed bound (a model-file typo, e.g. a
            # non-numeric or fractional value on an integer column) must
            # degrade the same way the len(parts) != 2 case above does,
            # not raise out of a ProcessPoolExecutor worker.
            try:
                min_val = float('-inf') if 'inf' in min_val.lower(
                ) else _coerce_value(min_val, datatype)
                max_val = float('inf') if 'inf' in max_val.lower(
                ) else _coerce_value(max_val, datatype)
            except (ValueError, TypeError):
                logger.warning(
                    f"Key '{key}' has a range specification "
                    f"'{allowed_values}' whose bounds cannot be converted "
                    f"to datatype '{datatype.__name__}'; treating as "
                    f"unconstrained."
                )
                return None, datatype, False

            return (min_val, max_val), datatype, True

        # NOTE: Enumerated allowed_values were previously compared as raw
        # strings against an already-coerced value (e.g. '1' vs int 1),
        # which rejected every legal value for non-string columns. Coerce
        # each element (after stripping whitespace) to the column's
        # datatype instead; an element that won't coerce is dropped with a
        # WARNING rather than raising.
        raw_items = [item.strip() for item in allowed_values.split(',')]
        coerced_items = []
        for item in raw_items:
            try:
                coerced_items.append(_coerce_value(item, datatype))
            except (ValueError, TypeError):
                logger.warning(
                    f"Key '{key}' has an enumerated allowed value '{item}' "
                    f"which cannot be converted to datatype "
                    f"'{datatype.__name__}' and will be dropped."
                )

        allowed_values = coerced_items if coerced_items else None
        return allowed_values, datatype, False


def main():
    ensure_not_root()

    args = parse_args()

    # Collect files properly handling shell expansion and glob lists
    raw_files = []
    for pattern in args.fits_files:
        raw_files.extend(glob.glob(pattern))

    fits_files = raw_files[:10] if args.debug else raw_files

    collector = DataCollector(
        fits_files=fits_files,
        db_schema=args.db_schema,
        nprocs=args.nprocs,
        verbose=args.verbose,
        logfile=args.logfile,
        debug=args.debug
    )

    # Correctly unpack the two DataFrames returned by collect_data
    primary_df, instrument_df = collector.collect_data()


if __name__ == "__main__":
    main()

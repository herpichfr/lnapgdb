#!/usr/bin/env python3
"""
Loader of the processed data that robo43 delivers
(docs/DESIGN-processed-loader.md).

It creates the tables and the processed_pinned view, once per schema, in a
schema whose primary_table exists:

    python -m lnapgdb.load_processed --create-tables -s dev

loads a manifest, or every manifest of a night directory that is not loaded
yet, one transaction per manifest:

    python -m lnapgdb.load_processed <manifest.json | night dir>

says what that load would do, without writing anything:

    python -m lnapgdb.load_processed --dry-run <manifest.json | night dir>

links again the rows without a raw frame, and shows what was loaded:

    python -m lnapgdb.load_processed --resolve -s dev
    python -m lnapgdb.load_processed --status [-s dev] [YYYYMMDD]

and does that for every night directory under "processed": {"output_roots":
[...]} of the config file, to catch the loads that failed or were missed (the
daily timer):

    python -m lnapgdb.load_processed --sweep

The sweep skips the nights without a manifest.json and the roots that do not
answer, goes on after a night that fails, resolves the whole schema, checks up
to 50 suspect raw frames, removes the spool directories that killed loaders
left in TMPDIR and warns when the disk of the sources has less than 20 % free.
deploy/bin/load-processed runs the loader in a systemd unit of its own; it is
what robo43 calls.

The raw frames marked suspect in raw_problem are read in full, to say whether
they are corrupted, also with:

    python -m lnapgdb.load_processed --check-raw [-s dev] [--limit N]

A manifest named manifest.json stands for its night: the unloaded
manifests/*.json are loaded first. Masters, frames, catalogues and their
sources, polarimetry sequences and their rows, raw_problem and the
reprocessing requests are written. A load closes the pending requests whose
file it delivers, verified; --check-raw cancels those whose raw frame is
corrupted or gone, and reopens them when the frame is cleared.

--check-raw reads each file in a process of its own (raw_check.py), one at a
time, and never writes to a raw file.

Every row names the code behind it in processed_pipeline (contract section
8a), and a frame row keeps the two PNG stamps of its product (section 1.1). A
bad stamp is only reported.

A release is a named set of products. It is made from the current products,
their catalogues and the current polarimetry sequences that a selection
matches, and can be added to until it is frozen:

    python -m lnapgdb.load_processed --release dr1 -s dev \\
        --select night=20260101-20260131 instrument=SPLUSINST [--dry-run]
    python -m lnapgdb.load_processed --freeze dr1 -s dev [--dry-run] \\
        [--allow-unlinked]
    python -m lnapgdb.load_processed --drop-release dr1 -s dev
    python -m lnapgdb.load_processed --releases [-s dev]

--freeze checks every file of the members against its sha256, that the
catalogues have all their sources and that the frames are linked to their raw
frames (--allow-unlinked accepts those that are not), then marks the rows
frozen and creates the views release_<name>_frames, _sources and, with
polarimetry, _sequences. A frozen release never changes and cannot be dropped.
The rows of any release, frozen or not, keep their sources and polarimetry
rows when a newer version supersedes them.

Sources go into monthly partitions of processed_source, made when needed in
the tablespace "processed": {"source_tablespace": ...} of the config file
(pg_default when there is none). Each catalogue is read once and its sources
wait in a CSV file under TMPDIR for their COPY. A load refuses to start when
that directory is on the filesystem of / or in memory (tmpfs).

A load checks the manifest and the files it names, then maps each frame to its
raw row and writes. The schema is the manifest's source_schema; -s is needed
only when that is null. It must be listed in "processed": {"schemas": [...]} of
the config file (only dev when there is no such entry). --allow-test accepts,
in dev only, a manifest that is not a frozen delivery.

Exit status: 0 done, already loaded, nothing to do, or loadable (bad entries
are listed, they do not reject a manifest), 1 manifest rejected (structural
fault), 2 usage or database error, or a release that cannot be frozen.
"""

import io
import os
import re
import sys
import json
import math
import time
import uuid
import shutil
import signal
import hashlib
import argparse
import tempfile
import threading
import contextlib
import subprocess
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import psycopg2
from astropy.io import fits
from sqlalchemy import (
    and_, bindparam, case, func, inspect, null, or_, select, text, update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.types import (
    REAL, BigInteger, Boolean, DateTime, Float, Integer, SmallInteger, String,
)

try:
    from .catalog_reader import CSV_COLUMNS, CatalogError, read_catalog
    from .log_utils import ensure_not_root
    from .fits_io import is_header_only
    from .not_archived import (make_engine, night_date, _mount_points,
                               _mount_root)
    from .pol_reader import COPY_COLUMNS, POL_TABLES, read_pol
    from .processed_model import (PINNED_VIEW, RELEASE_VIEWS, build_processed,
                                  pinned_view_sql, release_view_name,
                                  release_view_sql)
    from .stamps import forbidden, raw_roots, reachable, under
except ImportError:
    # Allow running this file directly without the package having been
    # installed, by putting the repo root on sys.path and importing lnapgdb
    # as a regular top-level package instead.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from lnapgdb.catalog_reader import (CSV_COLUMNS, CatalogError,
                                        read_catalog)
    from lnapgdb.log_utils import ensure_not_root
    from lnapgdb.fits_io import is_header_only
    from lnapgdb.not_archived import (make_engine, night_date, _mount_points,
                                      _mount_root)
    from lnapgdb.pol_reader import COPY_COLUMNS, POL_TABLES, read_pol
    from lnapgdb.processed_model import (PINNED_VIEW, RELEASE_VIEWS,
                                         build_processed, pinned_view_sql,
                                         release_view_name, release_view_sql)
    from lnapgdb.stamps import forbidden, raw_roots, reachable, under

REPO_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_SCHEMAS = ('dev',)
# Where the source partitions go when the config names no tablespace.
DEFAULT_TABLESPACE = 'pg_default'
# Filesystems that hold their files in memory: no place for the spool.
RAM_FILESYSTEMS = ('tmpfs', 'ramfs')

# NOTE: the web roles; nothing processed is exposed yet (design section 8).
NO_ACCESS_ROLES = ('wuilna_ro', 'wuilna_sql')

MANIFEST_SCHEMA = 'robo43-manifest/1'
MANIFEST_NAME = 'manifest.json'
MANIFEST_ARCHIVE = 'manifests'
SUPERSEDED_DIR = 'superseded'
# NOTE: the only schema where --allow-test accepts an unfrozen manifest.
TEST_SCHEMA = 'dev'

# FAILFLAG bits of an unreadable raw file (contract section 3).
RAW_UNREADABLE = {1: 'HEADER_UNREADABLE', 2: 'PIXELS_UNREADABLE'}
RAW_PROBLEM_BAD = ('suspect', 'corrupted')
FRAME_STATUSES = ('ok', 'degraded', 'failed')
CAL_TYPES = ('bias', 'dark', 'flat', 'mask', 'dark_current')
# NOTE: the contract says more states may come: others are kept and reported.
FILE_STATES = ('present', 'deleted', 'kept', 'superseded')
# The header card that holds the uuid of each kind of file.
UUID_CARDS = {'product': 'PRODUUID', 'catalog': 'CATUUID',
              'master': 'PRODUUID', 'sequence': 'PRODUUID'}
# Where a uuid of each kind is looked up: table, key column, columns read.
KIND_TABLES = {
    'product': ('processed_table', 'produuid',
                'produuid is_current frozen rawpath raw_id instrume'),
    'catalog': ('processed_catalog', 'cat_uuid',
                'cat_uuid frame_id is_current frozen sources_loaded'),
    'master': ('processed_master', 'uuid', 'uuid is_current'),
    'sequence': ('processed_polseq', 'uuid', 'uuid is_current'),
    # NOTE: a stamp is listed with its product's uuid (contract section 2).
    'stamp': ('processed_table', 'produuid',
              'produuid is_current frozen thumb_path preview_path'),
}
# The PNG stamps of a product (contract section 1.1).
STAMPS = ('thumb', 'preview')
# processed_pipeline column: its card. Together they identify a row (contract
# section 8a).
PIPELINE_CARDS = {
    name: name.upper() for name in (
        'pipename pipemode pipever pipegit pipetag pipecfg polcfg '
        'instpsha').split()}
# processed_pipeline column: the key of the entry (of its product for a frame).
PIPELINE_SNAPSHOTS = {'config_snapshot': 'config',
                      'polarimetry_config_snapshot': 'polarimetry_config',
                      'profile_snapshot': 'profile'}
# Without any of these the code is unknown and there is no row.
PIPELINE_CODE = ('PIPENAME', 'PIPEVER', 'PIPEGIT')
HASH_BLOCK = 1 << 20

PROC_STATUS = {'ok': 'reduced', 'degraded': 'reduced_degraded',
               'failed': 'failed'}
# processed_table column: the card of the frame's metrics (design section 4).
FRAME_CARDS = {
    'pipeline_version': 'PIPEVER', 'git_sha': 'PIPEGIT',
    'instprof': 'INSTPROF', 'instpver': 'INSTPVER', 'instpsha': 'INSTPSHA',
    'date_proc': 'PIPEDATE', 'nbadcol': 'NBADCOL', 'bunit': 'BUNIT',
    'gain_e_adu': 'GAINVAL', 'read_noise_e': 'GAINRN',
    'oscan_level': 'OSCANLVL', 'med_raw': 'MEDRAW', 'med_bias': 'MEDBIAS',
    'med_dark': 'MEDDARK', 'med_flat': 'MEDFLAT', 'cr_npix': 'CRNPIX',
    'cr_frac': 'CRFRAC', 'calib_fallback': 'CALFBACK', 'astrsolv': 'ASTRSOLV',
    'astrrms': 'ASTRRMS', 'astrnmat': 'ASTRNMAT', 'astrscl': 'ASTRSCL',
    'airmass': 'AIRMASS', 'fwhm_arcsec': 'FWHMARC', 'sky_level': 'SKYLEV',
    'sky_rms': 'SKYRMS', 'nsources': 'NSOURCES', 'nsatur': 'NSATUR',
}
# The cards read from a product itself: fallbacks of the manifest. robo43 does
# not copy NBADCOL into the metrics.
HEADER_CARDS = ('PIPECFG', 'INSTRUME', 'NBADCOL')
MASTER_KINDS = ('bias', 'dark', 'flat', 'mask')
# processed_catalog column: the card of the catalogue's primary header
# (design section 4).
CATALOG_CARDS = {
    **{name: name.upper() for name in (
        'fluxunit exptime imnaxis1 imnaxis2 zpmeth magsys photomet zpinst zp '
        'zperr zprms zpnstar zpnxp zpband zpaper zpcolnm zpcolb zpcolc0 '
        'zpsurfo zppsf zppsferr zppsfn zppcolb zppcolc0 apcorn apcormt '
        'limmag5 psfnstar psffwhm psfchi2 psfhs').split()},
}
# processed_catalog array column: its cards, in order.
CATALOG_SERIES = {
    'zpsf': [f'ZPSF{i:02d}' for i in range(5)],
    'zpps': [f'ZPPS{i:02d}' for i in range(5)],
    **{name: [f'{name.upper()}{i}' for i in range(1, 6)]
       for name in ('aperd', 'aperr', 'apcor', 'apcore')},
}
# The catalogue actions that write a processed_catalog row.
CATALOG_WRITES = ('load', 'no sources (older manifest)',
                  'no sources (superseded later)')
# processed_master columns taken from the master entry under the same name.
MASTER_COLUMNS = (
    'instrume filter flat_kind exptime ccd_temp readout config_key reused '
    'n_combine n_rejected comb_method gain_e_adu read_noise_e oscan_level '
    'n_cold frac_cold').split()
UNMAPPED_REQUEST = ('reprocessing not requested: raw frame not in the '
                    'database')
NO_UUID_REQUEST = 'reprocessing not requested: the entry has no uuid'
# processed_polseq columns taken from the sequence entry under the same name.
SEQUENCE_COLUMNS = (
    'retarder n_frames n_pairs beam_dx beam_dy beam_scatter theta0_deg '
    'status failflag').split()
# processed_polseq column: the card, in the entry's metrics else the header.
SEQUENCE_METRICS = {'config_hash': 'PIPECFG', 'polcfg': 'POLCFG',
                    'git_sha': 'PIPEGIT', 'instpsha': 'INSTPSHA'}
# processed_polseq column: the card of the product's primary header.
SEQUENCE_CARDS = {
    name: name.upper() for name in (
        'fluxunit ebeam qinst uinst qinsterr uinsterr th0err polsign quref '
        'th0ref').split()}
# processed_polseq column: the key of the sequence entry.
SEQUENCE_SNAPSHOTS = {'config_snapshot': 'config',
                      'polcfg_snapshot': 'polarimetry_config',
                      'profile_snapshot': 'profile'}
# What relates an attempt without a name (manifests before 1.9.1) to other rows
# of its night. It does not tell repeats of a sequence apart: they are
# numbered, in attempt_no.
SEQUENCE_IDENTITY = ('object', 'filter', 'channel', 'positions')
# The tables of the polarimetry rows of a sequence: {in the file: in the DB}.
CHILD_TABLES = {'POLFRAME': 'processed_polframe',
                **{name: table for name, (table, _) in POL_TABLES.items()}}
# The sequence actions that write a processed_polseq row.
SEQUENCE_WRITES = ('insert', 'update', 'insert attempt')
# How many loads --status shows without a night.
STATUS_LIMIT = 20
# The pid in the name of a spool directory (see spool_prefix).
SPOOL_NAME = re.compile(r'load_processed_(\d+)_')
# NOTE: a spool younger than this (seconds) is left, whoever made it.
STALE_SPOOL_AGE = 3600
# The share of the disk of the sources under which the sweep warns.
MINIMUM_FREE = 0.20

# The script that reads one raw file (--check-raw), and the seconds it has.
RAW_CHECK_SCRIPT = Path(__file__).resolve().with_name('raw_check.py')
RAW_CHECK_TIMEOUT = 600.0
# The raw frames a sweep checks at most.
SWEEP_RAW_LIMIT = 50
# The pending requests --status lists.
STATUS_REQUESTS = 10
# Why a request is cancelled, appended to its reason. Those of the raw frame
# tell that the request may be reopened (see settle_requests).
CANCEL_CORRUPTED = 'cancelled: raw frame corrupted'
CANCEL_UNREADABLE = 'cancelled: raw frame unreadable'
CANCEL_GONE = 'cancelled: raw frame not in the database'
REOPENED = 'reopened: raw frame usable again'

# NOTE: part of the view names; 40 keeps the longest one under the 63
# characters of PostgreSQL.
RELEASE_NAME = re.compile(r'[a-z][a-z0-9_]{0,39}')
# The keys of --select.
SELECTORS = ('night', 'instrument', 'programme', 'telescope')
# Those answered by the raw row: key, primary_table column.
RAW_SELECTORS = {'programme': 'PROPID', 'telescope': 'TELESCOP'}


def positive(value):
    """argparse type: a whole number of at least 1."""
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError('must be at least 1')
    return number


def build_parser():
    parser = argparse.ArgumentParser(
        description='Load the processed data delivered by robo43.')
    parser.add_argument('manifest', nargs='?',
                        help='manifest.json or night directory to load '
                             '(with --status: a night, YYYYMMDD)')
    parser.add_argument('--schema', '-s',
                        help='Database schema (no default)')
    parser.add_argument('--config', default='config.json',
                        help='Configuration file in config/')
    parser.add_argument('--create-tables', action='store_true',
                        help='Create the missing tables and the '
                             f'{PINNED_VIEW} view')
    parser.add_argument('--sweep', action='store_true',
                        help='Load every unloaded night of the output roots')
    parser.add_argument('--resolve', action='store_true',
                        help='Link again the rows without a raw frame')
    parser.add_argument('--status', action='store_true',
                        help='Show what was loaded')
    parser.add_argument('--dry-run', action='store_true',
                        help='Verify and map only; write nothing')
    parser.add_argument('--allow-test', action='store_true',
                        help='Accept a manifest that is not a frozen delivery '
                             f'({TEST_SCHEMA} only)')
    parser.add_argument('--check-raw', action='store_true',
                        help='Verify the raw frames marked suspect')
    parser.add_argument('--recheck-corrupted', action='store_true',
                        help='With --check-raw: the corrupted ones too')
    parser.add_argument('--limit', type=positive, metavar='N',
                        help='With --check-raw or --sweep: the raw files to '
                             f'read at most (sweep: {SWEEP_RAW_LIMIT})')
    parser.add_argument('--release', metavar='NAME',
                        help='Make a release, or add to an unfrozen one')
    parser.add_argument('--select', nargs='+', action='extend',
                        metavar='KEY=VALUES',
                        help='With --release: the members ('
                             + ', '.join(f'{key}=' for key in SELECTORS)
                             + '; a night may be a range YYYYMMDD-YYYYMMDD)')
    parser.add_argument('--description', metavar='TEXT',
                        help='With --release: what the release is')
    parser.add_argument('--freeze', metavar='NAME', help='Freeze a release')
    parser.add_argument('--allow-unlinked', action='store_true',
                        help='With --freeze: accept members without a raw '
                             'frame (raw_id NULL)')
    parser.add_argument('--drop-release', metavar='NAME',
                        help='Remove a release that is not frozen')
    parser.add_argument('--releases', action='store_true',
                        help='List the releases')
    return parser


def allowed_schemas(config):
    """The schemas the loader may write to."""
    schemas = (config.get('processed') or {}).get('schemas')
    return list(DEFAULT_SCHEMAS) if schemas is None else list(schemas)


def schema_allowed(schema, config):
    """True when `schema` is a plain identifier that the config allows."""
    return (bool(re.fullmatch(r'[A-Za-z_]\w*', schema))
            and schema in allowed_schemas(config))


def missing_columns(tables, existing):
    """
    {table: [columns]} of the columns of `tables` ({name: Table}) that the
    database lacks. `existing` is {table: set of column names} of the tables
    that are there; an absent table lacks nothing, it is simply created.
    """
    missing = {}
    for name, columns in existing.items():
        lacking = [column.name for column in tables[name].columns
                   if column.name not in columns]
        if lacking:
            missing[name] = lacking
    return missing


def revoke_objects(conn, names):
    """Take every privilege on `names` from the web roles that exist."""
    roles = sorted(conn.execute(
        text('SELECT rolname FROM pg_roles WHERE rolname = ANY(:roles)'),
        {'roles': list(NO_ACCESS_ROLES)}).scalars().all())
    objects = ', '.join(names)
    for role in roles:
        conn.execute(text(f'REVOKE ALL ON TABLE {objects} FROM {role}'))
    return roles


def revoke_access(conn, processed):
    """revoke_objects on every new table and the view."""
    return revoke_objects(conn, [f'{processed.schema}.{name}' for name
                                 in [*processed.tables, PINNED_VIEW]])


def create_tables(engine, schema):
    """
    Create what is missing of the processed tables and view in `schema`, in one
    transaction, and return the exit status.

    Nothing is changed when a table of the same name lacks an expected column:
    create_all would leave it as it is, and the loader would write into
    something else (e.g. the old robo43 processed_table).
    """
    processed = build_processed(schema)
    with engine.begin() as conn:
        inspector = inspect(conn)
        if not inspector.has_table('primary_table', schema=schema):
            print(f'Refused: {schema}.primary_table does not exist (create it '
                  f'with python -m lnapgdb.model -s {schema}).')
            return 2
        existing = {
            name: {column['name'] for column
                   in inspector.get_columns(name, schema=schema)}
            for name in processed.tables
            if inspector.has_table(name, schema=schema)}
        missing = missing_columns(processed.tables, existing)
        if missing:
            print(f'Refused: tables of {schema} have the same name as ours but '
                  'lack expected columns. Nothing was changed.')
            for name, columns in missing.items():
                print(f'  {schema}.{name} lacks: {", ".join(columns)}')
            return 2
        absent = [name for name in processed.tables if name not in existing]
        if not absent and PINNED_VIEW in inspector.get_view_names(schema=schema):
            print(f'Nothing to do: the {len(processed.tables)} tables and the '
                  f'{PINNED_VIEW} view of {schema} exist. Nothing was changed.')
            return 0
        processed.metadata.create_all(conn)
        conn.execute(text(pinned_view_sql(schema)))
        roles = revoke_access(conn, processed)
    print(f'Created in {schema}: {", ".join(absent) or "no table"}; view '
          f'{PINNED_VIEW}.')
    if roles:
        print(f'Revoked all privileges on them from: {", ".join(roles)}.')
    return 0


# ---------------------------------------------------------------------------
# The manifest
# ---------------------------------------------------------------------------

class ManifestError(Exception):
    """A structural fault: the whole manifest is rejected."""


class UsageError(Exception):
    """The command line or the database does not allow the request."""


@dataclass
class Manifest:
    path: Path
    sha256: str
    data: dict
    uuid: str
    created: datetime
    night: date

    @property
    def night_dir(self):
        return night_dir_of(self.path)

    @property
    def order(self):
        """Load order: by created_utc, manifest.json last among equals."""
        return (self.created, self.path.name == MANIFEST_NAME)

    def entries(self, section):
        return self.data.get(section) or []


def night_dir_of(path):
    """The night directory of a manifest file."""
    parent = path.parent
    return parent.parent if parent.name == MANIFEST_ARCHIVE else parent


def as_night(value):
    """The date of a YYYYMMDD string, or None."""
    if not (isinstance(value, str) and re.fullmatch(r'\d{8}', value)):
        return None
    try:
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        return None


def as_uuid(value):
    """`value` as a canonical uuid string, or None."""
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value.strip()))
    except ValueError:
        return None


def parse_time(value):
    """A datetime from an ISO string; python 3.10 needs the Z spelled out."""
    return datetime.fromisoformat(re.sub('[Zz]$', '+00:00', value.strip()))


def read_manifest(path):
    """The Manifest of `path`; ManifestError on a structural fault."""
    path = Path(os.path.abspath(path))
    try:
        content = path.read_bytes()
        data = json.loads(content)
    except (OSError, ValueError, RecursionError) as e:
        raise ManifestError(f'cannot read it as JSON: {type(e).__name__}')
    if not isinstance(data, dict):
        raise ManifestError('it is not a JSON object')
    if data.get('schema') != MANIFEST_SCHEMA:
        raise ManifestError(f'"schema" is {data.get("schema")!r}, not '
                            f'{MANIFEST_SCHEMA!r}')
    if data.get('complete') is not True:
        raise ManifestError('"complete" is not true')
    manifest_uuid = as_uuid(data.get('manifest_uuid'))
    if manifest_uuid is None:
        raise ManifestError('"manifest_uuid" is missing or not a uuid')
    try:
        created = parse_time(data.get('created_utc'))
    except (AttributeError, ValueError):
        raise ManifestError('"created_utc" is missing or not a date and time')
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    night = as_night(data.get('night'))
    if night is None:
        raise ManifestError('"night" is missing or not YYYYMMDD')
    for section in ('frames', 'masters', 'sequences', 'superseded', 'refused'):
        entries = data.get(section)
        if entries is None and section != 'frames':
            continue
        if not (isinstance(entries, list)
                and all(isinstance(entry, dict) for entry in entries)):
            raise ManifestError(f'"{section}" is not a list of objects')
    for key, kind in (('warnings', list), ('pipeline', dict),
                      ('source_schema', str)):
        if data.get(key) is not None and not isinstance(data[key], kind):
            raise ManifestError(f'"{key}" is not of the expected type')
    return Manifest(path, hashlib.sha256(content).hexdigest(), data,
                    manifest_uuid, created, night)


def night_manifest_paths(night_dir):
    """The manifest files of a night: the replaced ones, then manifest.json."""
    paths = sorted((night_dir / MANIFEST_ARCHIVE).glob('*.json'))
    current = night_dir / MANIFEST_NAME
    return paths + ([current] if current.is_file() else [])


def night_manifests(night_dir):
    """
    (manifests in load order, {path: ManifestError}) of a night directory. A
    manifest_uuid found twice is taken from manifest.json.
    """
    found, broken = {}, {}
    for path in night_manifest_paths(night_dir):
        try:
            manifest = read_manifest(path)
        except ManifestError as e:
            broken[path] = e
            continue
        found[manifest.uuid] = manifest
    return sorted(found.values(), key=lambda m: m.order), broken


def later_manifests(manifest):
    """The manifests of the same night that were written after `manifest`."""
    others, _ = night_manifests(manifest.night_dir)
    return [other for other in others
            if other.uuid != manifest.uuid and other.order > manifest.order]


def resolve_schema(manifest, schema, config):
    """The schema `manifest` goes to; `schema` is that of the command line."""
    source = manifest.data.get('source_schema')
    if source and schema and source != schema:
        raise UsageError(f'-s {schema} conflicts with the source_schema '
                         f'{source!r} of {manifest.path}')
    chosen = source or schema
    if not chosen:
        raise ManifestError('"source_schema" is missing (-s gives it when it '
                            'is null)')
    if not schema_allowed(chosen, config):
        error = ManifestError if source else UsageError
        raise error(f'schema {chosen!r} is not allowed; "processed.schemas" '
                    f'allows: {", ".join(allowed_schemas(config)) or "none"}')
    return chosen


def check_delivery(manifest, schema, allow_test):
    """Reject a manifest that is not the delivery of frozen code."""
    frozen = manifest.data.get('frozen')
    if frozen is True or (allow_test and schema == TEST_SCHEMA):
        return
    state = 'absent' if 'frozen' not in manifest.data else json.dumps(frozen)
    raise ManifestError(f'"frozen" is {state}: not a delivery of frozen code '
                        f'(--allow-test accepts it in {TEST_SCHEMA} only)')


def listed_uuids(manifest):
    """The uuids of the files a manifest delivers."""
    entries = [*manifest.entries('masters'), *manifest.entries('sequences')]
    for frame in manifest.entries('frames'):
        entries += [frame.get('product'), frame.get('catalog')]
    return {as_uuid(entry.get('uuid'))
            for entry in entries if isinstance(entry, dict)} - {None}


# ---------------------------------------------------------------------------
# File verification
# ---------------------------------------------------------------------------

def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(HASH_BLOCK), b''):
            digest.update(block)
    return digest.hexdigest()


def content_uuid(sha256):
    """The uuid robo43 gives a master that has no PRODUUID card."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'sha256:{sha256}'))


def cards_of(hdul, cards):
    """
    {card: value} of the `cards` found in the primary header, else in SCI, else
    in the first extension (delivered .fz files have an empty primary HDU).
    """
    found = {}
    keys = [0]
    if 'SCI' in hdul:
        keys.append('SCI')
    if len(hdul) > 1:
        keys.append(1)
    for card in cards:
        for key in keys:
            value = hdul[key].header.get(card)
            if value is not None and str(value).strip():
                found[card] = value
                break
    return found


def header_values(path, cards):
    """cards_of the file at `path`."""
    with fits.open(path) as hdul:
        return cards_of(hdul, cards)


def header_uuid(path, card):
    """The uuid in the `card` of a file, as written; None when absent."""
    value = header_values(path, (card,)).get(card)
    return None if value is None else str(value).strip()


def examine_file(candidate, sha256, card, wanted):
    """
    (header uuid,) of the file, or None when its sha256 is not the listed one.
    """
    if file_sha256(candidate) != sha256:
        return None
    return (header_uuid(candidate, card),)


def examine_stamp(candidate, sha256, card, wanted):
    """examine_file of a PNG stamp: it has no header, its sha256 tells."""
    return (wanted,) if file_sha256(candidate) == sha256 else None


def verify_file(kind, entry, night_dir, path_key='path',
                examine=examine_file):
    """
    Find the file of a manifest entry: (path, None), or (None, what is wrong).

    With the default `path_key` the candidates are the manifest path, then
    <night>/superseded/<uuid>/<name>; with 'moved_to', that path only. The
    first candidate whose sha256 matches is taken and its header uuid checked;
    `examine` (see examine_file) does both.
    """
    wanted = as_uuid(entry.get('uuid'))
    listed, sha256 = entry.get(path_key), entry.get('sha256')
    if wanted is None:
        return None, 'the entry has no valid uuid'
    if not (isinstance(listed, str) and listed):
        return None, f'the entry has no "{path_key}"'
    if not (isinstance(sha256, str) and sha256):
        return None, 'the entry has no sha256'
    sha256 = sha256.lower()
    candidates = [Path(listed)]
    if path_key == 'path':
        candidates.append(night_dir / SUPERSEDED_DIR / entry['uuid'].strip()
                          / Path(listed).name)
    problem = 'the file is missing'
    for candidate in candidates:
        try:
            if not candidate.is_file():
                continue
            examined = examine(candidate, sha256,
                               UUID_CARDS.get(kind, 'PRODUUID'), wanted)
            if examined is None:
                problem = 'sha256 differs'
                continue
            (found,) = examined
        except CatalogError as e:
            return None, str(e)
        except MemoryError:
            raise
        except Exception as e:  # NOTE: astropy raises many types on bad files
            problem = f'cannot read the file: {type(e).__name__}'
            continue
        if found is None and kind == 'master':
            found = content_uuid(sha256)
        if as_uuid(found) != wanted:
            return None, f'the header uuid is {found}, not {wanted}'
        return candidate, None
    return None, problem


def verify_read(kind, entry, night_dir, reader):
    """
    verify_file of a file that is read once: the same bytes are hashed and
    parsed. Returns ((path, problem), what `reader` made of it, or None).
    """
    read = []

    def examine(candidate, sha256, card, wanted):
        content = candidate.read_bytes()
        if hashlib.sha256(content).hexdigest() != sha256:
            return None
        with fits.open(io.BytesIO(content), memmap=False) as hdul:
            found = cards_of(hdul, (card,)).get(card)
            found = None if found is None else str(found).strip()
            if as_uuid(found) == wanted:
                read.append(reader(hdul))
        return (found,)

    check = verify_file(kind, entry, night_dir, examine=examine)
    return check, None if check[1] else read[0]


class Checks(dict):
    """
    The file checks of a manifest; `catalogs` is {frame index: data} and
    `sequences` {sequence index: data}.
    """

    def __init__(self):
        super().__init__()
        self.catalogs = {}
        self.sequences = {}


def superseded_uuids(manifests):
    """The uuids that `manifests` list as replaced."""
    # NOTE: a stamp entry replaces a file, not a version.
    return {as_uuid(entry.get('uuid')) for manifest in manifests
            for entry in manifest.entries('superseded')
            if entry.get('kind') != 'stamp'} - {None}


def verify_files(manifest, spool=None, no_sources=frozenset()):
    """
    {(section, index, kind): (path, problem)} (see verify_file) of every file
    the manifest names. Failed attempts that wrote nothing name none.

    With a `spool` directory the sources of each catalogue are written there,
    unless its uuid or its product's is in `no_sources`; only one catalogue is
    held in memory.
    """
    night_dir = manifest.night_dir
    checks = Checks()
    for i, frame in enumerate(manifest.entries('frames')):
        product, catalog = frame.get('product'), frame.get('catalog')
        if isinstance(product, dict):
            checks['frames', i, 'product'] = verify_file('product', product,
                                                         night_dir)
        stamps = frame.get('stamps')
        if isinstance(product, dict) and isinstance(stamps, dict):
            for name in STAMPS:
                if isinstance(stamps.get(name), dict):
                    # NOTE: kept versions are under the product's uuid.
                    checks['frames', i, name] = verify_file(
                        'stamp',
                        {**stamps[name], 'uuid': product.get('uuid')},
                        night_dir, examine=examine_stamp)
        if not isinstance(catalog, dict):
            continue
        checks['frames', i, 'catalog'], data = verify_read(
            'catalog', catalog, night_dir, read_catalog)
        if data is None:
            continue
        uuids = {as_uuid(entry.get('uuid'))
                 for entry in (product, catalog) if isinstance(entry, dict)}
        if spool is None or uuids & no_sources:
            data.drop()
        else:
            # NOTE: outside verify_file: a full disk is not a bad catalogue.
            data.spool(Path(spool) / f'{i}.csv')
        checks.catalogs[i] = data
    for i, master in enumerate(manifest.entries('masters')):
        checks['masters', i, 'master'] = verify_file('master', master,
                                                     night_dir)
    for i, sequence in enumerate(manifest.entries('sequences')):
        if sequence.get('uuid') or sequence.get('path'):
            checks['sequences', i, 'sequence'], data = verify_read(
                'sequence', sequence, night_dir, read_pol)
            if data is not None:
                checks.sequences[i] = data
    for i, entry in enumerate(manifest.entries('superseded')):
        if entry.get('file_state') == 'superseded':
            kind = str(entry.get('kind'))
            checks['superseded', i, 'superseded'] = verify_file(
                kind, entry, night_dir, 'moved_to',
                examine_stamp if kind == 'stamp' else examine_file)
    return checks


def read_headers(manifest, checks):
    """{frame index: the HEADER_CARDS of its verified product}."""
    headers = {}
    for (section, i, kind), (path, problem) in checks.items():
        if section == 'frames' and kind == 'product' and not problem:
            try:
                headers[i] = header_values(path, HEADER_CARDS)
            except Exception:  # NOTE: an invalid card does not reject a night
                headers[i] = {}
    return headers


def file_of(check, entry):
    """(path, file_state) to store for a listed file, given its check."""
    listed = entry.get('path')
    if check is None or check[1]:
        return as_text(listed), None
    state = 'present' if check[0] == Path(listed) else 'superseded'
    return str(check[0]), state


# ---------------------------------------------------------------------------
# Values as the columns take them
# ---------------------------------------------------------------------------

def clean_text(value):
    """`value` as text PostgreSQL accepts: no NUL, no undecodable bytes."""
    value = str(value).replace('\x00', '')
    return value.encode('utf-8', 'backslashreplace').decode('utf-8')


def as_text(value):
    """`value` as a non-empty string, or None."""
    return None if value is None else clean_text(value).strip() or None


def as_db_uuid(value):
    """`value` as a uuid.UUID, or None."""
    value = as_uuid(value)
    return None if value is None else uuid.UUID(value)


def column_value(type_, value):
    """`value` as a column of `type_` takes it; None when it cannot."""
    if value is None:
        return None
    if isinstance(type_, Boolean):
        return value if isinstance(value, bool) else None
    if isinstance(type_, (Integer, Float)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if isinstance(type_, Integer):
            bits = (15 if isinstance(type_, SmallInteger)
                    else 63 if isinstance(type_, BigInteger) else 31)
            fits_in = value == int(value) and -2**bits <= value < 2**bits
            return int(value) if fits_in else None
        if isinstance(type_, REAL) and value:
            return value if 1.2e-38 <= abs(value) <= 3.4e38 else None
        return value
    if isinstance(type_, DateTime):
        try:
            moment = parse_time(value)
        except (AttributeError, ValueError):
            return None
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    if isinstance(type_, String):
        return as_text(value)
    return value


def clean_json(value):
    """`value` as jsonb takes it: no NaN, no infinity, no NUL."""
    if isinstance(value, dict):
        return {clean_text(k): clean_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_json(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return clean_text(value)


def json_value(value):
    """`value` for a jsonb column: SQL NULL, not the JSON null, for None."""
    return null() if value is None else clean_json(value)


# ---------------------------------------------------------------------------
# Database (read only)
# ---------------------------------------------------------------------------

class Database:
    """The queries of the loader, on one connection. SELECT only."""

    def __init__(self, conn, schema):
        self.conn, self.schema = conn, schema
        self.tables = build_processed(schema).tables
        inspector = inspect(conn)
        if not inspector.has_table('primary_table', schema=schema):
            raise UsageError(f'{schema}.primary_table does not exist')
        self.absent = {name for name in self.tables
                       if not inspector.has_table(name, schema=schema)}

    def _rows(self, statement, parameters=None):
        result = self.conn.execute(statement, parameters or {})
        return [dict(row._mapping) for row in result]

    def _select(self, name, columns, key, values):
        """Rows of the processed table `name` whose `key` is in `values`."""
        if name in self.absent or not values:
            return []
        table = self.tables[name]
        return self._rows(select(*(table.c[c] for c in columns.split()))
                          .where(table.c[key].in_(sorted(values))))

    def load_record(self, manifest_uuid):
        rows = self._select('processed_load', 'status manifest_sha256',
                            'manifest_uuid', [uuid.UUID(manifest_uuid)])
        return rows[0] if rows else None

    def raw_rows(self, rawfiles):
        """The primary_table rows with one of these FILENAMEs, in one query."""
        if not rawfiles:
            return []
        return self._rows(text(
            'SELECT id, "FILENAME" AS rawfile, "INSTRUME" AS instrume, '
            'raw_path, "DATE-OBS" AS date_obs '
            f'FROM {self.schema}.primary_table '
            'WHERE "FILENAME" = ANY(:names)'),
            {'names': sorted(rawfiles)})

    def raw_rows_by_path(self, rawpaths):
        """The primary_table rows with one of these raw_paths."""
        if not rawpaths:
            return []
        return self._rows(text(
            f'SELECT id, raw_path FROM {self.schema}.primary_table '
            'WHERE raw_path = ANY(:paths)'), {'paths': sorted(rawpaths)})

    def raw_problems(self, rawpaths):
        """{raw_path: status} of the frames that are in raw_problem."""
        return {row['raw_path']: row['status'] for row in self._select(
            'raw_problem', 'raw_path status', 'raw_path', rawpaths)}

    def raw_checks(self, rawpaths):
        """{raw_path: checked_at} of the frames that are in raw_problem."""
        return {row['raw_path']: row['checked_at'] for row in self._select(
            'raw_problem', 'raw_path checked_at', 'raw_path', rawpaths)}

    def pending_requests(self):
        """
        The pending processed_reproc rows, with the created_utc of the manifest
        that raised them.
        """
        if {'processed_reproc', 'processed_load'} & self.absent:
            return []
        request = self.tables['processed_reproc']
        load = self.tables['processed_load']
        return self._rows(
            select(*(request.c[name] for name in (
                'id kind rawpath raw_id uuid night reason manifest_uuid'
                .split())), load.c.created_utc)
            .outerjoin_from(request, load,
                            load.c.manifest_uuid == request.c.manifest_uuid)
            .where(request.c.status == 'pending')
            .order_by(request.c.id))

    def sequence_names(self, uuids):
        """{uuid: (night, name)} of the loaded sequences among `uuids`."""
        rows = self._select('processed_polseq', 'uuid night name', 'uuid',
                            {uuid.UUID(u) for u in uuids})
        return {str(row['uuid']): (row['night'], row['name']) for row in rows}

    def frame_rows(self, rawpaths):
        return self._select(
            'processed_table',
            'rawpath produuid is_current manifest_created checksum_sha256 '
            'frozen', 'rawpath', rawpaths)

    def pipelines(self):
        """{identity: row} of processed_pipeline, a few rows per release."""
        if 'processed_pipeline' in self.absent:
            return {}
        table = self.tables['processed_pipeline']
        return {tuple(row[name] for name in PIPELINE_CARDS): row
                for row in self._rows(select(table))}

    def rows_by_uuid(self, kind, uuids):
        """{uuid: row} of the loaded files of `kind` among `uuids`."""
        name, key, columns = KIND_TABLES[kind]
        rows = self._select(name, columns, key, {uuid.UUID(u) for u in uuids})
        found = {}
        for row in rows:
            # NOTE: a frozen product can have a second row; the frozen one
            # tells that it is pinned.
            if str(row[key]) not in found or row.get('frozen'):
                found[str(row[key])] = row
        return found

    def current_sequences(self, night):
        """
        {key: created_utc} of the manifests that gave the current sequence
        rows of a night. The keys are the name of a product, ('attempt', name)
        of an attempt that has one, ('unnamed', sequence_identity) of one that
        has none, and the sequence_identity of every row.
        """
        if {'processed_polseq', 'processed_load'} & self.absent:
            return {}
        sequence = self.tables['processed_polseq']
        load = self.tables['processed_load']
        rows = self._rows(
            select(sequence.c.uuid, sequence.c.name,
                   *(sequence.c[name] for name in SEQUENCE_IDENTITY),
                   load.c.created_utc)
            .join_from(sequence, load,
                       load.c.manifest_uuid == sequence.c.manifest_uuid)
            .where(sequence.c.night == night, sequence.c.is_current))
        found = {}
        for row in rows:
            identity = sequence_identity(*(row[n] for n in SEQUENCE_IDENTITY))
            name = row['name']
            key = (('unnamed', identity) if name is None
                   else name if row['uuid'] else ('attempt', name))
            for key in (identity, key):
                found[key] = max(found.get(key, row['created_utc']),
                                 row['created_utc'])
        return found

    def sequence_states(self, uuids):
        """
        {uuid: sha256, created_utc of its manifest, has_children, released} of
        the loaded sequences among `uuids`.
        """
        if ({'processed_polseq', 'processed_load'} & self.absent
                or not uuids):
            return {}
        sequence = self.tables['processed_polseq']
        load = self.tables['processed_load']
        rows = self._rows(
            select(sequence.c.seq_id, sequence.c.uuid, sequence.c.sha256,
                   load.c.created_utc)
            .outerjoin_from(sequence, load,
                            load.c.manifest_uuid == sequence.c.manifest_uuid)
            .where(sequence.c.uuid.in_(
                sorted(uuid.UUID(u) for u in uuids))))
        # NOTE: every written product has at least one POLFRAME row.
        filled = {row['seq_id'] for row in self._select(
            'processed_polframe', 'seq_id', 'seq_id',
            {row['seq_id'] for row in rows})}
        released = self.released_sequences({str(r['uuid']) for r in rows})
        return {str(row['uuid']): {
            'sha256': row['sha256'], 'created_utc': row['created_utc'],
            'has_children': row['seq_id'] in filled,
            'released': str(row['uuid']) in released} for row in rows}

    def released_sequences(self, uuids):
        """The sequence uuids among `uuids` that are members of a release."""
        if ({'processed_polseq', 'processed_release_polseq'} & self.absent
                or not uuids):
            return set()
        sequence = self.tables['processed_polseq']
        member = self.tables['processed_release_polseq']
        rows = self._rows(
            select(sequence.c.uuid)
            .join_from(member, sequence, member.c.seq_id == sequence.c.seq_id)
            .where(sequence.c.uuid.in_(
                sorted(uuid.UUID(u) for u in uuids))))
        return {str(row['uuid']) for row in rows}

    def released_catalogs(self, uuids):
        """The catalogue uuids among `uuids` that are members of a release."""
        rows = self._select('processed_release_member', 'cat_uuid', 'cat_uuid',
                            {uuid.UUID(u) for u in uuids})
        return {str(row['cat_uuid']) for row in rows}


@contextmanager
def read_only(engine, schema):
    """A Database inside a read-only transaction that is never committed."""
    with engine.connect() as conn:
        conn.execute(text('SET TRANSACTION READ ONLY'))
        try:
            yield Database(conn, schema)
        finally:
            conn.rollback()


# ---------------------------------------------------------------------------
# Plan: what a load would do
# ---------------------------------------------------------------------------

def observing_night(row):
    """The night of a raw row: its folder, else DATE-OBS - 12 h; or None."""
    year, month, day = night_date(row['raw_path'])
    if year:
        return date(year, month, day)
    try:
        observed = parse_time(str(row['date_obs']))
    except ValueError:
        return None
    return (observed - timedelta(hours=12)).date()


def map_raw(rawfile, rawpath, instrume, night, rows):
    """
    (raw id, 'raw_path' or 'night') of a frame, or (None, why not), among the
    primary_table `rows` (design section 5, "Mapping to raw rows"). Without an
    instrume only the exact raw_path is trusted.
    """
    wanted = str(instrume).lower() if instrume else None
    matches = [row for row in rows
               if row['rawfile'] == rawfile
               and (wanted is None or str(row['instrume']).lower() == wanted)]
    if not matches:
        return None, 'no raw row with this FILENAME and INSTRUME'
    for row in matches:
        if row['raw_path'] == rawpath:
            return row['id'], 'raw_path'
    if wanted is None:
        return None, ('no instrume in the manifest and no row with this '
                      'raw_path')
    same = [row for row in matches if observing_night(row) == night]
    if len(same) == 1:
        return same[0]['id'], 'night'
    if same:
        return None, f'ambiguous: {len(same)} raw rows of the night'
    return None, f'none of the {len(matches)} raw rows is of the night'


def map_frame(rawfile, rawpath, instrume, header_instrume, night, rows):
    """
    (raw id or None, how or why not, instrume, raw_path) of a frame. instrume
    is the manifest's, else the mapped row's, else the product header's; the
    raw_path is the mapped row's, which robo43 selects by.
    """
    raw_id, how = map_raw(rawfile, rawpath, instrume, night, rows)
    if raw_id is None and not instrume and header_instrume:
        raw_id, how = map_raw(rawfile, rawpath, header_instrume, night, rows)
    row = next((row for row in rows if row['id'] == raw_id), None)
    if row is None:
        return raw_id, how, instrume or header_instrume, rawpath
    return (raw_id, how, instrume or row['instrume'] or header_instrume,
            row['raw_path'])


def map_input(rawfile, instrume, nights, rows):
    """
    The raw id of a master input: the only row with this FILENAME and INSTRUME
    in the master's source_nights, else None.
    """
    if not instrume:
        return None
    same = [row for row in rows
            if row['rawfile'] == rawfile
            and str(row['instrume']).lower() == instrume.lower()
            and observing_night(row) in (nights or ())]
    return same[0]['id'] if len(same) == 1 else None


def frame_action(product, current, sha256, rows, created, earlier=frozenset()):
    """
    What a load would do with the row of one attempt (design section 5,
    "is_current and supersede"): (action, becomes_current).

    `product` and `current` are the attempt's uuid and the one that is current
    after it, `rows` the loaded rows of the frame and `earlier` the uuids of
    the manifests that would be loaded first. The action is insert, update,
    unchanged (frozen) or leave (the manifest is older than the current row).
    """
    existing = [row for row in rows
                if product and str(row['produuid']) == product]
    newer = any(row['is_current'] and row['manifest_created'] > created
                for row in rows)
    if existing:
        # NOTE: releases can have frozen two files under one PRODUUID: the
        # row of the listed one, unless there is a row that may change.
        row = min(existing, key=lambda r: (bool(r['frozen']),
                                           r['checksum_sha256'] != sha256))
        if newer:
            action = 'leave'
        elif not row['frozen']:
            action = 'update'
        elif row['checksum_sha256'] == sha256:
            action = 'unchanged'
        else:
            action = 'insert'
    else:
        action = 'update' if product in earlier else 'insert'
    return action, not newer and (current is None or product == current)


def pipeline_identity(metrics, cards=None, polarimetry=False, mode=None):
    """
    The values of the PIPELINE_CARDS of an entry, taken from its `metrics`,
    else from `cards`, or None when the code is not named. POLCFG counts for
    sequences only (`polarimetry`); `mode` replaces a PIPEMODE that is there.
    """
    metrics = metrics if isinstance(metrics, dict) else {}
    cards = cards or {}
    values = {card: as_text(metrics.get(card) or cards.get(card))
              for card in PIPELINE_CARDS.values()}
    if not any(values[card] for card in PIPELINE_CODE):
        return None
    if not polarimetry:
        values['POLCFG'] = None
    if mode and values['PIPEMODE']:
        values['PIPEMODE'] = mode
    return tuple(values[card] for card in PIPELINE_CARDS.values())


def pipeline_label(identity):
    """A processed_pipeline identity in words."""
    values = dict(zip(PIPELINE_CARDS, identity))
    words = ' '.join(values[name] for name in ('pipename', 'pipemode',
                                               'pipever') if values[name])
    rest = [f'{PIPELINE_CARDS[name]} {values[name][:16]}'
            if name == 'instpsha' else
            f'{PIPELINE_CARDS[name]} {values[name]}'
            for name in ('pipegit', 'pipetag', 'pipecfg', 'polcfg',
                         'instpsha') if values[name]]
    return ', '.join([words, *rest] if words else rest)


def frame_fault(frame):
    """What makes a frame entry impossible to load, or None."""
    for key in ('rawfile', 'rawpath'):
        if not (isinstance(frame.get(key), str) and frame[key]):
            return f'no "{key}"'
    if frame.get('status') not in FRAME_STATUSES:
        return f'unknown "status" {frame.get("status")!r}'
    failflag = frame.get('failflag')
    if not isinstance(failflag, int) or isinstance(failflag, bool):
        return '"failflag" is not an integer'
    for key in ('product', 'catalog', 'masters', 'metrics'):
        if frame.get(key) is not None and not isinstance(frame[key], dict):
            return f'"{key}" is not an object'
    return None


@dataclass
class Plan:
    manifest: Manifest
    schema: str
    newest: bool
    absent: set = field(default_factory=set)
    frames: list = field(default_factory=list)
    catalogs: list = field(default_factory=list)
    masters: list = field(default_factory=list)
    sequences: list = field(default_factory=list)
    superseded: list = field(default_factory=list)
    # The rows to add to processed_reproc.
    requests: list = field(default_factory=list)
    # The pending processed_reproc rows this manifest settles.
    closing: list = field(default_factory=list)
    # NOTE: what processed_load.issues would hold.
    issues: dict = field(default_factory=lambda: defaultdict(list))
    # {identity: snapshot paths} of the processed_pipeline rows used.
    pipelines: dict = field(default_factory=dict)
    # The identities that have a row already.
    known_pipelines: set = field(default_factory=set)
    # {identity: pipeline_id}, filled by the writer.
    pipeline_ids: dict = field(default_factory=dict)
    # {'verified', 'bad' or 'stale': number of stamp files}.
    stamp_checks: Counter = field(default_factory=Counter)
    # The sources this load has copied.
    n_sources: int = 0
    # {table of the file: polarimetry rows this load has written}.
    n_children: Counter = field(default_factory=Counter)

    def use_pipeline(self, identity, entry):
        """Note that a row of `entry` points to `identity`; returns it."""
        if identity is None:
            return None
        found = {column: as_text((entry or {}).get(key))
                 for column, key in PIPELINE_SNAPSHOTS.items()}
        known = self.pipelines.setdefault(identity, found)
        for column, value in found.items():
            known[column] = known[column] or value
        return identity

    def new_pipelines(self):
        """The identities without a row, in a fixed order."""
        return sorted(set(self.pipelines) - self.known_pipelines,
                      key=lambda identity: [v or '' for v in identity])

    def bad_stamp(self, uid, stamp, path, problem):
        """
        A stamp that fails verification: stale in an older manifest, else an
        issue to report to robo43, never a reprocessing request (contract
        section 1.1). Returns True when stale.
        """
        item = {'uuid': uid, 'path': path, 'problem': problem}
        if not self.newest:
            self.stamp_checks['stale'] += 1
            self.issues['stale'].append({'kind': f'stamp ({stamp})', **item})
            return True
        self.stamp_checks['bad'] += 1
        self.issues['bad_stamps'].append({'stamp': stamp, **item})
        return False

    def note(self, message):
        self.issues['notes'].append(message)

    def failed_check(self, check, kind, request, entry, rawpath=None,
                     bad_raw=False):
        """
        File a verification failure: a stale entry of an older manifest, or a
        bad file of the newest one (design section 5, "Bad files"). Returns
        True when the entry is stale, i.e. skipped.
        """
        item = {'kind': kind, 'uuid': entry.get('uuid'),
                'path': entry.get('moved_to') or entry.get('path'),
                'problem': check[1]}
        if not self.newest:
            self.issues['stale'].append(item)
            return True
        item.update(rawpath=rawpath,
                    category='bad raw' if bad_raw else 'bad derivative',
                    request=None if bad_raw else request)
        self.issues['bad_files'].append(item)
        return False


def catalog_action(known, cuid, puid, outdated, later_gone):
    """
    What a load does with a verified catalogue; `known` is its row when it is
    loaded.
    """
    if known:
        # NOTE: a row left without sources gets them when it is listed again.
        reload = (known['sources_loaded'] is False and not known['frozen']
                  and not outdated and not {cuid, puid} & later_gone)
        return 'load' if reload else 'already loaded'
    if outdated:
        return 'no sources (older manifest)'
    if {cuid, puid} & later_gone:
        return 'no sources (superseded later)'
    return 'load'


def plan_stamps(plan, checks, i, frame):
    """
    The stamp columns of a frame's row. {} leaves them as they are: the entry
    has no stamps, or those of an older manifest are out of date.
    """
    stamps = frame.get('stamps')
    if stamps is None:
        return {}
    product = frame.get('product')
    uid = product.get('uuid') if product else None
    if not isinstance(stamps, dict):
        plan.bad_stamp(uid, 'both', None, '"stamps" is not an object')
        return {}
    values, states, stale = {}, [], False
    for name in STAMPS:
        entry = stamps.get(name)
        entry = entry if isinstance(entry, dict) else {}
        check = checks.get(('frames', i, name)) or (
            None, 'the frame has no product' if entry else 'no entry')
        if check[1]:
            stale |= plan.bad_stamp(uid, name, entry.get('path'), check[1])
        else:
            plan.stamp_checks['verified'] += 1
        path, state = file_of(check, entry)
        states.append(state)
        values[f'{name}_path'] = path
        values[f'{name}_sha256'] = as_text(entry.get('sha256'))
        for side in ('width', 'height'):
            values[f'{name}_{side}'] = column_value(Integer(), entry.get(side))
    # NOTE: one state for both, which robo43 keeps or deletes together.
    values.update(
        stamp_stretch=as_text(stamps.get('stretch')),
        stamp_orientation=as_text(stamps.get('orientation')),
        stamp_file_state=(None if None in states else
                          'superseded' if 'superseded' in states else
                          'present'))
    return {} if stale else values


def plan_frames(plan, checks, db, later_gone, earlier, headers):
    manifest, data = plan.manifest, plan.manifest.data
    entries, seen = [], set()
    for i, frame in enumerate(manifest.entries('frames')):
        fault = frame_fault(frame)
        if not fault and frame['rawpath'] in seen:
            fault = 'the rawpath is listed twice'
        if fault:
            plan.issues['bad_entries'].append(
                {'where': f'frames[{i}] {frame.get("rawfile")}',
                 'problem': fault})
            continue
        seen.add(frame['rawpath'])
        entries.append((i, frame))

    instrume = as_text(data.get('instrume'))
    if not instrume:
        plan.note('the manifest has no "instrume"')
    config_hash = as_text((data.get('pipeline') or {}).get('config_hash'))
    raw_rows = defaultdict(list)
    for row in db.raw_rows({frame['rawfile'] for _, frame in entries}):
        raw_rows[row['rawfile']].append(row)
    mapping = {
        i: map_frame(frame['rawfile'], frame['rawpath'], instrume,
                     as_text(headers.get(i, {}).get('INSTRUME')),
                     manifest.night, raw_rows[frame['rawfile']])
        for i, frame in entries}
    problems = db.raw_problems(seen | {found[3] for found in mapping.values()})
    loaded = defaultdict(list)
    for row in db.frame_rows(seen):
        loaded[row['rawpath']].append(row)
    known_catalogs = db.rows_by_uuid('catalog', {
        as_uuid(frame['catalog'].get('uuid'))
        for _, frame in entries if frame.get('catalog')} - {None})
    used = {as_uuid(value) for _, frame in entries
            for value in (frame.get('masters') or {}).values()} - {None}
    known_masters = (set(db.rows_by_uuid('master', used)) | earlier
                     | {as_uuid(m.get('uuid'))
                        for m in manifest.entries('masters')})
    bad_masters = {item['uuid'] for item in plan.issues.get('bad_files', [])
                   if item['kind'] == 'master'}
    catalogs = getattr(checks, 'catalogs', {})
    listed_catalogs = set()

    for i, frame in entries:
        rawfile, rawpath = frame['rawfile'], frame['rawpath']
        product = frame.get('product')
        catalog = frame.get('catalog')
        raw_id, how, own_instrume, raw_path = mapping[i]
        known = problems.get(raw_path) or problems.get(rawpath)
        unreadable = [
            name for bit, name in RAW_UNREADABLE.items()
            if frame['status'] == 'failed' and frame['failflag'] & bit]
        bad_raw = bool(unreadable) or known in RAW_PROBLEM_BAD
        if unreadable:
            plan.issues['bad_raw'].append(
                {'rawfile': rawfile, 'rawpath': rawpath,
                 'reason': ' '.join(unreadable), 'known': known})
        if raw_id is None:
            plan.issues['unmapped'].append(
                {'rawfile': rawfile, 'rawpath': rawpath, 'why': how})
        rows = loaded[rawpath]
        # NOTE: the order guard: a newer manifest gave the current row.
        outdated = any(r['is_current']
                       and r['manifest_created'] > manifest.created
                       for r in rows)
        item = {'rawfile': rawfile, 'status': frame['status'],
                'raw_id': raw_id, 'mapped': None if raw_id is None else how,
                'action': 'skip (stale)', 'current': False,
                'frame': frame, 'rawpath': rawpath, 'raw_path': raw_path,
                'instrume': own_instrume, 'failflag': frame['failflag'],
                'outdated': outdated, 'header': headers.get(i, {}),
                'index': i, 'unreadable': bool(unreadable)}
        plan.frames.append(item)

        check = checks.get(('frames', i, 'product'))
        if check and check[1] and plan.failed_check(
                check, 'product', 'frame', product, rawpath, bad_raw):
            continue
        item['path'], item['file_state'] = (
            file_of(check, product) if product else (None, None))
        item['stamps'] = plan_stamps(plan, checks, i, frame)
        item['config_hash'] = (
            as_text((frame.get('metrics') or {}).get('PIPECFG'))
            or config_hash
            or as_text(headers.get(i, {}).get('PIPECFG')))
        missing = [name for name, value in (
            ('config_hash', item['config_hash']),
            ('instrume', own_instrume)) if not value]
        if missing:
            plan.issues['bad_entries'].append(
                {'where': f'frames[{i}] {rawfile}',
                 'problem': f'no {" and no ".join(missing)} in the manifest, '
                            'the raw row or the product header'})
            item['action'] = 'skip (bad entry)'
        else:
            puid = as_uuid(product.get('uuid')) if product else None
            current = as_uuid(frame.get('current_product_uuid'))
            item['action'], item['current'] = frame_action(
                puid, current, product.get('sha256') if product else None,
                rows, manifest.created, earlier)
            if item['action'] in ('insert', 'update'):
                item['pipeline'] = plan.use_pipeline(
                    pipeline_identity(frame.get('metrics')), product)
            if current and current != puid:
                if frame['status'] != 'failed':
                    plan.note(f'{rawfile}: status {frame["status"]} but the '
                              'current product is another one')
                if (current not in earlier
                        and current not in {str(r['produuid']) for r in rows}):
                    plan.note(f'{rawfile}: the current product {current} was '
                              'never loaded')
            for kind, value in (frame.get('masters') or {}).items():
                master = as_uuid(value)
                if master in bad_masters:
                    plan.note(f'{rawfile}: its {kind} master {master} is a '
                              'bad file (see its reprocessing request)')
                elif master and master not in known_masters:
                    plan.note(f'{rawfile}: unknown {kind} master {master}')

        if not catalog:
            continue
        cuid = as_uuid(catalog.get('uuid'))
        data = catalogs.get(i)
        entry = {'uuid': cuid, 'item': item, 'entry': catalog, 'data': data,
                 'sources': data.n_rows if data else catalog.get('n_sources')}
        plan.catalogs.append(entry)
        check = checks['frames', i, 'catalog']
        if check[1]:
            stale = plan.failed_check(check, 'catalog', 'frame', catalog,
                                      rawpath, bad_raw)
            entry['action'] = 'skip (stale)' if stale else 'no sources (bad)'
            continue
        entry['path'], entry['file_state'] = file_of(check, catalog)
        if data and data.missing:
            plan.issues['missing_columns'].append(
                {'uuid': cuid, 'path': entry['path'],
                 'columns': data.missing})
        if data and isinstance(catalog.get('n_sources'), int) \
                and catalog['n_sources'] != data.n_rows:
            plan.note(f'{rawfile}: the manifest says {catalog["n_sources"]} '
                      f'sources, the catalogue has {data.n_rows}')
        if missing:
            entry['action'] = 'skip (bad entry)'
        elif cuid in listed_catalogs:
            plan.issues['bad_entries'].append(
                {'where': f'frames[{i}] {rawfile}',
                 'problem': 'the catalogue uuid is listed twice'})
            entry['action'] = 'skip (bad entry)'
        else:
            puid = as_uuid(product.get('uuid')) if product else None
            entry['action'] = catalog_action(
                known_catalogs.get(cuid), cuid, puid, outdated, later_gone)
            if (entry['action'] in CATALOG_WRITES and data is not None
                    and cuid not in known_catalogs):
                # NOTE: a catalogue is always photometry (contract 4.0).
                entry['pipeline'] = plan.use_pipeline(
                    pipeline_identity(frame.get('metrics'),
                                      mode='photometry'), product)
        listed_catalogs.add(cuid)


def plan_masters(plan, checks, db, earlier, later_gone):
    masters = plan.manifest.entries('masters')
    known = set(db.rows_by_uuid('master', {
        as_uuid(m.get('uuid')) for m in masters} - {None})) | earlier
    for i, master in enumerate(masters):
        muid = as_uuid(master.get('uuid'))
        if muid is None or master.get('cal_type') not in CAL_TYPES:
            plan.issues['bad_entries'].append(
                {'where': f'masters[{i}] {master.get("path")}',
                 'problem': 'no valid uuid or cal_type'})
            continue
        check = checks['masters', i, 'master']
        stale = bool(check[1]) and plan.failed_check(
            check, 'master', 'master', {**master, 'uuid': muid})
        action = ('skip (stale)' if stale else
                  'already loaded' if muid in known else 'insert')
        inputs = []
        listed = master.get('inputs')
        for j, one in enumerate(listed if isinstance(listed, list) else []):
            rawfile = one.get('rawfile') if isinstance(one, dict) else None
            if not (isinstance(rawfile, str) and rawfile):
                plan.issues['bad_entries'].append(
                    {'where': f'masters[{i}] inputs[{j}]',
                     'problem': 'no "rawfile"'})
                continue
            accepted = one.get('accepted')
            inputs.append((rawfile,
                           accepted if isinstance(accepted, bool) else None))
        path, file_state = file_of(check, master)
        # NOTE: a master built before 1.9 names no code: its row has none.
        pipeline = (plan.use_pipeline(
            pipeline_identity(master.get('metrics')), None)
            if action == 'insert' else None)
        plan.masters.append({
            'uuid': muid, 'action': action, 'entry': master, 'inputs': inputs,
            'path': path, 'file_state': file_state, 'pipeline': pipeline,
            'current': muid not in later_gone})


def sequence_positions(value):
    """The waveplate positions of a sequence entry, or None."""
    if isinstance(value, list) and all(
            isinstance(v, int) and not isinstance(v, bool)
            and -2**31 <= v < 2**31 for v in value):
        return value
    return None


def sequence_name(entry):
    """
    (name, other) of a sequence entry. The name is the file name of its
    product: with the night it identifies the sequence. It is that of "path",
    else "name" (contract 1.9.1, an attempt that wrote nothing), else None.
    `other` is a "name" that is not the file name of "path", else None.
    """
    path, given = entry.get('path'), entry.get('name')
    given = as_text(given) if isinstance(given, str) else None
    found = (as_text(os.path.basename(path))
             if isinstance(path, str) else None)
    if found is None:
        return given, None
    return found, given if given != found else None


def sequence_identity(object_, filter_, channel, positions):
    """
    What an attempt without a name has to be related to other rows by. Repeats
    of a sequence share it: the entry names no file and no frame.
    """
    return (object_, filter_, channel,
            None if positions is None else tuple(positions))


def children_action(state, data, outdated, gone, earlier, sha256):
    """
    What a load does with the polarimetry rows of a sequence with a uuid;
    `state` is that of the loaded row (see Database.sequence_states).
    """
    if data is None:
        return 'none (bad file)'
    if outdated:
        return 'none (older manifest)'
    if gone:
        return 'none (superseded later)'
    if state is None:
        return 'already loaded' if earlier else 'load'
    if not state['has_children']:
        return 'load'
    if state['sha256'] == sha256:
        return 'already loaded'
    return 'kept (in a release)' if state['released'] else 'load'


def map_pol_frames(plan, db):
    """The raw id of every POLFRAME row that will be written."""
    loading = [item for item in plan.sequences if item['children'] == 'load']
    raw_rows = defaultdict(list)
    for row in db.raw_rows({frame['rawfile'] for item in loading
                            for frame in item['data'].frames
                            if frame['rawfile']}):
        raw_rows[row['rawfile']].append(row)
    for item in loading:
        frames = item['data'].frames
        item['raw_ids'] = [
            map_raw(frame['rawfile'], None, item['instrume'],
                    plan.manifest.night, raw_rows[frame['rawfile']])[0]
            for frame in frames]
        unmapped = [str(frame['rawfile'])
                    for frame, raw_id in zip(frames, item['raw_ids'])
                    if raw_id is None]
        if unmapped:
            plan.issues['unmapped_polframes'].append(
                {'uuid': item['uuid'], 'rawfiles': unmapped})


def plan_sequences(plan, checks, db, earlier, later_gone):
    """
    The polarimetry sequences (design section 5): the rules of the frames,
    with uuid / current_uuid. A product is the next version of those of its
    night with the same name.
    """
    manifest = plan.manifest
    sequences = manifest.entries('sequences')
    if not sequences:
        return
    states = db.sequence_states({
        as_uuid(sequence.get(key)) for sequence in sequences
        for key in ('uuid', 'current_uuid')} - {None})
    current_rows = db.current_sequences(manifest.night)
    catalogued = getattr(checks, 'sequences', {})
    listed = {as_uuid(sequence.get('uuid')) for sequence in sequences}
    seen, named, attempts = set(), set(), Counter()
    for i, sequence in enumerate(sequences):
        suid = as_uuid(sequence.get('uuid'))
        current = as_uuid(sequence.get('current_uuid'))
        data = catalogued.get(i)
        name, other_name = sequence_name(sequence)
        item = {
            'uuid': suid, 'current_uuid': current, 'entry': sequence,
            'object': as_text(sequence.get('object')),
            'filter': as_text(sequence.get('filter')),
            'channel': column_value(Integer(), sequence.get('channel')),
            'positions': sequence_positions(sequence.get('positions')),
            'instrume': (as_text(sequence.get('instrume'))
                         or as_text(manifest.data.get('instrume'))
                         or (data and as_text(data.cards.get('INSTRUME')))),
            'name': name,
            'data': data, 'children': None, 'action': 'skip (stale)',
            'current': False, 'outdated': False, 'released': False,
            'attempt_no': None}
        identity = sequence_identity(*(item[n] for n in SEQUENCE_IDENTITY))
        where = f'sequences[{i}] {item["object"]} {item["filter"]}'
        if suid in seen:
            plan.issues['bad_entries'].append(
                {'where': where,
                 'problem': 'the sequence uuid is listed twice'})
            continue
        if suid:
            seen.add(suid)
        elif name:
            if name in named:
                plan.issues['bad_entries'].append(
                    {'where': where,
                     'problem': f'the attempt {name} is listed twice'})
                continue
            named.add(name)
        else:
            item['attempt_no'] = attempts[identity]
            attempts[identity] += 1
        plan.sequences.append(item)
        if other_name:
            plan.note(f'{where}: "name" {other_name} is not the file name of '
                      f'"path", {name}: that of "path" is used')
        check = checks.get(('sequences', i, 'sequence'))
        if check and check[1] and plan.failed_check(
                check, 'sequence', 'sequence', sequence):
            continue
        item['path'], item['file_state'] = file_of(check, sequence)
        state = states.get(suid)
        if suid:
            keys = (name,)
        elif name:
            keys = (name, ('attempt', name), ('unnamed', identity))
        else:
            keys = (identity,)
        # NOTE: the order guard: a newer manifest gave the current row.
        newer = any(
            moment is not None and moment > manifest.created
            for moment in (*map(current_rows.get, keys),
                           state and state['created_utc']))
        item['outdated'] = newer
        # NOTE: as a frozen frame, a released sequence only moves is_current.
        item['released'] = bool(state and state['released']
                                and state['has_children'])
        if suid is None:
            item['action'] = 'insert attempt'
            item['current'] = not newer and current is None and check is None
        else:
            item['action'] = ('leave' if state and newer else
                              'update' if state or suid in earlier else
                              'insert')
            item['current'] = not newer and (current is None
                                             or suid == current)
            item['children'] = children_action(
                state, data, newer, suid in later_gone, suid in earlier,
                as_text(sequence.get('sha256')))
        if item['action'] in SEQUENCE_WRITES and not (
                item['action'] == 'update' and item['released']):
            # NOTE: the header, for the entries of 1.8 without metrics.
            item['pipeline'] = plan.use_pipeline(
                pipeline_identity(sequence.get('metrics'),
                                  data.cards if data else None,
                                  polarimetry=True), sequence)
        if item['children'] == 'kept (in a release)':
            plan.note(f'sequence {suid} is in a release and is listed with '
                      'another sha256: kept as released')
        if current and current != suid:
            if sequence.get('status') != 'failed':
                plan.note(f'{where}: status {sequence.get("status")} but the '
                          'current product is another one')
            if current not in states and current not in earlier | listed:
                plan.note(f'{where}: the current product {current} was never '
                          'loaded')
        if data and data.missing:
            plan.issues['missing_pol_columns'].append(
                {'uuid': suid, 'path': item['path'], 'columns': data.missing})
    map_pol_frames(plan, db)


def plan_old_stamp(plan, item, entry, check):
    """
    A replaced stamp: the entry has its product's uuid and the file name tells
    which of the two it is. Only its state and place change.
    """
    name, row = item['name'], item['row']
    if row is not None and name not in {
            os.path.basename(row[f'{stamp}_path'])
            for stamp in STAMPS if row[f'{stamp}_path']}:
        item['effect'] = f'no stored stamp {name}: ignored'
        return
    effect = [f'{name}: stamp_file_state -> {item["state"]}']
    if check:
        if not check[1]:
            plan.stamp_checks['verified'] += 1
            item['moved_to'] = str(check[0])
            effect.append(f'path -> {entry["moved_to"]}')
        else:
            stale = plan.bad_stamp(item['uuid'], name, entry.get('moved_to'),
                                   check[1])
            effect.append('path kept (stale entry)' if stale
                          else 'path kept (bad stamp)')
    if row and row['frozen']:
        effect.append('(frozen row)')
        if item['state'] == 'deleted':
            plan.issues['pinned_deleted'].append(
                f'pinned file deleted: stamp {item["uuid"]} '
                f'({entry["path"]})')
    item['effect'] = ', '.join(effect)


def plan_superseded(plan, checks, db, earlier):
    entries = plan.manifest.entries('superseded')
    wanted = defaultdict(set)
    for entry in entries:
        kind, old = entry.get('kind'), as_uuid(entry.get('uuid'))
        if kind in KIND_TABLES and old:
            wanted[kind].add(old)
    rows = {kind: db.rows_by_uuid(kind, uuids)
            for kind, uuids in wanted.items()}
    released = db.released_catalogs(wanted.get('catalog', set()))
    released_sequences = db.released_sequences(wanted.get('sequence', set()))
    problems = db.raw_problems(
        {row['rawpath'] for row in rows.get('product', {}).values()})
    for i, entry in enumerate(entries):
        kind, old = entry.get('kind'), as_uuid(entry.get('uuid'))
        state = entry.get('file_state')
        if kind not in KIND_TABLES or old is None:
            plan.issues['bad_entries'].append(
                {'where': f'superseded[{i}] {entry.get("path")}',
                 'problem': 'no valid uuid or kind'})
            continue
        path = entry.get('path')
        name = os.path.basename(path) if isinstance(path, str) else None
        if kind == 'stamp' and not name:
            plan.issues['bad_entries'].append(
                {'where': f'superseded[{i}] stamp {old}',
                 'problem': 'no "path"'})
            continue
        if state not in FILE_STATES:
            plan.note(f'superseded {kind} {old}: unknown file_state {state!r} '
                      '(stored as given)')
        if state != 'superseded' and entry.get('moved_to'):
            plan.note(f'superseded {kind} {old}: moved_to is ignored with '
                      f'file_state {state!r}')
        row = rows[kind].get(old)
        check = checks.get(('superseded', i, 'superseded'))
        item = {'uuid': old, 'kind': kind, 'state': state, 'row': row,
                'moved_to': None, 'name': name,
                'sha256': as_text(entry.get('sha256'))}
        plan.superseded.append(item)
        if row is None and old not in earlier:
            item['effect'] = 'not in the database: ignored'
            if check and check[1]:
                plan.note(f'superseded {kind} {old} (not loaded): '
                          f'{check[1]} at {entry.get("moved_to")}')
            continue
        if kind == 'stamp':
            plan_old_stamp(plan, item, entry, check)
            continue
        effect = ['is_current -> false', f'file_state -> {state}']
        if check:
            rawpath = (row or {}).get('rawpath')
            if not check[1]:
                effect.append(f'path -> {entry["moved_to"]}')
                item['moved_to'] = str(check[0])
            else:
                stale = plan.failed_check(
                    check, kind,
                    'frame' if kind in ('product', 'catalog') else kind,
                    entry, rawpath,
                    problems.get(rawpath) in RAW_PROBLEM_BAD)
                effect.append('path kept (stale entry)' if stale
                              else 'path kept (bad file)')
        if kind == 'catalog':
            # NOTE: whatever the file_state: only a release or a frozen row
            # keeps the sources of a superseded catalogue.
            item['drop_sources'] = False
            if old in released:
                effect.append('sources kept (in a release)')
            elif row and row.get('frozen'):
                effect.append('sources kept (frozen)')
            elif row is None or row['sources_loaded']:
                item['drop_sources'] = True
                effect.append('delete its sources')
        pinned = bool(row and row.get('frozen'))
        if kind == 'sequence':
            # NOTE: no frozen column: release membership is the guard.
            pinned = old in released_sequences
            item['drop_children'] = not pinned
            effect.append('rows kept (in a release)' if pinned
                          else 'delete its polarimetry rows')
        elif pinned:
            effect.append('(frozen row)')
        if pinned and state == 'deleted':
            plan.issues['pinned_deleted'].append(
                f'pinned file deleted: {kind} {old} ({entry.get("path")})')
        item['effect'] = ', '.join(effect)


def plan_requests(plan):
    """
    The processed_reproc rows of the bad derivatives (design section 5, "Bad
    files"). A frame whose raw row is unknown gets none: robo43 would skip it.
    """
    manifest = plan.manifest
    frames = {item['rawpath']: item for item in plan.frames}
    old = {item['uuid']: item['row'] for item in plan.superseded
           if item['kind'] != 'stamp'}
    instrumes = {
        as_uuid(entry.get('uuid')): entry.get('instrume')
        for entry in (*manifest.entries('masters'),
                      *manifest.entries('sequences'))}
    for bad in plan.issues.get('bad_files', []):
        kind, uid = bad['request'], as_uuid(bad['uuid'])
        if kind is None:
            continue
        if kind == 'sequence' and uid is None:
            bad.update(request=None, not_requested=NO_UUID_REQUEST)
            continue
        raw_id = rawpath = None
        if kind == 'frame':
            frame, row = frames.get(bad['rawpath']), old.get(uid) or {}
            if frame and frame['raw_id'] is not None:
                raw_id, rawpath = frame['raw_id'], frame['raw_path']
                instrume = frame['instrume']
            elif row.get('raw_id') is not None:
                raw_id, rawpath = row['raw_id'], row['rawpath']
                instrume = row.get('instrume')
            else:
                bad.update(request=None, not_requested=UNMAPPED_REQUEST)
                continue
        else:
            instrume = instrumes.get(uid) or manifest.data.get('instrume')
        plan.requests.append({
            'kind': kind, 'rawpath': rawpath, 'raw_id': raw_id,
            'uuid': as_db_uuid(uid), 'night': manifest.night,
            'instrume': as_text(instrume),
            'reason': clean_text(f'{bad["kind"]}: {bad["problem"]}')})


def verified_frame_files(plan, checks, item):
    """(product, catalogue): whether a frame of the manifest delivers them."""
    # NOTE: no path: the whole entry is skipped as stale.
    if 'path' not in item:
        return False, False
    found = []
    for kind in ('product', 'catalog'):
        check = checks.get(('frames', item['index'], kind))
        found.append(bool(check) and not check[1])
    if any(c['item'] is item and c['action'] == 'skip (bad entry)'
           for c in plan.catalogs):
        found[1] = False
    return tuple(found)


def raw_stays_bad(manifest, db, raw_path):
    """
    Whether raw_problem holds the frame as suspect or corrupted once this
    manifest, which lists it as unreadable, is loaded (see
    write_raw_problems).
    """
    if db.raw_problems({raw_path}).get(raw_path) != 'cleared':
        return True
    checked = db.raw_checks({raw_path}).get(raw_path)
    return checked is None or checked < manifest.created


def close_frame(plan, checks, db, request, uid, replaced):
    """(status, why) of a frame request, or None when it stays pending."""
    # NOTE: the reason starts with the kind of the bad file (plan_requests).
    catalogue = str(request['reason']).startswith('catalog:')
    for item in plan.frames:
        same = (request['rawpath'] in (item['rawpath'], item['raw_path'])
                or (request['raw_id'] is not None
                    and item['raw_id'] == request['raw_id']))
        if not same or item['action'] == 'skip (bad entry)':
            continue
        product, catalog = verified_frame_files(plan, checks, item)
        if catalog if catalogue else product:
            return 'done', 'delivered'
        if (catalogue and product and not item['frame'].get('catalog')
                and uid in replaced):
            return ('cancelled', 'cancelled: the catalogue was replaced and '
                                 'the frame has none now')
        if (item['unreadable'] and not item['outdated']
                and raw_stays_bad(plan.manifest, db, item['raw_path'])):
            return 'cancelled', CANCEL_UNREADABLE
    return None


def close_master(plan, uid, replaced):
    """(status, why) of a master request, or None when it stays pending."""
    # NOTE: only a verified file has a file_state (see file_of).
    verified = {item['uuid'] for item in plan.masters if item['file_state']}
    if uid in verified:
        return 'done', 'delivered again'
    kind, by = replaced.get(uid, (None, None))
    if kind != 'master' or by is None:
        return None
    if by in verified:
        return 'done', f'replaced by {by}'
    if any(request['kind'] == 'master' and str(request['uuid']) == by
           for request in plan.requests):
        return ('cancelled', f'cancelled: replaced by {by}, which has a '
                             'request of its own')
    return None


def close_sequence(plan, request, uid, replaced, names):
    """(status, why) of a sequence request, or None when it stays pending."""
    delivered = [item for item in plan.sequences
                 if item['uuid'] and item['data'] is not None]
    if any(item['uuid'] == uid for item in delivered):
        return 'done', 'delivered again'
    night, name = names.get(uid, (None, None))
    same_night = night == plan.manifest.night
    if name and same_night and any(i['name'] == name for i in delivered):
        return 'done', 'a product of its name was delivered'
    kind, by = replaced.get(uid, (None, None))
    if kind != 'sequence':
        return None
    if by is not None:
        if any(item['uuid'] == by for item in delivered):
            return 'done', f'replaced by {by}'
        if any(new['kind'] == 'sequence' and str(new['uuid']) == by
               for new in plan.requests):
            return ('cancelled', f'cancelled: replaced by {by}, which has a '
                                 'request of its own')
        return None
    if name and any(item['name'] == name for item in plan.sequences):
        return None
    return 'cancelled', 'cancelled: replaced without a successor'


def plan_closing(plan, checks, db, closed=frozenset()):
    """
    The pending reprocessing requests that the manifest settles (design section
    5, "Reprocessing requests"): `done` when it delivers a verified file for
    the frame, master or sequence, `cancelled` when there is nothing left to do
    again. Only a manifest written after the one that raised a request settles
    it. `closed` are the ids that earlier manifests of a dry run would settle.
    """
    manifest = plan.manifest
    pending = [
        request for request in db.pending_requests()
        if request['id'] not in closed
        and str(request['manifest_uuid']) != manifest.uuid
        and (request['created_utc'] is None
             or manifest.created >= request['created_utc'])]
    if not pending:
        return
    # {replaced uuid: (kind, the uuid that replaced it or None)}
    replaced = {
        as_uuid(entry.get('uuid')): (entry.get('kind'),
                                     as_uuid(entry.get('superseded_by')))
        for entry in manifest.entries('superseded')
        if entry.get('kind') != 'stamp'}
    names = db.sequence_names({
        str(request['uuid']) for request in pending
        if request['kind'] == 'sequence' and request['uuid']})
    for request in pending:
        uid = str(request['uuid']) if request['uuid'] else None
        if request['kind'] == 'frame':
            found = close_frame(plan, checks, db, request, uid, replaced)
        elif request['kind'] == 'master':
            found = close_master(plan, uid, replaced)
        else:
            found = close_sequence(plan, request, uid, replaced, names)
        if found:
            plan.closing.append({
                **{key: request[key]
                   for key in ('id', 'kind', 'rawpath', 'uuid', 'night')},
                'status': found[0], 'why': found[1]})


def build_plan(manifest, schema, checks, db, later=(), earlier=frozenset(),
               headers=None, seen=frozenset(), closed=frozenset()):
    """
    The Plan of one manifest. `later` are the manifests of the night written
    after it, `earlier` the uuids of those that would be loaded before it,
    `headers` what read_headers found in the products, `seen` the pipeline
    identities those earlier manifests would add and `closed` the ids of the
    requests they would settle.
    """
    plan = Plan(manifest, schema, newest=not later, absent=set(db.absent))
    later_gone = superseded_uuids(later)
    # NOTE: masters first: frames are told when theirs is a bad file.
    plan_masters(plan, checks, db, earlier, later_gone)
    plan_frames(plan, checks, db, later_gone, earlier, headers or {})
    plan_sequences(plan, checks, db, earlier, later_gone)
    plan_superseded(plan, checks, db, earlier)
    plan_requests(plan)
    plan_closing(plan, checks, db, closed)
    if plan.pipelines:
        plan.known_pipelines = set(db.pipelines()) | set(seen)
    for entry in manifest.entries('refused'):
        plan.issues['refused'].append(entry)
    for warning in manifest.entries('warnings'):
        plan.issues['manifest_warnings'].append(str(warning))
    return plan


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def _tally(values):
    counts = Counter(values)
    listed = ', '.join(f'{key} {counts[key]}' for key in sorted(counts))
    return listed or 'none'


def _bad_raw_line(item):
    known = f', {item["known"]} in raw_problem' if item['known'] else ''
    return f'{item["rawfile"]} ({item["rawpath"]}): {item["reason"]}{known}'


def _bad_file_line(item):
    request = (f'request reprocessing ({item["request"]})' if item['request']
               else item.get('not_requested') or 'no reprocessing request')
    return (f'[{item["category"]}] {item["kind"]} {item["uuid"]}: '
            f'{item["problem"]}: {item["path"]} -> {request}')


def _refused_line(item):
    lost = item.get('lost')
    lost = ', '.join(map(str, lost)) if isinstance(lost, list) else str(lost)
    current = item.get('current_product_uuid')
    return (f'{item.get("rawfile") or item.get("sequence")}: lost the {lost}'
            + (f'; {current} stays current' if current else ''))


REPORT_SECTIONS = (
    ('bad_raw', 'Bad raw frames (to be marked suspect in raw_problem)',
     _bad_raw_line),
    ('bad_files', 'Bad files', _bad_file_line),
    ('stale', 'Stale entries skipped (older manifest)',
     lambda i: f'{i["kind"]} {i["uuid"]}: {i["problem"]}: {i["path"]}'),
    ('bad_entries', 'Bad entries', lambda i: f'{i["where"]}: {i["problem"]}'),
    ('bad_stamps', 'Bad stamps (no request; report to robo43)',
     lambda i: f'{i["uuid"]} {i["stamp"]}: {i["problem"]}: {i["path"]}'),
    ('unmapped', 'Unmapped frames (raw_id NULL)',
     lambda i: f'{i["rawfile"]} ({i["rawpath"]}): {i["why"]}'),
    ('missing_columns', 'Catalogues lacking columns (stored NULL)',
     lambda i: f'{i["uuid"]}: {", ".join(i["columns"])}'),
    ('unmapped_polframes', 'Unmapped polarimetry frames (raw_id NULL)',
     lambda i: f'{i["uuid"]}: {", ".join(i["rawfiles"])}'),
    ('missing_pol_columns', 'Sequences lacking columns (stored NULL)',
     lambda i: f'{i["uuid"]}: {", ".join(i["columns"])}'),
    ('refused', 'Refused by robo43 (nothing changes)', _refused_line),
    ('manifest_warnings', 'Manifest warnings', str),
    ('pinned_deleted', 'Pinned files deleted', str),
    ('notes', 'Notes', str),
)
# Sections that are only shown when they have something.
RARE_SECTIONS = ('bad_stamps', 'missing_columns', 'unmapped_polframes',
                 'missing_pol_columns', 'pinned_deleted')


def _children_text(counts):
    return ', '.join(f'{counts.get(name, 0)} {name.lower()}'
                     for name in CHILD_TABLES)


def _sequence_line(item):
    label = item['uuid'] or f'attempt {item["object"]} {item["filter"]}'
    if item['children'] is None:
        return f'{label} [{item["action"]}]'
    rows = (f': {_children_text(item["data"].counts)}' if item['data']
            else '')
    return f'{label} [{item["action"]}; rows: {item["children"]}]{rows}'


def _closing_line(item):
    what = item['rawpath'] if item['kind'] == 'frame' else item['uuid']
    return (f'{item["id"]} ({item["kind"]}, night {item["night"]}) {what}: '
            f'{item["status"]}: {item["why"]}')


def report_lines(plan):
    """The dry-run report of one manifest."""
    manifest, data = plan.manifest, plan.manifest.data
    mapped = Counter(item['mapped'] for item in plan.frames)
    sources = sum(c['sources'] for c in plan.catalogs
                  if c['action'] == 'load' and isinstance(c['sources'], int))
    children = Counter()
    for item in plan.sequences:
        if item['children'] == 'load':
            children.update(item['data'].counts)
    lines = [
        f'Manifest {manifest.path}',
        f'  uuid {manifest.uuid}, night {manifest.night}, schema '
        f'{plan.schema}, created {data["created_utc"]}',
        f'  instrume {data.get("instrume")}, frozen '
        f'{json.dumps(data.get("frozen"))}, '
        + ('newest manifest of the night' if plan.newest
           else 'an older manifest of the night'),
    ]
    if plan.absent:
        lines.append(f'  {len(plan.absent)} processed tables are absent '
                     '(--create-tables): compared with an empty database')
    lines += [
        f'Masters: {len(plan.masters)} '
        f'({_tally(m["action"] for m in plan.masters)})',
        f'Frames: {len(plan.frames)} '
        f'({_tally(f["status"] for f in plan.frames)})',
        f'  rows: {_tally(f["action"] for f in plan.frames)}; '
        f'{sum(f["current"] for f in plan.frames)} would be current',
        f'  raw: {mapped["raw_path"]} by raw_path, {mapped["night"]} by '
        f'night, {mapped[None]} unmapped',
        f'Catalogues: {len(plan.catalogs)} '
        f'({_tally(c["action"] for c in plan.catalogs)}); '
        f'{sources} sources to load',
        *(f'  {c["uuid"]} [{c["action"]}]: {c["sources"]} sources'
          for c in plan.catalogs),
        f'Sequences: {len(plan.sequences)} '
        f'({_tally(s["action"] for s in plan.sequences)}); to load: '
        f'{_children_text(children)}',
        *(f'  {_sequence_line(s)}' for s in plan.sequences),
        f'Pipeline versions: {len(plan.pipelines)} used, '
        f'{len(plan.new_pipelines())} to add',
        *(f'  add {pipeline_label(i)}' for i in plan.new_pipelines()),
        f'Stamp files: {_tally(plan.stamp_checks.elements())}',
        f'Superseded: {len(plan.superseded)}',
    ]
    lines += [f'  {s["kind"]} {s["uuid"]} [{s["state"]}]: {s["effect"]}'
              for s in plan.superseded]
    if plan.closing:
        lines.append(f'Pending requests it would close: {len(plan.closing)}')
        lines += [f'  {_closing_line(item)}' for item in plan.closing]
    for key, title, line in REPORT_SECTIONS:
        items = plan.issues.get(key, [])
        if not items and key in RARE_SECTIONS:
            continue
        lines.append(f'{title}: {len(items)}')
        lines += [f'  {line(item)}' for item in items]
    count = sum(len(items) for items in plan.issues.values())
    lines.append(f'Dry run: would load as "loaded" with {count} issues. '
                 'Nothing was written.')
    return lines


def already_loaded(db, manifest):
    """
    True when this manifest is loaded; ManifestError when another one with its
    uuid is.
    """
    record = db.load_record(manifest.uuid)
    if not record or record['status'] != 'loaded':
        return False
    if record['manifest_sha256'] != manifest.sha256:
        raise ManifestError('this manifest_uuid is already loaded with '
                            'another sha256')
    return True


def dry_run(target, schema, allow_test, config):
    """
    Say what loading `target` (a manifest or a night directory) would do, and
    return the exit status.
    """
    target = Path(target)
    status, manifests = 0, []

    def rejected(path, error):
        print(f'Rejected: {path}: {error}')
        return 1

    if target.is_dir():
        if not (target / MANIFEST_NAME).is_file():
            print(f'{target}: no {MANIFEST_NAME} (a run is in progress): '
                  'skipped.')
            return 0
        manifests, broken = night_manifests(Path(os.path.abspath(target)))
        for path, error in broken.items():
            status = rejected(path, error)
    elif target.is_file():
        try:
            manifests = [read_manifest(target)]
        except ManifestError as e:
            return rejected(target, e)
    else:
        raise UsageError(f'{target} does not exist')

    engine, earlier, seen, closed = None, set(), set(), set()
    try:
        for manifest in manifests:
            try:
                chosen = resolve_schema(manifest, schema, config)
                check_delivery(manifest, chosen, allow_test)
                engine = engine or make_engine()
                with read_only(engine, chosen) as db:
                    loaded = already_loaded(db, manifest)
                if loaded:
                    print(f'{manifest.path}: already loaded: nothing to do.')
                    continue
                # NOTE: files are read outside the transaction.
                later = later_manifests(manifest)
                checks = verify_files(manifest)
                headers = read_headers(manifest, checks)
                with read_only(engine, chosen) as db:
                    plan = build_plan(manifest, chosen, checks, db, later,
                                      frozenset(earlier), headers,
                                      frozenset(seen), frozenset(closed))
            except ManifestError as e:
                status = rejected(manifest.path, e)
                continue
            print('\n'.join(report_lines(plan)))
            earlier |= listed_uuids(manifest)
            seen |= set(plan.pipelines)
            closed |= {item['id'] for item in plan.closing}
    finally:
        if engine is not None:
            engine.dispose()
    return status


# ---------------------------------------------------------------------------
# Writer
# ---------------------------------------------------------------------------

def loader_version():
    try:
        return version('lnapgdb')
    except PackageNotFoundError:
        return 'unknown'


def describe_error(error):
    """The text of an error that is safe to show and to store."""
    if isinstance(error, (SQLAlchemyError, psycopg2.Error)):
        # NOTE: not the whole message, which can name the server and the user.
        # The server's own primary message (absent on connection errors) is
        # safe.
        # COPY raises the errors of psycopg2 itself.
        diag = getattr(getattr(error, 'orig', error), 'diag', None)
        detail = getattr(diag, 'message_primary', None)
        return type(error).__name__ + (f': {detail}' if detail else '')
    return f'{type(error).__name__}: {error}'


def require_tables(db):
    if db.absent:
        raise UsageError(f'{len(db.absent)} processed tables of {db.schema} '
                         f'are absent (--create-tables -s {db.schema})')


def lock_night(conn, schema, night):
    """Held to the end of the transaction: one writer per schema and night."""
    conn.execute(
        text('SELECT pg_advisory_xact_lock(hashtext(:schema), :night)'),
        {'schema': schema, 'night': int(night.strftime('%Y%m%d'))})


def upsert_load(conn, load, values):
    """Write a processed_load row; a `loaded` one is never overwritten."""
    statement = insert(load).values(**values)
    conn.execute(statement.on_conflict_do_update(
        index_elements=['manifest_uuid'],
        set_={name: statement.excluded[name]
              for name in values if name != 'manifest_uuid'},
        where=load.c.status != 'loaded'))


def load_values(manifest, issues):
    """The processed_load row of a manifest that loads."""
    data = manifest.data
    delivery = data.get('delivery')
    delivery = delivery if isinstance(delivery, dict) else {}
    frozen = data.get('frozen')
    return {
        'manifest_uuid': uuid.UUID(manifest.uuid), 'night': manifest.night,
        'loaded_at': datetime.now(timezone.utc), 'status': 'loaded',
        'frozen': frozen if isinstance(frozen, bool) else None,
        'delivery_tag': as_text(delivery.get('tag')),
        'staging_dir': as_text(delivery.get('staging_dir')),
        'manifest_schema': data.get('schema'),
        'manifest_path': str(manifest.path),
        'manifest_sha256': manifest.sha256, 'created_utc': manifest.created,
        'outdir': as_text(data.get('outdir')),
        'instrume': as_text(data.get('instrume')),
        'telescop': as_text(data.get('telescop')),
        'pipeline': json_value(data.get('pipeline')),
        'run': json_value(data.get('run')),
        # NOTE: what the manifest lists; n_sources is what was copied.
        'n_frames': len(manifest.entries('frames')),
        'n_masters': len(manifest.entries('masters')),
        'n_sequences': len(manifest.entries('sequences')),
        'n_sources': 0, 'error': None,
        'issues': json_value(dict(issues)),
        'loader_version': loader_version()}


def salvage(path):
    """(data, sha256) of a manifest file that is at least a JSON object."""
    try:
        content = path.read_bytes()
        data = json.loads(content)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    return data, hashlib.sha256(content).hexdigest()


def schema_of(data, schema, config):
    """The allowed schema of a rejected manifest, or None."""
    source = data.get('source_schema')
    if source and schema and source != schema:
        return None
    chosen = source or schema
    if isinstance(chosen, str) and schema_allowed(chosen, config):
        return chosen
    return None


def record_rejected(engine, schema, path, data, sha256, error):
    """
    Upsert the `rejected` row of a manifest in a transaction of its own. A
    manifest without a readable uuid or night gets none.
    """
    manifest_uuid = as_db_uuid(data.get('manifest_uuid'))
    night = (as_night(data.get('night'))
             or as_night(night_dir_of(path).name))
    if manifest_uuid is None or night is None:
        return
    warnings = data.get('warnings')
    issues = ({'manifest_warnings': [str(w) for w in warnings]}
              if isinstance(warnings, list) and warnings else None)
    values = {
        'manifest_uuid': manifest_uuid, 'night': night,
        'loaded_at': datetime.now(timezone.utc), 'status': 'rejected',
        'manifest_path': str(path), 'manifest_sha256': sha256,
        'created_utc': column_value(DateTime(), data.get('created_utc')),
        'instrume': as_text(data.get('instrume')),
        'error': clean_text(error), 'issues': json_value(issues),
        'loader_version': loader_version()}
    try:
        with engine.begin() as conn:
            upsert_load(conn, build_processed(schema).processed_load, values)
    except Exception as e:  # NOTE: the first error is the one to report
        print(f'  the rejection could not be recorded: {describe_error(e)}')


def write_pipelines(conn, db, plan):
    """
    The processed_pipeline rows of the plan, added when new; fills
    plan.pipeline_ids. A row keeps the manifest that brought it.
    """
    if not plan.pipelines:
        return
    table = db.tables['processed_pipeline']
    rows = db.pipelines()
    plan.known_pipelines = set(rows)
    new = plan.new_pipelines()
    if new:
        now = datetime.now(timezone.utc)
        # NOTE: in a fixed order, so that two loaders cannot deadlock. Another
        # one may add a row meanwhile: this waits for it and takes it.
        conn.execute(insert(table).on_conflict_do_nothing(), [
            {**dict(zip(PIPELINE_CARDS, identity)),
             **plan.pipelines[identity],
             'first_manifest_uuid': uuid.UUID(plan.manifest.uuid),
             'first_seen_at': now} for identity in new])
        rows = db.pipelines()
    for identity, snapshots in plan.pipelines.items():
        row = rows[identity]
        plan.pipeline_ids[identity] = row['pipeline_id']
        # NOTE: a row made without a snapshot path gets the first one seen.
        missing = {column: func.coalesce(table.c[column], value)
                   for column, value in snapshots.items()
                   if value and not row[column]}
        if missing:
            conn.execute(update(table)
                         .where(table.c.pipeline_id == row['pipeline_id'])
                         .values(**missing))


def write_masters(conn, tables, plan):
    master = tables['processed_master']
    inputs = tables['processed_master_input']
    manifest = plan.manifest
    for item in plan.masters:
        if item['action'] == 'skip (stale)':
            continue
        entry = item['entry']
        values = {name: column_value(master.c[name].type, entry.get(name))
                  for name in MASTER_COLUMNS}
        nights = entry.get('source_nights')
        nights = map(as_night, nights) if isinstance(nights, list) else ()
        master_uuid = uuid.UUID(item['uuid'])
        values.update(
            uuid=master_uuid, cal_type=entry['cal_type'], path=item['path'],
            sha256=as_text(entry.get('sha256')), file_state=item['file_state'],
            instrume=(values['instrume']
                      or as_text(manifest.data.get('instrume'))),
            night=as_night(entry.get('night')) or manifest.night,
            source_nights=[night for night in nights if night],
            is_current=item['current'],
            manifest_uuid=uuid.UUID(manifest.uuid),
            pipeline_id=plan.pipeline_ids.get(item['pipeline']))
        statement = insert(master).values(**values)
        # NOTE: the first row is kept; only a file that was bad then is healed.
        conn.execute(statement.on_conflict_do_update(
            index_elements=['uuid'],
            set_={'path': statement.excluded.path,
                  'file_state': statement.excluded.file_state},
            where=and_(master.c.file_state.is_(None),
                       statement.excluded.file_state.isnot(None))))
        if item['inputs']:
            conn.execute(insert(inputs).on_conflict_do_nothing(), [
                {'master_uuid': master_uuid, 'rawfile': clean_text(rawfile),
                 'accepted': accepted}
                for rawfile, accepted in item['inputs']])


def frame_values(table, manifest, item):
    """The processed_table row of one planned frame."""
    frame = item['frame']
    product = frame.get('product') or {}
    metrics = frame.get('metrics') or {}
    masters = frame.get('masters') or {}
    stages = frame.get('stages')
    stages = stages if isinstance(stages, dict) else {}
    values = {name: column_value(table.c[name].type, metrics.get(card))
              for name, card in FRAME_CARDS.items()}
    if values['nbadcol'] is None:
        values['nbadcol'] = column_value(table.c.nbadcol.type,
                                         item['header'].get('NBADCOL'))
    values.update(
        raw_id=item['raw_id'], instrume=clean_text(item['instrume']),
        night=manifest.night, rawfile=frame['rawfile'],
        rawpath=frame['rawpath'], instmode=as_text(frame.get('instmode')),
        produuid=as_db_uuid(product.get('uuid')),
        supersedes=as_db_uuid(product.get('supersedes')),
        manifest_uuid=uuid.UUID(manifest.uuid),
        manifest_created=manifest.created,
        config_hash=item['config_hash'],
        proc_status=PROC_STATUS[frame['status']], failflag=frame['failflag'],
        is_current=item['current'], error=as_text(frame.get('error')),
        product_path=item['path'],
        checksum_sha256=as_text(product.get('sha256')),
        file_state=item['file_state'],
        config_snapshot=as_text(product.get('config')),
        profile_snapshot=as_text(product.get('profile')),
        metrics=json_value(frame.get('metrics')))
    for stage in ('reduce', 'astrometry', 'photometry'):
        values[f'stage_{stage}'] = as_text(stages.get(stage))
    for kind in MASTER_KINDS:
        values[f'{kind}_uuid'] = as_db_uuid(masters.get(kind))
    return values


def frame_row_id(conn, table, item):
    """
    The id of the loaded row of the product of an attempt: the one that may
    change, else the frozen one of the listed file.
    """
    product = item['frame'].get('product') or {}
    return conn.execute(
        select(table.c.id)
        .where(table.c.rawpath == item['rawpath'],
               table.c.produuid == as_db_uuid(product.get('uuid')))
        .order_by(table.c.frozen,
                  table.c.checksum_sha256.is_distinct_from(
                      as_text(product.get('sha256'))),
                  table.c.id.desc())
        .limit(1)).scalar()


def write_frames(conn, tables, plan):
    """The frame rows (design section 5, "is_current and supersede")."""
    table = tables['processed_table']
    for item in plan.frames:
        if item['action'] not in ('insert', 'update', 'unchanged'):
            continue
        values = frame_values(table, plan.manifest, item)
        values['pipeline_id'] = plan.pipeline_ids.get(item.get('pipeline'))
        # NOTE: without stamps in the entry these columns stay as they are.
        values.update(item['stamps'])
        same_frame = table.c.rawpath == values['rawpath']
        same_product = table.c.produuid == values['produuid']
        if item['current']:
            # NOTE: first, as a frame has one current row.
            conn.execute(update(table).where(same_frame, table.c.is_current)
                         .values(is_current=False))
        if item['action'] == 'insert':
            item['frame_id'] = conn.execute(
                table.insert().values(**values).returning(table.c.id)
            ).scalar_one()
        elif item['action'] == 'update':
            for name in ('raw_id', 'nbadcol', 'pipeline_id'):
                values[name] = func.coalesce(values[name], table.c[name])
            item['frame_id'] = conn.execute(
                update(table)
                .where(same_frame, same_product, ~table.c.frozen)
                .values(**values).returning(table.c.id)).scalar_one()
        elif item['current']:
            # NOTE: unchanged, a frozen row: only is_current may move.
            conn.execute(update(table)
                         .where(table.c.id == frame_row_id(conn, table, item))
                         .values(is_current=True))

    # NOTE: the rows left as they are still take their catalogue.
    for item in plan.frames:
        if item['action'] not in ('unchanged', 'leave'):
            continue
        item['frame_id'] = frame_row_id(conn, table, item)


# ---------------------------------------------------------------------------
# Catalogues and sources
# ---------------------------------------------------------------------------

def source_tablespace(config):
    """The tablespace of the source partitions."""
    name = ((config.get('processed') or {}).get('source_tablespace')
            or DEFAULT_TABLESPACE)
    if not (isinstance(name, str) and re.fullmatch(r'[A-Za-z_]\w*', name)):
        raise UsageError('"processed.source_tablespace" is not a tablespace '
                         'name')
    return name


def partition_of(night):
    """(name, first day, first day after) of the partition of a night."""
    first = night.replace(day=1)
    after = (first + timedelta(days=32)).replace(day=1)
    return f'processed_source_{first:%Y%m}', first, after


def ensure_partition(engine, schema, night, tablespace):
    """
    Create the monthly partition of `night`, with its indexes in `tablespace`,
    in a short transaction of its own: the lock it takes on processed_source
    is not held during a load. Returns True when it was made.
    """
    name, first, after = partition_of(night)
    with engine.begin() as conn:
        # NOTE: no night is 0, so this is not a night lock.
        conn.execute(text('SELECT pg_advisory_xact_lock(hashtext(:schema), 0)'),
                     {'schema': schema})
        if conn.execute(text('SELECT to_regclass(:name)'),
                        {'name': f'{schema}.{name}'}).scalar() is not None:
            return False
        # NOTE: the indexes of a partition follow default_tablespace, not the
        # TABLESPACE of the table.
        conn.execute(text(f"SET LOCAL default_tablespace = '{tablespace}'"))
        conn.execute(text(
            f'CREATE TABLE {schema}.{name} PARTITION OF '
            f'{schema}.processed_source '
            f"FOR VALUES FROM ('{first}') TO ('{after}') "
            f'TABLESPACE {tablespace}'))
        revoke_objects(conn, [f'{schema}.{name}'])
    return True


def copy_csv(conn, relation, leading, names, body):
    """
    COPY the CSV lines `body`, which give the columns `names`, in one buffer.
    `leading` is {column: value} of what every row has besides.
    """
    if not body:
        return
    prefix = ''.join(f'{value},' for value in leading.values()).encode()
    buffer = io.BytesIO(
        prefix + body[:-1].replace(b'\n', b'\n' + prefix) + b'\n')
    del body
    columns = ', '.join(f'"{name}"' for name in (*leading, *names))
    cursor = conn.connection.cursor()
    try:
        cursor.copy_expert(
            f'COPY {relation} ({columns}) FROM STDIN WITH (FORMAT csv)',
            buffer)
    finally:
        cursor.close()


def copy_sources(conn, schema, cat_uuid, night, frame_id, path):
    """COPY the spooled sources of one catalogue."""
    copy_csv(conn, f'{schema}.processed_source',
             {'cat_uuid': cat_uuid, 'night': night.isoformat(),
              'frame_id': frame_id}, CSV_COLUMNS, path.read_bytes())


def drop_sources(conn, tables, cat_uuid, night):
    """Delete the sources of a catalogue; its row stays."""
    source, catalog = tables['processed_source'], tables['processed_catalog']
    conn.execute(source.delete().where(source.c.night == night,
                                       source.c.cat_uuid == cat_uuid))
    conn.execute(update(catalog).where(catalog.c.cat_uuid == cat_uuid)
                 .values(sources_loaded=False))


def retire_catalogs(conn, db, frame_id, produuid, keep):
    """
    Before the catalogue `keep` becomes current: the other catalogues of its
    product are current no more, and lose their sources unless they are frozen
    or in a release.
    """
    catalog = db.tables['processed_catalog']
    product = db.tables['processed_table']
    same = catalog.c.frame_id == frame_id
    if produuid is not None:
        same = or_(same, catalog.c.frame_id.in_(
            select(product.c.id).where(product.c.produuid == produuid)))
    old = db._rows(
        select(catalog.c.cat_uuid, catalog.c.night, catalog.c.frozen)
        .where(same, catalog.c.cat_uuid != keep,
               or_(catalog.c.is_current, catalog.c.sources_loaded)))
    released = db.released_catalogs({str(row['cat_uuid']) for row in old})
    for row in old:
        conn.execute(update(catalog)
                     .where(catalog.c.cat_uuid == row['cat_uuid'])
                     .values(is_current=False))
        if not (row['frozen'] or str(row['cat_uuid']) in released):
            drop_sources(conn, db.tables, row['cat_uuid'], row['night'])


def catalog_values(table, cards):
    """The processed_catalog columns that come from the header."""
    values = {name: column_value(table.c[name].type, cards.get(card))
              for name, card in CATALOG_CARDS.items()}
    for name, series in CATALOG_SERIES.items():
        element = table.c[name].type.item_type
        items = [column_value(element, cards.get(card)) for card in series]
        absent = all(item is None for item in items)
        values[name] = None if absent else items
    return values


def write_catalogs(conn, db, plan):
    """
    The catalogue rows and their sources (design section 5); returns the
    number of sources copied.
    """
    catalog = db.tables['processed_catalog']
    night, copied = plan.manifest.night, 0
    for entry in plan.catalogs:
        frame = entry['item']
        data = entry['data']
        if entry['action'] not in CATALOG_WRITES or data is None:
            continue
        cat_uuid = uuid.UUID(entry['uuid'])
        produuid = as_db_uuid((frame['frame'].get('product') or {}).get('uuid'))
        loads = entry['action'] == 'load'
        same = catalog.c.cat_uuid == cat_uuid
        known = db._rows(select(catalog.c.frame_id, catalog.c.night)
                         .where(same))
        frame_id = known[0]['frame_id'] if known else frame['frame_id']
        if loads:
            retire_catalogs(conn, db, frame_id, produuid, cat_uuid)
        if not known:
            values = catalog_values(catalog, data.cards)
            values.update(
                cat_uuid=cat_uuid, frame_id=frame_id, is_current=loads,
                path=entry['path'], file_state=entry['file_state'],
                sha256=as_text(entry['entry'].get('sha256')), night=night,
                n_sources=data.n_rows, sources_loaded=False,
                ra_cen=data.ra_cen, dec_cen=data.dec_cen,
                cards=json_value(data.cards),
                pipeline_id=plan.pipeline_ids.get(entry.get('pipeline')))
            conn.execute(catalog.insert().values(**values))
        if not loads:
            continue
        if data.csv is None:
            raise RuntimeError(f'the sources of catalogue {cat_uuid} were not '
                               'spooled')
        sources_night = known[0]['night'] if known else night
        drop_sources(conn, db.tables, cat_uuid, sources_night)
        copy_sources(conn, plan.schema, cat_uuid, sources_night, frame_id,
                     data.csv)
        conn.execute(update(catalog).where(same).values(
            is_current=True, sources_loaded=True))
        copied += data.n_rows
    return copied


# ---------------------------------------------------------------------------
# Polarimetry sequences
# ---------------------------------------------------------------------------

def drop_children(conn, tables, seq_id):
    """Delete the polarimetry rows of a sequence; its row stays."""
    for name in CHILD_TABLES.values():
        table = tables[name]
        conn.execute(table.delete().where(table.c.seq_id == seq_id))


def write_children(conn, db, plan, item, seq_id):
    """Replace the polarimetry rows of a sequence."""
    drop_children(conn, db.tables, seq_id)
    data = item['data']
    if data.frames:
        conn.execute(db.tables['processed_polframe'].insert(), [
            {'seq_id': seq_id, 'raw_id': raw_id, **frame}
            for frame, raw_id in zip(data.frames, item['raw_ids'])])
    for name, (table, _) in POL_TABLES.items():
        copy_csv(conn, f'{plan.schema}.{table}', {'seq_id': seq_id},
                 COPY_COLUMNS[name], data.csv(name))


def retire_sequences(conn, db, plan, item):
    """
    Before the row of `item` is written: the attempts without a file of its
    name in earlier manifests are current no more. Attempts without a name are
    matched by sequence_identity, as is every attempt when `item` has no name:
    all repeats then, which cannot be told apart. When the product becomes
    current, neither are the other versions of its name, which lose their rows
    to the new ones unless they are in a release.
    """
    table = db.tables['processed_polseq']
    load = db.tables['processed_load']
    night, created = plan.manifest.night, plan.manifest.created
    earlier = select(load.c.manifest_uuid).where(load.c.created_utc <= created)
    identity = [table.c[n].is_not_distinct_from(item[n])
                for n in SEQUENCE_IDENTITY]
    same = and_(*identity)
    if item['name']:
        same = or_(table.c.name == item['name'],
                   and_(table.c.name.is_(None), *identity))
    conn.execute(
        update(table).where(
            table.c.night == night, table.c.is_current, table.c.uuid.is_(None),
            table.c.manifest_uuid != uuid.UUID(plan.manifest.uuid),
            table.c.manifest_uuid.in_(earlier), same)
        .values(is_current=False))
    # NOTE: an attempt replaces no product: it has no path.
    if not (item['current'] and item['name'] and item['path']):
        return
    old = db._rows(select(table.c.seq_id, table.c.uuid).where(
        table.c.night == night, table.c.name == item['name'],
        table.c.path.isnot(None),
        table.c.uuid.is_distinct_from(as_db_uuid(item['uuid'])),
        or_(table.c.is_current, table.c.manifest_uuid.in_(earlier))))
    released = db.released_sequences(
        {str(row['uuid']) for row in old if row['uuid']})
    for row in old:
        conn.execute(update(table).where(table.c.seq_id == row['seq_id'])
                     .values(is_current=False))
        if item['children'] == 'load' and str(row['uuid']) not in released:
            drop_children(conn, db.tables, row['seq_id'])


def sequence_values(table, manifest, item):
    """
    The processed_polseq row of one planned sequence. Without a verified file
    the columns of its header are left out.
    """
    entry, data = item['entry'], item['data']
    metrics = entry.get('metrics')
    metrics = metrics if isinstance(metrics, dict) else {}
    cards = data.cards if data else {}
    values = {name: column_value(table.c[name].type, entry.get(name))
              for name in SEQUENCE_COLUMNS}
    for name, card in SEQUENCE_METRICS.items():
        values[name] = column_value(table.c[name].type,
                                    metrics.get(card) or cards.get(card))
    for name, key in SEQUENCE_SNAPSHOTS.items():
        values[name] = as_text(entry.get(key))
    values.update(
        {key: item[key] for key in (*SEQUENCE_IDENTITY, 'instrume', 'name',
                                    'path', 'file_state', 'attempt_no')},
        uuid=as_db_uuid(item['uuid']),
        current_uuid=as_db_uuid(item['current_uuid']),
        is_current=item['current'],
        manifest_uuid=uuid.UUID(manifest.uuid), night=manifest.night,
        sha256=as_text(entry.get('sha256')))
    if data:
        values.update(
            {name: column_value(table.c[name].type, cards.get(card))
             for name, card in SEQUENCE_CARDS.items()},
            supersedes=as_db_uuid(cards.get('PRODSUPR')),
            cards=json_value(cards))
    return values


def write_sequences(conn, db, plan):
    """The sequence rows and their polarimetry rows."""
    table = db.tables['processed_polseq']
    for item in plan.sequences:
        if item['action'] not in SEQUENCE_WRITES:
            continue
        if not item['outdated']:
            retire_sequences(conn, db, plan, item)
        values = sequence_values(table, plan.manifest, item)
        values['pipeline_id'] = plan.pipeline_ids.get(item.get('pipeline'))
        if item['action'] == 'update':
            if item['released']:
                values = {'is_current': item['current']}
            elif item['data'] is None:
                # NOTE: a bad file does not undo what a good one gave.
                kept = (*SEQUENCE_METRICS, 'pipeline_id')
                values = {
                    name: value for name, value in values.items()
                    if name != 'sha256' and (value is not None
                                             or name not in kept)}
            statement = (update(table)
                         .where(table.c.uuid == as_db_uuid(item['uuid']))
                         .values(**values))
        else:
            statement = table.insert().values(**values)
        seq_id = conn.execute(
            statement.returning(table.c.seq_id)).scalar_one()
        if item['children'] == 'load':
            write_children(conn, db, plan, item, seq_id)
            plan.n_children.update(item['data'].counts)


def write_old_stamp(conn, table, manifest, item):
    """The new state and place of a replaced stamp, in its product's rows."""
    for stamp in STAMPS:
        column = table.c[f'{stamp}_path']
        values = {'stamp_file_state': as_text(item['state'])}
        if item['moved_to']:
            values[column.name] = item['moved_to']
        conn.execute(update(table).where(
            table.c.produuid == uuid.UUID(item['uuid']),
            func.regexp_replace(column, '^.*/', '') == item['name'],
            table.c.manifest_created <= manifest.created).values(**values))


def write_superseded(conn, tables, plan):
    """
    is_current, file_state and the new path of the replaced versions, and the
    state and path of their stamps: the only columns that may change in a
    frozen row.
    """
    for item in plan.superseded:
        if item['row'] is None:
            continue
        if item['kind'] == 'stamp':
            write_old_stamp(conn, tables['processed_table'], plan.manifest,
                            item)
            continue
        old = uuid.UUID(item['uuid'])
        values = {'is_current': False, 'file_state': as_text(item['state'])}
        if item['kind'] == 'product':
            table, path = tables['processed_table'], 'product_path'
            # NOTE: an older manifest does not touch a newer row.
            where = (table.c.produuid == old,
                     table.c.manifest_created <= plan.manifest.created)
        elif item['kind'] == 'catalog':
            table, path = tables['processed_catalog'], 'path'
            product = tables['processed_table']
            where = (table.c.cat_uuid == old, table.c.frame_id.in_(
                select(product.c.id).where(
                    product.c.manifest_created <= plan.manifest.created)))
        elif item['kind'] == 'sequence':
            table, path = tables['processed_polseq'], 'path'
            load = tables['processed_load']
            where = (table.c.uuid == old, table.c.manifest_uuid.in_(
                select(load.c.manifest_uuid).where(
                    load.c.created_utc <= plan.manifest.created)))
        else:
            table, path = tables['processed_master'], 'path'
            where = (table.c.uuid == old,)
        if item['moved_to']:
            values[path] = item['moved_to']
            if item['kind'] == 'product':
                # NOTE: a frozen row of before an in-place re-stage is of
                # another file than the one that was moved.
                other = and_(table.c.frozen, table.c.checksum_sha256
                             .is_distinct_from(item['sha256']))
                values[path] = case((other, table.c.product_path),
                                    else_=item['moved_to'])
        statement = update(table).where(*where).values(**values)
        if item['kind'] == 'sequence':
            changed = conn.execute(
                statement.returning(table.c.seq_id)).scalars().all()
            if item['drop_children']:
                for seq_id in changed:
                    drop_children(conn, tables, seq_id)
            continue
        if item['kind'] != 'catalog':
            conn.execute(statement)
            continue
        changed = conn.execute(statement.returning(
            table.c.night, table.c.frozen)).all()
        for night, frozen in changed:
            if item['drop_sources'] and not frozen:
                drop_sources(conn, tables, old, night)


def write_raw_problems(conn, tables, plan):
    """Mark the unreadable raw frames `suspect` (design section 5)."""
    problem = tables['raw_problem']
    frames = {item['rawpath']: item for item in plan.frames}
    for bad in plan.issues.get('bad_raw', []):
        item = frames[bad['rawpath']]
        if item['outdated']:
            continue
        statement = insert(problem).values(
            raw_path=item['raw_path'], raw_id=item['raw_id'],
            status='suspect', reason=bad['reason'], failflag=item['failflag'],
            detected_by='loader',
            manifest_uuid=uuid.UUID(plan.manifest.uuid),
            detected_at=datetime.now(timezone.utc))
        changed = {name: statement.excluded[name]
                   for name in ('status', 'reason', 'failflag', 'detected_by',
                                'manifest_uuid', 'detected_at')}
        changed['raw_id'] = func.coalesce(statement.excluded.raw_id,
                                          problem.c.raw_id)
        # NOTE: suspect and corrupted rows stay as they are; a cleared one is
        # suspected again, unless it was checked after this manifest.
        conn.execute(statement.on_conflict_do_update(
            index_elements=['raw_path'], set_=changed,
            where=and_(problem.c.status == 'cleared',
                       or_(problem.c.checked_at.is_(None),
                           problem.c.checked_at < plan.manifest.created))))


def write_requests(conn, tables, plan):
    """Queue the bad derivatives; one already pending is not queued again."""
    if not plan.requests:
        return
    now = datetime.now(timezone.utc)
    conn.execute(
        insert(tables['processed_reproc']).on_conflict_do_nothing(), [
            {**request, 'manifest_uuid': uuid.UUID(plan.manifest.uuid),
             'requested_at': now, 'status': 'pending'}
            for request in plan.requests])


def with_note(column, note):
    """The reason `column` with `note` added."""
    return func.concat_ws('; ', column, note)


def close_requests(conn, tables, plan):
    """Settle the requests of plan.closing that are still pending."""
    request = tables['processed_reproc']
    now = datetime.now(timezone.utc)
    # NOTE: in a fixed order, so that two loaders cannot deadlock.
    for item in sorted(plan.closing, key=lambda item: item['id']):
        values = {'status': item['status'], 'done_at': now,
                  'done_manifest': uuid.UUID(plan.manifest.uuid)}
        if item['status'] == 'cancelled':
            values['reason'] = with_note(request.c.reason, item['why'])
        conn.execute(update(request)
                     .where(request.c.id == item['id'],
                            request.c.status == 'pending')
                     .values(**values))


def resolve_raw(conn, db, night=None):
    """
    Fill the NULL raw_id of every processed table (design section 5, "Mapping
    to raw rows") and return {table: (filled, still NULL)}. raw_id is a link,
    not released content: a frozen product row without one (a raw re-sync) is
    linked again too, but only to the raw row that has its rawpath.

    With a `night` (a load) only its rows are looked at: its frames, sequences
    and requests, and the master inputs and raw problems that its manifests
    wrote. Each row belongs to one night, so the loads of two nights do not
    update the same rows.
    """
    tables, counts = db.tables, {}
    load = tables['processed_load']
    loads = select(load.c.manifest_uuid).where(load.c.night == night)

    def only(statement, condition):
        return statement if night is None else statement.where(condition)

    def fill(table, keys, rows, raw_id_of):
        changes = []
        for row in rows:
            raw_id = raw_id_of(row)
            if raw_id is not None:
                changes.append({**{f'b_{key}': row[key] for key in keys},
                                'b_raw_id': raw_id})
        if changes:
            conn.execute(
                update(table)
                .where(*(table.c[key] == bindparam(f'b_{key}')
                         for key in keys))
                .values(raw_id=bindparam('b_raw_id')), changes)
        counts[table.name] = (len(changes), len(rows) - len(changes))

    def by_file(rows):
        found = defaultdict(list)
        for row in db.raw_rows({r['rawfile'] for r in rows if r['rawfile']}):
            found[row['rawfile']].append(row)
        return found

    product = tables['processed_table']
    rows = db._rows(only(select(
        product.c.id, product.c.rawfile, product.c.rawpath,
        product.c.instrume, product.c.night, product.c.frozen)
        .where(product.c.raw_id.is_(None)),
        product.c.night == night))
    raws = by_file(rows)

    def frame_raw(row):
        raw_id, how = map_raw(row['rawfile'], row['rawpath'], row['instrume'],
                              row['night'], raws[row['rawfile']])
        return None if row['frozen'] and how != 'raw_path' else raw_id

    fill(product, ('id',), rows, frame_raw)

    used = tables['processed_master_input']
    master = tables['processed_master']
    # NOTE: by the manifest that wrote the master: its night column may name
    # another night, which would let two loads meet on the same rows.
    rows = db._rows(only(select(
        used.c.master_uuid, used.c.rawfile, master.c.instrume,
        master.c.source_nights)
        .join_from(used, master, master.c.uuid == used.c.master_uuid)
        .where(used.c.raw_id.is_(None)),
        master.c.manifest_uuid.in_(loads)))
    raws = by_file(rows)
    fill(used, ('master_uuid', 'rawfile'), rows, lambda r: map_input(
        r['rawfile'], r['instrume'], r['source_nights'], raws[r['rawfile']]))

    polframe = tables['processed_polframe']
    polseq = tables['processed_polseq']
    rows = db._rows(only(select(
        polframe.c.seq_id, polframe.c.frame, polframe.c.rawfile,
        polseq.c.instrume, polseq.c.night)
        .join_from(polframe, polseq, polseq.c.seq_id == polframe.c.seq_id)
        .where(polframe.c.raw_id.is_(None)),
        polseq.c.night == night))
    raws = by_file(rows)
    fill(polframe, ('seq_id', 'frame'), rows, lambda r: map_raw(
        r['rawfile'], None, r['instrume'], r['night'], raws[r['rawfile']])[0])

    # NOTE: these two have no FILENAME: the frame is its raw path.
    reproc = tables['processed_reproc']
    problem = tables['raw_problem']
    requests = db._rows(only(
        select(reproc.c.id, reproc.c.rawpath)
        .where(reproc.c.raw_id.is_(None), reproc.c.rawpath.isnot(None)),
        reproc.c.night == night))
    problems = db._rows(only(
        select(problem.c.raw_path).where(problem.c.raw_id.is_(None)),
        problem.c.manifest_uuid.in_(loads)))
    paths = ({r['rawpath'] for r in requests}
             | {r['raw_path'] for r in problems})
    known = {row['raw_path']: row['id'] for row in db.raw_rows_by_path(paths)}
    if paths:
        # NOTE: a frame mapped by night has another path: its row has the link.
        for row in db._rows(select(product.c.rawpath, product.c.raw_id)
                            .where(product.c.rawpath.in_(sorted(paths)),
                                   product.c.raw_id.isnot(None))):
            known.setdefault(row['rawpath'], row['raw_id'])
    fill(reproc, ('id',), requests, lambda r: known.get(r['rawpath']))
    fill(problem, ('raw_path',), problems, lambda r: known.get(r['raw_path']))
    return counts


def load_manifest(engine, manifest, schema, checks, headers, later,
                  tablespace=DEFAULT_TABLESPACE):
    """
    Load one manifest in one transaction (design section 5, "Transaction") and
    return its Plan, or None when another loader has loaded it meanwhile. A
    missing source partition is made before it.
    """
    catalogs = getattr(checks, 'catalogs', {})
    if any(data.csv for data in catalogs.values()):
        ensure_partition(engine, schema, manifest.night, tablespace)
    with engine.begin() as conn:
        lock_night(conn, schema, manifest.night)
        db = Database(conn, schema)
        require_tables(db)
        if already_loaded(db, manifest):
            return None
        plan = build_plan(manifest, schema, checks, db, later,
                          headers=headers)
        upsert_load(conn, db.tables['processed_load'],
                    load_values(manifest, plan.issues))
        # NOTE: first, as the rows below point to it.
        write_pipelines(conn, db, plan)
        write_masters(conn, db.tables, plan)
        write_frames(conn, db.tables, plan)
        plan.n_sources = write_catalogs(conn, db, plan)
        write_sequences(conn, db, plan)
        write_superseded(conn, db.tables, plan)
        write_raw_problems(conn, db.tables, plan)
        close_requests(conn, db.tables, plan)
        write_requests(conn, db.tables, plan)
        load_table = db.tables['processed_load']
        conn.execute(
            update(load_table)
            .where(load_table.c.manifest_uuid == uuid.UUID(manifest.uuid))
            .values(n_sources=plan.n_sources))
        resolve_raw(conn, db, manifest.night)
    return plan


def load_lines(plan):
    """What one load did."""
    manifest = plan.manifest
    lines = [
        f'{manifest.path}: loaded (uuid {manifest.uuid}, night '
        f'{manifest.night}, schema {plan.schema})',
        f'  masters: {_tally(m["action"] for m in plan.masters)}',
        f'  frame rows: {_tally(f["action"] for f in plan.frames)}',
        f'  superseded: {len(plan.superseded)}; reprocessing requests: '
        f'{len(plan.requests)}',
        f'  catalogues: {_tally(c["action"] for c in plan.catalogs)}; '
        f'sources loaded: {plan.n_sources}',
        f'  sequences: {_tally(s["action"] for s in plan.sequences)}; rows '
        f'loaded: {_children_text(plan.n_children)}',
        f'  pipeline versions: {len(plan.pipelines)} used, '
        f'{len(plan.new_pipelines())} added',
        f'  stamp files: {_tally(plan.stamp_checks.elements())}',
    ]
    if plan.closing:
        lines.append(f'  requests closed: {len(plan.closing)}')
        lines += [f'    {_closing_line(item)}' for item in plan.closing]
    for key, title, line in REPORT_SECTIONS:
        items = plan.issues.get(key, [])
        if items:
            lines.append(f'  {title}: {len(items)}')
            lines += [f'    {line(item)}' for item in items]
    return lines


def load_one(engine, manifest, schema, allow_test, config, tally=None):
    """
    Load one manifest and return the exit status. With a `tally` (a Counter,
    of the sweep) the outcome is counted there, and a manifest that is already
    loaded prints nothing.
    """
    chosen = None
    try:
        chosen = resolve_schema(manifest, schema, config)
        with read_only(engine, chosen) as db:
            require_tables(db)
            loaded = already_loaded(db, manifest)
        plan = None
        if not loaded:
            # NOTE: after the loaded check, so that a test manifest loaded with
            # --allow-test stays a no-op without it.
            check_delivery(manifest, chosen, allow_test)
            tablespace = source_tablespace(config)
            # NOTE: files are read outside the transaction.
            later = later_manifests(manifest)
            # NOTE: under TMPDIR, and gone when the manifest is done with.
            with tempfile.TemporaryDirectory(prefix=spool_prefix()) as dir_:
                checks = verify_files(manifest, dir_,
                                      superseded_uuids(later))
                plan = load_manifest(
                    engine, manifest, chosen, checks,
                    read_headers(manifest, checks), later, tablespace)
    except UsageError:
        raise
    except Exception as e:  # NOTE: whatever fails is recorded as a rejection
        if isinstance(e, ManifestError):
            status, message = 1, str(e)
            print(f'Rejected: {manifest.path}: {message}')
        else:
            status, message = 2, describe_error(e)
            print(f'Failed: {manifest.path}: {message}')
        chosen = chosen or schema_of(manifest.data, schema, config)
        if chosen:
            record_rejected(engine, chosen, manifest.path, manifest.data,
                            manifest.sha256, message)
        if tally is not None:
            tally['rejected' if status == 1 else 'failed'] += 1
        return status
    if plan is not None:
        print('\n'.join(load_lines(plan)))
    elif tally is None:
        print(f'{manifest.path}: already loaded: nothing to do.')
    if tally is not None:
        tally['already loaded' if plan is None else 'loaded'] += 1
    return 0


# ---------------------------------------------------------------------------
# The spool of the sources
# ---------------------------------------------------------------------------

def filesystem_type(path):
    """The type of the filesystem of `path`, or None when it is not known."""
    device = os.stat(path).st_dev
    wanted = f'{os.major(device)}:{os.minor(device)}'
    try:
        with open('/proc/self/mountinfo') as f:
            for line in f:
                fields = line.split()
                if fields[2] == wanted:
                    return fields[fields.index('-') + 1]
    except OSError:
        pass
    return None


def spool_refusal(path, stat=os.stat, fstype=filesystem_type):
    """Why `path` may not hold the spooled sources, or None."""
    if stat(path).st_dev == stat('/').st_dev:
        return 'is on the filesystem of /'
    if fstype(path) in RAM_FILESYSTEMS:
        return 'is held in memory'
    return None


def check_spool():
    """UsageError unless the temporary directory can take the spool."""
    spool = tempfile.gettempdir()
    why = spool_refusal(spool)
    if why:
        raise UsageError(f'The spool directory {spool} {why}: set TMPDIR to a '
                         'directory on a data disk. Nothing was loaded.')


def spool_prefix():
    """The name of this process's spool directories starts with this."""
    return f'load_processed_{os.getpid()}_'


def remove_spools():
    """Remove what is left of the spool directories of this process."""
    for path in Path(tempfile.gettempdir()).glob(f'{spool_prefix()}*'):
        shutil.rmtree(path, ignore_errors=True)


@contextmanager
def exit_on_signals():
    """
    Turn SIGTERM and SIGHUP (systemctl stop, a closed terminal) into
    SystemExit, so that `finally` blocks run. SIGKILL cannot be caught.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def stop(number, frame):
        raise SystemExit(128 + number)

    previous = {number: signal.signal(number, stop)
                for number in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def load(target, schema, allow_test, config):
    """
    Load `target` and return the exit status. A night directory, or its
    manifest.json, means every manifest of the night that is not loaded, in
    created_utc order; another file is loaded alone. UsageError, before
    anything is done, when the spool directory will not do.
    """
    check_spool()
    target = Path(os.path.abspath(target))
    broken = {}
    if target.is_dir() or (target.name == MANIFEST_NAME and target.is_file()):
        night_dir = target if target.is_dir() else target.parent
        if not (night_dir / MANIFEST_NAME).is_file():
            print(f'{night_dir}: no {MANIFEST_NAME} (a run is in progress): '
                  'skipped.')
            return 0
        manifests, broken = night_manifests(night_dir)
    elif target.is_file():
        try:
            manifests = [read_manifest(target)]
        except ManifestError as e:
            manifests, broken = [], {target: e}
    else:
        raise UsageError(f'{target} does not exist')

    status = 0
    engine = make_engine()
    try:
        with exit_on_signals():
            status = load_all(engine, manifests, broken, schema, allow_test,
                              config)
    finally:
        remove_spools()
        engine.dispose()
    return status


def load_all(engine, manifests, broken, schema, allow_test, config,
             tally=None):
    """Record the `broken` manifests, load the others; the exit status."""
    status = 0
    for path, error in broken.items():
        status = max(status, 1)
        if tally is not None:
            tally['rejected'] += 1
        print(f'Rejected: {path}: {error}')
        found = salvage(path)
        chosen = found and schema_of(found[0], schema, config)
        if chosen:
            record_rejected(engine, chosen, path, *found, str(error))
    for manifest in manifests:
        status = max(status, load_one(engine, manifest, schema, allow_test,
                                      config, tally))
    return status


def resolve(schema):
    """--resolve: link again the rows without a raw frame."""
    engine = make_engine()
    try:
        with engine.begin() as conn:
            db = Database(conn, schema)
            require_tables(db)
            counts = resolve_raw(conn, db)
    finally:
        engine.dispose()
    for name, (filled, left) in counts.items():
        print(f'{schema}.{name}: {filled} raw_id filled, {left} still NULL')
    return 0


# ---------------------------------------------------------------------------
# Raw frames: --check-raw and the requests that depend on them
# ---------------------------------------------------------------------------

def read_raw_file(path, timeout=RAW_CHECK_TIMEOUT):
    """
    (verdict, detail) of raw_check.py on `path`, run in a process of its own:
    'error' when it gives no answer within `timeout` seconds.
    """
    process = subprocess.Popen(
        [sys.executable, str(RAW_CHECK_SCRIPT), path],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL)
    try:
        try:
            output, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            return 'error', f'not read within {timeout:.0f} s'
        try:
            found = json.loads(output)
            return found['verdict'], str(found['detail'])
        except (ValueError, KeyError, TypeError):
            return 'error', f'the reader failed (status {process.returncode})'
    finally:
        if process.poll() is None:
            process.kill()
            # NOTE: not waited for for ever: it may be stuck in the kernel.
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(1)
        process.stdout.close()


def request_inputs(db, uuids):
    """{sequence uuid: raw paths of its input frames that have a raw row}."""
    if not uuids:
        return {}
    sequence = db.tables['processed_polseq']
    frame = db.tables['processed_polframe']
    rows = db._rows(
        select(sequence.c.uuid, frame.c.raw_id)
        .join_from(frame, sequence, sequence.c.seq_id == frame.c.seq_id)
        .where(sequence.c.uuid.in_(sorted(uuid.UUID(u) for u in uuids)),
               frame.c.raw_id.isnot(None)))
    paths = {}
    if rows:
        paths = {row['id']: row['raw_path'] for row in db._rows(
            text(f'SELECT id, raw_path FROM {db.schema}.primary_table '
                 'WHERE id = ANY(:ids)'),
            {'ids': sorted({row['raw_id'] for row in rows})})}
    found = defaultdict(set)
    for row in rows:
        if row['raw_id'] in paths:
            found[str(row['uuid'])].add(paths[row['raw_id']])
    return found


def raw_reason(request, inputs, problems, known):
    """
    What a frame or sequence request has to become for its raw frames:
    ('cancelled', why), ('pending', REOPENED) or None. `inputs` are its raw
    paths, `problems` their raw_problem status and `known` the paths that are
    in primary_table.
    """
    statuses = {problems.get(path) for path in inputs}
    gone = request['kind'] == 'frame' and not inputs <= known
    if request['status'] == 'pending':
        if 'corrupted' in statuses:
            return 'cancelled', CANCEL_CORRUPTED
        return ('cancelled', CANCEL_GONE) if gone else None
    reason = str(request['reason'])
    if not inputs or gone:
        return None
    if reason.endswith((CANCEL_CORRUPTED, CANCEL_UNREADABLE)):
        usable = (statuses == {'cleared'} if request['kind'] == 'frame'
                  else not statuses & set(RAW_PROBLEM_BAD))
    elif reason.endswith(CANCEL_GONE):
        usable = not statuses & set(RAW_PROBLEM_BAD)
    else:
        return None
    return ('pending', REOPENED) if usable else None


def settle_requests(conn, db):
    """
    Cancel the pending requests whose raw frame is corrupted or gone, and
    reopen those cancelled for their raw frame when it can be used again
    (design section 5, "Reprocessing requests"). Master requests stay: the
    master is built again without the bad frame. Returns (cancelled, reopened).
    """
    table = db.tables['processed_reproc']
    rows = db._rows(
        select(*(table.c[name] for name in
                 'id kind rawpath uuid status reason'.split()))
        .where(table.c.kind.in_(('frame', 'sequence')),
               or_(table.c.status == 'pending',
                   and_(table.c.status == 'cancelled',
                        or_(*(table.c.reason.endswith(why) for why in (
                            CANCEL_CORRUPTED, CANCEL_UNREADABLE,
                            CANCEL_GONE))))))
        .order_by(table.c.id))
    if not rows:
        return 0, 0
    sequences = request_inputs(db, {
        str(row['uuid']) for row in rows
        if row['kind'] == 'sequence' and row['uuid']})
    inputs = {
        row['id']: ({row['rawpath']} - {None} if row['kind'] == 'frame'
                    else sequences.get(str(row['uuid']), set()))
        for row in rows}
    paths = set().union(*inputs.values())
    problems = db.raw_problems(paths)
    known = {row['raw_path'] for row in db.raw_rows_by_path(paths)}
    counts = Counter()
    pending = {(row['kind'], row['rawpath'], row['uuid'])
               for row in rows if row['status'] == 'pending'}
    for row in rows:
        found = raw_reason(row, inputs[row['id']], problems, known)
        if not found:
            continue
        status, why = found
        values = {'status': status, 'reason': with_note(table.c.reason, why),
                  'done_at': datetime.now(timezone.utc),
                  'done_manifest': None}
        if status == 'pending':
            key = (row['kind'], row['rawpath'], row['uuid'])
            # NOTE: it may have been queued again meanwhile.
            if key in pending:
                continue
            pending.add(key)
            values['done_at'] = None
        counts[status] += conn.execute(
            update(table)
            .where(table.c.id == row['id'], table.c.status == row['status'])
            .values(**values)).rowcount
    return counts['cancelled'], counts['pending']


def raw_candidates(db, statuses):
    """
    The raw_problem rows to check, those checked longest ago first, each with
    `has_row`: whether primary_table has its raw_path.
    """
    table = db.tables['raw_problem']
    rows = db._rows(
        select(table.c.raw_path, table.c.status)
        .where(table.c.status.in_(statuses))
        .order_by(table.c.checked_at.asc().nulls_first(), table.c.detected_at,
                  table.c.raw_path))
    known = {row['raw_path'] for row in
             db.raw_rows_by_path({row['raw_path'] for row in rows})}
    return [{**row, 'has_row': row['raw_path'] in known} for row in rows]


def checked_values(old, verdict, detail, has_row, when):
    """The new values of a raw_problem row that was `old` ('status')."""
    if verdict == 'ok':
        return {'status': 'cleared', 'reason': detail, 'checked_at': when}
    if verdict == 'bad':
        return {'status': 'corrupted', 'reason': detail, 'checked_at': when}
    # NOTE: nothing was learnt: a mount may be down. A corrupted row keeps why.
    if old != 'suspect':
        return {'checked_at': when}
    if verdict == 'missing' and not has_row:
        detail = 'missing; no raw row'
    return {'reason': clean_text(detail), 'checked_at': when}


def check_raw_files(engine, schema, limit=None, recheck=False,
                    timeout=RAW_CHECK_TIMEOUT):
    """
    Read the suspect raw frames of `schema` (and with `recheck` the corrupted
    ones), at most `limit`, one at a time, and mark them corrupted or cleared.
    No transaction is open while a file is read. Frames on a mount that does
    not answer, and header-only legacy frames (their pixels are in the legacy
    archive and robo43 cannot process them), are left as they are.
    """
    statuses = ('suspect', 'corrupted') if recheck else ('suspect',)
    with read_only(engine, schema) as db:
        require_tables(db)
        rows = raw_candidates(db, statuses)
    table = build_processed(schema).raw_problem
    points, answers = _mount_points(), {}
    tally, skipped = Counter(), Counter()
    for row in rows:
        if limit is not None and tally['read'] >= limit:
            break
        path = row['raw_path']
        if is_header_only(path):
            skipped['header-only'] += 1
            continue
        if not os.path.isabs(path) or forbidden(path):
            skipped['on a path that is never read'] += 1
            continue
        root = _mount_root(path, points)
        if root not in answers:
            answers[root] = reachable(root)
        if not answers[root]:
            skipped[f'not reachable ({root})'] += 1
            continue
        started = datetime.now(timezone.utc)
        verdict, detail = read_raw_file(path, timeout)
        tally['read'] += 1
        if verdict == 'error':
            # NOTE: probed again: the mount may have gone away.
            del answers[root]
        values = checked_values(row['status'], verdict, detail,
                                row['has_row'], started)
        with engine.begin() as conn:
            # NOTE: not a row that something else changed meanwhile.
            changed = conn.execute(
                update(table).where(table.c.raw_path == path,
                                    table.c.status == row['status'])
                .values(**values)).rowcount
        status = values.get('status', row['status']) if changed else 'changed'
        tally[status] += 1
        print(f'{schema}: {path}: {status}: {detail}')
    with engine.begin() as conn:
        cancelled, reopened = settle_requests(conn, Database(conn, schema))
    outcome = ', '.join(f'{tally[key]} {key}' for key in
                        ('cleared', 'corrupted', 'suspect', 'changed')
                        if tally[key])
    left = ', '.join(f'{count} {why}'
                     for why, count in sorted(skipped.items()))
    print(f'{schema} raw check: {tally["read"]} read'
          + (f' ({outcome})' if outcome else '')
          + (f'; skipped: {left}' if left else '')
          + f'; requests: {cancelled} cancelled, {reopened} reopened.')


def check_raw(schema, limit=None, recheck=False):
    """--check-raw of one schema."""
    engine = make_engine()
    try:
        # NOTE: so that the reader of a file is killed with the loader.
        with exit_on_signals():
            check_raw_files(engine, schema, limit, recheck)
    finally:
        engine.dispose()
    return 0


# ---------------------------------------------------------------------------
# Sweep
# ---------------------------------------------------------------------------

def refuse_inside_raw(root, path, raw):
    """UsageError when `path` (the output root `root`) lies in a raw root."""
    for one in raw:
        if under(path, one):
            raise UsageError(f'the output root {root} lies inside the raw '
                             f'root {one}')


def output_roots(config):
    """
    The roots of "processed.output_roots", expanded as the other paths of the
    config. UsageError when there is none, one is not set or not absolute, or
    one lies inside a raw root (design section 2).
    """
    entries = (config.get('processed') or {}).get('output_roots')
    if not (isinstance(entries, list) and entries):
        raise UsageError('"processed.output_roots" of the config file names '
                         'no root')
    roots, raw = [], raw_roots(config)
    for entry in entries:
        value = os.path.expandvars(entry) if isinstance(entry, str) else ''
        if not value or '$' in value:
            raise UsageError(f'output root {entry}: not set (see '
                             'credentials/env.sh)')
        value = os.path.join(config.get('data_root', ''), value)
        if not os.path.isabs(value):
            raise UsageError(f'output root {entry}: not an absolute path')
        root = os.path.abspath(value)
        refuse_inside_raw(root, root, raw)
        roots.append(root)
    return list(dict.fromkeys(roots))


def directories_of(folder, skipped):
    """
    [(name, path)] of the sub-directories of `folder`, by name, hidden ones
    left out. A symbolic link is probed before it is followed; one that does
    not answer goes to `skipped`.
    """
    with os.scandir(folder) as listing:
        entries = sorted(listing, key=lambda entry: entry.name)
    found = []
    for entry in entries:
        if entry.name.startswith('.'):
            continue
        if entry.is_symlink():
            if not reachable(entry.path, need_entries=False):
                skipped.append(entry.path)
                continue
        elif not entry.is_dir(follow_symlinks=False):
            continue
        found.append((entry.name, Path(entry.path)))
    return found


def night_directories(root, skipped):
    """
    The night directories under `root`, oldest night first: <root>/<YYYYMMDD>,
    or <root>/<instrument>/<YYYYMMDD> (contract section 1). What does not
    answer or cannot be listed goes to `skipped`.
    """
    nights = []
    for name, path in directories_of(root, skipped):
        if as_night(name):
            nights.append(path)
            continue
        # NOTE: an instrument directory may be a mount of its own.
        if not reachable(str(path), need_entries=False):
            skipped.append(str(path))
            continue
        try:
            inside = directories_of(path, skipped)
        except OSError:
            skipped.append(str(path))
            continue
        nights += [night for name, night in inside if as_night(name)]
    return sorted(nights, key=lambda path: (path.name, str(path)))


def sweep_night(engine, night_dir, schema, allow_test, config, tally):
    """Load what is not loaded of one night; the exit status."""
    if not (night_dir / MANIFEST_NAME).is_file():
        print(f'{night_dir}: no {MANIFEST_NAME} (a run is in progress): '
              'skipped.')
        tally['in progress'] += 1
        return 0
    manifests, broken = night_manifests(night_dir)
    return load_all(engine, manifests, broken, schema, allow_test, config,
                    tally)


def process_alive(pid):
    """False when there is no process `pid`."""
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return False
    except OSError:  # NOTE: e.g. the process of another user
        return True
    return True


def remove_stale_spools():
    """
    Remove the spool directories that killed loaders (SIGKILL, OOM) left in
    the temporary directory: those whose process is gone, older than
    STALE_SPOOL_AGE. Returns the paths removed.
    """
    removed = []
    oldest = time.time() - STALE_SPOOL_AGE
    for path in sorted(Path(tempfile.gettempdir()).glob('load_processed_*')):
        match = SPOOL_NAME.match(path.name)
        try:
            if (not match or path.is_symlink() or not path.is_dir()
                    or path.stat().st_mtime > oldest
                    or process_alive(int(match[1]))):
                continue
        except OSError:  # NOTE: gone meanwhile
            continue
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            removed.append(path)
    return removed


def tablespace_path(engine, name):
    """
    The directory of the tablespace `name` on the database server, or None
    (pg_default has none to show).
    """
    with engine.connect() as conn:
        return conn.execute(
            text('SELECT pg_tablespace_location(oid) FROM pg_tablespace '
                 'WHERE spcname = :name'), {'name': name}).scalar() or None


def low_space_warning(engine, config):
    """
    A warning when the filesystem of the sources has less than MINIMUM_FREE
    free (design section 6), else None. It is that of the source tablespace
    (pg_tablespace_location: the server is this machine) or, when that cannot
    be told, that of the spool directory.
    """
    name = source_tablespace(config)
    try:
        location = tablespace_path(engine, name)
    except SQLAlchemyError as e:
        print(f'Cannot find the tablespace {name}: {describe_error(e)}')
        location = None
    for path, what in ((location, f'tablespace {name}'),
                       (tempfile.gettempdir(), 'spool directory')):
        if not path:
            continue
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        if usage.free >= MINIMUM_FREE * usage.total:
            return None
        return (f'WARNING: {usage.free / usage.total:.0%} free '
                f'({usage.free / 1e9:.0f} GB) on the filesystem of the '
                f'{what}, {path}: move to bigger storage (design section 6).')
    return None


def sweep(schema, allow_test, config, limit=SWEEP_RAW_LIMIT):
    """
    --sweep: load every unloaded manifest of every night under the output
    roots, resolve the raw links, check at most `limit` suspect raw frames,
    remove stale spools and check the disk.
    Returns the worst exit status; a night or a root that fails does not stop
    the others. UsageError, before anything is done, when the spool directory,
    the output roots or the processed tables will not do.
    """
    check_spool()
    roots = output_roots(config)
    raw = raw_roots(config)
    schemas = [schema] if schema else allowed_schemas(config)
    status, tally, skipped = 0, Counter(), []
    engine = make_engine()
    try:
        with exit_on_signals():
            # NOTE: a database that cannot be used is reported once, here.
            for one in schemas:
                with read_only(engine, one) as db:
                    require_tables(db)
            for root in roots:
                if not reachable(root, need_entries=False):
                    skipped.append(root)
                    continue
                try:
                    # NOTE: a symbolic link can hide a raw root.
                    refuse_inside_raw(root, os.path.realpath(root), raw)
                    nights = night_directories(root, skipped)
                except (UsageError, OSError) as e:
                    print(f'Failed: {root}: {describe_error(e)}')
                    status = 2
                    continue
                for night_dir in nights:
                    tally['nights'] += 1
                    try:
                        status = max(status, sweep_night(
                            engine, night_dir, schema, allow_test, config,
                            tally))
                    except Exception as e:  # NOTE: the next night still loads
                        print(f'Failed: {night_dir}: {describe_error(e)}')
                        tally['failed'] += 1
                        status = 2
            for path in skipped:
                print(f'Skipped: {path}: not reachable, or not a directory.')
                status = 2
            for one in schemas:
                try:
                    resolve(one)
                except (UsageError, SQLAlchemyError) as e:
                    print(f'Failed: --resolve of {one}: {describe_error(e)}')
                    status = 2
            # NOTE: after the links, which the requests are judged by.
            for one in schemas:
                try:
                    check_raw(one, limit)
                except (UsageError, SQLAlchemyError, OSError) as e:
                    print(f'Failed: --check-raw of {one}: {describe_error(e)}')
                    status = 2
            for path in remove_stale_spools():
                print(f'Removed the stale spool directory {path}')
            warning = low_space_warning(engine, config)
            if warning:
                print(warning)
    finally:
        remove_spools()
        engine.dispose()
    print(f'Sweep: {tally["nights"]} night directories, '
          f'{tally["in progress"]} in progress; manifests: {tally["loaded"]} '
          f'loaded, {tally["already loaded"]} already loaded, '
          f'{tally["rejected"]} rejected; failures: {tally["failed"]}; '
          f'skipped paths: {len(skipped)}.')
    return status


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def pipelines_of(db, ids):
    """
    {manifest_uuid: processed_pipeline rows} of what the manifests `ids` wrote;
    a catalogue counts for the manifest of its frame row.
    """
    product = db.tables['processed_table']
    catalog = db.tables['processed_catalog']
    pipeline = db.tables['processed_pipeline']
    statements = [
        (table, select(table.c.manifest_uuid, table.c.pipeline_id))
        for table in (product, db.tables['processed_master'],
                      db.tables['processed_polseq'])]
    statements.append((product, select(
        product.c.manifest_uuid, catalog.c.pipeline_id)
        .join_from(catalog, product, product.c.id == catalog.c.frame_id)))
    used = defaultdict(set)
    for table, statement in statements:
        for row in db._rows(statement.where(table.c.manifest_uuid.in_(ids))
                            .distinct()):
            if row['pipeline_id'] is not None:
                used[row['manifest_uuid']].add(row['pipeline_id'])
    wanted = sorted(set().union(*used.values())) if used else []
    rows = {row['pipeline_id']: row for row in db._rows(
        select(pipeline).where(pipeline.c.pipeline_id.in_(wanted)))}
    return {key: [rows[i] for i in sorted(found)]
            for key, found in used.items()}


def status_lines(db, night=None):
    """The --status report: of one night, or of the most recent loads."""
    load = db.tables['processed_load']
    product = db.tables['processed_table']
    if night:
        loads = db._rows(select(load).where(load.c.night == night)
                         .order_by(load.c.created_utc, load.c.loaded_at))
        lines = [f'Schema {db.schema}, night {night}: {len(loads)} manifests']
    else:
        loads = db._rows(select(load).order_by(load.c.loaded_at.desc())
                         .limit(STATUS_LIMIT))[::-1]
        lines = [f'Schema {db.schema}: the {len(loads)} most recent loads']
    written, sequences, children = {}, {}, defaultdict(dict)
    pipelines = {}
    if loads:
        ids = [one['manifest_uuid'] for one in loads]

        def per_manifest(table, child=None):
            statement = select(table.c.manifest_uuid,
                               func.count().label('count'))
            if child is not None:
                statement = statement.join_from(
                    child, table, child.c.seq_id == table.c.seq_id)
            return {row['manifest_uuid']: row['count'] for row in db._rows(
                statement.where(table.c.manifest_uuid.in_(ids))
                .group_by(table.c.manifest_uuid))}

        pipelines = pipelines_of(db, ids)
        written = per_manifest(product)
        polseq = db.tables['processed_polseq']
        sequences = per_manifest(polseq)
        for name, table in CHILD_TABLES.items():
            for key, count in per_manifest(polseq, db.tables[table]).items():
                children[key][name] = count
    for one in loads:
        lines.append(f'{one["night"]} {one["manifest_uuid"]} {one["status"]} '
                     f'at {one["loaded_at"]:%Y-%m-%d %H:%M:%S %Z}, created '
                     f'{one["created_utc"]}')
        if one['status'] == 'loaded':
            lines.append(
                f'  listed: {one["n_frames"]} frames, {one["n_masters"]} '
                f'masters, {one["n_sequences"]} sequences; product rows: '
                f'{written.get(one["manifest_uuid"], 0)}; sources: '
                f'{one["n_sources"] or 0}')
        # NOTE: a row listed again counts for the manifest that listed it last.
        key = one['manifest_uuid']
        if key in sequences:
            lines.append(f'  sequence rows: {sequences[key]}; their rows: '
                         f'{_children_text(children[key])}')
        for row in pipelines.get(key, []):
            label = pipeline_label(tuple(row[n] for n in PIPELINE_CARDS))
            lines.append(f'  pipeline {row["pipeline_id"]}: {label}')
        if one['error']:
            lines.append(f'  error: {one["error"]}')
        issues = one['issues'] or {}
        summary = ', '.join(f'{key} {len(value)}'
                            for key, value in sorted(issues.items()))
        lines.append(f'  issues: {summary or "none"}')
        lines += [f'  warning: {warning}'
                  for warning in issues.get('manifest_warnings', [])]

    for title, name, by_night in (
            ('Reprocessing requests', 'processed_reproc', True),
            ('Raw problems', 'raw_problem', False)):
        table = db.tables[name]
        statement = (select(table.c.status, func.count().label('count'))
                     .group_by(table.c.status).order_by(table.c.status))
        if night and by_night:
            statement = statement.where(table.c.night == night)
            title += ' of the night'
        found = {row['status']: row['count'] for row in db._rows(statement)}
        if by_night and found:
            found = {key: found.get(key, 0)
                     for key in ('pending', 'done', 'cancelled')}
        counts = ', '.join(f'{key} {count}' for key, count in found.items())
        lines.append(f'{title} ({name}): {counts or "none"}')
    return lines + oldest_requests(db, night)


def oldest_requests(db, night=None):
    """The --status lines of the pending requests waiting the longest."""
    table = db.tables['processed_reproc']
    statement = (select(table).where(table.c.status == 'pending')
                 .order_by(table.c.requested_at, table.c.id)
                 .limit(STATUS_REQUESTS))
    if night:
        statement = statement.where(table.c.night == night)
    rows = db._rows(statement)
    lines = ['Oldest pending requests:'] if rows else []
    for row in rows:
        what = row['rawpath'] if row['kind'] == 'frame' else row['uuid']
        when = (f'{row["requested_at"]:%Y-%m-%d %H:%M}'
                if row['requested_at'] else 'unknown')
        lines.append(f'  {row["id"]} ({row["kind"]}, night {row["night"]}) '
                     f'{what}, requested {when}: {row["reason"]}')
    return lines


def show_status(schema, night):
    engine = make_engine()
    try:
        with read_only(engine, schema) as db:
            require_tables(db)
            lines = status_lines(db, night)
    finally:
        engine.dispose()
    print('\n'.join(lines))
    return 0


# ---------------------------------------------------------------------------
# Releases (design section 8)
# ---------------------------------------------------------------------------

def check_release_name(name):
    """UsageError unless `name` can be part of the names of the views."""
    if not RELEASE_NAME.fullmatch(name):
        raise UsageError(f'release name {name!r}: a lower case letter, then '
                         'letters, digits or _, 40 characters at most')


def night_range(value):
    """(first, last) of YYYYMMDD or of YYYYMMDD-YYYYMMDD, both ends in."""
    first, dash, last = value.partition('-')
    first = as_night(first)
    last = as_night(last) if dash else first
    if first is None or last is None or last < first:
        raise UsageError(f'--select night={value}: not YYYYMMDD or '
                         'YYYYMMDD-YYYYMMDD')
    return first, last


def parse_selection(items):
    """
    {key: [values]} of the KEY=VALUE[,VALUE] items of --select. The values of
    one key are alternatives; different keys must all match.
    """
    selection = {}
    for item in items:
        key, equals, values = item.partition('=')
        if not equals or key not in SELECTORS:
            raise UsageError(f'--select {item}: not one of '
                             + ', '.join(f'{k}=' for k in SELECTORS))
        for value in values.split(','):
            value = value.strip()
            if not value:
                raise UsageError(f'--select {item}: an empty value')
            if key == 'night':
                night_range(value)
            listed = selection.setdefault(key, [])
            if value not in listed:
                listed.append(value)
    return selection


def selection_text(selection):
    return ' '.join(f'{key}={",".join(selection[key])}' for key in SELECTORS
                    if key in selection)


def night_instrument(table, selection):
    """The conditions of night= and instrument= on `table`."""
    where = []
    if 'night' in selection:
        where.append(or_(*(table.c.night.between(*night_range(value))
                           for value in selection['night'])))
    if 'instrument' in selection:
        where.append(func.lower(table.c.instrume).in_(
            [value.lower() for value in selection['instrument']]))
    return where


def raw_matches(db, raw_ids, selection):
    """Those of `raw_ids` whose raw row matches programme= and telescope=."""
    keys = [key for key in RAW_SELECTORS if key in selection]
    there = {column['name'] for column in inspect(db.conn).get_columns(
        'primary_table', schema=db.schema)}
    conditions, parameters = [], {'ids': sorted(raw_ids)}
    for key in keys:
        column = RAW_SELECTORS[key]
        if column not in there:
            raise UsageError(f'--select {key}=: {db.schema}.primary_table has '
                             f'no {column}')
        conditions.append(f'lower(trim("{column}")) = ANY(:{key})')
        parameters[key] = [value.lower() for value in selection[key]]
    if not raw_ids:
        return set()
    return {row['id'] for row in db._rows(text(
        f'SELECT id FROM {db.schema}.primary_table WHERE id = ANY(:ids) AND '
        + ' AND '.join(conditions)), parameters)}


def releasable_file(file_state, path):
    """Whether the row of a file says that it is there."""
    return bool(path) and file_state not in (None, 'deleted')


def current_catalogs(db, rows):
    """
    {frame id: cat_uuid} of the current catalogue, with its sources, of the
    product of each of `rows`; it may hang on another row of the same
    PRODUUID (an in-place re-stage of a frozen product).
    """
    if not rows:
        return {}
    catalog = db.tables['processed_catalog']
    product = db.tables['processed_table']
    found = db._rows(
        select(product.c.produuid, catalog.c.frame_id, catalog.c.cat_uuid,
               catalog.c.path, catalog.c.file_state)
        .join_from(catalog, product, product.c.id == catalog.c.frame_id)
        .where(catalog.c.is_current, catalog.c.sources_loaded,
               product.c.produuid.in_(sorted({r['produuid'] for r in rows}))))
    by_product = defaultdict(dict)
    for row in found:
        if releasable_file(row['file_state'], row['path']):
            by_product[row['produuid']][row['frame_id']] = row['cat_uuid']
    chosen = {}
    for row in rows:
        catalogs = by_product.get(row['produuid'])
        if catalogs:
            chosen[row['id']] = catalogs.get(row['id'],
                                             catalogs[max(catalogs)])
    return chosen


def selected_frames(db, selection):
    """
    ({frame id: row}, left) of the current products that `selection` matches,
    each with the cat_uuid of its current catalogue or None. `left` counts
    what matches but cannot be released.
    """
    product = db.tables['processed_table']
    rows = db._rows(select(*(product.c[name] for name in (
        'id raw_id rawpath night produuid product_path file_state'.split())))
        .where(product.c.is_current, product.c.produuid.isnot(None),
               *night_instrument(product, selection))
        .order_by(product.c.id))
    left = Counter()
    if set(selection) & set(RAW_SELECTORS):
        matching = raw_matches(
            db, {row['raw_id'] for row in rows} - {None}, selection)
        left['frames without a raw row, which cannot be matched'] = sum(
            row['raw_id'] is None for row in rows)
        rows = [row for row in rows if row['raw_id'] in matching]
    usable = [row for row in rows
              if releasable_file(row['file_state'], row['product_path'])]
    left['frames whose file is bad, missing or deleted'] = (
        len(rows) - len(usable))
    catalogs = current_catalogs(db, usable)
    for row in usable:
        row['cat_uuid'] = catalogs.get(row['id'])
    return {row['id']: row for row in usable}, +left


def selected_sequences(db, selection):
    """
    ({seq_id: row}, left) of the current sequence products that `selection`
    matches. For programme= and telescope= all the input frames that have a
    raw row must match, and one at least.
    """
    polseq = db.tables['processed_polseq']
    polframe = db.tables['processed_polframe']
    rows = db._rows(
        select(polseq.c.seq_id, polseq.c.night, polseq.c.name, polseq.c.path,
               polseq.c.file_state)
        .where(polseq.c.is_current, polseq.c.uuid.isnot(None),
               polseq.c.path.isnot(None),
               *night_instrument(polseq, selection))
        .order_by(polseq.c.seq_id))
    inputs = defaultdict(set)
    if rows:
        for row in db._rows(
                select(polframe.c.seq_id, polframe.c.raw_id).where(
                    polframe.c.seq_id.in_([r['seq_id'] for r in rows]))):
            inputs[row['seq_id']].add(row['raw_id'])
    left = Counter()
    if set(selection) & set(RAW_SELECTORS):
        raws = {seq_id: found - {None} for seq_id, found in inputs.items()}
        matching = raw_matches(db, set().union(*raws.values()), selection)
        left['sequences without a raw row, which cannot be matched'] = sum(
            not raws.get(row['seq_id']) for row in rows)
        rows = [row for row in rows if raws.get(row['seq_id'])
                and raws[row['seq_id']] <= matching]
    # NOTE: a product has POLFRAME rows; one without them is not released.
    usable = [row for row in rows
              if releasable_file(row['file_state'], row['path'])
              and row['seq_id'] in inputs]
    left['sequences whose file is bad or deleted, or without rows'] = (
        len(rows) - len(usable))
    return {row['seq_id']: row for row in usable}, +left


def release_record(db, name, lock=False):
    """The processed_release row of `name`, or None."""
    table = db.tables['processed_release']
    statement = select(table).where(table.c.name == name)
    if lock:
        # NOTE: one release command at a time on a release.
        statement = statement.with_for_update()
    rows = db._rows(statement)
    return rows[0] if rows else None


def release_members(db, release_id):
    """({frame id: row}, {seq_id: row}) of the members of a release."""
    member = db.tables['processed_release_member']
    product = db.tables['processed_table']
    frames = db._rows(
        select(member.c.frame_id, member.c.cat_uuid, product.c.rawpath,
               product.c.night)
        .join_from(member, product, product.c.id == member.c.frame_id)
        .where(member.c.release_id == release_id))
    listed = db.tables['processed_release_polseq']
    polseq = db.tables['processed_polseq']
    sequences = db._rows(
        select(listed.c.seq_id, polseq.c.night, polseq.c.name)
        .join_from(listed, polseq, polseq.c.seq_id == listed.c.seq_id)
        .where(listed.c.release_id == release_id))
    return ({row['frame_id']: row for row in frames},
            {row['seq_id']: row for row in sequences})


def compare_members(selected, members, identity):
    """
    What adding the rows `selected` ({id: row}) to `members` ({id: row}) does:
    (added, replaced, changed). `added` are the new ids, `replaced` {member id:
    new id} the members that are another version (same `identity`) of an added
    one, which they give way to, and `changed` the members whose current
    catalogue is another one.
    """
    added = [key for key in selected if key not in members]
    new = {identity(selected[key]): key for key in added}
    replaced = {key: new[identity(row)] for key, row in members.items()
                if key not in selected and identity(row) in new}
    changed = [key for key, row in selected.items()
               if key in members and row.get('cat_uuid')
               and row['cat_uuid'] != members[key]['cat_uuid']]
    return added, replaced, changed


def lock_nights(conn, schema, nights):
    """The locks of the loaders of these nights, in a fixed order."""
    for night in sorted(set(nights)):
        lock_night(conn, schema, night)


def purge_unreleased(conn, db, cat_uuids, seq_ids):
    """
    After members left a release: a superseded catalogue or sequence that was
    kept for it only loses its sources or polarimetry rows, as it would have
    without the release (user decision 4). Returns (catalogues, sequences).
    """
    catalogs = sequences = 0
    if cat_uuids:
        catalog = db.tables['processed_catalog']
        rows = db._rows(select(catalog.c.cat_uuid, catalog.c.night).where(
            catalog.c.cat_uuid.in_(sorted(cat_uuids)), ~catalog.c.is_current,
            ~catalog.c.frozen, catalog.c.sources_loaded))
        held = db.released_catalogs({str(row['cat_uuid']) for row in rows})
        for row in rows:
            if str(row['cat_uuid']) not in held:
                drop_sources(conn, db.tables, row['cat_uuid'], row['night'])
                catalogs += 1
    if not seq_ids:
        return catalogs, sequences
    polseq = db.tables['processed_polseq']
    polframe = db.tables['processed_polframe']
    listed = db.tables['processed_release_polseq']
    held = {row['seq_id'] for row in db._rows(
        select(listed.c.seq_id).where(listed.c.seq_id.in_(sorted(seq_ids))))}
    filled = select(polframe.c.seq_id)
    for row in db._rows(
            select(polseq.c.seq_id, polseq.c.night, polseq.c.name,
                   polseq.c.file_state)
            .where(polseq.c.seq_id.in_(sorted(seq_ids - held)),
                   ~polseq.c.is_current, polseq.c.seq_id.in_(filled))):
        # NOTE: as the loader: its file was superseded or deleted, or a newer
        # product of its name has its rows.
        if row['file_state'] == 'present' and not db._rows(
                select(polseq.c.seq_id).where(
                    polseq.c.night == row['night'],
                    polseq.c.name == row['name'], polseq.c.is_current,
                    polseq.c.path.isnot(None), polseq.c.seq_id.in_(filled))):
            continue
        drop_children(conn, db.tables, row['seq_id'])
        sequences += 1
    return catalogs, sequences


def write_members(conn, db, release_id, frames, members, compared):
    """Write the frame members of compare_members; the catalogues let go."""
    table = db.tables['processed_release_member']
    added, replaced, changed = compared
    gone = set()
    same = table.c.release_id == release_id
    for key in replaced:
        gone.add(members[key]['cat_uuid'])
        conn.execute(table.delete().where(same, table.c.frame_id == key))
    for key in changed:
        gone.add(members[key]['cat_uuid'])
        conn.execute(update(table).where(same, table.c.frame_id == key)
                     .values(cat_uuid=frames[key]['cat_uuid']))
    if added:
        conn.execute(table.insert(), [
            {'release_id': release_id, 'frame_id': key,
             'cat_uuid': frames[key]['cat_uuid']} for key in added])
    return gone - {None}


def release_report(name, schema, frames, compared, sequences, left):
    """What --release does, or would do."""
    added, replaced, changed = compared[0]
    bare = sum(frames[key]['cat_uuid'] is None for key in added)
    kept = len(frames) - len(added) - len(changed)
    lines = [
        f'Release {name} (schema {schema}):',
        f'  frames: {len(added)} added ({len(replaced)} of them replace an '
        f'older version, {bare} without a catalogue), {len(changed)} with a '
        f'newer catalogue, {kept} already members']
    added, replaced, _ = compared[1]
    lines.append(
        f'  sequences: {len(added)} added ({len(replaced)} of them replace an '
        f'older version), {len(sequences) - len(added)} already members')
    lines += [f'  left out: {count} {why}'
              for why, count in sorted(left.items())]
    unlinked = sum(row['raw_id'] is None for row in frames.values())
    if unlinked:
        lines.append(f'  {unlinked} of the frames selected have no raw frame '
                     '(raw_id NULL): --freeze refuses them')
    return lines


def select_members(db, record, selection):
    """What the selection gives, compared with the members of `record`."""
    frames, left = selected_frames(db, selection)
    sequences, more = selected_sequences(db, selection)
    members = (release_members(db, record['release_id']) if record
               else ({}, {}))
    return frames, sequences, members, left + more


def make_release(schema, name, selectors, description=None, dry_run=False):
    """
    --release: create the release `name`, or add to it while it is not frozen,
    the current products, catalogues and sequences that `selectors` match. A
    member that was superseded since gives way to the version selected.
    """
    check_release_name(name)
    selection = parse_selection(selectors)
    engine = make_engine()
    try:
        with (read_only(engine, schema) if dry_run
              else transaction(engine, schema)) as db:
            lines = write_release(db, name, selection, description, dry_run)
    finally:
        engine.dispose()
    print('\n'.join(lines))
    return 0


@contextmanager
def transaction(engine, schema):
    """A Database inside a transaction, committed when nothing is raised."""
    with engine.begin() as conn:
        yield Database(conn, schema)


def write_release(db, name, selection, description, dry_run):
    """
    The work of make_release on an open transaction, which writes nothing
    with `dry_run`; returns what to print.
    """
    require_tables(db)
    conn, schema = db.conn, db.schema
    record = release_record(db, name, lock=not dry_run)
    if record and record['frozen_at']:
        raise UsageError(f'release {name} is frozen: it never changes')
    frames, sequences, members, left = select_members(db, record, selection)
    if not dry_run:
        # NOTE: so that no load retires a catalogue while it is being added;
        # then read again, of these nights only.
        nights = {row['night'] for group in (frames, sequences, *members)
                  for row in group.values()}
        lock_nights(conn, schema, nights)
        frames, sequences, members, left = select_members(db, record,
                                                          selection)
        frames, sequences = (
            {key: row for key, row in group.items() if row['night'] in nights}
            for group in (frames, sequences))
    compared = (
        compare_members(frames, members[0], lambda row: row['rawpath']),
        compare_members(sequences, members[1],
                        lambda row: (row['night'], row['name'])))
    lines = release_report(name, schema, frames, compared, sequences, left)
    if not (frames or sequences):
        return lines + ['Nothing matches the selection: nothing was changed.']
    if dry_run:
        return lines + ['Dry run: nothing was written.']

    release = db.tables['processed_release']
    entry = dict(selection)
    if record is None:
        release_id = conn.execute(release.insert().values(
            name=name, description=as_text(description), selection=[entry],
            created_at=datetime.now(timezone.utc))
            .returning(release.c.release_id)).scalar_one()
    else:
        release_id = record['release_id']
        before = record['selection'] or []
        values = {'selection': before + [entry] if entry not in before
                  else before}
        if description is not None:
            values['description'] = as_text(description)
        conn.execute(update(release)
                     .where(release.c.release_id == release_id)
                     .values(**values))
    gone_catalogs = write_members(conn, db, release_id, frames, members[0],
                                  compared[0])
    listed = db.tables['processed_release_polseq']
    added, replaced, _ = compared[1]
    for key in replaced:
        conn.execute(listed.delete().where(
            listed.c.release_id == release_id, listed.c.seq_id == key))
    if added:
        conn.execute(listed.insert(), [
            {'release_id': release_id, 'seq_id': key} for key in added])
    dropped = purge_unreleased(conn, db, gone_catalogs, set(replaced))
    if any(dropped):
        lines.append(f'  no longer in a release: sources of {dropped[0]} '
                     f'superseded catalogues and rows of {dropped[1]} '
                     'superseded sequences deleted')
    return lines


def member_files(db, release_id):
    """
    The files of the members of a release, in a fixed order: the products,
    their released catalogues and the sequences, as {kind, uuid, night, path,
    sha256, sources_loaded}.
    """
    member = db.tables['processed_release_member']
    product = db.tables['processed_table']
    catalog = db.tables['processed_catalog']
    listed = db.tables['processed_release_polseq']
    polseq = db.tables['processed_polseq']
    mine = member.c.release_id == release_id
    queries = (
        ('product',
         select(product.c.produuid.label('uuid'), product.c.night,
                product.c.product_path.label('path'),
                product.c.checksum_sha256.label('sha256'))
         .join_from(member, product, product.c.id == member.c.frame_id)
         .where(mine).order_by(product.c.id)),
        ('catalog',
         select(catalog.c.cat_uuid.label('uuid'), catalog.c.night,
                catalog.c.path, catalog.c.sha256, catalog.c.sources_loaded)
         .join_from(member, catalog, catalog.c.cat_uuid == member.c.cat_uuid)
         .where(mine).order_by(catalog.c.cat_uuid)),
        ('sequence',
         select(polseq.c.uuid, polseq.c.night, polseq.c.path, polseq.c.sha256)
         .join_from(listed, polseq, polseq.c.seq_id == listed.c.seq_id)
         .where(listed.c.release_id == release_id).order_by(polseq.c.seq_id)))
    return [{'sources_loaded': None, **row, 'kind': kind}
            for kind, statement in queries for row in db._rows(statement)]


def file_problem(one, points, answers):
    """
    Why a file of member_files cannot be released, or None. A mount is probed
    (once, `answers`) before a file on it is read.
    """
    if one['kind'] == 'catalog' and not one['sources_loaded']:
        return 'its sources are not loaded'
    path = one['path']
    if not path or not one['sha256']:
        return 'no path or sha256 recorded'
    if not os.path.isabs(path) or forbidden(path):
        return 'on a path that is never read'
    root = _mount_root(path, points)
    if root not in answers:
        answers[root] = reachable(root)
    if not answers[root]:
        return f'not reachable ({root})'
    try:
        found = file_sha256(path)
    except FileNotFoundError:
        return 'missing'
    except OSError as e:
        return f'cannot be read ({type(e).__name__})'
    return None if found == one['sha256'] else 'sha256 differs'


def unlinked_members(db, release_id):
    """
    [(member, problem)] of the frames without a raw frame (raw_id NULL) and of
    the sequences with such an input frame.
    """
    member = db.tables['processed_release_member']
    product = db.tables['processed_table']
    listed = db.tables['processed_release_polseq']
    polseq = db.tables['processed_polseq']
    polframe = db.tables['processed_polframe']
    found = [({**row, 'kind': 'product'}, 'no raw frame (raw_id NULL)')
             for row in db._rows(
                 select(product.c.produuid.label('uuid'), product.c.night,
                        product.c.product_path.label('path'))
                 .join_from(member, product,
                            product.c.id == member.c.frame_id)
                 .where(member.c.release_id == release_id,
                        product.c.raw_id.is_(None))
                 .order_by(product.c.id))]
    for row in db._rows(
            select(polseq.c.uuid, polseq.c.night, polseq.c.path,
                   func.count().label('count'))
            .join_from(listed, polseq, polseq.c.seq_id == listed.c.seq_id)
            .join(polframe, polframe.c.seq_id == polseq.c.seq_id)
            .where(listed.c.release_id == release_id,
                   polframe.c.raw_id.is_(None))
            .group_by(polseq.c.seq_id).order_by(polseq.c.seq_id)):
        found.append(({**row, 'kind': 'sequence'},
                      f'{row["count"]} input frames without a raw frame '
                      '(raw_id NULL)'))
    return found


def short_catalogs(db, release_id):
    """
    [(member, problem)] of the released catalogues said to be loaded whose
    sources are not all in processed_source.
    """
    member = db.tables['processed_release_member']
    catalog = db.tables['processed_catalog']
    source = db.tables['processed_source']
    found = func.count(source.c.number)
    return [({**row, 'kind': 'catalog'},
             f'{row["found"]} of its {row["n_sources"]} sources are in '
             'processed_source')
            for row in db._rows(
                select(catalog.c.cat_uuid.label('uuid'), catalog.c.night,
                       catalog.c.path, catalog.c.n_sources,
                       found.label('found'))
                .join_from(member, catalog,
                           catalog.c.cat_uuid == member.c.cat_uuid)
                .outerjoin(source, and_(
                    source.c.cat_uuid == catalog.c.cat_uuid,
                    source.c.night == catalog.c.night))
                .where(member.c.release_id == release_id,
                       catalog.c.sources_loaded)
                .group_by(catalog.c.cat_uuid)
                .having(catalog.c.n_sources.is_distinct_from(found))
                .order_by(catalog.c.cat_uuid))]


def refusal_lines(name, problems):
    return [f'Release {name} is not frozen: {len(problems)} problems with its '
            'members.',
            *(f'  {one["kind"]} {one["uuid"]}, night {one["night"]}: '
              f'{problem}: {one["path"]}' for one, problem in problems),
            'Load what robo43 delivered since, then select again with '
            '--release, or make the release again without these. For a raw '
            'frame: --resolve links it; --allow-unlinked freezes without.']


def freeze_release(schema, name, dry_run=False, allow_unlinked=False):
    """
    --freeze: verify that the release is complete (every file of the members
    against its sha256, all sources of its catalogues, the links to the raw
    frames unless `allow_unlinked`), then, in one transaction, set frozen_at
    and the frozen flags and create the views. Sequences have no flag:
    membership of a frozen release holds them.
    """
    check_release_name(name)
    engine = make_engine()
    try:
        with read_only(engine, schema) as db:
            require_tables(db)
            record = release_record(db, name)
            if record is None:
                raise UsageError(f'there is no release {name} in {schema}')
            if record['frozen_at']:
                print(f'Release {name} is already frozen '
                      f'({record["frozen_at"]:%Y-%m-%d %H:%M %Z}): nothing '
                      'was changed.')
                return 0
            release_id = record['release_id']
            files = member_files(db, release_id)
            gaps = short_catalogs(db, release_id)
            if not allow_unlinked:
                gaps += unlinked_members(db, release_id)
        if not files:
            print(f'Release {name} is not frozen: it has no members.')
            return 2
        # NOTE: the files are read outside the transaction.
        points, answers = _mount_points(), {}
        problems = gaps
        for one in files:
            problem = file_problem(one, points, answers)
            if problem:
                problems.append((one, problem))
        if problems:
            print('\n'.join(refusal_lines(name, problems)))
            return 2
        counts = Counter(one['kind'] for one in files)
        verified = (f'{counts["product"]} products, {counts["catalog"]} '
                    f'catalogues, {counts["sequence"]} sequences')
        bare = counts['product'] - counts['catalog']
        if bare:
            verified += f' ({bare} products without a catalogue)'
        if dry_run:
            print(f'Release {name}: verified {verified}. Dry run: it would be '
                  'frozen; nothing was written.')
            return 0
        with transaction(engine, schema) as db:
            views = write_freeze(db, name, files, allow_unlinked)
    finally:
        engine.dispose()
    print(f'Release {name} is frozen: verified {verified}; views '
          f'{", ".join(views)}.')
    return 0


def write_freeze(db, name, files, allow_unlinked=False):
    """
    Freeze the release whose members' files were verified as `files`; the
    names of its views. UsageError when it is not as it was then.
    """
    conn, schema = db.conn, db.schema
    record = release_record(db, name, lock=True)
    changed = UsageError(f'release {name} changed while its files were '
                         'checked: nothing was changed, run --freeze again')
    if record is None or record['frozen_at']:
        raise changed
    release_id = record['release_id']
    # NOTE: no load of these nights until the flags are set.
    lock_nights(conn, schema, (one['night'] for one in files))
    if member_files(db, release_id) != files or (
            not allow_unlinked and unlinked_members(db, release_id)):
        raise changed
    member = db.tables['processed_release_member']
    mine = member.c.release_id == release_id
    for table, key, column in (
            (db.tables['processed_table'], 'id', member.c.frame_id),
            (db.tables['processed_catalog'], 'cat_uuid', member.c.cat_uuid)):
        conn.execute(update(table)
                     .where(table.c[key].in_(select(column).where(mine)))
                     .values(frozen=True))
    release = db.tables['processed_release']
    conn.execute(update(release).where(release.c.release_id == release_id)
                 .values(frozen_at=datetime.now(timezone.utc)))
    views = release_view_sql(
        schema, name, release_id,
        any(one['kind'] == 'sequence' for one in files),
        [one['night'] for one in files if one['kind'] == 'catalog'])
    for _, statement in views:
        conn.execute(text(statement))
    revoke_objects(conn, [f'{schema}.{view}' for view, _ in views])
    return [view for view, _ in views]


def drop_release(schema, name):
    """--drop-release: remove a release that is not frozen."""
    check_release_name(name)
    engine = make_engine()
    try:
        with transaction(engine, schema) as db:
            require_tables(db)
            conn = db.conn
            record = release_record(db, name, lock=True)
            if record is None:
                raise UsageError(f'there is no release {name} in {schema}')
            if record['frozen_at']:
                raise UsageError(f'release {name} is frozen: it cannot be '
                                 'dropped')
            release_id = record['release_id']
            frames, sequences = release_members(db, release_id)
            lock_nights(conn, schema, (
                row['night'] for group in (frames, sequences)
                for row in group.values()))
            for table in ('processed_release_member',
                          'processed_release_polseq', 'processed_release'):
                table = db.tables[table]
                conn.execute(table.delete().where(
                    table.c.release_id == release_id))
            dropped = purge_unreleased(
                conn, db,
                {row['cat_uuid'] for row in frames.values()} - {None},
                set(sequences))
    finally:
        engine.dispose()
    print(f'Release {name} dropped: {len(frames)} frames and {len(sequences)} '
          f'sequences were members; sources of {dropped[0]} superseded '
          f'catalogues and rows of {dropped[1]} superseded sequences deleted.')
    return 0


def releases_lines(db):
    """The --releases report."""
    release = db.tables['processed_release']
    member = db.tables['processed_release_member']
    listed = db.tables['processed_release_polseq']
    rows = db._rows(select(release).order_by(release.c.release_id))
    frames = {row['release_id']: row for row in db._rows(
        select(member.c.release_id, func.count().label('frames'),
               func.count(member.c.cat_uuid).label('catalogs'))
        .group_by(member.c.release_id))}
    sequences = {row['release_id']: row['sequences'] for row in db._rows(
        select(listed.c.release_id, func.count().label('sequences'))
        .group_by(listed.c.release_id))}
    lines = [f'Schema {db.schema}: {len(rows)} releases']
    for row in rows:
        key, frozen = row['release_id'], row['frozen_at']
        state = (f'frozen {frozen:%Y-%m-%d %H:%M %Z}' if frozen
                 else 'not frozen')
        found = frames.get(key) or {'frames': 0, 'catalogs': 0}
        lines.append(f'{row["name"]} ({state}): {found["frames"]} frames, '
                     f'{found["catalogs"]} with a catalogue, '
                     f'{sequences.get(key, 0)} sequences')
        if row['description']:
            lines.append(f'  {row["description"]}')
        lines += [f'  selected: {selection_text(one)}'
                  for one in row['selection'] or []]
        if frozen:
            lines.append('  views: ' + ', '.join(
                release_view_name(row['name'], kind)
                for kind in RELEASE_VIEWS
                if kind != 'sequences' or sequences.get(key)))
    return lines


def show_releases(schema):
    engine = make_engine()
    try:
        with read_only(engine, schema) as db:
            require_tables(db)
            lines = releases_lines(db)
    finally:
        engine.dispose()
    print('\n'.join(lines))
    return 0


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    ensure_not_root()

    release = args.release is not None
    freeze = args.freeze is not None
    drop = args.drop_release is not None
    modes = [option for option, given in (
        ('--create-tables', args.create_tables),
        # NOTE: with these two, --dry-run only says how they are run.
        ('--dry-run', args.dry_run and not (release or freeze)),
        ('--resolve', args.resolve), ('--status', args.status),
        ('--sweep', args.sweep), ('--check-raw', args.check_raw),
        ('--release', release), ('--freeze', freeze),
        ('--drop-release', drop), ('--releases', args.releases)) if given]
    if len(modes) > 1:
        parser.error(f'{" and ".join(modes)} cannot be combined')
    if args.dry_run and not (args.manifest or release or freeze):
        parser.error('--dry-run needs a manifest or a night directory')
    if not modes and not args.manifest:
        parser.error('nothing to do (give a manifest or a night directory)')
    if args.sweep and args.manifest:
        parser.error('--sweep takes no manifest')
    if args.recheck_corrupted and not args.check_raw:
        parser.error('--recheck-corrupted goes with --check-raw')
    if args.limit and not (args.check_raw or args.sweep):
        parser.error('--limit goes with --check-raw or --sweep')
    if args.check_raw and args.manifest:
        parser.error('--check-raw takes no manifest')
    if release and not args.select:
        parser.error('--release needs --select')
    if not release and (args.select or args.description is not None):
        parser.error('--select and --description go with --release')
    if args.allow_unlinked and not freeze:
        parser.error('--allow-unlinked goes with --freeze')
    if args.releases and args.manifest:
        parser.error('--releases takes no manifest')
    writes = args.create_tables or args.resolve or release or freeze or drop
    if writes:
        if args.manifest:
            parser.error(f'{modes[0]} takes no manifest')
        if not args.schema:
            parser.error(f'{modes[0]} needs -s/--schema')
    night = None
    if args.status and args.manifest:
        night = as_night(args.manifest)
        if night is None:
            parser.error('--status takes a night as YYYYMMDD')

    try:
        with open(REPO_ROOT / 'config' / args.config) as f:
            config = json.load(f)
    except (OSError, ValueError) as e:
        print(f'Cannot read the config file: {type(e).__name__}',
              file=sys.stderr)
        return 2
    schema = args.schema
    if args.status or args.releases:
        schema = schema or config.get('db_schema') or TEST_SCHEMA
    if ((writes or args.status or args.releases
            or ((args.sweep or args.check_raw) and schema))
            and not schema_allowed(schema, config)):
        print(f'Schema {schema!r} is not allowed; "processed.schemas" '
              f'allows: {", ".join(allowed_schemas(config)) or "none"}',
              file=sys.stderr)
        return 2

    try:
        if release:
            return make_release(schema, args.release, args.select,
                                args.description, args.dry_run)
        if freeze:
            return freeze_release(schema, args.freeze, args.dry_run,
                                  args.allow_unlinked)
        if drop:
            return drop_release(schema, args.drop_release)
        if args.releases:
            return show_releases(schema)
        if args.dry_run:
            return dry_run(args.manifest, schema, args.allow_test, config)
        if args.status:
            return show_status(schema, night)
        if args.resolve:
            return resolve(schema)
        if args.sweep:
            return sweep(schema, args.allow_test, config,
                         args.limit or SWEEP_RAW_LIMIT)
        if args.check_raw:
            for one in [schema] if schema else allowed_schemas(config):
                check_raw(one, args.limit, args.recheck_corrupted)
            return 0
        if args.manifest:
            return load(args.manifest, schema, args.allow_test, config)
        engine = make_engine()
        try:
            return create_tables(engine, schema)
        finally:
            engine.dispose()
    except UsageError as e:
        print(e, file=sys.stderr)
        return 2
    except (OSError, KeyError, ValueError, SQLAlchemyError) as e:
        detail = (describe_error(e) if isinstance(e, SQLAlchemyError)
                  else type(e).__name__)
        print(f'Database operation failed: {detail}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())

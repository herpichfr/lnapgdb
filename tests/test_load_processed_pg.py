"""
lnapgdb.load_processed against a real PostgreSQL server, in a throwaway schema
`ptest_<hex>` that is dropped afterwards. Opt in with LNAPGDB_PG_TESTS=1 and
the credentials of the server; no other schema is used. The source partitions
go into the real tablespace lnapgdb_proc, which the server must have, and are
dropped with the schema.
"""

import os
import sys
import json
import time
import signal
import secrets
import shutil
import tempfile
import threading
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from sqlalchemy import select, text

from lnapgdb import load_processed as lp
from test_load_processed import (
    CENTRE, CODE, CONTRACT_COLUMNS, LATER, MASTER_CODE, NIGHT, QINST, UINST,
    Night, entry_of, header_product, new_uuid, old_stamps, pol_true, stamped,
    stokes_from, utc, write_robo43_pol,
)

pytestmark = pytest.mark.skipif(
    os.environ.get('LNAPGDB_PG_TESTS') != '1',
    reason='PostgreSQL tests: set LNAPGDB_PG_TESTS=1')

LATEST = '2025-11-10T10:00:00Z'
NIGHT_DATE = date(2025, 11, 7)
TABLESPACE = 'lnapgdb_proc'
PARTITION = 'processed_source_202511'


def write_config(root, schema, **processed):
    (root / 'config' / 'config.json').write_text(json.dumps(
        {'db_schema': schema,
         'processed': {'schemas': [schema], **processed}}))


@pytest.fixture(autouse=True)
def _any_spool():
    """The tests do not depend on where TMPDIR is."""
    # NOTE: its own patch, which a test's monkeypatch.undo() leaves alone.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(lp, 'spool_refusal', lambda path: None)
        yield


@pytest.fixture(scope='module')
def engine():
    engine = lp.make_engine()
    yield engine
    engine.dispose()


@pytest.fixture
def schema(engine, tmp_path, monkeypatch):
    """A schema with a stub primary_table and the processed tables."""
    name = f'ptest_{secrets.token_hex(6)}'
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA {name}'))
    try:
        with engine.begin() as conn:
            conn.execute(text(
                f'CREATE TABLE {name}.primary_table (id integer PRIMARY KEY, '
                '"FILENAME" text NOT NULL, "INSTRUME" text NOT NULL, '
                'raw_path text NOT NULL UNIQUE, "DATE-OBS" text, '
                '"PROPID" text, "TELESCOP" text)'))
        assert lp.create_tables(engine, name) == 0
        # NOTE: the only schema the loader is allowed to use here.
        (tmp_path / 'config').mkdir()
        write_config(tmp_path, name, source_tablespace=TABLESPACE)
        monkeypatch.setattr(lp, 'REPO_ROOT', tmp_path)
        yield name
    finally:
        assert name.startswith('ptest_')
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {name} CASCADE'))


class PgNight(Night):
    """The synthetic night, its raw rows in the stub primary_table."""

    def __init__(self, root, engine, schema):
        super().__init__(root, SimpleNamespace(raw=[]))
        self.engine, self.schema = engine, schema

    def raw(self, stem, raw_id, rawpath=None, instrume='SPLUSINST',
            date_obs='2025-11-08T01:00:00'):
        super().raw(stem, raw_id, rawpath, instrume, date_obs)
        self.insert_raw(self.database.raw[-1])

    def insert_raw(self, row):
        with self.engine.begin() as conn:
            conn.execute(text(
                f'INSERT INTO {self.schema}.primary_table VALUES '
                '(:id, :rawfile, :instrume, :raw_path, :date_obs)'), row)

    def manifest(self, frames=(), **kwargs):
        kwargs.setdefault('source_schema', self.schema)
        return super().manifest(frames, **kwargs)

    def next_manifest(self, frames=(), created=LATER, **kwargs):
        """As robo43: keep manifest.json under manifests/, write a new one."""
        current = self.dir / 'manifest.json'
        uid = json.loads(current.read_text())['manifest_uuid']
        (self.dir / 'manifests').mkdir(exist_ok=True)
        shutil.copy2(current, self.dir / 'manifests' / f'{uid}.json')
        return self.manifest(frames, created=created, **kwargs)

    def keep(self, entry, name):
        """Move a file under superseded/<uuid>/, as robo43 does when pinned."""
        folder = self.dir / 'superseded' / entry['uuid']
        folder.mkdir(parents=True)
        (self.dir / name).rename(folder / Path(name).name)
        return str(folder / Path(name).name)

    def rows(self, table, *order):
        table = lp.build_processed(self.schema).tables[table]
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(
                select(table).order_by(*(table.c[c] for c in order)))]

    def sql(self, statement, **parameters):
        with self.engine.begin() as conn:
            conn.execute(text(statement.format(s=self.schema)), parameters)

    def scalar(self, statement, **parameters):
        with self.engine.connect() as conn:
            return conn.execute(text(statement.format(s=self.schema)),
                                parameters).scalar()

    def sources(self):
        """{cat_uuid: number of sources}."""
        with self.engine.connect() as conn:
            return {str(u): n for u, n in conn.execute(text(
                f'SELECT cat_uuid, count(*) FROM {self.schema}.'
                'processed_source GROUP BY cat_uuid'))}

    def catalogs(self):
        """{cat_uuid: processed_catalog row}."""
        return {str(r['cat_uuid']): r
                for r in self.rows('processed_catalog')}

    def release(self, cat_uuid):
        """Put a catalogue in a release."""
        self.sql("INSERT INTO {s}.processed_release (name) VALUES ('r1')")
        self.sql('INSERT INTO {s}.processed_release_member '
                 '(release_id, frame_id, cat_uuid) '
                 'SELECT r.release_id, c.frame_id, c.cat_uuid '
                 'FROM {s}.processed_release AS r, {s}.processed_catalog AS c '
                 'WHERE c.cat_uuid = :u', u=cat_uuid)

    def current(self):
        """{rawfile: produuid} of the current rows."""
        return {r['rawfile']: str(r['produuid'])
                for r in self.rows('processed_table') if r['is_current']}


@pytest.fixture
def night(tmp_path, engine, schema):
    return PgNight(tmp_path, engine, schema)


def load(capsys, *argv, expect=0):
    status = lp.main([str(a) for a in argv])
    captured = capsys.readouterr()
    out = captured.out + captured.err
    assert status == expect, out
    return out


def superseded(entry, kind='product', state='deleted', **more):
    return {'uuid': entry['uuid'], 'kind': kind, 'path': entry['path'],
            'sha256': entry['sha256'], 'file_state': state, **more}


def failed(night, stem, current, failflag=16, raw=False):
    frame = night.frame(stem, raw=raw, status='failed', failflag=failflag,
                        product=False)
    frame['current_product_uuid'] = current
    return frame


def replacement(night, stem):
    """A new version of a frame that already has a raw row."""
    return night.frame(stem, raw=False, catalog=False)


# -- a fresh load -----------------------------------------------------------

def test_a_fresh_load(night, capsys):
    good = night.frame('a')
    good['product'] = header_product(night, 'a', NBADCOL=4)
    good['current_product_uuid'] = good['product']['uuid']
    good['metrics'] = {'PIPECFG': 'cfg1', 'GAINVAL': 2.5, 'CRNPIX': 12,
                       'CALFBACK': False, 'PIPEDATE': '2025-11-08T09:00:00',
                       'PIPEGIT': 'abc123', 'SKYLEV': None}
    good['stages'] = {'reduce': 'ok', 'astrometry': 'solved',
                      'photometry': 'ok'}
    degraded = night.frame('b', status='degraded', failflag=64)
    night.raw('bias1', 90)
    master = {**night.master(), 'night': NIGHT, 'source_nights': [NIGHT],
              'exptime': 0.0, 'n_combine': 9, 'instrume': 'SPLUSINST',
              'inputs': [{'rawfile': 'bias1.fits', 'accepted': True},
                         {'rawfile': 'bias2.fits', 'accepted': False}]}
    good['masters'] = {'bias': master['uuid']}
    path = night.manifest(
        [good, degraded], masters=[master], sequences=[night.sequence()],
        warnings=['the releases could not be read'],
        delivery={'tag': 'deliver/abc', 'staging_dir': '/staging'},
        pipeline={'config_hash': 'common'})
    out = load(capsys, path)
    assert 'loaded (uuid' in out and 'frame rows: insert 2' in out

    (record,) = night.rows('processed_load')
    assert (record['status'], record['night'], record['frozen'],
            record['kind'], record['delivery_tag']) == (
        'loaded', NIGHT_DATE, True, 'night', 'deliver/abc')
    assert (record['n_frames'], record['n_masters'], record['n_sequences'],
            record['n_sources']) == (2, 1, 1, 6)
    assert record['issues']['manifest_warnings'] == [
        'the releases could not be read']
    assert record['run'] is None and record['error'] is None

    a, b = night.rows('processed_table', 'rawfile')
    assert (a['raw_id'], a['proc_status'], a['is_current'], a['config_hash'],
            a['instrume'], a['nbadcol'], a['gain_e_adu'], a['cr_npix'],
            a['calib_fallback'], a['git_sha'], a['sky_level']) == (
        1, 'reduced', True, 'cfg1', 'SPLUSINST', 4, 2.5, 12, False, 'abc123',
        None)
    assert a['file_state'] == 'present' and a['frozen'] is False
    assert a['product_path'] == good['product']['path']
    assert a['checksum_sha256'] == good['product']['sha256']
    assert str(a['bias_uuid']) == master['uuid']
    assert a['stage_astrometry'] == 'solved'
    assert a['date_proc'] == utc('2025-11-08T09:00:00+00:00')
    assert a['metrics'] == good['metrics']
    assert (b['proc_status'], b['failflag'], b['nbadcol']) == (
        'reduced_degraded', 64, None)

    (row,) = night.rows('processed_master')
    assert (row['cal_type'], row['night'], row['source_nights'],
            row['n_combine'], row['is_current'], row['file_state']) == (
        'bias', NIGHT_DATE, [NIGHT_DATE], 9, True, 'present')
    assert [(i['rawfile'], i['raw_id'], i['accepted']) for i in night.rows(
        'processed_master_input', 'rawfile')] == [
        ('bias1.fits', 90, True), ('bias2.fits', None, False)]
    assert night.sources() == {good['catalog']['uuid']: 3,
                               degraded['catalog']['uuid']: 3}
    for table in ('processed_reproc', 'raw_problem'):
        assert night.rows(table) == []
    (sequence,) = night.rows('processed_polseq')
    assert sequence['is_current'] and sequence['n_pairs'] == 3


def test_the_same_manifest_again_is_a_no_op(night, capsys):
    path = night.manifest([night.frame('a')])
    load(capsys, path)
    before = night.rows('processed_load'), night.rows('processed_table')
    assert 'already loaded: nothing to do' in load(capsys, path)
    assert 'already loaded: nothing to do' in load(capsys, night.dir)
    assert 'already loaded: nothing to do' in load(capsys, '--dry-run', path)
    assert (night.rows('processed_load'),
            night.rows('processed_table')) == before
    # the re-check under the lock
    manifest = lp.read_manifest(path)
    assert lp.load_manifest(night.engine, manifest, night.schema, {}, {},
                            []) is None


def test_a_loaded_test_manifest_needs_no_flag_again(night, capsys,
                                                    monkeypatch):
    # NOTE: --allow-test works in one schema only: here the throwaway one.
    monkeypatch.setattr(lp, 'TEST_SCHEMA', night.schema)
    path = night.manifest([night.frame('a')], frozen=False)
    load(capsys, path, '--allow-test')
    assert 'already loaded: nothing to do' in load(capsys, path)
    (record,) = night.rows('processed_load')
    assert (record['status'], record['frozen']) == ('loaded', False)


def test_the_same_uuid_with_another_sha_is_rejected(night, capsys):
    path = night.manifest([night.frame('a')])
    load(capsys, path)
    before = night.rows('processed_load'), night.rows('processed_table')
    path.write_text(path.read_text() + '\n')
    out = load(capsys, path, expect=1)
    assert 'already loaded with another sha256' in out
    assert (night.rows('processed_load'),
            night.rows('processed_table')) == before


def test_two_loaders_at_once(night, capsys, tmp_path):
    frame = night.frame('a')
    manifest = lp.read_manifest(night.manifest([frame]))
    checks = lp.verify_files(manifest, tmp_path)
    headers = lp.read_headers(manifest, checks)
    results, errors = [], []

    def one():
        try:
            results.append(lp.load_manifest(
                night.engine, manifest, night.schema, checks, headers, []))
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=one) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not errors
    assert sorted(result is None for result in results) == [False, True]
    assert len(night.rows('processed_table')) == 1
    assert night.sources() == {frame['catalog']['uuid']: 3}


# -- supersede ---------------------------------------------------------------

def test_a_newer_manifest_supersedes(night, capsys):
    frames = [night.frame('a', catalog=False),
              night.frame('b', catalog=False)]
    old_a, old_b = frames[0]['product'], frames[1]['product']
    night.manifest(frames)
    load(capsys, night.dir)
    moved = night.keep(old_a, 'a_proc.fits.fz')
    new = [replacement(night, 'a'), replacement(night, 'b')]
    new[0]['product']['supersedes'] = old_a['uuid']
    night.next_manifest(new, superseded=[
        superseded(old_a, state='superseded', moved_to=moved),
        superseded(old_b)])
    out = load(capsys, night.dir)
    assert 'already loaded' in out

    rows = {str(r['produuid']): r for r in night.rows('processed_table')}
    a, b = rows[old_a['uuid']], rows[old_b['uuid']]
    assert (a['is_current'], a['file_state'], a['product_path']) == (
        False, 'superseded', moved)
    assert (b['is_current'], b['file_state'], b['product_path']) == (
        False, 'deleted', old_b['path'])
    assert night.current() == {'a.fits': new[0]['product']['uuid'],
                               'b.fits': new[1]['product']['uuid']}
    assert str(rows[new[0]['product']['uuid']]['supersedes']) == old_a['uuid']


def test_the_same_produuid_is_updated_in_place(night, capsys):
    frame = night.frame('a', catalog=False)
    night.manifest([frame])
    load(capsys, night.dir)
    (before,) = night.rows('processed_table')
    frame['product'] = header_product(night, 'a', frame['product']['uuid'],
                                      RESTAGE=1)
    frame['metrics'] = {'PIPECFG': 'again'}
    night.next_manifest([frame])
    load(capsys, night.dir)
    (after,) = night.rows('processed_table')
    assert after['id'] == before['id']
    assert after['is_current'] and after['config_hash'] == 'again'
    assert after['checksum_sha256'] != before['checksum_sha256']


def test_an_older_manifest_after_a_newer_one(night, capsys):
    frames = [night.frame('a', catalog=False),
              night.frame('c', catalog=False)]
    old_a, old_c = frames[0]['product'], frames[1]['product']
    older = night.manifest(frames, archived=True)
    moved = night.keep(old_a, 'a_proc.fits.fz')
    new = [replacement(night, 'a'), replacement(night, 'c')]
    newer = night.manifest(new, created=LATER, superseded=[
        superseded(old_a, state='superseded', moved_to=moved),
        superseded(old_c)])
    # NOTE: another file name loads that manifest alone.
    alone = night.dir / 'newer.json'
    shutil.copy2(newer, alone)
    load(capsys, alone)
    current = night.current()

    out = load(capsys, older)
    assert 'Stale entries skipped' in out
    assert night.current() == current
    rows = {str(r['produuid']): r for r in night.rows('processed_table')}
    # the kept version is loaded from superseded/, the deleted one is not
    kept = rows[old_a['uuid']]
    assert (kept['is_current'], kept['file_state'], kept['product_path']) == (
        False, 'superseded', moved)
    assert old_c['uuid'] not in rows and len(rows) == 3


def test_a_night_is_loaded_in_order(night, capsys):
    frame = night.frame('a', catalog=False)
    old = frame['product']
    night.manifest([frame])
    new = replacement(night, 'a')
    night.next_manifest([new], superseded=[superseded(old)])
    out = load(capsys, night.dir / 'manifest.json')
    assert 'Stale entries skipped' in out
    assert night.current() == {'a.fits': new['product']['uuid']}
    assert len(night.rows('processed_load')) == 2


def test_failed_attempts(night, capsys):
    frame = night.frame('a', catalog=False)
    product = frame['product']['uuid']
    night.manifest([frame])
    load(capsys, night.dir)

    # C != P: the delivered product stays current
    unknown = new_uuid()
    night.next_manifest([failed(night, 'a', product),
                         failed(night, 'n', unknown, raw=True)])
    out = load(capsys, night.dir)
    assert f'the current product {unknown} was never loaded' in out
    rows = night.rows('processed_table', 'rawfile', 'id')
    assert [(r['rawfile'], r['proc_status'], r['is_current'],
             r['produuid'] and str(r['produuid'])) for r in rows] == [
        ('a.fits', 'reduced', True, product),
        ('a.fits', 'failed', False, None),
        ('n.fits', 'failed', False, None)]

    # C null: the failed attempt is the current row
    night.next_manifest([failed(night, 'a', None)], created=LATEST)
    load(capsys, night.dir)
    rows = night.rows('processed_table', 'rawfile', 'id')
    assert [r['is_current'] for r in rows if r['rawfile'] == 'a.fits'] == [
        False, False, True]


def test_frozen_rows(night, capsys):
    frames = [night.frame('a', catalog=False),
              night.frame('b', catalog=False)]
    a, b = frames[0]['product'], frames[1]['product']
    night.manifest(frames)
    load(capsys, night.dir)
    night.sql('UPDATE {s}.processed_table SET frozen = true')
    before = {r['rawfile']: r for r in night.rows('processed_table')}

    # a: its file deleted; b: re-staged in place under the same PRODUUID
    restaged = dict(frames[1], product=header_product(night, 'b', b['uuid'],
                                                      RESTAGE=1))
    night.next_manifest([restaged], superseded=[superseded(a)])
    out = load(capsys, night.dir)
    assert 'pinned file deleted' in out

    rows = night.rows('processed_table', 'rawfile', 'id')
    old_a, old_b, new_b = rows
    changed = {name for name, value in old_a.items()
               if value != before['a.fits'][name]}
    assert changed == {'is_current', 'file_state'}
    changed = {name for name, value in old_b.items()
               if value != before['b.fits'][name]}
    assert changed == {'is_current'}
    assert new_b['is_current'] and not new_b['frozen']
    assert new_b['produuid'] == old_b['produuid']
    record = night.rows('processed_load', 'created_utc')[-1]
    assert 'pinned file deleted' in record['issues']['pinned_deleted'][0]


# -- bad files ----------------------------------------------------------------

def test_a_bad_raw_frame(night, capsys):
    bad = night.frame('a', status='failed', failflag=1, product=False)
    night.manifest([bad])
    load(capsys, night.dir)
    (row,) = night.rows('raw_problem')
    assert (row['raw_path'], row['raw_id'], row['status'], row['failflag'],
            row['reason'], row['detected_by']) == (
        bad['rawpath'], 1, 'suspect', 1, 'HEADER_UNREADABLE', 'loader')
    assert night.rows('processed_reproc') == []

    # a verifier's `corrupted` stays; a `cleared` one is suspected again
    for created, state, expected in (
            (LATER, 'corrupted', 'corrupted'), (LATEST, 'cleared', 'suspect')):
        night.sql('UPDATE {s}.raw_problem SET status = :state', state=state)
        night.next_manifest([bad], created=created)
        load(capsys, night.dir)
        assert night.rows('raw_problem')[0]['status'] == expected

    # checked after the manifest was written: left alone
    night.sql("UPDATE {s}.raw_problem SET status = 'cleared', "
              'checked_at = now()')
    night.next_manifest([bad], created='2025-11-11T10:00:00Z')
    load(capsys, night.dir)
    assert night.rows('raw_problem')[0]['status'] == 'cleared'


def test_bad_derivatives(night, capsys):
    mapped = night.frame('a', catalog=False)
    unmapped = night.frame('b', raw=False, catalog=False)
    for name in ('a_proc.fits.fz', 'b_proc.fits.fz'):
        (night.dir / name).unlink()
    master, sequence = night.master(), night.sequence()
    master['sha256'] = sequence['sha256'] = '0' * 64
    night.manifest([mapped, unmapped], masters=[master],
                   sequences=[sequence])
    out = load(capsys, night.dir)
    assert lp.UNMAPPED_REQUEST in out

    requests = night.rows('processed_reproc', 'kind')
    assert [(r['kind'], r['rawpath'], r['raw_id'], str(r['uuid']), r['status'])
            for r in requests] == [
        ('frame', mapped['rawpath'], 1, mapped['product']['uuid'], 'pending'),
        ('master', None, None, master['uuid'], 'pending'),
        ('sequence', None, None, sequence['uuid'], 'pending')]
    a, b = night.rows('processed_table', 'rawfile')
    assert a['file_state'] is None and a['nbadcol'] is None
    assert str(a['produuid']) == mapped['product']['uuid']
    assert b['raw_id'] is None
    (row,) = night.rows('processed_master')
    assert row['file_state'] is None

    # the same requests are not queued twice
    night.next_manifest([mapped, unmapped], masters=[master],
                        sequences=[sequence])
    load(capsys, night.dir)
    assert len(night.rows('processed_reproc')) == 3


# -- failures -----------------------------------------------------------------

def test_a_failure_mid_transaction_writes_nothing(night, capsys, monkeypatch):
    path = night.manifest([night.frame('a', status='failed', failflag=1,
                                       product=False),
                           night.frame('b')], masters=[night.master()],
                          warnings=['w'])

    def boom(*args):
        raise RuntimeError('boom')
    monkeypatch.setattr(lp, 'write_requests', boom)
    out = load(capsys, path, expect=2)
    assert 'Failed' in out and 'boom' in out
    (record,) = night.rows('processed_load')
    assert (record['status'], record['error'], record['night']) == (
        'rejected', 'RuntimeError: boom', NIGHT_DATE)
    assert record['issues'] == {'manifest_warnings': ['w']}
    for table in ('processed_table', 'processed_master', 'raw_problem'):
        assert night.rows(table) == []

    monkeypatch.undo()
    monkeypatch.setattr(lp, 'REPO_ROOT', night.dir.parents[1])
    load(capsys, path)
    (record,) = night.rows('processed_load')
    assert (record['status'], record['error']) == ('loaded', None)
    assert len(night.rows('processed_table')) == 2


def test_later_manifests_follow_a_rejected_one(night, capsys):
    one = night.frame('a', catalog=False)
    two = night.frame('b', catalog=False)
    # two frames with one PRODUUID: the database refuses the second
    two['product'] = night.product('b', one['product']['uuid'])
    two['current_product_uuid'] = one['product']['uuid']
    night.manifest([one, two])
    night.next_manifest([night.frame('c', catalog=False)])
    out = load(capsys, night.dir, expect=2)
    assert 'IntegrityError' in out and 'duplicate key' in out
    assert [r['status'] for r in night.rows(
        'processed_load', 'created_utc')] == ['rejected', 'loaded']
    assert [r['rawfile'] for r in night.rows('processed_table')] == ['c.fits']


@pytest.mark.parametrize('top, message', [
    ({'frozen': False}, '"frozen" is false'),
    ({'complete': False}, '"complete" is not true'),
    ({'schema': 'robo43-manifest/9'}, '"schema"')])
def test_a_structural_fault_is_recorded(night, capsys, top, message):
    path = night.manifest([night.frame('a')], **top)
    assert message in load(capsys, path, expect=1)
    (record,) = night.rows('processed_load')
    assert record['status'] == 'rejected' and message in record['error']
    assert record['night'] == NIGHT_DATE
    assert night.rows('processed_table') == []


# -- masters ------------------------------------------------------------------

def test_masters_are_upserted(night, capsys):
    master = {**night.master(), 'inputs': [{'rawfile': 'x.fits',
                                            'accepted': True}]}
    good = master['sha256']
    night.manifest([], masters=[dict(master, sha256='0' * 64)])
    load(capsys, night.dir)
    (first,) = night.rows('processed_master')
    assert first['file_state'] is None

    # listed again: the first row stays, a file that was bad is healed
    night.next_manifest([], masters=[dict(master, sha256=good,
                                          night='20251108')])
    load(capsys, night.dir)
    (row,) = night.rows('processed_master')
    assert (row['file_state'], row['night'], row['manifest_uuid']) == (
        'present', first['night'], first['manifest_uuid'])
    assert len(night.rows('processed_master_input')) == 1

    night.next_manifest([], created=LATEST, superseded=[
        superseded(master, 'master', 'kept')])
    load(capsys, night.dir)
    (row,) = night.rows('processed_master')
    assert (row['is_current'], row['file_state'], row['path']) == (
        False, 'kept', master['path'])


def test_an_unknown_file_state_is_stored(night, capsys):
    frame = night.frame('a', catalog=False)
    night.manifest([frame])
    load(capsys, night.dir)
    night.next_manifest([], superseded=[superseded(
        frame['product'], state='on-tape', moved_to='/tape')])
    out = load(capsys, night.dir)
    assert "unknown file_state 'on-tape'" in out
    assert 'moved_to is ignored' in out
    (row,) = night.rows('processed_table')
    assert (row['file_state'], row['is_current'], row['product_path']) == (
        'on-tape', False, frame['product']['path'])


# -- resolve and status -------------------------------------------------------

def test_resolve(night, capsys):
    unmapped = night.frame('a', raw=False, catalog=False)
    unreadable = night.frame('u', raw=False, status='failed', failflag=2,
                             product=False)
    mapped = night.frame('m', catalog=False)
    (night.dir / 'm_proc.fits.fz').unlink()
    frozen = night.frame('z', raw=False, catalog=False)
    master = {**night.master(), 'source_nights': [NIGHT],
              'inputs': [{'rawfile': 'x.fits', 'accepted': True}]}
    night.manifest([unmapped, unreadable, mapped, frozen], masters=[master])
    load(capsys, night.dir)
    night.sql("UPDATE {s}.processed_table SET frozen = true "
              "WHERE rawfile = 'z.fits'")
    night.sql('INSERT INTO {s}.processed_polseq (is_current, night, instrume) '
              "VALUES (true, '2025-11-07', 'SPLUSINST')")
    night.sql('INSERT INTO {s}.processed_polframe (seq_id, frame, rawfile) '
              "SELECT seq_id, 0, 'p.fits' FROM {s}.processed_polseq")
    # a raw re-sync: the row goes, then comes back under another id
    (m,) = [r for r in night.database.raw if r['rawfile'] == 'm.fits']
    night.sql('DELETE FROM {s}.primary_table WHERE id = :id', id=m['id'])
    assert night.rows('processed_reproc')[0]['raw_id'] is None

    night.insert_raw({**m, 'id': 70})
    for number, stem in ((71, 'a'), (72, 'u'), (73, 'x'), (74, 'p'),
                         (75, 'z')):
        night.raw(stem, number)
    out = load(capsys, '--resolve', '-s', night.schema)
    assert 'processed_table: 4 raw_id filled, 0 still NULL' in out

    ids = {r['rawfile']: r['raw_id'] for r in night.rows('processed_table')}
    assert ids == {'a.fits': 71, 'u.fits': 72, 'm.fits': 70, 'z.fits': 75}
    assert night.rows('processed_master_input')[0]['raw_id'] == 73
    assert night.rows('processed_polframe')[0]['raw_id'] == 74
    assert night.rows('processed_reproc')[0]['raw_id'] == 70
    assert night.rows('raw_problem')[0]['raw_id'] == 72


def test_every_load_resolves(night, capsys):
    night.manifest([night.frame('a', raw=False, catalog=False)])
    load(capsys, night.dir)
    night.raw('a', 5)
    night.next_manifest([night.frame('b', catalog=False)])
    load(capsys, night.dir)
    assert {r['rawfile']: r['raw_id']
            for r in night.rows('processed_table')}['a.fits'] == 5


def other_night(night, root, name='20251108'):
    """A second night on the same server."""
    other = PgNight(root / 'other', night.engine, night.schema)
    shutil.rmtree(other.dir)
    other.dir = other.dir.parent / name
    (other.dir / 'calib').mkdir(parents=True)
    plain = other.manifest
    other.manifest = lambda frames=(), **kwargs: plain(
        frames, **{'night': name, **kwargs})
    return other


def unresolved(night):
    """{table: the raw names or paths of its rows without a raw frame}."""
    return {
        table: {r[column] for r in night.rows(table) if r['raw_id'] is None}
        for table, column in (
            ('processed_table', 'rawfile'),
            ('processed_master_input', 'rawfile'),
            ('processed_polframe', 'rawfile'),
            ('processed_reproc', 'rawpath'), ('raw_problem', 'raw_path'))}


def test_a_load_resolves_its_night_only(night, capsys, tmp_path):
    other = other_night(night, tmp_path)
    nights = (night, '20251107', 'a'), (other, '20251108', 'b')
    paths = {}
    for number, (one, name, tag) in enumerate(nights, 1):
        paths[tag] = {stem: f'/raw/{name}/{stem}_{tag}.fits'
                      for stem in 'fmuxp'}
        # f: a frame without a raw row; u: an unreadable one; m: a bad
        # product of a mapped one, whose raw row goes and comes back
        frames = [one.frame(f'f_{tag}', raw=False, catalog=False),
                  one.frame(f'u_{tag}', raw=False, status='failed',
                            failflag=2, product=False),
                  one.frame(f'm_{tag}', raw=False, catalog=False)]
        for frame, stem in zip(frames, 'fum'):
            frame['rawpath'] = paths[tag][stem]
        one.insert_raw({'id': number, 'rawfile': f'm_{tag}.fits',
                        'instrume': 'SPLUSINST', 'raw_path': paths[tag]['m'],
                        'date_obs': '2025-11-08T01:00:00'})
        (one.dir / f'm_{tag}_proc.fits.fz').unlink()
        # NOTE: the master of the second night says it is of the first one:
        # it is still the second load that wrote it.
        master = {**one.master(), 'night': '20251107',
                  'source_nights': [name],
                  'inputs': [{'rawfile': f'x_{tag}.fits', 'accepted': True}]}
        one.manifest(frames, masters=[master])
        load(capsys, one.dir)
        night.sql('INSERT INTO {s}.processed_polseq (uuid, is_current, night, '
                  "instrume) VALUES (:uid, true, :night, 'SPLUSINST')",
                  uid=new_uuid(), night=name)
        night.sql('INSERT INTO {s}.processed_polframe (seq_id, frame, '
                  'rawfile) SELECT max(seq_id), 0, :rawfile '
                  'FROM {s}.processed_polseq', rawfile=f'p_{tag}.fits')
    night.sql('DELETE FROM {s}.primary_table')

    number = 100
    for tag in 'ab':
        for stem, path in paths[tag].items():
            number += 1
            night.insert_raw({
                'id': number, 'rawfile': f'{stem}_{tag}.fits',
                'instrume': 'SPLUSINST', 'raw_path': path,
                'date_obs': '2025-11-08T01:00:00'})
    before = unresolved(night)
    assert all({value[-6] for value in values} == {'a', 'b'}
               for values in before.values()), before

    other.next_manifest([])
    load(capsys, other.dir)
    after = unresolved(night)
    for table, values in before.items():
        assert after[table] == {v for v in values if v.endswith('_a.fits')}, (
            table)

    load(capsys, '--resolve', '-s', night.schema)
    assert not any(unresolved(night).values())


def test_a_sweep_of_two_nights(night, capsys, tmp_path, monkeypatch, engine):
    other = other_night(night, tmp_path)
    spool = tmp_path / 'spool'
    spool.mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(spool))
    write_config(tmp_path, night.schema, source_tablespace=TABLESPACE,
                 output_roots=[str(night.dir.parents[1]),
                               str(other.dir.parents[1])])
    night.manifest([night.frame('a', raw=False)])
    night.raw('a', 1)
    other.manifest([other.frame('b', raw=False)])
    other.insert_raw({'id': 2, 'rawfile': 'b.fits', 'instrume': 'SPLUSINST',
                      'raw_path': '/raw/20251107/b.fits', 'date_obs': None})
    out = load(capsys, '--sweep')
    assert '2 night directories' in out and '2 loaded, 0 already' in out
    assert f'{night.schema}.processed_table: 0 raw_id filled' in out
    assert [r['status']
            for r in night.rows('processed_load')] == ['loaded'] * 2
    assert sum(night.sources().values()) == 6
    assert '0 loaded, 2 already loaded' in load(capsys, '--sweep')
    assert list(spool.iterdir()) == []
    # the disk that is watched is that of the real tablespace
    assert lp.tablespace_path(engine, TABLESPACE).endswith(TABLESPACE)
    assert lp.tablespace_path(engine, 'pg_default') is None


def test_a_frame_mapped_by_night(night, capsys):
    frame = night.frame('a', raw=False, status='failed', failflag=1,
                        product=False)
    night.raw('a', 8, f'/legacy/{NIGHT}/a.fits')
    night.manifest([frame])
    load(capsys, night.dir)
    # raw_problem names the raw row's path, which robo43 selects by
    (row,) = night.rows('raw_problem')
    assert row['raw_path'] == f'/legacy/{NIGHT}/a.fits'
    assert night.rows('processed_table')[0]['rawpath'] == frame['rawpath']


def test_status(night, capsys):
    bad = night.frame('a', catalog=False)
    (night.dir / 'a_proc.fits.fz').unlink()
    night.manifest([bad, night.frame('u', status='failed', failflag=1,
                                     product=False)],
                   warnings=['a warning of robo43'])
    load(capsys, night.dir)
    night.next_manifest([], frozen=False)
    load(capsys, night.dir, expect=1)

    for argv in (['--status'], ['--status', '-s', night.schema, NIGHT]):
        out = load(capsys, *argv)
        assert ' loaded at ' in out and ' rejected at ' in out
        assert ('listed: 2 frames, 0 masters, 0 sequences; product rows: 2'
                in out)
        assert 'error: "frozen" is false' in out
        assert 'bad_files 1, bad_raw 1, manifest_warnings 1' in out
        assert 'warning: a warning of robo43' in out
        assert 'processed_reproc): pending 1' in out
        assert 'Raw problems (raw_problem): suspect 1' in out
    out = load(capsys, '--status', '20200101')
    assert 'night 2020-01-01: 0 manifests' in out
    assert 'of the night (processed_reproc): none' in out


def test_a_single_broken_older_manifest(night, capsys):
    night.manifest([night.frame('a')])
    (night.dir / 'manifests').mkdir()
    (night.dir / 'manifests' / 'x.json').write_text('{')
    load(capsys, night.dir, expect=1)
    (record,) = night.rows('processed_load')
    assert record['status'] == 'loaded'


# -- partitions -------------------------------------------------------------

def relations(night, name):
    """{relation: tablespace name or None} of a table and its indexes."""
    with night.engine.connect() as conn:
        return dict(conn.execute(text(
            'SELECT c.relname, t.spcname FROM pg_class AS c '
            'LEFT JOIN pg_tablespace AS t ON t.oid = c.reltablespace '
            'WHERE c.oid = CAST(:name AS regclass) OR c.oid IN '
            '(SELECT indexrelid FROM pg_index '
            'WHERE indrelid = CAST(:name AS regclass))'),
            {'name': f'{night.schema}.{name}'}).all())


def test_partitions_are_in_the_tablespace_and_revoked(night, capsys):
    role = night.scalar(
        "SELECT count(*) FROM pg_roles WHERE rolname = 'wuilna_ro'")
    if role:
        # as dev: new tables are granted to the web role
        night.sql('ALTER DEFAULT PRIVILEGES IN SCHEMA {s} '
                  'GRANT SELECT ON TABLES TO wuilna_ro')
        night.sql('CREATE TABLE {s}.control (x int)')
        assert night.scalar("SELECT has_table_privilege('wuilna_ro', "
                            "'{s}.control', 'SELECT')")
    night.manifest([night.frame('a')])
    load(capsys, night.dir)

    found = relations(night, PARTITION)
    assert len(found) == 4 and PARTITION in found
    assert set(found.values()) == {TABLESPACE}
    assert night.scalar(
        'SELECT c.relkind = :kind AND i.inhparent = CAST(:parent AS regclass) '
        'FROM pg_class AS c JOIN pg_inherits AS i ON i.inhrelid = c.oid '
        'WHERE c.oid = CAST(:name AS regclass)', kind='r',
        parent=f'{night.schema}.processed_source',
        name=f'{night.schema}.{PARTITION}')
    # the small tables stay in the default tablespace
    for name in ('processed_table', 'processed_catalog'):
        assert set(relations(night, name).values()) == {None}
    if role:
        for web in ('wuilna_ro', 'wuilna_sql'):
            if night.scalar('SELECT count(*) FROM pg_roles '
                            'WHERE rolname = :r', r=web):
                assert not night.scalar(
                    f"SELECT has_table_privilege('{web}', "
                    f"'{night.schema}.{PARTITION}', 'SELECT')")
    assert lp.ensure_partition(night.engine, night.schema, NIGHT_DATE,
                               TABLESPACE) is False


def test_without_a_tablespace_the_default_is_used(night, capsys):
    write_config(night.dir.parents[1], night.schema)
    night.manifest([night.frame('a')])
    load(capsys, night.dir)
    found = relations(night, PARTITION)
    assert len(found) == 4 and set(found.values()) == {None}


def test_a_dry_run_makes_no_partition(night, capsys):
    path = night.manifest([night.frame('a')])
    assert '3 sources to load' in load(capsys, '--dry-run', path)
    assert night.scalar(f"SELECT to_regclass('{{s}}.{PARTITION}')") is None
    assert night.rows('processed_catalog') == []


# -- sources ----------------------------------------------------------------

def test_sources_are_loaded_once(night, capsys):
    frames = [night.frame('a'), night.frame('b')]
    path = night.manifest(frames)
    assert 'sources loaded: 6' in load(capsys, path)
    before = night.sources()
    load(capsys, path)
    load(capsys, night.dir)
    assert night.sources() == before and sum(before.values()) == 6
    (record,) = night.rows('processed_load')
    assert record['n_sources'] == 6
    assert 'product rows: 2; sources: 6' in load(capsys, '--status')

    # the same files listed again: nothing is copied
    night.next_manifest(frames)
    assert 'already loaded 2; sources loaded: 0' in load(capsys, night.dir)
    assert night.sources() == before
    assert [r['n_sources'] for r in night.rows(
        'processed_load', 'created_utc')] == [6, 0]


def test_the_values_in_the_database(night, capsys):
    frame = night.frame('a', catalog=False)
    nan, inf = np.nan, np.inf
    frame['catalog'] = night.catalog('a', drop=('SKY_FIT',), values={
        'FWHM': [nan, inf, -inf], 'RA_deg': [150.1234567890123, nan, 1.0],
        'GAIA_SOURCE_ID': [-1, 6123456789012345678, 7],
        'FLUX_AUTO': [0.1, 1e38, 1e-45], 'FLAGS': [1, 2, 3]})
    night.manifest([frame])
    out = load(capsys, night.dir)
    assert 'Catalogues lacking columns (stored NULL): 1' in out

    rows = night.rows('processed_source', 'number')
    (cat,) = night.rows('processed_catalog')
    (product,) = night.rows('processed_table')
    assert [r['number'] for r in rows] == [1, 2, 3]
    assert {(str(r['cat_uuid']), r['frame_id'], r['night']) for r in rows} == {
        (frame['catalog']['uuid'], product['id'], NIGHT_DATE)}
    assert [r['FWHM'] for r in rows] == [None, None, None]
    assert [r['SKY_FIT'] for r in rows] == [None, None, None]
    assert [r['GAIA_SOURCE_ID'] for r in rows] == [
        None, 6123456789012345678, 7]
    assert [r['RA_deg'] for r in rows] == [150.1234567890123, None, 1.0]
    for row, value in zip(rows, [0.1, 1e38, 1e-45]):
        assert np.float32(row['FLUX_AUTO']) == np.float32(value)
    assert [r['FLAGS'] for r in rows] == [1, 2, 3]
    assert not {'MAG_AUTO', 'MAGERR_AUTO_CAL', 'MAG_PSF'} & set(rows[0])

    assert (cat['frame_id'], cat['is_current'], cat['frozen'],
            cat['sources_loaded'], cat['n_sources'], cat['night'],
            cat['file_state']) == (
        product['id'], True, False, True, 3, NIGHT_DATE, 'present')
    assert cat['path'] == frame['catalog']['path']
    assert cat['sha256'] == frame['catalog']['sha256']
    assert cat['ra_cen'] == pytest.approx(CENTRE[0], abs=1e-9)
    assert cat['dec_cen'] == pytest.approx(CENTRE[1], abs=1e-9)
    assert (cat['imnaxis1'], cat['imnaxis2'], cat['fluxunit'],
            cat['zpmeth'], cat['zpaper']) == (
        101, 201, 'electron', 'gaia_xp', '6.0')
    assert cat['apcor'][3:] == [0.0, None]
    assert cat['cards']['CATUUID'] == frame['catalog']['uuid']
    assert cat['cards']['CTYPE1'] == 'RA---TAN'


def test_the_magnitudes_come_back_from_the_database(night, capsys):
    """Contract section 5a: what is not stored is recomputed within 1e-5 mag."""
    n = 500
    frame = night.frame('a', catalog=False)
    frame['catalog'] = night.catalog('a', n=n)
    night.manifest([frame])
    load(capsys, night.dir)
    rows = night.rows('processed_source', 'number')
    (cat,) = night.rows('processed_catalog')
    with fits.open(frame['catalog']['path']) as hdul:
        file = {name: np.array(hdul['CATALOG'].data[name], float)
                for name in CONTRACT_COLUMNS}
    assert len(rows) == n

    def column(name):
        return np.array([np.nan if r[name] is None else r[name]
                         for r in rows], float)

    def close(found, expected, tolerance=1e-5):
        np.testing.assert_allclose(found, expected, rtol=0, atol=tolerance)

    xs = (column('X_IMAGE') - 1 - cat['imnaxis1'] / 2) / (cat['imnaxis1'] / 2)
    ys = (column('Y_IMAGE') - 1 - cat['imnaxis2'] / 2) / (cat['imnaxis2'] / 2)
    colour = column('BP_RP_ZP')
    assert np.isnan(colour[-1])
    for psf, zpsrc, zp, coefficients, slope, pivot in (
            (False, 'ZPSRC', 'zp', 'zpsf', 'zpcolb', 'zpcolc0'),
            (True, 'ZPSRC_PSF', 'zppsf', 'zpps', 'zppcolb', 'zppcolc0')):
        c = cat[coefficients]
        surface = (c[0] * xs + c[1] * ys + c[2] * xs**2 + c[3] * xs * ys
                   + c[4] * ys**2)
        term = np.where(np.isfinite(colour),
                        cat[slope] * (colour - cat[pivot]), 0.0)
        close(cat[zp] + surface + term, column(zpsrc))

    bands = ['AUTO', 'PSF', *(f'APER_{i}' for i in range(1, 6))]
    for band in bands:
        psf = band == 'PSF'
        stem, _, i = band.partition('_')
        cal = f'MAG_{stem}_CAL' + (f'_{i}' if i else '')
        flux = column(f'FLUX_{band}')
        zpsrc = column('ZPSRC_PSF' if psf else 'ZPSRC')
        factor = 2.5 / np.log(10) if psf else 1.0857
        magerr = factor * column(f'FLUXERR_{band}') / flux
        close(column(cal) - zpsrc + cat['zpinst'], file[f'MAG_{band}'])
        close(magerr, file[f'MAGERR_{band}'])
        close(np.sqrt(magerr**2 + cat['zppsferr' if psf else 'zperr']**2),
              file[cal.replace('MAG_', 'MAGERR_')])
        np.testing.assert_allclose(10 ** (-0.4 * (column(cal) - zpsrc)),
                                   flux, rtol=1e-5)


def restage(night, frame, stem='a'):
    """The same PRODUUID again, with a new catalogue (an in-place stage)."""
    uid = frame['product']['uuid']
    new = dict(frame, product=header_product(night, stem, uid, RESTAGE=1))
    new['catalog'] = night.catalog(stem)
    return new


@pytest.mark.parametrize('pinned', [None, 'released', 'frozen'])
def test_a_new_catuuid_replaces_the_sources(night, capsys, pinned):
    frame = night.frame('a')
    old = frame['catalog']['uuid']
    night.manifest([frame])
    load(capsys, night.dir)
    if pinned == 'released':
        night.release(old)
    elif pinned == 'frozen':
        night.sql('UPDATE {s}.processed_catalog SET frozen = true')
    before = night.catalogs()[old]

    new = restage(night, frame)
    night.next_manifest([new])
    load(capsys, night.dir)
    catalogs = night.catalogs()
    cuid = new['catalog']['uuid']
    assert (catalogs[cuid]['is_current'], catalogs[cuid]['sources_loaded']) == (
        True, True)
    assert catalogs[cuid]['frame_id'] == before['frame_id']
    assert catalogs[old]['is_current'] is False
    assert catalogs[old]['sources_loaded'] is bool(pinned)
    assert night.sources() == ({old: 3, cuid: 3} if pinned else {cuid: 3})
    if pinned == 'frozen':
        assert {k for k, v in catalogs[old].items() if v != before[k]} == {
            'is_current'}


def test_a_frozen_product_restaged(night, capsys):
    frame = night.frame('a')
    old = frame['catalog']['uuid']
    night.manifest([frame])
    load(capsys, night.dir)
    night.sql('UPDATE {s}.processed_table SET frozen = true')
    night.sql('UPDATE {s}.processed_catalog SET frozen = true')
    before = night.catalogs()[old]
    new = restage(night, frame)
    night.next_manifest([new])
    load(capsys, night.dir)
    catalogs = night.catalogs()
    cuid = new['catalog']['uuid']
    assert catalogs[cuid]['frame_id'] != before['frame_id']
    assert catalogs[cuid]['is_current'] and not catalogs[old]['is_current']
    assert night.sources() == {old: 3, cuid: 3}
    assert {k for k, v in catalogs[old].items() if v != before[k]} == {
        'is_current'}


@pytest.mark.parametrize('pinned, state', [
    pytest.param(None, 'deleted', id='deleted-not-released-deletes'),
    pytest.param('released', 'deleted', id='deleted-released-keeps'),
    pytest.param('frozen', 'deleted', id='deleted-frozen-keeps'),
    pytest.param(None, 'superseded', id='moved-not-released-deletes'),
    pytest.param('released', 'superseded', id='moved-released-keeps'),
    pytest.param('frozen', 'superseded', id='moved-frozen-keeps'),
    pytest.param(None, 'on-tape', id='unknown-state-not-released-deletes'),
    pytest.param('released', 'on-tape', id='unknown-state-released-keeps')])
def test_a_superseded_catalogue(night, capsys, pinned, state):
    frame = night.frame('a')
    old = frame['catalog']
    night.manifest([frame])
    load(capsys, night.dir)
    if pinned == 'released':
        night.release(old['uuid'])
    elif pinned == 'frozen':
        night.sql('UPDATE {s}.processed_catalog SET frozen = true')
    before = night.catalogs()[old['uuid']]

    more = {}
    if state == 'superseded':
        more['moved_to'] = night.keep(old, 'a_cat.fits')
    new = replacement(night, 'a')
    new['catalog'] = night.catalog('a')
    night.next_manifest([new], superseded=[
        superseded(frame['product']),
        superseded(old, 'catalog', state, **more)])
    load(capsys, night.dir)

    row = night.catalogs()[old['uuid']]
    kept = bool(pinned)
    assert (row['is_current'], row['file_state'], row['sources_loaded']) == (
        False, state, kept)
    assert row['path'] == more.get('moved_to', old['path'])
    assert night.sources() == {
        new['catalog']['uuid']: 3, **({old['uuid']: 3} if kept else {})}
    if pinned == 'frozen':
        assert {k for k, v in row.items() if v != before[k]} <= {
            'is_current', 'file_state', 'path'}


def test_a_catalogue_superseded_without_successor(night, capsys):
    frame = night.frame('a')
    night.manifest([frame])
    load(capsys, night.dir)
    night.next_manifest([], superseded=[
        superseded(frame['catalog'], 'catalog')])
    load(capsys, night.dir)
    (row,) = night.rows('processed_catalog')
    assert (row['is_current'], row['sources_loaded']) == (False, False)
    assert night.sources() == {}


def two_versions(night):
    """
    An older manifest and the newer one that replaced its product and
    catalogue, both old files kept so that they still verify.
    """
    old = night.frame('a')
    older = night.manifest([old], archived=True)
    moved = {
        'product': night.keep(old['product'], 'a_proc.fits.fz'),
        'catalog': night.keep(old['catalog'], 'a_cat.fits')}
    new = replacement(night, 'a')
    new['catalog'] = night.catalog('a')
    newer = night.manifest([new], created=LATER, superseded=[
        superseded(old[kind], kind, 'superseded', moved_to=moved[kind])
        for kind in ('product', 'catalog')])
    return older, newer, old, new


def test_an_older_manifest_loads_no_sources(night, capsys):
    older, newer, old, new = two_versions(night)
    alone = night.dir / 'newer.json'
    shutil.copy2(newer, alone)
    load(capsys, alone)
    out = load(capsys, older)
    assert 'no sources (older manifest) 1; sources loaded: 0' in out
    catalogs = night.catalogs()
    row = catalogs[old['catalog']['uuid']]
    assert (row['is_current'], row['sources_loaded'], row['file_state'],
            row['n_sources']) == (False, False, 'superseded', 3)
    assert catalogs[new['catalog']['uuid']]['is_current']
    assert night.sources() == {new['catalog']['uuid']: 3}
    record = [r for r in night.rows('processed_load')
              if r['manifest_path'] == str(older)]
    assert record[0]['n_sources'] == 0


def test_what_a_later_manifest_supersedes_is_not_copied(night, capsys,
                                                        monkeypatch):
    _, _, old, new = two_versions(night)
    copied, copy_sources = [], lp.copy_sources

    def counting(conn, schema, cat_uuid, *args):
        copied.append(str(cat_uuid))
        copy_sources(conn, schema, cat_uuid, *args)
    monkeypatch.setattr(lp, 'copy_sources', counting)
    out = load(capsys, night.dir)
    assert 'no sources (superseded later) 1' in out
    assert copied == [new['catalog']['uuid']]
    row = night.catalogs()[old['catalog']['uuid']]
    assert (row['is_current'], row['sources_loaded']) == (False, False)
    assert night.sources() == {new['catalog']['uuid']: 3}


def test_a_catalogue_without_required_columns(night, capsys):
    frame = night.frame('a', catalog=False)
    frame['catalog'] = night.catalog('a', drop=('DEC_deg',))
    night.manifest([frame])
    out = load(capsys, night.dir)
    assert 'missing required column(s): DEC_deg' in out
    assert night.rows('processed_catalog') == [] and night.sources() == {}
    (request,) = night.rows('processed_reproc')
    assert (request['kind'], str(request['uuid'])) == (
        'frame', frame['catalog']['uuid'])
    assert len(night.rows('processed_table')) == 1


def test_a_rollback_leaves_no_sources(night, capsys, monkeypatch):
    path = night.manifest([night.frame('a'), night.frame('b')])

    def boom(*args):
        raise RuntimeError('boom')
    monkeypatch.setattr(lp, 'write_requests', boom)
    load(capsys, path, expect=2)
    # the partition was made in its own transaction and stays, empty
    assert night.scalar(f'SELECT count(*) FROM {{s}}.{PARTITION}') == 0
    for table in ('processed_table', 'processed_catalog',
                  'processed_source'):
        assert night.rows(table) == []
    (record,) = night.rows('processed_load')
    assert (record['status'], record['n_sources']) == ('rejected', None)

    monkeypatch.undo()
    monkeypatch.setattr(lp, 'REPO_ROOT', night.dir.parents[1])
    load(capsys, path)
    assert sum(night.sources().values()) == 6


def test_a_copy_that_fails_rejects_the_manifest(night, capsys, monkeypatch):
    path = night.manifest([night.frame('a')])
    copy_sources = lp.copy_sources

    def twice(*args):
        copy_sources(*args)
        copy_sources(*args)
    monkeypatch.setattr(lp, 'copy_sources', twice)
    out = load(capsys, path, expect=2)
    assert 'UniqueViolation: duplicate key' in out
    assert night.sources() == {}
    assert night.rows('processed_load')[0]['status'] == 'rejected'


def test_a_catalogue_left_without_sources_gets_them_when_listed_again(
        night, capsys):
    frame = night.frame('a')
    night.manifest([frame])
    load(capsys, night.dir)
    night.sql('UPDATE {s}.processed_catalog '
              'SET is_current = false, sources_loaded = false')
    night.sql('DELETE FROM {s}.processed_source')
    night.next_manifest([frame])
    assert 'sources loaded: 3' in load(capsys, night.dir)
    (row,) = night.rows('processed_catalog')
    assert (row['is_current'], row['sources_loaded']) == (True, True)
    assert night.sources() == {frame['catalog']['uuid']: 3}


@pytest.mark.parametrize('how', ['loaded', 'rejected', 'stopped'])
def test_no_spool_is_left(night, capsys, monkeypatch, tmp_path, how):
    spool = tmp_path / 'spool'
    spool.mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(spool))
    seen = []

    def end(*args):
        seen.extend(spool.glob(f'{lp.spool_prefix()}*/*.csv'))
        if how == 'rejected':
            raise RuntimeError('boom')
        if how == 'stopped':
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(1)
    monkeypatch.setattr(lp, 'write_requests', end)
    path = night.manifest([night.frame('a')])
    if how == 'stopped':
        with pytest.raises(SystemExit):
            lp.main([str(path)])
        assert night.rows('processed_load') == [] and night.sources() == {}
    else:
        load(capsys, path, expect=0 if how == 'loaded' else 2)
    assert len(seen) == 1
    assert list(spool.iterdir()) == []


# -- polarimetry --------------------------------------------------------------

CHILDREN = ('processed_polframe', 'processed_polsrc', 'processed_polaper',
            'processed_polpos')
FULL = [8, 3, 6, 48]
NONE = [0, 0, 0, 0]
POL_FILE = 'polarimetry/obj_pol.fits'


def sequences(night):
    """{uuid: processed_polseq row} of the rows with a uuid."""
    return {str(r['uuid']): r for r in night.rows('processed_polseq')
            if r['uuid']}


def child_counts(night, row):
    return [night.scalar(f'SELECT count(*) FROM {{s}}.{table} '
                         'WHERE seq_id = :i', i=row['seq_id'])
            for table in CHILDREN]


def release_sequence(night, uid):
    night.sql("INSERT INTO {s}.processed_release (name) VALUES ('p1')")
    night.sql('INSERT INTO {s}.processed_release_polseq (release_id, seq_id) '
              'SELECT r.release_id, q.seq_id FROM {s}.processed_release AS r, '
              '{s}.processed_polseq AS q WHERE q.uuid = :u', u=uid)


def new_version(night, old, name='obj', **options):
    """Keep the file of `old` and write the next version under its name."""
    moved = night.keep(old, f'polarimetry/{name}_pol.fits')
    return night.sequence(name, **options), moved


def test_a_sequence_is_loaded(night, capsys):
    entry = night.sequence()
    night.manifest([], sequences=[entry])
    out = load(capsys, night.dir)
    assert ('sequences: insert 1; rows loaded: 8 polframe, 3 polsrc, '
            '6 polaper, 48 polpos') in out

    (row,) = night.rows('processed_polseq')
    assert (row['is_current'], str(row['uuid']), str(row['current_uuid']),
            row['path'], row['sha256'], row['file_state']) == (
        True, entry['uuid'], entry['uuid'], entry['path'], entry['sha256'],
        'present')
    assert (row['object'], row['filter'], row['channel'], row['retarder'],
            row['positions'], row['n_frames'], row['n_pairs'],
            row['status'], row['failflag'], row['instrume']) == (
        'obj', 'r', None, 'half', list(range(8)), 8, 3, 'ok', 0, 'SPLUSINST')
    assert (row['config_hash'], row['polcfg'], row['fluxunit'], row['ebeam'],
            row['polsign'], row['quref'], row['th0ref'], row['git_sha'],
            row['instpsha']) == (
        'cfgpol', 'pol1', 'electron', 'upper', -1, 'standards 2025',
        'default', 'abc123', 'psha')
    assert row['qinst'] == pytest.approx(QINST)
    assert row['th0err'] == pytest.approx(0.3)
    assert row['config_snapshot'] == entry['config']
    assert row['polcfg_snapshot'] == entry['polarimetry_config']
    assert row['profile_snapshot'] == entry['profile']
    assert row['cards']['PRODUUID'] == entry['uuid']
    assert child_counts(night, row) == FULL

    frames = night.rows('processed_polframe', 'frame')
    assert [f['raw_id'] for f in frames] == list(range(1000, 1008))
    assert (frames[1]['dy'], frames[1]['used'], frames[1]['rawfile']) == (
        None, True, 'obj1.fits')
    source = night.rows('processed_polsrc', 'pair_id')[0]
    assert (source['v'], source['ra'], source['target']) == (None, None, True)
    for table in CHILDREN[1:]:
        assert night.scalar(
            f"SELECT count(*) FROM {{s}}.{table} AS t WHERE 'NaN' = ANY "
            "(SELECT value FROM jsonb_each_text(to_jsonb(t)))") == 0
    assert night.scalar('SELECT count(*) FROM {s}.processed_polpos '
                        'WHERE flux_e IS NULL AND NOT in_k') == 1
    assert night.rows('processed_load')[0]['n_sequences'] == 1
    out = load(capsys, '--status', '-s', night.schema)
    assert ('sequence rows: 1; their rows: 8 polframe, 3 polsrc, 6 polaper, '
            '48 polpos') in out

    before = night.rows('processed_polseq')
    assert 'already loaded' in load(capsys, night.dir)
    assert night.rows('processed_polseq') == before


def check_stokes(night, qinst, uinst):
    """q and u of POLSRC and POLAPER from POLPOS, to 1e-9."""
    positions = night.rows('processed_polpos', 'pair_id', 'aper_px', 'frame')
    for table in ('processed_polsrc', 'processed_polaper'):
        rows = night.rows(table, 'pair_id')
        assert rows
        for row in rows:
            q, u, n = stokes_from(
                [p for p in positions
                 if (p['seq_id'], p['pair_id'], p['aper_px']) == (
                     row['seq_id'], row['pair_id'], row['aper_px'])],
                row['k'])
            assert n == row['n_pos']
            assert abs(q - qinst - row['q']) < 1e-9
            assert abs(u - uinst - row['u']) < 1e-9


def test_stokes_from_the_database(night, capsys):
    night.manifest([], sequences=[night.sequence()])
    load(capsys, night.dir)
    check_stokes(night, QINST, UINST)
    for row in night.rows('processed_polaper'):
        true = pol_true(row['pair_id'], 0 if row['aper_px'] == 3.0 else 1)
        assert (row['q'], row['u']) == pytest.approx(true, abs=1e-12)


def test_stokes_of_a_product_of_robo43(night, capsys, monkeypatch):
    monkeypatch.setattr(sys, 'dont_write_bytecode', True)
    uid = new_uuid()
    path = night.dir / 'polarimetry' / 'obj_pol.fits'
    write_robo43_pol(path, uid)
    for i in range(8):
        night.raw(f'obj{i}', 1000 + i)
    night.manifest([], sequences=[
        {**night.attempt(), **entry_of(path, uid), 'current_uuid': uid}])
    load(capsys, night.dir)
    (row,) = night.rows('processed_polseq')
    assert child_counts(night, row) == [8, 2, 6, 48]
    check_stokes(night, QINST, UINST)


@pytest.mark.parametrize('released', [False, True])
@pytest.mark.parametrize('state', ['superseded', 'deleted'])
def test_a_new_version_supersedes(night, capsys, released, state):
    old = night.sequence()
    night.manifest([], sequences=[old])
    load(capsys, night.dir)
    if released:
        release_sequence(night, old['uuid'])
    new, moved = new_version(night, old, cards={'PRODSUPR': old['uuid']})
    more = {'moved_to': moved} if state == 'superseded' else {}
    night.next_manifest([], sequences=[new], superseded=[
        superseded(old, 'sequence', state, **more)])
    out = load(capsys, night.dir)
    assert ('pinned file deleted' in out) is (released and state == 'deleted')

    rows = sequences(night)
    a, b = rows[old['uuid']], rows[new['uuid']]
    assert (a['is_current'], a['file_state'], a['path']) == (
        False, state, more.get('moved_to', old['path']))
    assert b['is_current'] and str(b['supersedes']) == old['uuid']
    assert child_counts(night, a) == (FULL if released else NONE)
    assert child_counts(night, b) == FULL


@pytest.mark.parametrize('released', [False, True])
def test_a_new_version_retires_the_old_one(night, capsys, released):
    """Without a superseded entry, by the file name."""
    old = night.sequence()
    other = night.sequence('other')
    night.manifest([], sequences=[old, other])
    load(capsys, night.dir)
    if released:
        release_sequence(night, old['uuid'])
    new = night.sequence()
    night.next_manifest([], sequences=[new, other])
    load(capsys, night.dir)
    rows = sequences(night)
    assert [rows[e['uuid']]['is_current'] for e in (old, new, other)] == [
        False, True, True]
    assert child_counts(night, rows[old['uuid']]) == (
        FULL if released else NONE)
    assert child_counts(night, rows[other['uuid']]) == FULL


def test_a_sequence_superseded_without_successor(night, capsys):
    old = night.sequence()
    night.manifest([], sequences=[old])
    load(capsys, night.dir)
    night.next_manifest([], superseded=[superseded(old, 'sequence')])
    load(capsys, night.dir)
    (row,) = night.rows('processed_polseq')
    assert (row['is_current'], row['file_state']) == (False, 'deleted')
    assert child_counts(night, row) == NONE


def test_a_listed_again_sequence_is_updated(night, capsys):
    entry = night.sequence()
    night.manifest([], sequences=[entry])
    load(capsys, night.dir)
    (before,) = night.rows('processed_polseq')
    kept = night.scalar('SELECT max(ctid::text) FROM {s}.processed_polpos')
    path = night.next_manifest([], sequences=[entry])
    out = load(capsys, night.dir)
    assert 'sequences: update 1; rows loaded: 0 polframe' in out
    (after,) = night.rows('processed_polseq')
    assert after['seq_id'] == before['seq_id'] and after['is_current']
    assert str(after['manifest_uuid']) == json.loads(
        path.read_text())['manifest_uuid']
    assert night.scalar(
        'SELECT max(ctid::text) FROM {s}.processed_polpos') == kept

    # listed again after its rows were lost
    night.sql('DELETE FROM {s}.processed_polframe')
    night.next_manifest([], sequences=[entry], created=LATEST)
    load(capsys, night.dir)
    assert child_counts(night, after) == FULL


def test_a_released_sequence_keeps_what_was_released(night, capsys):
    entry = night.sequence()
    night.manifest([], sequences=[entry])
    load(capsys, night.dir)
    release_sequence(night, entry['uuid'])
    (before,) = night.rows('processed_polseq')
    night.next_manifest([], sequences=[
        night.sequence(uid=entry['uuid'], n_pairs=1)])
    out = load(capsys, night.dir)
    assert 'kept as released' in out
    (after,) = night.rows('processed_polseq')
    assert after == before and child_counts(night, after) == FULL

    # a bad file, then the released one listed again
    for created, listed in ((LATEST, dict(entry, sha256='0' * 64)),
                            ('2025-11-11T10:00:00Z', entry)):
        night.next_manifest([], sequences=[listed], created=created)
        load(capsys, night.dir)
        (after,) = night.rows('processed_polseq')
        assert after == before and child_counts(night, after) == FULL


def test_an_older_manifest_of_a_sequence(night, capsys):
    old = night.sequence()
    older = night.manifest([], sequences=[old], archived=True)
    new, moved = new_version(night, old)
    newer = night.manifest([], sequences=[new], created=LATER, superseded=[
        superseded(old, 'sequence', 'superseded', moved_to=moved)])
    alone = night.dir / 'newer.json'
    shutil.copy2(newer, alone)
    load(capsys, alone)
    out = load(capsys, older)
    assert 'sequences: insert 1; rows loaded: 0 polframe' in out
    rows = sequences(night)
    assert [rows[e['uuid']]['is_current'] for e in (old, new)] == [
        False, True]
    assert rows[old['uuid']]['path'] == moved
    assert child_counts(night, rows[old['uuid']]) == NONE
    assert child_counts(night, rows[new['uuid']]) == FULL


def test_what_is_superseded_later_is_not_written(night, capsys):
    old = night.sequence()
    night.manifest([], sequences=[old])
    new, moved = new_version(night, old)
    night.next_manifest([], sequences=[new], superseded=[
        superseded(old, 'sequence', 'superseded', moved_to=moved)])
    out = load(capsys, night.dir)
    assert 'rows loaded: 0 polframe' in out
    rows = sequences(night)
    assert child_counts(night, rows[old['uuid']]) == NONE
    assert child_counts(night, rows[new['uuid']]) == FULL


def test_failed_sequences(night, capsys):
    failed_product = night.sequence('f', n_pairs=0)
    good = night.sequence()
    night.manifest([], sequences=[
        failed_product, good, night.attempt('n'),
        night.attempt('k', current=good['uuid'])])
    load(capsys, night.dir)

    def state():
        return [(r['object'], r['uuid'] is None, r['status'], r['is_current'])
                for r in night.rows('processed_polseq', 'object', 'seq_id')]
    assert state() == [
        ('f', False, 'failed', True), ('k', True, 'failed', False),
        ('n', True, 'failed', True), ('obj', False, 'ok', True)]
    assert child_counts(night, sequences(night)[failed_product['uuid']]) == [
        8, 0, 0, 0]

    # the attempt is listed again, then a product of it arrives
    night.next_manifest([], sequences=[night.attempt('n')])
    load(capsys, night.dir)
    assert [r[3] for r in state() if r[0] == 'n'] == [False, True]
    night.next_manifest([], sequences=[night.sequence('n')], created=LATEST)
    load(capsys, night.dir)
    assert [r[1:] for r in state() if r[0] == 'n'] == [
        (True, 'failed', False), (True, 'failed', False),
        (False, 'ok', True)]


def test_repeated_attempts_of_a_star(night, capsys):
    """Two sequences of one star that the manifest cannot tell apart."""
    def state():
        return [(r['attempt_no'], r['is_current']) for r in night.rows(
            'processed_polseq', 'seq_id') if r['uuid'] is None]

    night.manifest([], sequences=[night.attempt(), night.attempt()])
    out = load(capsys, night.dir)
    assert 'sequences: insert attempt 2' in out and 'Bad entries' not in out
    assert state() == [(0, True), (1, True)]

    # listed again: the later manifest's rows are the current ones
    night.next_manifest([], sequences=[night.attempt(), night.attempt()])
    load(capsys, night.dir)
    assert state() == [(0, False), (1, False), (0, True), (1, True)]

    # one repeat gets a product, the other is listed as failed still
    entry = night.sequence()
    night.next_manifest([], sequences=[entry, night.attempt()],
                        created=LATEST)
    load(capsys, night.dir)
    assert state() == [(0, False), (1, False), (0, False), (1, False),
                       (0, True)]
    assert sequences(night)[entry['uuid']]['is_current']
    assert sequences(night)[entry['uuid']]['attempt_no'] is None


def attempts(night):
    """[(name, is_current)] of the rows without a uuid, as inserted."""
    return [(r['name'], r['is_current'])
            for r in night.rows('processed_polseq', 'seq_id')
            if r['uuid'] is None]


def test_two_failed_repeats_are_told_apart(night, capsys):
    a, b = 'obj0_pol.fits', 'obj8_pol.fits'

    def repeat(stem):
        return night.attempt(file=stem)
    night.manifest([], sequences=[repeat('obj0'), repeat('obj8')])
    out = load(capsys, night.dir)
    assert 'sequences: insert attempt 2' in out and 'Bad entries' not in out
    assert attempts(night) == [(a, True), (b, True)]
    assert {r['attempt_no']
            for r in night.rows('processed_polseq')} == {None}

    # one repeat is run again and fails again
    night.next_manifest([], sequences=[repeat('obj0')])
    load(capsys, night.dir)
    assert attempts(night) == [(a, False), (b, True), (a, True)]

    # then it gets its product: the other repeat stays
    product = night.sequence('obj0')
    night.next_manifest([], sequences=[dict(product, name=a, object='obj')],
                        created=LATEST)
    load(capsys, night.dir)
    assert attempts(night) == [(a, False), (b, True), (a, False)]
    (row,) = sequences(night).values()
    assert (row['name'], row['is_current']) == (a, True)


@pytest.mark.parametrize('current', [True, False])
def test_an_attempt_keeps_the_product(night, capsys, current):
    """An attempt of the name retires no product, even without one kept."""
    product = night.sequence()
    night.manifest([], sequences=[product])
    load(capsys, night.dir)
    failed = night.attempt(file='obj',
                           current=None if current else product['uuid'])
    night.next_manifest([], sequences=[failed])
    load(capsys, night.dir)
    (row,) = sequences(night).values()
    assert (row['is_current'], row['name']) == (True, 'obj_pol.fits')
    assert child_counts(night, row) == FULL
    assert attempts(night) == [('obj_pol.fits', current)]


def test_an_older_named_attempt_loaded_last(night, capsys):
    older = night.manifest([], sequences=[night.attempt(file='obj')],
                           archived=True)
    newer = night.manifest([], sequences=[night.sequence()], created=LATER)
    alone = night.dir / 'newer.json'
    shutil.copy2(newer, alone)
    load(capsys, alone)
    load(capsys, older)
    assert attempts(night) == [('obj_pol.fits', False)]


def test_attempts_before_and_after_the_names(night, capsys):
    # an older manifest names no file; a later one does: the set of the old
    # rows is all there is to match them by
    night.manifest([], sequences=[night.attempt(), night.attempt()])
    load(capsys, night.dir)
    night.next_manifest([], sequences=[night.attempt(file='obj0')])
    load(capsys, night.dir)
    assert attempts(night) == [
        (None, False), (None, False), ('obj0_pol.fits', True)]

    # a manifest without names again retires the set, names or not
    night.next_manifest([], sequences=[night.attempt()], created=LATEST)
    load(capsys, night.dir)
    assert attempts(night)[-2:] == [('obj0_pol.fits', False), (None, True)]


def test_a_mismatched_name_is_an_issue(night, capsys):
    entry = dict(night.sequence(), name='other_pol.fits')
    night.manifest([], sequences=[entry])
    load(capsys, night.dir)
    (row,) = night.rows('processed_polseq')
    assert (row['name'], row['is_current']) == ('obj_pol.fits', True)
    (load_row,) = night.rows('processed_load')
    assert load_row['status'] == 'loaded'
    assert 'other_pol.fits' in load_row['issues']['notes'][0]


def test_a_bad_sequence_file(night, capsys):
    entry = night.sequence()
    night.manifest([], sequences=[dict(entry, sha256='0' * 64)])
    load(capsys, night.dir)
    (row,) = night.rows('processed_polseq')
    assert (row['file_state'], row['path'], row['is_current'],
            row['fluxunit'], row['cards'], row['config_hash']) == (
        None, entry['path'], True, None, None, 'cfgpol')
    assert child_counts(night, row) == NONE
    (request,) = night.rows('processed_reproc')
    assert (request['kind'], str(request['uuid']), request['rawpath'],
            request['status']) == (
        'sequence', entry['uuid'], None, 'pending')

    # delivered again and verified
    night.next_manifest([], sequences=[entry])
    load(capsys, night.dir)
    (row,) = night.rows('processed_polseq')
    assert (row['file_state'], row['sha256'], row['fluxunit']) == (
        'present', entry['sha256'], 'electron')
    assert child_counts(night, row) == FULL

    # bad again: what the good file gave stays
    night.next_manifest([], sequences=[dict(entry, sha256='0' * 64)],
                        created=LATEST)
    load(capsys, night.dir)
    (row,) = night.rows('processed_polseq')
    assert (row['file_state'], row['sha256'], row['fluxunit']) == (
        None, entry['sha256'], 'electron')
    assert child_counts(night, row) == FULL


def test_a_rollback_leaves_no_sequence(night, capsys, monkeypatch):
    path = night.manifest([], sequences=[night.sequence()])

    def boom(*args):
        raise RuntimeError('boom')
    monkeypatch.setattr(lp, 'write_requests', boom)
    load(capsys, path, expect=2)
    for table in ('processed_polseq', *CHILDREN):
        assert night.rows(table) == []
    assert night.rows('processed_load')[0]['status'] == 'rejected'


def test_resolve_fills_pol_frames(night, capsys):
    night.manifest([], sequences=[night.sequence(raw=False)])
    out = load(capsys, night.dir)
    assert 'Unmapped polarimetry frames (raw_id NULL): 1' in out
    assert {f['raw_id']
            for f in night.rows('processed_polframe')} == {None}
    night.raw('obj2', 77)
    out = load(capsys, '--resolve', '-s', night.schema)
    assert 'processed_polframe: 1 raw_id filled, 7 still NULL' in out
    assert [f['raw_id'] for f in night.rows('processed_polframe', 'frame')] \
        == [None, None, 77, None, None, None, None, None]


def test_a_dry_run_of_sequences_writes_nothing(night, capsys):
    path = night.manifest([], sequences=[night.sequence()])
    out = load(capsys, '--dry-run', path)
    assert '8 polframe, 3 polsrc, 6 polaper, 48 polpos' in out
    for table in ('processed_load', 'processed_polseq', *CHILDREN):
        assert night.rows(table) == []


# -- pipeline versions -------------------------------------------------------

def versions(night):
    """{pipeline_id: (pipemode, pipegit)} of processed_pipeline."""
    return {r['pipeline_id']: (r['pipemode'], r['pipegit'])
            for r in night.rows('processed_pipeline', 'pipeline_id')}


def used(night, table):
    """The (pipemode, pipegit) that the rows of `table` point to, or None."""
    found = versions(night)
    return [found.get(r['pipeline_id']) for r in night.rows(table)]


def test_pipeline_rows_are_shared(night, capsys):
    frames = [night.frame('a'), night.frame('b')]
    for frame in frames:
        frame['metrics'] = dict(CODE)
        frame['product'].update(config='/a/configs/cfg1.toml',
                                profile='/a/profiles/psha.toml')
    master = {**night.master(), 'metrics': dict(MASTER_CODE)}
    pre = {**night.master('pre'), 'metrics': None}
    sequence = night.sequence()
    sequence['metrics'] = {**CODE, 'PIPEMODE': 'polarimetry', 'POLCFG': 'pol1'}
    first = night.manifest(frames, masters=[master, pre],
                           sequences=[sequence])
    out = load(capsys, night.dir)
    assert 'pipeline versions: 3 used, 3 added' in out
    rows = night.rows('processed_pipeline', 'pipeline_id')
    assert sorted((r['pipemode'], r['polcfg']) for r in rows) == [
        ('calibration', None), ('photometry', None), ('polarimetry', 'pol1')]
    photometry = next(r for r in rows if r['pipemode'] == 'photometry')
    assert (photometry['pipename'], photometry['pipever'],
            photometry['pipegit'], photometry['pipetag'],
            photometry['pipecfg'], photometry['instpsha'],
            photometry['config_snapshot'], photometry['profile_snapshot'],
            photometry['polarimetry_config_snapshot']) == (
        'robo43', '0.6.0', 'abc1234', 'deliver/abc1234', 'cfg1', 'psha',
        '/a/configs/cfg1.toml', '/a/profiles/psha.toml', None)
    uid = json.loads(first.read_text())['manifest_uuid']
    assert str(photometry['first_manifest_uuid']) == uid
    assert photometry['first_seen_at'] is not None
    for table in ('processed_table', 'processed_catalog'):
        assert used(night, table) == [('photometry', 'abc1234')] * 2
    assert sorted(used(night, 'processed_master'), key=str) == [
        ('calibration', 'abc1234'), None]
    assert used(night, 'processed_polseq') == [('polarimetry', 'abc1234')]

    # loading again changes nothing
    before = night.rows('processed_pipeline', 'pipeline_id')
    assert 'already loaded' in load(capsys, night.dir)
    assert night.rows('processed_pipeline', 'pipeline_id') == before

    # a later manifest: the same code, and a new commit
    same = night.frame('c', catalog=False)
    same['metrics'] = dict(CODE)
    new = night.frame('d', catalog=False)
    new['metrics'] = {**CODE, 'PIPEGIT': 'def5678'}
    night.next_manifest([same, new])
    out = load(capsys, night.dir)
    assert 'pipeline versions: 2 used, 1 added' in out
    after = night.rows('processed_pipeline', 'pipeline_id')
    assert after[:3] == before and len(after) == 4
    ids = {r['rawfile']: r['pipeline_id']
           for r in night.rows('processed_table')}
    assert ids['c.fits'] == ids['a.fits'] == photometry['pipeline_id']
    assert ids['d.fits'] == after[3]['pipeline_id']

    out = load(capsys, '--status', '-s', night.schema)
    assert (f'pipeline {photometry["pipeline_id"]}: robo43 photometry 0.6.0, '
            'PIPEGIT abc1234') in out
    assert 'robo43 polarimetry 0.6.0' in out and 'POLCFG pol1' in out


def test_a_snapshot_path_seen_later_is_kept(night, capsys):
    one = night.frame('a', catalog=False)
    one['metrics'] = dict(CODE)
    night.manifest([one])
    load(capsys, night.dir)
    for created, stem, path in ((LATER, 'b', '/a/configs/cfg1.toml'),
                                (LATEST, 'c', '/other/cfg1.toml')):
        frame = night.frame(stem, catalog=False)
        frame['metrics'] = dict(CODE)
        frame['product']['config'] = path
        night.next_manifest([frame], created=created)
        load(capsys, night.dir)
    (row,) = night.rows('processed_pipeline')
    assert row['config_snapshot'] == '/a/configs/cfg1.toml'


def test_another_loader_adds_the_same_version(night, capsys):
    """The row of a load that has not committed yet is waited for and taken."""
    frame = night.frame('a', catalog=False)
    frame['metrics'] = dict(CODE)
    manifest = lp.read_manifest(night.manifest([frame]))
    checks = lp.verify_files(manifest)
    table = lp.build_processed(night.schema).processed_pipeline
    values = {name: CODE.get(card)
              for name, card in lp.PIPELINE_CARDS.items()}
    results = []
    thread = threading.Thread(target=lambda: results.append(lp.load_manifest(
        night.engine, manifest, night.schema, checks, {}, [])))
    with night.engine.connect() as other:
        transaction = other.begin()
        other.execute(table.insert().values(**values))
        thread.start()
        time.sleep(2)
        assert thread.is_alive()
        transaction.commit()
    thread.join(60)
    assert results and results[0] is not None
    (row,) = night.rows('processed_pipeline')
    assert night.rows('processed_table')[0]['pipeline_id'] == (
        row['pipeline_id'])


def test_a_rollback_leaves_no_pipeline_row(night, capsys, monkeypatch):
    frame = night.frame('a')
    frame['metrics'] = dict(CODE)
    path = night.manifest([frame])

    def boom(*args):
        raise RuntimeError('boom')
    monkeypatch.setattr(lp, 'write_requests', boom)
    load(capsys, path, expect=2)
    assert night.rows('processed_pipeline') == []


def test_a_dry_run_adds_no_pipeline_row(night, capsys):
    frame = stamped(night)
    frame['metrics'] = dict(CODE)
    path = night.manifest([frame])
    out = load(capsys, '--dry-run', path)
    assert 'Pipeline versions: 1 used, 1 to add' in out
    assert 'Stamp files: verified 2' in out
    assert night.rows('processed_pipeline') == []
    load(capsys, path)
    other = night.dir / 'other.json'
    other.write_text(json.dumps({**json.loads(path.read_text()),
                                 'manifest_uuid': new_uuid()}))
    assert 'Pipeline versions: 1 used, 0 to add' in load(capsys, '--dry-run',
                                                         other)


def test_a_manifest_of_1_8_loads(night, capsys):
    frame = night.frame('a')
    frame['metrics'] = {'PIPEVER': '0.2.0.dev0', 'PIPEGIT': 'old',
                        'PIPECFG': 'c'}
    night.manifest([frame], masters=[night.master()])
    out = load(capsys, night.dir)
    assert 'stamp files: none' in out
    (version,) = night.rows('processed_pipeline')
    assert (version['pipename'], version['pipemode'], version['pipever'],
            version['pipegit']) == (None, None, '0.2.0.dev0', 'old')
    (row,) = night.rows('processed_table')
    assert row['pipeline_id'] == version['pipeline_id']
    assert {row[k] for k in row if k.startswith(('thumb_', 'preview_',
                                                  'stamp_'))} == {None}
    assert night.rows('processed_master')[0]['pipeline_id'] is None
    assert night.rows('processed_load')[0]['issues'] == {}


# -- stamps ------------------------------------------------------------------

def stamp_columns(row):
    return (row['thumb_path'], row['preview_path'], row['stamp_file_state'])


def paths(stamps):
    return tuple(stamps[name]['path'] for name in lp.STAMPS)


def test_stamps_are_stored(night, capsys):
    frame = stamped(night)
    night.manifest([frame])
    out = load(capsys, night.dir)
    assert 'stamp files: verified 2' in out
    (row,) = night.rows('processed_table')
    for name in lp.STAMPS:
        listed = frame['stamps'][name]
        assert [row[f'{name}_{key}'] for key in (
            'path', 'sha256', 'width', 'height')] == [
            listed[key] for key in ('path', 'sha256', 'width', 'height')]
    assert (row['stamp_stretch'], row['stamp_orientation'],
            row['stamp_file_state']) == ('asinh', 'north-up', 'present')

    # listed again without stamps: nothing changes
    night.next_manifest([dict(frame, stamps=None)])
    load(capsys, night.dir)
    assert night.rows('processed_table')[0]['stamp_file_state'] == 'present'
    assert stamp_columns(night.rows('processed_table')[0]) == stamp_columns(
        row)


def test_a_bad_stamp_does_not_reject(night, capsys):
    frame = stamped(night)
    Path(frame['stamps']['thumb']['path']).unlink()
    night.manifest([frame])
    out = load(capsys, night.dir)
    assert 'Bad stamps (no request; report to robo43): 1' in out
    (record,) = night.rows('processed_load')
    assert record['status'] == 'loaded'
    assert record['issues']['bad_stamps'][0]['stamp'] == 'thumb'
    assert night.rows('processed_reproc') == []
    (row,) = night.rows('processed_table')
    assert row['file_state'] == 'present' and row['stamp_file_state'] is None
    assert stamp_columns(row)[:2] == paths(frame['stamps'])
    assert 'bad_stamps 1' in load(capsys, '--status', '-s', night.schema)


@pytest.mark.parametrize('frozen', [False, True])
@pytest.mark.parametrize('state', ['superseded', 'deleted'])
def test_superseded_stamps(night, capsys, state, frozen):
    frames = [stamped(night, 'a'), stamped(night, 'b')]
    night.manifest(frames)
    load(capsys, night.dir)
    if frozen:
        night.sql('UPDATE {s}.processed_table SET frozen = true')
    before = {r['rawfile']: r for r in night.rows('processed_table')}
    old, uid = frames[0]['stamps'], frames[0]['product']['uuid']
    product = frames[0]['product']
    more, moved = {}, None
    if state == 'superseded':
        moved = night.keep_stamps(uid, old)
        (night.dir / 'a_proc.fits.fz').rename(
            night.dir / 'superseded' / uid / 'a_proc.fits.fz')
        more = {'moved_to': str(night.dir / 'superseded' / uid
                                / 'a_proc.fits.fz')}
    new = replacement(night, 'a')
    new['stamps'] = night.stamps('a')
    night.next_manifest([new], superseded=[
        superseded(product, state=state, **more),
        *old_stamps(uid, old, state, moved)])
    out = load(capsys, night.dir)
    assert ('pinned file deleted: stamp' in out) is (
        frozen and state == 'deleted')

    rows = {str(r['produuid']): r for r in night.rows('processed_table')}
    a, b = rows[uid], rows[frames[1]['product']['uuid']]
    assert stamp_columns(a) == (
        *((moved['thumb'], moved['preview']) if moved else paths(old)), state)
    assert rows[new['product']['uuid']]['stamp_file_state'] == 'present'
    assert stamp_columns(rows[new['product']['uuid']])[:2] == paths(old)
    assert b == before['b.fits']
    if frozen:
        changed = {k for k, v in a.items() if v != before['a.fits'][k]}
        assert changed <= {'is_current', 'file_state', 'product_path',
                           'stamp_file_state', 'thumb_path', 'preview_path'}
    assert night.rows('processed_reproc') == []


def test_a_moved_stamp_with_another_sha(night, capsys):
    frame = stamped(night)
    night.manifest([frame])
    load(capsys, night.dir)
    uid, stamps = frame['product']['uuid'], frame['stamps']
    moved = night.keep_stamps(uid, stamps)
    Path(moved['thumb']).write_bytes(b'damaged')
    night.next_manifest([], superseded=old_stamps(uid, stamps, 'superseded',
                                                  moved))
    out = load(capsys, night.dir)
    assert 'Bad stamps (no request; report to robo43): 1' in out
    (row,) = night.rows('processed_table')
    assert stamp_columns(row) == (
        stamps['thumb']['path'], moved['preview'], 'superseded')
    assert row['is_current'], 'a stamp entry leaves the product alone'
    assert night.rows('processed_reproc') == []


def test_an_older_manifest_after_the_stamps_were_replaced(night, capsys):
    frame = stamped(night)
    older = night.manifest([frame], archived=True)
    uid, stamps = frame['product']['uuid'], frame['stamps']
    moved = night.keep_stamps(uid, stamps)
    night.manifest([], created=LATER)
    load(capsys, older)
    (row,) = night.rows('processed_table')
    assert stamp_columns(row) == (moved['thumb'], moved['preview'],
                                  'superseded')


# -- phase 7: --check-raw and the reprocessing requests -----------------------

def on_disk(night, stem, raw_id, content='good'):
    """A raw row whose file is real; returns its path."""
    folder = night.dir.parents[1] / 'raw' / NIGHT
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{stem}.fits'
    if content != 'missing':
        write_raw(path, content)
    night.raw(stem, raw_id, rawpath=str(path))
    return str(path)


def write_raw(path, content='good'):
    pixels = (np.arange(64 * 64) % 500).astype(np.uint16).reshape(64, 64)
    fits.PrimaryHDU(pixels).writeto(path, checksum=True, overwrite=True)
    if content == 'bad':
        data = bytearray(path.read_bytes())
        data[2880 + 100] ^= 0xFF
        path.write_bytes(data)
    elif content == 'truncated':
        path.write_bytes(path.read_bytes()[:5000])


def raw_frame(night, stem, path, **options):
    """A frame entry of the raw row at `path`."""
    frame = night.frame(stem, raw=False, catalog=False, **options)
    frame['rawpath'] = path
    return frame


def unreadable(night, stem, path, current=None):
    frame = raw_frame(night, stem, path, status='failed', failflag=2,
                      product=False)
    frame['current_product_uuid'] = current
    return frame


def suspect(night, path):
    night.sql('INSERT INTO {s}.raw_problem (raw_path, status, detected_by, '
              'detected_at) VALUES (:p, :st, :by, now())',
              p=path, st='suspect', by='loader')


def problems(night):
    return {r['raw_path']: r for r in night.rows('raw_problem')}


def requests(night):
    return night.rows('processed_reproc', 'id')


def bad_product(night, stem, raw_id):
    """Load a frame whose product is bad; (raw path, frame entry)."""
    path = on_disk(night, stem, raw_id)
    frame = raw_frame(night, stem, path)
    frame['product']['sha256'] = '0' * 64
    night.manifest([frame])
    return path, frame


def test_check_raw_transitions(night, capsys):
    kinds = ['good', 'bad', 'truncated', 'missing']
    paths = {kind: on_disk(night, kind, i + 1, kind)
             for i, kind in enumerate(kinds)}
    night.manifest([unreadable(night, kind, path)
                    for kind, path in paths.items()])
    load(capsys, night.dir)
    header_only = '/legacy/20251107/x.hdr'
    away = '/no_such_mount_ptest/20251107/y.fits'
    suspect(night, header_only)
    suspect(night, away)
    before = {k: Path(p).read_bytes() for k, p in paths.items()
              if k != 'missing'}

    out = load(capsys, '--check-raw', '-s', night.schema)
    rows = problems(night)
    assert {k: rows[p]['status'] for k, p in paths.items()} == {
        'good': 'cleared', 'bad': 'corrupted', 'truncated': 'corrupted',
        'missing': 'suspect'}
    assert 'DATASUM ok' in rows[paths['good']]['reason']
    assert 'DATASUM differs' in rows[paths['bad']]['reason']
    assert 'truncated: 5000 of' in rows[paths['truncated']]['reason']
    assert rows[paths['missing']]['reason'] == 'missing'
    for path in paths.values():
        assert rows[path]['detected_by'] == 'loader'
        assert rows[path]['checked_at']
    for path in (header_only, away):
        assert rows[path]['status'] == 'suspect'
        assert rows[path]['checked_at'] is None
    assert '4 read (1 cleared, 2 corrupted, 1 suspect)' in out
    assert '1 header-only' in out and '1 not reachable' in out
    assert before == {k: Path(p).read_bytes() for k, p in paths.items()
                      if k != 'missing'}

    # only the suspect rows are read again, the corrupted ones when asked
    write_raw(Path(paths['bad']))
    out = load(capsys, '--check-raw', '-s', night.schema)
    assert '1 read (1 suspect)' in out
    assert problems(night)[paths['bad']]['status'] == 'corrupted'
    load(capsys, '--check-raw', '--recheck-corrupted')
    assert problems(night)[paths['bad']]['status'] == 'cleared'
    assert problems(night)[paths['truncated']]['status'] == 'corrupted'


def test_a_missing_file_without_a_raw_row(night, capsys):
    path = on_disk(night, 'a', 1, 'missing')
    suspect(night, path)
    night.sql('DELETE FROM {s}.primary_table')
    load(capsys, '--check-raw')
    row = problems(night)[path]
    assert (row['status'], row['reason']) == ('suspect', 'missing; no raw row')


def test_check_raw_takes_its_turn_under_a_limit(night, capsys):
    gone = on_disk(night, 'a', 1, 'missing')
    good = on_disk(night, 'b', 2)
    suspect(night, gone)
    suspect(night, good)
    for _ in range(2):
        assert '1 read' in load(capsys, '--check-raw', '--limit', '1')
    assert problems(night)[good]['status'] == 'cleared'


def test_a_later_delivery_closes_a_frame_request(night, capsys):
    path, _ = bad_product(night, 'a', 1)
    load(capsys, night.dir)
    (queued,) = requests(night)
    assert (queued['status'], queued['done_at']) == ('pending', None)

    night.next_manifest([raw_frame(night, 'a', path)])
    out = load(capsys, night.dir)
    assert 'requests closed: 1' in out
    (row,) = requests(night)
    assert row['status'] == 'done' and row['done_at']
    loads = night.rows('processed_load', 'created_utc')
    assert row['done_manifest'] == loads[-1]['manifest_uuid']
    assert row['reason'] == queued['reason']


def test_a_catalogue_request_waits_for_a_catalogue(night, capsys):
    path = on_disk(night, 'a', 1)
    frame = raw_frame(night, 'a', path)
    frame['catalog'] = {**night.catalog('a'), 'sha256': '0' * 64}
    night.manifest([frame])
    load(capsys, night.dir)
    night.next_manifest([raw_frame(night, 'a', path)])
    load(capsys, night.dir)
    assert [r['status'] for r in requests(night)] == ['pending']
    again = raw_frame(night, 'a', path)
    again['catalog'] = night.catalog('a')
    night.next_manifest([again], created=LATEST)
    load(capsys, night.dir)
    assert [r['status'] for r in requests(night)] == ['done']


def test_a_rebuilt_master_closes_its_request(night, capsys):
    bad = {**night.master(), 'sha256': '0' * 64}
    night.manifest([], masters=[bad])
    load(capsys, night.dir)
    new = night.master()
    night.next_manifest([], masters=[new], superseded=[
        {**superseded(bad, 'master', 'kept'), 'superseded_by': new['uuid']}])
    load(capsys, night.dir)
    (row,) = requests(night)
    assert (row['kind'], row['status']) == ('master', 'done')


def test_a_new_sequence_closes_its_request(night, capsys):
    bad = night.sequence('obj')
    good_sha, bad['sha256'] = bad['sha256'], '0' * 64
    night.manifest([], sequences=[bad])
    load(capsys, night.dir)
    assert [(r['kind'], r['status']) for r in requests(night)] == [
        ('sequence', 'pending')]
    new = night.sequence('obj', raw=False)
    assert new['sha256'] != good_sha
    night.next_manifest([], sequences=[new])
    load(capsys, night.dir)
    assert [r['status'] for r in requests(night)] == ['done']


def test_an_unreadable_listing_cancels_and_clearing_reopens(night, capsys):
    path, _ = bad_product(night, 'a', 1)
    load(capsys, night.dir)
    night.next_manifest([unreadable(night, 'a', path)])
    load(capsys, night.dir)
    (row,) = requests(night)
    assert row['status'] == 'cancelled' and row['done_manifest']
    assert row['reason'].endswith(lp.CANCEL_UNREADABLE)
    assert row['reason'].startswith('product: ')

    out = load(capsys, '--check-raw')
    assert 'requests: 0 cancelled, 1 reopened' in out
    (row,) = requests(night)
    assert (row['status'], row['done_at'], row['done_manifest']) == (
        'pending', None, None)
    assert row['reason'].endswith(lp.REOPENED)


def test_a_corrupted_raw_frame_cancels(night, capsys):
    path, _ = bad_product(night, 'a', 1)
    load(capsys, night.dir)
    write_raw(Path(path), 'bad')
    suspect(night, path)
    load(capsys, '--check-raw')
    (row,) = requests(night)
    assert row['status'] == 'cancelled' and row['done_at']
    assert row['done_manifest'] is None
    assert row['reason'].endswith(lp.CANCEL_CORRUPTED)

    load(capsys, '--check-raw')
    assert requests(night)[0]['status'] == 'cancelled'
    write_raw(Path(path))
    load(capsys, '--check-raw', '--recheck-corrupted')
    assert requests(night)[0]['status'] == 'pending'


def test_a_cleared_raw_frame_keeps_its_request(night, capsys):
    path, _ = bad_product(night, 'a', 1)
    load(capsys, night.dir)
    suspect(night, path)
    out = load(capsys, '--check-raw')
    assert 'requests: 0 cancelled, 0 reopened' in out
    assert problems(night)[path]['status'] == 'cleared'
    assert [r['status'] for r in requests(night)] == ['pending']


def test_a_raw_row_gone_cancels_until_it_is_back(night, capsys):
    path, _ = bad_product(night, 'a', 1)
    load(capsys, night.dir)
    night.sql('DELETE FROM {s}.primary_table')
    load(capsys, '--check-raw')
    (row,) = requests(night)
    assert row['status'] == 'cancelled'
    assert row['reason'].endswith(lp.CANCEL_GONE)
    night.raw('a', 9, rawpath=path)
    load(capsys, '--check-raw')
    assert requests(night)[0]['status'] == 'pending'


def test_a_sequence_with_a_corrupted_input_is_cancelled(night, capsys):
    night.manifest([], sequences=[night.sequence('obj')])
    load(capsys, night.dir)
    (row,) = night.rows('processed_polseq')
    night.sql('INSERT INTO {s}.processed_reproc (kind, uuid, night, reason, '
              "status) VALUES ('sequence', :u, :n, 'sequence: x', 'pending')",
              u=row['uuid'], n=NIGHT_DATE)
    path = night.scalar('SELECT raw_path FROM {s}.primary_table '
                        'ORDER BY id LIMIT 1')
    night.sql('INSERT INTO {s}.raw_problem (raw_path, status) '
              "VALUES (:p, 'corrupted')", p=path)
    out = load(capsys, '--check-raw')
    assert 'requests: 1 cancelled' in out
    night.sql("UPDATE {s}.raw_problem SET status = 'cleared'")
    load(capsys, '--check-raw')
    assert [r['status'] for r in requests(night)] == ['pending']


def test_a_dry_run_closes_nothing(night, capsys):
    path, _ = bad_product(night, 'a', 1)
    load(capsys, night.dir)
    night.next_manifest([raw_frame(night, 'a', path)])
    out = load(capsys, '--dry-run', night.dir / 'manifest.json')
    assert 'Pending requests it would close: 1' in out
    assert [r['status'] for r in requests(night)] == ['pending']


def test_status_of_the_requests(night, capsys):
    path, _ = bad_product(night, 'a', 1)
    bad_product(night, 'b', 2)
    frames = [raw_frame(night, 'b', str(night.dir.parents[1] / 'raw' / NIGHT
                                        / 'b.fits'))]
    frames[0]['product']['sha256'] = '0' * 64
    first = raw_frame(night, 'a', path)
    first['product']['sha256'] = '0' * 64
    night.manifest([first, *frames])
    load(capsys, night.dir)
    night.next_manifest([raw_frame(night, 'a', path)])
    load(capsys, night.dir)
    out = load(capsys, '--status')
    assert 'processed_reproc): pending 1, done 1, cancelled 0' in out
    assert 'Oldest pending requests:' in out
    assert 'b.fits, requested ' in out and 'a.fits, requested ' not in out


def test_a_sweep_checks_the_raw_frames(night, capsys, tmp_path, monkeypatch,
                                       schema):
    # NOTE: the sweep removes stale spools: only those of this test's folder.
    (tmp_path / 'spool').mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path / 'spool'))
    write_config(tmp_path, schema, source_tablespace=TABLESPACE,
                 output_roots=[str(tmp_path / 't80s')])
    path = on_disk(night, 'a', 1, 'bad')
    night.manifest([unreadable(night, 'a', path)])
    out = load(capsys, '--sweep')
    assert problems(night)[path]['status'] == 'corrupted'
    assert f'{schema} raw check: 1 read (1 corrupted)' in out


# -- releases -----------------------------------------------------------------

def raw_cards(night, raw_id, propid='S2026AB-07', telescope='T80S'):
    night.sql('UPDATE {s}.primary_table SET "PROPID" = :p, "TELESCOP" = :t '
              'WHERE id = :i', p=propid, t=telescope, i=raw_id)


def release(night, capsys, name='dr1', *select, expect=0, extra=()):
    return load(capsys, '--release', name, '-s', night.schema, '--select',
                *(select or ('night=20251107',)), *extra, expect=expect)


def freeze(night, capsys, name='dr1', expect=0, extra=()):
    return load(capsys, '--freeze', name, '-s', night.schema, *extra,
                expect=expect)


def drop(night, capsys, name='dr1', expect=0):
    return load(capsys, '--drop-release', name, '-s', night.schema,
                expect=expect)


def pinned(night):
    with night.engine.connect() as conn:
        return {(str(a), None if b is None else str(b))
                for a, b in conn.execute(text(
                    f'SELECT produuid, cat_uuid FROM {night.schema}.'
                    'processed_pinned'))}


def members(night):
    '''{rawfile: cat_uuid or None} of the frame members of every release.'''
    with night.engine.connect() as conn:
        return {rawfile: None if cat is None else str(cat)
                for rawfile, cat in conn.execute(text(
                    'SELECT t.rawfile, m.cat_uuid '
                    f'FROM {night.schema}.processed_release_member AS m '
                    f'JOIN {night.schema}.processed_table AS t '
                    'ON t.id = m.frame_id'))}


def views(night):
    with night.engine.connect() as conn:
        return set(conn.execute(text(
            'SELECT table_name FROM information_schema.views '
            "WHERE table_schema = :s AND table_name LIKE 'release%'"),
            {'s': night.schema}).scalars())


def view_rows(night, view, *order):
    with night.engine.connect() as conn:
        return [dict(row._mapping) for row in conn.execute(text(
            f'SELECT * FROM {night.schema}.{view} ORDER BY '
            + ', '.join(order)))]


def released_night(night, capsys):
    '''Two frames and a sequence, loaded.'''
    frames = [night.frame('a'), night.frame('b')]
    entry = night.sequence()
    night.manifest(frames, sequences=[entry])
    load(capsys, night.dir)
    return frames, entry


def reprocess(night, capsys, frame, entry, state='superseded', **manifest):
    '''
    A new version of frame a, of its catalogue and of the sequence, the old
    files moved as robo43 moves the pinned ones.
    '''
    old_product, old_catalog = frame['product'], frame['catalog']
    moved = [night.keep(old_product, 'a_proc.fits.fz'),
             night.keep(old_catalog, 'a_cat.fits')]
    new = replacement(night, 'a')
    new['catalog'] = night.catalog('a')
    sequence, kept = new_version(night, entry)
    gone = [superseded(old_product, 'product', state, moved_to=moved[0]),
            superseded(old_catalog, 'catalog', state, moved_to=moved[1]),
            superseded(entry, 'sequence', state, moved_to=kept)]
    night.next_manifest([new], sequences=[sequence], superseded=gone,
                        **manifest)
    load(capsys, night.dir)
    return new, sequence, moved, kept


def test_a_release_is_made_and_added_to(night, capsys, tmp_path):
    (a, b), entry = released_night(night, capsys)
    other = other_night(night, tmp_path)
    other.manifest([other.frame('c', raw=False)])
    night.raw('c', 500, '/raw/20251107/c.fits')
    load(capsys, other.dir)

    out = release(night, capsys, extra=('--dry-run',))
    assert 'frames: 2 added' in out and 'sequences: 1 added' in out
    assert 'Dry run: nothing was written.' in out
    assert night.rows('processed_release') == [] and pinned(night) == set()

    release(night, capsys, extra=('--description', 'first release'))
    (row,) = night.rows('processed_release')
    assert (row['name'], row['description'], row['selection'],
            row['frozen_at']) == (
        'dr1', 'first release', [{'night': ['20251107']}], None)
    assert row['created_at'] is not None
    assert members(night) == {'a.fits': a['catalog']['uuid'],
                              'b.fits': b['catalog']['uuid']}
    expected = {(f['product']['uuid'], f['catalog']['uuid']) for f in (a, b)}
    assert pinned(night) == expected | {(entry['uuid'], None)}
    assert views(night) == set()
    assert not any(r['frozen'] for r in night.rows('processed_table'))

    out = release(night, capsys)
    assert 'frames: 0 added' in out and '2 already members' in out
    out = release(night, capsys, 'dr1', 'night=20251101-20251130')
    assert 'frames: 1 added' in out and '2 already members' in out
    assert set(members(night)) == {'a.fits', 'b.fits', 'c.fits'}
    assert night.rows('processed_release')[0]['selection'] == [
        {'night': ['20251107']}, {'night': ['20251101-20251130']}]

    out = load(capsys, '--releases', '-s', night.schema)
    assert ('dr1 (not frozen): 3 frames, 3 with a catalogue, 1 sequences'
            ) in out
    assert 'first release' in out and 'selected: night=20251107' in out

    out = release(night, capsys, 'empty', 'night=20200101')
    assert 'Nothing matches' in out
    assert len(night.rows('processed_release')) == 1


def test_what_is_not_selected(night, capsys):
    frames = [night.frame('a'), night.frame('b'),
              night.frame('u', raw=False),
              failed(night, 'n', None, raw=True)]
    (night.dir / 'b_cat.fits').unlink()
    bad = night.frame('c', catalog=False)
    (night.dir / 'c_proc.fits.fz').unlink()
    night.manifest([*frames, bad])
    load(capsys, night.dir)

    out = release(night, capsys)
    assert ('frames: 3 added (0 of them replace an older version, 1 '
            'without') in out
    assert 'left out: 1 frames whose file is bad' in out
    assert set(members(night)) == {'a.fits', 'b.fits', 'u.fits'}
    assert members(night)['b.fits'] is None


@pytest.mark.parametrize('selectors, chosen', [
    (['instrument=splusinst'], {'a', 'b', 'obj'}),
    (['instrument=SPARC4'], set()),
    (['programme=s2026ab-07'], {'a', 'obj'}),
    (['programme=S2026AB-07,S2025AB-10'], {'a', 'b', 'obj'}),
    (['programme=S2026AB-07', 'telescope=robo43'], set()),
    (['telescope=T80S', 'night=20251107'], {'a', 'b', 'obj'}),
    (['night=20251108'], set())])
def test_the_selectors(night, capsys, selectors, chosen):
    frames = [night.frame('a'), night.frame('b'), night.frame('u', raw=False)]
    entry = night.sequence()
    night.manifest(frames, sequences=[entry])
    load(capsys, night.dir)
    for raw in night.database.raw:
        raw_cards(night, raw['id'])
    raw_cards(night, 2, propid='S2025AB-10')

    out = release(night, capsys, 'dr1', *selectors)
    if not chosen:
        assert 'Nothing matches' in out
        return
    # u has no raw row: only night= and instrument= can select it
    by_raw = any(s.startswith(('programme', 'telescope')) for s in selectors)
    assert {name[:-5] for name in members(night)} == (
        (chosen - {'obj'}) | (set() if by_raw else {'u'}))
    assert ('cannot be matched' in out) is by_raw
    listed = night.scalar(
        'SELECT count(*) FROM {s}.processed_release_polseq')
    assert listed == ('obj' in chosen)


def test_a_sequence_with_an_input_of_another_programme(night, capsys):
    night.manifest([], sequences=[night.sequence()])
    load(capsys, night.dir)
    for raw in night.database.raw:
        raw_cards(night, raw['id'])
    raw_cards(night, night.database.raw[0]['id'], propid='other')
    out = release(night, capsys, 'dr1', 'programme=S2026AB-07')
    assert 'Nothing matches' in out


def test_an_unfrozen_release_follows_a_new_selection(night, capsys):
    (a, b), entry = released_night(night, capsys)
    release(night, capsys)
    new, sequence, _, _ = reprocess(night, capsys, a, entry)
    old = a['catalog']['uuid']
    # kept for the release
    assert night.sources()[old] == 3
    assert child_counts(night, sequences(night)[entry['uuid']]) == FULL
    assert (a['product']['uuid'], old) in pinned(night)

    out = release(night, capsys)
    assert 'frames: 1 added (1 of them replace an older version' in out
    assert 'sequences: 1 added (1 of them replace' in out
    assert ('sources of 1 superseded catalogues and rows of 1 superseded '
            'sequences deleted') in out
    assert members(night) == {'a.fits': new['catalog']['uuid'],
                              'b.fits': b['catalog']['uuid']}
    assert old not in night.sources()
    assert child_counts(night, sequences(night)[entry['uuid']]) == NONE
    assert child_counts(night, sequences(night)[sequence['uuid']]) == FULL
    assert (a['product']['uuid'], old) not in pinned(night)


def test_a_new_catalogue_is_taken_by_a_new_selection(night, capsys):
    frame = night.frame('a')
    night.manifest([frame])
    load(capsys, night.dir)
    release(night, capsys)
    new = restage(night, frame)
    night.next_manifest([new])
    load(capsys, night.dir)
    assert members(night) == {'a.fits': frame['catalog']['uuid']}
    out = release(night, capsys)
    assert '1 with a newer catalogue' in out
    assert members(night) == {'a.fits': new['catalog']['uuid']}
    assert night.sources() == {new['catalog']['uuid']: 3}


@pytest.mark.parametrize('state', ['superseded', 'deleted'])
def test_a_frozen_release_never_changes(night, capsys, state):
    (a, b), entry = released_night(night, capsys)
    release(night, capsys)
    out = freeze(night, capsys, extra=('--dry-run',))
    assert 'verified 2 products, 2 catalogues, 1 sequences' in out
    assert views(night) == set()
    assert night.rows('processed_release')[0]['frozen_at'] is None

    role = night.scalar(
        "SELECT count(*) FROM pg_roles WHERE rolname = 'wuilna_ro'")
    if role:
        # as dev: new views are granted to the web role
        night.sql('ALTER DEFAULT PRIVILEGES IN SCHEMA {s} '
                  'GRANT SELECT ON TABLES TO wuilna_ro')
        night.sql('CREATE VIEW {s}.control AS SELECT 1 AS x')
        assert night.scalar("SELECT has_table_privilege('wuilna_ro', "
                            "'{s}.control', 'SELECT')")
    web = [r for r in ('wuilna_ro', 'wuilna_sql') if night.scalar(
        'SELECT count(*) FROM pg_roles WHERE rolname = :r', r=r)]
    out = freeze(night, capsys)
    assert 'Release dr1 is frozen' in out
    names = {f'release_dr1_{kind}'
             for kind in ('frames', 'sources', 'sequences')}
    assert views(night) == names
    for view in names:
        assert night.scalar(
            'SELECT viewowner = current_user FROM pg_views WHERE schemaname '
            '= :s AND viewname = :v', s=night.schema, v=view)
        for one in web:
            assert not night.scalar(
                f"SELECT has_table_privilege('{one}', "
                f"'{night.schema}.{view}', 'SELECT')")
    assert night.rows('processed_release')[0]['frozen_at'] is not None
    assert all(r['frozen'] for r in night.rows('processed_table'))
    assert all(r['frozen'] for r in night.rows('processed_catalog'))

    frames = view_rows(night, 'release_dr1_frames', 'rawfile')
    assert [(f['rawfile'], str(f['produuid']), str(f['cat_uuid']),
             f['cat_sha256'], f['n_sources']) for f in frames] == [
        (f['rawfile'], f['product']['uuid'], f['catalog']['uuid'],
         f['catalog']['sha256'], 3) for f in (a, b)]
    assert 'is_current' not in frames[0] and 'frozen' not in frames[0]
    before = view_rows(night, 'release_dr1_sources', 'cat_uuid', 'number')
    assert len(before) == 6
    assert {r['frame_id'] for r in before} == {f['frame_id'] for f in frames}
    (row,) = view_rows(night, 'release_dr1_sequences', 'seq_id')
    assert str(row['uuid']) == entry['uuid'] and 'current_uuid' not in row

    if state == 'deleted':
        new = replacement(night, 'a')
        new['catalog'] = night.catalog('a')
        sequence = night.sequence()
        night.next_manifest([new], sequences=[sequence], superseded=[
            superseded(a['product']),
            superseded(a['catalog'], 'catalog'),
            superseded(entry, 'sequence')])
        out = load(capsys, night.dir)
        assert 'pinned file deleted' in out
        moved = [a['product']['path'], a['catalog']['path']]
    else:
        new, sequence, moved, _ = reprocess(night, capsys, a, entry)

    assert str(night.current()['a.fits']) == new['product']['uuid']
    after = view_rows(night, 'release_dr1_frames', 'rawfile')
    changed = {name for name, value in after[0].items()
               if value != frames[0][name]}
    assert changed <= {'product_path', 'file_state', 'cat_path',
                       'cat_file_state'}
    assert (after[0]['product_path'], after[0]['cat_path']) == tuple(moved)
    assert after[1] == frames[1]
    assert view_rows(night, 'release_dr1_sources', 'cat_uuid',
                     'number') == before
    (kept,) = view_rows(night, 'release_dr1_sequences', 'seq_id')
    assert str(kept['uuid']) == entry['uuid']
    assert child_counts(night, kept) == FULL
    assert night.sources()[a['catalog']['uuid']] == 3
    assert (a['product']['uuid'], a['catalog']['uuid']) in pinned(night)

    assert 'it never changes' in release(night, capsys, expect=2)
    assert 'cannot be dropped' in drop(night, capsys, expect=2)
    assert 'already frozen' in freeze(night, capsys)
    assert view_rows(night, 'release_dr1_frames', 'rawfile') == after
    out = load(capsys, '--releases', '-s', night.schema)
    assert 'dr1 (frozen ' in out and 'views: release_dr1_frames' in out

    # another release takes the new versions, the first one stays
    release(night, capsys, 'dr2')
    freeze(night, capsys, 'dr2')
    assert [str(f['produuid']) for f in view_rows(
        night, 'release_dr2_frames', 'rawfile')] == [
        new['product']['uuid'], b['product']['uuid']]
    assert view_rows(night, 'release_dr1_frames', 'rawfile') == after


def test_a_release_without_polarimetry_has_two_views(night, capsys):
    night.manifest([night.frame('a', catalog=False)])
    load(capsys, night.dir)
    release(night, capsys)
    freeze(night, capsys)
    assert views(night) == {'release_dr1_frames', 'release_dr1_sources'}
    (row,) = view_rows(night, 'release_dr1_frames', 'frame_id')
    assert row['cat_uuid'] is None and row['zp'] is None
    assert view_rows(night, 'release_dr1_sources', 'number') == []


@pytest.mark.parametrize('how', ['missing', 'changed'])
@pytest.mark.parametrize('kind', ['product', 'catalog', 'sequence'])
def test_freeze_is_refused_on_a_bad_file(night, capsys, kind, how):
    (a, _), entry = released_night(night, capsys)
    release(night, capsys)
    one = {'product': a['product'], 'catalog': a['catalog'],
           'sequence': entry}[kind]
    path = Path(one['path'])
    if how == 'missing':
        path.unlink()
    else:
        path.write_bytes(path.read_bytes() + b' ')
    for extra in ((), ('--dry-run',)):
        out = freeze(night, capsys, expect=2, extra=extra)
        assert '1 problems with its members' in out
        assert f'{kind} {one["uuid"]}' in out
        assert ('missing' if how == 'missing' else 'sha256 differs') in out
    assert night.rows('processed_release')[0]['frozen_at'] is None
    assert not any(r['frozen'] for r in night.rows('processed_table'))
    assert not any(r['frozen'] for r in night.rows('processed_catalog'))
    assert views(night) == set()


def test_freeze_is_refused_on_an_unlinked_frame(night, capsys):
    frame = night.frame('u', raw=False)
    night.manifest([frame, night.frame('a')])
    load(capsys, night.dir)
    out = release(night, capsys)
    assert '1 of the frames selected have no raw frame' in out
    out = freeze(night, capsys, expect=2)
    assert '1 problems with its members' in out
    assert (f'product {frame["product"]["uuid"]}, night 2025-11-07: no raw '
            'frame (raw_id NULL)') in out
    assert night.rows('processed_release')[0]['frozen_at'] is None
    assert views(night) == set()

    out = freeze(night, capsys, extra=('--allow-unlinked',))
    assert 'Release dr1 is frozen' in out
    # linked later, by its path
    night.raw('u', 600, frame['rawpath'])
    load(capsys, '--resolve', '-s', night.schema)
    assert {r['rawfile']: r['raw_id'] for r in view_rows(
        night, 'release_dr1_frames', 'rawfile')}['u.fits'] == 600


def test_freeze_is_refused_on_an_unlinked_input_of_a_sequence(night, capsys):
    entry = night.sequence()
    night.manifest([], sequences=[entry])
    load(capsys, night.dir)
    release(night, capsys)
    night.sql('DELETE FROM {s}.primary_table WHERE id = :i',
              i=night.database.raw[0]['id'])
    out = freeze(night, capsys, expect=2)
    assert f'sequence {entry["uuid"]}' in out
    assert '1 input frames without a raw frame' in out
    night.insert_raw(night.database.raw[0])
    load(capsys, '--resolve', '-s', night.schema)
    assert 'is frozen' in freeze(night, capsys)


@pytest.mark.parametrize('how', ['a source is gone', 'all are gone',
                                 'not loaded'])
def test_freeze_is_refused_on_missing_sources(night, capsys, how):
    frame = night.frame('a')
    night.manifest([frame])
    load(capsys, night.dir)
    release(night, capsys)
    if how == 'a source is gone':
        night.sql('DELETE FROM {s}.processed_source WHERE number = 1')
        message = '2 of its 3 sources are in processed_source'
    elif how == 'all are gone':
        night.sql('DELETE FROM {s}.processed_source')
        message = '0 of its 3 sources'
    else:
        night.sql('UPDATE {s}.processed_catalog SET sources_loaded = false')
        message = 'its sources are not loaded'
    for extra in ((), ('--allow-unlinked',)):
        out = freeze(night, capsys, expect=2, extra=extra)
        assert '1 problems with its members' in out and message in out
        assert f'catalog {frame["catalog"]["uuid"]}' in out
    assert night.rows('processed_release')[0]['frozen_at'] is None
    assert not any(r['frozen'] for r in night.rows('processed_table'))
    assert views(night) == set()


def test_freeze_is_refused_when_the_members_change(night, capsys,
                                                   monkeypatch):
    released_night(night, capsys)
    release(night, capsys)
    real = lp.file_problem

    def meanwhile(one, points, answers):
        night.sql('UPDATE {s}.processed_table SET product_path = '
                  "'/elsewhere' WHERE rawfile = 'a.fits'")
        return real(one, points, answers)

    monkeypatch.setattr(lp, 'file_problem', meanwhile)
    out = freeze(night, capsys, expect=2)
    assert 'changed while its files were checked' in out
    assert night.rows('processed_release')[0]['frozen_at'] is None
    assert views(night) == set()


def test_a_freeze_that_fails_leaves_nothing(night, capsys, monkeypatch):
    released_night(night, capsys)
    release(night, capsys)

    def fail(conn, names):
        raise OSError('no more')

    monkeypatch.setattr(lp, 'revoke_objects', fail)
    freeze(night, capsys, expect=2)
    assert night.rows('processed_release')[0]['frozen_at'] is None
    assert not any(r['frozen'] for r in night.rows('processed_table'))
    assert views(night) == set()


def test_release_commands_that_find_nothing(night, capsys):
    assert 'there is no release' in freeze(night, capsys, expect=2)
    assert 'there is no release' in drop(night, capsys, expect=2)
    night.sql("INSERT INTO {s}.processed_release (name) VALUES ('dr1')")
    assert 'it has no members' in freeze(night, capsys, expect=2)


def test_a_dropped_release(night, capsys):
    (a, b), entry = released_night(night, capsys)
    release(night, capsys)
    release(night, capsys, 'dr2')
    new, _, _, _ = reprocess(night, capsys, a, entry)
    old = a['catalog']['uuid']

    out = drop(night, capsys, 'dr2')
    assert 'sources of 0 superseded catalogues' in out
    assert night.sources()[old] == 3
    assert (a['product']['uuid'], old) in pinned(night)

    out = drop(night, capsys)
    assert ('2 frames and 1 sequences were members; sources of 1 superseded '
            'catalogues and rows of 1 superseded sequences deleted') in out
    assert night.rows('processed_release') == [] and pinned(night) == set()
    assert night.rows('processed_release_member') == []
    assert set(night.sources()) == {new['catalog']['uuid'],
                                    b['catalog']['uuid']}
    assert night.catalogs()[old]['sources_loaded'] is False
    assert child_counts(night, sequences(night)[entry['uuid']]) == NONE


def test_a_frozen_release_keeps_what_a_dropped_one_shared(night, capsys):
    (a, _), entry = released_night(night, capsys)
    release(night, capsys)
    release(night, capsys, 'dr2')
    freeze(night, capsys)
    reprocess(night, capsys, a, entry)
    out = drop(night, capsys, 'dr2')
    assert 'sources of 0 superseded catalogues and rows of 0' in out
    assert night.sources()[a['catalog']['uuid']] == 3
    assert child_counts(night, sequences(night)[entry['uuid']]) == FULL


def test_a_restaged_product_of_a_frozen_release(night, capsys):
    frame = night.frame('a')
    night.manifest([frame])
    load(capsys, night.dir)
    release(night, capsys)
    freeze(night, capsys)
    (before,) = view_rows(night, 'release_dr1_frames', 'frame_id')

    new = restage(night, frame)
    night.next_manifest([new])
    load(capsys, night.dir)
    old_row, new_row = night.rows('processed_table', 'id')
    assert old_row['frozen'] and not new_row['frozen']
    assert new_row['is_current'] and not old_row['is_current']
    assert new_row['produuid'] == old_row['produuid']

    # replaced and moved: the frozen row is of another file, its path stays
    moved = night.keep(new['product'], 'a_proc.fits.fz')
    night.next_manifest(
        [replacement(night, 'a')], created=LATEST, superseded=[
            superseded(new['product'], 'product', 'superseded',
                       moved_to=moved)])
    load(capsys, night.dir)
    rows = night.rows('processed_table', 'id')
    assert rows[1]['product_path'] == moved
    assert rows[0]['product_path'] == before['product_path']
    (after,) = view_rows(night, 'release_dr1_frames', 'frame_id')
    assert after['cat_uuid'] == before['cat_uuid']
    assert after['checksum_sha256'] == before['checksum_sha256']


def test_two_frozen_files_of_one_product(night, capsys):
    frame = night.frame('a')
    night.manifest([frame])
    load(capsys, night.dir)
    release(night, capsys)
    freeze(night, capsys)
    new = restage(night, frame)
    night.next_manifest([new])
    load(capsys, night.dir)
    release(night, capsys, 'dr2')
    freeze(night, capsys, 'dr2')
    old_row, new_row = night.rows('processed_table', 'id')
    assert old_row['frozen'] and new_row['frozen']

    night.next_manifest([new], created=LATEST)
    out = load(capsys, night.dir)
    assert 'frame rows: unchanged 1' in out
    rows = night.rows('processed_table', 'id')
    assert [r['is_current'] for r in rows] == [False, True]


@pytest.mark.parametrize('same_path', [True, False])
def test_resolve_links_a_frozen_row_by_raw_path_only(night, capsys,
                                                     same_path):
    frame = night.frame('a')
    night.manifest([frame])
    load(capsys, night.dir)
    release(night, capsys)
    freeze(night, capsys)
    (before,) = night.rows('processed_table')
    night.sql('DELETE FROM {s}.primary_table')
    assert night.rows('processed_table')[0]['raw_id'] is None
    night.insert_raw({
        'id': 90, 'rawfile': 'a.fits', 'instrume': 'SPLUSINST',
        'raw_path': frame['rawpath'] if same_path else f'/x/{NIGHT}/a.fits',
        'date_obs': None})
    load(capsys, '--resolve', '-s', night.schema)
    (after,) = night.rows('processed_table')
    assert after['raw_id'] == (90 if same_path else None)
    assert {k for k, v in after.items() if v != before[k]} == {'raw_id'}


def test_the_sources_view_reads_the_partition_of_the_night(night, capsys,
                                                           tmp_path):
    night.manifest([night.frame('a')])
    load(capsys, night.dir)
    other = other_night(night, tmp_path, '20251208')
    other.manifest([other.frame('c', raw=False)])
    night.raw('c', 500, f'/raw/{NIGHT}/c.fits')
    load(capsys, other.dir)
    release(night, capsys, 'dr1', 'night=20251101-20251231')
    freeze(night, capsys)
    with night.engine.connect() as conn:
        plan = '\n'.join(conn.execute(text(
            f'EXPLAIN SELECT * FROM {night.schema}.release_dr1_sources '
            "WHERE night = '2025-11-07'")).scalars())
    assert PARTITION in plan and 'processed_source_202512' not in plan


def test_the_sources_view_reads_the_partitions_of_its_members(night, capsys,
                                                              tmp_path):
    night.manifest([night.frame('a')])
    load(capsys, night.dir)
    other = other_night(night, tmp_path, '20251208')
    other.manifest([other.frame('c', raw=False)])
    load(capsys, other.dir)
    release(night, capsys)
    freeze(night, capsys)
    with night.engine.connect() as conn:
        plan = '\n'.join(conn.execute(text(
            f'EXPLAIN SELECT * FROM {night.schema}.release_dr1_sources'
        )).scalars())
    assert PARTITION in plan and 'processed_source_202512' not in plan
    assert len(view_rows(night, 'release_dr1_sources', 'number')) == 3

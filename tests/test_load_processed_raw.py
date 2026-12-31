"""
load-processed --check-raw and the lifecycle of the reprocessing requests
(phase 7), without a database: synthetic raw FITS files and manifests.
"""

import json
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from lnapgdb import load_processed as lp
from lnapgdb import raw_check
from test_load_processed import (
    CREATED, LATER, NIGHT, FakeDatabase, FakeEngine, Night, new_uuid, utc,
)


@pytest.fixture(autouse=True)
def _no_database(monkeypatch):
    def refuse():
        raise AssertionError('tests must not connect to the database')
    monkeypatch.setattr(lp, 'make_engine', refuse)


@pytest.fixture
def database(monkeypatch):
    fake = FakeDatabase()

    @contextmanager
    def read_only(engine, schema):
        yield fake

    monkeypatch.setattr(lp, 'make_engine', FakeEngine)
    monkeypatch.setattr(lp, 'read_only', read_only)
    return fake


@pytest.fixture
def night(tmp_path, database):
    return Night(tmp_path, database)


# -- the reader ---------------------------------------------------------------

PIXELS = (np.arange(300 * 400) % 6000).astype(np.uint16).reshape(300, 400)


def raw_file(folder, kind):
    """A synthetic raw file of `kind`, or the path of a missing one."""
    good = folder / 'good.fits'
    fits.PrimaryHDU(PIXELS).writeto(good, checksum=True, overwrite=True)
    packed = folder / 'good.fits.fz'
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(PIXELS, name='SCI')
                  ]).writeto(packed, checksum=True, overwrite=True)

    def damaged(name, source, offset):
        content = bytearray(source.read_bytes())
        content[offset] ^= 0xFF
        (folder / name).write_bytes(content)
        return folder / name

    def cut(name, source, size):
        (folder / name).write_bytes(source.read_bytes()[:size])
        return folder / name

    if kind == 'good':
        return good
    if kind == 'good.fz':
        return packed
    if kind == 'datasum':
        return damaged('datasum.fits', good, 2880 + 1000)
    if kind == 'datasum.fz':
        return damaged('datasum.fits.fz', packed, packed.stat().st_size // 2)
    if kind == 'truncated':
        return cut('truncated.fits', good, 50000)
    if kind == 'truncated.fz':
        return cut('truncated.fits.fz', packed, 12000)
    path = folder / f'{kind}.fits'
    if kind == 'nosum':
        fits.PrimaryHDU(PIXELS).writeto(path)
    elif kind == 'stream':
        # NOTE: compressed data damaged, and no checksum to tell.
        path = folder / 'stream.fits.fz'
        fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(PIXELS)
                      ]).writeto(path)
        content = bytearray(path.read_bytes())
        start = 3 * 2880 + 300 * 8
        content[start:start + 20000] = b'\xff' * 20000
        path.write_bytes(content)
    elif kind == 'empty':
        path.write_bytes(b'')
    elif kind == 'junk':
        path.write_bytes(b'x' * 5000)
    elif kind == 'noimage':
        fits.PrimaryHDU().writeto(path)
    return path


@pytest.mark.parametrize('kind, verdict, words', [
    ('good', 'ok', 'CHECKSUM and DATASUM ok'),
    ('good.fz', 'ok', 'CHECKSUM and DATASUM ok'),
    ('nosum', 'ok', 'no DATASUM or CHECKSUM'),
    ('datasum', 'bad', 'HDU 0: DATASUM differs'),
    ('datasum.fz', 'bad', 'HDU 1: DATASUM differs'),
    ('truncated', 'bad', 'truncated: 50000 of'),
    ('truncated.fz', 'bad', 'truncated: 12000 of'),
    ('stream', 'bad', 'HDU 1: cannot'),
    ('empty', 'bad', 'cannot'),
    ('junk', 'bad', 'cannot'),
    ('noimage', 'bad', 'no image data'),
    ('missing', 'missing', 'missing'),
])
def test_the_reader(tmp_path, kind, verdict, words):
    path = raw_file(tmp_path, kind)
    before = path.read_bytes() if path.exists() else None
    found = lp.read_raw_file(str(path))
    assert found[0] == verdict and words in found[1], found
    assert (path.read_bytes() if path.exists() else None) == before


def test_an_io_error_tells_nothing(tmp_path, monkeypatch):
    path = raw_file(tmp_path, 'good')

    def fail(*args, **kwargs):
        raise OSError(5, 'Input/output error')
    monkeypatch.setattr(raw_check.fits, 'open', fail)
    assert raw_check.check_file(str(path)) == (
        'error', 'OSError: Input/output error')


@pytest.mark.parametrize('script, words', [
    ('import time\ntime.sleep(60)\n', 'not read within 1 s'),
    ('raise SystemExit(3)\n', 'the reader failed (status 3)'),
    ('print("[]")\n', 'the reader failed (status 0)'),
])
def test_a_reader_without_an_answer(tmp_path, monkeypatch, script, words):
    stub = tmp_path / 'stub.py'
    stub.write_text(script)
    monkeypatch.setattr(lp, 'RAW_CHECK_SCRIPT', stub)
    assert lp.read_raw_file('/x.fits', timeout=1) == ('error', words)


@pytest.mark.parametrize('old, verdict, has_row, expected', [
    ('suspect', 'ok', True, ('cleared', 'd')),
    ('suspect', 'bad', True, ('corrupted', 'd')),
    ('corrupted', 'ok', True, ('cleared', 'd')),
    ('suspect', 'missing', True, (None, 'd')),
    ('suspect', 'missing', False, (None, 'missing; no raw row')),
    ('suspect', 'error', True, (None, 'd')),
    ('corrupted', 'missing', False, (None, None)),
])
def test_the_new_values_of_a_row(old, verdict, has_row, expected):
    values = lp.checked_values(old, verdict, 'd', has_row, utc(LATER))
    assert (values.get('status'), values.get('reason')) == expected
    assert values['checked_at'] == utc(LATER)
    assert 'detected_by' not in values


# -- reopen and cancel --------------------------------------------------------

def request(status='pending', reason='product: x', kind='frame'):
    return {'kind': kind, 'status': status, 'reason': reason}


CORRUPTED = f'product: x; {lp.CANCEL_CORRUPTED}'
UNREADABLE = f'product: x; {lp.CANCEL_UNREADABLE}'
GONE = f'product: x; {lp.CANCEL_GONE}'


@pytest.mark.parametrize('row, problem, known, expected', [
    (request(), None, True, None),
    (request(), 'suspect', True, None),
    (request(), 'cleared', True, None),
    (request(), 'corrupted', True, ('cancelled', lp.CANCEL_CORRUPTED)),
    (request(), None, False, ('cancelled', lp.CANCEL_GONE)),
    (request('cancelled', CORRUPTED), 'cleared', True,
     ('pending', lp.REOPENED)),
    (request('cancelled', UNREADABLE), 'cleared', True,
     ('pending', lp.REOPENED)),
    (request('cancelled', UNREADABLE), 'suspect', True, None),
    (request('cancelled', UNREADABLE), 'cleared', False, None),
    (request('cancelled', GONE), None, True, ('pending', lp.REOPENED)),
    (request('cancelled', 'product: x; cancelled: replaced'), 'cleared',
     True, None),
])
def test_what_a_raw_frame_does_to_a_request(row, problem, known, expected):
    problems = {'/r': problem} if problem else {}
    assert lp.raw_reason(row, {'/r'}, problems,
                         {'/r'} if known else set()) == expected


# -- what a manifest settles --------------------------------------------------

def pending(database, kind, uid, rawpath=None, reason='product: x', night=None,
            created=CREATED, number=None, manifest=None):
    database.requests.append({
        'id': number or len(database.requests) + 1, 'kind': kind,
        'rawpath': rawpath, 'raw_id': None, 'uuid': uid,
        'night': night or lp.as_night(NIGHT), 'reason': reason,
        'manifest_uuid': manifest or new_uuid(),
        'created_utc': utc(created)})


def closing(night, database, frames=(), created=LATER, **top):
    path = night.manifest(frames, created=created, **top)
    manifest = lp.read_manifest(path)
    plan = lp.build_plan(manifest, 'dev', lp.verify_files(manifest), database)
    return {item['id']: (item['status'], item['why'])
            for item in plan.closing}


def test_a_frame_request_needs_the_file_it_concerned(night, database):
    frame = night.frame('a', catalog=False)
    pending(database, 'frame', new_uuid(), frame['rawpath'])
    pending(database, 'frame', new_uuid(), frame['rawpath'],
            reason='catalog: the file is missing')
    pending(database, 'frame', new_uuid(), '/raw/other.fits')
    assert closing(night, database, [frame]) == {1: ('done', 'delivered')}
    frame['catalog'] = night.catalog('a')
    assert closing(night, database, [frame]) == {
        1: ('done', 'delivered'), 2: ('done', 'delivered')}


def test_a_bad_file_closes_nothing(night, database):
    frame = night.frame('a')
    pending(database, 'frame', new_uuid(), frame['rawpath'])
    pending(database, 'frame', new_uuid(), frame['rawpath'],
            reason='catalog: x')
    frame['product']['sha256'] = frame['catalog']['sha256'] = '0' * 64
    assert closing(night, database, [frame]) == {}


def test_a_stale_entry_closes_nothing(night, database):
    frame = night.frame('a')
    pending(database, 'frame', new_uuid(), frame['rawpath'],
            reason='catalog: x')
    frame['product']['sha256'] = '0' * 64
    path = night.manifest([frame], created=LATER)
    manifest = lp.read_manifest(path)
    plan = lp.build_plan(manifest, 'dev', lp.verify_files(manifest), database,
                         later=[SimpleNamespace(entries=lambda section: [])])
    assert plan.closing == []


def test_only_a_later_manifest_closes(night, database):
    frame = night.frame('a', catalog=False)
    pending(database, 'frame', new_uuid(), frame['rawpath'], created=LATER)
    assert closing(night, database, [frame], created=CREATED) == {}


def test_a_catalogue_without_a_successor(night, database):
    frame = night.frame('a', catalog=False)
    old = new_uuid()
    pending(database, 'frame', old, frame['rawpath'], reason='catalog: x')
    found = closing(night, database, [frame], superseded=[
        {'uuid': old, 'kind': 'catalog', 'path': '/x_cat.fits',
         'file_state': 'deleted', 'superseded_by': None}])
    assert found[1][0] == 'cancelled' and 'has none now' in found[1][1]


@pytest.mark.parametrize('checked, expected', [
    (None, 'cancelled'), (timedelta(days=-1), 'cancelled'),
    (timedelta(days=1), None)])
def test_an_unreadable_raw_frame_cancels(night, database, checked, expected):
    frame = night.frame('a', status='failed', failflag=2, product=False)
    pending(database, 'frame', new_uuid(), frame['rawpath'])
    if checked is not None:
        database.problems[frame['rawpath']] = 'cleared'
        database.checked[frame['rawpath']] = utc(LATER) + checked
    found = closing(night, database, [frame])
    assert found == ({1: ('cancelled', lp.CANCEL_UNREADABLE)}
                     if expected else {})


def test_a_failed_frame_that_is_readable_closes_nothing(night, database):
    frame = night.frame('a', status='failed', failflag=16, product=False)
    pending(database, 'frame', new_uuid(), frame['rawpath'])
    assert closing(night, database, [frame]) == {}


def master_entry(old, by, state='kept'):
    return {'uuid': old, 'kind': 'master', 'path': '/old.fits',
            'file_state': state, 'superseded_by': by}


def test_a_master_request(night, database):
    old = new_uuid()
    pending(database, 'master', old)
    other = night.master('master_dark')
    assert closing(night, database, masters=[other]) == {}
    new = night.master()
    assert closing(night, database, masters=[new]) == {}
    found = closing(night, database, masters=[new],
                    superseded=[master_entry(old, new['uuid'])])
    assert found == {1: ('done', f'replaced by {new["uuid"]}')}
    again = night.master(uid=old)
    assert closing(night, database, masters=[again]) == {
        1: ('done', 'delivered again')}


def test_a_master_replaced_by_a_bad_one(night, database):
    old = new_uuid()
    pending(database, 'master', old)
    new = {**night.master(), 'sha256': '0' * 64}
    found = closing(night, database, masters=[new],
                    superseded=[master_entry(old, new['uuid'])])
    assert found[1][0] == 'cancelled' and new['uuid'] in found[1][1]


def test_a_sequence_request(night, database):
    old = new_uuid()
    pending(database, 'sequence', old)
    database.names[old] = (lp.as_night(NIGHT), 'obj_pol.fits')
    other = night.sequence('other')
    assert closing(night, database, sequences=[other]) == {}
    new = night.sequence('obj')
    assert closing(night, database, sequences=[new]) == {
        1: ('done', 'a product of its name was delivered')}
    database.names[old] = (lp.as_night('20250101'), 'obj_pol.fits')
    assert closing(night, database, sequences=[new]) == {}
    bad = {**new, 'sha256': '0' * 64}
    database.names[old] = (lp.as_night(NIGHT), 'obj_pol.fits')
    assert closing(night, database, sequences=[bad]) == {}


def test_a_sequence_without_a_successor(night, database):
    old = new_uuid()
    pending(database, 'sequence', old)
    database.names[old] = (lp.as_night(NIGHT), 'obj_pol.fits')
    entry = {'uuid': old, 'kind': 'sequence', 'path': '/obj_pol.fits',
             'file_state': 'deleted', 'superseded_by': None}
    found = closing(night, database, superseded=[entry])
    assert found[1][0] == 'cancelled' and 'without a successor' in found[1][1]
    attempt = night.attempt('obj', file='obj')
    assert closing(night, database, superseded=[entry],
                   sequences=[attempt]) == {}


def test_the_dry_run_says_what_it_would_close(night, database, capsys):
    frame = night.frame('a', catalog=False)
    pending(database, 'frame', new_uuid(), frame['rawpath'])
    path = night.manifest([frame], created=LATER)
    assert lp.main(['--dry-run', str(path)]) == 0
    out = capsys.readouterr().out
    assert 'Pending requests it would close: 1' in out
    assert f'{frame["rawpath"]}: done: delivered' in out
    assert database.requests[0]['id'] == 1


# -- the command line ---------------------------------------------------------

@pytest.mark.parametrize('argv', [
    ['--status', '--limit', '1'], ['--sweep', '--recheck-corrupted'],
    ['--check-raw', 'manifest.json'], ['--check-raw', '--limit', '0'],
    ['--check-raw', '--sweep'], ['--check-raw', '--dry-run']])
def test_refused_command_lines(argv):
    with pytest.raises(SystemExit) as error:
        lp.main(argv)
    assert error.value.code == 2


def test_check_raw_takes_every_allowed_schema(tmp_path, monkeypatch, capsys):
    asked = []
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config' / 'config.json').write_text(json.dumps(
        {'processed': {'schemas': ['dev', 'cyc']}}))
    monkeypatch.setattr(lp, 'REPO_ROOT', tmp_path)
    monkeypatch.setattr(lp, 'check_raw', lambda *args: asked.append(args))
    assert lp.main(['--check-raw']) == 0
    assert lp.main(['--check-raw', '-s', 'cyc', '--limit', '2',
                    '--recheck-corrupted']) == 0
    assert asked == [('dev', None, False), ('cyc', None, False),
                     ('cyc', 2, True)]
    assert lp.main(['--check-raw', '-s', 'prod']) == 2
    assert 'is not allowed' in capsys.readouterr().err

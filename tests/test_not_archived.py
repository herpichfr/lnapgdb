"""
lnapgdb.not_archived: what is recorded and how it is read back from the logs
and sync states (no database).
"""

import io
import os
import json
import sqlite3
import threading
from contextlib import closing

import pytest
from sqlalchemy.dialects import postgresql

from lnapgdb import not_archived as na
from lnapgdb.model import build_models


@pytest.fixture(autouse=True)
def _no_database(monkeypatch):
    """libpq does not go through the socket guard of conftest."""
    def refuse():
        raise AssertionError('tests must not connect to the database')
    monkeypatch.setattr(na, 'make_engine', refuse)


def reasons(rows):
    return {row['name']: row['reason'] for row in rows}


@pytest.mark.parametrize('name', [
    'obslog_20200101.txt', 'Novo Documento de Texto.txt', 'grupo2.cfg',
    'Imagens - Atalho.lnk', '#t#', 'tt~', 't~', 't', 'tt',
    'phot_coords_temp', 'LUA', 'NOTES.TXT', 'trailing.'])
def test_text_and_notes_are_left_out(name):
    assert na.is_text_or_note(name)


@pytest.mark.parametrize('name', [
    'a.fits', 'a.fits.gz', 'a.FIT', 'a.fts', 'a.fz', 'a.hdr', 'a.hdr.bz2',
    'a.fits.Z', 'a.zip', 'a.sif', 'a.sif.gz', 'script.pl', '.pl', 'a.001'])
def test_data_like_files_are_kept(name):
    assert not na.is_text_or_note(name)


@pytest.mark.parametrize('path, expected', [
    ('/raw/20260315/a.fits', (2026, 3, 15)),
    ('/raw/20260315/sub/a.fits', (2026, 3, 15)),
    ('/legacy/BC/2021/21mai24/a.fits', (2021, 5, 24)),
    ('/legacy/21mai24/a.fits', (2021, 5, 24)),
    ('/legacy/BC/1998/12mar98/a.fits', (1998, 3, 12)),
    ('/legacy/12mar98/a.fits', (1998, 3, 12)),
    ('/legacy/2012/24out12/a.fits', (2012, 10, 24)),
    ('/legacy/2024/21mai24/a.fits', (2024, 5, 21)),
    ('/legacy/misc/a.fits', (None, None, None)),
])
def test_night_date(path, expected):
    assert na.night_date(path) == expected


def test_night_date_fallback():
    assert na.night_date('/x/a.fits', '2019-07-02T01:02:03') == (2019, 7, 2)
    assert na.night_date('/x/a.fits', 'junk') == (None, None, None)


def test_make_row():
    assert na.make_row('/raw//20260315/./a.fits', '  bad  ') == {
        'name': 'a.fits', 'location': '/raw/20260315', 'year': 2026,
        'month': 3, 'day': 15, 'reason': 'bad'}
    assert len(na.make_row('/r/a.fits', 'x' * 2000)['reason']) == 1000
    assert na.make_row('/r/notes.txt', 'bad') is None


def result(path, valid=False, **extra):
    return dict({'file': path, 'valid': valid, 'excluded': False,
                 'reason': '', 'issues': []}, **extra)


RESULTS = [
    result('/r/rejected.fits', issues=[
        {'level': 'ERROR', 'message': 'bad header'}]),
    result('/r/excluded.fits', excluded=True, reason='focus'),
    result('/r/failed.fits', valid=True),
    result('/r/duplicate.fits', valid=True),
    result('/r/foreign.fits', foreign=True),
    result('/r/inserted.fits', valid=True),
]
FAILURES = [
    {'file': '/r/failed.fits', 'reason': 'boom'},
    {'file': '/r/duplicate.fits',
     'reason': 'already in the database (duplicate raw_path): x'},
]


def test_rows_from_results():
    assert reasons(na.rows_from_results(RESULTS, FAILURES)) == {
        'rejected.fits': 'bad header', 'excluded.fits': 'excluded: focus',
        'failed.fits': 'insert failed: boom'}


def test_record_cycle_records_refusals_and_forgets_archived(monkeypatch):
    calls = []
    monkeypatch.setattr(na, 'update', lambda schema, rows, archived, *a:
                        calls.append((reasons(rows), archived)))
    na.record_cycle('dev', RESULTS, FAILURES)
    assert calls[0][1] == ['/r/duplicate.fits', '/r/inserted.fits']

    na.record_cycle('dev', RESULTS, insert_error=RuntimeError('down\nmore'))
    rows, archived = calls[1]
    assert rows['inserted.fits'] == 'insert failed: down'
    assert archived == []


def test_hooks_never_raise(caplog):
    na.record_cycle('dev', RESULTS, FAILURES)  # make_engine raises
    na.record_cycle('dev', [{}])
    assert caplog.text.count('Could not update dev.not_archived') == 2


def test_table_and_upsert():
    table = build_models('dev').NotArchived.__table__
    assert table.fullname == 'dev.not_archived'
    assert [c.name for c in table.columns] == [
        'name', 'location', 'year', 'month', 'day', 'reason']
    assert [c.name for c in table.primary_key] == ['location', 'name']

    executed = []

    class Engine:
        def begin(self):
            return closing(self)

        def execute(self, statement, rows):
            executed.append((str(statement.compile(
                dialect=postgresql.dialect())), rows))

        def close(self):
            pass

    rows = [na.make_row('/r/a.fits', 'one'), None,
            na.make_row('/r/a.fits', 'two')]
    assert na.record(Engine(), 'dev', rows) == 1
    [(statement, written)] = executed
    assert 'ON CONFLICT (location, name) DO UPDATE' in statement
    assert reasons(written) == {'a.fits': 'two'}


def test_rows_from_issue_logs(tmp_path):
    def entry(ts, kind, file, **extra):
        return json.dumps(dict(ts=ts, type=kind, file=file, **extra))

    (tmp_path / 'b.jsonl').write_text('\n'.join([
        entry('2026-01-02', 'excluded', '/r/a.fits', reason='test'),
        entry('2026-01-01', 'rejected', '/r/b.fits',
              messages=[{'level': 'CRITICAL', 'message': 'no INSTRUME'}]),
        entry('2026-01-01', 'insert_failed', '/r/c.fits', reason='boom'),
        json.dumps({'type': 'batch'}), 'not json']))
    (tmp_path / 'a.jsonl').write_text('\n'.join([
        entry('2026-01-01', 'insert_failed', '/r/a.fits', reason='old'),
        entry('2026-01-03', 'insert_failed', '/r/c.fits',
              reason='already in the database (duplicate raw_path)')]))
    assert reasons(na.rows_from_issue_logs(tmp_path)) == {
        'a.fits': 'excluded: test', 'b.fits': 'no INSTRUME'}


def state(path, columns, rows):
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(f'CREATE TABLE files ({columns})')
        marks = ', '.join('?' * len(rows[0]))
        conn.executemany(f'INSERT INTO files VALUES ({marks})', rows)
    return path


def test_rows_from_pipeline_state(tmp_path):
    night = '/mnt/bc060/26mar15'
    db = state(tmp_path / 's.db', 'src_path, dst_nfs_path, status', [
        (f'{night}/ok.fits', '/dst', 'SYNCED'),
        (f'{night}/foco.fits', None, 'EXCLUDED'),
        (f'{night}/empty.fits', None, 'CORRUPT'),
        (f'{night}/lost.fits', None, 'FAILED'),
        (f'{night}/notes.txt', None, 'EXCLUDED')])
    (tmp_path / 'bc060_pipeline_20260315.log').write_text(
        '2026-03-15 [INFO] Excluded (focus, rule E3), not copied: '
        f'{night}/foco.fits\n')
    (tmp_path / 'bc060_corrupt_files.tsv').write_text(
        'logged_at\tnight\trun_number\tstatus\tsrc_path\treason\n'
        f'x\t20260315\t1\tCORRUPT\t{night}/empty.fits\tempty file\n')
    rows = na.rows_from_pipeline_state(db, tmp_path)
    assert reasons(rows) == {
        'foco.fits': 'EXCLUDED: focus, rule E3',
        'empty.fits': 'CORRUPT: empty file',
        'lost.fits': 'FAILED: (reason not recorded)'}
    assert rows[0]['day'] == 15
    assert na.synced_paths(db) == [f'{night}/ok.fits']


def test_rows_from_legacy_state(tmp_path):
    db = state(
        tmp_path / 'l.db',
        'key, src_path, telescope, night, status, reason, target, updated', [
            ('1', 'BC/x/a.fits.gz', 't', '20200102', 'IGNORED', 'twin', '', ''),
            ('2', 'BC/x/b.fits', 't', '20200102', 'SYNCED', '', 'b.hdr', ''),
            ('3', 'BC/x/obs.txt', 't', '20200102', 'IGNORED', 'text', '', '')])
    assert na.rows_from_legacy_state(db, '/mnt/legacy') == [{
        'name': 'a.fits.gz', 'location': '/mnt/legacy/BC/x', 'year': 2020,
        'month': 1, 'day': 2, 'reason': 'IGNORED: twin'}]
    assert na.synced_paths(db, '/mnt/legacy') == ['/mnt/legacy/BC/x/b.fits']


def test_cli_dry_run(tmp_path, capsys):
    (tmp_path / 'a.jsonl').write_text(json.dumps(
        {'ts': '1', 'type': 'excluded', 'file': '/r/a.fits', 'reason': 'bad'}))
    assert na.main(['load-issues', '--dir', str(tmp_path), '--dry-run']) == 0
    out = capsys.readouterr().out
    assert '1 row(s)' in out and 'Dry run' in out


def test_path_state(tmp_path):
    (tmp_path / 'night').mkdir()
    (tmp_path / 'night' / 'a.fits').touch()
    found = str(tmp_path / 'night' / 'a.fits')
    renamed = str(tmp_path / 'night' / 'b.fits')
    gone = str(tmp_path / 'gone' / 'a.fits')
    assert na.path_state([found, renamed, gone]) == {
        found: True, renamed: False, gone: False}


def test_path_state_of_a_dead_or_unmounted_mount(tmp_path, monkeypatch):
    dead, unmounted = tmp_path / 'dead', tmp_path / 'unmounted'
    dead.mkdir()
    unmounted.mkdir()
    monkeypatch.setattr(na, '_mount_points',
                        lambda: {str(dead), str(unmounted)})
    release = threading.Event()
    isdir = os.path.isdir

    def hang(path):
        if str(path) == str(dead):
            release.wait(10)
        return isdir(path)

    monkeypatch.setattr(os.path, 'isdir', hang)
    paths = [str(dead / 'n' / 'a.fits'), str(unmounted / 'n' / 'a.fits')]
    try:
        assert na.path_state(paths, timeout=0.05) == dict.fromkeys(paths)
    finally:
        release.set()


def test_mount_root():
    points = {'/mnt/sparc4/win1'}
    assert na._mount_root('/mnt/sparc4/win1/n/a.fits', points) == '/mnt/sparc4/win1'
    assert na._mount_root('/mnt/sto01/bc060/n/a.fits', points) == '/mnt/sto01'
    assert na._mount_root('/r/a.fits', points) == '/r'


def test_vanished_files_are_left_out(tmp_path):
    (tmp_path / 'a.jsonl').write_text('\n'.join(
        json.dumps({'ts': '1', 'type': 'excluded', 'file': f'/r/{name}.fits',
                    'reason': 'bad'}) for name in ('gone', 'unknown', 'here')))
    exists = {'/r/gone.fits': False, '/r/unknown.fits': None,
              '/r/here.fits': True}
    assert set(reasons(na.rows_from_issue_logs(tmp_path, exists))) == {
        'unknown.fits', 'here.fits'}
    assert len(na.rows_from_issue_logs(tmp_path)) == 3


def test_cli_dry_run_counts_vanished_files(tmp_path, capsys):
    (tmp_path / 'raw').mkdir()
    (tmp_path / 'raw' / 'here.fits').touch()
    (tmp_path / 'a.jsonl').write_text('\n'.join(
        json.dumps({'ts': '1', 'type': 'excluded', 'reason': 'bad',
                    'file': str(tmp_path / 'raw' / name)})
        for name in ('here.fits', 'renamed.fits')))
    command = ['load-issues', '--dir', str(tmp_path), '--dry-run']
    assert na.main(command) == 0
    out = capsys.readouterr().out
    assert 'Skipped as vanished: 1.' in out and '1 row(s)' in out
    assert na.main(command + ['--no-exists-check']) == 0
    assert '2 row(s)' in capsys.readouterr().out


def test_sweep_roots(monkeypatch):
    for name, value in (('SWEEP_SOURCE', 'raw/a'), ('SWEEP_OWN', '/mnt/b/'),
                        ('SWEEP_NESTED', '/mnt/b/sub'),
                        ('SWEEP_SIBLING', '/mnt/b2'), ('SWEEP_EXTRA', '/mnt/c')):
        monkeypatch.setenv(name, value)
    monkeypatch.delenv('SWEEP_UNSET', raising=False)
    instruments = {name: {'raw_data_directory': f'$SWEEP_{name}'}
                   for name in ('OWN', 'NESTED', 'SIBLING', 'UNSET')}
    config = {
        'data_root': '/data',
        'sources': {'s': {'raw_data_directory': '$SWEEP_SOURCE',
                          'instruments': ['cam1']}},
        'instruments': dict(instruments, cam1={}),
        'sweep_roots': ['$SWEEP_EXTRA', '$SWEEP_OWN', '$SWEEP_UNSET']}
    assert na.sweep_roots(config) == [
        '/data/raw/a', '/mnt/b', '/mnt/b2', '/mnt/c']


NOW = 1_800_000_000


def put(path, age_days=30):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'')
    os.utime(path, (NOW - age_days * 86400,) * 2)
    return str(path)


def test_sweep_rows(tmp_path):
    night = tmp_path / '20260315'
    archived = put(night / 'archived.fits')
    known = put(night / 'known.fits')
    everything = {archived, known, put(night / 'young.fits', age_days=1),
                  put(night / 'obs.txt')}
    for name in ('lost.fits', 'twin.fits.gz', 'head.hdr', 'bundle.zip'):
        everything.add(put(night / name))
    put(tmp_path / '.hidden' / 'h.fits')
    (night / 'link.fits').symlink_to(archived)
    everything.add(str(night / 'link.fits'))

    skipped = []
    rows, seen = na.sweep_rows(tmp_path, {archived}, {known}, NOW,
                               skipped=skipped)
    assert reasons(rows) == {
        'lost.fits': na.NEVER_INGESTED, 'twin.fits.gz': na.NEVER_INGESTED,
        'head.hdr': na.NEVER_INGESTED, 'bundle.zip': na.NOT_FITS}
    assert seen == everything
    assert sorted(skipped) == [str(tmp_path / '.hidden'),
                               str(night / 'link.fits')]
    assert (rows[0]['location'], rows[0]['month']) == (str(night), 3)


def test_sweep_rows_leaves_an_unmounted_share_alone(tmp_path):
    share = tmp_path / 'share'
    share.mkdir()
    skipped = []
    assert na.sweep_rows(tmp_path, set(), set(), NOW, mounts={str(share)},
                         skipped=skipped) == ([], set())
    assert skipped == [str(share)]


def test_sweep_records_new_files_and_forgets_vanished(tmp_path, monkeypatch,
                                                      capsys):
    lost = put(tmp_path / 'root' / 'lost.fits')
    root = str(tmp_path / 'root')
    share = tmp_path / 'root' / 'share'
    share.mkdir()
    (tmp_path / 'empty').mkdir()
    known = {f'{root}/gone.fits', f'{share}/offline.fits'}
    written, forgotten = [], []
    monkeypatch.setattr(na, 'make_engine', lambda: 'engine')
    monkeypatch.setattr(na, '_mount_points', lambda: {str(share)})
    monkeypatch.setattr(na, 'load_recorded', lambda *a: (set(), known))
    monkeypatch.setattr(na, 'record', lambda engine, schema, rows:
                        written.extend(rows))
    monkeypatch.setattr(na, 'forget', lambda engine, schema, paths:
                        forgotten.extend(paths) or len(paths))
    monkeypatch.setattr(na, 'prune', lambda *a: 0)

    assert na.main(['sweep', '--root', root, str(tmp_path / 'empty')]) == 0
    assert [os.path.join(r['location'], r['name']) for r in written] == [lost]
    assert forgotten == [f'{root}/gone.fits']
    out = capsys.readouterr().out
    assert f'{tmp_path}/empty: skipped, not reachable' in out
    assert '1 new row(s), 1 vanished row(s) removed' in out


def test_sweep_dry_run(tmp_path, capsys):
    put(tmp_path / 'a.fits')
    assert na.main(['sweep', '--root', str(tmp_path), '--dry-run']) == 0
    assert '1 file(s) seen, 1 new row(s)' in capsys.readouterr().out


def test_sweep_skip_drops_only_the_named_roots():
    config = {
        'data_root': '/',
        'sweep_skip': ['Robocam', 's'],
        'sources': {'s': {'raw_data_directory': '/mnt/s'}},
        'instruments': {
            'robocam': {'raw_data_directory': '/mnt/r'},
            'nested': {'raw_data_directory': '/mnt/r/sub'},
            'other': {'raw_data_directory': '/mnt/s/sub'}}}
    assert na.sweep_roots(config) == ['/mnt/r/sub', '/mnt/s/sub']


def test_rows_from_tsv(capsys):
    text = ('# refused by the T80S conversion\n'
            '\n'
            '/ssdsto1/raw/t80s/20260101/a.fits\tconversion failed: truncated\n'
            'no tab on this line\n'
            '/ssdsto1/raw/t80s/20260101/obslog.txt\tnote\n'
            '/ssdsto1/raw/t80s/20260102/b.fits\treason with\ta tab\n')
    rows = na.rows_from_tsv(io.StringIO(text))
    assert reasons(rows) == {
        'a.fits': 'conversion failed: truncated',
        'b.fits': 'reason with\ta tab'}
    assert rows[0]['location'] == '/ssdsto1/raw/t80s/20260101'
    assert rows[0]['day'] == 1
    assert 'Line 4: no tab' in capsys.readouterr().out


def test_cli_record_dry_run(tmp_path, capsys):
    listing = tmp_path / 'failed.tsv'
    listing.write_text('/r/night/a.fits\tconversion failed: bad header\n')
    assert na.main(['record', '--from', str(listing), '--dry-run']) == 0
    out = capsys.readouterr().out
    assert '1 row(s)' in out and 'Dry run' in out

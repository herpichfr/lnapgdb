"""
The releases of lnapgdb.load_processed that need no database: the command
line, the selection, the comparison with the members, the file checks and the
view statements. The rest is in test_load_processed_pg.py.
"""

import hashlib
from datetime import date, datetime, timezone

import pytest

from lnapgdb import load_processed as lp
from lnapgdb.processed_model import release_view_sql


@pytest.fixture(autouse=True)
def _no_database(monkeypatch):
    """libpq does not go through the socket guard of conftest."""
    def refuse():
        raise AssertionError('tests must not connect to the database')
    monkeypatch.setattr(lp, 'make_engine', refuse)


@pytest.mark.parametrize('argv', [
    ['--release', 'dr1', '-s', 'dev'],
    ['--release', 'dr1', '--select', 'night=20260101'],
    ['--freeze', 'dr1'], ['--drop-release', 'dr1'],
    ['--select', 'night=20260101', '-s', 'dev', 'night'],
    ['--freeze', 'dr1', '-s', 'dev', '--description', 'x'],
    ['--freeze', 'dr1', '-s', 'dev', 'manifest.json'],
    ['--releases', 'manifest.json'],
    ['--releases', '--allow-unlinked'],
    ['--releases', '--dry-run'],
    ['--drop-release', 'dr1', '-s', 'dev', '--dry-run'],
    ['--freeze', 'dr1', '--drop-release', 'dr1', '-s', 'dev']])
def test_incomplete_command_lines(argv):
    with pytest.raises(SystemExit) as error:
        lp.main(argv)
    assert error.value.code == 2


@pytest.mark.parametrize('argv, message', [
    (['--release', 'DR1', '--select', 'night=20260101'], 'release name'),
    (['--release', '1dr', '--select', 'night=20260101'], 'release name'),
    (['--release', '', '--select', 'night=20260101'], 'release name'),
    (['--freeze', 'a;drop'], 'release name'),
    (['--drop-release', 'x' * 41], 'release name'),
    (['--release', 'dr1', '--select', 'nights=20260101'], 'not one of'),
    (['--release', 'dr1', '--select', 'night'], 'not one of'),
    (['--release', 'dr1', '--select', 'instrument='], 'an empty value'),
    (['--release', 'dr1', '--select', 'night=20261301'], 'not YYYYMMDD'),
    (['--release', 'dr1', '--select', 'night=20260102-20260101'],
     'not YYYYMMDD')])
def test_refused_before_the_database(monkeypatch, capsys, argv, message):
    monkeypatch.setattr(lp, 'make_engine', lambda: pytest.fail('connected'))
    assert lp.main([*argv, '-s', 'dev']) == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize('argv', [
    ['--release', 'dr1', '--select', 'night=20260101'],
    ['--freeze', 'dr1'], ['--drop-release', 'dr1'], ['--releases']])
def test_a_schema_not_allowed_is_refused(argv, capsys):
    assert lp.main([*argv, '-s', 'prod']) == 2
    assert 'is not allowed' in capsys.readouterr().err


@pytest.mark.parametrize('argv, name, called', [
    (['--release', 'dr1', '--select', 'night=20260101', '--select',
      'instrument=a', '-s', 'dev'], 'make_release',
     ('dev', 'dr1', ['night=20260101', 'instrument=a'], None, False)),
    (['--release', 'dr1', '--select', 'night=20260101', 'telescope=t',
      '--description', 'd', '--dry-run', '-s', 'dev'], 'make_release',
     ('dev', 'dr1', ['night=20260101', 'telescope=t'], 'd', True)),
    (['--freeze', 'dr1', '-s', 'dev'], 'freeze_release',
     ('dev', 'dr1', False, False)),
    (['--freeze', 'dr1', '--dry-run', '--allow-unlinked', '-s', 'dev'],
     'freeze_release', ('dev', 'dr1', True, True)),
    (['--drop-release', 'dr1', '-s', 'dev'], 'drop_release', ('dev', 'dr1')),
    (['--releases'], 'show_releases', ('dev',))])
def test_the_commands(monkeypatch, argv, name, called):
    calls = []
    monkeypatch.setattr(lp, name, lambda *args: calls.append(args) or 0)
    assert lp.main(argv) == 0
    assert calls == [called]


def test_a_selection():
    selection = lp.parse_selection([
        'night=20260101-20260131,20260203', 'programme=S2026AB-07',
        'night=20260203', 'instrument=SPLUSINST'])
    assert selection == {
        'night': ['20260101-20260131', '20260203'],
        'programme': ['S2026AB-07'], 'instrument': ['SPLUSINST']}
    assert lp.selection_text(selection) == (
        'night=20260101-20260131,20260203 instrument=SPLUSINST '
        'programme=S2026AB-07')
    assert lp.night_range('20260101-20260131') == (date(2026, 1, 1),
                                                   date(2026, 1, 31))
    assert lp.night_range('20260101') == (date(2026, 1, 1),) * 2


def test_compare_members():
    def row(path, cat=None):
        return {'rawpath': path, 'cat_uuid': cat}

    members = {1: row('a', 'c1'), 2: row('b', 'c2'), 3: row('c', 'c3'),
               4: row('d', 'c4')}
    selected = {2: row('b', 'c9'), 3: row('c'), 10: row('a', 'c10'),
                11: row('e')}
    assert lp.compare_members(selected, members,
                              lambda r: r['rawpath']) == (
        [10, 11], {1: 10}, [2])
    assert lp.compare_members({}, members, lambda r: r['rawpath']) == (
        [], {}, [])


@pytest.mark.parametrize('state, path, there', [
    ('present', '/a', True), ('superseded', '/a', True),
    ('kept', '/a', True), ('on-tape', '/a', True), ('deleted', '/a', False),
    (None, '/a', False), ('present', None, False)])
def test_releasable_file(state, path, there):
    assert lp.releasable_file(state, path) is there


def test_file_problems(tmp_path, monkeypatch):
    path = tmp_path / 'a.fits'
    path.write_bytes(b'data')
    sha = hashlib.sha256(b'data').hexdigest()
    monkeypatch.setattr(lp, 'reachable', lambda root: True)

    def problem(**values):
        one = {'kind': 'product', 'path': str(path), 'sha256': sha,
               'sources_loaded': None, **values}
        return lp.file_problem(one, set(), {})

    assert problem() is None
    assert problem(sha256='0' * 64) == 'sha256 differs'
    assert problem(path=str(tmp_path / 'b.fits')) == 'missing'
    assert problem(path=None) == 'no path or sha256 recorded'
    assert problem(sha256=None) == 'no path or sha256 recorded'
    assert problem(path=str(tmp_path)).startswith('cannot be read')
    assert problem(path='a.fits') == 'on a path that is never read'
    assert problem(path='/mnt/bc060/a.fits') == 'on a path that is never read'
    assert problem(kind='catalog', sources_loaded=False) == (
        'its sources are not loaded')
    monkeypatch.setattr(lp, 'reachable', lambda root: False)
    assert problem().startswith('not reachable')


@pytest.mark.parametrize('sha, action', [
    ('one', 'unchanged'), ('two', 'unchanged'), ('three', 'insert')])
def test_two_frozen_rows_of_one_product(sha, action):
    moment = datetime(2025, 11, 8, tzinfo=timezone.utc)
    rows = [{'produuid': 'p', 'frozen': True, 'checksum_sha256': one,
             'is_current': one == 'two', 'manifest_created': moment}
            for one in ('one', 'two')]
    assert lp.frame_action('p', 'p', sha, rows, moment)[0] == action


def view_statements(sequences=True):
    return dict(release_view_sql('dev', 'dr1', 7, sequences))


def test_the_views():
    views = view_statements()
    assert list(views) == ['release_dr1_frames', 'release_dr1_sources',
                           'release_dr1_sequences']
    for name, sql in views.items():
        assert sql.startswith(f'CREATE VIEW dev.{name} AS\nSELECT ')
        assert sql.endswith('release_id = 7')
        for column in ('is_current', 'current_uuid', '.frozen'):
            assert column not in sql, (name, column)
    frames = views['release_dr1_frames']
    for column in ('t.id AS frame_id', 't.raw_id', 't.product_path',
                   'm.cat_uuid', 'c.path AS cat_path',
                   'c.sha256 AS cat_sha256',
                   'c.file_state AS cat_file_state',
                   'c.pipeline_id AS cat_pipeline_id', 'c.zp AS zp'):
        assert column in frames
    assert 'LEFT JOIN dev.processed_catalog' in frames
    sources = views['release_dr1_sources']
    assert 's.cat_uuid = c.cat_uuid AND s.night = c.night' in sources
    assert 'm.frame_id' in sources and 's.frame_id' not in sources
    assert 's."RA_deg"' in sources
    assert list(view_statements(sequences=False)) == [
        'release_dr1_frames', 'release_dr1_sources']


def test_the_sources_view_names_the_nights_of_its_catalogues():
    sql = dict(release_view_sql(
        'dev', 'dr1', 7, False,
        [date(2025, 2, 5), date(2025, 1, 5), date(2025, 2, 5)]))
    assert sql['release_dr1_sources'].endswith(
        "release_id = 7\n  AND s.night = ANY (ARRAY[DATE '2025-01-05', "
        "DATE '2025-02-05'])")
    assert 'DATE' not in sql['release_dr1_frames']


def test_the_longest_view_name_fits():
    name = 'x' * 40
    lp.check_release_name(name)
    assert max(len(view) for view, _ in release_view_sql(
        'dev', name, 1, True)) <= 63

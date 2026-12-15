"""
Raw roots shared by instruments: an instrument's own raw_data_directory shared
with another one, and the "sources" section (CAM1, CAM2 and CAM4 can each be in
the BC060 root and in the ZE060 root, routed by INSTRUME).
"""

import json
import logging
import sys
from datetime import datetime

import pytest
from astropy.io import fits

from lnapgdb import ingest_report, observation_manager
from lnapgdb.data_collector import (DataCollector, resolve_legacy_instruments,
                                    resolve_exclusion_rules,
                                    resolve_ignored_keywords,
                                    resolve_night_folder_roots,
                                    resolve_shared_directory_siblings)
from lnapgdb.database_checker import DatabaseChecker
from lnapgdb.file_watcher import FileWatcher, resolve_instrument_directories
from lnapgdb.sources import (instrument_raw_directories,
                             iter_instrument_directories, resolve_sources)


def _config(root, failed=None):
    inst = {'raw_data_directory': root, 'legacy': True}
    if failed:
        inst['failed_directory'] = failed
    return {'data_root': '', 'instruments': {
        'sparc4': {'raw_data_directory': '/sparc4/raw'},
        'cam2': dict(inst), 'cam4': dict(inst)},
        'reporting': {'instruments': ['cam2', 'cam4']}}


def _write_fits(path, instrume=None, **cards):
    header = fits.PrimaryHDU().header
    if instrume is not None:
        header['INSTRUME'] = instrume
    for key, value in cards.items():
        header[key] = value
    fits.PrimaryHDU(header=header).writeto(path)
    return str(path)


# ---- resolver ---------------------------------------------------------------

def test_resolver_pairs_the_instruments_of_one_directory():
    config = _config('/mnt/ze060')
    assert resolve_shared_directory_siblings(config) == {
        'cam2': {'cam4'}, 'cam4': {'cam2'}}


def test_resolver_leaves_out_instruments_with_their_own_directory():
    siblings = resolve_shared_directory_siblings(_config('/mnt/ze060'))
    assert 'sparc4' not in siblings


def test_resolver_expands_env_vars_and_normalises_the_path(monkeypatch):
    monkeypatch.setenv('SHARED_RAW', '/mnt/ze060/')
    config = _config('$SHARED_RAW')
    config['instruments']['cam4']['raw_data_directory'] = '/mnt//ze060'
    assert resolve_shared_directory_siblings(config) == {
        'cam2': {'cam4'}, 'cam4': {'cam2'}}


def test_resolver_joins_a_relative_directory_to_data_root():
    config = _config('ze060')
    config['data_root'] = '/mnt'
    config['instruments']['cam4']['raw_data_directory'] = '/mnt/ze060/'
    assert resolve_shared_directory_siblings(config) == {
        'cam2': {'cam4'}, 'cam4': {'cam2'}}


def test_resolver_distinct_directories_share_nothing():
    config = _config('/mnt/ze060')
    config['instruments']['cam4']['raw_data_directory'] = '/mnt/other'
    assert resolve_shared_directory_siblings(config) == {}


def test_resolver_on_the_tracked_config(config, monkeypatch):
    for var, value in (('SPARC4_PATH', '/s4'), ('ECHARPE_PATH', '/ec'),
                       ('IAGPOL_PATH', '/ia'), ('BC060_PATH', '/bc'),
                       ('ZE060_PATH', '/mnt/sto01/ze060/'),
                       ('ROBOCAM_PATH', '/rc')):
        monkeypatch.setenv(var, value)
    assert resolve_shared_directory_siblings(config) == {
        'cam1': {'cam2', 'cam4'}, 'cam2': {'cam1', 'cam4'},
        'cam4': {'cam1', 'cam2'}}
    assert config['reporting']['instruments'] == [
        'sparc4', 'cam1', 'cam2', 'cam4']


def test_resolver_without_config():
    assert resolve_shared_directory_siblings(None) == {}
    assert resolve_shared_directory_siblings({}) == {}


# ---- process_file -----------------------------------------------------------

def test_sibling_file_is_foreign_and_leaves_no_issue(tmp_path, caplog):
    path = _write_fits(tmp_path / 'a_CAM2_000001.fits', 'Cam2')
    with caplog.at_level(logging.DEBUG):
        result = DataCollector.process_file(
            path, instrument_models_cache={}, expected_instrument='cam4',
            shared_siblings={'cam2'})
    assert result == {'foreign': True, 'file': path,
                      'instrument_name': 'cam2', 'issues': []}
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any(r.levelno == logging.DEBUG and 'cam4' in r.getMessage()
               for r in caplog.records)


def test_non_sibling_foreign_instrume_is_still_an_error(tmp_path):
    path = _write_fits(tmp_path / 'a_CAM3_000001.fits', 'Cam3')
    result = DataCollector.process_file(
        path, instrument_models_cache={}, expected_instrument='cam4',
        shared_siblings={'cam2'})
    assert result['error'] is True
    assert not result.get('foreign')
    assert result['instrument_name'] == 'cam4'
    assert [i['level'] for i in result['issues']] == ['ERROR']


def test_without_siblings_another_instrument_is_still_an_error(tmp_path):
    path = _write_fits(tmp_path / 'a_CAM2_000001.fits', 'Cam2')
    result = DataCollector.process_file(
        path, instrument_models_cache={}, expected_instrument='cam4')
    assert result['error'] is True
    assert not result.get('foreign')


def test_missing_instrume_stays_critical_with_siblings(tmp_path):
    path = _write_fits(tmp_path / 'a_000001.fits')
    result = DataCollector.process_file(
        path, instrument_models_cache={}, expected_instrument='cam4',
        shared_siblings={'cam2'})
    assert result['error'] is True
    assert [i['level'] for i in result['issues']] == ['CRITICAL']


def test_siblings_are_ignored_without_expected_instrument(tmp_path):
    path = _write_fits(tmp_path / 'a_CAM2_000001.fits', 'Cam2')
    result = DataCollector.process_file(
        path, instrument_models_cache={}, shared_siblings={'cam2'})
    assert not result.get('foreign')


# ---- collect_data -----------------------------------------------------------

def test_collect_data_buckets_foreign_files_nowhere(tmp_path, test_logger,
                                                    caplog):
    failed = tmp_path / 'failed'
    config = _config('/mnt/ze060', failed=str(failed))
    path = _write_fits(tmp_path / 'a_CAM2_000001.fits', 'Cam2')
    collector = DataCollector(
        fits_files=[path], instrument_models_cache={}, nprocs=1,
        config=config, logger=test_logger, instrument='cam4')
    with caplog.at_level(logging.INFO):
        p_df, i_df = collector.collect_data()
    assert p_df.empty and i_df.empty
    assert collector.foreign_files == [path]
    assert collector.last_results == []
    assert collector.outcome_counts() == {
        'valid': 0, 'excluded': 0, 'rejected': 0}
    assert not failed.exists()
    assert any('belong to another instrument sharing this raw directory'
               in r.getMessage() and r.levelno == logging.INFO
               for r in caplog.records)


def test_collect_data_still_rejects_a_non_sibling(tmp_path, test_logger):
    config = _config('/mnt/ze060', failed=str(tmp_path / 'failed'))
    config['instruments']['cam4']['raw_data_directory'] = '/mnt/other'
    path = _write_fits(tmp_path / 'a_CAM2_000001.fits', 'Cam2')
    collector = DataCollector(
        fits_files=[path], instrument_models_cache={}, nprocs=1,
        config=config, logger=test_logger, instrument='cam4')
    collector.collect_data()
    assert collector.foreign_files == []
    assert collector.outcome_counts()['rejected'] == 1


# ---- disk side --------------------------------------------------------------

def test_drop_sibling_files_keeps_what_it_cannot_attribute(tmp_path):
    cam2 = _write_fits(tmp_path / 'a_CAM2_1.fits', 'Cam2')
    cam4 = _write_fits(tmp_path / 'a_CAM4_1.fits', 'CAM4')
    none = _write_fits(tmp_path / 'a_none.fits')
    other = _write_fits(tmp_path / 'a_CAM3_1.fits', 'Cam3')
    broken = tmp_path / 'a_broken.fits'
    broken.write_text('not a fits file')
    files = [cam2, cam4, none, other, str(broken)]
    assert ingest_report.drop_sibling_files(files, {'cam2'}) == [
        cam4, none, other, str(broken)]
    assert ingest_report.drop_sibling_files(files, {'cam4'}) == [
        cam2, none, other, str(broken)]


def _build(config, tmp_path, instrument, monkeypatch):
    monkeypatch.setattr(ingest_report, 'query_db_paths',
                        lambda *a, **k: [])
    monkeypatch.setattr(ingest_report, 'query_db_by_filename',
                        lambda *a, **k: {})
    monkeypatch.setattr(ingest_report, 'load_activity',
                        lambda *a, **k: {'found': False, 'records': [],
                                         'bad_lines': 0})
    return ingest_report.build_report(
        config, tmp_path, '20261117', instrument, 'dev',
        datetime(2026, 11, 18, 12, 0))


def test_report_counts_only_the_files_of_the_instrument(tmp_path,
                                                        monkeypatch):
    night = tmp_path / 'raw' / '20261117'
    night.mkdir(parents=True)
    _write_fits(night / 'x_CAM2_1.fits', 'Cam2')
    _write_fits(night / 'x_CAM2_2.fits', 'Cam2')
    _write_fits(night / 'x_CAM4_1.fits', 'Cam4')
    config = _config(str(tmp_path / 'raw'))
    cam2 = _build(config, tmp_path, 'cam2', monkeypatch)
    cam4 = _build(config, tmp_path, 'cam4', monkeypatch)
    assert (cam2['summary']['n_disk'], cam2['summary']['n_missing']) == (2, 2)
    assert (cam4['summary']['n_disk'], cam4['summary']['n_missing']) == (1, 1)


def test_report_of_an_instrument_without_siblings_reads_no_header(
        tmp_path, monkeypatch):
    night = tmp_path / 'raw' / '20261117'
    night.mkdir(parents=True)
    _write_fits(night / 'x_CAM2_1.fits', 'Cam2')
    config = _config(str(tmp_path / 'raw'))
    config['instruments']['cam4']['raw_data_directory'] = str(tmp_path / 'o')

    def refuse(*args, **kwargs):
        raise AssertionError('no header read expected')
    monkeypatch.setattr(ingest_report, 'drop_sibling_files', refuse)
    report = _build(config, tmp_path, 'cam2', monkeypatch)
    assert report['summary']['n_disk'] == 1


# ---- database_checker -------------------------------------------------------

def test_database_checker_scans_a_shared_directory_once(tmp_path):
    raw = tmp_path / 'raw'
    (raw / '20261117').mkdir(parents=True)
    _write_fits(raw / '20261117' / 'x_CAM2_1.fits', 'Cam2')
    checker = DatabaseChecker(config=_config(str(raw) + '/'),
                              date='20261117')
    assert checker.directories == [raw]
    assert len(checker.scan_files()) == 1


# =============================================================================
# Sources: CAM1, CAM2 and CAM4 in either raw root (BC060, ZE060)
# =============================================================================

CAMERAS = ['cam1', 'cam2', 'cam4']


def _source_config(bc, ze, failed_bc=None, failed_ze=None, sparc4='/sparc4/raw',
                   source_failed=True):
    """cam1/cam2/cam4 have no raw_data_directory: the sources give it."""
    def inst(failed):
        data = {'legacy': True}
        if failed:
            data['failed_directory'] = failed
        return data

    def source(raw, failed):
        data = {'raw_data_directory': raw, 'instruments': list(CAMERAS)}
        if failed and source_failed:
            data['failed_directory'] = failed
        return data

    return {
        'data_root': '',
        'sources': {'bc060': source(bc, failed_bc),
                    'ze060': source(ze, failed_ze)},
        'instruments': {
            'sparc4': {'raw_data_directory': sparc4,
                       'enforce_night_folder': True},
            'cam1': inst(failed_bc), 'cam2': inst(failed_ze),
            'cam4': inst(failed_ze)},
        'reporting': {'instruments': ['sparc4'] + CAMERAS}}


# ---- sources resolution -----------------------------------------------------

def test_resolve_sources_expands_vars_and_lower_cases(monkeypatch):
    monkeypatch.setenv('SRC_BC', '/mnt/bc060/')
    config = {'data_root': '/', 'sources': {
        'BC060': {'raw_data_directory': '$SRC_BC',
                  'failed_directory': '/failed/bc',
                  'instruments': ['Cam1', 'cam2', 'CAM1']},
        'empty': {'instruments': ['cam1']},
        'bad': 'not an object'}}
    assert resolve_sources(config) == {'bc060': {
        'directory': '/mnt/bc060', 'instruments': ['cam1', 'cam2'],
        'failed_directory': '/failed/bc'}}
    assert resolve_sources({}) == {}
    assert resolve_sources(None) == {}


def test_resolve_sources_joins_a_relative_root_to_data_root():
    config = {'data_root': '/mnt', 'sources': {
        'ze060': {'raw_data_directory': 'ze060/', 'instruments': ['cam2']}}}
    assert resolve_sources(config)['ze060']['directory'] == '/mnt/ze060'


# ---- the central helper -----------------------------------------------------

def test_helper_returns_the_roots_of_every_source_listing_the_instrument():
    config = _source_config('/mnt/bc060/', '/mnt//ze060')
    for camera in CAMERAS:
        assert instrument_raw_directories(config, camera) == [
            '/mnt/bc060', '/mnt/ze060']
    assert instrument_raw_directories(config, 'CAM1') == [
        '/mnt/bc060', '/mnt/ze060']


def test_helper_puts_the_own_directory_first_and_lists_a_root_once():
    config = _source_config('/mnt/bc060', '/mnt/ze060')
    config['instruments']['cam1']['raw_data_directory'] = '/own/cam1'
    config['instruments']['cam2']['raw_data_directory'] = '/mnt/ze060/'
    assert instrument_raw_directories(config, 'cam1') == [
        '/own/cam1', '/mnt/bc060', '/mnt/ze060']
    assert instrument_raw_directories(config, 'cam2') == [
        '/mnt/ze060', '/mnt/bc060']


def test_helper_for_an_instrument_listed_by_one_source_only():
    config = _source_config('/mnt/bc060', '/mnt/ze060')
    config['sources']['ze060']['instruments'] = ['cam2', 'cam4']
    assert instrument_raw_directories(config, 'cam1') == ['/mnt/bc060']
    assert instrument_raw_directories(config, 'cam2') == [
        '/mnt/bc060', '/mnt/ze060']


def test_helper_without_a_root_or_config():
    config = {'instruments': {'x': {}}}
    assert instrument_raw_directories(config, 'x') == []
    assert instrument_raw_directories(config, 'nobody') == []
    assert instrument_raw_directories(None, 'x') == []
    assert iter_instrument_directories(config) == []


def test_resolve_instrument_directories_gives_one_tuple_per_root(tmp_path):
    bc, ze = tmp_path / 'bc', tmp_path / 'ze'
    bc.mkdir()
    config = _source_config(str(bc), str(ze))
    cam1 = [(n, p, e) for n, p, e in resolve_instrument_directories(config)
            if n == 'cam1']
    assert cam1 == [('cam1', bc, True), ('cam1', ze, False)]


# ---- sibling resolution across two roots ------------------------------------

def test_siblings_share_any_root_not_only_the_first():
    config = _source_config('/mnt/bc060', '/mnt/ze060')
    assert resolve_shared_directory_siblings(config) == {
        'cam1': {'cam2', 'cam4'}, 'cam2': {'cam1', 'cam4'},
        'cam4': {'cam1', 'cam2'}}


def test_siblings_when_cameras_meet_in_one_root_only():
    config = _source_config('/mnt/bc060', '/mnt/ze060')
    config['sources']['bc060']['instruments'] = ['cam1', 'cam4']
    config['sources']['ze060']['instruments'] = ['cam2', 'cam4']
    assert resolve_shared_directory_siblings(config) == {
        'cam1': {'cam4'}, 'cam2': {'cam4'}, 'cam4': {'cam1', 'cam2'}}


def test_siblings_of_an_own_directory_equal_to_a_source_root():
    config = _source_config('/mnt/bc060', '/mnt/ze060')
    config['instruments']['robo'] = {'raw_data_directory': '/mnt/ze060/'}
    siblings = resolve_shared_directory_siblings(config)
    assert siblings['robo'] == set(CAMERAS)
    assert siblings['cam2'] == {'cam1', 'cam4', 'robo'}


def test_tracked_config_has_sources_and_no_literal_path(config, monkeypatch):
    for var, value in (('BC060_PATH', '/mnt/bc/'), ('ZE060_PATH', '/mnt/ze/'),
                       ('SPARC4_PATH', '/s4')):
        monkeypatch.setenv(var, value)
    sources = resolve_sources(config)
    assert {k: (v['directory'], v['instruments'])
            for k, v in sources.items()} == {
        'bc060': ('/mnt/bc', CAMERAS), 'ze060': ('/mnt/ze', CAMERAS)}
    for camera in CAMERAS:
        assert 'raw_data_directory' not in config['instruments'][camera]
        assert instrument_raw_directories(config, camera) == [
            '/mnt/bc', '/mnt/ze']
    assert instrument_raw_directories(config, 'sparc4') == ['/s4']
    # a source name must not shadow an instrument (failed-directory lookup)
    assert not set(sources) & {k.lower() for k in config['instruments']}
    # config/ is git-tracked: variables only, no literal path
    entries = (list(config['sources'].values())
               + list(config['instruments'].values()))
    for entry in entries:
        for key in ('raw_data_directory', 'failed_directory'):
            assert entry.get(key, '$').startswith('$'), (key, entry)
    for camera in CAMERAS:
        assert '(ZE060)' not in config['instruments'][camera]['description']


# ---- sparc4 (an instrument without sources) is unaffected -------------------

def test_instrument_without_sources_resolves_as_before(tmp_path):
    own = tmp_path / 's4'
    own.mkdir()
    config = _source_config('/mnt/bc060', '/mnt/ze060', sparc4=str(own) + '/')
    assert instrument_raw_directories(config, 'sparc4') == [str(own)]
    assert [(n, p, e) for n, p, e in resolve_instrument_directories(config)
            if n == 'sparc4'] == [('sparc4', own, True)]
    assert 'sparc4' not in resolve_shared_directory_siblings(config)
    assert resolve_night_folder_roots(config) == {'sparc4': str(own)}


def test_night_folder_roots_of_an_instrument_with_several_roots(tmp_path):
    config = _source_config('/mnt/bc060', '/mnt/ze060')
    config['instruments']['cam1']['enforce_night_folder'] = True
    roots = resolve_night_folder_roots(config)
    assert roots['cam1'] == ['/mnt/bc060', '/mnt/ze060']
    assert roots['sparc4'] == '/sparc4/raw'


def test_night_folder_rule_is_applied_with_a_list_of_roots(tmp_path):
    bc, ze = tmp_path / 'bc', tmp_path / 'ze'
    (ze / 'notanight').mkdir(parents=True)
    bad = _write_fits(ze / 'notanight' / 'a.fits', 'Cam1')
    result = DataCollector.process_file(
        bad, instrument_models_cache={'cam1': {}},
        night_folder_roots={'cam1': [str(bc), str(ze)]},
        source_instruments={'cam1'}, source='ze060')
    assert result['error'] is True
    assert result['instrument_name'] == 'cam1'
    assert [i['level'] for i in result['issues']] == ['CRITICAL']


# ---- FileWatcher ------------------------------------------------------------

def _roots(tmp_path):
    bc, ze = tmp_path / 'bc', tmp_path / 'ze'
    bc.mkdir()
    ze.mkdir()
    return bc, ze, _source_config(str(bc), str(ze))


def test_watcher_of_an_instrument_watches_all_its_roots(tmp_path):
    bc, ze, config = _roots(tmp_path)
    assert FileWatcher(config=config, instrument='cam1').directories == [bc, ze]


def test_watcher_of_a_source_watches_its_root_only(tmp_path):
    bc, ze, config = _roots(tmp_path)
    assert FileWatcher(config=config, source='ze060').directories == [ze]
    assert FileWatcher(config=config, source='BC060').directories == [bc]
    assert FileWatcher(config=config, source='nope').directories == []


def test_watcher_without_a_target_lists_each_root_once(tmp_path):
    bc, ze, config = _roots(tmp_path)
    own = tmp_path / 's4'
    own.mkdir()
    config['instruments']['sparc4']['raw_data_directory'] = str(own)
    assert FileWatcher(config=config).directories == [own, bc, ze]


def test_watcher_instrument_and_source_are_exclusive(tmp_path):
    _, _, config = _roots(tmp_path)
    with pytest.raises(ValueError):
        FileWatcher(config=config, instrument='cam1', source='bc060')


def test_watcher_of_sparc4_watches_its_own_root_only(tmp_path):
    _, _, config = _roots(tmp_path)
    own = tmp_path / 's4'
    own.mkdir()
    config['instruments']['sparc4']['raw_data_directory'] = str(own)
    assert FileWatcher(config=config, instrument='sparc4').directories == [own]


# ---- --source argument handling ---------------------------------------------

def _parse(monkeypatch, *argv):
    monkeypatch.setattr(sys, 'argv', ['observation_manager', *argv])
    return observation_manager.parse_arguments()


def test_source_argument_is_normalised_and_instrument_stays_unset(monkeypatch):
    args = _parse(monkeypatch, '--source', ' BC060 ')
    assert (args.source, args.instrument) == ('bc060', None)


def test_instrument_argument_still_works(monkeypatch):
    args = _parse(monkeypatch, '--instrument', 'CAM1')
    assert (args.instrument, args.source) == ('cam1', None)


def test_source_and_instrument_are_mutually_exclusive(monkeypatch):
    with pytest.raises(SystemExit) as excinfo:
        _parse(monkeypatch, '--source', 'bc060', '--instrument', 'cam1')
    assert excinfo.value.code == 2


def test_one_of_source_and_instrument_is_required(monkeypatch):
    with pytest.raises(SystemExit) as excinfo:
        _parse(monkeypatch)
    assert excinfo.value.code == 2


@pytest.mark.parametrize('target', ['--source', '--instrument'])
def test_unknown_source_or_instrument_exits_with_2(monkeypatch, tmp_path,
                                                   target):
    monkeypatch.setattr(sys, 'argv', [
        'observation_manager', target, 'nope', '--log-file',
        str(tmp_path / 'om.log'), '--failed-files-log',
        str(tmp_path / 'failed.log')])
    with pytest.raises(SystemExit) as excinfo:
        observation_manager.main()
    assert excinfo.value.code == 2


@pytest.mark.parametrize('target, expected', [
    (['--source', 'ze060'], {'source': 'ze060', 'instrument': None}),
    (['--instrument', 'cam1'], {'source': None, 'instrument': 'cam1'})])
def test_main_builds_the_watcher_of_the_chosen_target(
        monkeypatch, tmp_path, target, expected):
    """main() hands the source (or the instrument) to the FileWatcher."""
    built = {}

    class StubWatcher:
        directories = ['/stub']
        initialized = False

        def __init__(self, **kwargs):
            built.update(kwargs)

        def watch(self):
            return iter([])

        def save_state(self):
            pass

    monkeypatch.setattr(observation_manager, 'FileWatcher', StubWatcher)
    monkeypatch.setattr(observation_manager.os, 'isatty', lambda fd: False)
    monkeypatch.setattr(sys, 'argv', [
        'observation_manager', *target, '--scan-window', '00:00-00:01',
        '--exit-after-window', '--log-file', str(tmp_path / 'om.log'),
        '--failed-files-log', str(tmp_path / 'failed.log')])
    observation_manager.main()
    assert {k: built[k] for k in expected} == expected


# ---- process_file in source mode --------------------------------------------

@pytest.fixture
def validation_spy(monkeypatch):
    """validate_data replaced by a recorder: what each camera is validated with."""
    calls = []

    def fake(header, primary_model, instrument_model, logger=None,
             track_unknown_keys=True, ignored_keys=()):
        calls.append({'instrume': header.get('INSTRUME'),
                      'model': instrument_model,
                      'track_unknown_keys': track_unknown_keys,
                      'ignored_keys': set(ignored_keys)})
        return True, {'INSTRUME': header.get('INSTRUME')}, {}
    monkeypatch.setattr(DataCollector, 'validate_data', staticmethod(fake))
    return calls


def _source_mode(path, **kwargs):
    kwargs.setdefault('instrument_models_cache', {})
    kwargs.setdefault('primary_model', {'INSTRUME': {}})
    kwargs.setdefault('source_instruments', set(CAMERAS))
    kwargs.setdefault('source', 'ze060')
    return DataCollector.process_file(path, **kwargs)


@pytest.mark.parametrize('instrume', ['Cam1', 'Cam2', 'CAM4'])
def test_source_mode_accepts_every_camera_of_the_source(
        tmp_path, validation_spy, instrume):
    path = _write_fits(tmp_path / 'a.fits', instrume)
    result = _source_mode(path)
    assert result['instrument_name'] == instrume.lower()
    assert result['primary']['INSTRUME'] == instrume
    assert 'error' not in result and 'foreign' not in result


def test_source_mode_accepts_a_cam1_frame_in_the_ze060_root(
        tmp_path, validation_spy):
    ze = tmp_path / 'ze060' / '20261128'
    ze.mkdir(parents=True)
    path = _write_fits(ze / '20261128_CAM1_000001.fits', 'Cam1')
    result = _source_mode(path, source='ze060')
    assert result['instrument_name'] == 'cam1'
    assert result['primary']['raw_path'] == path


def test_source_mode_validates_with_the_model_and_settings_of_the_camera(
        tmp_path, validation_spy):
    config = _source_config('/mnt/bc060', '/mnt/ze060')
    config['instruments']['cam1']['legacy'] = True
    config['instruments']['cam2']['legacy'] = False
    config['instruments']['cam2']['ignored_keywords'] = ['foo']
    models = {'cam1': {'k': 'model-1'}, 'cam2': {'k': 'model-2'}}
    settings = dict(legacy_instruments=resolve_legacy_instruments(config),
                    ignored_keywords=resolve_ignored_keywords(config),
                    instrument_models_cache=models)
    _source_mode(_write_fits(tmp_path / 'a.fits', 'Cam1'), **settings)
    _source_mode(_write_fits(tmp_path / 'b.fits', 'Cam2'), **settings)
    cam1, cam2 = validation_spy
    assert (cam1['model'], cam1['track_unknown_keys'],
            cam1['ignored_keys']) == (models['cam1'], False, set())
    assert (cam2['model'], cam2['track_unknown_keys'],
            cam2['ignored_keys']) == (models['cam2'], True, {'FOO'})


def test_source_mode_applies_the_exclusion_rules_of_the_camera(
        tmp_path, validation_spy):
    rules = resolve_exclusion_rules({'instruments': {
        'cam2': {'exclude': {'obstype': ['TEST'], 'label': 'test frame'}}}})
    kept = _source_mode(_write_fits(tmp_path / 'a.fits', 'Cam1',
                                    OBSTYPE='TEST'), exclusion_rules=rules)
    dropped = _source_mode(_write_fits(tmp_path / 'b.fits', 'Cam2',
                                       OBSTYPE='TEST'), exclusion_rules=rules)
    assert 'primary' in kept
    assert dropped['excluded'] is True
    assert dropped['instrument_name'] == 'cam2'
    assert 'error' not in dropped


def test_source_mode_rejects_an_unknown_instrume(tmp_path, validation_spy):
    result = _source_mode(_write_fits(tmp_path / 'a.fits', 'Cam3'))
    assert result['error'] is True
    assert result['instrument_name'] is None
    assert result['source'] == 'ze060'
    assert [i['level'] for i in result['issues']] == ['ERROR']
    assert not validation_spy


def test_source_mode_rejects_a_sibling_of_another_source(tmp_path,
                                                          validation_spy):
    """A camera not listed by this source is not a sibling: it is an error."""
    result = _source_mode(_write_fits(tmp_path / 'a.fits', 'Cam4'),
                          source_instruments={'cam1', 'cam2'})
    assert result['error'] is True
    assert not result.get('foreign')


def test_source_mode_rejects_a_missing_instrume_as_critical(tmp_path,
                                                            validation_spy):
    result = _source_mode(_write_fits(tmp_path / 'a.fits'))
    assert result['error'] is True
    assert result['instrument_name'] is None
    assert result['source'] == 'ze060'
    assert [i['level'] for i in result['issues']] == ['CRITICAL']


def test_source_mode_rejects_an_unreadable_file_for_its_source(tmp_path):
    path = tmp_path / 'a.fits'
    path.write_text('not a fits file')
    result = _source_mode(str(path))
    assert result['error'] is True
    assert (result['instrument_name'], result['source']) == (None, 'ze060')


def test_instrument_mode_results_carry_no_source_key(tmp_path):
    result = DataCollector.process_file(
        _write_fits(tmp_path / 'a.fits'), instrument_models_cache={},
        expected_instrument='cam1')
    assert result['error'] is True
    assert 'source' not in result


def test_source_mode_and_expected_instrument_are_exclusive(tmp_path):
    path = _write_fits(tmp_path / 'a.fits', 'Cam1')
    with pytest.raises(ValueError):
        _source_mode(path, expected_instrument='cam1')


# ---- collect_data in source mode and failed routing -------------------------

def test_collect_data_source_mode_routes_failures_to_the_camera(
        tmp_path, test_logger, monkeypatch):
    failed = {name: tmp_path / 'failed' / name
              for name in ('bc060', 'ze060')}
    config = _source_config(str(tmp_path / 'bc'), str(tmp_path / 'ze'),
                            failed_bc=str(failed['bc060']),
                            failed_ze=str(failed['ze060']))
    ze = tmp_path / 'ze'
    ze.mkdir()

    def fake(header, primary_model, instrument_model, logger=None,
             track_unknown_keys=True, ignored_keys=()):
        # a Cam1 frame is the one that fails validation
        return (header.get('INSTRUME') != 'Cam1',
                {'INSTRUME': header.get('INSTRUME')}, {})
    monkeypatch.setattr(DataCollector, 'validate_data', staticmethod(fake))

    ok = _write_fits(ze / 'ok_CAM2.fits', 'Cam2')
    cam1 = _write_fits(ze / 'bad_CAM1.fits', 'Cam1')
    cam4_ok = _write_fits(ze / 'ok_CAM4.fits', 'Cam4')
    nobody = _write_fits(ze / 'nobody.fits', 'Cam3')
    noname = _write_fits(ze / 'noname.fits')
    collector = DataCollector(
        fits_files=[ok, cam1, cam4_ok, nobody, noname],
        primary_model={'INSTRUME': {}}, instrument_models_cache={},
        nprocs=1, config=config, logger=test_logger, source='ze060')
    p_df, _ = collector.collect_data()

    assert sorted(p_df['INSTRUME']) == ['Cam2', 'Cam4']
    # the failing Cam1 frame of the ZE060 root: failed dir of CAM1 (BC060's)
    assert cam1 in (failed['bc060'] / 'failed_fits.log').read_text()
    # frames of no camera: the failed dir of the source they were found in
    zlog = (failed['ze060'] / 'failed_fits.log').read_text()
    assert nobody in zlog and noname in zlog and cam1 not in zlog
    assert collector.outcome_counts() == {
        'valid': 2, 'excluded': 0, 'rejected': 3}
    # attributed per camera in the issue log; none to the source
    by_file = {r['file']: r['instrument'] for r in collector.last_results}
    assert by_file == {ok: 'cam2', cam1: 'cam1', cam4_ok: 'cam4',
                       nobody: None, noname: None}
    assert collector.foreign_files == []


def test_collect_data_source_failed_directory_never_shadows_an_instrument(
        tmp_path, test_logger):
    config = _source_config('/mnt/bc060', '/mnt/ze060',
                            failed_bc=str(tmp_path / 'f_bc'),
                            failed_ze=str(tmp_path / 'f_ze'))
    config['instruments']['bc060'] = {'failed_directory': str(tmp_path / 'own')}
    path = _write_fits(tmp_path / 'a.fits', 'Cam3')
    DataCollector(fits_files=[path], primary_model={'INSTRUME': {}},
                  instrument_models_cache={}, nprocs=1, config=config,
                  logger=test_logger, source='bc060').collect_data()
    assert path in (tmp_path / 'own' / 'failed_fits.log').read_text()
    assert not (tmp_path / 'f_bc').exists()


def test_collect_data_source_mode_has_no_siblings_to_skip(
        tmp_path, test_logger, validation_spy):
    config = _source_config(str(tmp_path / 'bc'), str(tmp_path / 'ze'))
    path = _write_fits(tmp_path / 'a_CAM2.fits', 'Cam2')
    collector = DataCollector(
        fits_files=[path], primary_model={'INSTRUME': {}},
        instrument_models_cache={}, nprocs=1, config=config,
        logger=test_logger, source='ze060')
    p_df, _ = collector.collect_data()
    assert len(p_df) == 1 and collector.foreign_files == []


def test_collect_data_instrument_and_source_are_exclusive(test_logger):
    with pytest.raises(ValueError):
        DataCollector(fits_files=[], config={}, logger=test_logger,
                      instrument='cam1', source='bc060')


def test_instrument_mode_skips_the_siblings_of_every_root(
        tmp_path, test_logger):
    """--instrument cam1 over both roots: a Cam2 frame is skipped silently."""
    config = _source_config(str(tmp_path / 'bc'), str(tmp_path / 'ze'))
    cam2 = _write_fits(tmp_path / 'a_CAM2.fits', 'Cam2')
    cam3 = _write_fits(tmp_path / 'a_CAM3.fits', 'Cam3')
    collector = DataCollector(
        fits_files=[cam2, cam3], instrument_models_cache={}, nprocs=1,
        config=config, logger=test_logger, instrument='cam1')
    collector.collect_data()
    assert collector.foreign_files == [cam2]
    assert collector.outcome_counts()['rejected'] == 1


# ---- report filtering across two roots --------------------------------------

def _two_root_config(tmp_path):
    night = '20261117'
    for root in ('bc', 'ze'):
        (tmp_path / root / night).mkdir(parents=True)
    _write_fits(tmp_path / 'bc' / night / 'b1_CAM1.fits', 'Cam1')
    _write_fits(tmp_path / 'bc' / night / 'b2_CAM1.fits', 'Cam1')
    _write_fits(tmp_path / 'bc' / night / 'b3_CAM2.fits', 'Cam2')
    _write_fits(tmp_path / 'ze' / night / 'z1_CAM2.fits', 'Cam2')
    _write_fits(tmp_path / 'ze' / night / 'z2_CAM4.fits', 'Cam4')
    _write_fits(tmp_path / 'ze' / night / 'z3_CAM1.fits', 'Cam1')
    return _source_config(str(tmp_path / 'bc'), str(tmp_path / 'ze'))


def test_report_of_a_camera_counts_its_files_in_both_roots(tmp_path,
                                                           monkeypatch):
    config = _two_root_config(tmp_path)
    counts = {}
    for camera in CAMERAS:
        report = _build(config, tmp_path, camera, monkeypatch)
        counts[camera] = report['summary']['n_disk']
    assert counts == {'cam1': 3, 'cam2': 2, 'cam4': 1}


def test_report_queries_the_database_under_every_root(tmp_path, monkeypatch):
    config = _two_root_config(tmp_path)
    seen = []
    _build(config, tmp_path, 'cam2', monkeypatch)
    monkeypatch.setattr(
        ingest_report, 'query_db_paths',
        lambda config, schema, instrument, roots, folders:
        seen.append(list(roots)) or [])
    ingest_report.build_report(config, tmp_path, '20261117', 'cam2', 'dev',
                               datetime(2026, 11, 18, 12, 0))
    assert seen == [[tmp_path / 'bc', tmp_path / 'ze']]


def test_report_keeps_the_files_nobody_owns_in_every_camera(tmp_path,
                                                            monkeypatch):
    config = _two_root_config(tmp_path)
    _write_fits(tmp_path / 'ze' / '20261117' / 'odd.fits', 'Cam3')
    _write_fits(tmp_path / 'ze' / '20261117' / 'none.fits')
    counts = {camera: _build(config, tmp_path, camera,
                             monkeypatch)['summary']['n_disk']
              for camera in CAMERAS}
    assert counts == {'cam1': 5, 'cam2': 4, 'cam4': 3}


def test_report_of_a_camera_reports_a_root_that_is_not_available(tmp_path,
                                                                 monkeypatch):
    config = _two_root_config(tmp_path)
    config['sources']['ze060']['raw_data_directory'] = str(tmp_path / 'gone')
    report = _build(config, tmp_path, 'cam1', monkeypatch)
    assert report['summary']['n_disk'] == 2
    problems = [line for s in report['sections'] if s['title'] == 'Problems'
                for line in s['lines']]
    assert any('not available' in p and 'gone' in p for p in problems)


def test_load_activity_takes_unknown_records_under_any_root(tmp_path,
                                                            monkeypatch):
    log_dir = tmp_path / 'ingest_issues'
    log_dir.mkdir()
    records = [{'type': 'rejected', 'file': '/ze/20261117/a.fits'},
               {'type': 'rejected', 'file': '/bc/20261117/b.fits'},
               {'type': 'rejected', 'file': '/other/20261117/c.fits'}]
    (log_dir / 'unknown_20261117.jsonl').write_text(
        ''.join(json.dumps(r) + '\n' for r in records))
    monkeypatch.setattr(ingest_report, 'get_log_dir', lambda: tmp_path)
    activity = ingest_report.load_activity(
        'cam1', ['20261117'], ['/bc', '/ze'])
    assert [r['file'] for r in activity['records']] == [
        '/ze/20261117/a.fits', '/bc/20261117/b.fits']
    assert activity['found'] is False


def test_report_of_sparc4_reads_no_header_and_uses_its_own_root(
        tmp_path, monkeypatch):
    own = tmp_path / 's4' / '20261117'
    own.mkdir(parents=True)
    _write_fits(own / 'a.fits', 'SPARC4')
    config = _two_root_config(tmp_path)
    config['instruments']['sparc4']['raw_data_directory'] = str(tmp_path / 's4')

    def refuse(*args, **kwargs):
        raise AssertionError('no header read expected')
    monkeypatch.setattr(ingest_report, 'drop_sibling_files', refuse)
    report = _build(config, tmp_path, 'sparc4', monkeypatch)
    assert report['summary']['n_disk'] == 1


# ---- database_checker -------------------------------------------------------

def test_database_checker_scans_each_root_once_with_sources(tmp_path):
    config = _two_root_config(tmp_path)
    config['instruments']['sparc4']['raw_data_directory'] = str(tmp_path / 's4')
    (tmp_path / 's4' / '20261117').mkdir(parents=True)
    _write_fits(tmp_path / 's4' / '20261117' / 'a.fits', 'SPARC4')
    checker = DatabaseChecker(config=config, date='20261117')
    assert checker.directories == [tmp_path / 's4', tmp_path / 'bc',
                                   tmp_path / 'ze']
    assert len(checker.scan_files()) == 7

"""
load-processed --sweep and the wrapper deploy/bin/load-processed, without a
database: synthetic output roots, stub loads, stub systemd-run and python.
"""

import os
import re
import sys
import json
import time
import shutil
import tempfile
import subprocess
from collections import namedtuple
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from lnapgdb import load_processed as lp
from test_load_processed import FakeDatabase, FakeEngine, new_uuid

REPO_ROOT = Path(__file__).resolve().parents[1]
WRAPPER = REPO_ROOT / 'deploy' / 'bin' / 'load-processed'
Usage = namedtuple('Usage', 'total used free')


@pytest.fixture(autouse=True)
def _no_database(monkeypatch):
    def refuse():
        raise AssertionError('tests must not connect to the database')
    monkeypatch.setattr(lp, 'make_engine', refuse)


@pytest.fixture
def spool(tmp_path, monkeypatch):
    """The temporary directory: never the shared one, which the sweep cleans."""
    path = tmp_path / 'spool'
    path.mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(path))
    monkeypatch.setattr(lp, 'spool_refusal', lambda path: None)
    return path


def manifest(night_dir, created='2025-11-08T10:00:00Z', archived=False, **top):
    """A manifest of the night of `night_dir` that names no file."""
    data = {
        'schema': 'robo43-manifest/1', 'manifest_uuid': new_uuid(),
        'created_utc': created, 'night': night_dir.name,
        'source_schema': 'dev', 'complete': True, 'frozen': True,
        'frames': [], **top}
    folder = night_dir / 'manifests' if archived else night_dir
    folder.mkdir(parents=True, exist_ok=True)
    name = f'{data["manifest_uuid"]}.json' if archived else 'manifest.json'
    (folder / name).write_text(json.dumps(data))
    return folder / name


class Sweep:
    """An output root, the database of the sweep and what it was asked."""

    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path / 'archive'
        self.root.mkdir()
        self.repo = tmp_path / 'repo'
        (self.repo / 'config').mkdir(parents=True)
        self.database = FakeDatabase()
        self.database.schema = 'dev'
        self.loaded, self.resolved, self.rejected = [], [], []
        self.checked = []
        self.fail = set()

        @contextmanager
        def read_only(engine, schema):
            yield self.database

        def load_manifest(engine, one, schema, *args):
            if one.night_dir.name in self.fail:
                raise RuntimeError('broken night')
            self.loaded.append((one.night_dir.name, one.path.name, schema))
            self.database.loads[one.uuid] = {
                'status': 'loaded', 'manifest_sha256': one.sha256}
            return one

        monkeypatch.setattr(lp, 'REPO_ROOT', self.repo)
        monkeypatch.setattr(lp, 'make_engine', FakeEngine)
        monkeypatch.setattr(lp, 'read_only', read_only)
        monkeypatch.setattr(lp, 'load_manifest', load_manifest)
        monkeypatch.setattr(lp, 'load_lines',
                            lambda one: [f'{one.path}: loaded'])
        monkeypatch.setattr(lp, 'record_rejected',
                            lambda engine, schema, path, *args:
                            self.rejected.append(path))
        monkeypatch.setattr(lp, 'resolve', self.resolved.append)
        monkeypatch.setattr(lp, 'check_raw', lambda schema, limit:
                            self.checked.append((schema, limit)))
        monkeypatch.setattr(lp, 'tablespace_path', lambda engine, name: None)
        self.configure()

    def configure(self, **top):
        config = {'processed': {'schemas': ['dev'],
                                'output_roots': [str(self.root)]}, **top}
        (self.repo / 'config' / 'config.json').write_text(json.dumps(config))

    def night(self, name, instrument='t80s'):
        path = self.root / instrument / name
        path.mkdir(parents=True)
        return path

    def run(self, capsys, *argv, expect=0):
        status = lp.main(['--sweep', *argv])
        captured = capsys.readouterr()
        out = captured.out + captured.err
        assert status == expect, out
        return out


@pytest.fixture
def sweep(tmp_path, monkeypatch, spool):
    return Sweep(tmp_path, monkeypatch)


# -- the sweep ----------------------------------------------------------------

def test_a_sweep_loads_what_is_not_loaded(sweep, capsys):
    done = sweep.night('20251101')
    path = manifest(done)
    sweep.database.loads[json.loads(path.read_text())['manifest_uuid']] = {
        'status': 'loaded',
        'manifest_sha256': lp.read_manifest(path).sha256}
    new = sweep.night('20251103')
    older = manifest(new, created='2025-11-04T10:00:00Z', archived=True)
    manifest(new, created='2025-11-05T10:00:00Z')
    manifest(sweep.night('20251102', 'robo43'))
    running = sweep.night('20251104')
    manifest(running, archived=True)
    # an --outroot layout: the night directly under the root
    flat = sweep.root / '20251105'
    manifest(flat)
    (sweep.root / 'configs').mkdir()
    (sweep.root / 't80s' / 'logs').mkdir()

    out = sweep.run(capsys)
    # by night, and in created_utc order within one
    assert sweep.loaded == [
        ('20251102', 'manifest.json', 'dev'), ('20251103', older.name, 'dev'),
        ('20251103', 'manifest.json', 'dev'),
        ('20251105', 'manifest.json', 'dev')]
    assert f'{running}: no manifest.json (a run is in progress)' in out
    assert 'already loaded: nothing to do' not in out
    assert ('Sweep: 5 night directories, 1 in progress; manifests: 4 loaded, '
            '1 already loaded, 0 rejected; failures: 0; skipped paths: 0.'
            ) in out
    assert sweep.resolved == ['dev']

    out = sweep.run(capsys)
    assert len(sweep.loaded) == 4
    assert '0 loaded, 5 already loaded' in out


def test_a_sweep_checks_raw_frames_after_resolving(sweep, capsys,
                                                   monkeypatch):
    order = []
    monkeypatch.setattr(lp, 'resolve', lambda schema: order.append('resolve'))
    monkeypatch.setattr(lp, 'check_raw', lambda schema, limit:
                        order.append(('check', schema, limit)))
    sweep.run(capsys)
    sweep.run(capsys, '--limit', '3')
    assert order == ['resolve', ('check', 'dev', lp.SWEEP_RAW_LIMIT),
                     'resolve', ('check', 'dev', 3)]


def test_a_raw_check_that_fails_leaves_status_2(sweep, capsys, monkeypatch):
    def fail(schema, limit):
        raise OSError('boom')
    monkeypatch.setattr(lp, 'check_raw', fail)
    out = sweep.run(capsys, expect=2)
    assert 'Failed: --check-raw of dev' in out and 'Sweep:' in out


def test_a_failing_night_does_not_stop_the_sweep(sweep, capsys, monkeypatch):
    for name in ('20251101', '20251102', '20251103', '20251104'):
        manifest(sweep.night(name))
    (sweep.root / 't80s' / '20251102' / 'manifest.json').write_text('{')
    sweep.fail.add('20251101')
    plain = lp.night_manifests

    def night_manifests(night_dir):
        if night_dir.name == '20251103':
            raise PermissionError('no access')
        return plain(night_dir)
    monkeypatch.setattr(lp, 'night_manifests', night_manifests)

    out = sweep.run(capsys, expect=2)
    assert [night for night, _, _ in sweep.loaded] == ['20251104']
    assert 'RuntimeError: broken night' in out
    assert 'PermissionError: no access' in out
    assert '1 loaded, 0 already loaded, 1 rejected; failures: 2' in out
    # the failed load is recorded; the unreadable file has no uuid to record
    assert [p.parent.name for p in sweep.rejected] == ['20251101']
    assert sweep.resolved == ['dev']


def test_a_rejected_night_gives_status_1(sweep, capsys):
    manifest(sweep.night('20251101'), frozen=False)
    out = sweep.run(capsys, expect=1)
    assert 'not a delivery of frozen code' in out
    assert '1 rejected' in out


def test_a_conflicting_schema_fails_the_night_only(sweep, capsys):
    sweep.configure(processed={'schemas': ['dev', 'cyc'],
                               'output_roots': [str(sweep.root)]})
    manifest(sweep.night('20251101'), source_schema='cyc')
    manifest(sweep.night('20251102'))
    out = sweep.run(capsys, '-s', 'dev', expect=2)
    assert 'conflicts with the source_schema' in out
    assert [night for night, _, _ in sweep.loaded] == ['20251102']
    assert sweep.resolved == ['dev']
    sweep.run(capsys)
    assert sweep.resolved == ['dev', 'dev', 'cyc']


def test_an_unreachable_root_is_skipped(sweep, capsys, monkeypatch, tmp_path):
    other = tmp_path / 'dead'
    sweep.configure(processed={
        'schemas': ['dev'], 'output_roots': [str(other), str(sweep.root)]})
    manifest(sweep.night('20251101'))
    plain = lp.reachable
    monkeypatch.setattr(lp, 'reachable', lambda folder, **options:
                        folder != str(other) and plain(folder, **options))
    out = sweep.run(capsys, expect=2)
    assert f'Skipped: {other}: not reachable' in out
    assert len(sweep.loaded) == 1 and 'skipped paths: 1' in out


def test_an_unreachable_instrument_directory_is_skipped(sweep, capsys,
                                                        monkeypatch):
    manifest(sweep.night('20251101', 'dead'))
    manifest(sweep.night('20251102'))
    plain = lp.reachable
    monkeypatch.setattr(lp, 'reachable', lambda folder, **options:
                        not folder.endswith('/dead')
                        and plain(folder, **options))
    out = sweep.run(capsys, expect=2)
    assert [night for night, _, _ in sweep.loaded] == ['20251102']
    assert f'Skipped: {sweep.root / "dead"}' in out


def test_the_probe(tmp_path, monkeypatch):
    assert lp.reachable(str(tmp_path), need_entries=False)
    assert not lp.reachable(str(tmp_path / 'none'), need_entries=False)
    # a mount that never answers
    monkeypatch.setattr('lnapgdb.stamps._PROBE', 'import time; time.sleep(9)')
    started = time.monotonic()
    assert not lp.reachable(str(tmp_path), need_entries=False, timeout=0.2)
    assert time.monotonic() - started < 5


@pytest.mark.parametrize('roots, message', [
    (None, 'names no root'), ([], 'names no root'),
    (['$LNAPGDB_TEST_UNSET'], 'not set (see credentials/env.sh)'),
    ([''], 'not set'), (['{raw}'], 'lies inside the raw root'),
    (['{raw}/processed'], 'lies inside the raw root')])
def test_output_roots_that_are_refused(sweep, capsys, tmp_path, monkeypatch,
                                       roots, message):
    monkeypatch.delenv('LNAPGDB_TEST_UNSET', raising=False)
    raw = str(tmp_path / 'raw')
    processed = {'schemas': ['dev']}
    if roots is not None:
        processed['output_roots'] = [r.format(raw=raw) for r in roots]
    sweep.configure(processed=processed,
                    instruments={'x': {'raw_data_directory': raw}})

    def refuse():
        raise AssertionError('a refused sweep connects to nothing')
    monkeypatch.setattr(lp, 'make_engine', refuse)
    assert message in sweep.run(capsys, expect=2)


def test_a_link_into_a_raw_root_is_refused(sweep, capsys, tmp_path):
    raw = tmp_path / 'raw'
    (raw / '20251101').mkdir(parents=True)
    link = tmp_path / 'link'
    link.symlink_to(raw)
    sweep.configure(processed={'schemas': ['dev'],
                               'output_roots': [str(link)]},
                    instruments={'x': {'raw_data_directory': str(raw)}})
    out = sweep.run(capsys, expect=2)
    assert 'lies inside the raw root' in out and not sweep.loaded


def test_an_output_root_from_the_environment(sweep, monkeypatch, tmp_path):
    monkeypatch.setenv('LNAPGDB_TEST_ROOT', str(tmp_path))
    config = {'data_root': '/', 'processed': {
        'output_roots': ['$LNAPGDB_TEST_ROOT', str(tmp_path)]}}
    assert lp.output_roots(config) == [str(tmp_path)]


def test_the_config_file_names_the_output_root(config):
    assert config['processed']['output_roots'] == ['$LNAPGDB_PROCESSED_ROOT']


def test_absent_tables_stop_the_sweep_before_any_load(sweep, capsys):
    manifest(sweep.night('20251101'))
    sweep.database.absent = {'processed_load'}
    out = sweep.run(capsys, expect=2)
    assert '--create-tables -s dev' in out and not sweep.loaded


@pytest.mark.parametrize('argv', [
    ['--sweep', 'night'], ['--sweep', '--status'], ['--sweep', '--dry-run'],
    ['--sweep', '--resolve', '-s', 'dev']])
def test_the_sweep_takes_no_other_mode(argv):
    with pytest.raises(SystemExit) as error:
        lp.main(argv)
    assert error.value.code == 2


def test_a_schema_not_allowed_is_not_swept(sweep, capsys):
    assert 'is not allowed' in sweep.run(capsys, '-s', 'prod', expect=2)


# -- stale spools and free space ----------------------------------------------

def dead_pid():
    process = subprocess.Popen([sys.executable, '-c', 'pass'])
    process.wait()
    return process.pid


def spool_dir(spool, name, age=2 * lp.STALE_SPOOL_AGE):
    path = spool / name
    path.mkdir()
    (path / '0.csv').write_text('x')
    then = time.time() - age
    os.utime(path, (then, then))
    return path


def test_only_stale_spools_of_dead_processes_are_removed(spool, tmp_path):
    gone = dead_pid()
    stale = spool_dir(spool, f'load_processed_{gone}_abc')
    kept = [
        spool_dir(spool, f'load_processed_{gone}_new', age=60),
        spool_dir(spool, f'load_processed_{os.getpid()}_abc'),
        spool_dir(spool, 'load_processed_1_abc'),  # init: always there
        spool_dir(spool, 'load_processed_x_abc'),
        spool_dir(spool, 'other')]
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    link = spool / f'load_processed_{gone}_link'
    link.symlink_to(elsewhere)
    old = time.time() - 2 * lp.STALE_SPOOL_AGE
    os.utime(elsewhere, (old, old))

    assert lp.remove_stale_spools() == [stale]
    assert sorted(spool.iterdir()) == sorted([*kept, link])
    assert elsewhere.is_dir()


def test_a_sweep_removes_stale_spools(sweep, spool, capsys):
    stale = spool_dir(spool, f'load_processed_{dead_pid()}_abc')
    out = sweep.run(capsys)
    assert f'Removed the stale spool directory {stale}' in out
    assert not list(spool.iterdir())


@pytest.mark.parametrize('free, warned', [(19, True), (20, False),
                                          (80, False)])
def test_the_free_space_warning(spool, monkeypatch, free, warned):
    seen = []

    def usage(path):
        seen.append(path)
        return Usage(100 * 10**9, (100 - free) * 10**9, free * 10**9)
    monkeypatch.setattr(lp.shutil, 'disk_usage', usage)
    monkeypatch.setattr(lp, 'tablespace_path',
                        lambda engine, name: f'/disk/{name}')
    config = {'processed': {'source_tablespace': 'fast'}}
    warning = lp.low_space_warning(None, config)
    assert seen == ['/disk/fast']
    if warned:
        assert warning.startswith('WARNING: 19% free (19 GB)')
        assert 'tablespace fast, /disk/fast' in warning
    else:
        assert warning is None


@pytest.mark.parametrize('location', [None, '/no/such/directory'])
def test_free_space_falls_back_to_the_spool(spool, monkeypatch, location):
    plain = shutil.disk_usage

    def usage(path):
        plain(path)  # as the real one, fails on an absent directory
        return Usage(100, 99, 1)
    monkeypatch.setattr(lp.shutil, 'disk_usage', usage)
    monkeypatch.setattr(lp, 'tablespace_path',
                        lambda engine, name: location)
    warning = lp.low_space_warning(None, {})
    assert f'spool directory, {spool}' in warning


def test_a_sweep_warns_of_a_full_disk(sweep, capsys, monkeypatch):
    monkeypatch.setattr(lp.shutil, 'disk_usage',
                        lambda path: Usage(100, 95, 5))
    assert 'WARNING: 5% free' in sweep.run(capsys)


# -- the wrapper --------------------------------------------------------------

STUBS = {
    'systemctl': 'exit "${STUB_MANAGER:-0}"\n',
    # records its arguments, then runs what follows "--", as the unit would
    'systemd-run': (
        'printf "%s\\n" "$@" > "$STUB_DIR/systemd-run.args"\n'
        'while [[ $1 != -- ]]; do shift; done\n'
        'shift\n'
        'exec "$@"\n'),
    'python': (
        'printf "%s\\n" "$@" > "$STUB_DIR/python.args"\n'
        '{ echo "$TMPDIR"; echo "$PYTHONPATH"; echo "$PYTHONSAFEPATH";'
        ' echo "$PWD"; } > "$STUB_DIR/python.env"\n'
        'exit "${STUB_EXIT:-0}"\n'),
}


class Wrapper:
    def __init__(self, root):
        self.repo, self.stubs = root / 'a repo', root / 'stubs'
        self.cwd = root / 'work'
        for folder in (self.repo / 'deploy' / 'bin',
                       self.repo / 'credentials', self.stubs, self.cwd):
            folder.mkdir(parents=True)
        self.script = self.repo / 'deploy' / 'bin' / 'load-processed'
        shutil.copy2(WRAPPER, self.script)
        for name, body in STUBS.items():
            path = self.stubs / name
            path.write_text(f'#!/usr/bin/env bash\n{body}')
            path.chmod(0o755)
        # env.sh is read from the repository, and sets a TMPDIR of its own
        self.env_sh(f'export LNAPGDB_PYTHON={self.stubs}/python\n'
                    'export TMPDIR=/nowhere\n'
                    'export SEEN=$UNSET_VARIABLE\n')

    def env_sh(self, text):
        (self.repo / 'credentials' / 'env.sh').write_text(text)

    def run(self, *argv, script=None, **env):
        return subprocess.run(
            [str(script or self.script), *argv], cwd=self.cwd,
            capture_output=True, text=True, timeout=60,
            env={'PATH': f'{self.stubs}:/usr/bin:/bin',
                 'STUB_DIR': str(self.stubs), **env})

    def recorded(self, name):
        return (self.stubs / name).read_text().splitlines()


@pytest.fixture
def wrapper(tmp_path):
    return Wrapper(tmp_path)


def test_the_wrapper_is_executable():
    assert os.access(WRAPPER, os.X_OK)


def test_the_wrapper_as_robo43_calls_it(wrapper):
    path = '/archive/t80s/20251107/manifest.json'
    done = wrapper.run(path)
    assert done.returncode == 0, done.stderr
    assert wrapper.recorded('python.args') == [
        '-m', 'lnapgdb.load_processed', path]
    assert wrapper.recorded('python.env') == [
        '/ssdsto1/data/tmp', str(wrapper.repo), '1', str(wrapper.cwd)]
    arguments = wrapper.recorded('systemd-run.args')
    options = arguments[:arguments.index('--')]
    for option in ('--user', '--wait', '--pipe', '--collect',
                   'MemoryMax=16G', 'MemorySwapMax=8G',
                   '--setenv=TMPDIR=/ssdsto1/data/tmp'):
        assert option in options
    (unit,) = [a for a in options if a.startswith('--unit=')]
    assert re.fullmatch(
        r'--unit=lnapgdb-load-processed-20251107-\d{8}T\d{6}-\d+', unit)
    # nothing of env.sh goes through systemd-run
    assert not any('LNAPGDB_PYTHON' in a for a in arguments)


@pytest.mark.parametrize('status', [0, 1, 2, 143])
def test_the_wrapper_passes_the_exit_status(wrapper, status):
    done = wrapper.run('--status', '-s', 'dev', STUB_EXIT=str(status))
    assert done.returncode == status, done.stderr


def test_the_wrapper_passes_the_arguments_as_they_are(wrapper):
    argv = ['a night/manifest.json', '-s', 'dev', '$HOME', '%h', '']
    assert wrapper.run(*argv).returncode == 0
    assert wrapper.recorded('python.args')[2:] == argv


def test_the_wrapper_through_a_link(wrapper, tmp_path):
    link = tmp_path / 'loader'
    link.symlink_to(wrapper.script)
    assert wrapper.run('--status', script=link).returncode == 0
    assert wrapper.recorded('python.env')[1] == str(wrapper.repo)


def test_the_inner_part_starts_no_unit(wrapper):
    assert wrapper.run('--in-unit', '--sweep').returncode == 0
    assert wrapper.recorded('python.args')[2:] == ['--sweep']
    assert not (wrapper.stubs / 'systemd-run.args').exists()


def test_the_wrapper_without_a_user_manager(wrapper):
    done = wrapper.run('/x/manifest.json', STUB_MANAGER='1')
    assert done.returncode == 2
    assert 'user systemd instance is not reachable' in done.stderr
    assert not (wrapper.stubs / 'systemd-run.args').exists()


@pytest.mark.parametrize('env_sh, message', [
    (None, 'cannot read'), ('false\n', 'env.sh failed'),
    ('unset LNAPGDB_PYTHON\n', 'LNAPGDB_PYTHON'),
    ('export LNAPGDB_PYTHON=/no/python\n', 'LNAPGDB_PYTHON')])
def test_the_wrapper_with_a_bad_env(wrapper, env_sh, message):
    if env_sh is None:
        (wrapper.repo / 'credentials' / 'env.sh').unlink()
    else:
        wrapper.env_sh(env_sh)
    done = wrapper.run('/x/manifest.json')
    assert done.returncode == 2 and message in done.stderr
    assert not (wrapper.stubs / 'python.args').exists()


def test_the_units_of_the_sweep():
    folder = REPO_ROOT / 'deploy' / 'systemd'
    service = (folder / 'lnapgdb-load-processed-sweep.service').read_text()
    timer = (folder / 'lnapgdb-load-processed-sweep.timer').read_text()
    for line in ('Type=oneshot', 'MemoryMax=',
                 'Environment=TMPDIR=/ssdsto1/data/tmp',
                 'deploy/bin/load-processed --in-unit --sweep'):
        assert line in service
    for line in ('OnCalendar=*-*-* ', 'RandomizedDelaySec=',
                 'Persistent=true', 'WantedBy=timers.target'):
        assert line in timer

"""
resources/ingest_steles_daily.py: file listing, selection and exit status (no
database, no subprocess).
"""

import importlib.util
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

MODULE_PATH = (Path(__file__).resolve().parents[1]
               / 'resources' / 'ingest_steles_daily.py')

spec = importlib.util.spec_from_file_location('ingest_steles_daily',
                                              MODULE_PATH)
daily = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = daily
spec.loader.exec_module(daily)

NOW = 1_800_000_000


def touch(path, age_minutes=60, now=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'')
    when = (time.time() if now is None else now) - age_minutes * 60
    os.utime(path, (when, when))
    return str(path)


def test_lists_settled_fits_of_night_folders(tmp_path):
    old = touch(tmp_path / '20261009' / 'a.fits', now=NOW)
    recent = touch(tmp_path / '20261009' / 'b.fits', age_minutes=5, now=NOW)
    for other in ('2026-10-09/c.fits', '202610091/c.fits', 'c.fits',
                  '20261009/c.fits.fz', '20261009/c.txt', '20261009/.c.fits',
                  '20261009/sub/c.fits', '20261010'):
        touch(tmp_path / other, now=NOW)

    assert daily.list_frames(tmp_path, 15, now=NOW) == ([old], [recent])
    assert daily.list_frames(tmp_path, 0, now=NOW) == ([old, recent], [])


def test_new_files_are_compared_on_real_paths(tmp_path):
    first = touch(tmp_path / 'raw' / '20261009' / 'a.fits')
    second = touch(tmp_path / 'raw' / '20261009' / 'b.fits')
    (tmp_path / 'link').symlink_to(tmp_path / 'raw')
    known = [str(tmp_path / 'link' / '20261009' / 'a.fits'),
             '/elsewhere/b.fits']
    assert daily.not_in_db([first, second], known) == [second]


def test_ingestible_outcomes():
    outcomes = {'a': 'CONVERTED', 'b': 'UPGRADED', 'c': 'ALREADY',
                'd': 'SKIP', 'e': 'FAIL'}
    assert daily.ingestible_files(outcomes) == ['a', 'b', 'c']


@pytest.mark.parametrize('failed, missing, codes, expected', [
    (0, [], [], 0),
    (0, [], [0, 0], 0),
    (1, [], [0], 1),
    (0, ['a'], [0], 1),
    (0, [], [0, 1], 1),
    (0, [], [-9], 1),
])
def test_exit_code(failed, missing, codes, expected):
    assert daily.exit_code(failed, missing, codes) == expected


@pytest.fixture
def job(tmp_path, monkeypatch):
    """main() with a fake database, converter and observation_manager."""
    root = tmp_path / 'raw'
    paths = {name: touch(root / '20261227' / f'{name}.fits')
             for name in ('done', 'good', 'more')}
    state = SimpleNamespace(
        paths=paths, rows=[paths['done']], converted=[], batches=[],
        outcomes={}, returncode=0, inserts=True,
        log=tmp_path / 'steles_daily_ingest.log')

    def process_file(path, apply=False):
        name = Path(path).stem
        state.converted.append((name, apply))
        outcome = state.outcomes.get(name, 'CONVERTED')
        return outcome, 'why' if outcome == 'FAIL' else '', [], []

    def run(command, **kwargs):
        files = command[command.index('--test_images') + 1:
                        command.index('--verbose')]
        state.batches.append(files)
        if state.inserts:
            state.rows += files
        return SimpleNamespace(returncode=state.returncode)

    monkeypatch.setenv('STELES_PATH', str(root))
    monkeypatch.setattr(daily, 'get_log_dir', lambda: tmp_path)
    monkeypatch.setattr(daily, 'config_schema', lambda: 'dev')
    monkeypatch.setattr(daily, 'query_raw_paths',
                        lambda schema: list(state.rows))
    monkeypatch.setattr(daily.converter, 'process_file', process_file)
    monkeypatch.setattr(daily.subprocess, 'run', run)
    # NOTE: libpq does not go through the socket guard of conftest.
    state.refused = []
    monkeypatch.setattr(
        daily.not_archived, 'update',
        lambda schema, rows, **kwargs: state.refused.extend(rows))
    return state


def test_converts_and_ingests_only_the_new_files(job):
    assert daily.main([]) == 0
    assert job.converted == [('good', True), ('more', True)]
    assert job.batches == [[job.paths['good'], job.paths['more']]]
    assert 'new=2 settling=0 converted=2' in job.log.read_text()
    assert 'ingested=2 missing=0' in job.log.read_text()

    assert daily.main([]) == 0
    assert len(job.batches) == 1
    assert 'nothing new' in job.log.read_text()


def test_dry_run_converts_and_ingests_nothing(job):
    assert daily.main(['--dry-run']) == 0
    assert job.converted == [('good', False), ('more', False)]
    assert not job.batches


def test_failed_conversion_is_not_ingested(job):
    job.outcomes['good'] = 'FAIL'
    assert daily.main([]) == 1
    assert job.batches == [[job.paths['more']]]
    [row] = job.refused
    assert (row['name'], row['year'], row['month'], row['day']) == (
        'good.fits', 2026, 12, 27)
    assert row['reason'].startswith('conversion FAIL:')


def test_file_missing_after_ingestion(job):
    job.inserts = False
    assert daily.main([]) == 1
    assert 'ingested=0 missing=2' in job.log.read_text()


def test_ingestion_in_batches_with_a_failed_run(job, monkeypatch):
    monkeypatch.setattr(daily, 'BATCH', 1)
    job.returncode = 1
    assert daily.main([]) == 1
    assert job.batches == [[job.paths['good']], [job.paths['more']]]


def test_unset_steles_path(job, monkeypatch):
    monkeypatch.delenv('STELES_PATH')
    assert daily.main([]) == 1
    assert 'STELES_PATH is not set' in job.log.read_text()
    assert not job.converted


def test_schema_the_ingestion_would_not_use(job):
    assert daily.main(['--db-schema', 'cyc']) == 1
    assert not job.converted and not job.batches
    assert daily.main(['--db-schema', 'cyc', '--dry-run']) == 0

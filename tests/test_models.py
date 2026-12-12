"""Model JSON files: parsing by get_allowed_values and regeneration from CSV."""

import argparse
import difflib
import importlib.util
import json
import logging

import pytest

from lnapgdb.data_collector import DataCollector
from conftest import MODELS_DIR, REPO_ROOT

MODEL_JSONS = sorted(MODELS_DIR.glob('*.json'))
MODEL_CSVS = sorted(MODELS_DIR.glob('*.csv'))
BUILD_SCRIPT = REPO_ROOT / 'resources' / 'build_json_tables.py'


def load_model(path):
    """{colname: column entry} as the collector indexes a raw model file."""
    with open(path) as f:
        return {entry['colname']: entry for entry in json.load(f)}


def load_build_script():
    """Import resources/build_json_tables.py, which is a script outside the package."""
    spec = importlib.util.spec_from_file_location(
        'build_json_tables', BUILD_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_models_directory_has_json_and_csv_files():
    """Guards the parametrized tests below against silently collecting nothing."""
    assert MODEL_JSONS and MODEL_CSVS


@pytest.mark.parametrize('path', MODEL_JSONS, ids=lambda p: p.stem)
def test_every_column_parses_through_get_allowed_values(path):
    """Every column of every model JSON resolves with no exception and a well-formed shape."""
    model = load_model(path)
    assert model
    logger = logging.getLogger('lnapgdb.tests')
    for key in model:
        allowed, datatype, minmax = DataCollector.get_allowed_values(
            model, key, logger)
        assert isinstance(datatype, type)
        if minmax:
            assert isinstance(allowed, tuple) and len(allowed) == 2
            assert allowed[0] <= allowed[1]
        else:
            assert allowed is None or isinstance(allowed, list)


@pytest.mark.parametrize('csv_path', MODEL_CSVS, ids=lambda p: p.stem)
def test_json_regenerates_identically_from_csv(csv_path, tmp_path):
    """build_json_tables.py rebuilds the tracked JSON byte for byte from its CSV."""
    script = load_build_script()
    script.main(argparse.Namespace(
        models=[csv_path.stem],
        models_path='models',
        output_path=str(tmp_path),
        no_backup=True))

    tracked = (MODELS_DIR / f'{csv_path.stem}.json').read_text()
    rebuilt = (tmp_path / f'{csv_path.stem}.json').read_text()
    diff = ''.join(difflib.unified_diff(
        tracked.splitlines(keepends=True), rebuilt.splitlines(keepends=True),
        'tracked', 'regenerated'))
    assert rebuilt == tracked, diff

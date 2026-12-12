"""End-to-end process_file on the tracked real SPARC4 file."""

import pytest

from lnapgdb.data_collector import DataCollector, resolve_exclusion_rules
from conftest import SPARC4_FILE

pytestmark = pytest.mark.filterwarnings(
    'ignore:Checksum verification failed:astropy.utils.exceptions.AstropyUserWarning')

EXPECTED_PRIMARY_COLUMNS = 41
EXPECTED_INSTRUMENT_COLUMNS = 67


@pytest.fixture(scope='module')
def result():
    """process_file with no exclusion rules, on the one real file in data/."""
    assert SPARC4_FILE.exists()
    return DataCollector.process_file(
        str(SPARC4_FILE), instrument_models_cache={})


def test_real_sparc4_file_is_valid(result):
    """The real SPARC4 file ingests: no 'error' key, attributed to sparc4."""
    assert not result.get('error')
    assert result['instrument_name'] == 'sparc4'
    assert 'primary' in result and 'instrument' in result


def test_real_sparc4_file_column_counts(result):
    """Primary columns include the derived raw_path, ra_deg and dec_deg."""
    assert len(result['primary']) == EXPECTED_PRIMARY_COLUMNS
    assert len(result['instrument']) == EXPECTED_INSTRUMENT_COLUMNS


def test_real_sparc4_file_derived_primary_fields(result):
    """raw_path is the absolute file path and the coordinates are decimal degrees."""
    primary = result['primary']
    assert primary['raw_path'] == str(SPARC4_FILE)
    assert isinstance(primary['ra_deg'], float)
    assert isinstance(primary['dec_deg'], float)


def test_real_sparc4_file_has_no_null_values(result):
    """Every stored column carries a value; UTDATE is a string date."""
    stored = {**result['primary'], **result['instrument']}
    assert [k for k, v in stored.items() if v is None] == []
    assert result['primary']['UTDATE'] == '2026-02-19'


def test_real_sparc4_file_is_excluded_by_the_test_frame_rule(config):
    """Its OBJECT is 'Test OBJECT', so with the configured rules it is excluded, not ingested."""
    outcome = DataCollector.process_file(
        str(SPARC4_FILE), instrument_models_cache={},
        exclusion_rules=resolve_exclusion_rules(config))
    assert outcome['excluded'] is True
    assert not outcome.get('error')
    assert 'primary' not in outcome
    assert outcome['reason'].startswith('test frame (')


def test_process_file_without_a_model_cache(result):
    """instrument_models_cache defaults to None and then behaves like an empty cache."""
    outcome = DataCollector.process_file(str(SPARC4_FILE))
    assert not outcome.get('error')
    assert outcome['primary'] == result['primary']
    assert outcome['instrument'] == result['instrument']

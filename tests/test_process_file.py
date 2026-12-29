"""End-to-end process_file on the tracked real SPARC4 file."""

import numpy as np
import pytest
from astropy.io import fits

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


def test_real_sparc4_file_is_ingested_with_the_configured_rules(config):
    """Its OBJECT is 'Test'; OBJECT no longer excludes a frame, so it is ingested."""
    outcome = DataCollector.process_file(
        str(SPARC4_FILE), instrument_models_cache={},
        exclusion_rules=resolve_exclusion_rules(config))
    assert not outcome.get('excluded')
    assert not outcome.get('error')
    assert outcome['primary']['OBJECT'] == 'Test'


def test_process_file_without_a_model_cache(result):
    """instrument_models_cache defaults to None and then behaves like an empty cache."""
    outcome = DataCollector.process_file(str(SPARC4_FILE))
    assert not outcome.get('error')
    assert outcome['primary'] == result['primary']
    assert outcome['instrument'] == result['instrument']



def test_truncated_file_is_rejected_before_the_instrument_check(tmp_path):
    """A truncated frame is refused as truncated, not as another instrument's frame."""
    path = tmp_path / 'truncated.fits'
    hdu = fits.PrimaryHDU(np.zeros((100, 100), dtype='int16'))
    hdu.header['INSTRUME'] = 'T80Cam'
    hdu.writeto(path)
    path.write_bytes(path.read_bytes()[:-1000])
    outcome = DataCollector.process_file(
        str(path), instrument_models_cache={},
        expected_instrument='splusinst')
    assert outcome['error'] is True
    assert outcome['instrument_name'] == 'splusinst'
    errors = [issue['message'] for issue in outcome['issues']
              if issue['level'] == 'ERROR']
    assert any('is truncated' in message for message in errors)
    assert not any('this run ingests only' in message
                   for message in errors)


def test_truncated_checksum_file_is_not_reported_as_unopenable(tmp_path):
    """A truncated file with CHECKSUM is refused as truncated, before fits.open fails on it."""
    path = tmp_path / 'checksum.fits'
    hdu = fits.PrimaryHDU(np.zeros((100, 100), dtype='int16'))
    hdu.header['INSTRUME'] = 'T80Cam'
    fits.HDUList([hdu]).writeto(path, checksum=True)
    path.write_bytes(path.read_bytes()[:-1000])
    outcome = DataCollector.process_file(
        str(path), instrument_models_cache={},
        expected_instrument='splusinst')
    assert outcome['error'] is True
    assert outcome['instrument_name'] == 'splusinst'
    messages = [issue['message'] for issue in outcome['issues']]
    assert any('is truncated' in m for m in messages)
    assert not any('Error opening file' in m for m in messages)

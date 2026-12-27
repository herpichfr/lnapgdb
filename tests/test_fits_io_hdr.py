"""
Header-only '.hdr' files (the adapted header of a legacy frame, no data unit):
read without the truncation warning and without checksum verification, and kept
out of the FITS discovery. Tiny synthetic files in tmp_path (no archive, no
database).
"""

import warnings
from pathlib import Path

import numpy as np
from astropy.io import fits

from lnapgdb.data_collector import DataCollector
from lnapgdb.fits_io import (has_fits_extension, is_header_only,
                             read_image_header)


def write_hdr(path):
    """A header block with a deliberately wrong CHECKSUM/DATASUM and no data."""
    header = fits.Header()
    header['SIMPLE'] = True
    header['BITPIX'] = 16
    header['NAXIS'] = 2
    header['NAXIS1'] = 100
    header['NAXIS2'] = 100
    header['INSTRUME'] = 'Cam1'
    header['CHECKSUM'] = 'AAAAAAAAAAAAAAAA'
    header['DATASUM'] = '123'
    path.write_bytes(header.tostring(sep='', endcard=True,
                                     padding=True).encode('ascii'))
    return path


def test_is_header_only():
    assert is_header_only('x.hdr')
    assert is_header_only('X.HDR')
    assert is_header_only(Path('a/b.hdr'))
    assert not is_header_only('x.fits')
    assert not is_header_only('x.fits.fz')
    assert not is_header_only('x.hdr.gz')


def test_read_image_header_of_hdr_is_silent(tmp_path):
    path = write_hdr(tmp_path / 'frame.hdr')
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        header = read_image_header(str(path))
    assert caught == []
    assert header['NAXIS1'] == 100
    assert header['INSTRUME'] == 'Cam1'


def test_process_file_on_hdr_gets_past_opening(tmp_path):
    path = write_hdr(tmp_path / 'frame.hdr')
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        result = DataCollector.process_file(str(path),
                                            instrument_models_cache={})
    assert caught == []
    assert not any('Error opening file' in str(issue)
                   for issue in result['issues'])
    assert result['instrument_name'] == 'cam1'


def test_hdr_is_not_a_fits_extension():
    assert not has_fits_extension('x.hdr')


def test_plain_fits_still_opens(tmp_path):
    path = tmp_path / 'plain.fits'
    hdu = fits.PrimaryHDU(data=np.zeros((4, 5), dtype='int16'))
    hdu.header['INSTRUME'] = 'Cam1'
    hdu.writeto(path, checksum=True)
    header = read_image_header(str(path))
    assert header['NAXIS1'] == 5
    assert header['INSTRUME'] == 'Cam1'

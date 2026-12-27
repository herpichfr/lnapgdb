"""
image_header() of multi-extension raw frames (SOAR/STELES): an empty primary
carrying the keywords, followed by one plain ImageHDU per amplifier. Tiny
synthetic files in tmp_path (no archive, no database, no pixel is read).
"""

import numpy as np
from astropy.io import fits

from lnapgdb.fits_io import image_header


def write_multiext(path, primary_cards=(), data_shape=(20, 10)):
    primary = fits.PrimaryHDU()
    primary.header['INSTRUME'] = 'STELES'
    primary.header['OBSTYPE'] = 'OBJECT'
    for key, value in primary_cards:
        primary.header[key] = value
    hdus = [primary]
    for _ in range(2):
        hdus.append(fits.ImageHDU(np.zeros(data_shape, dtype=np.int16)))
    fits.HDUList(hdus).writeto(path)
    return path


def test_multiext_header_takes_main_extension_axes(tmp_path):
    path = write_multiext(tmp_path / 'multi.fits')
    with fits.open(path) as hdul:
        header = image_header(hdul)
        assert header['NAXIS'] == 2
        assert header['NAXIS1'] == 10
        assert header['NAXIS2'] == 20
        assert header['INSTRUME'] == 'STELES'
        assert header['OBSTYPE'] == 'OBJECT'
        # HDU0 itself is not modified.
        assert hdul[0].header['NAXIS'] == 0
        assert 'NAXIS1' not in hdul[0].header


def test_multiext_header_places_axes_after_naxis(tmp_path):
    path = write_multiext(tmp_path / 'order.fits')
    with fits.open(path) as hdul:
        keys = list(image_header(hdul).keys())
    assert keys[keys.index('NAXIS') + 1:keys.index('NAXIS') + 3] == [
        'NAXIS1', 'NAXIS2']


def test_primary_with_image_returns_hdu0_unchanged(tmp_path):
    path = tmp_path / 'image.fits'
    primary = fits.PrimaryHDU(np.zeros((20, 10), dtype=np.int16))
    primary.header['INSTRUME'] = 'STELES'
    fits.HDUList([primary, fits.ImageHDU(np.zeros((5, 5), dtype=np.int16))]
                 ).writeto(path)
    with fits.open(path) as hdul:
        assert image_header(hdul) is hdul[0].header
        assert image_header(hdul)['NAXIS1'] == 10


def test_empty_primary_without_image_extension_returns_hdu0(tmp_path):
    path = tmp_path / 'noimage.fits'
    primary = fits.PrimaryHDU()
    primary.header['INSTRUME'] = 'STELES'
    fits.HDUList([primary, fits.ImageHDU()]).writeto(path)
    with fits.open(path) as hdul:
        header = image_header(hdul)
        assert header is hdul[0].header
        assert header['NAXIS'] == 0
        assert 'NAXIS1' not in header

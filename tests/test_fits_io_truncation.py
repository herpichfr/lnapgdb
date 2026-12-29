"""
fits_io.truncation(): a FITS file shorter than its headers require is reported
with its sizes; complete, unpadded, header-only, gzip and non-FITS files are
not. Tiny synthetic files in tmp_path (no archive, no database).
"""

import gzip

import numpy as np
from astropy.io import fits

from lnapgdb.fits_io import truncation


def write_plain(path):
    fits.PrimaryHDU(np.zeros((100, 100), dtype='int16')).writeto(path)
    return path


def test_complete_plain_file_is_not_truncated(tmp_path):
    path = write_plain(tmp_path / 'a.fits')
    assert truncation(path) is None


def test_truncated_plain_file_is_reported(tmp_path):
    path = write_plain(tmp_path / 'a.fits')
    size = path.stat().st_size
    path.write_bytes(path.read_bytes()[:-1000])
    actual, required = truncation(path)
    assert actual == size - 1000 == path.stat().st_size
    assert required > actual


def test_complete_compressed_file_is_not_truncated(tmp_path):
    path = tmp_path / 'x.fits.fz'
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(
        np.arange(10000, dtype='int32').reshape(100, 100))]).writeto(path)
    assert truncation(path) is None


def test_truncated_compressed_file_is_reported(tmp_path):
    path = tmp_path / 'x.fits.fz'
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(
        np.arange(10000, dtype='int32').reshape(100, 100))]).writeto(path)
    data = path.read_bytes()
    keep = len(data) * 9 // 10
    path.write_bytes(data[:keep])
    actual, required = truncation(path)
    assert actual == keep
    assert required > actual


def test_file_without_its_final_padding_is_not_truncated(tmp_path):
    path = tmp_path / 'b.fits'
    fits.PrimaryHDU(np.zeros((100, 101), dtype='int16')).writeto(path)
    header_len = 2880
    data_len = 100 * 101 * 2
    assert data_len % 2880 != 0
    path.write_bytes(path.read_bytes()[:header_len + data_len])
    assert truncation(path) is None


def test_header_only_name_is_not_checked(tmp_path):
    path = write_plain(tmp_path / 'a.hdr')
    path.write_bytes(path.read_bytes()[:1000])
    assert truncation(path) is None


def test_gzip_file_is_not_checked(tmp_path):
    path = tmp_path / 'a.fits.gz'
    with gzip.open(path, 'wb') as f:
        f.write(write_plain(tmp_path / 'plain.fits').read_bytes())
    assert truncation(path) is None


def test_non_fits_text_is_not_checked(tmp_path):
    path = tmp_path / 'notes.fits'
    path.write_text('just some text, not a header\n' * 200)
    assert truncation(path) is None


def test_header_cut_mid_block_is_reported(tmp_path):
    path = write_plain(tmp_path / 'a.fits')
    path.write_bytes(path.read_bytes()[:1000])
    actual, required = truncation(path)
    assert actual == 1000
    assert required == 2880

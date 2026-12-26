"""
fpack tile-compressed frames (.fits.fz and bare .fz): discovery, header selection and
validation, on tiny synthetic files (no archive, no database). The plain .fits
behaviour must not change.
"""

import os
import warnings

import numpy as np
import pytest
from astropy.io import fits

from lnapgdb.data_collector import (DataCollector, find_excluded,
                                    resolve_exclusion_rules)
from lnapgdb.database_checker import DatabaseChecker
from lnapgdb.file_watcher import FileWatcher
from lnapgdb.fits_io import (has_fits_extension, image_header,
                             is_compressed_name, read_image_header)
from lnapgdb import ingest_report

NIGHT = '20250407'
SHAPE = (6, 8)

CARDS = {
    'INSTRUME': 'SPLUSINST',
    'TELESCOP': 'T80S',
    'OBSTYPE': 'OBJECT',
    'OBJECT': 'TIC745450031',
    'PROPID': 'S2025AB-10',
    'PI-COI': 'Fabio R Herpich',
    'INSTMODE': 'PHOTOMETRY',
    'FILTER': 'G',
    'DETECTOR': 'e2V CCD290-99',
    'PLATESCL': 0.55,
    'CCDTEMP': -117.5,
    'DATE-OBS': '2025-04-07T23:52:42.191000',
    'RA': '07:05:21.084',
    'DEC': '-20:46:43.006',
    'EXPTIME': 20.0,
}


def make_header(name, **overrides):
    cards = dict(CARDS, FILENAME=name, **overrides)
    return fits.Header([(k, v) for k, v in cards.items() if v is not None])


def pixels():
    return np.arange(SHAPE[0] * SHAPE[1], dtype=np.uint16).reshape(SHAPE)


def make_fz(folder, name='frame.fits.fz', **overrides):
    """Empty primary (NAXIS=1, NAXIS1=0, as in the T80S files) + RICE image."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    image = fits.CompImageHDU(data=pixels(),
                              header=make_header(name, **overrides),
                              compression_type='RICE_1')
    # NOTE: the checksums of the image (ZHECKSUM, ZDATASUM) as well as those
    # of the table that holds it.
    image.add_checksum()
    fits.HDUList([fits.PrimaryHDU(data=np.zeros((0,))), image]).writeto(
        path, checksum=True)
    return path


def make_plain(folder, name='frame.fits', **overrides):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    fits.PrimaryHDU(data=pixels(),
                    header=make_header(name, **overrides)).writeto(
        path, checksum=True)
    return path


@pytest.mark.parametrize('name, expected', [
    ('a.fits', True), ('a.FIT', True), ('a.fts', True),
    ('a.fits.fz', True), ('a.fit.fz', True), ('a.FITS.FZ', True),
    ('a.fz', True), ('a.FZ', True), ('a.001.fz', True), ('a_fits.fz', True),
    ('a.fits.gz', False), ('a.fits.fz.tmp', False),
    ('.a.fits.fz.x1.tmp', False), ('a.fz.tmp', False), ('.fz', False),
    ('a_fz', False),
])
def test_has_fits_extension(name, expected):
    assert has_fits_extension(name) is expected


@pytest.mark.parametrize('name, expected', [
    ('a.fz', True), ('a.FZ', True), ('a.fits.fz', True), ('a.fits', False),
])
def test_is_compressed_name(name, expected):
    assert is_compressed_name(name) is expected


def test_compressed_frame_header_is_the_image_header_of_hdu1(tmp_path):
    path = make_fz(tmp_path)
    with fits.open(path, disable_image_compression=True) as hdul:
        primary, table = hdul[0].header, hdul[1].header
        assert (primary['NAXIS'], primary['NAXIS1']) == (1, 0)
        zheck, zdata = table['ZHECKSUM'], table['ZDATASUM']
    with fits.open(path) as hdul:
        header = image_header(hdul)
        # no pixel was read nor decompressed
        assert 'data' not in hdul[1].__dict__
    assert header['INSTRUME'] == 'SPLUSINST'
    assert (header['NAXIS'], header['NAXIS1'], header['NAXIS2']) == (2, 8, 6)
    assert (header['CHECKSUM'], header['DATASUM']) == (zheck, zdata)
    assert read_image_header(path)['CHECKSUM'] == zheck


@pytest.mark.parametrize('primary_data, extension', [
    (pixels(), None),
    (pixels(), fits.CompImageHDU(data=pixels())),
    (None, None),
    (None, fits.ImageHDU(data=pixels())),
    (None, fits.BinTableHDU.from_columns(
        [fits.Column(name='a', format='J', array=[1])])),
])
def test_other_layouts_keep_the_primary_header(tmp_path, primary_data,
                                               extension):
    hdus = [fits.PrimaryHDU(data=primary_data,
                            header=fits.Header([('MARK', 'HDU0')]))]
    if extension is not None:
        hdus.append(extension)
    path = tmp_path / 'a.fits'
    fits.HDUList(hdus).writeto(path)
    assert read_image_header(path)['MARK'] == 'HDU0'


@pytest.fixture
def night_folder(tmp_path):
    """Two compressed frames and a plain one, and files that are not FITS."""
    folder = tmp_path / NIGHT
    make_fz(folder, 'b.fits.fz')
    make_fz(folder, 'c.fz')
    make_plain(folder, 'a.fits')
    for name in ('d.fits.gz', '.b.fits.fz.x1.tmp', 'e.log'):
        (folder / name).write_bytes(b'')
    return folder


def test_discovery_lists_compressed_frames_once(night_folder):
    root = night_folder.parent
    expected = sorted(str(night_folder / n)
                      for n in ('a.fits', 'b.fits.fz', 'c.fz'))

    watched = FileWatcher(directories=[root])._fast_scan_fits(root)
    assert sorted(str(path) for path, _ in watched) == expected

    checker = DatabaseChecker(directories=[root], date=NIGHT)
    assert sorted(checker.scan_files()) == expected

    assert ingest_report.list_fits(night_folder) == expected
    (night_folder / 'a.fits').unlink()
    assert ingest_report._first_fits(night_folder) == expected[1]


def test_report_helpers_read_the_compressed_header(tmp_path):
    path = str(make_fz(tmp_path, NOTAKEY=1))
    assert str(ingest_report._file_obs_date(path)) == '2025-04-07'
    assert ingest_report.drop_sibling_files([path], {'splusinst'}) == []
    assert ingest_report.drop_sibling_files([path], {'cam1'}) == [path]
    scanned = ingest_report.scan_headers([path])
    assert (scanned['read'], scanned['skipped']) == (1, 0)
    assert 'NOTAKEY' in scanned['keys']
    assert 'INSTRUME' not in scanned['keys']


def test_exclusion_rules_see_the_compressed_header(tmp_path):
    path = str(make_fz(tmp_path, OBSTYPE='FOCUS'))
    rules = resolve_exclusion_rules({'instruments': {'splusinst': {
        'exclude': {'obstype': ['FOCUS']}}}})
    assert list(find_excluded([path], rules)) == [path]


def test_compressed_frame_validates_against_the_model(tmp_path):
    path = make_fz(tmp_path / NIGHT)
    result = DataCollector.process_file(
        str(path), expected_instrument='splusinst',
        legacy_instruments={'splusinst'},
        night_folder_roots={'splusinst': str(tmp_path)})
    assert not result.get('error')
    assert result['instrument_name'] == 'splusinst'
    primary, instrument = result['primary'], result['instrument']
    header = read_image_header(path)
    assert (primary['NAXIS'], primary['NAXIS1'], primary['NAXIS2']) == (2, 8, 6)
    assert primary['CHECKSUM'] == header['CHECKSUM']
    assert primary['DATASUM'] == header['DATASUM']
    assert primary['FILENAME'] == 'frame.fits.fz'
    assert primary['raw_path'] == str(path)
    assert primary['PROPID'] == 'S2025AB-10'
    assert instrument['FILTER'] == 'G'
    assert instrument['DETECTOR'] == 'e2V CCD290-99'


def test_compressed_and_plain_frames_give_the_same_rows(tmp_path):
    compressed = DataCollector.process_file(str(make_fz(tmp_path, 'x.fits')),
                                            legacy_instruments={'splusinst'})
    plain = DataCollector.process_file(
        str(make_plain(tmp_path / 'p', 'x.fits')),
        legacy_instruments={'splusinst'})
    differ = ('raw_path', 'CHECKSUM', 'DATASUM', 'SIMPLE', 'EXTEND')
    assert ({k: v for k, v in compressed['primary'].items() if k not in differ}
            == {k: v for k, v in plain['primary'].items() if k not in differ})
    assert compressed['instrument'] == plain['instrument']


def test_compressed_frame_missing_a_mandatory_key_is_rejected(tmp_path):
    path = make_fz(tmp_path, PROPID=None, DETECTOR=None)
    result = DataCollector.process_file(str(path))
    assert result['error']
    assert result['instrument_name'] == 'splusinst'
    assert any("'DETECTOR'" in i['message'] for i in result['issues'])


@pytest.mark.parametrize('maker, name, verified', [
    (make_plain, 'a.fits', True), (make_fz, 'a.fits.fz', False)])
def test_checksum_verification_only_for_uncompressed_names(
        tmp_path, monkeypatch, maker, name, verified):
    path = maker(tmp_path, name)
    asked = []
    real_open = fits.open

    def recording_open(*args, **kwargs):
        asked.append(kwargs.get('checksum', False))
        return real_open(*args, **kwargs)

    monkeypatch.setattr(fits, 'open', recording_open)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        assert not DataCollector.process_file(str(path)).get('error')
    assert asked == [verified]


def test_bare_fz_frame_is_read_from_hdu1_and_validates(tmp_path):
    path = make_fz(tmp_path / NIGHT, 'frame.fz')
    header = read_image_header(path)
    assert header['INSTRUME'] == 'SPLUSINST'
    assert (header['NAXIS'], header['NAXIS1'], header['NAXIS2']) == (2, 8, 6)
    result = DataCollector.process_file(
        str(path), expected_instrument='splusinst',
        legacy_instruments={'splusinst'})
    assert not result.get('error')
    assert result['primary']['FILENAME'] == 'frame.fz'
    assert result['primary']['NAXIS1'] == 8


def extend_issues(issues):
    return [i for i in issues if "Key 'EXTEND'" in i['message']]


@pytest.mark.parametrize('name', ['frame.fits.fz', 'frame.fz'])
def test_compressed_frame_takes_extend_from_hdu0(tmp_path, name):
    path = make_fz(tmp_path, name)
    with fits.open(path) as hdul:
        assert 'EXTEND' not in hdul[1].header
        assert image_header(hdul)['EXTEND'] is True
        # the HDU itself is left alone, and no pixel was decompressed
        assert 'EXTEND' not in hdul[1].header
        assert 'data' not in hdul[1].__dict__
    result = DataCollector.process_file(str(path),
                                        legacy_instruments={'splusinst'})
    assert not result.get('error')
    assert result['primary']['EXTEND'] is True
    assert extend_issues(result['issues']) == []


def test_plain_frame_without_extend_still_warns(tmp_path):
    path = tmp_path / 'a.fits'
    hdu = fits.PrimaryHDU(data=pixels(), header=make_header('a.fits'))
    hdu.header.remove('EXTEND', ignore_missing=True)
    hdu.writeto(path, checksum=True)
    assert 'EXTEND' not in read_image_header(path)
    result = DataCollector.process_file(str(path),
                                        legacy_instruments={'splusinst'})
    assert not result.get('error')
    assert result['primary']['EXTEND'] is True
    assert len(extend_issues(result['issues'])) == 1


def test_compressed_frame_without_extend_in_hdu0_still_warns(tmp_path,
                                                             monkeypatch):
    path = make_fz(tmp_path)
    real_open = fits.open

    def open_without_extend(*args, **kwargs):
        hdul = real_open(*args, **kwargs)
        del hdul[0].header['EXTEND']
        return hdul

    monkeypatch.setattr(fits, 'open', open_without_extend)
    result = DataCollector.process_file(str(path),
                                        legacy_instruments={'splusinst'})
    assert not result.get('error')
    assert len(extend_issues(result['issues'])) == 1

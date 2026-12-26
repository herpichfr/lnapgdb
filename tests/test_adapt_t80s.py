"""
resources/adapt_data_t80s.py on small synthetic fpacked frames (no archive, no
database).
"""

import csv
import importlib.util
import json
import os
import sys
import warnings
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

import lnapgdb

MODULE_PATH = (Path(__file__).resolve().parents[1]
               / 'resources' / 'adapt_data_t80s.py')
MODELS_DIR = Path(lnapgdb.__file__).resolve().parents[1] / 'models'

spec = importlib.util.spec_from_file_location('adapt_data_t80s', MODULE_PATH)
t80s = importlib.util.module_from_spec(spec)
# NOTE: registered so that --jobs can pickle process_file.
sys.modules[spec.name] = t80s
spec.loader.exec_module(t80s)

REPLACED = ('TELESCOP=', 'INSTRUME=', 'SHUTTER =', 'CHECKSUM=', 'DATASUM =',
            'ZHECKSUM=', 'ZDATASUM=')


def source_cards(**overrides):
    cards = {
        'DATE-OBS': '2025-04-16T11:21:45.637000',
        'CCD-TEMP': -117.5,
        'EXPTIME': 0.0,
        'IMAGETYP': 'OBJECT',
        'SHUTTER': 'OPEN',
        'INSTRUME': 'T80Cam',
        'PROGRAM': 'MC0087',
        'PROG_PI': '',
        'ORIGIN': 'T80S',
        'FILTER': 'R',
        'FWHEEL': 'Solunia',
        'DOME_TRK': 'Track',
        'DOME_SLT': 'Open',
        'TELESCOP': 'T80',
        'RA': '20:19:56.047',
        'DEC': '-30:04:50.324',
        'RADESYS': 'ICRS',
        'EQUINOX': 2000.0,
        'FILENAME': 'frame.fits.fz',
        'PG0_0': 40992,
        'HIERARCH T80S TEL GEOELEV': '2187    ',
        'HIERARCH T80S TEL GEOLAT': '-30.1678638889',
        'HIERARCH T80S TEL GEOLON': '-70.8056888889',
        'HIERARCH T80S TEL FOCU VALUE': ' -0.288981 ',
        'HIERARCH T80S TEL OPER': 'CHIMERA ',
        'HIERARCH T80S TEL PARANG START': '-101.93 ',
        'HIERARCH T80S TEL MIRR S1 TEMP': 13.80000019073486,
        'HIERARCH T80S TEL MIRR S2 TEMP': 15.47000026702881,
        'HIERARCH T80S INS PIXSCALE': '0.500   ',
        'HIERARCH T80S INS TEMP': -122.0,
        'HIERARCH T80S DET NAME': 'e2V CCD290-99',
    }
    cards.update(overrides)
    return {key: value for key, value in cards.items() if value is not None}


def make_frame(root, night='20250415', name='frame.fits.fz', rescued=False,
               filler=0, **overrides):
    """
    A two-HDU RICE frame as in the archive; rescued: with CHECKSUM/DATASUM on
    the compressed HDU only, no ZHECKSUM/ZDATASUM.
    """
    folder = root / night
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    data = np.random.default_rng(1).integers(
        0, 60000, (40, 48)).astype(np.uint16)
    hdu = fits.CompImageHDU(data, compression_type='RICE_1')
    for key, value in source_cards(**overrides).items():
        hdu.header[key] = value
    for i in range(filler):
        hdu.header.add_comment(f'filler {i}')
    fits.HDUList([fits.PrimaryHDU(), hdu]).writeto(path)
    with fits.open(path, disable_image_compression=True) as hdul:
        if not rescued:
            raw = (data.astype(np.int32) - 32768).astype('>i2').tobytes()
            hdul[1].header['ZHECKSUM'] = '0' * 16
            hdul[1].header['ZDATASUM'] = str(t80s.checksum_of(raw))
        hdul.writeto(str(path) + '.tmp', checksum=True)
    os.replace(str(path) + '.tmp', path)
    assert ('ZDATASUM' in table_header(path)) != rescued
    return path


def table_header(path):
    with fits.open(path, disable_image_compression=True) as hdul:
        return hdul[1].header.copy()


def free_slots(path):
    cards, length = t80s.read_header(path.read_bytes(), 2880)
    return length // 80 - len(cards) - 1


def data_unit(path):
    buf = path.read_bytes()
    return buf[t80s.parse_layout(buf)['data_start']:]


def pixels(path):
    with fits.open(path) as hdul:
        return hdul[1].data.copy()


def image_header(path):
    """The image header, asserting astropy raises no checksum warning."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        with fits.open(path, checksum=True) as hdul:
            header = hdul[1].header.copy()
    assert not [w for w in caught if 'verification failed' in str(w.message)]
    return header


def assert_checksums(path):
    buf = path.read_bytes()
    layout = t80s.parse_layout(buf)
    head = buf[layout['start']:layout['data_start']]
    data = buf[layout['data_start']:]
    assert t80s.checksum_of(head, t80s.checksum_of(data)) == t80s.VALID_SUM
    assert int(layout['header']['DATASUM']) == t80s.checksum_of(data)
    view = image_header(path)
    assert int(view['DATASUM']) == t80s.pixel_datasum(buf)
    assert t80s.checksum_of(view.tostring().encode(),
                            int(view['DATASUM'])) == t80s.VALID_SUM


@pytest.mark.parametrize('night, propid', [
    ('20211006', 'S2021B-EXP'), ('20211031', 'S2021B-EXP'),
    ('20250415', 'S2025AB-10'), ('20261024', 'S2026AB-07'),
    ('20270101', 'S2027AB-01'), ('20210930', None), ('20211101', None),
    ('20241231', None), ('20280101', None), ('20251341', None),
    ('raw', None),
])
def test_propid_of_night(night, propid):
    assert t80s.propid_of_night(night) == propid


def test_converts_frame_keeping_data_and_cards(tmp_path):
    path = make_frame(tmp_path)
    before_data, before_pixels = data_unit(path), pixels(path)
    before_cards = t80s.read_header(path.read_bytes(), 2880)[0]

    assert t80s.process_file(str(path), apply=True)[1] == 'CONVERTED'

    assert data_unit(path) == before_data
    np.testing.assert_array_equal(pixels(path), before_pixels)
    after = t80s.read_header(path.read_bytes(), 2880)[0]
    for card in before_cards:
        if not card.startswith(REPLACED):
            assert card in after
    assert_checksums(path)
    assert (t80s.pixel_datasum(path.read_bytes())
            == int(image_header(path)['DATASUM']))

    header = image_header(path)
    expected = {
        'TELESCOP': 'T80S', 'TEL TELESCOP': 'T80',
        'INSTRUME': 'SPLUSINST', 'INS INSTRUME': 'T80Cam',
        'OBSTYPE': 'OBJECT', 'INSTMODE': 'PHOTOMETRY',
        'PROPID': 'S2025AB-10', 'PI-COI': 'Fabio R Herpich',
        'DETECTOR': 'e2V CCD290-99', 'CCDTEMP': -117.5, 'PLATESCL': 0.55,
        'T80S INS PIXSCALE': '0.500',
        'INSTEMP': -122.0, 'FOCUSOFF': -0.288981, 'PARANG': -101.93,
        'M1TEMP': 13.80000019073486, 'M2TEMP': 15.47000026702881,
        'DOMESLIT': 'Open', 'DOMETRK': 'Track', 'SHUTTER': 'Open',
        'OBSLAT': -30.1678638889, 'OBSLONG': -70.8056888889,
        'OBSALT': 2187.0, 'OBSERVER': 'CHIMERA', 'IMAGETYP': 'OBJECT',
        'PROGRAM': 'MC0087', 'NAXIS1': 48, 'NAXIS2': 40,
    }
    for key, value in expected.items():
        assert header[key] == value, key
    assert 'CCDSERN' not in header
    assert sum(str(h).startswith('adapt_data_t80s:')
               for h in header['HISTORY']) == 1


@pytest.mark.parametrize('imagetyp, shutter, obstype, state', [
    ('ZERO', 'CLOSE', 'ZERO', 'Closed'),
    ('sky-flat', 'OPEN', 'FLAT', 'Open'),
])
def test_obstype_and_shutter(tmp_path, imagetyp, shutter, obstype, state):
    path = make_frame(tmp_path, IMAGETYP=imagetyp, SHUTTER=shutter)
    assert t80s.process_file(str(path), apply=True)[1] == 'CONVERTED'
    header = image_header(path)
    assert (header['OBSTYPE'], header['SHUTTER']) == (obstype, state)


def test_dry_run_writes_nothing(tmp_path):
    path = make_frame(tmp_path)
    before = path.read_bytes()
    assert t80s.process_file(str(path))[1] == 'CONVERTED'
    assert path.read_bytes() == before
    assert os.listdir(path.parent) == [path.name]


def test_second_run_is_already_and_changes_nothing(tmp_path):
    path = make_frame(tmp_path)
    t80s.process_file(str(path), apply=True)
    before, mtime = path.read_bytes(), path.stat().st_mtime_ns
    assert t80s.process_file(str(path), apply=True)[1] == 'ALREADY'
    assert path.read_bytes() == before
    assert path.stat().st_mtime_ns == mtime


@pytest.mark.parametrize('mode', ['rewrite', 'in-place'])
def test_write_paths(tmp_path, mode):
    # Comment cards fill the last header block, or leave room in it.
    probe = make_frame(tmp_path, name='probe.fits.fz')
    wanted = 0 if mode == 'rewrite' else 30
    filler = (free_slots(probe) - wanted) % 36
    probe.unlink()
    path = make_frame(tmp_path, filler=filler)
    assert free_slots(path) == wanted
    os.chmod(path, 0o640)
    os.utime(path, ns=(10**18, 10**18))
    size, inode = path.stat().st_size, path.stat().st_ino
    before = data_unit(path)

    result = t80s.process_file(str(path), apply=True)

    assert result[1:3] == ('CONVERTED', mode)
    info = path.stat()
    assert info.st_mtime_ns == 10**18
    assert info.st_mode & 0o777 == 0o640
    assert (info.st_size == size) == (mode == 'in-place')
    assert (info.st_ino == inode) == (mode == 'in-place')
    assert os.listdir(path.parent) == [path.name]
    assert data_unit(path) == before
    assert_checksums(path)


def test_rescued_frame_gets_checksums(tmp_path):
    path = make_frame(tmp_path, night='20261024', rescued=True,
                      **{'HIERARCH T80S INS TEMP': None, 'DATE': '2026-10-25'})
    table = table_header(path)
    assert 'ZHECKSUM' not in table and 'ZDATASUM' not in table
    assert 'CHECKSUM' not in image_header(path)

    result = t80s.process_file(str(path), apply=True)

    assert result[1] == 'CONVERTED'
    assert 'INSTEMP omitted' in result[3]
    header = image_header(path)
    assert header['PROPID'] == 'S2026AB-07'
    assert 'CHECKSUM' in header and 'DATASUM' in header
    assert 'INSTEMP' not in header
    assert_checksums(path)


@pytest.mark.parametrize('pixscale', ['0.500   ', '0.700', None])
def test_platescl_does_not_come_from_the_header(tmp_path, pixscale):
    path = make_frame(tmp_path, **{'HIERARCH T80S INS PIXSCALE': pixscale})
    assert t80s.process_file(str(path), apply=True)[1] == 'CONVERTED'
    header = image_header(path)
    assert header['PLATESCL'] == 0.55
    assert header.get('T80S INS PIXSCALE') == (pixscale and pixscale.rstrip())


def test_wrong_table_datasum_is_repaired(tmp_path):
    # The T80S originals carry a wrong DATASUM on the compressed HDU.
    path = make_frame(tmp_path)
    good = str(table_header(path)['DATASUM'])
    buf = path.read_bytes()
    start = buf.index(b"DATASUM = '" + good.encode(), 2880)
    path.write_bytes(buf[:start + 11] + b'1' * len(good)
                     + buf[start + 11 + len(good):])
    assert t80s.process_file(str(path), apply=True)[1] == 'CONVERTED'
    assert_checksums(path)


@pytest.mark.parametrize('night, overrides, text', [
    ('20250415', {'IMAGETYP': 'FOCUS'}, 'IMAGETYP'),
    ('20210915', {}, 'PROPID'),
    ('20240415', {}, 'PROPID'),
    ('notanight', {}, 'PROPID'),
    ('20250415', {'INSTRUME': 'Other'}, 'INSTRUME'),
])
def test_skipped(tmp_path, night, overrides, text):
    path = make_frame(tmp_path, night=night, **overrides)
    before = path.read_bytes()
    result = t80s.process_file(str(path), apply=True)
    assert result[1] == 'SKIPPED' and text in result[3]
    assert path.read_bytes() == before


@pytest.mark.parametrize('overrides, text', [
    ({'HIERARCH T80S TEL MIRR S1 TEMP': 999.0}, 'M1TEMP'),
    ({'HIERARCH T80S TEL PARANG START': 'n/a'}, 'PARANG'),
    ({'HIERARCH T80S DET NAME': None}, 'DET NAME'),
    ({'SHUTTER': 'AJAR'}, 'SHUTTER'),
    ({'RA': None}, 'RA'),
])
def test_failed_check_leaves_file_untouched(tmp_path, overrides, text):
    path = make_frame(tmp_path, **overrides)
    before = path.read_bytes()
    result = t80s.process_file(str(path), apply=True)
    assert result[1] == 'FAILED' and text in result[3]
    assert path.read_bytes() == before
    assert os.listdir(path.parent) == [path.name]


@pytest.mark.parametrize('rescued', [False, True])
def test_corrupted_data_is_not_converted(tmp_path, rescued):
    path = make_frame(tmp_path, rescued=rescued)
    buf = bytearray(path.read_bytes())
    start = t80s.parse_layout(bytes(buf))['data_start']
    buf[start + 40 * 8 + 9] ^= 0x04     # inside the compressed heap
    path.write_bytes(bytes(buf))
    result = t80s.process_file(str(path), apply=True)
    assert result[1] == 'FAILED'
    assert path.read_bytes() == bytes(buf)


def test_truncated_file_fails(tmp_path):
    path = make_frame(tmp_path)
    path.write_bytes(path.read_bytes()[:-2880])
    assert t80s.process_file(str(path), apply=True)[1] == 'FAILED'


def test_failed_replace_keeps_original(tmp_path, monkeypatch):
    path = make_frame(tmp_path)
    cards, length = t80s.read_header(path.read_bytes(), 2880)
    before = path.read_bytes()

    def broken(*args):
        raise OSError('disk full')
    monkeypatch.setattr(t80s.os, 'replace', broken)
    monkeypatch.setattr(t80s, 'write_in_place', lambda *a: broken())
    assert t80s.process_file(str(path), apply=True)[1] == 'FAILED'
    assert path.read_bytes() == before
    assert os.listdir(path.parent) == [path.name]


def test_values_conform_to_the_csv_models(tmp_path):
    path = make_frame(tmp_path)
    t80s.process_file(str(path), apply=True)
    header = image_header(path)
    checked = 0
    for name in ('primary_table', 'splusinst'):
        with open(MODELS_DIR / f'{name}.csv', newline='') as f:
            rows = list(csv.reader(f))[1:]
        with open(MODELS_DIR / f'{name}.json') as f:
            columns = {col['colname'] for col in json.load(f)}
        for row in rows:
            key, mandatory, kind, allowed = row[0], row[1], row[5], row[7]
            assert key in columns, key
            if mandatory == 'y':
                assert key in header, key
            if key not in header or key == 'COMMENT':
                continue
            value = header[key]
            cast = {'float': float, 'integer': int}.get(kind.lower())
            if cast:
                value = cast(value)
            if allowed.startswith('range:'):
                low, high = (float(x) for x in allowed[6:].split(','))
                assert low <= value <= high, key
            elif allowed:
                assert value in allowed.split(','), key
            checked += 1
    assert checked > 30


def test_main_summary_and_log(tmp_path, capsys):
    make_frame(tmp_path, night='20250415')
    make_frame(tmp_path, night='20240101')
    log = tmp_path / 'run.log'
    assert t80s.main([str(tmp_path), '--log', str(log)]) == 0
    text = log.read_text()
    assert 'CONVERTED: 1' in text and 'SKIPPED: 1' in text
    assert 'DRY-RUN' in text
    assert t80s.main([str(tmp_path), '--apply', '--jobs', '2']) == 0
    assert 'CONVERTED: 1' in capsys.readouterr().out

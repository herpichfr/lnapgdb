"""
resources/adapt_data_steles.py on small synthetic multi-extension frames (no
archive, no database).
"""

import importlib.util
import os
import sys
import warnings
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from lnapgdb.data_collector import DataCollector

MODULE_PATH = (Path(__file__).resolve().parents[1]
               / 'resources' / 'adapt_data_steles.py')

spec = importlib.util.spec_from_file_location('adapt_data_steles', MODULE_PATH)
steles = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = steles
spec.loader.exec_module(steles)

WEIRD_COMMENT = "COMMENT = 'none    '           / timing board lod software"
OLD_TEMPLATE = {
    'PROPOSAL': '', 'OBSTYPE': 'FLAT', 'ST_CHNNL': 'red',
    'UTSHUT': '2026-09-11T16:15:40.012', 'DATE': '2026-09-11',
    'UT': '19:16:15.092', 'MJD': 'TCS_MJD', 'JD': 'TCS_JD',
    'DATEOBS': 'DATEOBS', 'SIDEREAL': 0.0, 'TELFOCUS': 0.0, 'AIRMASS': 0.0,
    'PARALL': 0.0, 'WDATE': 0.0, 'WINDSP': 0.0, 'WINDIR': 0.0,
    'HUMIDITY': 0.0, 'OUTTEMP': 0.0, 'INTTEMP': 0.0, 'ATPRESS': 0.0,
}
ZEROED = ('AIRMASS', 'HUMIDITY', 'OUTTEMP', 'INTTEMP', 'ATPRESS', 'TELFOCUS',
          'SIDEREAL', 'WDATE', 'WINDSP', 'WINDIR', 'PARALL')


def source_cards(**overrides):
    cards = {
        'OBJECT': 'HD216956', 'PROPOSAL': 'SO2026V-300',
        'OBSERVER': 'F Navarete', 'OBSTYPE': 'OBJECT',
        'UTSHUT': '2026-10-09T20:43:42.682', 'EXPTIME': 30.0,
        'CCDTEM': -109.71, 'ST_CHNNL': 'BLUE', 'INSTRUM': 'STELES',
        'TELESCOP': 'SOAR telescope', 'MJD': 61322.0, 'UT': '23:43:42.410',
        'DATE': '2026-10-09', 'RA': '22:57:42.338', 'DEC': '-29:37:35.772',
        'EPOCH': 2000.0, 'HA': '-02:42:30.361', 'SIDEREAL': '20:15:11.977',
        'TELFOCUS': -1279.47, 'AIRMASS': 1.23, 'PARALL': -101.418,
        'WDATE': '2026-10-09T23:43:33', 'WINDSP': 17.7, 'WINDIR': 354.5,
        'HUMIDITY': 71.85, 'OUTTEMP': 5.075, 'INTTEMP': 5.951,
        'ATPRESS': 737.0, 'DETECTOR': 'E2V CCDs',
    }
    cards.update(overrides)
    return {key: value for key, value in cards.items() if value is not None}


def make_frame(folder, name='frame.fits', **overrides):
    """An empty primary with the keywords and two int16 amplifiers."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    primary = fits.PrimaryHDU()
    for key, value in source_cards(**overrides).items():
        primary.header[key] = (value, f'comment of {key}')
    primary.header.append(fits.Card.fromstring(WEIRD_COMMENT))
    hdus = [primary]
    rng = np.random.default_rng(1)
    for _ in range(2):
        data = rng.integers(0, 60000, (40, 48)).astype(np.uint16)
        hdu = fits.ImageHDU(data)
        for key in ('OBSTYPE', 'TELESCOP', 'ST_CHNNL', 'MJD'):
            if key in primary.header:
                hdu.header[key] = primary.header[key]
        hdu.header.append(fits.Card.fromstring(WEIRD_COMMENT))
        hdus.append(hdu)
    fits.HDUList(hdus).writeto(path)
    return path


def hdus_of(path):
    return steles.split_hdus(path.read_bytes())


def header_of(path):
    """HDU0's header, asserting astropy raises no warning on any checksum."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        with fits.open(path, checksum=True) as hdul:
            assert len(hdul) == 3
            for hdu in hdul:
                assert 'CHECKSUM' in hdu.header and 'DATASUM' in hdu.header
            header = hdul[0].header.copy()
    assert not caught, [str(w.message) for w in caught]
    return header


def convert(path):
    return steles.process_file(str(path), apply=True)


def convert_as_before(path, monkeypatch):
    """Convert as done before the PROPOSAL and ORIGIN decisions."""
    with monkeypatch.context() as patch:
        patch.setattr(steles, 'owner_decisions', lambda cards, changes: [])
        assert convert(path)[0] == 'CONVERTED'


def assert_originals_kept(before, path):
    after = hdus_of(path)[0]
    header = after['header']
    for image in before:
        if image in after['cards']:
            continue
        card = fits.Card.fromstring(image)
        assert steles.same_value(header[f'ORIG {card.keyword}'],
                                 card.value), card.keyword
        assert header.comments[f'ORIG {card.keyword}'] == (
            f'Original {card.keyword}')
        keys = [c.keyword for c in header.cards]
        assert keys.index(f'ORIG {card.keyword}') == (
            keys.index(card.keyword) + 1)


def test_converts_a_new_template_frame(tmp_path):
    path = make_frame(tmp_path)
    before = hdus_of(path)[0]['cards']

    outcome, reason, changes, _ = convert(path)

    assert (outcome, reason) == ('CONVERTED', '')
    assert [key for key, _, _ in changes] == ['TELESCOP', 'MJD', 'PROPOSAL']
    assert_originals_kept(before, path)
    header = header_of(path)
    expected = {
        'TELESCOP': 'SOAR', 'ORIG TELESCOP': 'SOAR telescope',
        'MJD': 61322.988688, 'ORIG MJD': 61322.0,
        'INSTRUME': 'STELES', 'DATE-OBS': '2026-10-09T23:43:42.682',
        'MJD-OBS': 61322.988688, 'TIMESYS': 'UTC', 'PROPID': 'SO2026V-300',
        'PROPOSAL': 'SPV Engineering', 'ORIG PROPOSAL': 'SO2026V-300',
        'ORIGIN': 'LNA', 'PI-COI': 'Felipe Navarete',
        'OBSLAT': '-30:14:16.41', 'OBSLONG': '-70:44:01.11',
        'INSTMODE': 'SPECTROSCOPY', 'CCDTEMP': -109.71, 'EXTTEMP': 5.075,
        'PRESSURE': 737.0, 'EQUINOX': 2000.0, 'LST': '20:15:11.977',
        'TCSHA': '-02:42:30.361', 'RA': '22:57:42.338',
        'DEC': '-29:37:35.772', 'TELFOCUS': -1279.47,
        'FILENAME': 'frame.fits',
    }
    for key, value in expected.items():
        assert header[key] == value, key
    assert header.comments['MJD'] == 'MJD at exposure start, from DATE-OBS'
    assert header.comments['TELESCOP'] == 'comment of TELESCOP'
    assert header.comments['PROPOSAL'] == 'comment of PROPOSAL'
    assert header.comments['ORIGIN'] == 'Who delivers the data'
    assert 'NAXIS1' not in header and 'NAXIS2' not in header
    assert 'ORIG OBSTYPE' not in header
    assert header['DATASUM'] == '0'
    assert sum(str(line).startswith('adapt_data_steles:')
               for line in header['HISTORY']) == 1


def test_blanks_the_old_template(tmp_path):
    path = make_frame(tmp_path, **OLD_TEMPLATE)
    before = hdus_of(path)[0]['cards']

    assert convert(path)[0] == 'CONVERTED'

    assert_originals_kept(before, path)
    header = header_of(path)
    cards = hdus_of(path)[0]['cards']
    for key in ('JD', 'DATEOBS') + ZEROED:
        assert steles.is_blank(header[key]), key
        assert header.comments[key] == f'comment of {key}'
        assert any(c.startswith(f'{key:8}=  / ') for c in cards), key
    assert header['ORIG JD'] == 'TCS_JD'
    assert header['ORIG MJD'] == 'TCS_MJD'
    assert header['ORIG TELFOCUS'] == 0.0
    assert header['ST_CHNNL'] == 'RED' and header['ORIG ST_CHNNL'] == 'red'
    for key in ('PROPID', 'ORIG PROPOSAL', 'EXTTEMP', 'PRESSURE', 'LST'):
        assert steles.is_blank(header[key]), key
    assert header['PROPOSAL'] == 'SPV Engineering'
    assert header['ORIGIN'] == 'LNA'
    assert header['DATE-OBS'] == '2026-09-11T19:15:40.012'
    assert header['EQUINOX'] == 2000.0


def test_zeros_are_kept_outside_the_old_template(tmp_path):
    path = make_frame(tmp_path, AIRMASS=0.0, SIDEREAL=0.0)
    assert convert(path)[0] == 'CONVERTED'
    header = header_of(path)
    assert header['AIRMASS'] == 0.0 and header['LST'] == 0.0


@pytest.mark.parametrize('obstype, expected', [
    ('BIAS', 'ZERO'), ('object', 'OBJECT'), ('COMP', 'COMP'),
])
def test_obstype(tmp_path, obstype, expected):
    path = make_frame(tmp_path, OBSTYPE=obstype)
    assert convert(path)[0] == 'CONVERTED'
    header = header_of(path)
    assert header['OBSTYPE'] == expected
    assert header.get('ORIG OBSTYPE') == (
        None if obstype == expected else obstype)


@pytest.mark.parametrize('local, date, ut, expected', [
    # winter time (UTC-4), rolling over into the next UTC day
    ('2026-06-10T22:00:00.000', '2026-06-11', '02:00:05.000',
     '2026-06-11T02:00:00.000'),
    # the hour repeated when summer time ends: the TCS clock decides
    ('2026-04-04T23:30:00.500', '2026-04-05', '02:30:00.000',
     '2026-04-05T02:30:00.500'),
    ('2026-04-04T23:30:00.500', '2026-04-05', '03:30:00.000',
     '2026-04-05T03:30:00.500'),
])
def test_date_obs_is_utc(tmp_path, local, date, ut, expected):
    path = make_frame(tmp_path, UTSHUT=local, DATE=date, UT=ut)
    assert convert(path)[0] == 'CONVERTED'
    assert header_of(path)['DATE-OBS'] == expected


def test_extensions_and_data_are_untouched(tmp_path):
    path = make_frame(tmp_path)
    before = hdus_of(path)
    with fits.open(path) as hdul:
        pixels = [hdu.data.copy() for hdu in hdul[1:]]

    assert convert(path)[0] == 'CONVERTED'

    after = hdus_of(path)
    for old, new in zip(before, after):
        assert new['data'] == old['data']
        assert steles.checksums_verify(new)
    for old, new in zip(before[1:], after[1:]):
        added = [c for c in new['cards'] if c not in old['cards']]
        assert [c[:8] for c in added] == ['CHECKSUM', 'DATASUM ']
        assert [c for c in new['cards'] if c not in added] == old['cards']
    header_of(path)
    with fits.open(path) as hdul:
        for hdu, data in zip(hdul[1:], pixels):
            np.testing.assert_array_equal(hdu.data, data)


def test_second_run_is_already_and_changes_nothing(tmp_path):
    path = make_frame(tmp_path)
    convert(path)
    before, mtime = path.read_bytes(), path.stat().st_mtime_ns
    assert convert(path)[0] == 'ALREADY'
    assert path.read_bytes() == before
    assert path.stat().st_mtime_ns == mtime


@pytest.mark.parametrize('overrides, original', [
    ({}, 'SO2026V-300'), (OLD_TEMPLATE, ''),
], ids=['new', 'old'])
def test_upgrades_a_frame_converted_before(tmp_path, monkeypatch, overrides,
                                           original):
    path = make_frame(tmp_path, **overrides)
    convert_as_before(path, monkeypatch)
    header = header_of(path)
    assert 'ORIGIN' not in header and 'ORIG PROPOSAL' not in header
    assert steles.same_value(header['PROPOSAL'], original)
    before, mtime = hdus_of(path), path.stat().st_mtime_ns

    outcome, reason, changes, added = convert(path)

    assert (outcome, reason) == ('UPGRADED', '')
    assert [key for key, _, _ in changes] == ['PROPOSAL']
    assert [key for key, _ in added] == ['ORIGIN', 'HISTORY']
    header = header_of(path)
    assert header['PROPOSAL'] == 'SPV Engineering'
    assert header['ORIGIN'] == 'LNA'
    for key in ('ORIG PROPOSAL', 'PROPID'):
        assert steles.same_value(header[key], original), key
    history = [str(line) for line in header['HISTORY']
               if str(line).startswith('adapt_data_steles:')]
    assert len(history) == 2
    assert history[1].startswith('adapt_data_steles: PROPOSAL and ORIGIN, ')
    after = hdus_of(path)
    assert after[0]['data'] == before[0]['data']
    for old, new in zip(before[1:], after[1:]):
        assert (new['head'], new['data']) == (old['head'], old['data'])
    assert all(steles.checksums_verify(hdu) for hdu in after)
    assert_originals_kept([c for c in before[0]['cards']
                           if not c.startswith(steles.SUM_CARDS)], path)
    assert [c[:8] for c in after[0]['cards'][-2:]] == ['CHECKSUM', 'DATASUM ']
    assert path.stat().st_mtime_ns == mtime
    assert os.listdir(path.parent) == [path.name]

    content = path.read_bytes()
    assert convert(path)[0] == 'ALREADY'
    assert path.read_bytes() == content


def test_dry_run_of_an_upgrade(tmp_path, monkeypatch, capsys):
    path = make_frame(tmp_path)
    convert_as_before(path, monkeypatch)
    before = path.read_bytes()
    assert steles.main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "PROPOSAL: 'SO2026V-300' -> 'SPV Engineering'" in out
    assert "+ ORIGIN = 'LNA'" in out
    assert 'UPGRADED: 1' in out
    assert path.read_bytes() == before


@pytest.mark.parametrize('overrides, constant, text', [
    ({'ORIGIN': 'CTIO'}, None, 'ORIGIN'),
    # a PROPOSAL changed again would lose a value: ORIG is already taken
    ({}, 'Elsewhere', 'ORIG PROPOSAL'),
])
def test_refused_upgrade_leaves_file_untouched(tmp_path, monkeypatch,
                                               overrides, constant, text):
    path = make_frame(tmp_path, **overrides)
    if constant:
        assert convert(path)[0] == 'CONVERTED'
        monkeypatch.setattr(steles, 'PROPOSAL', constant)
    else:
        convert_as_before(path, monkeypatch)
    before = path.read_bytes()
    outcome, reason, _, _ = convert(path)
    assert outcome == 'FAIL' and text in reason
    assert path.read_bytes() == before
    assert os.listdir(path.parent) == [path.name]


def test_frame_without_proposal_gets_one(tmp_path):
    path = make_frame(tmp_path, PROPOSAL=None)
    assert convert(path)[0] == 'CONVERTED'
    header = header_of(path)
    assert header['PROPOSAL'] == 'SPV Engineering'
    assert steles.is_blank(header['PROPID'])
    assert 'ORIG PROPOSAL' not in header


def test_damaged_converted_frame_fails(tmp_path):
    path = make_frame(tmp_path)
    convert(path)
    buf = bytearray(path.read_bytes())
    buf[-2880] ^= 0x01
    path.write_bytes(bytes(buf))
    assert convert(path)[0] == 'FAIL'
    assert path.read_bytes() == bytes(buf)


def test_dry_run_leaves_the_file_identical(tmp_path, capsys):
    path = make_frame(tmp_path, OBSTYPE='BIAS')
    before = path.read_bytes()
    assert steles.main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "OBSTYPE: 'BIAS' -> 'ZERO'" in out
    assert "+ INSTRUME = 'STELES'" in out
    assert path.read_bytes() == before
    assert os.listdir(path.parent) == [path.name]


def test_keeps_mode_and_mtime(tmp_path):
    path = make_frame(tmp_path)
    os.chmod(path, 0o640)
    os.utime(path, ns=(10**18, 10**18))
    assert convert(path)[0] == 'CONVERTED'
    assert path.stat().st_mtime_ns == 10**18
    assert path.stat().st_mode & 0o777 == 0o640
    assert os.listdir(path.parent) == [path.name]


@pytest.mark.parametrize('overrides, text', [
    ({'OBSTYPE': 'SKY'}, 'OBSTYPE'),
    ({'OBSTYPE': None}, 'OBSTYPE'),
    ({'ST_CHNNL': 'green'}, 'ST_CHNNL'),
    ({'TELESCOP': 'Blanco'}, 'TELESCOP'),
    ({'UT': '22:00:00.000'}, 'differs'),
    ({'UTSHUT': None}, 'UTSHUT'),
    ({'LST': '01:00:00'}, 'LST'),
    ({'INSTRUME': 'STELES'}, 'INSTRUME'),
    ({'ORIGIN': 'CTIO'}, 'ORIGIN'),
])
def test_failed_check_leaves_file_untouched(tmp_path, overrides, text):
    path = make_frame(tmp_path, **overrides)
    before = path.read_bytes()
    outcome, reason, _, _ = convert(path)
    assert outcome == 'FAIL' and text in reason
    assert path.read_bytes() == before
    assert os.listdir(path.parent) == [path.name]


def test_other_instrument_is_skipped(tmp_path):
    path = make_frame(tmp_path, INSTRUM='Goodman')
    before = path.read_bytes()
    assert convert(path)[0] == 'SKIP'
    assert path.read_bytes() == before


def test_failed_replace_keeps_original(tmp_path, monkeypatch):
    path = make_frame(tmp_path)
    before = path.read_bytes()

    def broken(*args):
        raise OSError('disk full')
    monkeypatch.setattr(steles.os, 'replace', broken)
    assert convert(path)[0] == 'FAIL'
    assert path.read_bytes() == before
    assert os.listdir(path.parent) == [path.name]


def test_main_recurses_summarises_and_logs(tmp_path, capsys):
    make_frame(tmp_path / '2026-10-09')
    make_frame(tmp_path / '2026-10-10', OBSTYPE='SKY')
    log = tmp_path / 'run.log'
    assert steles.main([str(tmp_path), '--apply', '--log', str(log)]) == 1
    text = log.read_text()
    assert 'CONVERTED: 1' in text and 'FAIL: 1' in text
    assert steles.main([str(tmp_path / '2026-10-09'), '--apply']) == 0
    assert 'ALREADY: 1' in capsys.readouterr().out


@pytest.mark.parametrize('overrides', [{}, OLD_TEMPLATE],
                         ids=['new', 'old'])
def test_passes_lnapgdb_validation(tmp_path, overrides):
    if not DataCollector.get_instrument_model('steles'):
        pytest.skip('no steles data model')
    path = make_frame(tmp_path, **overrides)
    assert convert(path)[0] == 'CONVERTED'
    result = DataCollector.process_file(
        str(path), legacy_instruments={'steles'})
    bad = [issue for issue in result['issues']
           if issue['level'] in ('ERROR', 'CRITICAL')]
    assert not bad and not result.get('error'), bad
    assert result['primary']['NAXIS1'] == 48
    assert result['primary']['ra_deg'] is not None
    assert result['primary']['PROPOSAL'] == 'SPV Engineering'
    assert result['primary']['ORIGIN'] == 'LNA'

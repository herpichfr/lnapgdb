"""
lnapgdb.stamps on small synthetic FITS files: the shapes, the stretch, the
sizes, the names and the worker. No network and no database, except for the
opt-in PostgreSQL tests (LNAPGDB_PG_TESTS=1), which use a throwaway schema
`ptest_<hex>` with a stub primary_table, dropped afterwards.
"""

import os
import sys
import bz2
import gzip
import json
import hashlib
import secrets
import contextlib
import subprocess
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from PIL import Image
from sqlalchemy import select, text

from lnapgdb import stamps as st

NIGHT = 'bc060/20261207'
REPO = Path(__file__).resolve().parents[1]


def write_fits(path, data, header=None, **cards):
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu = fits.PrimaryHDU(data, header)
    for key, value in cards.items():
        hdu.header[key.replace('_', '-')] = value
    hdu.writeto(path)
    return str(path)


def ramp(height=40, width=60, dtype=np.uint16):
    return np.arange(height * width, dtype=dtype).reshape(height, width)


def pixels(path, instrume=None):
    return st.read_fits_pixels(path, instrume)[0]


def png(root, relative):
    with Image.open(os.path.join(root, relative)) as image:
        assert image.mode == 'L'
        return np.asarray(image)


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / 'stamps'
    folder.mkdir()
    return str(folder)


def job(raw_path, root, legacy=None, **kwargs):
    return {'raw_path': raw_path, 'instrume': 'CAM1', 'telescop': 'BC060',
            'date_obs': '2026-12-08T01:00:00', 'stamps_root': root,
            'legacy_root': legacy, 'recipe': st.RECIPE, 'previous': None,
            **kwargs}


# -------------------------------------------------------------------- pixels

def test_2d_and_uint16(tmp_path):
    data = np.array([[0, 1], [40000, 65535]], np.uint16)
    values = pixels(write_fits(tmp_path / 'a.fits', data))
    assert values.dtype == np.float32
    np.testing.assert_array_equal(values, data)


def test_int32_extremes_do_not_overflow(tmp_path):
    data = np.array([[-2 ** 31, 2 ** 31 - 1], [0, 1]], np.int32)
    values = pixels(write_fits(tmp_path / 'a.fits', data))
    assert values[0, 0] == -2 ** 31 and values[0, 1] == np.float32(2 ** 31)
    black, white = st.stretch_limits(values)
    assert white > black


def test_blank_nan_and_infinity(tmp_path):
    header = fits.Header([('BLANK', -5)])
    hdu = fits.PrimaryHDU(np.array([[-5, 1], [2, 3]], np.int16))
    hdu.header.update(header)
    hdu.writeto(tmp_path / 'b.fits')
    assert np.isnan(pixels(str(tmp_path / 'b.fits'))[0, 0])
    data = np.array([[np.nan, np.inf], [2, 3]], np.float32)
    values = pixels(write_fits(tmp_path / 'f.fits', data))
    assert np.isnan(values[0]).all() and values[1].tolist() == [2, 3]


def test_cards_without_a_value(tmp_path, root):
    data = ramp(dtype=np.int16)
    cards = {'BLANK': None}
    hdr, _, legacy = legacy_pair(tmp_path, data, **cards)
    header = st.read_hdr_header(hdr)
    header['BSCALE'] = None
    header['BZERO'] = None
    Path(hdr).write_bytes(header.tostring().encode('ascii'))
    st._entries.cache_clear()
    row = st.make_stamp(job(hdr, root, legacy))
    assert row['status'] == 'ok', row['error']


@pytest.mark.parametrize('planes, middle', [(1, 0), (5, 2), (4, 2)])
def test_cube_shows_the_middle_plane(tmp_path, planes, middle):
    cube = np.stack([np.full((4, 6), k, np.int16) for k in range(planes)])
    values = pixels(write_fits(tmp_path / 'c.fits', cube))
    assert values.shape == (4, 6) and (values == middle).all()


def test_four_axes_take_the_first_of_the_higher_axis(tmp_path):
    cube = np.arange(2 * 3 * 4 * 5, dtype=np.int16).reshape(2, 3, 4, 5)
    values = pixels(write_fits(tmp_path / 'd.fits', cube))
    np.testing.assert_array_equal(values, cube[0, 1])


@pytest.mark.parametrize('data', [
    ramp(32, 48),
    np.stack([ramp(32, 48) + k for k in range(3)]),
    np.where(ramp(32, 48, np.int32) == 5, np.nan, 1.0).astype(np.float32),
])
def test_tile_compressed(tmp_path, data):
    path = tmp_path / 'z.fits.fz'
    kwargs = {'compression_type': 'RICE_1'}
    if data.dtype.kind == 'f':
        kwargs = {'compression_type': 'GZIP_1', 'quantize_level': 0}
    fits.HDUList([fits.PrimaryHDU(),
                  fits.CompImageHDU(data, **kwargs)]).writeto(path)
    values = pixels(str(path))
    wanted = data if data.ndim == 2 else data[1]
    np.testing.assert_array_equal(values, wanted.astype(np.float32))


def amplifier(data, datasec, biassec, detsec):
    hdu = fits.ImageHDU(data)
    if datasec:
        hdu.header.update(DATASEC=datasec, BIASSEC=biassec, DETSEC=detsec)
    return hdu


def two_amplifiers(path, cards=True, order=(0, 1), binning=1):
    """Two 4x3 amplifiers with two overscan columns, biases 100 and 200."""
    left = np.full((3, 6), 100, np.uint16)
    left[:, 0:4] = 100 + 10
    right = np.full((3, 6), 200, np.uint16)
    right[:, 2:6] = 200 + 20
    rows = 3 * binning
    amps = [
        amplifier(left, cards and '[1:4,1:3]', '[5:6,1:3]',
                  f'[1:{4 * binning},1:{rows}]'),
        amplifier(right, cards and '[3:6,1:3]', '[1:2,1:3]',
                  f'[{4 * binning + 1}:{8 * binning},1:{rows}]'),
    ]
    primary = fits.PrimaryHDU()
    primary.header['INSTRUME'] = 'STELES'
    fits.HDUList([primary] + [amps[i] for i in order]).writeto(path)
    return str(path)


@pytest.mark.parametrize('order, binning', [((0, 1), 1), ((1, 0), 1),
                                            ((0, 1), 2)])
def test_amplifiers_are_placed_by_detsec(tmp_path, order, binning):
    path = two_amplifiers(tmp_path / 's.fits', order=order, binning=binning)
    values = pixels(path, 'STELES')
    assert values.shape == (3, 8)
    assert (values[:, :4] == 10).all() and (values[:, 4:] == 20).all()


def test_amplifiers_without_cards_go_side_by_side(tmp_path):
    path = two_amplifiers(tmp_path / 's.fits', cards=False)
    values = pixels(path, 'STELES')
    assert values.shape == (3, 12) and values[0, 0] == 110


def test_reversed_detsec_mirrors_the_amplifier(tmp_path):
    data = np.arange(8, dtype=np.int16).reshape(2, 4)
    hdu = fits.ImageHDU(data)
    other = fits.ImageHDU(data)
    hdu.header.update(DATASEC='[1:4,1:2]', DETSEC='[1:4,1:2]')
    other.header.update(DATASEC='[1:4,1:2]', DETSEC='[8:5,1:2]')
    path = tmp_path / 'm.fits'
    fits.HDUList([fits.PrimaryHDU(), hdu, other]).writeto(path)
    values = pixels(str(path))
    assert values[0].tolist() == [0, 1, 2, 3, 3, 2, 1, 0]


def test_other_multi_extension_takes_the_first_image(tmp_path):
    mask = fits.ImageHDU(np.ones((4, 4), np.uint8), name='MASK')
    table = fits.BinTableHDU.from_columns(
        [fits.Column('a', 'J', array=[1])])
    first = fits.ImageHDU(np.full((5, 6), 7, np.int16))
    second = fits.ImageHDU(np.full((5, 6), 9, np.int16))
    path = tmp_path / 'e.fits'
    fits.HDUList([fits.PrimaryHDU(), mask, table, first, second]).writeto(path)
    values = pixels(str(path))
    assert values.shape == (5, 6) and (values == 7).all()


@pytest.mark.parametrize('data', [np.arange(50.0), np.arange(50.0)[None, :],
                                  np.arange(50.0)[:, None]])
def test_one_dimensional(tmp_path, data):
    values = pixels(write_fits(tmp_path / 'l.fits', data))
    assert values.ndim == 1
    preview, thumb, black, white = st.render(values)
    assert preview.shape == (512, 1024) and thumb.shape == (128, 256)
    assert (black, white) == (0, 49)
    # A rising line: bottom left to top right, joined.
    assert preview[-1, 0] == 255 and preview[0, -1] == 255
    assert (preview == 255).any(axis=0).all()
    assert (preview == 255).any(axis=1).all()


def test_no_image(tmp_path):
    fits.PrimaryHDU().writeto(tmp_path / 'n.fits')
    with pytest.raises(st.NoImage):
        pixels(str(tmp_path / 'n.fits'))
    with pytest.raises(st.NoImage):
        st.render(np.full((4, 4), np.nan, np.float32))
    with pytest.raises(st.NoImage):
        st.render(np.full(10, np.nan, np.float32))


# ------------------------------------------------------------------ pictures

def test_stretch_is_linear_between_the_5th_and_95th_percentiles():
    values = np.arange(101, dtype=np.float32).reshape(1, -1)
    black, white = st.stretch_limits(values)
    assert (black, white) == (5, 95)
    out = st.stretch(values, black, white)[0]
    assert out[[0, 5, 50, 95, 100]].tolist() == [0, 0, 128, 255, 255]


def test_stretch_ignores_nan_and_paints_it_black():
    values = np.arange(101, dtype=np.float32)
    with_blank = np.concatenate([values, np.full(500, np.nan, np.float32)])
    assert st.stretch_limits(with_blank) == st.stretch_limits(values)
    assert st.stretch(with_blank, 5, 95)[-500:].max() == 0


def test_constant_image_is_black():
    constant = np.full((30, 20), 7.0, np.float32)
    preview, thumb, black, white = st.render(constant)
    assert not preview.any() and not thumb.any() and white > black
    black, white = st.stretch_limits(np.full(4, 1e20, np.float32))
    assert white > black


@pytest.mark.parametrize('shape, preview, thumb', [
    ((2048, 2048), (1024, 1024), (256, 256)),
    ((3000, 2000), (1024, 683), (256, 171)),
    ((100, 4000), (26, 1024), (6, 256)),
    ((300, 400), (300, 400), (192, 256)),
    ((100, 120), (100, 120), (100, 120)),
    ((4096, 2048), (1024, 512), (256, 128)),
])
def test_sizes_and_no_upscaling(shape, preview, thumb):
    values = np.random.default_rng(1).random(shape, np.float32)
    large, small, _, _ = st.render(values)
    assert large.shape == preview and small.shape == thumb


def test_row_1_is_at_the_bottom():
    values = np.random.default_rng(2).random((600, 800), np.float32)
    values[:100, :100] = 1000          # FITS low x, low y
    preview, thumb, _, _ = st.render(values)
    for image, side in ((preview, 50), (thumb, 16)):
        assert (image[-side:, :side] == 255).all()      # bottom left
        assert image[:side, :side].mean() < 200         # top left


def striped(sky, strip, shape=(1000, 1600), every=200, width=20, noise=5.0):
    """A frame with `strip` level columns and a middle row gap."""
    rng = np.random.default_rng(3)
    values = rng.normal(sky, noise, shape).astype(np.float32)
    mask = np.zeros(shape, bool)
    for start in range(0, shape[1], every):
        mask[:, start:start + width] = True
    mask[shape[0] // 2 - 10:shape[0] // 2 + 10] = True
    values[mask] = rng.normal(strip, noise, mask.sum())
    return values, mask


def test_low_strips_do_not_set_the_limits():
    values, mask = striped(sky=1300, strip=1000)
    preview, thumb, black, white = st.render(values)
    large = st.shrink(values, st.output_size(1600, 1000, 1024))
    assert st.stretch_limits(large)[0] < 1010          # the strips set it
    assert 1285 < black < 1300 < white < 1315          # and no longer do
    assert (preview[:, 0:10] == 0).all()               # still drawn, black
    assert 100 < np.median(preview) < 160
    assert thumb.shape == (160, 256)


@pytest.mark.parametrize('noise', [5.0, 0.0])
def test_bias_like_frame_keeps_all_its_pixels(noise):
    # Overscan as the data, or a shade below it: nothing is left out.
    values, _ = striped(sky=1000, strip=999, noise=noise)
    large = st.shrink(values, st.output_size(1600, 1000, 1024))
    assert st.limit_pixels(large, None, values.shape) is large
    assert st.render(values)[2:] == st.stretch_limits(large)


def test_soft_edge_of_a_dark_frame_is_kept():
    # Even columns, noisy pixels and an edge 1.4 pixel sigma lower.
    rng = np.random.default_rng(4)
    values = rng.normal(8400, 110, (1000, 1600)).astype(np.float32)
    values[:, -140:] -= 150
    large = st.shrink(values, st.output_size(1600, 1000, 1024))
    assert st.limit_pixels(large, None, values.shape) is large


def test_too_many_low_columns_are_part_of_the_picture():
    values, _ = striped(sky=1300, strip=1000, width=80)     # 40 per cent
    large = st.shrink(values, st.output_size(1600, 1000, 1024))
    kept = st.limit_pixels(large, None, values.shape)
    assert kept.shape[1] == large.shape[1]                 # no column dropped
    assert st.render(values)[2] < 1010


@pytest.mark.parametrize('card', ['DATASEC', 'TRIMSEC'])
def test_datasec_sets_the_limits(tmp_path, root, card):
    data = np.full((600, 800), 100, np.int16)
    data[:, :400] = 1000 + np.arange(400, dtype=np.int16)
    path = write_fits(tmp_path / 'a.fits', data, **{card: '[1:400,1:600]'})
    values, window = st.read_fits_pixels(path)
    assert window == (0, 600, 0, 400)
    preview, _, black, white = st.render(values, window)
    assert 1015 < black < 1025 and 1375 < white < 1385
    assert (preview[:, 400:] == 0).all()
    assert st.make_stamp(job(path, root))['black'] == black
    hdr, _, legacy = legacy_pair(tmp_path, data, **{card: '[1:400,1:600]'})
    st._entries.cache_clear()
    assert st.make_stamp(job(hdr, root, legacy))['black'] == black


def test_datasec_outside_the_image_is_ignored():
    header = fits.Header([('DATASEC', '[1:2048,1:2048]')])
    assert st.data_window(header, (1024, 1024)) is None


def test_shrinking_leaves_blank_pixels_out():
    values = np.full((1000, 3000), 5.0, np.float32)
    values[::2] = np.nan
    values[:200, :200] = np.nan
    out = st.shrink(values, st.output_size(3000, 1000, 1024))
    assert out.shape == (341, 1024)
    assert np.isnan(out[0, 0]) and np.nanmin(out) == 5 == np.nanmax(out)


def test_block_reduce_partial_blocks():
    values = np.arange(12, dtype=np.float32).reshape(3, 4)
    out = st.block_reduce(values, 3)
    assert out.tolist() == [[5.0, 7.0]]


def test_png_bytes_are_deterministic():
    pixels = (ramp() % 256).astype(np.uint8)
    data = st.png_bytes(pixels)
    assert data == st.png_bytes(pixels.copy())
    assert b'tIME' not in data and b'tEXt' not in data


# --------------------------------------------------------------------- names

def test_names():
    path = '/x/bc060/20261207/20261207_CAM1_000001.fits'
    thumb, preview = st.stamp_paths(path, 'BC060', '2026-12-09T01:00:00')
    digest = hashlib.sha256(path.encode()).hexdigest()[:12]
    base = f'bc060/2026/20261207/20261207_CAM1_000001_{digest}'
    assert (thumb, preview) == (f'{base}_thumb.png', f'{base}_preview.png')
    other = st.stamp_paths(path + '.fz', 'BC060', None)[0]
    assert other != thumb and '000001_' in other and '.fits' not in other


def test_names_of_odd_files():
    thumb = st.stamp_paths('/a/Céu (2).001.fits.gz', None, None)[0]
    assert thumb.startswith('unknown/unknown/Ceu__2_.001_')
    thumb = st.stamp_paths('/a/x.hdr', 'T-80 S', '2001-02-03T00:00:00')[0]
    assert thumb.startswith('t80s/2001/20010203/x_')
    thumb = st.stamp_paths('/a/.' + 'n' * 200 + '.fits', 'pe160', None)[0]
    assert len(os.path.basename(thumb)) == 80 + 1 + 12 + len('_thumb.png')


# ----------------------------------------------------------------- one frame

def test_live_frame_gets_thumbnail_and_preview(tmp_path, root):
    path = write_fits(tmp_path / NIGHT / 'a.fits', ramp(600, 800))
    before = (os.stat(path).st_mtime_ns, Path(path).read_bytes())
    row = st.make_stamp(job(path, root))
    assert row['status'] == 'ok' and row['error'] is None
    assert (row['thumb_width'], row['thumb_height']) == (256, 192)
    assert (row['preview_width'], row['preview_height']) == (800, 600)
    assert png(root, row['preview_path']).shape == (600, 800)
    data = (Path(root) / row['thumb_path']).read_bytes()
    assert row['thumb_sha256'] == hashlib.sha256(data).hexdigest()
    assert os.stat(Path(root) / row['thumb_path']).st_mode & 0o777 == 0o644
    assert not list(Path(root).rglob('*.tmp'))
    assert (os.stat(path).st_mtime_ns, Path(path).read_bytes()) == before
    assert os.listdir(tmp_path / NIGHT) == ['a.fits']
    again = st.make_stamp(job(path, root))
    assert again['thumb_sha256'] == row['thumb_sha256']
    assert again['preview_sha256'] == row['preview_sha256']


def previous_of(row, raw_id=None):
    return {**row, 'raw_id': raw_id}


def test_relink_only_when_nothing_changed(tmp_path, root):
    path = write_fits(tmp_path / NIGHT / 'a.fits', ramp())
    row = st.make_stamp(job(path, root))
    relink = st.make_stamp(job(path, root, previous=previous_of(row)))
    assert relink == {'action': 'relink', 'raw_path': path}
    os.utime(path, (1, 1))
    assert st.make_stamp(job(path, root, previous=previous_of(row)))[
        'status'] == 'ok'
    row = st.make_stamp(job(path, root))
    os.unlink(Path(root) / row['thumb_path'])
    assert st.make_stamp(job(path, root, previous=previous_of(row)))[
        'status'] == 'ok'
    old = {**previous_of(row), 'recipe': st.RECIPE - 1}
    assert st.make_stamp(job(path, root, previous=old))['status'] == 'ok'


def test_missing_bad_and_io_errors(tmp_path, root, monkeypatch):
    row = st.make_stamp(job(str(tmp_path / 'gone.fits'), root))
    assert row['status'] == 'missing'
    bad = tmp_path / 'bad.fits'
    bad.write_bytes(b'not a FITS file' * 300)
    row = st.make_stamp(job(str(bad), root))
    assert row['status'] == 'error'
    assert not row['error'].startswith(st.IO_PREFIX)

    def fail(*args):
        raise OSError(5, 'Input/output error')

    monkeypatch.setattr(st, 'read_fits_pixels', fail)
    previous = {'status': 'error', 'attempts': 1, 'raw_id': 1}
    row = st.make_stamp(job(str(bad), root, previous=previous))
    assert row['error'].startswith(st.IO_PREFIX) and row['attempts'] == 2


def test_forbidden_root_is_never_opened(root, monkeypatch):
    monkeypatch.setattr(st.os, 'stat', lambda *a: pytest.fail('looked at it'))
    row = st.make_stamp(job('/mnt/bc060/x/a.fits', root))
    assert row['status'] == 'error'


def test_unwritable_stamps_stop_the_run(tmp_path):
    path = write_fits(tmp_path / 'a.fits', ramp())
    with pytest.raises(st.WriteError):
        st.make_stamp(job(path, str(tmp_path / 'not there')))
    assert not (tmp_path / 'not there').exists()


# --------------------------------------------------------------- legacy .hdr

def legacy_pair(tmp_path, data, name='04mar12/céu nº1.fits', suffix='.gz',
                datasum=None, **cards):
    """A source file in an archive and the .hdr the sync would write."""
    source = tmp_path / 'legacy' / (name + suffix)
    source.parent.mkdir(parents=True, exist_ok=True)
    hdu = fits.PrimaryHDU(data)
    hdu.header.update(cards)
    hdu.writeto(tmp_path / 'source.fits', overwrite=True)
    whole = (tmp_path / 'source.fits').read_bytes()
    packers = {'.gz': gzip.compress, '.bz2': bz2.compress, '': bytes}
    source.write_bytes(packers[suffix](whole))
    header = fits.getheader(tmp_path / 'source.fits')
    with fits.open(tmp_path / 'source.fits',
                   do_not_scale_image_data=True) as hdul:
        raw = hdul[0].data.tobytes()
        header = hdul[0].header.copy()
    header['FILENAME'] = st.unidecode(name + suffix)
    header['DATASUM'] = str(st.data_sum(raw)) if datasum is None else datasum
    hdr = tmp_path / 'pe160/20040312/PE160_0001.hdr'
    hdr.parent.mkdir(parents=True, exist_ok=True)
    hdr.write_bytes(header.tostring().encode('ascii'))
    return str(hdr), str(source), str(tmp_path / 'legacy')


def test_data_sum_is_the_fits_datasum(tmp_path):
    hdu = fits.PrimaryHDU(ramp(7, 11, np.int16))
    hdu.writeto(tmp_path / 's.fits', checksum=True)
    whole = (tmp_path / 's.fits').read_bytes()
    wanted = fits.getheader(tmp_path / 's.fits')['DATASUM']
    assert str(st.data_sum(whole[2880:2880 + 7 * 11 * 2])) == wanted


@pytest.mark.parametrize('suffix', ['.gz', '.bz2', ''])
def test_legacy_frame_gets_a_thumbnail_only(tmp_path, root, suffix):
    data = ramp(600, 800, np.uint16)
    hdr, source, legacy = legacy_pair(tmp_path, data, suffix=suffix)
    st._entries.cache_clear()
    assert st.resolve_legacy(
        legacy, st.read_hdr_header(hdr)['FILENAME']) == source
    row = st.make_stamp(job(hdr, root, legacy, telescop='PE160'))
    assert row['status'] == 'ok', row['error']
    assert row['src_path'] == source
    assert row['thumb_path'].startswith('pe160/2004/20040312/PE160_0001_')
    assert row['preview_path'] is None and row['preview_sha256'] is None
    assert len(list(Path(root).rglob('*.png'))) == 1
    # The same picture as the live path of the same pixels.
    live = st.make_stamp(job(write_fits(tmp_path / 'l.fits', data), root))
    assert row['thumb_sha256'] == live['thumb_sha256']
    assert (row['black'], row['white']) == (live['black'], live['white'])


def test_legacy_errors(tmp_path, root):
    hdr, source, legacy = legacy_pair(tmp_path, ramp(), datasum='12345')
    row = st.make_stamp(job(hdr, root, legacy))
    assert row['status'] == 'error' and 'differs from header' in row['error']
    hdr, source, legacy = legacy_pair(tmp_path, ramp(), suffix='')
    st._entries.cache_clear()
    Path(source).write_bytes(Path(source).read_bytes()[:3000])
    row = st.make_stamp(job(hdr, root, legacy))
    assert row['status'] == 'error' and 'truncated' in row['error']
    os.unlink(source)
    st._entries.cache_clear()
    assert st.make_stamp(job(hdr, root, legacy))['status'] == 'missing'


def test_two_matching_names_are_missing(tmp_path):
    for name in ('á.fits', 'à.fits'):
        (tmp_path / name).write_bytes(b'')
    st._entries.cache_clear()
    assert st.resolve_legacy(str(tmp_path), 'a.fits') is None
    with pytest.raises(st.SourceError):
        st.resolve_legacy(str(tmp_path), '../a.fits')


# ------------------------------------------------------ settings and refusals

@pytest.mark.parametrize('stamps_root', ['', 'relative', '/data/raw',
                                         '/data/raw/x', '/data'])
def test_root_refusals(stamps_root):
    assert st.root_refusal(stamps_root, ['/data/raw'])


def test_root_beside_the_raw_roots_is_accepted():
    assert st.root_refusal('/data/stamps', ['/data/raw']) is None


def test_config_refusals(tmp_path, monkeypatch):
    config = {'sources': {'a': {'raw_data_directory': '$RAWDIR'}},
              'stamps': {'directory': '$LNAPGDB_STAMPS_PATH'}}
    monkeypatch.delenv('LNAPGDB_STAMPS_PATH', raising=False)
    monkeypatch.setenv('RAWDIR', str(tmp_path / 'raw'))
    (tmp_path / 'raw' / 'in').mkdir(parents=True)
    with pytest.raises(st.Refused, match='not set'):
        st.check_stamps_root(config)
    monkeypatch.setenv('LNAPGDB_STAMPS_PATH', str(tmp_path / 'raw' / 'in'))
    with pytest.raises(st.Refused, match='inside the raw root'):
        st.check_stamps_root(config)
    (tmp_path / 'link').symlink_to(tmp_path / 'raw' / 'in')
    monkeypatch.setenv('LNAPGDB_STAMPS_PATH', str(tmp_path / 'link'))
    with pytest.raises(st.Refused, match='inside the raw root'):
        st.check_stamps_root(config)
    monkeypatch.setenv('LNAPGDB_STAMPS_PATH', str(tmp_path / 'new'))
    with pytest.raises(st.Refused, match='create it first'):
        st.check_stamps_root(config)
    assert st.check_stamps_root(config, must_exist=False)
    assert not (tmp_path / 'new').exists()
    (tmp_path / 'new').mkdir()
    assert st.check_stamps_root(config) == str(tmp_path / 'new')


def test_tracked_config_has_no_literal_path():
    settings = json.loads((REPO / 'config/config.json').read_text())['stamps']
    assert settings['directory'] == '$LNAPGDB_STAMPS_PATH'
    assert settings['legacy_archive_directory'] == '$LEGACY_ARCHIVE_PATH'


def test_reachable(tmp_path):
    (tmp_path / 'empty').mkdir()
    assert not st.reachable(str(tmp_path / 'empty'))
    assert st.reachable(str(tmp_path / 'empty'), need_entries=False)
    assert not st.reachable(str(tmp_path / 'none'), need_entries=False)
    assert st.reachable(str(tmp_path))


def test_reachable_gives_up_on_a_hang(tmp_path, monkeypatch):
    monkeypatch.setattr(st, '_PROBE', 'import time\ntime.sleep(60)\n')
    assert not st.reachable(str(tmp_path), timeout=0.5)


def test_frame_root_is_the_share_folder_of_an_unlisted_mount(tmp_path):
    path = '/mnt/sparc4/win_sparc4acs2/20250610/x.fits'
    assert st.frame_root(path, set()) == '/mnt/sparc4/win_sparc4acs2'
    assert st.frame_root(path, {'/mnt/sparc4/win_sparc4acs2'}) == (
        '/mnt/sparc4/win_sparc4acs2')
    assert st.frame_root('/mnt/sto01/T80S/2025/x.fits', {'/mnt/sto01'}) == (
        '/mnt/sto01')
    assert st.frame_root('/a/b/c.fits', set()) == '/a/b'
    # An unmounted share is an empty folder under a folder that is not empty.
    share = tmp_path / 'sparc4' / 'win_sparc4acs2'
    share.mkdir(parents=True)
    assert not st.reachable(str(share))
    assert st.reachable(str(share.parent))


_POOL = '''
import json, sys
from lnapgdb import stamps as st
if __name__ == '__main__':
    jobs = json.loads(sys.argv[1])
    workers = st.Workers(2)
    try:
        print([row['status'] for row in workers.map(jobs)])
    finally:
        workers.close()
'''


def test_workers_in_processes(tmp_path, root):
    # NOTE: a subprocess: the pool talks over sockets, which conftest refuses.
    paths = [write_fits(tmp_path / f'{i}.fits', ramp() + i) for i in range(3)]
    done = subprocess.run(
        [sys.executable, '-c', _POOL,
         json.dumps([job(p, root) for p in paths])],
        cwd=REPO, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == str(['ok'] * 3)


_CRASH = '''
import os, sys
from lnapgdb import stamps as st

def crash(job):
    if job['raw_path'] == 'bad':
        os._exit(9)
    return {'raw_path': job['raw_path'], 'status': 'ok'}

if __name__ == '__main__':
    st.make_stamp = crash
    workers = st.Workers(2)
    try:
        rows = workers.map([{'raw_path': p, 'recipe': 1}
                            for p in ('a', 'bad', 'c')])
    finally:
        workers.close()
    print([row['status'] for row in rows])
'''


def test_a_killed_worker_is_traced_to_its_frame(tmp_path):
    script = tmp_path / 'crash.py'
    script.write_text(_CRASH)
    done = subprocess.run(
        [sys.executable, str(script)], cwd=REPO, capture_output=True,
        text=True, timeout=120, env={**os.environ, 'PYTHONPATH': str(REPO)})
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == str(['ok', 'error', 'ok'])


def test_a_locked_lane_is_skipped(monkeypatch, root, capsys):
    @contextlib.contextmanager
    def locked(*args):
        yield False

    class Inspector:
        def has_table(self, *args, **kwargs):
            return True

    monkeypatch.setattr(st, 'lane_lock', locked)
    monkeypatch.setattr(st, 'inspect', lambda engine: Inspector())
    monkeypatch.setattr(st, 'run_lane', lambda *a: pytest.fail('ran'))
    monkeypatch.setenv('LNAPGDB_STAMPS_PATH', root)
    config = {'stamps': {'directory': '$LNAPGDB_STAMPS_PATH'}}
    args = st.parse_args(['--run', '--lane', 'live'])
    assert st.work(None, 'dev', config, args) == 0
    assert 'another run holds the lock' in capsys.readouterr().out


def test_schema_must_be_allowed(monkeypatch, capsys):
    monkeypatch.setattr(st, 'make_engine', lambda: pytest.fail('connected'))
    assert st.main(['--create-table', '-s', 'public']) == 2
    assert 'not allowed' in capsys.readouterr().out


# ---------------------------------------------------------------- PostgreSQL

pg = pytest.mark.skipif(
    os.environ.get('LNAPGDB_PG_TESTS') != '1',
    reason='PostgreSQL tests: set LNAPGDB_PG_TESTS=1')


class Database:
    """A throwaway schema, its raw files and its stamps root."""

    def __init__(self, engine, schema, tmp_path):
        self.engine, self.schema, self.tmp = engine, schema, tmp_path
        self.raw = tmp_path / 'raw'
        self.stamps = tmp_path / 'stamps'
        self.stamps.mkdir()
        self.next_id = 0

    def sql(self, statement, **parameters):
        with self.engine.begin() as conn:
            result = conn.execute(
                text(statement.format(s=self.schema)), parameters)
            return result.fetchall() if result.returns_rows else None

    def add(self, path):
        self.next_id += 1
        self.sql('INSERT INTO {s}.primary_table VALUES (:id, :path, :name, '
                 "'CAM1', 'BC060', '2026-12-08T01:00:00')",
                 id=self.next_id, path=path, name=os.path.basename(path))
        return path

    def frame(self, name, data=None):
        data = ramp() if data is None else data
        return self.add(write_fits(self.raw / name, data))

    def rows(self):
        table = st.build_stamps(self.schema).raw_stamp
        with self.engine.connect() as conn:
            return {os.path.basename(r.raw_path): r._mapping for r in
                    conn.execute(select(table))}

    def run(self, *arguments):
        return st.main(['--config', 'config.json', *(arguments or ['--run']),
                        '--nprocs', '1'])


@pytest.fixture(scope='module')
def engine():
    engine = st.make_engine()
    yield engine
    engine.dispose()


@pytest.fixture
def db(engine, tmp_path, monkeypatch):
    name = f'ptest_{secrets.token_hex(6)}'
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA {name}'))
    try:
        with engine.begin() as conn:
            conn.execute(text(
                f'CREATE TABLE {name}.primary_table (id integer PRIMARY KEY, '
                'raw_path text NOT NULL UNIQUE, "FILENAME" text, '
                '"INSTRUME" text, "TELESCOP" text, "DATE-OBS" text)'))
        (tmp_path / 'config').mkdir()
        (tmp_path / 'config' / 'config.json').write_text(json.dumps({
            'db_schema': name,
            'stamps': {'directory': '$LNAPGDB_STAMPS_PATH',
                       'legacy_archive_directory': '$LEGACY_ARCHIVE_PATH',
                       'schemas': [name]}}))
        monkeypatch.setattr(st, 'REPO_ROOT', tmp_path)
        database = Database(engine, name, tmp_path)
        monkeypatch.setenv('LNAPGDB_STAMPS_PATH', str(database.stamps))
        monkeypatch.delenv('LEGACY_ARCHIVE_PATH', raising=False)
        assert st.main(['--create-table', '-s', name]) == 0
        yield database
    finally:
        assert name.startswith('ptest_')
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {name} CASCADE'))


@pg
def test_pg_table(db):
    assert st.main(['--create-table', '-s', db.schema]) == 0
    for (role,) in db.sql("SELECT rolname FROM pg_roles WHERE rolname IN "
                          "('wuilna_ro', 'wuilna_sql')"):
        for right in ('SELECT', 'INSERT', 'UPDATE', 'DELETE'):
            assert not db.sql(
                'SELECT has_table_privilege(:r, :t, :p)', r=role,
                t=f'{db.schema}.raw_stamp', p=right)[0][0]
    db.frame(f'{NIGHT}/a.fits')
    assert db.run() == 0
    assert db.rows()['a.fits']['raw_id'] == 1
    db.sql('DELETE FROM {s}.primary_table')
    assert db.rows()['a.fits']['raw_id'] is None


@pg
def test_pg_run_statuses_and_dry_run(db, capsys):
    db.frame(f'{NIGHT}/a.fits')
    db.add(str(db.raw / NIGHT / 'gone.fits'))
    fits.PrimaryHDU().writeto(db.raw / NIGHT / 'none.fits')
    db.add(str(db.raw / NIGHT / 'none.fits'))
    (db.raw / NIGHT / 'bad.fits').write_bytes(b'x' * 6000)
    db.add(str(db.raw / NIGHT / 'bad.fits'))
    assert db.run('--run', '--dry-run') == 0
    assert 'live: 4 frame(s) to stamp' in capsys.readouterr().out
    assert db.rows() == {} and not list(db.stamps.iterdir())
    assert db.run('--backfill') == 0
    rows = db.rows()
    assert {name: row['status'] for name, row in rows.items()} == {
        'a.fits': 'ok', 'gone.fits': 'missing', 'none.fits': 'no_image',
        'bad.fits': 'error'}
    assert 'legacy: skipped' in capsys.readouterr().out
    made = {name: row['made_at'] for name, row in rows.items()}
    assert db.run() == 0
    assert {n: r['made_at'] for n, r in db.rows().items()} == made
    write_fits(db.raw / NIGHT / 'gone.fits', ramp())
    assert db.run('--run', '--retry-errors') == 0
    assert db.rows()['gone.fits']['status'] == 'ok'
    assert db.rows()['bad.fits']['status'] == 'error'
    assert st.main(['--status', '-s', db.schema]) == 0
    assert 'ok: 2' in capsys.readouterr().out


@pg
def test_pg_limit_takes_the_newest_and_root_filters(db):
    for i in range(4):
        db.frame(f'{NIGHT}/{i}.fits')
    db.frame('other/x.fits')
    assert db.run('--run', '--limit', '2') == 0
    assert set(db.rows()) == {'x.fits', '3.fits'}
    assert db.run('--run', '--root', str(db.raw / 'bc060')) == 0
    assert set(db.rows()) == {'x.fits', '0.fits', '1.fits', '2.fits', '3.fits'}


@pg
def test_pg_frames_added_during_a_run_are_taken_first(db, monkeypatch):
    monkeypatch.setattr(st, 'BATCH', 2)
    for i in range(5):
        db.frame(f'{NIGHT}/{i}.fits')
    order, real = [], st.make_stamp

    def watched(job):
        order.append(os.path.basename(job['raw_path']))
        if len(order) == 2:
            for i in range(5, 8):
                db.frame(f'{NIGHT}/{i}.fits')
        return real(job)

    monkeypatch.setattr(st, 'make_stamp', watched)
    assert db.run() == 0
    assert order == [f'{i}.fits' for i in (4, 3, 7, 6, 5, 2, 1, 0)]


@pg
def test_pg_resync_relinks_or_remakes(db):
    a, b = db.frame(f'{NIGHT}/a.fits'), db.frame(f'{NIGHT}/b.fits')
    assert db.run() == 0
    made = db.rows()
    db.sql('DELETE FROM {s}.primary_table')
    os.utime(b, (1, 1))
    db.add(a)
    db.add(b)
    assert db.run() == 0
    rows = db.rows()
    assert rows['a.fits']['raw_id'] == 3 and rows['b.fits']['raw_id'] == 4
    assert rows['a.fits']['made_at'] == made['a.fits']['made_at']
    assert rows['b.fits']['made_at'] > made['b.fits']['made_at']


@pg
def test_pg_io_errors_are_tried_three_times(db, monkeypatch):
    def fail(*args):
        raise OSError(5, 'Input/output error')

    monkeypatch.setattr(st, 'read_fits_pixels', fail)
    db.frame(f'{NIGHT}/a.fits')
    for _ in range(5):
        assert db.run() == 0
    assert db.rows()['a.fits']['attempts'] == 3


@pg
def test_pg_remake_older_recipe(db, monkeypatch):
    db.frame(f'{NIGHT}/a.fits')
    assert db.run() == 0
    assert db.run('--remake-older-recipe') == 0
    made = db.rows()['a.fits']['made_at']
    monkeypatch.setattr(st, 'RECIPE', st.RECIPE + 1)
    assert db.run() == 0
    assert db.rows()['a.fits']['made_at'] == made
    assert db.run('--remake-older-recipe') == 0
    row = db.rows()['a.fits']
    assert row['recipe'] == st.RECIPE and row['made_at'] > made


@pg
def test_pg_unreachable_root_writes_no_row(db, monkeypatch, capsys):
    monkeypatch.setattr(st, 'BATCH', 2)
    for i in range(3):
        db.frame(f'{NIGHT}/{i}.fits')
    for i in range(3):
        db.add(f'/nowhere/offline/{i}.fits')
    monkeypatch.setattr(
        st, 'frame_root', lambda path, points: (
            '/nowhere/offline' if path.startswith('/nowhere/') else
            str(db.raw)))
    assert db.run() == 0
    assert set(db.rows()) == {'0.fits', '1.fits', '2.fits'}
    assert '/nowhere/offline is not reachable' in capsys.readouterr().out


@pg
def test_pg_root_lost_during_a_batch_writes_no_row(db, monkeypatch):
    db.frame(f'{NIGHT}/a.fits')
    db.add(str(db.raw / NIGHT / 'gone.fits'))
    answers = iter([True, False])
    real = st.reachable

    def flaky(folder, need_entries=True, **kwargs):
        if folder == str(db.raw):
            return next(answers)
        return real(folder, need_entries, **kwargs)

    monkeypatch.setattr(st, 'reachable', flaky)
    monkeypatch.setattr(st, 'frame_root', lambda path, points: str(db.raw))
    assert db.run() == 0
    assert set(db.rows()) == {'a.fits'}


@pg
def test_pg_legacy_lane(db, monkeypatch):
    hdr, _, legacy = legacy_pair(db.tmp, ramp(600, 800))
    st._entries.cache_clear()
    db.add(hdr)
    db.frame(f'{NIGHT}/a.fits')
    monkeypatch.setenv('LEGACY_ARCHIVE_PATH', legacy)
    assert db.run('--run', '--lane', 'live') == 0
    assert set(db.rows()) == {'a.fits'}
    assert db.run('--run', '--lane', 'legacy') == 0
    row = db.rows()['PE160_0001.hdr']
    assert row['status'] == 'ok' and row['preview_path'] is None


@pg
def test_pg_lane_lock(db, engine, capsys):
    db.frame(f'{NIGHT}/a.fits')
    with st.lane_lock(engine, db.schema, 'live') as held:
        assert held
        with st.lane_lock(engine, db.schema, 'legacy') as other:
            assert other
        assert db.run('--run', '--lane', 'live') == 0
        assert db.rows() == {}
    assert 'another run holds the lock' in capsys.readouterr().out
    assert db.run() == 0
    assert set(db.rows()) == {'a.fits'}


@pg
def test_pg_command_with_processes(db):
    db.frame(f'{NIGHT}/a.fits')
    db.frame(f'{NIGHT}/b.fits')
    code = ('import sys; from pathlib import Path; from lnapgdb import stamps; '
            f'stamps.REPO_ROOT = Path({str(db.tmp)!r}); '
            'sys.exit(stamps.main(["--run", "--nprocs", "2"]))')
    done = subprocess.run([sys.executable, '-c', code], cwd=REPO,
                          capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr
    assert {r['status'] for r in db.rows().values()} == {'ok'}

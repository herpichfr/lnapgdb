#!/usr/bin/env python3
"""
PNG stamps of the raw frames (docs/DESIGN-raw-stamps.md): a thumbnail (long
side 256 px) and, but for the legacy header-only frames, a preview (long side
1024 px). The database is the queue: the rows of primary_table with no stamp
are stamped, newest first. Ingestion does not know about it.

    lnapgdb-stamps --create-table -s dev
    lnapgdb-stamps --run [--lane live|legacy] [--limit N]        # the timer
    lnapgdb-stamps --backfill [--lane ...] [--root DIR ...] [--nprocs N]
    lnapgdb-stamps --remake-older-recipe
    lnapgdb-stamps --status

--dry-run only counts what there is to do. Lane 'legacy' is the rows whose
raw_path ends in '.hdr', whose pixels are in the legacy archive; lane 'live' is
all the others. A PostgreSQL advisory lock lets one run per lane at a time.

The source files are only ever opened for reading. The only files written are
the PNGs below the stamps root, each through a temporary file next to it.
"""

import os
import re
import io
import sys
import bz2
import gzip
import json
import math
import hashlib
import argparse
import tempfile
import warnings
import contextlib
import subprocess
import multiprocessing
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np
from astropy.io import fits
from PIL import Image
from sqlalchemy import func, inspect, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from unidecode import unidecode

try:
    from .log_utils import ensure_not_root
    from .fits_io import is_header_only
    from .not_archived import (
        make_engine, night_date, _mount_points, _mount_root,
    )
    from .sources import resolve_sources, iter_instrument_directories
    from .stamp_model import build_stamps
except ImportError:
    # Allow running this file directly without the package having been
    # installed, by putting the repo root on sys.path.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from lnapgdb.log_utils import ensure_not_root
    from lnapgdb.fits_io import is_header_only
    from lnapgdb.not_archived import (
        make_engine, night_date, _mount_points, _mount_root,
    )
    from lnapgdb.sources import resolve_sources, iter_instrument_directories
    from lnapgdb.stamp_model import build_stamps

REPO_ROOT = Path(__file__).resolve().parents[1]

# NOTE: the version of the image rules. Raise it when the pictures change;
# --remake-older-recipe then makes the old ones again.
RECIPE = 1
# Recipe 1, as robo43 src/make_thumb.py: linear grey between two percentiles.
PERCENTILES = (5.0, 95.0)
# Columns and rows left out of the percentiles when there is no DATASEC: those
# with a median this many sigma (of the medians) below the others, unless they
# are too many to be overscan strips.
LOW_SIGMAS = 5.0
MAX_LOW_FRACTION = 0.25
# And this many times the pixel noise below them: the soft edge of a dark or
# vignetted frame is part of the picture, a strip is far lower.
LOW_NOISE = 3.0
# Counts: a line less than this below the others is never left out.
MIN_STEP = 1.0
PREVIEW_SIZE = 1024
THUMB_SIZE = 256
SPECTRUM_PREVIEW = (1024, 512)
SPECTRUM_THUMB = (256, 128)

LANES = ('live', 'legacy')
DEFAULT_SCHEMAS = ('dev',)
STAMPS_VARIABLE = 'LNAPGDB_STAMPS_PATH'
# NOTE: never read, whatever a row says.
FORBIDDEN_ROOTS = ('/mnt/bc060',)
# NOTE: the web roles; no access until the production exposure plan.
NO_ACCESS_ROLES = ('wuilna_ro', 'wuilna_sql')

BATCH = 200
MAX_ATTEMPTS = 3
# NOTE: marks the errors that a later run tries again.
IO_PREFIX = 'I/O: '
ERROR_LIMIT = 300
PROBE_TIMEOUT = 10.0
MAX_DATA_BYTES = 2 ** 31
BLOCK = 2880
MAX_HEADER_BLOCKS = 40
NOT_IMAGES = frozenset({'MASK', 'BPM', 'BADPIX', 'DQ', 'FLAGS'})


class NoImage(Exception):
    """The file holds no picture."""


class Missing(Exception):
    """The file with the pixels is not there."""


class SourceError(Exception):
    """The file cannot be turned into a stamp."""


class WriteError(Exception):
    """A stamp cannot be written: the run stops."""


class Refused(Exception):
    """The run cannot start."""


# --------------------------------------------------------------------------
# Pixels
# --------------------------------------------------------------------------

def to_float(raw, bscale=1, bzero=0, blank=None):
    """
    `raw` pixels as a float32 array in image units, BSCALE and BZERO applied,
    BLANK and infinities as NaN.
    """
    raw = np.asarray(raw)
    integer = raw.dtype.kind in 'iu'
    # NOTE: float64 for the types float32 cannot hold exactly.
    wide = raw.dtype.itemsize >= 4 and raw.dtype.kind != 'f'
    kind = np.float64 if wide or raw.dtype.itemsize == 8 else np.float32
    values = raw.astype(kind)
    if bscale != 1:
        values *= bscale
    if bzero != 0:
        values += bzero
    with np.errstate(over='ignore'):
        values = values.astype(np.float32, copy=False)
    if integer and blank is not None:
        values[raw == blank] = np.nan
    values[~np.isfinite(values)] = np.nan
    return values


def _number(header, key, default):
    """The number of a card, or `default` when it is absent or has none."""
    value = header.get(key)
    return value if isinstance(value, (int, float)) else default


def plane_index(shape):
    """
    The index of the leading axes (numpy order) of the plane to show: the
    middle one of NAXIS3, the first one of the higher axes.
    """
    if len(shape) <= 2:
        return ()
    index = [0] * (len(shape) - 2)
    index[-1] = shape[-3] // 2
    return tuple(index)


def as_picture(values):
    """`values` as a 2D image, or 1D when one of its two sides is 1."""
    if values.ndim == 2 and 1 in values.shape:
        return values.ravel()
    return values


def _read_hdu(hdu):
    """The plane to show of an image HDU, as to_float."""
    bscale = _number(hdu.header, 'BSCALE', 1)
    bzero = _number(hdu.header, 'BZERO', 0)
    blank = _number(hdu.header, 'BLANK', None)
    index = plane_index(hdu.shape)
    if not index:
        raw = hdu.data
    elif isinstance(hdu, fits.CompImageHDU):
        # NOTE: only the tiles of the plane are decompressed.
        raw = hdu.section[index]
    else:
        raw = hdu.data[index]
    return to_float(raw, bscale, bzero, blank)


def image_hdus(hdul):
    """The HDUs that hold image pixels: no table, no mask."""
    found = []
    for hdu in hdul:
        if not isinstance(hdu, (fits.PrimaryHDU, fits.ImageHDU,
                                fits.CompImageHDU)):
            continue
        shape = hdu.shape
        if not shape or 0 in shape:
            continue
        if str(hdu.header.get('EXTNAME', '')).strip().upper() in NOT_IMAGES:
            continue
        found.append(hdu)
    return found


def parse_section(value):
    """(x1, x2, y1, y2) of an IRAF section '[x1:x2,y1:y2]', or None."""
    match = re.fullmatch(r'\s*\[(\d+):(\d+),(\d+):(\d+)\]\s*', str(value))
    if not match:
        return None
    numbers = tuple(int(n) for n in match.groups())
    return numbers if min(numbers) >= 1 else None


def _cut(values, section):
    """The pixels of `section` of a 2D array, or None when outside it."""
    x1, x2, y1, y2 = section
    if max(x1, x2) > values.shape[1] or max(y1, y2) > values.shape[0]:
        return None
    return values[min(y1, y2) - 1:max(y1, y2), min(x1, x2) - 1:max(x1, x2)]


def _side_by_side(pieces):
    """The pieces next to each other, the shorter ones padded with NaN."""
    height = max(piece.shape[0] for piece in pieces)
    canvas = np.full((height, sum(p.shape[1] for p in pieces)), np.nan,
                     np.float32)
    x = 0
    for piece in pieces:
        canvas[:piece.shape[0], x:x + piece.shape[1]] = piece
        x += piece.shape[1]
    return canvas


def _by_detsec(pieces, datasecs, detsecs):
    """The pieces placed by DETSEC, or None when the cards do not agree."""
    boxes = []
    for piece, datasec, detsec in zip(pieces, datasecs, detsecs):
        if datasec is None or detsec is None:
            return None
        # NOTE: a reversed range means the amplifier is read mirrored.
        if (datasec[0] > datasec[1]) != (detsec[0] > detsec[1]):
            piece = piece[:, ::-1]
        if (datasec[2] > datasec[3]) != (detsec[2] > detsec[3]):
            piece = piece[::-1, :]
        height, width = piece.shape
        # NOTE: DETSEC counts unbinned pixels.
        binx = (abs(detsec[1] - detsec[0]) + 1) / width
        biny = (abs(detsec[3] - detsec[2]) + 1) / height
        if binx != int(binx) or biny != int(biny) or min(binx, biny) < 1:
            return None
        boxes.append((piece, min(detsec[:2]) - 1, min(detsec[2:]) - 1,
                      int(binx), int(biny)))
    x0 = min(box[1] for box in boxes)
    y0 = min(box[2] for box in boxes)
    placed = [(piece, (x - x0) // binx, (y - y0) // biny)
              for piece, x, y, binx, biny in boxes]
    width = max(x + piece.shape[1] for piece, x, _ in placed)
    height = max(y + piece.shape[0] for piece, _, y in placed)
    if width * height > 4 * sum(piece.size for piece in pieces):
        return None
    canvas = np.full((height, width), np.nan, np.float32)
    used = np.zeros((height, width), bool)
    for piece, x, y in placed:
        window = np.s_[y:y + piece.shape[0], x:x + piece.shape[1]]
        if used[window].any():
            return None
        used[window] = True
        canvas[window] = piece
    return canvas


def data_window(header, shape):
    """
    (y0, y1, x0, x1), the array indices of the TRIMSEC, else DATASEC, pixels
    of an image of `shape`; None without a card that fits inside it.
    """
    if len(shape) < 2:
        return None
    height, width = shape[-2:]
    for key in ('TRIMSEC', 'DATASEC'):
        section = parse_section(header.get(key))
        if section:
            x1, x2, y1, y2 = section
            if max(x1, x2) <= width and max(y1, y2) <= height:
                return (min(y1, y2) - 1, max(y1, y2),
                        min(x1, x2) - 1, max(x1, x2))
    return None


def assemble_amplifiers(hdus):
    """
    One image from one HDU per amplifier (STELES): each cut to DATASEC, the
    median of its BIASSEC subtracted, placed by DETSEC. Without these cards
    the pieces are put side by side.

    Returns (image, window): the window is the whole image when every piece
    was cut to its DATASEC, else None.
    """
    pieces, biases, datasecs, detsecs = [], [], [], []
    for hdu in hdus:
        values = _read_hdu(hdu)
        datasec = parse_section(hdu.header.get('DATASEC'))
        biassec = parse_section(hdu.header.get('BIASSEC'))
        piece = _cut(values, datasec) if datasec else None
        if piece is None:
            piece, datasec = values, None
        bias = _cut(values, biassec) if biassec else None
        finite = bias[np.isfinite(bias)] if bias is not None else []
        pieces.append(piece)
        biases.append(np.median(finite) if len(finite) else None)
        datasecs.append(datasec)
        detsecs.append(parse_section(hdu.header.get('DETSEC')))
    # NOTE: all or none, or a step would be added between the amplifiers.
    if all(bias is not None for bias in biases):
        pieces = [piece - np.float32(bias)
                  for piece, bias in zip(pieces, biases)]
    canvas = _by_detsec(pieces, datasecs, detsecs)
    if canvas is None:
        canvas = _side_by_side(pieces)
    trimmed = all(datasec is not None for datasec in datasecs)
    window = (0, canvas.shape[0], 0, canvas.shape[1]) if trimmed else None
    return canvas, window


def _is_amplifiers(hdul, hdus, instrume):
    """Whether the image HDUs are the amplifiers of one image."""
    if len(hdus) < 2 or hdus[0] is hdul[0]:
        return False
    if any(len(hdu.shape) != 2 for hdu in hdus):
        return False
    if 'STELES' in str(instrume or hdul[0].header.get('INSTRUME', '')).upper():
        return True
    return all('DATASEC' in hdu.header and 'DETSEC' in hdu.header
               for hdu in hdus)


def read_fits_pixels(path, instrume=None):
    """
    (picture, window) of a FITS file: a float32 array, 2D or 1D, and the
    data_window of its pixels, or None.
    """
    with fits.open(path, mode='readonly', checksum=False,
                   do_not_scale_image_data=True) as hdul:
        hdus = image_hdus(hdul)
        if not hdus:
            raise NoImage('no image data')
        if _is_amplifiers(hdul, hdus, instrume):
            values, window = assemble_amplifiers(hdus)
        else:
            values = _read_hdu(hdus[0])
            window = data_window(hdus[0].header, values.shape)
        return as_picture(np.array(values, dtype=np.float32)), window


# --------------------------------------------------------------------------
# Header-only legacy frames: the pixels are in the legacy archive
# --------------------------------------------------------------------------

def read_hdr_header(path):
    """The header of a '.hdr' file."""
    with open(path, 'rb') as stream:
        data = stream.read(MAX_HEADER_BLOCKS * BLOCK)
    header = fits.Header.fromstring(data.decode('latin-1'))
    if 'BITPIX' not in header:
        raise SourceError('not a FITS header')
    return header


@lru_cache(maxsize=512)
def _entries(folder):
    """((name, is_dir), ...) of a folder."""
    try:
        with os.scandir(folder) as listing:
            return tuple((entry.name, entry.is_dir()) for entry in listing)
    except (FileNotFoundError, NotADirectoryError):
        return ()


def _match(folder, wanted):
    """The files under `folder` whose unidecoded relative path is `wanted`."""
    found = []
    for name, is_dir in _entries(folder):
        plain = unidecode(name)
        if is_dir:
            if wanted.startswith(plain + '/'):
                found += _match(os.path.join(folder, name),
                                wanted[len(plain) + 1:])
        elif plain.rstrip() == wanted:
            found.append(os.path.join(folder, name))
    return found


def resolve_legacy(root, filename):
    """
    The legacy file of the FILENAME card, or None when there is not exactly
    one. The sync wrote the card through unidecode (accents removed), so the
    name on disk can differ.
    """
    filename = str(filename or '').rstrip()
    parts = filename.split('/')
    if not filename or filename.startswith('/') or '..' in parts:
        raise SourceError('FILENAME is not a relative path')
    direct = os.path.join(root, filename)
    if os.path.isfile(direct):
        return direct
    found = _match(root, filename)
    return found[0] if len(found) == 1 else None


@contextlib.contextmanager
def _open_source(path):
    """The decompressed stream of a legacy file, as the sync reads it."""
    with open(path, 'rb') as stream:
        magic = stream.read(3)
    if magic[:2] == b'\x1f\x8b':
        with gzip.open(path, 'rb') as stream:
            yield stream
    elif magic == b'BZh':
        with bz2.open(path, 'rb') as stream:
            yield stream
    elif magic[:2] == b'\x1f\x9d':
        process = subprocess.Popen(['gzip', '-dc', path],
                                   stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL)
        try:
            yield process.stdout
        finally:
            process.stdout.close()
            process.kill()
            process.wait()
    else:
        with open(path, 'rb') as stream:
            yield stream


def _read_exact(stream, size):
    """`size` bytes of `stream`, fewer only where it ends."""
    data = bytearray()
    while len(data) < size:
        try:
            chunk = stream.read(min(size - len(data), 1 << 22))
        except EOFError:  # truncated compressed stream
            break
        if not chunk:
            break
        data += chunk
    return data


def _skip_header(stream):
    """Read the source file's own header, up to the block with END."""
    for number in range(MAX_HEADER_BLOCKS):
        block = _read_exact(stream, BLOCK)
        if number == 0 and not block.startswith(b'SIMPLE'):
            break
        if len(block) < BLOCK:
            break
        if any(block[i:i + 8] == b'END     ' for i in range(0, BLOCK, 80)):
            return
    raise SourceError('source is not a FITS file')


def data_sum(data):
    """The FITS DATASUM of a data unit (without its padding)."""
    data = memoryview(data)
    whole = len(data) - len(data) % 4
    total = int(np.frombuffer(data[:whole], '>u4').sum(dtype=np.uint64))
    if whole < len(data):
        total += int.from_bytes(bytes(data[whole:]).ljust(4, b'\0'), 'big')
    while total >> 32:
        total = (total & 0xFFFFFFFF) + (total >> 32)
    return total


def read_legacy_pixels(header, source):
    """
    (picture, window), as read_fits_pixels, of the legacy file `source`,
    described by the `.hdr` header: its data unit is read behind its own
    header, checked against DATASUM.
    """
    naxis = int(header.get('NAXIS', 0))
    dims = [int(header[f'NAXIS{i}']) for i in range(1, naxis + 1)]
    if naxis < 1 or min(dims) < 1:
        raise NoImage('no image data')
    bitpix = int(header['BITPIX'])
    types = {8: 'u1', 16: '>i2', 32: '>i4', 64: '>i8', -32: '>f4', -64: '>f8'}
    if bitpix not in types:
        raise SourceError(f'BITPIX {bitpix}')
    size = abs(bitpix) // 8 * math.prod(dims)
    if size > MAX_DATA_BYTES:
        raise SourceError(f'data unit of {size} bytes is too large')
    with _open_source(source) as stream:
        _skip_header(stream)
        data = _read_exact(stream, size)
    if len(data) < size:
        raise SourceError(
            f'source data truncated: {len(data)} of {size} bytes')
    wanted = str(header.get('DATASUM', '')).strip()
    if wanted and wanted != str(data_sum(data)):
        raise SourceError('source differs from header (DATASUM)')
    values = np.frombuffer(data, types[bitpix]).reshape(dims[::-1])
    values = values[plane_index(values.shape)]
    values = to_float(values, _number(header, 'BSCALE', 1),
                      _number(header, 'BZERO', 0),
                      _number(header, 'BLANK', None))
    return as_picture(values), data_window(header, values.shape)


# --------------------------------------------------------------------------
# Pictures
# --------------------------------------------------------------------------

def output_size(width, height, target):
    """(width, height) with the long side `target`, never enlarged."""
    scale = min(1.0, target / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def block_reduce(values, factor):
    """Means of factor x factor blocks, NaN left out, partial at the edges."""
    height, width = values.shape
    starts = range(0, height, factor)
    edges = np.arange(0, width, factor)
    total = np.empty((len(starts), len(edges)))
    count = np.empty_like(total)
    for row, start in enumerate(starts):
        stripe = values[start:start + factor]
        finite = np.isfinite(stripe)
        total[row] = np.add.reduceat(
            np.where(finite, stripe, 0).sum(axis=0, dtype=np.float64), edges)
        count[row] = np.add.reduceat(finite.sum(axis=0), edges)
    with np.errstate(invalid='ignore', divide='ignore'):
        return (total / count).astype(np.float32)


def _box(values, size):
    image = Image.fromarray(np.ascontiguousarray(values, dtype=np.float32))
    return np.asarray(image.resize(size, Image.Resampling.BOX))


def shrink(values, size):
    """A 2D array brought down to `size` (width, height), NaN left out."""
    factor = max(values.shape) // max(size)
    if factor >= 2:
        values = block_reduce(values, factor)
    if values.shape == (size[1], size[0]):
        return values
    finite = np.isfinite(values)
    if finite.all():
        return _box(values, size)
    total = _box(np.where(finite, values, 0), size)
    weight = _box(finite, size)
    with np.errstate(invalid='ignore', divide='ignore'):
        return np.where(weight > 0, total / weight, np.nan).astype(np.float32)


def stretch_limits(values):
    """(black, white): the 5th and 95th percentiles of the finite pixels."""
    finite = values[np.isfinite(values)]
    if not finite.size:
        raise NoImage('all pixels are blank')
    black, white = (float(v) for v in np.percentile(finite, PERCENTILES))
    if not white > black:
        white = black + max(1.0, abs(black) * 1e-6)
    return black, white


def _low_lines(values, axis, noise):
    """
    Which columns (axis 0) or rows (axis 1) are low outliers by their median:
    none when there are too many of them to be overscan strips.
    """
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message='All-NaN slice',
                                category=RuntimeWarning)
        medians = np.nanmedian(values, axis=axis)
    finite = medians[np.isfinite(medians)]
    middle = np.median(finite)
    sigma = 1.4826 * np.median(np.abs(finite - middle))
    # NOTE: the medians of even columns differ by almost nothing, so their
    # sigma alone would leave out columns of a bias or dark frame.
    low = medians < middle - max(LOW_SIGMAS * sigma, LOW_NOISE * noise,
                                 MIN_STEP)
    if low.sum() >= MAX_LOW_FRACTION * low.size:
        low[:] = False
    return low


def limit_pixels(values, window, shape):
    """
    The pixels of the preview-size image that set black and white. `window` is
    the data_window of the frame of `shape`; without it the low columns and
    rows (overscan and prescan strips) are left out. All stay in the picture.
    """
    if window is not None:
        height, width = values.shape
        y0, y1, x0, x1 = window
        # Only the pixels wholly inside the section.
        inside = values[math.ceil(y0 * height / shape[0]):
                        y1 * height // shape[0],
                        math.ceil(x0 * width / shape[1]):
                        x1 * width // shape[1]]
        return inside if np.isfinite(inside).any() else values
    finite = values[np.isfinite(values)]
    noise = 1.4826 * np.median(np.abs(finite - np.median(finite)))
    columns = _low_lines(values, 0, noise)
    rows = _low_lines(values, 1, noise)
    if not columns.any() and not rows.any():
        return values
    kept = values[np.ix_(~rows, ~columns)]
    return kept if np.isfinite(kept).any() else values


def stretch(values, black, white):
    """8-bit grey, linear from `black` to `white`, blank pixels black."""
    scaled = (values.astype(np.float64) - black) / (white - black)
    scaled = np.where(np.isfinite(scaled), np.clip(scaled, 0, 1), 0)
    return (scaled * 255 + 0.5).astype(np.uint8)


def render_spectrum(values, size):
    """
    A line plot of a 1D array: in every column the range of its pixels, white
    on black, joined to the column before. Returns (image, low, high).
    """
    width, height = size
    finite = values[np.isfinite(values)]
    if not finite.size:
        raise NoImage('all pixels are blank')
    low, high = float(finite.min()), float(finite.max())
    bottom, top = (low, high) if high > low else (low - 0.5, high + 0.5)
    canvas = np.zeros((height, width), np.uint8)
    previous = None
    for column in range(width):
        start = column * len(values) // width
        stop = max((column + 1) * len(values) // width, start + 1)
        part = values[start:stop]
        part = part[np.isfinite(part)]
        if not part.size:
            previous = None
            continue
        rows = (np.array([part.min(), part.max()], np.float64) - bottom)
        first, last = np.rint(rows / (top - bottom) * (height - 1)).astype(int)
        draw_first, draw_last = first, last
        if previous:
            draw_first = min(first, previous[1])
            draw_last = max(last, previous[0])
        canvas[draw_first:draw_last + 1, column] = 255
        previous = (first, last)
    return canvas[::-1], low, high


def render(values, window=None):
    """
    (preview, thumbnail, black, white) of a picture, the images as uint8 with
    FITS row 1 at the bottom.
    """
    if values.ndim == 1:
        preview, black, white = render_spectrum(values, SPECTRUM_PREVIEW)
        thumb = render_spectrum(values, SPECTRUM_THUMB)[0]
        return preview, thumb, black, white
    if values.ndim != 2:
        raise NoImage('no image data')
    height, width = values.shape
    if not np.isfinite(values).any():
        raise NoImage('all pixels are blank')
    # NOTE: the limits are those of the preview-size image, for both, also
    # when the preview is not written.
    large = shrink(values, output_size(width, height, PREVIEW_SIZE))
    black, white = stretch_limits(limit_pixels(large, window, values.shape))
    small = shrink(large, output_size(width, height, THUMB_SIZE))
    return (stretch(large, black, white)[::-1],
            stretch(small, black, white)[::-1], black, white)


def png_bytes(pixels):
    """An 8-bit grey PNG; the same pixels give the same bytes."""
    buffer = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(pixels)).save(
        buffer, 'PNG', compress_level=6)
    return buffer.getvalue()


# --------------------------------------------------------------------------
# Names and files
# --------------------------------------------------------------------------

_SUFFIX_RE = re.compile(r'\.(hdr|fz|gz|bz2|z|fits|fit|fts)$', re.IGNORECASE)


def stamp_paths(raw_path, telescop=None, date_obs=None):
    """
    (thumbnail, preview) paths of a frame, relative to the stamps root:
    <tel>/YYYY/YYYYMMDD/<name>_<hash of raw_path>_<kind>.png
    """
    tel = re.sub(r'[^a-z0-9]', '', str(telescop or '').lower()) or 'unknown'
    year, month, day = night_date(raw_path, date_obs)
    folder = (f'{tel}/unknown' if year is None
              else f'{tel}/{year:04d}/{year:04d}{month:02d}{day:02d}')
    stem = os.path.basename(raw_path)
    while _SUFFIX_RE.search(stem):
        stem = _SUFFIX_RE.sub('', stem)
    stem = re.sub(r'[^A-Za-z0-9._+-]', '_', unidecode(stem))
    stem = stem.lstrip('.')[:80] or 'frame'
    digest = hashlib.sha256(
        raw_path.encode('utf-8', 'surrogateescape')).hexdigest()[:12]
    base = f'{folder}/{stem}_{digest}'
    return f'{base}_thumb.png', f'{base}_preview.png'


def write_atomic(root, relative, data):
    """Write `data` to root/relative through a temporary file next to it."""
    target = os.path.join(root, relative)
    folder = os.path.dirname(target)
    temporary = None
    try:
        # NOTE: the root is never made here: with its share not mounted the
        # stamps would land on the disk below the mount point.
        if not os.path.isdir(root):
            raise FileNotFoundError(f'{root} is not a directory')
        os.makedirs(folder, exist_ok=True)
        handle, temporary = tempfile.mkstemp(
            dir=folder, prefix='.', suffix='.tmp')
        with os.fdopen(handle, 'wb') as stream:
            stream.write(data)
            # NOTE: mkstemp makes 0600; the web server must read the file.
            os.fchmod(stream.fileno(), 0o644)
        os.replace(temporary, target)
    except OSError as error:
        if temporary:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
        raise WriteError(f'cannot write {target}: {error}') from None


def under(path, root):
    """True when `path` is `root` or lies below it."""
    return path == root or path.startswith(root.rstrip('/') + '/')


def forbidden(path):
    return any(under(os.path.abspath(path), root) for root in FORBIDDEN_ROOTS)


# --------------------------------------------------------------------------
# One frame
# --------------------------------------------------------------------------

ROW_FIELDS = (
    'raw_path status error attempts thumb_path preview_path thumb_sha256 '
    'preview_sha256 thumb_width thumb_height preview_width preview_height '
    'black white recipe src_path src_size src_mtime').split()


def _reason(error):
    lines = str(error).strip().splitlines()
    return (lines[0] if lines else type(error).__name__)[:ERROR_LIMIT]


def _unchanged(previous, source, stat, job):
    """Whether the stamps of the previous row still stand for the source."""
    if (previous['status'] not in ('ok', 'no_image')
            or previous['recipe'] != job['recipe']
            or previous['src_path'] != source
            or previous['src_size'] != stat.st_size
            or previous['src_mtime'] is None
            or abs(previous['src_mtime'].timestamp() - stat.st_mtime) > 1e-3):
        return False
    return all(os.path.exists(os.path.join(job['stamps_root'], path))
               for path in (previous['thumb_path'], previous['preview_path'])
               if path)


def make_stamp(job):
    """
    Make the stamps of one frame. `job` has raw_path, telescop, date_obs,
    instrume, stamps_root, legacy_root, recipe and `previous`, the columns of
    its stamp row or None. Returns the row to save, or {'action': 'relink'}
    when only raw_id is to be set again. Only a WriteError is raised.
    """
    raw_path = job['raw_path']
    previous = job.get('previous')
    row = dict.fromkeys(ROW_FIELDS)
    row.update(raw_path=raw_path, recipe=job['recipe'], attempts=1)
    if previous and previous['status'] == 'error':
        row['attempts'] = min(previous['attempts'] + 1, 32767)
    try:
        if forbidden(raw_path):
            raise SourceError('under a root that is never read')
        legacy = is_header_only(raw_path)
        if legacy:
            header = read_hdr_header(raw_path)
            source = resolve_legacy(job['legacy_root'], header.get('FILENAME'))
            if source is None:
                raise Missing('legacy source not found')
        else:
            source = raw_path
        stat = os.stat(source)
        if (previous and previous['raw_id'] is None
                and _unchanged(previous, source, stat, job)):
            return {'action': 'relink', 'raw_path': raw_path}
        row.update(src_path=source, src_size=stat.st_size,
                   src_mtime=datetime.fromtimestamp(stat.st_mtime,
                                                    timezone.utc))
        values, window = (
            read_legacy_pixels(header, source) if legacy
            else read_fits_pixels(source, job.get('instrume')))
        preview, thumb, black, white = render(values, window)
        paths = stamp_paths(raw_path, job.get('telescop'), job.get('date_obs'))
        pictures = [('thumb', paths[0], thumb)]
        # NOTE: legacy frames get the thumbnail only, for now.
        if not legacy:
            pictures.append(('preview', paths[1], preview))
        for kind, relative, pixels in pictures:
            data = png_bytes(pixels)
            write_atomic(job['stamps_root'], relative, data)
            row.update({f'{kind}_path': relative,
                        f'{kind}_sha256': hashlib.sha256(data).hexdigest(),
                        f'{kind}_width': pixels.shape[1],
                        f'{kind}_height': pixels.shape[0]})
        row.update(status='ok', black=black, white=white)
    except WriteError:
        raise
    except NoImage as error:
        row.update(status='no_image', error=_reason(error))
    except (Missing, FileNotFoundError) as error:
        row.update(status='missing', error=_reason(error))
    except Exception as error:  # one bad frame must not stop the run
        # NOTE: astropy and gzip also raise OSError, without errno, for bad
        # contents: those are not tried again.
        io_error = isinstance(error, OSError) and error.errno is not None
        reason = f'{type(error).__name__}: {_reason(error)}'[:ERROR_LIMIT]
        if isinstance(error, SourceError):
            reason = _reason(error)
        prefix = IO_PREFIX if io_error else ''
        row.update(status='error', error=prefix + reason)
    return row


# --------------------------------------------------------------------------
# Settings and reachability
# --------------------------------------------------------------------------

def _expand(value):
    """`value` with its variables, or None when one is unset or empty."""
    value = os.path.expandvars(value or '')
    return None if not value or '$' in value else value


def raw_roots(config):
    """Every raw root of the config, the legacy archive included."""
    roots = [s['directory'] for s in resolve_sources(config).values()]
    for _, own in iter_instrument_directories(config):
        roots.extend(own)
    for entry in config.get('sweep_roots') or []:
        if _expand(entry):
            roots.append(os.path.join(config.get('data_root', ''),
                                      _expand(entry)))
    legacy = _expand((config.get('stamps') or {})
                     .get('legacy_archive_directory'))
    if legacy:
        roots.append(legacy)
    roots += FORBIDDEN_ROOTS
    return list(dict.fromkeys(
        os.path.abspath(r) for r in roots if '$' not in r))


def root_refusal(root, roots):
    """Why the stamps may not go into `root`, or None."""
    if not root:
        return f'{STAMPS_VARIABLE} is not set (see credentials/env.sh)'
    if not os.path.isabs(root):
        return f'{STAMPS_VARIABLE} is not an absolute path'
    root = os.path.normpath(root)
    for raw in roots:
        if under(root, raw):
            return f'the stamps root {root} lies inside the raw root {raw}'
        if under(raw, root):
            return f'the stamps root {root} holds the raw root {raw}'
    return None


_PROBE = ('import os, sys\n'
          'with os.scandir(sys.argv[1]) as entries:\n'
          '    empty = next(entries, None) is None\n'
          'sys.exit(1 if empty and sys.argv[2] == "1" else 0)\n')


def reachable(folder, need_entries=True, timeout=PROBE_TIMEOUT):
    """
    True when the directory answers within `timeout` seconds, and with
    `need_entries` is not empty (an empty mount point is a share that is not
    mounted). Asked in a subprocess: a dead hard NFS mount never returns.
    """
    process = subprocess.Popen(
        [sys.executable, '-I', '-c', _PROBE, folder,
         '1' if need_entries else '0'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return process.wait(timeout) == 0
    except subprocess.TimeoutExpired:
        process.kill()
        # NOTE: not waited for for ever: it may be stuck in the kernel.
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(1)
        return False


def check_stamps_root(config, must_exist=True):
    """The stamps root, or Refused."""
    settings = config.get('stamps') or {}
    root = _expand(settings.get('directory'))
    roots = raw_roots(config)
    why = root_refusal(root, roots)
    if why:
        raise Refused(why)
    root = os.path.normpath(root)
    if not reachable(root, need_entries=False):
        if must_exist:
            raise Refused(f'the stamps root {root} is not a reachable '
                          'directory: create it first')
        return root
    # NOTE: a symbolic link can hide that the root is inside a raw tree. The
    # raw roots are not resolved: that would touch mounts that may hang.
    why = root_refusal(os.path.realpath(root), roots)
    if why:
        raise Refused(why)
    return root


def legacy_root(config):
    """The legacy archive, or None."""
    root = _expand((config.get('stamps') or {})
                   .get('legacy_archive_directory'))
    if root and forbidden(root):
        raise Refused(f'the legacy archive {root} is never read')
    return root


def frame_root(raw_path, points):
    """
    The directory to probe before reading `raw_path`: its deepest mount point,
    else its first three components. The third is the share folder of a mount
    that is not listed (a commented-out fstab line, as
    /mnt/sparc4/win_sparc4acs2 while the peak is off): empty, it reads as not
    reachable, and its frames are left for later instead of being marked
    missing. not_archived._mount_root keeps two components for its own use.
    """
    root = _mount_root(raw_path, points)
    if root in points:
        return root
    parents = Path(os.path.abspath(str(raw_path))).parents
    return str(parents[max(len(parents) - 4, 0)])


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------

def create_table(engine, schema):
    """
    Create raw_stamp in `schema` if missing, with no access for the web roles.
    Returns the exit status.
    """
    stamps = build_stamps(schema)
    with engine.begin() as conn:
        inspector = inspect(conn)
        if not inspector.has_table('primary_table', schema=schema):
            print(f'Refused: {schema}.primary_table does not exist.')
            return 2
        if inspector.has_table('raw_stamp', schema=schema):
            have = {c['name'] for c
                    in inspector.get_columns('raw_stamp', schema=schema)}
            lacking = [c.name for c in stamps.raw_stamp.columns
                       if c.name not in have]
            if lacking:
                print(f'Refused: {schema}.raw_stamp lacks '
                      f'{", ".join(lacking)}. Nothing was changed.')
                return 2
        stamps.metadata.create_all(conn)
        roles = sorted(conn.execute(
            text('SELECT rolname FROM pg_roles WHERE rolname = ANY(:roles)'),
            {'roles': list(NO_ACCESS_ROLES)}).scalars().all())
        for role in roles:
            conn.execute(text(
                f'REVOKE ALL ON TABLE {schema}.raw_stamp FROM {role}'))
    print(f'{schema}.raw_stamp is ready; no access for: '
          f'{", ".join(roles) or "(no web role exists)"}.')
    return 0


def _selection(schema, lane, mode, excluded, only, ids=None):
    """(FROM ... WHERE ..., parameters) of the frames to stamp."""
    params = {'recipe': RECIPE, 'io': IO_PREFIX, 'attempts': MAX_ATTEMPTS}
    conditions = [f"right(lower(p.raw_path), 4) "
                  f"{'=' if lane == 'legacy' else '<>'} '.hdr'"]
    if mode == 'remake':
        conditions.append('s.recipe < :recipe AND s.made_at < :start')
    else:
        wanted = [
            's.raw_path IS NULL',
            's.raw_id IS NULL',
            "s.status = 'error' AND starts_with(s.error, :io) "
            'AND s.attempts < :attempts AND s.made_at < :start',
        ]
        if mode == 'retry':
            wanted.append("s.status IN ('error', 'missing') "
                          'AND s.made_at < :start')
        conditions.append(' OR '.join(f'({w})' for w in wanted))
    for number, prefix in enumerate(excluded):
        conditions.append(f'NOT starts_with(p.raw_path, :x{number})')
        params[f'x{number}'] = prefix
    if only:
        conditions.append(' OR '.join(
            f'starts_with(p.raw_path, :r{number})'
            for number in range(len(only))))
        params.update({f'r{number}': prefix
                       for number, prefix in enumerate(only)})
    if ids:
        sign, value = ids
        conditions.append(f'p.id {sign} :id')
        params['id'] = value
    where = ' AND '.join(f'({c})' for c in conditions)
    return (f'FROM {schema}.primary_table p LEFT JOIN {schema}.raw_stamp s '
            f'ON s.raw_path = p.raw_path WHERE {where}'), params


def pending(conn, schema, lane, mode, excluded, only, start, limit, ids=None):
    """
    The next `limit` frames to stamp, newest first. `ids` is ('<', id) or
    ('>', id), to look on one side of an id only.
    """
    rest, params = _selection(schema, lane, mode, excluded, only, ids)
    columns = ', '.join(f's.{name}' for name in (
        'raw_id status attempts recipe src_path src_size src_mtime '
        'thumb_path preview_path').split())
    return conn.execute(text(
        'SELECT p.id, p.raw_path, p."INSTRUME" AS instrume, '
        'p."TELESCOP" AS telescop, p."DATE-OBS" AS date_obs, '
        f's.raw_path AS stamped, {columns} {rest} '
        'ORDER BY p.id DESC LIMIT :limit'),
        {**params, 'start': start, 'limit': limit}).mappings().all()


def count_pending(conn, schema, lane, mode, excluded, only, start):
    """{telescope: frames to stamp}."""
    rest, params = _selection(schema, lane, mode, excluded, only)
    return dict(conn.execute(text(
        f'SELECT p."TELESCOP", count(*) {rest} GROUP BY 1 ORDER BY 1'),
        {**params, 'start': start}).all())


def save(engine, stamps, rows):
    """Write the results of one batch in one transaction."""
    table, primary = stamps.raw_stamp, stamps.primary
    with engine.begin() as conn:
        for row in rows:
            current = select(primary.c.id).where(
                primary.c.raw_path == row['raw_path']).scalar_subquery()
            if row.get('action') == 'relink':
                conn.execute(update(table)
                             .where(table.c.raw_path == row['raw_path'])
                             .values(raw_id=current))
                continue
            statement = insert(table).values(
                **row, raw_id=current, made_at=func.now())
            conn.execute(statement.on_conflict_do_update(
                index_elements=['raw_path'],
                set_={column.name: statement.excluded[column.name]
                      for column in table.columns
                      if column.name != 'raw_path'}))


@contextlib.contextmanager
def lane_lock(engine, schema, lane):
    """Yields True when this process holds the lock of the lane."""
    key = {'name': 'lnapgdb-stamps', 'lane': f'{schema}:{lane}'}
    with engine.connect() as conn:
        conn = conn.execution_options(isolation_level='AUTOCOMMIT')
        held = conn.execute(text(
            'SELECT pg_try_advisory_lock(hashtext(:name), hashtext(:lane))'),
            key).scalar()
        try:
            yield bool(held)
        finally:
            if held:
                conn.execute(text(
                    'SELECT pg_advisory_unlock(hashtext(:name), '
                    'hashtext(:lane))'), key)


# --------------------------------------------------------------------------
# The worker
# --------------------------------------------------------------------------

class Workers:
    """make_stamp over a batch, in `nprocs` processes."""

    def __init__(self, nprocs):
        self.nprocs = nprocs
        self.pool = None

    def _new(self, nprocs):
        # NOTE: forkserver: the children must not inherit the database sockets.
        return ProcessPoolExecutor(
            nprocs, mp_context=multiprocessing.get_context('forkserver'))

    def map(self, jobs):
        if self.nprocs <= 1:
            return [make_stamp(job) for job in jobs]
        if self.pool is None:
            self.pool = self._new(self.nprocs)
        try:
            return list(self.pool.map(make_stamp, jobs))
        except BrokenProcessPool:
            # A worker was killed (memory): one frame at a time finds it.
            self.close()
            return [self._alone(job) for job in jobs]

    def _alone(self, job):
        with self._new(1) as pool:
            try:
                return pool.submit(make_stamp, job).result()
            except BrokenProcessPool:
                row = dict.fromkeys(ROW_FIELDS)
                row.update(raw_path=job['raw_path'], recipe=job['recipe'],
                           status='error', attempts=1,
                           error='the worker process died (memory?)')
                return row

    def close(self):
        if self.pool is not None:
            self.pool.shutdown(cancel_futures=True)
            self.pool = None


def _job(row, stamps_root, legacy):
    previous = None
    if row['stamped'] is not None:
        previous = {name: row[name] for name in (
            'raw_id status attempts recipe src_path src_size src_mtime '
            'thumb_path preview_path').split()}
    return {'raw_path': row['raw_path'], 'instrume': row['instrume'],
            'telescop': row['telescop'], 'date_obs': row['date_obs'],
            'stamps_root': stamps_root, 'legacy_root': legacy,
            'recipe': RECIPE, 'previous': previous}


def _root_failed(result):
    """Whether the result can be the doing of a root that went away."""
    return (result.get('status') == 'missing'
            or str(result.get('error') or '').startswith(IO_PREFIX))


def run_lane(engine, schema, lane, mode, stamps_root, legacy, workers,
             only=(), limit=None):
    """
    Stamp the frames of one lane, batch by batch, newest first. Returns a
    Counter of the outcomes. The caller holds the lane lock.
    """
    stamps = build_stamps(schema)
    totals = Counter()
    excluded = [root + '/' for root in FORBIDDEN_ROOTS]
    points = _mount_points()
    with engine.connect() as conn:
        start = conn.execute(select(func.now())).scalar()
    done, last = 0, None
    # NOTE: the newest id of the first batch and the oldest one done. Looking
    # outside them only, a long run does not walk again over what it has done;
    # the frames inserted meanwhile are still taken first.
    newest = oldest = None
    while limit is None or done < limit:
        size = BATCH if limit is None else min(BATCH, limit - done)
        query = (schema, lane, mode, excluded, only, start, size)
        with engine.connect() as conn:
            if newest is None:
                rows = pending(conn, *query)
            else:
                rows = (pending(conn, *query, ids=('>', newest))
                        or pending(conn, *query, ids=('<', oldest)))
        batch = [row['raw_path'] for row in rows]
        if not rows:
            break
        if batch == last:
            print(f'{lane}: the same frames came back; stopping.')
            break

        if lane == 'legacy' and not reachable(legacy):
            print(f'{lane}: skipped, the legacy archive {legacy} is not '
                  'reachable', flush=True)
            break
        roots = {row['raw_path']: frame_root(row['raw_path'], points)
                 for row in rows}
        gone = {root for root in set(roots.values()) if not reachable(root)}
        if gone:
            for root in sorted(gone):
                print(f'{lane}: {root} is not reachable; its frames are left '
                      'for later', flush=True)
                excluded.append(root.rstrip('/') + '/')
            rows = [row for row in rows if roots[row['raw_path']] not in gone]
            if not rows:
                continue
        last = batch
        if newest is None:
            newest = oldest = rows[0]['id']
        oldest = min(oldest, rows[-1]['id'])

        results = workers.map([_job(row, stamps_root, legacy) for row in rows])

        # A root that went away during the batch must leave no row behind.
        failed = {roots[r['raw_path']] for r in results if _root_failed(r)}
        gone = {root for root in failed if not reachable(root)}
        if (lane == 'legacy' and any(map(_root_failed, results))
                and not reachable(legacy)):
            gone = set(roots.values())
        if gone:
            print(f'{lane}: a root stopped answering; the frames that failed '
                  'on it are left for later', flush=True)
            results = [
                r for r in results
                if not (_root_failed(r) and roots[r['raw_path']] in gone)]
        save(engine, stamps, results)
        done += len(rows)
        batch_counts = Counter(r.get('status') or 'relinked' for r in results)
        totals += batch_counts
        print(f'{lane}: {done} frame(s), batch: '
              f'{_counts(batch_counts)}', flush=True)
        if gone and lane == 'legacy':
            break
        excluded += [root.rstrip('/') + '/' for root in sorted(gone)]
    return totals


def _counts(counter):
    return ', '.join(f'{n} {name}' for name, n in sorted(counter.items())) \
        or 'nothing'


def work(engine, schema, config, args):
    """--run, --backfill and --remake-older-recipe; the exit status."""
    mode = ('remake' if args.remake_older_recipe
            else 'retry' if args.retry_errors else 'new')
    stamps_root = check_stamps_root(config, must_exist=not args.dry_run)
    legacy = legacy_root(config)
    lanes = [args.lane] if args.lane else list(LANES)
    if not legacy and 'legacy' in lanes:
        if args.lane:
            raise Refused('the legacy archive is not set '
                          '(LEGACY_ARCHIVE_PATH in credentials/env.sh)')
        if not args.dry_run:
            print('legacy: skipped, LEGACY_ARCHIVE_PATH is not set')
            lanes.remove('legacy')
    only = [os.path.abspath(root).rstrip('/') + '/'
            for root in args.root or []]

    if not inspect(engine).has_table('raw_stamp', schema=schema):
        raise Refused(f'{schema}.raw_stamp does not exist: run '
                      f'lnapgdb-stamps --create-table -s {schema}')
    if args.dry_run:
        with engine.connect() as conn:
            start = conn.execute(select(func.now())).scalar()
            for lane in lanes:
                counts = count_pending(
                    conn, schema, lane, mode,
                    [root + '/' for root in FORBIDDEN_ROOTS], only, start)
                each = ', '.join(f'{tel}: {n}' for tel, n in counts.items())
                print(f'{lane}: {sum(counts.values())} frame(s) to stamp'
                      f'{f" ({each})" if each else ""}')
        print('Dry run: nothing was written.')
        return 0

    workers = Workers(args.nprocs)
    left = args.limit
    try:
        for lane in lanes:
            if left is not None and left <= 0:
                break
            with lane_lock(engine, schema, lane) as held:
                if not held:
                    print(f'{lane}: another run holds the lock; skipped.')
                    continue
                totals = run_lane(engine, schema, lane, mode, stamps_root,
                                  legacy, workers, only, left)
            if left is not None:
                left -= sum(totals.values())
            print(f'{lane}: done, {_counts(totals)}.', flush=True)
    finally:
        workers.close()
    return 0


def show_status(engine, schema):
    """--status: the rows by status, and the latest errors."""
    table = build_stamps(schema).raw_stamp
    with engine.connect() as conn:
        for status, count in conn.execute(
                select(table.c.status, func.count())
                .group_by(table.c.status).order_by(table.c.status)):
            print(f'{status}: {count}')
        for path, error in conn.execute(
                select(table.c.raw_path, table.c.error)
                .where(table.c.status == 'error')
                .order_by(table.c.made_at.desc()).limit(10)):
            print(f'  {path}: {error}')
    return 0


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def _positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError('must be 1 or more')
    return number


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description='PNG stamps of the raw frames.')
    command = parser.add_mutually_exclusive_group(required=True)
    command.add_argument('--create-table', action='store_true',
                         help='Create the raw_stamp table')
    command.add_argument('--run', action='store_true',
                         help='Stamp the frames that have no stamps')
    command.add_argument('--backfill', action='store_true',
                         help='As --run, with no limit')
    command.add_argument('--remake-older-recipe', action='store_true',
                         help='Make again the stamps of an older recipe')
    command.add_argument('--status', action='store_true',
                         help='Count the rows by status')
    parser.add_argument('--schema', '-s',
                        help='Database schema (default: db_schema of the '
                             'config file)')
    parser.add_argument('--config', default='config.json',
                        help='Configuration file in config/')
    parser.add_argument('--lane', choices=LANES,
                        help='live (all but .hdr) or legacy (.hdr); '
                             'default: both')
    parser.add_argument('--limit', type=_positive,
                        help='Stop after this many frames')
    parser.add_argument('--root', nargs='+', action='extend',
                        help='Only the frames below these directories')
    parser.add_argument('--nprocs', type=_positive, default=2,
                        help='Worker processes (default: 2)')
    parser.add_argument('--retry-errors', action='store_true',
                        help="Also try the 'error' and 'missing' rows again")
    parser.add_argument('--dry-run', action='store_true',
                        help='Only count what there is to do')
    args = parser.parse_args(argv)
    if args.backfill and args.limit:
        parser.error('--backfill takes no --limit')
    if args.dry_run and (args.create_table or args.status):
        parser.error('--dry-run is for --run, --backfill and '
                     '--remake-older-recipe')
    return args


def main(argv=None):
    ensure_not_root()
    args = parse_args(argv)
    try:
        with open(REPO_ROOT / 'config' / args.config) as f:
            config = json.load(f)
    except (OSError, ValueError) as error:
        print(f'Cannot read the config file: {type(error).__name__}')
        return 2
    schema = args.schema or config.get('db_schema') or ''
    allowed = (config.get('stamps') or {}).get('schemas', DEFAULT_SCHEMAS)
    if not re.fullmatch(r'[A-Za-z_]\w*', schema) or schema not in allowed:
        print(f'Schema {schema!r} is not allowed; "stamps.schemas" allows: '
              f'{", ".join(allowed) or "none"}')
        return 2

    engine = None
    try:
        engine = make_engine()
        if args.create_table:
            return create_table(engine, schema)
        if args.status:
            return show_status(engine, schema)
        return work(engine, schema, config, args)
    except Refused as error:
        print(f'Refused: {error}')
        return 2
    except WriteError as error:
        print(f'Stopped: {error}')
        return 1
    except SQLAlchemyError as error:
        # NOTE: the type only: the message can name the server and the user.
        print(f'Database operation failed: {type(error).__name__}')
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == '__main__':
    sys.exit(main())

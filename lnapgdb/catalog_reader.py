#!/usr/bin/env python3
"""
The source catalogue (<raw stem>_cat.fits) of the processed data loader:
its header cards, field centre and sources, and the CSV that COPY takes
(robo43 contract section 5; docs/DESIGN-processed-loader.md, sections 3, 6).

No database here. Only the stored columns are read, so the derivable
magnitudes and errors are left out. NaN, infinity, a value the column cannot
hold and a GAIA_SOURCE_ID of -1 become NULL (an empty CSV field).
"""

import warnings
from dataclasses import dataclass, field

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from sqlalchemy.types import REAL, BigInteger, Integer, SmallInteger

try:
    from .processed_model import build_processed
except ImportError:
    # NOTE: load_processed.py run as a file has put the repo root on sys.path.
    from lnapgdb.processed_model import build_processed

CATALOG_HDU = 'CATALOG'
NUMBER = 'NUMBER'
# Without these a catalogue is a bad file.
REQUIRED = (NUMBER, 'RA_deg', 'DEC_deg')
# NOTE: filled by the loader, not by the file.
LOADER_COLUMNS = ('cat_uuid', 'night', 'frame_id')
# The sources formatted at a time, which bounds the strings held in memory.
CHUNK_ROWS = 20000

_TABLE = build_processed('any').processed_source
# The columns a catalogue gives, in the order of the CSV: NUMBER first.
CSV_COLUMNS = ('number', *(column.name for column in _TABLE.columns
                           if column.name not in (*LOADER_COLUMNS, 'number')))


class CatalogError(Exception):
    """The catalogue lacks what every catalogue must have."""


@dataclass
class CatalogData:
    """What the loader keeps of one catalogue."""
    cards: dict
    n_rows: int
    ra_cen: float = None
    dec_cen: float = None
    # The stored columns the file lacks (or cannot give as numbers).
    missing: list = field(default_factory=list)
    # {column: (values, null mask, format)}, until spool() or drop().
    columns: dict = None
    # The CSV file of the sources, without the loader's columns.
    csv: object = None

    def drop(self):
        self.columns = None

    def spool(self, path):
        """Write the sources to `path`, a chunk at a time, and drop them."""
        with open(path, 'wb') as f:
            for start in range(0, self.n_rows, CHUNK_ROWS):
                part = slice(start, min(start + CHUNK_ROWS, self.n_rows))
                fields = [csv_fields(self.columns.get(name), part)
                          for name in CSV_COLUMNS]
                lines = '\n'.join(map(','.join, zip(*fields)))
                f.write((lines + '\n').encode('ascii'))
        self.csv = path
        self.drop()


def csv_fields(column, part):
    """The CSV fields of `part` of a converted column; '' is NULL."""
    if column is None:
        return [''] * (part.stop - part.start)
    values, null, form = column
    out = list(map(form, values[part].tolist()))
    for i in np.flatnonzero(null[part]).tolist():
        out[i] = ''
    return out


def convert(array, type_):
    """
    (values, null mask, format) of a FITS column for a column of `type_`, in
    native byte order; None when the FITS column cannot give it.
    """
    array = np.asarray(array)
    kind = array.dtype.kind
    if array.ndim != 1 or kind not in 'iuf':
        return None
    if not isinstance(type_, Integer):
        single = isinstance(type_, REAL)
        with np.errstate(over='ignore', invalid='ignore'):
            values = array.astype(np.float32 if single else np.float64)
        # NOTE: 9 digits give a float4 back exactly.
        form = '%.9g'.__mod__ if single else float.__repr__
        return values, ~np.isfinite(values), form
    bits = (15 if isinstance(type_, SmallInteger)
            else 63 if isinstance(type_, BigInteger) else 31)
    null = np.zeros(array.shape, bool)
    if kind == 'f':
        null = ~np.isfinite(array)
        array = np.where(null, 0, array)
        null |= array != np.round(array)
        null |= (array < -2.0**bits) | (array >= 2.0**bits)
    else:
        limits = np.iinfo(array.dtype)
        if limits.min < -2**bits:
            null |= array < -2**bits
        if limits.max >= 2**bits:
            null |= array >= 2**bits
    return np.where(null, 0, array).astype(np.int64), null, '%d'.__mod__


def header_cards(header):
    """{keyword: value} of a header; COMMENT and HISTORY as lists."""
    cards = {}
    for card in header.cards:
        try:
            key, value = card.keyword, card.value
        except Exception:  # NOTE: astropy raises on a card it cannot parse
            continue
        if not key:
            continue
        if isinstance(value, fits.Undefined):
            value = None
        if key in ('COMMENT', 'HISTORY'):
            cards.setdefault(key, []).append(str(value))
        else:
            cards[key] = value
    return cards


def field_centre(header):
    """(ra, dec) in degrees of the image centre, from the WCS; or Nones."""
    try:
        nx, ny = header.get('IMNAXIS1'), header.get('IMNAXIS2')
        if not nx or not ny or 'CTYPE1' not in header:
            return None, None
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            wcs = WCS(header)
            if wcs.naxis != 2 or not wcs.has_celestial:
                return None, None
            lng, lat = wcs.wcs.lng, wcs.wcs.lat
            if not wcs.wcs.ctype[lng].startswith('RA'):
                return None, None
            world = wcs.all_pix2world([[(nx - 1) / 2, (ny - 1) / 2]], 0)[0]
        ra, dec = float(world[lng]), float(world[lat])
    except Exception:  # NOTE: a bad WCS does not reject a catalogue
        return None, None
    if not (np.isfinite(ra) and np.isfinite(dec)):
        return None, None
    return ra % 360.0, dec


def read_catalog(hdul):
    """
    The CatalogData of an open catalogue, its sources converted and copied.
    CatalogError when a required column is absent or unusable.
    """
    if CATALOG_HDU not in hdul:
        raise CatalogError(f'no {CATALOG_HDU} table')
    table = hdul[CATALOG_HDU].data
    names = set() if table is None else set(table.columns.names)
    absent = [name for name in REQUIRED if name not in names]
    if absent:
        raise CatalogError(f'missing required column(s): {", ".join(absent)}')

    number = np.asarray(table[NUMBER])
    converted = convert(number, _TABLE.c.number.type)
    if number.dtype.kind not in 'iu' or converted is None or converted[1].any():
        raise CatalogError(f'{NUMBER} is not a 32-bit integer column')
    if np.unique(converted[0]).size != number.size:
        raise CatalogError(f'{NUMBER} has repeated values')

    columns, missing = {'number': converted}, []
    for name in CSV_COLUMNS[1:]:
        found = None
        if name in names:
            array = np.asarray(table[name])
            # NOTE: a float cannot hold a Gaia id.
            if name != 'GAIA_SOURCE_ID' or array.dtype.kind in 'iu':
                found = convert(array, _TABLE.c[name].type)
        if found is None:
            if name in REQUIRED:
                raise CatalogError(f'{name} is not a numeric column')
            missing.append(name)
            continue
        if name == 'GAIA_SOURCE_ID':
            values, null, form = found
            found = values, null | (values == -1), form
        columns[name] = found

    header = hdul[0].header
    ra, dec = field_centre(header)
    return CatalogData(header_cards(header), number.size, ra, dec, missing,
                       columns)

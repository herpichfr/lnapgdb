#!/usr/bin/env python3
"""
The polarimetry product (<object>_<filter>_<first raw stem>_pol.fits) of the
processed data loader: its primary header, the rows of POLFRAME and the CSV
that COPY takes for POLSRC, POLAPER and POLPOS (robo43 contract section 5b;
docs/DESIGN-processed-loader.md, section 3).

No database here. NaN, infinity and a value the column cannot hold become NULL
(an empty CSV field). A sequence has some thousands of rows (pairs x apertures
x frames), some 10^5 in a crowded field, so its columns are held in memory.
"""

from dataclasses import dataclass

import numpy as np
from sqlalchemy.types import Boolean, String

try:
    from .catalog_reader import (CatalogError, convert, csv_fields,
                                 header_cards)
    from .processed_model import build_processed
except ImportError:
    # NOTE: load_processed.py run as a file has put the repo root on sys.path.
    from lnapgdb.catalog_reader import (CatalogError, convert, csv_fields,
                                        header_cards)
    from lnapgdb.processed_model import build_processed

_TABLES = build_processed('any').tables
# NOTE: pair_id is the column `id` of the file.
FITS_NAMES = {'pair_id': 'id'}
FRAME_TABLE = 'POLFRAME'
# Table of the file: (database table, its key columns besides seq_id).
POL_TABLES = {
    'POLSRC': ('processed_polsrc', ('pair_id',)),
    'POLAPER': ('processed_polaper', ('pair_id', 'aper_px')),
    'POLPOS': ('processed_polpos', ('pair_id', 'aper_px', 'frame')),
}


def _names(table, *skip):
    """The columns of a database table, without those in `skip`."""
    return tuple(column.name for column in _TABLES[table].columns
                 if column.name not in skip)


# {table of the file: the columns its CSV gives, in order}
COPY_COLUMNS = {name: _names(table, 'seq_id')
                for name, (table, _) in POL_TABLES.items()}
# NOTE: frame is the row number; seq_id and raw_id are filled by the loader.
FRAME_COLUMNS = _names('processed_polframe', 'seq_id', 'frame', 'raw_id')


class PolError(CatalogError):
    """The product lacks what every sequence product must have."""


@dataclass
class PolData:
    """What the loader keeps of one sequence product."""
    cards: dict
    # The rows of POLFRAME, as the columns of processed_polframe.
    frames: list
    # {table of the file: {column: (values, null mask, format)}}
    columns: dict
    # {table of the file: number of rows}, POLFRAME included.
    counts: dict
    # The stored columns the file lacks, as TABLE.column.
    missing: list

    def csv(self, name):
        """The CSV of one of POL_TABLES, without seq_id."""
        rows = self.counts[name]
        if not rows:
            return b''
        fields = [csv_fields(self.columns[name].get(column), slice(0, rows))
                  for column in COPY_COLUMNS[name]]
        lines = '\n'.join(map(','.join, zip(*fields)))
        return (lines + '\n').encode('ascii')


def _logical(value):
    return 't' if value else 'f'


def _convert(array, type_):
    """catalog_reader.convert, which takes logical columns too."""
    if not isinstance(type_, Boolean):
        return convert(array, type_)
    array = np.asarray(array)
    if array.ndim != 1 or array.dtype.kind != 'b':
        return None
    return array, np.zeros(array.shape, bool), _logical


def _rows_of(hdu):
    """(data, column names, number of rows) of a table HDU."""
    data = hdu.data
    return data, set(hdu.columns.names), 0 if data is None else len(data)


def _read_table(hdu, name, missing):
    """({column: converted}, rows) of one of POL_TABLES."""
    table, keys = POL_TABLES[name]
    data, present, rows = _rows_of(hdu)
    found = {}
    for column in COPY_COLUMNS[name]:
        fits_name = FITS_NAMES.get(column, column)
        converted = None
        if fits_name in present:
            converted = _convert(data[fits_name],
                                 _TABLES[table].c[column].type)
        if converted is not None:
            found[column] = converted
        elif column in keys:
            raise PolError(f'{name} has no usable column {fits_name}')
        else:
            missing.append(f'{name}.{fits_name}')
    listed = ', '.join(FITS_NAMES.get(key, key) for key in keys)
    if any(found[key][1].any() for key in keys):
        raise PolError(f'{name}: empty values in {listed}')
    # NOTE: a repeated key would fail the COPY and with it the whole night.
    if len(set(zip(*(found[key][0].tolist() for key in keys)))) != rows:
        raise PolError(f'{name}: repeated rows of {listed}')
    return found, rows


def _frame_values(array, type_):
    """The Python values of a POLFRAME column, or None when it is unusable."""
    if isinstance(type_, String):
        if array.dtype.kind not in 'SU':
            return None
        return [str(value).replace('\x00', '').strip() or None
                for value in array]
    converted = _convert(array, type_)
    if converted is None:
        return None
    values, null, _ = converted
    return [None if absent else value
            for value, absent in zip(values.tolist(), null.tolist())]


def _read_frames(hdu, missing):
    """The rows of POLFRAME; `frame` is the 0-based row number."""
    data, present, rows = _rows_of(hdu)
    columns = {}
    for name in FRAME_COLUMNS:
        values = None
        if name in present:
            values = _frame_values(data[name],
                                   _TABLES['processed_polframe'].c[name].type)
        if values is None:
            missing.append(f'{FRAME_TABLE}.{name}')
            values = [None] * rows
        columns[name] = values
    return [{'frame': i, **{name: columns[name][i] for name in FRAME_COLUMNS}}
            for i in range(rows)]


def read_pol(hdul):
    """
    The PolData of an open sequence product, its rows converted and copied.
    PolError when a table or a key column is absent or unusable.
    """
    absent = [name for name in (*POL_TABLES, FRAME_TABLE) if name not in hdul]
    if absent:
        raise PolError(f'no {", ".join(absent)} table')
    missing, columns, counts = [], {}, {}
    for name in POL_TABLES:
        columns[name], counts[name] = _read_table(hdul[name], name, missing)
    frames = _read_frames(hdul[FRAME_TABLE], missing)
    counts[FRAME_TABLE] = len(frames)
    return PolData(header_cards(hdul[0].header), frames, columns, counts,
                   missing)

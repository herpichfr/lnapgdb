"""
How lnapgdb recognises FITS files on disk and which header it reads from them,
for plain files, for fpack tile-compressed ones (.fits.fz, or a bare .fz) and
for header-only files (.hdr, the header of a legacy frame with no data unit).
"""

import contextlib
import os
import warnings

from astropy.io import fits
from astropy.utils.exceptions import AstropyUserWarning

FITS_EXTENSIONS = frozenset({'.fits', '.fit', '.fts'})
# NOTE: fpack appends this to the name of the file it compresses.
COMPRESSION_SUFFIX = '.fz'
# NOTE: a .hdr is the adapted header of a legacy frame, written as a bare
# header block (ending in END, no data unit) although NAXIS/NAXISn describe
# the original image. Its CHECKSUM/DATASUM describe the source frame (adapted
# header + original data, which is not in the file), not the .hdr itself.
HEADER_ONLY_SUFFIX = '.hdr'


def has_fits_extension(name, extensions=FITS_EXTENSIONS):
    """
    True when the file name `name` ends in one of `extensions` or in '.fz'
    (X.fits, X.fits.fz and a bare X.fz), in any case.
    """
    ext = os.path.splitext(name)[1].lower()
    return ext == COMPRESSION_SUFFIX or ext in extensions


def is_compressed_name(name):
    """True when the file name (str or Path) ends in '.fz', in any case."""
    return str(name).lower().endswith(COMPRESSION_SUFFIX)


def is_header_only(name):
    """True when the file name (str or Path) ends in '.hdr', in any case."""
    return str(name).lower().endswith(HEADER_ONLY_SUFFIX)


@contextlib.contextmanager
def open_header_only(path):
    """
    fits.open() of a header-only '.hdr' file without checksum verification,
    with the 'File may have been truncated' warning silenced (there is no
    data unit, by design).
    """
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message='File may have been truncated',
                                category=AstropyUserWarning)
        with fits.open(path, checksum=False) as hdul:
            yield hdul


def image_header(hdul):
    """
    The header describing the image of the open HDUList `hdul`.

    When HDU0 holds no image (no NAXIS1 > 0) and HDU1 is a tile-compressed
    image, this is the header of HDU1 as astropy shows it, i.e. that of the
    decompressed image: NAXIS*, BITPIX, CHECKSUM and DATASUM stand for the
    ZNAXIS*, ZBITPIX, ZHECKSUM and ZDATASUM cards of the table. Otherwise it
    is the header of HDU0. No pixel is read nor decompressed.

    EXTEND is a card of the primary header only, so the image header of a
    compressed file never has it: it is then taken from HDU0 (in a copy; the
    HDU is left alone).

    Multi-extension raw frames (e.g. SOAR/STELES) have an empty primary that
    carries all the keywords, followed by one plain ImageHDU per amplifier.
    When HDU1 is such an ImageHDU, the header returned is a copy of HDU0 in
    which NAXIS and every NAXISn are those of the first ImageHDU of hdul[1:]
    that has NAXIS >= 1 (the main data extension). Everything else, CHECKSUM,
    DATASUM and BITPIX included, stays as in HDU0. HDU0 is left alone. If no
    such extension exists, HDU0's header is returned. No pixel is read: only
    the headers are used.
    """
    header = hdul[0].header
    if header.get('NAXIS1', 0) > 0:
        return header
    try:
        hdu = hdul[1]
    except IndexError:
        return header
    if (isinstance(hdu, fits.ImageHDU)
            and not isinstance(hdu, fits.CompImageHDU)):
        return _main_extension_header(header, hdul)
    if not isinstance(hdu, fits.CompImageHDU):
        return header
    image = hdu.header
    if 'EXTEND' in header and 'EXTEND' not in image:
        image = image.copy()
        image['EXTEND'] = header['EXTEND']
    return image


def _main_extension_header(header, hdul):
    """
    Copy of the empty primary `header` with NAXIS and NAXISn taken from the
    first ImageHDU of hdul[1:] with NAXIS >= 1. `header` itself is not
    modified. Returns `header` when no such extension exists.
    """
    data = next((ext for ext in hdul[1:]
                 if isinstance(ext, fits.ImageHDU)
                 and not isinstance(ext, fits.CompImageHDU)
                 and ext.header.get('NAXIS', 0) >= 1), None)
    if data is None:
        return header
    naxis = data.header['NAXIS']
    image = header.copy()
    for key in [k for k in image
                if k.startswith('NAXIS') and k[5:].isdigit()]:
        del image[key]
    image['NAXIS'] = naxis
    for axis in reversed(range(1, naxis + 1)):
        image.insert('NAXIS', (f'NAXIS{axis}', data.header[f'NAXIS{axis}']),
                     after=True)
    return image


def read_image_header(path):
    """
    image_header() of the file `path`, without checksum verification. For a
    '.hdr' file the header is read with open_header_only(); other files are
    opened as before.
    """
    if is_header_only(path):
        with open_header_only(path) as hdul:
            return image_header(hdul)
    with fits.open(path) as hdul:
        return image_header(hdul)


# NOTE: FITS blocks are 2880 bytes of 36 cards of 80 characters.
FITS_BLOCK = 2880
FITS_CARD = 80
GZIP_MAGIC = b'\x1f\x8b'


def _read_header(f, start, size):
    """
    (cards, end) of the header whose first block is at `start`: `cards` maps
    each keyword to its card image up to END, `end` is the offset of the data
    unit. (None, short) when the file (of `size` bytes) ends inside a header
    block, `short` being the offset of that block.
    """
    cards = {}
    pos = start
    while True:
        if pos + FITS_BLOCK > size:
            return None, pos
        f.seek(pos)
        block = f.read(FITS_BLOCK)
        pos += FITS_BLOCK
        for i in range(0, FITS_BLOCK, FITS_CARD):
            card = block[i:i + FITS_CARD].decode('latin-1')
            keyword = card[:8].strip()
            if keyword == 'END':
                return cards, pos
            cards[keyword] = card


def _int_card(cards, keyword, default=None):
    """Integer value of `keyword` (columns 11-30), `default` when absent."""
    card = cards.get(keyword)
    if card is None:
        if default is None:
            raise KeyError(keyword)
        return default
    return int(card[10:30].strip())


def truncation(path):
    """
    None when the file `path` is complete or cannot be checked, else
    (actual_size, required_size) in bytes when it is shorter than its headers
    require. The headers of every HDU are read, no data unit is loaded: the
    required size is the end of the data of the last HDU, its final padding
    left out, so a writer that omits that padding is not flagged.

    Not checked: a header-only '.hdr', a gzip file, a file not starting with
    SIMPLE, and any file whose header cannot be parsed (never raises).
    """
    name = str(path)
    if is_header_only(name):
        return None
    try:
        with open(name, 'rb') as f:
            if f.read(2) == GZIP_MAGIC:
                return None
            f.seek(0)
            if f.read(8) != b'SIMPLE  ':
                return None
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = 0
            while True:
                cards, end = _read_header(f, start, size)
                if cards is None:
                    return size, end + FITS_BLOCK
                naxis = _int_card(cards, 'NAXIS', 0)
                data = 0
                if naxis:
                    count = 1
                    for axis in range(1, naxis + 1):
                        count *= _int_card(cards, f'NAXIS{axis}')
                    data = (abs(_int_card(cards, 'BITPIX'))
                            // 8 * _int_card(cards, 'GCOUNT', 1)
                            * (_int_card(cards, 'PCOUNT', 0) + count))
                required = end + data
                padded = end + (data + FITS_BLOCK - 1) // FITS_BLOCK * FITS_BLOCK
                if padded >= size:
                    break
                f.seek(padded)
                if f.read(8) != b'XTENSION':
                    # NOTE: trailing junk after the last HDU: the file is complete.
                    return None
                start = padded
    except (OSError, ValueError, KeyError):
        return None
    if size < required:
        return size, required
    return None

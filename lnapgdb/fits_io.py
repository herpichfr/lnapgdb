"""
How lnapgdb recognises FITS files on disk and which header it reads from them,
for plain files and for fpack tile-compressed ones (.fits.fz, or a bare .fz).
"""

import os

from astropy.io import fits

FITS_EXTENSIONS = frozenset({'.fits', '.fit', '.fts'})
# NOTE: fpack appends this to the name of the file it compresses.
COMPRESSION_SUFFIX = '.fz'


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
    """
    header = hdul[0].header
    if header.get('NAXIS1', 0) > 0:
        return header
    try:
        hdu = hdul[1]
    except IndexError:
        return header
    if not isinstance(hdu, fits.CompImageHDU):
        return header
    image = hdu.header
    if 'EXTEND' in header and 'EXTEND' not in image:
        image = image.copy()
        image['EXTEND'] = header['EXTEND']
    return image


def read_image_header(path):
    """image_header() of the file `path`, without checksum verification."""
    with fits.open(path) as hdul:
        return image_header(hdul)

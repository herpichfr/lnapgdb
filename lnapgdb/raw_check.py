"""
Reads one raw FITS file in full and says whether it is good, for
load-processed --check-raw (docs/DESIGN-processed-loader.md, "Bad files").

It runs as a script, in a process of its own: a read that hangs can be killed
and the memory of a frame is freed with it. It prints one JSON object,
{"verdict": ..., "detail": ...}. The verdicts are

    ok       every HDU was read and no DATASUM or CHECKSUM differs
    bad      the file is corrupted; `detail` names what failed
    missing  there is no such file
    error    it cannot be told (I/O error, no memory)

The file is only opened for reading.
"""

import os
import sys
import json
import stat
import warnings

from astropy.io import fits

# NOTE: run as a script, so the package is found from the repository root.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lnapgdb.fits_io import truncation  # noqa: E402

IMAGE_HDUS = (fits.PrimaryHDU, fits.ImageHDU, fits.CompImageHDU)
# What verify_datasum and verify_checksum return.
DIFFERS, ABSENT = 0, 2
LIMIT = 300


class Bad(Exception):
    """The file is corrupted."""


def _read(path, compressed_pass):
    """
    Read every data unit of `path`. Returns (sums found, has an image with
    pixels, has a compressed image).

    The first pass takes a compressed image as the table it is stored as, so
    that DATASUM and CHECKSUM are checked against the bytes on disk. The second
    one (`compressed_pass`) decompresses those images.
    """
    found, image, compressed = set(), False, False
    step = 'cannot open it'
    try:
        with fits.open(path, mode='readonly', memmap=False,
                       lazy_load_hdus=False, do_not_scale_image_data=True,
                       disable_image_compression=not compressed_pass) as hdul:
            for i, hdu in enumerate(hdul):
                step = f'HDU {i}: cannot read it'
                if compressed_pass:
                    if not isinstance(hdu, fits.CompImageHDU):
                        continue
                    step = f'HDU {i}: cannot decompress the data'
                else:
                    for name, verify in (('DATASUM', hdu.verify_datasum),
                                         ('CHECKSUM', hdu.verify_checksum)):
                        result = verify()
                        if result == DIFFERS:
                            raise Bad(f'HDU {i}: {name} differs')
                        if result != ABSENT:
                            found.add(name)
                    compressed |= bool(hdu.header.get('ZIMAGE'))
                    step = f'HDU {i}: cannot read the data'
                data = hdu.data
                if (data is not None and data.size
                        and (isinstance(hdu, IMAGE_HDUS)
                             or hdu.header.get('ZIMAGE'))):
                    image = True
                del data, hdu.data
    except (Bad, MemoryError):
        raise
    except OSError as e:
        # NOTE: with an errno it is the system that failed, not the file.
        if e.errno is not None:
            raise
        raise Bad(f'{step}: {type(e).__name__}: {e}')
    except Exception as e:  # NOTE: astropy raises many types on bad files
        raise Bad(f'{step}: {type(e).__name__}: {e}')
    return found, image, compressed


def check_file(path):
    """(verdict, detail) of the raw file `path`."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return 'error', 'not a regular file'
        short = truncation(path)
        if short:
            return 'bad', f'truncated: {short[0]} of {short[1]} bytes'
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            found, image, compressed = _read(path, False)
            if compressed:
                _read(path, True)
        if not image:
            return 'bad', 'no image data'
    except Bad as e:
        return 'bad', str(e)
    except (FileNotFoundError, NotADirectoryError):
        return 'missing', 'missing'
    except OSError as e:
        return 'error', f'{type(e).__name__}: {e.strerror}'
    except MemoryError:
        return 'error', 'not enough memory'
    if found:
        return 'ok', f'read in full; {" and ".join(sorted(found))} ok'
    return 'ok', 'read in full; no DATASUM or CHECKSUM'


def main(argv=None):
    path, = sys.argv[1:] if argv is None else argv
    verdict, detail = check_file(path)
    detail = ' '.join(str(detail).replace('\x00', '').split())[:LIMIT]
    print(json.dumps({'verdict': verdict, 'detail': detail}))
    return 0


if __name__ == '__main__':
    sys.exit(main())

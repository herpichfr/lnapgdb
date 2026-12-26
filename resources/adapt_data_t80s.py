#!/bin/python

"""
Adapt the headers of T80S (T80Cam) raw images, IN PLACE, so they conform to the
lnapgdb data model (models/primary_table and models/splusinst).

The files are fpack tile-compressed (.fits.fz): HDU0 is an empty primary and
HDU1 a binary table holding the compressed image. Only the header of HDU1 is
edited, at the byte level: every existing card is kept byte for byte unless it
is replaced, and the compressed data unit is copied as is (nothing is ever
recompressed). The new keywords belong to the image view of HDU1 (astropy's
hdul[1].header), where CHECKSUM and DATASUM are the table's ZHECKSUM and
ZDATASUM cards.

A header that grows past its 2880-byte blocks cannot be written in place: the
file is then rebuilt in a temporary file of the same directory, verified, and
renamed over the original (os.replace), keeping its mode, owner and mtime.

Nothing is written without --apply.

Date of creation: 2026-12-24
"""

import argparse
import collections
import datetime
import logging
import os
import signal
import stat
import sys
import tempfile
import warnings
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from io import BytesIO

import numpy as np
from astropy.io import fits
# NOTE: the header astropy shows for a compressed HDU, needed to compute the
# ZHECKSUM of a header that is not on disk yet.
from astropy.io.fits.hdu.compressed.header import _bintable_header_to_image_header

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lnapgdb.data_collector import DataCollector  # noqa: E402

TOOL = 'adapt_data_t80s'
BLOCK = 2880
CARD = 80
VALID_SUM = 0xFFFFFFFF
PI_COI = 'Fabio R Herpich'
# NOTE: the published T80S pixel scale (arcsec/pixel). 'T80S INS PIXSCALE'
# (0.500) is the nominal one: it is kept, but not copied.
PLATESCL = 0.55
OBSTYPES = {'OBJECT': 'OBJECT', 'ZERO': 'ZERO', 'sky-flat': 'FLAT'}
SHUTTERS = {'OPEN': 'Open', 'CLOSE': 'Closed',
            'Open': 'Open', 'Closed': 'Closed'}

# (new keyword, source keyword, type, comment); an absent or blank source
# leaves the keyword out, unless it is in REQUIRED.
COPIED_KEYS = (
    ('DETECTOR', 'T80S DET NAME', str, 'Name of the detector'),
    ('CCDTEMP', 'CCD-TEMP', float, 'CCD temperature (deg C)'),
    ('INSTEMP', 'T80S INS TEMP', float, 'Cryostat temperature (deg C)'),
    ('M1TEMP', 'T80S TEL MIRR S1 TEMP', float, 'M1 surface temperature (deg C)'),
    ('M2TEMP', 'T80S TEL MIRR S2 TEMP', float, 'M2 surface temperature (deg C)'),
    ('FOCUSOFF', 'T80S TEL FOCU VALUE', float, 'Telescope focus offset (mm)'),
    ('PARANG', 'T80S TEL PARANG START', float, 'Parallactic angle at start (deg)'),
    ('DOMESLIT', 'DOME_SLT', str, 'Dome slit status'),
    ('DOMETRK', 'DOME_TRK', str, 'Dome tracking state'),
    ('OBSLAT', 'T80S TEL GEOLAT', float, 'Latitude (deg)'),
    ('OBSLONG', 'T80S TEL GEOLON', float, 'East longitude (deg)'),
    ('OBSALT', 'T80S TEL GEOELEV', float, 'Elevation (m)'),
)
REQUIRED = ('DETECTOR',)


class Skip(Exception):
    """The file is not one this tool converts."""


class Fail(Exception):
    """A check failed: the file is left untouched."""


class Already(Exception):
    """The file was converted by a previous run."""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description='Adapt T80S raw headers, in place, to the lnapgdb '
        'splusinst data model. Dry run unless --apply is given.')
    parser.add_argument('paths', nargs='+',
                        help='.fits.fz files and/or directories (night folders '
                        'or their parent); the night is the name of the folder '
                        'holding each file.')
    parser.add_argument('--apply', action='store_true',
                        help='Write the changes.')
    parser.add_argument('--log', type=str, default=None,
                        help='Append the per-file outcomes and summary to this '
                        'file.')
    parser.add_argument('--jobs', type=int, default=1,
                        help='Number of parallel processes (default: 1).')
    return parser.parse_args(argv)


def propid_of_night(night):
    """PROPID of the night folder YYYYMMDD, or None when there is none."""
    if len(night) != 8 or not night.isdigit():
        return None
    try:
        date = datetime.datetime.strptime(night, '%Y%m%d')
    except ValueError:
        return None
    if date.year == 2021:
        return 'S2021B-EXP' if date.month == 10 else None
    return {2025: 'S2025AB-10', 2026: 'S2026AB-07',
            2027: 'S2027AB-01'}.get(date.year)


def checksum_of(data, start=0):
    """Ones-complement 32-bit sum of `data`, as the FITS checksum convention."""
    return int(fits.PrimaryHDU()._compute_checksum(
        np.frombuffer(data, dtype='ubyte'), start))


def encode_checksum(total):
    """The CHECKSUM string that makes a unit summing to `total` valid."""
    return fits.PrimaryHDU()._char_encode(~np.uint32(total))


def read_header(buf, start):
    """(card images before END, header length in bytes) of the HDU at `start`."""
    cards = []
    pos = start
    while True:
        block = buf[pos:pos + BLOCK]
        if len(block) < BLOCK:
            raise Fail('truncated header')
        pos += BLOCK
        for i in range(0, BLOCK, CARD):
            card = block[i:i + CARD].decode('latin-1')
            if card.startswith('END     '):
                return cards, pos - start
            cards.append(card)


def parse_cards(cards):
    return fits.Header.fromstring(''.join(cards))


def data_span(header):
    """Size in bytes, padding included, of the data unit described by `header`."""
    naxis = header.get('NAXIS', 0)
    if not naxis:
        return 0
    size = 1
    for i in range(1, naxis + 1):
        size *= header[f'NAXIS{i}']
    size = (abs(header['BITPIX']) // 8 * header.get('GCOUNT', 1)
            * (header.get('PCOUNT', 0) + size))
    return (size + BLOCK - 1) // BLOCK * BLOCK


def parse_layout(buf):
    """
    Split a .fits.fz file into HDU0 and the compressed image HDU. Fails on any
    other structure (more HDUs, truncation, no compressed image).
    """
    cards0, length0 = read_header(buf, 0)
    header0 = parse_cards(cards0)
    start = length0 + data_span(header0)
    cards, length = read_header(buf, start)
    header = parse_cards(cards)
    if header.get('XTENSION') != 'BINTABLE' or header.get('ZIMAGE') is not True:
        raise Fail('HDU1 is not a tile-compressed image')
    data_start = start + length
    if len(buf) != data_start + data_span(header):
        raise Fail('file size does not match a two-HDU compressed image')
    if 'CHECKSUM' in header0 and checksum_of(buf[:start]) != VALID_SUM:
        raise Fail('HDU0 checksum does not verify')
    return {'start': start, 'length': length, 'data_start': data_start,
            'cards': cards, 'header': header}


def header_bytes(cards):
    text = ''.join(cards) + 'END'.ljust(CARD)
    text += ' ' * (-len(text) % BLOCK)
    return text.encode('latin-1')


def card_indices(cards, keyword):
    prefix = keyword.ljust(8) + '= '
    return [i for i, card in enumerate(cards) if card.startswith(prefix)]


def set_card(cards, keyword, value, comment=None):
    """
    Replace the card of `keyword` (keeping its comment when none is given), or
    insert one before the checksum cards that end the header.
    """
    found = card_indices(cards, keyword) if len(keyword) <= 8 else []
    if len(found) > 1:
        raise Fail(f'duplicated {keyword} card')
    if found and comment is None:
        comment = fits.Card.fromstring(cards[found[0]]).comment
    image = fits.Card(keyword, value, comment).image
    if len(image) != CARD:
        raise Fail(f'{keyword} does not fit in one card')
    if found:
        cards[found[0]] = image
        return
    tail = [i for key in ('ZHECKSUM', 'ZDATASUM', 'CHECKSUM', 'DATASUM')
            for i in card_indices(cards, key)]
    cards.insert(min(tail, default=len(cards)), image)


def is_converted(header):
    return (header.get('INSTRUME') == 'SPLUSINST'
            and any(str(line).startswith(f'{TOOL}:')
                    for line in header.get('HISTORY', [])))


def adapt_cards(cards, header, night):
    """
    The converted card list (checksums not yet sealed) and the notes on the
    keywords left out. Raises Skip or Fail.
    """
    if header.get('INSTRUME') != 'T80Cam':
        raise Skip(f"INSTRUME '{header.get('INSTRUME')}' is not 'T80Cam'")
    if header.get('TELESCOP') != 'T80':
        raise Skip(f"TELESCOP '{header.get('TELESCOP')}' is not 'T80'")
    imagetyp = header.get('IMAGETYP')
    if imagetyp not in OBSTYPES:
        raise Skip(f"IMAGETYP '{imagetyp}' has no OBSTYPE")
    propid = propid_of_night(night)
    if propid is None:
        raise Skip(f"folder '{night}' has no PROPID")

    new = list(cards)
    notes = []
    set_card(new, 'HIERARCH TEL TELESCOP', header['TELESCOP'],
             'Original TELESCOP')
    set_card(new, 'TELESCOP', 'T80S')
    set_card(new, 'HIERARCH INS INSTRUME', header['INSTRUME'],
             'Original INSTRUME')
    set_card(new, 'INSTRUME', 'SPLUSINST')
    set_card(new, 'OBSTYPE', OBSTYPES[imagetyp], 'Image type, from IMAGETYP')
    set_card(new, 'INSTMODE', 'PHOTOMETRY', 'Technique of the observation')
    set_card(new, 'PROPID', propid, 'Observing program ID')
    set_card(new, 'PI-COI', PI_COI, 'PI/Co-I')
    set_card(new, 'PLATESCL', PLATESCL, 'Plate scale (arcsec/pixel)')

    if 'SHUTTER' in header:
        shutter = header['SHUTTER']
        if shutter not in SHUTTERS:
            raise Fail(f"SHUTTER '{shutter}' is neither OPEN nor CLOSE")
        set_card(new, 'SHUTTER', SHUTTERS[shutter])

    for keyword, source, datatype, comment in COPIED_KEYS:
        value = header.get(source)
        if value is None or not str(value).strip():
            if keyword in REQUIRED:
                raise Fail(f"'{source}' is missing")
            notes.append(f'{keyword} omitted')
            continue
        try:
            value = datatype(value)
        except (TypeError, ValueError):
            raise Fail(f"'{source}' = '{value}' is not a {datatype.__name__}")
        if datatype is float and not np.isfinite(value):
            raise Fail(f"'{source}' is not finite")
        set_card(new, keyword, value, comment)

    observer = header.get('T80S TEL OPER')
    if 'OBSERVER' not in header:
        if observer and str(observer).strip():
            set_card(new, 'OBSERVER', str(observer).strip(), 'Observer')
        else:
            notes.append('OBSERVER omitted')

    history = (f'{TOOL}: lnapgdb splusinst header, '
               f'{datetime.date.today().isoformat()}')
    tail = [i for key in ('ZHECKSUM', 'ZDATASUM', 'CHECKSUM', 'DATASUM')
            for i in card_indices(new, key)]
    new.insert(min(tail, default=len(new)),
               fits.Card('HISTORY', history).image)
    return new, notes


def seal_checksums(cards, pixel_sum, data):
    """
    Set ZDATASUM/ZHECKSUM (uncompressed image HDU) and DATASUM/CHECKSUM
    (compressed table HDU) in `cards`, adding the ones that are missing.
    """
    now = datetime.datetime.now().isoformat()[:19]
    hdu_comment = f'HDU checksum updated {now}'
    data_comment = f'data unit checksum updated {now}'
    data_sum = checksum_of(data)
    for keyword, value, comment in (
            ('ZHECKSUM', '0' * 16, hdu_comment),
            ('ZDATASUM', str(pixel_sum), data_comment),
            ('CHECKSUM', '0' * 16, hdu_comment),
            ('DATASUM', str(data_sum), data_comment)):
        set_card(cards, keyword, value, comment)

    view = _bintable_header_to_image_header(parse_cards(cards))
    total = checksum_of(view.tostring().encode('latin-1'), pixel_sum)
    set_card(cards, 'ZHECKSUM', encode_checksum(total), hdu_comment)
    total = checksum_of(header_bytes(cards), data_sum)
    set_card(cards, 'CHECKSUM', encode_checksum(total), hdu_comment)


def pixel_datasum(buf):
    """DATASUM of the decompressed image, i.e. what ZDATASUM must hold."""
    with fits.open(BytesIO(buf), do_not_scale_image_data=True) as hdul:
        data = hdul[1].data
        raw = np.ascontiguousarray(
            data, dtype=data.dtype.newbyteorder('>')).tobytes()
    return checksum_of(raw)


class _Collect(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def check_model(view):
    """
    Run lnapgdb's validation on the image header; fail when it rejects the
    header or nulls a keyword that has a value.
    """
    logger = logging.getLogger(f'{TOOL}.validation')
    logger.propagate = False
    logger.setLevel(logging.ERROR)
    collect = _Collect()
    logger.addHandler(collect)
    try:
        primary = DataCollector.get_primary_model()
        instrument = DataCollector.get_instrument_model('splusinst')
        if not primary or not instrument:
            raise Fail('data model files not found')
        valid, primary_data, instrument_data = DataCollector.validate_data(
            view, primary, instrument, logger, track_unknown_keys=False)
    finally:
        logger.removeHandler(collect)
    data = {**primary_data, **instrument_data}
    nulled = [key for key, value in data.items()
              if value is None and str(view.get(key, '')).strip()]
    if not valid or nulled or collect.messages:
        raise Fail('model validation: ' + ('; '.join(collect.messages)
                                           or f'rejected {nulled}'))


def verify_converted(new, old_data, pixel_sum):
    """All checks on the converted file content, before it replaces anything."""
    layout = parse_layout(new)
    data = new[layout['data_start']:]
    if data != old_data:
        raise Fail('compressed data unit changed')
    if pixel_datasum(new) != pixel_sum:
        raise Fail('decompressed pixels changed')
    header = new[layout['start']:layout['data_start']]
    if checksum_of(header, checksum_of(data)) != VALID_SUM:
        raise Fail('new CHECKSUM of the compressed HDU does not verify')
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        with fits.open(BytesIO(new), checksum=True) as hdul:
            view = hdul[1].header.copy()
    failed = [str(w.message).strip() for w in caught
              if 'verification failed' in str(w.message)]
    if failed:
        raise Fail('astropy: ' + '; '.join(failed))
    if checksum_of(view.tostring().encode('latin-1'),
                   int(view['DATASUM'])) != VALID_SUM:
        raise Fail('new ZHECKSUM does not verify')
    check_model(view)


def convert(buf, night):
    """
    The converted content of the file `buf` of the night folder `night`, as
    (new content, mode, notes), verified. mode is 'in-place' when the header
    keeps its size, else 'rewrite'. Raises Skip, Already or Fail.
    """
    layout = parse_layout(buf)
    header = layout['header']
    data = buf[layout['data_start']:]
    if is_converted(header):
        head = buf[layout['start']:layout['data_start']]
        if checksum_of(head, checksum_of(data)) != VALID_SUM:
            raise Fail('converted, but the CHECKSUM does not verify')
        raise Already()

    cards, notes = adapt_cards(layout['cards'], header, night)

    # NOTE: the pixels must be proven intact before new checksums vouch for
    # them. The DATASUM of the compressed unit is wrong in the T80S originals,
    # so ZDATASUM (checked against the pixels) is the reference; the frames
    # without it need a valid DATASUM instead.
    pixel_sum = pixel_datasum(buf)
    if 'ZDATASUM' in header:
        if int(header['ZDATASUM']) != pixel_sum:
            raise Fail('pixels do not match ZDATASUM')
    elif int(str(header.get('DATASUM', -1)).strip()) != checksum_of(data):
        raise Fail('no ZDATASUM and DATASUM does not verify')

    seal_checksums(cards, pixel_sum, data)
    head = header_bytes(cards)
    mode = 'in-place' if len(head) == layout['length'] else 'rewrite'
    new = buf[:layout['start']] + head + data
    verify_converted(new, data, pixel_sum)
    return new, mode, notes


def write_in_place(path, old, new, info):
    """Overwrite the header of `path`, restoring it if the result differs."""
    layout = parse_layout(old)
    start, length = layout['start'], layout['length']
    with open(path, 'r+b') as f:
        try:
            f.seek(start)
            f.write(new[start:start + length])
            f.flush()
            os.fsync(f.fileno())
            f.seek(0)
            if f.read() != new:
                raise Fail('read-back differs after in-place write')
        except BaseException:
            f.seek(start)
            f.write(old[start:start + length])
            f.flush()
            os.fsync(f.fileno())
            raise
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))


def write_replace(path, new, info):
    """
    Write `new` to a temporary file next to `path`, then rename it over
    `path`, keeping mode, owner and mtime.
    """
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(
        prefix=f'.{os.path.basename(path)}.', suffix='.tmp', dir=folder)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        with open(tmp, 'rb') as f:
            if f.read() != new:
                raise Fail('read-back of the temporary file differs')
        made = os.stat(tmp)
        if (made.st_uid, made.st_gid) != (info.st_uid, info.st_gid):
            os.chown(tmp, info.st_uid, info.st_gid)
        os.chmod(tmp, stat.S_IMODE(info.st_mode))
        os.utime(tmp, ns=(info.st_atime_ns, info.st_mtime_ns))
        now = os.stat(path)
        if ((now.st_size, now.st_mtime_ns, now.st_ino)
                != (info.st_size, info.st_mtime_ns, info.st_ino)):
            raise Fail('file changed while being converted')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    folder_fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(folder_fd)
    finally:
        os.close(folder_fd)


def process_file(path, apply=False):
    """Convert one file; returns (path, outcome, mode, reason). Never raises."""
    mode = ''
    try:
        if not path.endswith('.fits.fz'):
            raise Skip('not a .fits.fz file')
        if os.path.islink(path):
            raise Fail('symbolic link')
        with open(path, 'rb') as f:
            info = os.fstat(f.fileno())
            old = f.read()
        night = os.path.basename(os.path.dirname(os.path.abspath(path)))
        new, mode, notes = convert(old, night)
        if mode == 'rewrite' and info.st_nlink > 1:
            raise Fail('hard-linked file: replacing it would leave a duplicate')
        if apply:
            if mode == 'in-place':
                write_in_place(path, old, new, info)
            else:
                write_replace(path, new, info)
        return path, 'CONVERTED', mode, ', '.join(notes)
    except Already:
        return path, 'ALREADY', '', ''
    except Skip as e:
        return path, 'SKIPPED', '', str(e)
    except Fail as e:
        return path, 'FAILED', mode, str(e)
    except Exception as e:
        return path, 'FAILED', mode, f'{type(e).__name__}: {e}'


def collect_files(paths):
    """The given files, plus the .fits.fz files under the given directories."""
    files = []
    for path in paths:
        if os.path.isdir(path):
            for root, dirs, names in os.walk(path):
                dirs.sort()
                files.extend(os.path.join(root, name) for name in sorted(names)
                             if name.endswith('.fits.fz')
                             and not name.startswith('.'))
        else:
            files.append(path)
    return list(dict.fromkeys(files))


def _interrupt(signum, frame):
    # NOTE: unwinds through the finally blocks, so no temporary file is left.
    raise KeyboardInterrupt


def main(argv=None):
    args = parse_args(argv)
    signal.signal(signal.SIGTERM, _interrupt)
    files = collect_files(args.paths)
    log = open(args.log, 'a') if args.log else None

    def emit(line):
        print(line, flush=True)
        if log:
            print(line, file=log, flush=True)

    run = 'APPLY' if args.apply else 'DRY-RUN (CONVERTED = would convert)'
    emit(f'# {TOOL} {datetime.datetime.now().isoformat()[:19]} {run}: '
         f'{len(files)} file(s)')
    outcomes = collections.Counter()
    reasons = collections.Counter()
    modes = collections.Counter()
    worker = partial(process_file, apply=args.apply)
    pool = ProcessPoolExecutor(args.jobs) if args.jobs > 1 else None
    try:
        for path, outcome, mode, reason in (pool.map if pool else map)(
                worker, files):
            emit('\t'.join((outcome, mode or '-', path, reason)))
            outcomes[outcome] += 1
            if mode and outcome == 'CONVERTED':
                modes[mode] += 1
            if reason:
                reasons[(outcome, reason)] += 1
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)
        emit(f'# SUMMARY {run}: {sum(outcomes.values())} of {len(files)}')
        for outcome in ('CONVERTED', 'ALREADY', 'SKIPPED', 'FAILED'):
            emit(f'#   {outcome}: {outcomes[outcome]}')
        emit(f"#   header fits (in-place): {modes['in-place']}; "
             f"safe rewrite: {modes['rewrite']}")
        for (outcome, reason), count in sorted(reasons.items()):
            emit(f'#   {outcome} [{reason}]: {count}')
        if log:
            log.close()
    return 1 if outcomes['FAILED'] else 0


if __name__ == '__main__':
    sys.exit(main())

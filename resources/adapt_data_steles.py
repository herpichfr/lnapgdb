#!/bin/python

"""
Adapt the headers of STELES (SOAR) raw images, IN PLACE, so they conform to the
lnapgdb data model (models/primary_table and models/steles).

The files are uncompressed multi-extension FITS: HDU0 has no data (NAXIS=0)
and holds the keywords, the IMAGE extensions are the amplifiers. Only HDU0 is
normalised; the extension headers only gain CHECKSUM and DATASUM, and no data
unit changes. Headers are edited card by card, so every card not named here is
kept byte for byte.

This is an in-place change of raw files, an exception authorised by the user on
2026-12-26 for /mnt/sto01/SOAR/raw. No existing card is simply altered: a
keyword whose value must change is first copied to a new card
'HIERARCH ORIG <KEY>' (same value, comment 'Original <KEY>') right after the
original one, and only then changed. No keyword is removed or renamed.

Two keywords follow an owner decision of 2026-12-26: in every STELES frame
PROPOSAL (through where the proposal was received) is 'SPV Engineering', the
SOAR proposal ID being kept in 'HIERARCH ORIG PROPOSAL' and copied to PROPID,
and ORIGIN is 'LNA'. A frame converted before this decision is UPGRADED: in
HDU0 the two keywords are set and a HISTORY card added, its CHECKSUM and
DATASUM (written by this tool) are updated, and the extensions stay byte for
byte.

Each file is rebuilt in a temporary file of the same directory, verified, and
renamed over the original (os.replace), keeping its mode, owner and mtime.

Nothing is written without --apply.

Date of creation: 2026-12-26
"""

import argparse
import collections
import datetime
import os
import signal
import stat
import sys
import tempfile
import warnings
from io import BytesIO
from zoneinfo import ZoneInfo

import numpy as np
from astropy.io import fits

TOOL = 'adapt_data_steles'
BLOCK = 2880
CARD = 80
VALID_SUM = 0xFFFFFFFF
SUM_KEYS = ('CHECKSUM', 'DATASUM')
SUM_CARDS = tuple(f'{key:8}= ' for key in SUM_KEYS)
LOCAL_ZONE = ZoneInfo('America/Santiago')
UTC = datetime.timezone.utc
MJD_ZERO = datetime.datetime(1858, 11, 17, tzinfo=UTC)
# NOTE: largest accepted difference between UTSHUT (in UTC) and the TCS clock.
MAX_CLOCK_DIFF = 300.0

PI_COI = 'Felipe Navarete'
PROPOSAL = 'SPV Engineering'
ORIGIN = 'LNA'
OBSLAT = '-30:14:16.41'
OBSLONG = '-70:44:01.11'
OBSTYPES = ('OBJECT', 'ZERO', 'FLAT', 'DARK', 'FOCUS', 'COMP')
CHANNELS = ('BLUE', 'RED')
# NOTE: literal placeholders left unfilled by the old header template.
PLACEHOLDERS = (('MJD', 'TCS_MJD'), ('JD', 'TCS_JD'), ('DATEOBS', 'DATEOBS'))
# NOTE: in an old-template frame, 0 in these means "not available".
ZERO_IS_MISSING = ('AIRMASS', 'HUMIDITY', 'OUTTEMP', 'INTTEMP', 'ATPRESS',
                   'TELFOCUS', 'SIDEREAL', 'WDATE', 'WINDSP', 'WINDIR',
                   'PARALL')
NEW_KEYS = ('INSTRUME', 'DATE-OBS', 'MJD-OBS', 'TIMESYS', 'PROPID', 'PI-COI',
            'OBSLAT', 'OBSLONG', 'INSTMODE', 'CCDTEMP', 'EXTTEMP', 'PRESSURE',
            'EQUINOX', 'LST', 'TCSHA', 'FILENAME')


class Skip(Exception):
    """The file is not one this tool converts."""


class Fail(Exception):
    """A check failed: the file is left untouched."""


class Already(Exception):
    """The file was converted by a previous run."""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description='Adapt STELES raw headers, in place, to the lnapgdb '
        'steles data model. Dry run unless --apply is given.')
    parser.add_argument('paths', nargs='+', metavar='PATH',
                        help='.fits files and/or directories (searched '
                        'recursively).')
    parser.add_argument('--apply', action='store_true',
                        help='Write the changes.')
    parser.add_argument('--log', type=str, default=None,
                        help='Append the per-file outcomes and summary to '
                        'this file.')
    return parser.parse_args(argv)


def checksum_of(data, start=0):
    """Ones-complement 32-bit sum of `data` (FITS checksum convention)."""
    return int(fits.PrimaryHDU()._compute_checksum(
        np.frombuffer(data, dtype='ubyte'), start))


def encode_checksum(total):
    """The CHECKSUM string that makes a unit summing to `total` valid."""
    return fits.PrimaryHDU()._char_encode(~np.uint32(total))


def read_header(buf, start):
    """(card images before END, header length in bytes) of the HDU at start."""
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


def header_bytes(cards):
    text = ''.join(cards) + 'END'.ljust(CARD)
    text += ' ' * (-len(text) % BLOCK)
    return text.encode('latin-1')


def data_span(header):
    """Bytes, padding included, of the data unit described by `header`."""
    naxis = header.get('NAXIS', 0)
    if not naxis:
        return 0
    size = 1
    for i in range(1, naxis + 1):
        size *= header[f'NAXIS{i}']
    size = (abs(header['BITPIX']) // 8 * header.get('GCOUNT', 1)
            * (header.get('PCOUNT', 0) + size))
    return (size + BLOCK - 1) // BLOCK * BLOCK


def split_hdus(buf):
    """The HDUs of `buf`: raw header, cards, parsed header and data unit."""
    hdus = []
    pos = 0
    while pos < len(buf):
        cards, length = read_header(buf, pos)
        header = parse_cards(cards)
        start = pos + length
        end = start + data_span(header)
        if end > len(buf):
            raise Fail('truncated data unit')
        hdus.append({'head': buf[pos:start], 'cards': cards,
                     'header': header, 'data': buf[start:end]})
        pos = end
    if not hdus:
        raise Fail('empty file')
    return hdus


def check_layout(hdus):
    if (hdus[0]['header'].get('NAXIS') != 0 or len(hdus) < 2
            or any(hdu['header'].get('XTENSION') != 'IMAGE'
                   for hdu in hdus[1:])):
        raise Fail('not an empty primary HDU followed by IMAGE extensions')


def is_blank(value):
    return (value is None or isinstance(value, fits.card.Undefined)
            or (isinstance(value, str) and not value.strip()))


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def same_value(first, second):
    if is_blank(first) or is_blank(second):
        return is_blank(first) and is_blank(second)
    if is_number(first) and is_number(second):
        return first == second
    return type(first) is type(second) and first == second


def make_card(keyword, value, comment):
    """The 80-character image of a card; fails rather than truncate it."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        image = fits.Card(keyword, value, comment).image
    if caught or len(image) != CARD:
        raise Fail(f'{keyword} does not fit in one card')
    return image


def card_index(cards, keyword):
    prefix = keyword.ljust(8) + '= '
    found = [i for i, card in enumerate(cards) if card.startswith(prefix)]
    if len(found) > 1:
        raise Fail(f'duplicated {keyword} card')
    return found[0] if found else None


def change_card(cards, changes, keyword, value, comment=None):
    """
    Give `keyword` the value `value`, when it differs: the original card is
    first copied to 'HIERARCH ORIG <keyword>', right after it. The original
    comment is kept unless one is given.
    """
    index = card_index(cards, keyword)
    if index is None:
        raise Fail(f'{keyword} is missing')
    original = fits.Card.fromstring(cards[index])
    if same_value(original.value, value):
        return
    if f'ORIG {keyword}' in parse_cards(cards):
        raise Fail(f'ORIG {keyword} already exists')
    old = None if is_blank(original.value) else original.value
    copy = make_card(f'HIERARCH ORIG {keyword}', old, f'Original {keyword}')
    cards[index] = make_card(
        keyword, value, original.comment if comment is None else comment)
    cards.insert(index + 1, copy)
    changes.append((keyword, old, value))


def exposure_start(header):
    """
    The UTC exposure start, from UTSHUT (Chile local time). The TCS clock
    (DATE, UT, in UTC) resolves the hour repeated when summer time ends, and
    the two must agree.
    """
    try:
        local = datetime.datetime.fromisoformat(str(header['UTSHUT']).strip())
        clock = datetime.datetime.fromisoformat(
            f"{str(header['DATE']).strip()}T{str(header['UT']).strip()}")
    except (KeyError, ValueError) as e:
        raise Fail(f'UTSHUT, DATE or UT missing or unreadable: {e}')
    if local.tzinfo or clock.tzinfo:
        raise Fail('UTSHUT, DATE or UT carry a time zone')
    clock = clock.replace(tzinfo=UTC)
    start = min(
        (local.replace(tzinfo=LOCAL_ZONE, fold=fold).astimezone(UTC)
         for fold in (0, 1)),
        key=lambda when: abs(when - clock))
    diff = abs((start - clock).total_seconds())
    if diff > MAX_CLOCK_DIFF:
        raise Fail(f'UTSHUT differs by {diff:.0f} s from DATE + UT')
    return start


def normalised(header, keyword, allowed, aliases=None):
    """The upper-cased value of `keyword`, which must be one of `allowed`."""
    value = str(header.get(keyword, '')).strip().upper()
    value = (aliases or {}).get(value, value)
    if value not in allowed:
        raise Fail(f"{keyword} '{header.get(keyword, '')}' is not one of "
                   f"{', '.join(allowed)}")
    return value


def owner_decisions(cards, changes):
    """
    Set PROPOSAL in `cards`, keeping its original; returns the (keyword, value,
    comment) of the cards still to add. An ORIGIN other than ours fails.
    """
    header = parse_cards(cards)
    missing = []
    if 'PROPOSAL' in header:
        change_card(cards, changes, 'PROPOSAL', PROPOSAL)
    else:
        missing.append(('PROPOSAL', PROPOSAL, 'Proposal ID'))
    if 'ORIGIN' not in header:
        missing.append(('ORIGIN', ORIGIN, 'Who delivers the data'))
    elif header['ORIGIN'] != ORIGIN:
        raise Fail(f"ORIGIN '{header['ORIGIN']}' is not '{ORIGIN}'")
    return missing


def new_cards(header, proposal, start, mjd, name):
    """
    (keyword, value, comment) of the cards to add, from the new header;
    `proposal` is the PROPOSAL of the original one.
    """
    def copied(keyword):
        value = header.get(keyword)
        return None if is_blank(value) else value

    ccdtemp = copied('CCDTEM')
    if ccdtemp is not None:
        try:
            ccdtemp = float(ccdtemp)
        except ValueError:
            raise Fail(f"CCDTEM '{ccdtemp}' is not a number")
    date_obs = (start.strftime('%Y-%m-%dT%H:%M:%S.')
                + f'{start.microsecond // 1000:03d}')
    return [
        ('INSTRUME', 'STELES', 'Instrument used'),
        ('DATE-OBS', date_obs, 'UTC exposure start, from UTSHUT'),
        ('MJD-OBS', mjd, 'MJD at exposure start (d)'),
        ('TIMESYS', 'UTC', 'Time system used'),
        ('PROPID', None if is_blank(proposal) else proposal,
         'Observing program ID'),
        ('PI-COI', PI_COI, 'PI/Co-I'),
        ('OBSLAT', OBSLAT, 'SOAR latitude (deg)'),
        ('OBSLONG', OBSLONG, 'SOAR east longitude (deg)'),
        ('INSTMODE', 'SPECTROSCOPY', 'Technique of the observation'),
        ('CCDTEMP', ccdtemp, 'CCD temperature (deg C)'),
        ('EXTTEMP', copied('OUTTEMP'), 'Outside temperature, from OUTTEMP'),
        ('PRESSURE', copied('ATPRESS'), 'Atmospheric pressure, from ATPRESS'),
        ('EQUINOX', copied('EPOCH'), 'Equinox, from EPOCH'),
        ('LST', copied('SIDEREAL'), 'Sidereal time, from SIDEREAL'),
        ('TCSHA', copied('HA'), 'TCS hour angle, from HA'),
        # NOTE: mandatory in the primary model, and STELES does not write it.
        ('FILENAME', name, 'Original file name'),
    ]


def history_card(text):
    """The HISTORY card of this tool, dated today."""
    return f'{TOOL}: {text}, {datetime.date.today().isoformat()}'


def insert_cards(cards, entries):
    """
    Add the (keyword, value, comment) `entries` after the last non-blank card;
    returns them as (keyword, value).
    """
    images = [fits.Card(key, value).image if key == 'HISTORY'
              else make_card(key, value, comment)
              for key, value, comment in entries]
    end = len(cards)
    while end and not cards[end - 1].strip():
        end -= 1
    cards[end:end] = images
    return [(key, value) for key, value, _ in entries]


def adapt_cards(cards, header, name):
    """
    The converted HDU0 card list (without checksums) of the file called `name`,
    the changed keywords as (keyword, old, new) and the added ones as
    (keyword, value).
    """
    present = [key for key in NEW_KEYS if key in header]
    if present:
        raise Fail(f"unconverted frame already has {', '.join(present)}")
    start = exposure_start(header)
    mjd = round((start - MJD_ZERO) / datetime.timedelta(days=1), 6)
    mjd_comment = 'MJD at exposure start, from DATE-OBS'
    new, changes = list(cards), []

    telescope = header.get('TELESCOP')
    if telescope not in ('SOAR telescope', 'SOAR'):
        raise Fail(f"TELESCOP '{telescope}' is not 'SOAR telescope'")
    change_card(new, changes, 'TELESCOP', 'SOAR')
    change_card(new, changes, 'OBSTYPE',
                normalised(header, 'OBSTYPE', OBSTYPES, {'BIAS': 'ZERO'}))
    change_card(new, changes, 'ST_CHNNL',
                normalised(header, 'ST_CHNNL', CHANNELS))
    if 'MJD' in header:
        change_card(new, changes, 'MJD', mjd, mjd_comment)

    placeholders = [key for key, text in PLACEHOLDERS
                    if str(header.get(key, '')).strip() == text]
    if placeholders:
        for key in placeholders:
            if key != 'MJD':
                change_card(new, changes, key, None)
        for key in ZERO_IS_MISSING:
            value = header.get(key)
            if is_number(value) and value == 0:
                change_card(new, changes, key, None)

    missing = owner_decisions(new, changes)
    entries = new_cards(parse_cards(new), header.get('PROPOSAL'), start, mjd,
                        name) + missing
    if 'MJD' not in header:
        entries.append(('MJD', mjd, mjd_comment))
    entries.append(('HISTORY', history_card('lnapgdb steles header'), None))
    return new, changes, insert_cards(new, entries)


def seal_checksums(cards, data):
    """`cards` plus the CHECKSUM and DATASUM of the HDU they head."""
    now = datetime.datetime.now().isoformat()[:19]
    hdu_comment = f'HDU checksum updated {now}'
    data_sum = checksum_of(data)
    sealed = cards + [
        make_card('CHECKSUM', '0' * 16, hdu_comment),
        make_card('DATASUM', str(data_sum),
                  f'data unit checksum updated {now}')]
    total = checksum_of(header_bytes(sealed), data_sum)
    sealed[-2] = make_card('CHECKSUM', encode_checksum(total), hdu_comment)
    return sealed


def checksums_verify(hdu):
    data_sum = checksum_of(hdu['data'])
    return (str(hdu['header'].get('DATASUM', '')).strip() == str(data_sum)
            and 'CHECKSUM' in hdu['header']
            and checksum_of(hdu['head'], data_sum) == VALID_SUM)


def astropy_check(source, count):
    """astropy reads `count` HDUs with checksum verification and no warning."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        with fits.open(source, checksum=True,
                       do_not_scale_image_data=True) as hdul:
            complete = len(hdul) == count and all(
                key in hdu.header for hdu in hdul for key in SUM_KEYS)
    if caught:
        raise Fail('astropy: ' + '; '.join(
            str(w.message).strip() for w in caught))
    if not complete:
        raise Fail('astropy does not find every HDU with its checksums')


def verify_converted(old, new, changed, upgrade=False):
    """
    All checks on the converted content, before it replaces anything. In an
    `upgrade` the extensions must be identical and the HDU0 checksum cards are
    the only ones that may change without a copy.
    """
    before, after = split_hdus(old), split_hdus(new)
    if len(before) != len(after):
        raise Fail('number of HDUs changed')
    for i, (source, result) in enumerate(zip(before, after)):
        if result['data'] != source['data']:
            raise Fail(f'data unit of HDU{i} changed')
        if not checksums_verify(result):
            raise Fail(f'checksums of HDU{i} do not verify')
        if not i:
            continue
        if upgrade:
            same = result['head'] == source['head']
        else:
            same = (
                len(result['cards']) == len(source['cards']) + len(SUM_KEYS)
                and [c for c in result['cards']
                     if not c.startswith(SUM_CARDS)] == source['cards'])
        if not same:
            raise Fail(f'header of HDU{i} changed')
    lost = (collections.Counter(before[0]['cards'])
            - collections.Counter(after[0]['cards']))
    header = after[0]['header']
    for image in lost.elements():
        card = fits.Card.fromstring(image)
        if upgrade and card.keyword in SUM_KEYS:
            continue
        copy = f'ORIG {card.keyword}'
        if (card.keyword not in changed or copy not in header
                or not same_value(header[copy], card.value)):
            raise Fail(f'card {card.keyword} altered without its copy')
    astropy_check(BytesIO(new), len(after))


def is_converted(header):
    return (header.get('INSTRUME') == 'STELES'
            and any(str(line).startswith(f'{TOOL}:')
                    for line in header.get('HISTORY', [])))


def upgrade_frame(buf, hdus):
    """
    The content of an already converted file `buf` with the PROPOSAL and ORIGIN
    decisions applied, verified, as (new content, changes, added).
    """
    cards = [c for c in hdus[0]['cards'] if not c.startswith(SUM_CARDS)]
    changes = []
    entries = owner_decisions(cards, changes)
    entries.append(('HISTORY', history_card('PROPOSAL and ORIGIN'), None))
    added = insert_cards(cards, entries)
    sealed = seal_checksums(cards, hdus[0]['data'])
    new = b''.join([header_bytes(sealed), hdus[0]['data']]
                   + [hdu[part] for hdu in hdus[1:]
                      for part in ('head', 'data')])
    verify_converted(buf, new, [key for key, _, _ in changes], upgrade=True)
    return new, changes, added


def convert(buf, name):
    """
    The converted content of the file `buf` called `name`, verified, as
    (outcome, new content, changes, added). Raises Skip, Already or Fail.
    """
    hdus = split_hdus(buf)
    header = hdus[0]['header']
    if is_converted(header):
        if not all(checksums_verify(hdu) for hdu in hdus):
            raise Fail('converted, but the checksums do not verify')
        if (header.get('PROPOSAL') == PROPOSAL
                and header.get('ORIGIN') == ORIGIN):
            raise Already()
        return ('UPGRADED', *upgrade_frame(buf, hdus))
    if str(header.get('INSTRUM', '')).strip() != 'STELES':
        raise Skip(f"INSTRUM '{header.get('INSTRUM', '')}' is not 'STELES'")
    check_layout(hdus)
    if any(key in hdu['header'] for hdu in hdus for key in SUM_KEYS):
        raise Fail('unconverted frame already has CHECKSUM or DATASUM')

    cards, changes, added = adapt_cards(hdus[0]['cards'], header, name)
    parts = []
    for i, hdu in enumerate(hdus):
        sealed = seal_checksums(hdu['cards'] if i else cards, hdu['data'])
        parts += [header_bytes(sealed), hdu['data']]
    new = b''.join(parts)
    verify_converted(buf, new, [key for key, _, _ in changes])
    return 'CONVERTED', new, changes, added


def write_replace(path, new, info):
    """
    Write `new` to a temporary file next to `path`, verify it, then rename it
    over `path`, keeping mode, owner and mtime.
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
        astropy_check(tmp, len(split_hdus(new)))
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
    """
    Convert one file; returns (outcome, reason, changes, added). Never raises.
    """
    try:
        if not path.endswith('.fits'):
            raise Skip('not a .fits file')
        if os.path.islink(path):
            raise Fail('symbolic link')
        with open(path, 'rb') as f:
            info = os.fstat(f.fileno())
            old = f.read()
        outcome, new, changes, added = convert(old, os.path.basename(path))
        if info.st_nlink > 1:
            raise Fail('hard-linked file: replacing it would split the links')
        if apply:
            write_replace(path, new, info)
        return outcome, '', changes, added
    except Already:
        return 'ALREADY', '', [], []
    except Skip as e:
        return 'SKIP', str(e), [], []
    except Fail as e:
        return 'FAIL', str(e), [], []
    except Exception as e:
        return 'FAIL', f'{type(e).__name__}: {e}', [], []


def collect_files(paths):
    """The given files, plus the .fits files under the given directories."""
    files = []
    for path in paths:
        if os.path.isdir(path):
            for root, dirs, names in os.walk(path):
                dirs.sort()
                files.extend(os.path.join(root, name) for name in sorted(names)
                             if name.endswith('.fits')
                             and not name.startswith('.'))
        else:
            files.append(path)
    return list(dict.fromkeys(files))


def show(value):
    return '(blank)' if value is None else repr(value)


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

    run = ('APPLY' if args.apply
           else 'DRY-RUN (CONVERTED, UPGRADED = would be written)')
    emit(f'# {TOOL} {datetime.datetime.now().isoformat()[:19]} {run}: '
         f'{len(files)} file(s)')
    outcomes = collections.Counter()
    reasons = collections.Counter()
    try:
        for path in files:
            outcome, reason, changes, added = process_file(path, args.apply)
            emit('\t'.join(filter(None, (outcome, path, reason))))
            if not args.apply:
                for key, old, new in changes:
                    emit(f'    {key}: {show(old)} -> {show(new)}')
                for key, value in added:
                    emit(f'    + {key} = {show(value)}')
            outcomes[outcome] += 1
            if reason:
                reasons[(outcome, reason)] += 1
    finally:
        emit(f'# SUMMARY {run}: {sum(outcomes.values())} of {len(files)}')
        for outcome in ('CONVERTED', 'UPGRADED', 'ALREADY', 'SKIP', 'FAIL'):
            emit(f'#   {outcome}: {outcomes[outcome]}')
        for (outcome, reason), count in sorted(reasons.items()):
            emit(f'#   {outcome} [{reason}]: {count}')
        if log:
            log.close()
    return 1 if outcomes['FAIL'] else 0


if __name__ == '__main__':
    sys.exit(main())

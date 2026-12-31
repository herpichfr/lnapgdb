"""
The preflight and --dry-run of lnapgdb.load_processed, on synthetic manifests
and tiny FITS files (no database).
"""

import os
import sys
import csv
import json
import uuid
import time
import signal
import hashlib
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from sqlalchemy.dialects import postgresql

from lnapgdb import catalog_reader
from lnapgdb import load_processed as lp

NIGHT = '20251107'
CREATED = '2025-11-08T10:00:00Z'
LATER = '2025-11-09T10:00:00Z'
# The metrics that name the code of a frame (contract sections 2.2, 4.0).
CODE = {'PIPENAME': 'robo43', 'PIPEMODE': 'photometry', 'PIPEVER': '0.6.0',
        'PIPEGIT': 'abc1234', 'PIPETAG': 'deliver/abc1234', 'PIPECFG': 'cfg1',
        'INSTPSHA': 'psha'}
# A master's metrics name the code only.
MASTER_CODE = {'PIPENAME': 'robo43', 'PIPEMODE': 'calibration',
               'PIPEVER': '0.6.0', 'PIPEGIT': 'abc1234'}


def new_uuid():
    return str(uuid.uuid4())


def utc(text):
    return datetime.fromisoformat(text).astimezone(timezone.utc)


class FakeDatabase:
    """The answers of lp.Database, set by each test."""

    def __init__(self):
        self.absent = set()
        self.loads, self.problems, self.sequences = {}, {}, {}
        self.raw, self.frames = [], []
        self.known = {kind: {} for kind in lp.KIND_TABLES}
        self.released = set()
        self.states, self.released_seqs = {}, set()
        self.pipeline_rows = {}
        self.requests, self.checked, self.names = [], {}, {}
        self.schemas = []

    def load_record(self, manifest_uuid):
        return self.loads.get(manifest_uuid)

    def raw_rows(self, rawfiles):
        return [row for row in self.raw if row['rawfile'] in rawfiles]

    def raw_problems(self, rawpaths):
        return {path: status for path, status in self.problems.items()
                if path in rawpaths}

    def raw_checks(self, rawpaths):
        return {path: self.checked.get(path) for path in self.problems
                if path in rawpaths}

    def pending_requests(self):
        return self.requests

    def sequence_names(self, uuids):
        return {u: row for u, row in self.names.items() if u in uuids}

    def frame_rows(self, rawpaths):
        return [row for row in self.frames if row['rawpath'] in rawpaths]

    def rows_by_uuid(self, kind, uuids):
        return {u: row for u, row in self.known[kind].items() if u in uuids}

    def pipelines(self):
        return self.pipeline_rows

    def current_sequences(self, night):
        return self.sequences

    def released_catalogs(self, uuids):
        return self.released & set(uuids)

    def sequence_states(self, uuids):
        return {u: row for u, row in self.states.items() if u in uuids}

    def released_sequences(self, uuids):
        return self.released_seqs & set(uuids)


class FakeEngine:
    def dispose(self):
        pass


@pytest.fixture(autouse=True)
def _no_database(monkeypatch):
    """libpq does not go through the socket guard of conftest."""
    def refuse():
        raise AssertionError('tests must not connect to the database')
    monkeypatch.setattr(lp, 'make_engine', refuse)


@pytest.fixture(autouse=True)
def _any_spool():
    """The tests do not depend on where TMPDIR is."""
    # NOTE: its own patch, which a test's monkeypatch.undo() leaves alone.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(lp, 'spool_refusal', lambda path: None)
        yield


SPOOL_REFUSAL = lp.spool_refusal


@pytest.fixture
def database(monkeypatch):
    fake = FakeDatabase()

    @contextmanager
    def read_only(engine, schema):
        fake.schemas.append(schema)
        yield fake

    monkeypatch.setattr(lp, 'make_engine', FakeEngine)
    monkeypatch.setattr(lp, 'read_only', read_only)
    return fake


def write_compressed(path, card, value, extname):
    header = fits.Header([(card, value)])
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(
        np.zeros((8, 8), np.float32), header=header, name=extname)
    ]).writeto(path, overwrite=True)


def write_primary(path, card, value):
    table = fits.BinTableHDU.from_columns(
        [fits.Column('NUMBER', 'J', array=np.arange(3))], name='CATALOG')
    fits.HDUList([fits.PrimaryHDU(header=fits.Header([(card, value)])),
                  table]).writeto(path, overwrite=True)


# The catalogue of the contract (section 5): {column: TFORM}.
APERTURES = range(1, 6)
CONTRACT_COLUMNS = {
    'NUMBER': 'J', 'X_IMAGE': 'D', 'Y_IMAGE': 'D', 'ERRX_IMAGE': 'E',
    'ERRY_IMAGE': 'E', 'RA_deg': 'D', 'DEC_deg': 'D', 'RA_ERR_arcsec': 'E',
    'DEC_ERR_arcsec': 'E', 'FLUX_AUTO': 'E', 'FLUXERR_AUTO': 'E',
    'MAG_AUTO': 'E', 'MAGERR_AUTO': 'E',
    **{f'{stem}_{i}': 'E' for stem in ('FLUX_APER', 'FLUXERR_APER',
                                       'MAG_APER', 'MAGERR_APER')
       for i in APERTURES},
    'FLUX_PSF': 'E', 'FLUXERR_PSF': 'E', 'MAG_PSF': 'E', 'MAGERR_PSF': 'E',
    'FLAGS_PSF': 'J', 'CHI2_CORE': 'E', 'CHI2_STAMP': 'E', 'NSRC_FIT': 'I',
    **{name: 'E' for name in (
        'SKY_FIT SPREAD_PSF BACKGROUND FLUX_MAX FWHM_IMAGE FWHM A_IMAGE '
        'B_IMAGE THETA_IMAGE ELONGATION ELLIPTICITY FLUX_RADIUS KRON_RADIUS '
        'ISOAREA_IMAGE SNR').split()},
    'FLAGS': 'J', 'IMAFLAGS_ISO': 'J', 'NIMAFLAGS_ISO': 'J',
    'MAG_AUTO_CAL': 'E', 'MAGERR_AUTO_CAL': 'E',
    **{f'{stem}_{i}': 'E' for stem in ('MAG_APER_CAL', 'MAGERR_APER_CAL')
       for i in APERTURES},
    'MAG_PSF_CAL': 'E', 'MAGERR_PSF_CAL': 'E', 'ZPSRC': 'E',
    'ZPSRC_PSF': 'E', 'BP_RP_ZP': 'E', 'GAIA_SOURCE_ID': 'K',
    'GAIA_SEP_ARCSEC': 'E', 'REFMAG': 'E', 'REFMAGERR': 'E',
}
DTYPES = {'D': '>f8', 'E': '>f4', 'I': '>i2', 'J': '>i4', 'K': '>i8'}
IMAGE = (101, 201)
CENTRE = (150.5, -30.25)
CATALOG_HEADER = {
    'IMNAXIS1': IMAGE[0], 'IMNAXIS2': IMAGE[1], 'WCSAXES': 2,
    'CTYPE1': 'RA---TAN', 'CTYPE2': 'DEC--TAN', 'CRPIX1': 51.0,
    'CRPIX2': 101.0, 'CRVAL1': CENTRE[0], 'CRVAL2': CENTRE[1],
    'CD1_1': -1.5e-4, 'CD2_2': 1.5e-4, 'CUNIT1': 'deg', 'CUNIT2': 'deg',
    'FLUXUNIT': 'electron', 'EXPTIME': 60.0, 'ZPMETH': 'gaia_xp',
    'MAGSYS': 'AB', 'PHOTOMET': True, 'ZPINST': 20.0, 'ZP': 25.123456,
    'ZPERR': 0.0123, 'ZPRMS': 0.03, 'ZPNSTAR': 40, 'ZPNXP': 30,
    'ZPBAND': 'r', 'ZPAPER': 6.0, 'ZPCOLNM': 'BP-RP', 'ZPCOLB': 0.051,
    'ZPCOLC0': 0.8, 'ZPSURFO': 2, 'ZPSF00': 0.011, 'ZPSF01': -0.007,
    'ZPSF02': 0.004, 'ZPSF03': -0.002, 'ZPSF04': 0.006, 'ZPPSF': 25.2,
    'ZPPSFERR': 0.02, 'ZPPSFN': 35, 'ZPPCOLB': 0.04, 'ZPPCOLC0': 0.75,
    'ZPPS00': 0.009, 'ZPPS01': -0.003, 'ZPPS02': 0.002, 'ZPPS03': 0.001,
    'ZPPS04': -0.004,
    **{f'APERD{i}': float(d) for i, d in enumerate((1.5, 3, 4.5, 6, 12), 1)},
    **{f'APERR{i}': d / 1.1 for i, d in enumerate((1.5, 3, 4.5, 6, 12), 1)},
    'APCOR1': -0.31, 'APCOR2': -0.12, 'APCOR3': -0.04, 'APCOR4': 0.0,
    'APCORE1': 0.004, 'APCORN': 12, 'APCORMT': 'empirical', 'LIMMAG5': 21.3,
    'PSFNSTAR': 50, 'PSFFWHM': 3.2, 'PSFCHI2': 1.1, 'PSFHS': 7,
}


def surface(header, key, xs, ys):
    c = [header[f'{key}{i:02d}'] for i in range(5)]
    return (c[0] * xs + c[1] * ys + c[2] * xs**2 + c[3] * xs * ys
            + c[4] * ys**2)


def source_values(n=3, header=CATALOG_HEADER):
    """{column: array} of n sources that obey the contract, section 5a."""
    nx, ny = header['IMNAXIS1'], header['IMNAXIS2']
    k = np.arange(n, dtype=float)
    values = {name: (k + 1 + j / 7).astype(DTYPES[form])
              for j, (name, form) in enumerate(CONTRACT_COLUMNS.items())}
    values['NUMBER'] = np.arange(1, n + 1, dtype='>i4')
    x = np.linspace(2.0, nx - 1.0, n)
    y = np.linspace(3.0, ny - 2.0, n)
    values.update(X_IMAGE=x.astype('>f8'), Y_IMAGE=y.astype('>f8'),
                  RA_deg=(CENTRE[0] + k * 1e-4).astype('>f8'),
                  DEC_deg=(CENTRE[1] - k * 1e-4).astype('>f8'))
    colour = (0.3 + 0.4 * k).astype('>f4')
    colour[-1] = np.nan
    values['BP_RP_ZP'] = colour
    xs = (x - 1 - nx / 2) / (nx / 2)
    ys = (y - 1 - ny / 2) / (ny / 2)
    for column, zp, key, slope, pivot in (
            ('ZPSRC', 'ZP', 'ZPSF', 'ZPCOLB', 'ZPCOLC0'),
            ('ZPSRC_PSF', 'ZPPSF', 'ZPPS', 'ZPPCOLB', 'ZPPCOLC0')):
        term = np.where(np.isfinite(colour),
                        header[slope] * (colour - header[pivot]), 0.0)
        values[column] = (header[zp] + surface(header, key, xs, ys)
                          + term).astype('>f4')
    bands = ['AUTO', *(f'APER_{i}' for i in APERTURES), 'PSF']
    for j, band in enumerate(bands):
        flux = (1000.0 * (j + 1) * (k + 1)).astype('>f4')
        err = (11.0 * (j + 1) * np.sqrt(k + 1)).astype('>f4')
        psf = band == 'PSF'
        zpsrc = values['ZPSRC_PSF' if psf else 'ZPSRC'].astype(float)
        zperr = header['ZPPSFERR' if psf else 'ZPERR']
        factor = 2.5 / np.log(10) if psf else 1.0857
        mag = header['ZPINST'] - 2.5 * np.log10(flux.astype(float))
        magerr = factor * err.astype(float) / flux.astype(float)
        stem, _, i = band.partition('_')
        tail = f'_{i}' if i else ''
        values[f'FLUX_{band}'] = flux
        values[f'FLUXERR_{band}'] = err
        values[f'MAG_{band}'] = mag.astype('>f4')
        values[f'MAGERR_{band}'] = magerr.astype('>f4')
        cal = f'MAG_{stem}_CAL{tail}'
        values[cal] = (mag + zpsrc - header['ZPINST']).astype('>f4')
        values[cal.replace('MAG_', 'MAGERR_')] = np.sqrt(
            magerr**2 + zperr**2).astype('>f4')
    return values


def write_catalog(path, uid, n=3, values=None, drop=(), cards=None,
                  extname='CATALOG'):
    """A tiny <raw stem>_cat.fits with the contract's columns."""
    data = {**source_values(n), **(values or {})}
    columns = [
        fits.Column(name, form, array=np.asarray(data[name], DTYPES[form]))
        for name, form in CONTRACT_COLUMNS.items() if name not in drop]
    header = fits.Header([('CATUUID', uid)])
    for key, value in {**CATALOG_HEADER, **(cards or {})}.items():
        if value is not None:
            header[key] = value
    fits.HDUList([
        fits.PrimaryHDU(header=header),
        fits.BinTableHDU.from_columns(columns, name=extname)
    ]).writeto(path, overwrite=True)


def entry_of(path, uid):
    return {'path': str(path), 'uuid': uid,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


# The polarimetry product of the contract (section 5b): {table: {column:
# TFORM}}; None is a text column.
STOKES_COLUMNS = {
    **{name: 'D' for name in (
        'q u v sigma_q sigma_u sigma_v p p_err p_debiased theta theta_err '
        'k').split()},
    'n_pos': 'J', 'sigma_fit': 'D', 'sigma_photon': 'D',
    'sigma_z_photon': 'D', 'flux_e': 'D', 'flux_o': 'D', 'snr': 'D',
    'flags': 'J'}
POL_COLUMNS = {
    'POLSRC': {'id': 'J', 'x_lower': 'D', 'y_lower': 'D', 'x_upper': 'D',
               'y_upper': 'D', 'ra': 'D', 'dec': 'D', 'aper_px': 'D',
               **STOKES_COLUMNS, 'r_centre': 'D', 'target': 'L'},
    'POLAPER': {'id': 'J', 'aper_px': 'D', **STOKES_COLUMNS},
    'POLFRAME': {'position': 'J', 'psi': 'D', 'dx': 'D', 'dy': 'D',
                 'raw_name': None, 'product_path': None, 'rawfile': None,
                 'product_uuid': None, 'exptime': 'D', 'used': 'L'},
    'POLPOS': {'id': 'J', 'aper_px': 'D', 'frame': 'J', 'position': 'J',
               'psi': 'D', 'flux_e': 'D', 'err_e': 'D', 'flux_o': 'D',
               'err_o': 'D', 'z': 'D', 'in_k': 'L', 'flags': 'J',
               'sky_e': 'E', 'sky_o': 'E'},
}
POL_RADII = (3.0, 5.0)
POL_FRAMES = 8
POL_K, QINST, UINST = 1.03, 0.002, -0.001
POL_HEADER = {
    'PROCSTAT': 'ok', 'STATUS': 'OK', 'FAILFLAG': 0, 'PIPECFG': 'cfgpol',
    'POLCFG': 'pol1', 'PIPEGIT': 'abc123', 'INSTPSHA': 'psha',
    'INSTRUME': 'SPLUSINST', 'NIGHT': NIGHT, 'OBJECT': 'obj', 'FILTER': 'r',
    'RETARDER': 'half', 'FLUXUNIT': 'electron', 'EBEAM': 'upper',
    'QINST': QINST, 'UINST': UINST, 'QINSTERR': 0.0005, 'UINSTERR': 0.0004,
    'THETA0': 0.0, 'TH0ERR': 0.3, 'POLSIGN': -1, 'QUREF': 'standards 2025',
    'TH0REF': 'default',
}


def pol_true(pair, aperture):
    """(q, u) of a synthetic pair, in the instrument frame."""
    return 0.01 * pair + 0.001 * aperture, -0.02 * pair + 0.001 * aperture


def pol_rows(n_pairs, rawfiles):
    """
    {table: list of row dicts} of a half-wave sequence without noise, so that
    POLPOS gives back q and u exactly. One position of the last pair is
    unusable (NaN), and v, ra and dec are NaN, as robo43 writes them.
    """
    nan = float('nan')
    psi = 22.5 * np.arange(len(rawfiles))
    tables = {name: [] for name in POL_COLUMNS}
    for i, rawfile in enumerate(rawfiles):
        tables['POLFRAME'].append({
            'position': i, 'psi': psi[i], 'dx': 0.1 * i,
            'dy': nan if i == 1 else -0.1 * i,
            'raw_name': rawfile.rsplit('.', 1)[0],
            'product_path': f'/archive/{rawfile}', 'rawfile': rawfile,
            'product_uuid': new_uuid(), 'exptime': 2.0, 'used': True})
    for pair in range(1, n_pairs + 1):
        best = None
        for j, radius in enumerate(POL_RADII):
            q, u = pol_true(pair, j)
            z = ((q + QINST) * np.cos(np.radians(4 * psi))
                 + (u + UINST) * np.sin(np.radians(4 * psi)))
            f_e = POL_K * 1000.0 * pair * (1 + z) / 2
            f_o = 1000.0 * pair * (1 - z) / 2
            bad = -1
            if pair == n_pairs and j == 0 and len(psi):
                bad = len(psi) - 1
                f_e[bad] = z[bad] = nan
            for i in range(len(psi)):
                tables['POLPOS'].append({
                    'id': pair, 'aper_px': radius, 'frame': i, 'position': i,
                    'psi': psi[i], 'flux_e': f_e[i], 'err_e': 3.0,
                    'flux_o': f_o[i], 'err_o': 3.0, 'z': z[i],
                    'in_k': i != bad, 'flags': 4 if i == bad else 0,
                    'sky_e': 10.5, 'sky_o': nan})
            row = {
                'id': pair, 'aper_px': radius, 'q': q, 'u': u, 'v': nan,
                'sigma_q': 1e-3, 'sigma_u': 1e-3, 'sigma_v': nan,
                'p': np.hypot(q, u), 'p_err': 1.1e-3,
                'p_debiased': np.hypot(q, u), 'theta': 45.0, 'theta_err': 1.0,
                'k': POL_K, 'n_pos': len(psi) - (bad >= 0),
                'sigma_fit': 1e-3, 'sigma_photon': 1e-3,
                'sigma_z_photon': 1e-3, 'flux_e': 515.0 * pair,
                'flux_o': 500.0 * pair, 'snr': 300.0, 'flags': 0}
            tables['POLAPER'].append(row)
            best = best or row
        tables['POLSRC'].append({
            **best, 'x_lower': 10.0 * pair, 'y_lower': 11.0 * pair,
            'x_upper': 10.0 * pair + 60, 'y_upper': 11.0 * pair + 59,
            'ra': nan, 'dec': nan, 'r_centre': 5.0, 'target': pair == 1})
    return tables


def write_pol(path, uid, rawfiles, n_pairs=3, drop=(), cards=None,
              rows=None):
    """
    A <...>_pol.fits of the contract. `drop` names tables or TABLE.column,
    `rows` replaces tables, n_pairs=0 is a failed product.
    """
    tables = {**pol_rows(n_pairs, rawfiles), **(rows or {})}
    header = fits.Header([('PRODUUID', uid)])
    for key, value in {**POL_HEADER, **(cards or {})}.items():
        if value is not None:
            header[key] = value
    hdus = [fits.PrimaryHDU(header=header)]
    for name, spec in POL_COLUMNS.items():
        if name in drop:
            continue
        columns = []
        for column, form in spec.items():
            if f'{name}.{column}' in drop:
                continue
            values = [row[column] for row in tables[name]]
            if form is None:
                values = np.array(values or [], dtype='U64')
                columns.append(fits.Column(column, '64A', array=values))
            else:
                dtype = bool if form == 'L' else DTYPES[form]
                columns.append(fits.Column(column, form,
                                           array=np.array(values, dtype)))
        hdus.append(fits.BinTableHDU.from_columns(columns, name=name))
    fits.HDUList(hdus).writeto(path, overwrite=True)


def write_robo43_pol(path, uid):
    """
    A product made by robo43's own row builder and writer, from noisy fluxes of
    2 pairs, 8 positions and 3 apertures. The test is skipped without robo43.
    """
    stage = pytest.importorskip('robo43.polarimetry.stage')
    product = pytest.importorskip('robo43.polarimetry.product')
    rng = np.random.default_rng(3)
    psi = 22.5 * np.arange(POL_FRAMES)
    frames = [SimpleNamespace(psi_deg=float(p), position=i)
              for i, p in enumerate(psi)]
    detections = stage.Detections(
        np.array([100.0, 160.0, 300.0, 360.0]),
        np.array([100.0, 160.0, 250.0, 310.0]),
        np.array([5e4, 5e4, 2e4, 2e4]), 4.0)
    prepared = SimpleNamespace(
        sequence=SimpleNamespace(retarder='half', frames=frames),
        detections=[detections], reference=0, shape=(512, 512), binning=1)
    settings = SimpleNamespace(polarimetry=SimpleNamespace(
        e_beam='upper', q_inst=QINST, u_inst=UINST, q_inst_err=0.0005,
        u_inst_err=None, theta0_deg=12.0, theta_sign=1,
        target_radius_px=100.0))
    shape = (POL_FRAMES, 2, 3)
    z = (0.03 * np.cos(np.radians(4 * psi))
         - 0.01 * np.sin(np.radians(4 * psi)))[:, None, None]
    data = {
        'flux_upper': 1.04e4 * (1 + z) * rng.normal(1, 0.003, shape),
        'flux_lower': 1.0e4 * (1 - z) * rng.normal(1, 0.003, shape),
        'err_upper': np.full(shape, 30.0), 'err_lower': np.full(shape, 30.0),
        'flags_upper': np.zeros(shape, int),
        'flags_lower': np.zeros(shape, int),
        'sky_upper': np.full(shape[:2], 20.0),
        'sky_lower': np.full(shape[:2], 21.0)}
    data['flux_upper'][5, 1, 0] = np.nan
    sources, apertures, positions, _ = stage._fit_sources(
        prepared, [(0, 1), (2, 3)], list(range(POL_FRAMES)), data,
        np.array([3.0, 5.0, 8.0]), settings)
    meta = {**POL_HEADER, 'PRODUUID': uid, 'POLSIGN': 1, 'THETA0': 12.0}
    product.write_sequence_product(
        path, meta=meta, sources=sources, apertures=apertures,
        positions=positions, overwrite=True,
        frames=[{'position': i, 'psi': float(p), 'dx': 0.0, 'dy': 0.0,
                 'raw_name': f'obj{i}', 'product_path': f'/archive/obj{i}',
                 'rawfile': f'obj{i}.fits', 'product_uuid': new_uuid(),
                 'exptime': 2.0, 'used': True}
                for i, p in enumerate(psi)])


def stokes_from(rows, k):
    """
    (q, u, n) before the instrumental correction, from the POLPOS rows of one
    pair and aperture (contract section 5b, half-wave).
    """
    good = [r for r in rows
            if None not in (r['flux_e'], r['flux_o'], r['err_e'], r['err_o'])
            and r['flux_e'] > 0 and r['flux_o'] > 0]
    f_e, f_o, psi = (np.array([r[name] for r in good])
                     for name in ('flux_e', 'flux_o', 'psi'))
    z = (f_e - k * f_o) / (f_e + k * f_o)
    angle = np.radians(4 * psi)
    design = np.column_stack([np.cos(angle), np.sin(angle)])
    (q, u), *_ = np.linalg.lstsq(design, z, rcond=None)
    return q, u, len(good)


class Night:
    """A synthetic delivered night and the raw rows of its frames."""

    def __init__(self, root, database):
        self.dir = root / 't80s' / NIGHT
        (self.dir / 'calib').mkdir(parents=True)
        (self.dir / 'polarimetry').mkdir()
        self.database = database

    def product(self, stem, uid=None):
        uid = uid or new_uuid()
        path = self.dir / f'{stem}_proc.fits.fz'
        write_compressed(path, 'PRODUUID', uid, 'SCI')
        return entry_of(path, uid)

    def catalog(self, stem, uid=None, **options):
        """`options` are those of write_catalog."""
        uid = uid or new_uuid()
        path = self.dir / f'{stem}_cat.fits'
        write_catalog(path, uid, **options)
        return {**entry_of(path, uid), 'n_sources': options.get('n', 3)}

    def master(self, name='master_bias', uid=None):
        uid = uid or new_uuid()
        path = self.dir / 'calib' / f'{name}.0123abcd.fits.fz'
        write_compressed(path, 'PRODUUID', uid, 'BIAS')
        return {**entry_of(path, uid), 'cal_type': 'bias'}

    def stamps(self, stem):
        """The two stamps of a product; the loader only hashes them."""
        record = {}
        for name, side in (('thumb', 256), ('preview', 1024)):
            path = self.dir / f'{stem}_proc_{name}.png'
            path.write_bytes(f'\x89PNG {stem} {name} {new_uuid()}'.encode())
            record[name] = {
                'path': str(path), 'width': side, 'height': side - 1,
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        record.update(stretch='asinh', orientation='north-up')
        return record

    def keep_stamps(self, uid, stamps):
        """Move both under superseded/<uid>/; {thumb or preview: new path}."""
        folder = self.dir / 'superseded' / uid
        folder.mkdir(parents=True, exist_ok=True)
        moved = {}
        for name in lp.STAMPS:
            path = Path(stamps[name]['path'])
            path.rename(folder / path.name)
            moved[name] = str(folder / path.name)
        return moved

    def sequence(self, name='obj', uid=None, raw=True, **options):
        """
        A polarimetry sequence entry and its file; `options` are those of
        write_pol. `raw` registers the raw frames of its POLFRAME.
        """
        uid = uid or new_uuid()
        path = self.dir / 'polarimetry' / f'{name}_pol.fits'
        stems = [f'{name}{i}' for i in range(POL_FRAMES)]
        if raw:
            known = {row['rawfile'] for row in self.database.raw}
            for stem in stems:
                if f'{stem}.fits' not in known:
                    self.raw(stem, 1000 + len(self.database.raw))
        write_pol(path, uid, [f'{stem}.fits' for stem in stems], **options)
        n_pairs = options.get('n_pairs', 3)
        return {**self.attempt(name), **entry_of(path, uid),
                'current_uuid': uid, 'n_pairs': n_pairs,
                'status': 'ok' if n_pairs else 'failed',
                'failflag': 0 if n_pairs else 1 << 27,
                'beam_dx': 60.5, 'beam_dy': 59.0, 'beam_scatter': 0.4,
                'theta0_deg': 0.0,
                'metrics': {'PIPECFG': 'cfgpol', 'POLCFG': 'pol1',
                            'PIPEGIT': 'abc123', 'INSTPSHA': 'psha'},
                'config': '/archive/configs/cfgpol.toml',
                'polarimetry_config': '/archive/configs/pol-pol1.toml',
                'profile': '/archive/profiles/psha.toml'}

    def attempt(self, name='obj', current=None, file=None):
        """
        The entry of an attempt that wrote nothing. With `file` it says which
        product it would have written (contract 1.9.1); without it the entry
        is that of an older manifest.
        """
        return {
            **({'name': f'{file}_pol.fits'} if file else {}),
            'uuid': None, 'path': None, 'sha256': None,
            'current_uuid': current, 'instrume': 'SPLUSINST', 'object': name,
            'filter': 'r', 'channel': None, 'retarder': 'half',
            'positions': list(range(POL_FRAMES)), 'n_frames': POL_FRAMES,
            'n_pairs': None, 'beam_dx': None, 'beam_dy': None,
            'beam_scatter': None, 'theta0_deg': None, 'status': 'failed',
            'failflag': 1 << 24, 'metrics': dict.fromkeys(
                ('PIPECFG', 'POLCFG', 'PIPEGIT', 'INSTPSHA'))}

    def raw(self, stem, raw_id, rawpath=None, instrume='SPLUSINST',
            date_obs='2025-11-08T01:00:00'):
        self.database.raw.append(
            {'id': raw_id, 'rawfile': f'{stem}.fits', 'instrume': instrume,
             'raw_path': rawpath or f'/raw/{NIGHT}/{stem}.fits',
             'date_obs': date_obs})

    def frame(self, stem, raw=True, status='ok', failflag=0, product=True,
              catalog=True):
        if raw:
            self.raw(stem, len(self.database.raw) + 1)
        product = self.product(stem) if product else None
        return {
            'rawfile': f'{stem}.fits', 'rawpath': f'/raw/{NIGHT}/{stem}.fits',
            'instmode': 'PHOTOMETRY', 'status': status, 'failflag': failflag,
            'product': product,
            'current_product_uuid': product and product['uuid'],
            'catalog': self.catalog(stem) if product and catalog else None,
            'masters': {'bias': None}, 'metrics': {'PIPECFG': 'abc'}}

    def manifest(self, frames=(), created=CREATED, archived=False, drop=(),
                 **top):
        data = {
            'schema': 'robo43-manifest/1', 'manifest_uuid': new_uuid(),
            'created_utc': created, 'night': NIGHT, 'source_schema': 'dev',
            'instrume': 'SPLUSINST', 'complete': True, 'frozen': True,
            'frames': list(frames) if isinstance(frames, (list, tuple))
            else frames, 'masters': [], 'sequences': [],
            'superseded': [], 'refused': [], **top}
        for key in drop:
            del data[key]
        path = self.dir / 'manifest.json'
        if archived:
            (self.dir / 'manifests').mkdir(exist_ok=True)
            path = self.dir / 'manifests' / f'{data["manifest_uuid"]}.json'
        path.write_text(json.dumps(data))
        return path


@pytest.fixture
def night(tmp_path, database):
    return Night(tmp_path, database)


def plan_of(path, database, later=None):
    manifest = lp.read_manifest(path)
    later = lp.later_manifests(manifest) if later is None else later
    return lp.build_plan(manifest, 'dev', lp.verify_files(manifest), database,
                         later)


def run(capsys, *argv):
    status = lp.main(['--dry-run', *map(str, argv)])
    captured = capsys.readouterr()
    return status, captured.out + captured.err


# -- the whole dry run ------------------------------------------------------

def test_a_valid_manifest(night, database, capsys):
    frames = [night.frame('a'), night.frame('b', status='degraded')]
    path = night.manifest(frames, masters=[night.master()],
                          sequences=[night.sequence()])
    status, out = run(capsys, path, '-s', 'dev')
    assert status == 0
    assert 'Masters: 1 (insert 1)' in out
    assert 'Frames: 2 (degraded 1, ok 1)' in out
    assert 'rows: insert 2; 2 would be current' in out
    assert 'raw: 2 by raw_path, 0 by night, 0 unmapped' in out
    assert 'Catalogues: 2 (load 2); 6 sources to load' in out
    for frame in frames:
        assert f'  {frame["catalog"]["uuid"]} [load]: 3 sources' in out
    assert 'Catalogues lacking columns' not in out
    assert 'Sequences: 1 (insert 1)' in out
    assert 'Bad files: 0' in out
    assert 'Manifest warnings: 0' in out
    assert 'with 0 issues. Nothing was written.' in out
    assert set(database.schemas) == {'dev'}


@pytest.mark.parametrize('top, drop, state', [
    ({'frozen': False}, (), 'false'), ({}, ('frozen',), 'absent'),
    ({'frozen': 'true'}, (), '"true"')])
def test_only_a_frozen_delivery(night, tmp_path, monkeypatch, capsys, top,
                                drop, state):
    path = night.manifest([night.frame('a')], drop=drop, **top)

    def refuse():
        raise AssertionError('a rejected manifest needs no database')
    monkeypatch.setattr(lp, 'make_engine', refuse)
    status, out = run(capsys, path)
    assert status == 1
    assert f'Rejected: {path}: "frozen" is {state}' in out


@pytest.mark.parametrize('top, drop', [
    ({'frozen': False}, ()), ({}, ('frozen',))])
def test_allow_test(night, capsys, top, drop):
    path = night.manifest([night.frame('a')], drop=drop, **top)
    assert run(capsys, path, '--allow-test')[0] == 0
    manifest = lp.read_manifest(path)
    with pytest.raises(lp.ManifestError):
        lp.check_delivery(manifest, 'cyc', True)


@pytest.mark.parametrize('top, drop, message', [
    ({'schema': 'robo43-manifest/2'}, (), '"schema"'),
    ({'complete': False}, (), '"complete"'),
    ({}, ('complete',), '"complete"'),
    ({'manifest_uuid': 'x'}, (), '"manifest_uuid"'),
    ({'created_utc': 'yesterday'}, (), '"created_utc"'),
    ({'night': '20251399'}, (), '"night"'),
    ({}, ('night',), '"night"'),
    ({}, ('source_schema',), '"source_schema"'),
    ({'frames': {}}, (), '"frames"'),
    ({}, ('frames',), '"frames"'),
    ({'superseded': ['x']}, (), '"superseded"'),
    ({'warnings': 'x'}, (), '"warnings"'),
    ({'source_schema': 'public'}, (), 'is not allowed'),
])
def test_structural_faults(night, capsys, top, drop, message):
    status, out = run(capsys, night.manifest(drop=drop, **top))
    assert status == 1
    assert 'Rejected' in out and message in out


def test_unreadable_json(tmp_path, capsys):
    path = tmp_path / 'manifest.json'
    path.write_text('{')
    status, out = run(capsys, path)
    assert status == 1 and 'cannot read it as JSON' in out


def test_the_schema_of_the_command_line(night, database, capsys):
    path = night.manifest([], source_schema=None)
    assert run(capsys, path, '-s', 'dev')[0] == 0
    assert run(capsys, path, '-s', 'public')[0] == 2
    path = night.manifest([])
    status, out = run(capsys, path, '-s', 'cyc')
    assert status == 2 and 'conflicts' in out


def test_a_path_that_does_not_exist(tmp_path, capsys):
    assert run(capsys, tmp_path / 'none.json')[0] == 2


def test_a_night_without_manifest_is_skipped(tmp_path, capsys):
    status, out = run(capsys, tmp_path)
    assert status == 0 and 'skipped' in out


@pytest.mark.parametrize('same, status, message', [
    (True, 0, 'already loaded: nothing to do'),
    (False, 1, 'already loaded with another sha256')])
def test_a_loaded_manifest(night, database, capsys, same, status, message):
    path = night.manifest([night.frame('a')])
    manifest = lp.read_manifest(path)
    database.loads[manifest.uuid] = {
        'status': 'loaded',
        'manifest_sha256': manifest.sha256 if same else '0' * 64}
    result, out = run(capsys, path)
    assert result == status and message in out


def test_warnings_and_refused(night, capsys):
    refused = [{'rawfile': 'z.fits', 'rawpath': '/raw/z.fits',
                'current_product_uuid': 'u-old', 'lost': ['zero point']},
               {'sequence': 'obj_pol.fits', 'lost': ['refused input']}]
    path = night.manifest([], refused=refused,
                          warnings=['processed_pinned could not be read'])
    status, out = run(capsys, path)
    assert status == 0
    assert 'Manifest warnings: 1' in out
    assert 'processed_pinned could not be read' in out
    assert 'Refused by robo43 (nothing changes): 2' in out
    assert 'z.fits: lost the zero point; u-old stays current' in out
    assert 'obj_pol.fits: lost the refused input' in out
    assert lp.read_manifest(path).entries('warnings')


# -- file verification ------------------------------------------------------

def test_sha_mismatch_is_a_bad_derivative(night, database, capsys):
    frame = night.frame('a')
    frame['product']['sha256'] = '0' * 64
    path = night.manifest([frame])
    (bad,) = plan_of(path, database).issues['bad_files']
    assert (bad['category'], bad['request'], bad['kind'], bad['problem']) == (
        'bad derivative', 'frame', 'product', 'sha256 differs')
    status, out = run(capsys, path)
    assert status == 0 and '[bad derivative] product' in out


def test_missing_catalogue(night, database):
    frame = night.frame('a')
    (night.dir / 'a_cat.fits').unlink()
    plan = plan_of(night.manifest([frame]), database)
    (bad,) = plan.issues['bad_files']
    assert (bad['kind'], bad['problem']) == ('catalog', 'the file is missing')
    assert plan.catalogs[0]['action'] == 'no sources (bad)'
    assert plan.frames[0]['action'] == 'insert'


def test_header_uuid_mismatch(night, database):
    frame = night.frame('a')
    frame['product']['uuid'] = new_uuid()
    (bad,) = plan_of(night.manifest([frame]), database).issues['bad_files']
    assert bad['problem'].startswith('the header uuid is')


def test_a_product_without_uuid(night, database):
    frame = night.frame('a', catalog=False)
    frame['product']['uuid'] = None
    frame['current_product_uuid'] = None
    plan = plan_of(night.manifest([frame]), database)
    (bad,) = plan.issues['bad_files']
    assert bad['problem'] == 'the entry has no valid uuid'
    assert plan.frames[0]['action'] == 'insert'


def test_a_file_that_is_not_fits(night, database):
    frame = night.frame('a', catalog=False)
    path = night.dir / 'a_proc.fits.fz'
    path.write_bytes(b'junk')
    frame['product']['sha256'] = hashlib.sha256(b'junk').hexdigest()
    (bad,) = plan_of(night.manifest([frame]), database).issues['bad_files']
    assert bad['problem'].startswith('cannot read the file')


def test_superseded_folder_fallback(night, database):
    frame = night.frame('a')
    for kind, name in (('product', 'a_proc.fits.fz'),
                       ('catalog', 'a_cat.fits')):
        folder = night.dir / 'superseded' / frame[kind]['uuid']
        folder.mkdir(parents=True)
        (night.dir / name).rename(folder / name)
    # NOTE: the successor now holds the old name.
    night.product('a')
    manifest = lp.read_manifest(night.manifest([frame]))
    checks = lp.verify_files(manifest)
    assert [problem for _, problem in checks.values()] == [None, None]
    assert checks['frames', 0, 'product'][0].parent.parent.name == 'superseded'


def test_a_master_without_uuid_card(night, database):
    path = night.dir / 'calib' / 'mask.fits'
    write_primary(path, 'OTHER', 'x')
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    entry = {'path': str(path), 'sha256': sha, 'uuid': lp.content_uuid(sha),
             'cal_type': 'mask'}
    assert lp.verify_file('master', entry, night.dir) == (path, None)


def test_a_bad_master_is_noted_on_its_frames(night, database):
    master = night.master()
    frame = night.frame('a')
    frame['masters'] = {'bias': master['uuid'], 'flat': new_uuid()}
    master['sha256'] = '0' * 64
    plan = plan_of(night.manifest([frame], masters=[master]), database)
    (bad,) = plan.issues['bad_files']
    assert (bad['kind'], bad['request']) == ('master', 'master')
    notes = ' | '.join(plan.issues['notes'])
    assert f'bias master {master["uuid"]} is a bad file' in notes
    assert 'unknown flat master' in notes


@pytest.mark.parametrize('failflag, problem, category, request_kind', [
    (16, None, 'bad derivative', 'frame'),
    (1, None, 'bad raw', None),
    (2, None, 'bad raw', None),
    (16, 'suspect', 'bad raw', None),
    (16, 'corrupted', 'bad raw', None),
    (16, 'cleared', 'bad derivative', 'frame'),
])
def test_bad_raw_or_bad_derivative(night, database, failflag, problem,
                                   category, request_kind):
    frame = night.frame('a', status='failed', failflag=failflag,
                        catalog=False)
    (night.dir / 'a_proc.fits.fz').unlink()
    if problem:
        database.problems[frame['rawpath']] = problem
    plan = plan_of(night.manifest([frame]), database)
    (bad,) = plan.issues['bad_files']
    assert (bad['category'], bad['request']) == (category, request_kind)
    assert len(plan.issues.get('bad_raw', [])) == bool(failflag & 3)


def test_an_unreadable_raw_frame_without_product(night, capsys):
    frame = night.frame('a', status='failed', failflag=1, product=False)
    status, out = run(capsys, night.manifest([frame]))
    assert status == 0
    assert 'Bad raw frames (to be marked suspect in raw_problem): 1' in out
    assert 'HEADER_UNREADABLE' in out and 'Bad files: 0' in out


def test_bad_frame_entries_do_not_reject(night, database):
    good = night.frame('a')
    broken = {**night.frame('b'), 'status': 'fine'}
    plan = plan_of(night.manifest([good, broken, good]), database)
    assert len(plan.frames) == 1
    assert [e['problem'] for e in plan.issues['bad_entries']] == [
        "unknown \"status\" 'fine'", 'the rawpath is listed twice']


# -- older manifests --------------------------------------------------------

def replaced_night(night):
    """An older manifest whose product was replaced by a newer delivery."""
    old = night.frame('a', catalog=False)
    older = night.manifest([old], archived=True)
    new = night.frame('a', raw=False, catalog=False)
    newer = night.manifest([new], created=LATER, superseded=[{
        'uuid': old['product']['uuid'], 'kind': 'product',
        'path': old['product']['path'], 'sha256': old['product']['sha256'],
        'superseded_by': new['product']['uuid'], 'file_state': 'deleted'}])
    return older, newer, old


def test_a_stale_entry_of_an_older_manifest_is_skipped(night, database):
    older, newer, _ = replaced_night(night)
    plan = plan_of(older, database)
    assert not plan.newest and 'bad_files' not in plan.issues
    assert [s['problem'] for s in plan.issues['stale']] == ['sha256 differs']
    assert plan.frames[0]['action'] == 'skip (stale)'
    assert plan_of(newer, database).newest


def test_a_night_is_taken_in_order(night, database, capsys):
    older, newer, old = replaced_night(night)
    status, out = run(capsys, night.dir)
    assert status == 0
    assert out.index(str(older)) < out.index(f'Manifest {newer}')
    assert 'Stale entries skipped (older manifest): 1' in out
    assert (f'product {old["product"]["uuid"]} [deleted]: is_current -> '
            'false, file_state -> deleted') in out


def test_a_broken_older_manifest(night, capsys):
    night.manifest([night.frame('a')])
    (night.dir / 'manifests').mkdir()
    (night.dir / 'manifests' / 'x.json').write_text('{')
    status, out = run(capsys, night.dir)
    assert status == 1
    assert 'Rejected' in out and 'Frames: 1' in out


# -- superseded -------------------------------------------------------------

def moved_catalog(night, database, state='superseded', known=True):
    uid = new_uuid()
    old = night.catalog('a', uid)
    folder = night.dir / 'superseded' / uid
    folder.mkdir(parents=True)
    (night.dir / 'a_cat.fits').rename(folder / 'a_cat.fits')
    entry = {'uuid': uid, 'kind': 'catalog', 'path': old['path'],
             'sha256': old['sha256'], 'superseded_by': None,
             'file_state': state}
    if state == 'superseded':
        entry['moved_to'] = str(folder / 'a_cat.fits')
    if known:
        database.known['catalog'][uid] = {
            'is_current': True, 'frozen': False, 'sources_loaded': True}
    return entry


def test_moved_to(night, database):
    entry = moved_catalog(night, database)
    plan = plan_of(night.manifest([], superseded=[entry]), database)
    effect = plan.superseded[0]['effect']
    assert f'path -> {entry["moved_to"]}' in effect
    assert 'delete its sources' in effect
    assert plan.superseded[0]['drop_sources'] is True
    assert not plan.issues


@pytest.mark.parametrize('state', ['deleted', 'superseded', 'on-tape'])
@pytest.mark.parametrize('row, released, effect, drops', [
    ({}, False, 'delete its sources', True),
    ({}, True, 'sources kept (in a release)', False),
    ({'frozen': True}, False, 'sources kept (frozen)', False),
    ({'sources_loaded': False}, False, 'file_state -> ', False),
])
def test_the_sources_of_a_superseded_catalogue(night, database, row, released,
                                               effect, drops, state):
    entry = moved_catalog(night, database, state=state)
    database.known['catalog'][entry['uuid']].update(row)
    if released:
        database.released.add(entry['uuid'])
    plan = plan_of(night.manifest([], superseded=[entry]), database)
    assert effect in plan.superseded[0]['effect']
    assert plan.superseded[0]['drop_sources'] is drops


def test_a_released_catalogue_keeps_its_sources(night, database):
    entry = moved_catalog(night, database)
    database.released.add(entry['uuid'])
    plan = plan_of(night.manifest([], superseded=[entry]), database)
    assert 'sources kept (in a release)' in plan.superseded[0]['effect']


def test_moved_to_mismatch_is_a_bad_file(night, database):
    entry = moved_catalog(night, database)
    entry['sha256'] = '0' * 64
    plan = plan_of(night.manifest([], superseded=[entry]), database)
    (bad,) = plan.issues['bad_files']
    assert bad['path'] == entry['moved_to']
    assert 'path kept (bad file)' in plan.superseded[0]['effect']


def test_an_unknown_superseded_uuid_is_ignored(night, database):
    entry = moved_catalog(night, database, known=False)
    plan = plan_of(night.manifest([], superseded=[entry]), database)
    assert plan.superseded[0]['effect'] == 'not in the database: ignored'
    assert not plan.issues


def test_an_unknown_file_state(night, database):
    entry = moved_catalog(night, database, state='frozen-away')
    plan = plan_of(night.manifest([], superseded=[entry]), database)
    assert "unknown file_state 'frozen-away'" in plan.issues['notes'][0]
    assert 'file_state -> frozen-away' in plan.superseded[0]['effect']
    assert 'path ->' not in plan.superseded[0]['effect']


# -- raw mapping and is_current ---------------------------------------------

def raw_row(raw_id, raw_path, instrume='SPLUSINST', date_obs=None):
    return {'id': raw_id, 'rawfile': 'a.fits', 'instrume': instrume,
            'raw_path': raw_path, 'date_obs': date_obs}


@pytest.mark.parametrize('rows, instrume, expected', [
    ([raw_row(1, '/other/a.fits'), raw_row(2, '/raw/a.fits')], 'splusinst',
     (2, 'raw_path')),
    ([raw_row(1, '/x/20251107/a.fits'), raw_row(2, '/x/20251108/a.fits')],
     'SPLUSINST', (1, 'night')),
    ([raw_row(3, '/x/a.fits', date_obs='2025-11-08T11:59:00')], 'SPLUSINST',
     (3, 'night')),
    ([raw_row(3, '/x/a.fits', date_obs='2025-11-08T12:01:00')], 'SPLUSINST',
     (None, 'none of the 1 raw rows is of the night')),
    ([raw_row(1, '/x/20251107/a.fits'), raw_row(2, '/y/20251107/a.fits')],
     'SPLUSINST', (None, 'ambiguous: 2 raw rows of the night')),
    ([raw_row(1, '/raw/a.fits', 'Cam1')], 'SPLUSINST',
     (None, 'no raw row with this FILENAME and INSTRUME')),
    ([], 'SPLUSINST', (None, 'no raw row with this FILENAME and INSTRUME')),
    ([raw_row(1, '/x/20251107/a.fits')], None,
     (None, 'no instrume in the manifest and no row with this raw_path')),
])
def test_map_raw(rows, instrume, expected):
    assert lp.map_raw('a.fits', '/raw/a.fits', instrume, date(2025, 11, 7),
                      rows) == expected


def test_unmapped_frames_are_reported(night, database, capsys):
    frames = [night.frame('a', raw=False), night.frame('b', raw=False)]
    night.raw('b', 5, f'/x/{NIGHT}/b.fits')
    night.raw('b', 6, f'/y/{NIGHT}/b.fits')
    status, out = run(capsys, night.manifest(frames))
    assert status == 0
    assert 'Unmapped frames (raw_id NULL): 2' in out
    assert 'ambiguous: 2 raw rows' in out


def row(produuid, current=True, created=CREATED, frozen=False, sha='s'):
    return {'produuid': produuid, 'is_current': current, 'frozen': frozen,
            'manifest_created': utc(created), 'checksum_sha256': sha,
            'rawpath': '/raw/a.fits'}


@pytest.mark.parametrize('product, current, rows, expected', [
    ('p', 'p', [], ('insert', True)),
    ('p', 'p', [row('p')], ('update', True)),
    ('p', 'p', [row('old')], ('insert', True)),
    ('p', 'c', [row('c')], ('insert', False)),
    (None, 'c', [row('c')], ('insert', False)),
    (None, None, [row('old')], ('insert', True)),
    ('p', 'p', [row('new', created=LATER)], ('insert', False)),
    ('p', 'p', [row('p', False), row('new', created=LATER)], ('leave', False)),
    ('p', 'p', [row('p', frozen=True)], ('unchanged', True)),
    ('p', 'p', [row('p', frozen=True, sha='t')], ('insert', True)),
])
def test_frame_action(product, current, rows, expected):
    assert lp.frame_action(product, current, 's', rows,
                           utc('2025-11-08T12:00:00Z')) == expected


def test_a_current_product_never_loaded(night, database):
    frame = night.frame('a', status='failed', failflag=16, product=False)
    frame['current_product_uuid'] = new_uuid()
    plan = plan_of(night.manifest([frame]), database)
    assert 'was never loaded' in plan.issues['notes'][0]
    assert plan.frames[0]['current'] is False


# -- the database is only read ----------------------------------------------

class RecordingConnection:
    def __init__(self):
        self.statements, self.ended = [], []

    def execute(self, statement, parameters=None):
        self.statements.append(
            str(statement.compile(dialect=postgresql.dialect())))
        return []

    def rollback(self):
        self.ended.append('rollback')

    def commit(self):
        self.ended.append('commit')


class RecordingEngine:
    def __init__(self):
        self.conn = RecordingConnection()

    @contextmanager
    def connect(self):
        yield self.conn


class Everything:
    def has_table(self, name, schema=None):
        return True


def test_queries_run_in_a_read_only_transaction(monkeypatch):
    monkeypatch.setattr(lp, 'inspect', lambda conn: Everything())
    engine = RecordingEngine()
    uid = new_uuid()
    with lp.read_only(engine, 'dev') as db:
        db.load_record(uid)
        db.raw_rows({'a.fits'})
        db.raw_problems({'/raw/a.fits'})
        db.frame_rows({'/raw/a.fits'})
        for kind in lp.KIND_TABLES:
            db.rows_by_uuid(kind, {uid})
        db.current_sequences(date(2025, 11, 7))
        db.released_catalogs({uid})
        db.sequence_states({uid})
        db.released_sequences({uid})
        db.pipelines()
    first, *others = engine.conn.statements
    assert first == 'SET TRANSACTION READ ONLY'
    assert len(others) == 14
    assert all(s.lstrip().startswith('SELECT') for s in others)
    assert engine.conn.ended == ['rollback']


def test_absent_processed_tables_are_empty(monkeypatch):
    class Raw:
        def has_table(self, name, schema=None):
            return name == 'primary_table'
    monkeypatch.setattr(lp, 'inspect', lambda conn: Raw())
    engine = RecordingEngine()
    with lp.read_only(engine, 'dev') as db:
        assert db.load_record(new_uuid()) is None
        assert db.frame_rows({'x'}) == [] and db.current_sequences(None) == {}
    assert len(engine.conn.statements) == 1


# -- values as the columns take them ----------------------------------------

@pytest.mark.parametrize('column, value, expected', [
    ('nbadcol', 3, 3), ('nbadcol', 3.0, 3), ('nbadcol', 3.5, None),
    ('nbadcol', 40000, None), ('nbadcol', True, None), ('nbadcol', None, None),
    ('failflag', 1 << 31, 1 << 31), ('cr_npix', '7', None),
    ('gain_e_adu', 2, 2), ('gain_e_adu', float('nan'), None),
    ('gain_e_adu', float('inf'), None), ('gain_e_adu', 1e60, None),
    ('astrsolv', True, True), ('astrsolv', 'T', None),
    ('bunit', ' e-\x00 ', 'e-'), ('bunit', '  ', None),
    ('date_proc', '2025-11-08T10:00:00', utc('2025-11-08T10:00:00+00:00')),
    ('date_proc', 'today', None), ('date_proc', 5, None),
])
def test_column_value(column, value, expected):
    table = lp.build_processed('dev').processed_table
    assert lp.column_value(table.c[column].type, value) == expected


def test_clean_json():
    assert lp.clean_json({'a\x00': [float('nan'), 1, True, None, 'x\x00y',
                                    float('-inf')]}) == {
        'a': [None, 1, True, None, 'xy', None]}
    assert lp.json_value(None) is not None


@pytest.mark.parametrize('value, expected', [
    ('20251107', date(2025, 11, 7)), ('20251399', None), ('2025117', None),
    (20251107, None), (None, None)])
def test_as_night(value, expected):
    assert lp.as_night(value) == expected


# -- config_hash, instrume and the raw row ----------------------------------

def raw_pair(raw_path='/raw/a.fits'):
    return [raw_row(4, raw_path)]


@pytest.mark.parametrize('rawpath, instrume, header, expected', [
    ('/raw/a.fits', 'SPLUSINST', None, (4, 'SPLUSINST', '/raw/a.fits')),
    # without an instrume only the exact raw_path is trusted: the row's wins
    ('/raw/a.fits', None, 'other', (4, 'SPLUSINST', '/raw/a.fits')),
    # another path: the header's instrume allows the night rule
    ('/mnt/a.fits', None, 'SPLUSINST', (4, 'SPLUSINST', '/x/20251107/a.fits')),
    ('/mnt/a.fits', None, None, (None, None, '/mnt/a.fits')),
    ('/mnt/a.fits', None, 'Cam1', (None, 'Cam1', '/mnt/a.fits')),
])
def test_map_frame(rawpath, instrume, header, expected):
    rows = raw_pair('/raw/a.fits' if rawpath == '/raw/a.fits'
                    else '/x/20251107/a.fits')
    raw_id, _, own, raw_path = lp.map_frame(
        'a.fits', rawpath, instrume, header, date(2025, 11, 7), rows)
    assert (raw_id, own, raw_path) == expected


@pytest.mark.parametrize('instrume, nights, rows, expected', [
    ('splusinst', [date(2025, 11, 6), date(2025, 11, 7)],
     [raw_row(1, '/x/20251106/a.fits')], 1),
    ('SPLUSINST', [date(2025, 11, 7)],
     [raw_row(1, '/x/20251106/a.fits')], None),
    ('SPLUSINST', [date(2025, 11, 6), date(2025, 11, 7)],
     [raw_row(1, '/x/20251106/a.fits'), raw_row(2, '/x/20251107/a.fits')],
     None),
    (None, [date(2025, 11, 7)], [raw_row(1, '/x/20251107/a.fits')], None),
    ('SPLUSINST', None, [raw_row(1, '/x/20251107/a.fits')], None),
])
def test_map_input(instrume, nights, rows, expected):
    assert lp.map_input('a.fits', instrume, nights, rows) == expected


def with_headers(path, database):
    manifest = lp.read_manifest(path)
    checks = lp.verify_files(manifest)
    return lp.build_plan(manifest, 'dev', checks, database,
                         headers=lp.read_headers(manifest, checks))


def header_product(night, stem, uid=None, **cards):
    """A product whose SCI header also holds `cards`."""
    uid = uid or new_uuid()
    path = night.dir / f'{stem}_proc.fits.fz'
    header = fits.Header([('PRODUUID', uid), *cards.items()])
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(
        np.zeros((8, 8), np.float32), header=header, name='SCI')
    ]).writeto(path, overwrite=True)
    return entry_of(path, uid)


def frame_with_header(night, stem, **cards):
    frame = night.frame(stem, product=False)
    frame['product'] = header_product(night, stem, **cards)
    frame['current_product_uuid'] = frame['product']['uuid']
    return frame


@pytest.mark.parametrize('metrics, pipeline, expected', [
    ({'PIPECFG': 'm'}, {'config_hash': 'p'}, 'm'),
    ({'PIPECFG': None}, {'config_hash': 'p'}, 'p'),
    ({}, {}, 'h'),
])
def test_config_hash(night, database, metrics, pipeline, expected):
    frame = frame_with_header(night, 'a', PIPECFG='h')
    frame['metrics'] = metrics
    plan = with_headers(night.manifest([frame], pipeline=pipeline), database)
    assert plan.frames[0]['config_hash'] == expected
    assert plan.frames[0]['action'] == 'insert'


def test_instrume_of_the_raw_row_and_of_the_header(night, database):
    frames = [frame_with_header(night, 'a', INSTRUME='FROMHEADER'),
              frame_with_header(night, 'b', INSTRUME='FROMHEADER')]
    database.raw.pop()
    plan = with_headers(night.manifest(frames, drop=('instrume',)), database)
    assert [f['instrume'] for f in plan.frames] == ['SPLUSINST', 'FROMHEADER']


@pytest.mark.parametrize('drop, metrics, problem', [
    ((), {}, 'no config_hash'),
    (('instrume',), {'PIPECFG': 'abc'}, 'no instrume'),
    (('instrume',), {}, 'no config_hash and no instrume'),
])
def test_a_frame_without_config_or_instrume_is_a_bad_entry(
        night, database, drop, metrics, problem):
    frame = night.frame('a', raw=False)
    frame['metrics'] = metrics
    plan = with_headers(night.manifest([frame], drop=drop), database)
    (bad,) = plan.issues['bad_entries']
    assert bad['problem'].startswith(problem + ' in the manifest')
    assert plan.frames[0]['action'] == 'skip (bad entry)'
    assert plan.frames[0]['current'] is False
    assert plan.catalogs[0]['action'] == 'skip (bad entry)'


def test_nbadcol_comes_from_the_product_header(night, database):
    frame = frame_with_header(night, 'a', NBADCOL=3)
    frame['metrics'] = {'PIPECFG': 'abc', 'GAINVAL': 2.5, 'NSOURCES': 10}
    path = night.manifest([frame])
    plan = with_headers(path, database)
    table = lp.build_processed('dev').processed_table
    values = lp.frame_values(table, plan.manifest, plan.frames[0])
    assert (values['nbadcol'], values['gain_e_adu'], values['nsources']) == (
        3, 2.5, 10)
    assert values['proc_status'] == 'reduced'
    assert values['file_state'] == 'present'
    assert set(values) <= set(table.c.keys())


def test_a_header_that_cannot_be_read_gives_no_cards(night, monkeypatch):
    manifest = lp.read_manifest(night.manifest([night.frame('a')]))
    checks = lp.verify_files(manifest)

    def broken(path, cards):
        raise ValueError('bad card')
    monkeypatch.setattr(lp, 'header_values', broken)
    assert lp.read_headers(manifest, checks) == {0: {}}


def test_the_file_state_of_a_listed_file(night):
    frame = night.frame('a', catalog=False)
    product = frame['product']
    folder = night.dir / 'superseded' / product['uuid']
    folder.mkdir(parents=True)
    listed = night.dir / 'a_proc.fits.fz'
    assert lp.file_of((listed, None), product) == (str(listed), 'present')
    assert lp.file_of((folder / listed.name, None), product) == (
        str(folder / listed.name), 'superseded')
    assert lp.file_of((None, 'the file is missing'), product) == (
        str(listed), None)


# -- reprocessing requests --------------------------------------------------

def test_a_bad_derivative_of_a_mapped_frame_is_requested(night, database):
    frame = night.frame('a')
    (night.dir / 'a_cat.fits').unlink()
    plan = plan_of(night.manifest([frame]), database)
    (request,) = plan.requests
    assert (request['kind'], request['rawpath'], request['raw_id'],
            str(request['uuid']), request['instrume']) == (
        'frame', frame['rawpath'], 1, frame['catalog']['uuid'], 'SPLUSINST')
    assert request['reason'] == 'catalog: the file is missing'


def test_no_request_for_an_unmapped_frame(night, database, capsys):
    frame = night.frame('a', raw=False, catalog=False)
    (night.dir / 'a_proc.fits.fz').unlink()
    path = night.manifest([frame])
    plan = plan_of(path, database)
    assert plan.requests == []
    assert plan.issues['bad_files'][0]['request'] is None
    status, out = run(capsys, path)
    assert f'-> {lp.UNMAPPED_REQUEST}' in out


def test_masters_and_sequences_are_requested(night, database):
    master, sequence = night.master(), night.sequence()
    master['sha256'] = sequence['sha256'] = '0' * 64
    plan = plan_of(night.manifest([], masters=[master],
                                  sequences=[sequence]), database)
    assert [(r['kind'], r['rawpath'], r['raw_id']) for r in plan.requests] == [
        ('master', None, None), ('sequence', None, None)]


def test_no_request_for_a_bad_raw_or_stale_entry(night, database):
    frame = night.frame('a', status='failed', failflag=1, catalog=False)
    (night.dir / 'a_proc.fits.fz').unlink()
    assert plan_of(night.manifest([frame]), database).requests == []
    older, _, _ = replaced_night(night)
    assert plan_of(older, database).requests == []


def test_master_inputs(night, database):
    master = {**night.master(), 'inputs': [
        {'rawfile': 'b1.fits', 'accepted': True},
        {'rawfile': 'b2.fits', 'accepted': 'yes'}, {'accepted': False}]}
    plan = plan_of(night.manifest([], masters=[master]), database)
    assert plan.masters[0]['inputs'] == [('b1.fits', True), ('b2.fits', None)]
    assert plan.issues['bad_entries'] == [
        {'where': 'masters[0] inputs[2]', 'problem': 'no "rawfile"'}]


def test_a_master_that_a_later_manifest_replaces(night, database):
    master = night.master()
    older = night.manifest([], masters=[master], archived=True)
    night.manifest([], created=LATER, superseded=[{
        'uuid': master['uuid'], 'kind': 'master', 'path': master['path'],
        'sha256': master['sha256'], 'file_state': 'kept'}])
    assert plan_of(older, database).masters[0]['current'] is False


def test_moved_to_on_another_state_is_ignored(night, database):
    entry = moved_catalog(night, database, state='deleted')
    entry['moved_to'] = '/nowhere'
    plan = plan_of(night.manifest([], superseded=[entry]), database)
    assert 'moved_to is ignored' in plan.issues['notes'][0]
    assert plan.superseded[0]['moved_to'] is None
    assert 'path ->' not in plan.superseded[0]['effect']


def test_a_deleted_pinned_file_is_an_issue(night, database, capsys):
    uid = new_uuid()
    database.known['product'][uid] = {
        'is_current': True, 'frozen': True, 'rawpath': '/raw/a.fits'}
    path = night.manifest([], superseded=[{
        'uuid': uid, 'kind': 'product', 'path': '/old', 'sha256': 'x',
        'file_state': 'deleted'}])
    assert 'pinned file deleted' in plan_of(
        path, database).issues['pinned_deleted'][0]
    status, out = run(capsys, path)
    assert 'Pinned files deleted: 1' in out


def test_a_frozen_row_of_a_uuid_wins(monkeypatch):
    uid = new_uuid()
    db = lp.Database.__new__(lp.Database)
    monkeypatch.setattr(db, '_select', lambda *args: [
        {'produuid': uid, 'frozen': True}, {'produuid': uid, 'frozen': False}],
        raising=False)
    assert db.rows_by_uuid('product', {uid})[uid]['frozen'] is True


# -- the load without a database --------------------------------------------

@pytest.mark.parametrize('source, given, expected', [
    ('dev', None, 'dev'), (None, 'dev', 'dev'), ('dev', 'dev', 'dev'),
    ('dev', 'cyc', None), ('public', None, None), (None, None, None),
    (['dev'], None, None)])
def test_the_schema_of_a_rejection(source, given, expected):
    assert lp.schema_of({'source_schema': source}, given, {}) == expected


def test_a_rejection_needs_a_uuid_and_a_night(tmp_path):
    class Untouched:
        def begin(self):
            raise AssertionError('nothing may be written')
    for data in ({}, {'manifest_uuid': new_uuid()}, {'night': NIGHT}):
        lp.record_rejected(Untouched(), 'dev', tmp_path / 'manifest.json',
                           data, 'sha', 'why')


def test_salvage(tmp_path):
    path = tmp_path / 'm.json'
    for content, found in (('{', False), ('[1]', False), ('{"a": 1}', True)):
        path.write_text(content)
        assert bool(lp.salvage(path)) == found


def test_loading_a_night_without_manifest_is_skipped(tmp_path, capsys):
    assert lp.main([str(tmp_path)]) == 0
    assert 'skipped' in capsys.readouterr().out


def test_loading_a_path_that_does_not_exist(tmp_path, capsys):
    assert lp.main([str(tmp_path / 'none.json')]) == 2
    assert 'does not exist' in capsys.readouterr().err


def test_an_error_does_not_name_the_server():
    from sqlalchemy.exc import OperationalError
    error = OperationalError('SELECT 1', {}, Exception('host secret'))
    assert lp.describe_error(error) == 'OperationalError'
    assert lp.describe_error(KeyError('x')) == "KeyError: 'x'"


# -- catalogues and sources -------------------------------------------------

CSV = catalog_reader.CSV_COLUMNS


def parse(path):
    with fits.open(path) as hdul:
        return catalog_reader.read_catalog(hdul)


def spooled(path, directory):
    """The rows of the CSV of a catalogue, as {column: field}."""
    data = parse(path)
    data.spool(directory / 'sources.csv')
    with open(data.csv, newline='') as f:
        return data, [dict(zip(CSV, row, strict=True)) for row in csv.reader(f)]


def test_the_stored_columns_are_the_contract_without_the_derivable_ones():
    table = lp.build_processed('dev').processed_source
    assert set(CSV) == {c.name for c in table.columns} - {
        'cat_uuid', 'night', 'frame_id'}
    dropped = set(CONTRACT_COLUMNS) - set(CSV) - {'NUMBER'}
    assert set(CSV) - set(CONTRACT_COLUMNS) == {'number'}
    assert len(dropped) == 21
    assert all(name.startswith(('MAG_', 'MAGERR_')) for name in dropped)
    assert not any(name.endswith('_CAL') and name.startswith('MAG_')
                   for name in dropped)


def test_a_catalogue_is_parsed_and_spooled(tmp_path):
    path = tmp_path / 'a_cat.fits'
    nan, inf = np.nan, np.inf
    write_catalog(path, new_uuid(), values={
        'FWHM': [nan, inf, -inf],
        'DEC_deg': [-30.123456789012345, nan, 89.9],
        'GAIA_SOURCE_ID': [-1, 6123456789012345678, 7],
        'NUMBER': [3, 1, 2],
        'NSRC_FIT': [0, 300, -2],
        'FLUX_AUTO': [0.1, 3.4e38, 1e-45]},
        cards={'APCOR3': None, 'COMMENT': 'hello'})
    with fits.open(path) as hdul:
        assert hdul['CATALOG'].data['NUMBER'].dtype.str == '>i4'
    data, rows = spooled(path, tmp_path)
    assert (data.n_rows, data.missing, data.columns) == (3, [], None)
    assert data.ra_cen == pytest.approx(CENTRE[0], abs=1e-9)
    assert data.dec_cen == pytest.approx(CENTRE[1], abs=1e-9)
    assert data.cards['ZP'] == 25.123456 and data.cards['PHOTOMET'] is True
    assert data.cards['COMMENT'] == ['hello']
    assert [r['number'] for r in rows] == ['3', '1', '2']
    assert [r['FWHM'] for r in rows] == ['', '', '']
    assert [r['GAIA_SOURCE_ID'] for r in rows] == [
        '', '6123456789012345678', '7']
    assert [r['NSRC_FIT'] for r in rows] == ['0', '300', '-2']
    assert float(rows[0]['DEC_deg']) == -30.123456789012345
    assert rows[1]['DEC_deg'] == ''
    for row, value in zip(rows, [0.1, 3.4e38, 1e-45]):
        assert np.float32(row['FLUX_AUTO']) == np.float32(value)
    assert rows[2]['BP_RP_ZP'] == ''


def test_the_chunks_do_not_change_the_csv(tmp_path, monkeypatch):
    path = tmp_path / 'a_cat.fits'
    write_catalog(path, new_uuid(), n=11)
    whole = spooled(path, tmp_path)[1]
    monkeypatch.setattr(catalog_reader, 'CHUNK_ROWS', 4)
    assert spooled(path, tmp_path)[1] == whole and len(whole) == 11


def test_an_empty_catalogue(tmp_path):
    path = tmp_path / 'a_cat.fits'
    write_catalog(path, new_uuid(), values={
        name: np.zeros(0, DTYPES[form])
        for name, form in CONTRACT_COLUMNS.items()})
    data, rows = spooled(path, tmp_path)
    assert (data.n_rows, rows) == (0, [])


@pytest.mark.parametrize('array, column, expected', [
    (np.array([1, 40000, -40000], '>i4'), 'NSRC_FIT', [False, True, True]),
    (np.array([1, 2**31, -2**31], '>i8'), 'FLAGS', [False, True, False]),
    (np.array([1.0, 1.5, np.nan], '>f4'), 'FLAGS', [False, True, True]),
    (np.array([1, 2**63], '>u8'), 'GAIA_SOURCE_ID', [False, True]),
    (np.array([1.0, 1e39], '>f8'), 'X_IMAGE', [False, True]),
    (np.array([1.0, 1e39], '>f8'), 'RA_deg', [False, False]),
])
def test_what_a_column_cannot_hold_is_null(array, column, expected):
    type_ = lp.build_processed('dev').processed_source.c[column].type
    values, null, _ = catalog_reader.convert(array, type_)
    assert null.tolist() == expected
    assert values.dtype.isnative


def test_missing_optional_columns_are_one_issue_per_catalogue(night, database,
                                                              capsys,
                                                              tmp_path):
    frame = night.frame('a', catalog=False)
    frame['catalog'] = night.catalog('a', drop=('SKY_FIT', 'SNR', 'MAG_AUTO'))
    path = night.manifest([frame])
    plan = with_headers(path, database)
    (issue,) = plan.issues['missing_columns']
    assert issue['columns'] == ['SKY_FIT', 'SNR']
    assert plan.catalogs[0]['action'] == 'load'
    data, rows = spooled(night.dir / 'a_cat.fits', tmp_path)
    assert [r['SKY_FIT'] for r in rows] == ['', '', '']
    status, out = run(capsys, path)
    assert 'Catalogues lacking columns (stored NULL): 1' in out


@pytest.mark.parametrize('options, problem', [
    ({'drop': ('NUMBER',)}, 'missing required column(s): NUMBER'),
    ({'drop': ('RA_deg', 'DEC_deg')},
     'missing required column(s): RA_deg, DEC_deg'),
    ({'values': {'NUMBER': [1, 1, 2]}}, 'NUMBER has repeated values'),
    ({'extname': 'OTHER'}, 'no CATALOG table'),
])
def test_a_catalogue_without_what_is_required_is_a_bad_file(
        night, database, options, problem):
    frame = night.frame('a', catalog=False)
    frame['catalog'] = night.catalog('a', **options)
    plan = plan_of(night.manifest([frame]), database)
    (bad,) = plan.issues['bad_files']
    assert (bad['kind'], bad['problem'], bad['category']) == (
        'catalog', problem, 'bad derivative')
    assert plan.catalogs[0]['action'] == 'no sources (bad)'
    assert plan.frames[0]['action'] == 'insert'
    (request,) = plan.requests
    assert (request['kind'], str(request['uuid'])) == (
        'frame', frame['catalog']['uuid'])


def test_a_catalogue_is_read_once(night, database, monkeypatch, tmp_path):
    frame = night.frame('a')
    manifest = lp.read_manifest(night.manifest([frame]))
    reads, hashed = [], []
    read_bytes, sha = Path.read_bytes, lp.file_sha256

    def counting(path):
        reads.append(path.name)
        return read_bytes(path)
    monkeypatch.setattr(Path, 'read_bytes', counting)
    monkeypatch.setattr(lp, 'file_sha256',
                        lambda path: hashed.append(path.name) or sha(path))
    spool = tmp_path / 'spool'
    spool.mkdir()
    checks = lp.verify_files(manifest, spool)
    assert reads == ['a_cat.fits'] and hashed == ['a_proc.fits.fz']
    assert checks.catalogs[0].csv == spool / '0.csv'
    assert checks.catalogs[0].columns is None


@pytest.mark.parametrize('which', ['product', 'catalog'])
def test_sources_superseded_later_are_not_spooled(night, tmp_path, which):
    frame = night.frame('a')
    manifest = lp.read_manifest(night.manifest([frame]))
    checks = lp.verify_files(manifest, tmp_path, {frame[which]['uuid']})
    assert checks.catalogs[0].csv is None
    assert checks.catalogs[0].n_rows == 3
    assert not list(tmp_path.glob('*.csv'))


def test_a_full_disk_is_not_a_bad_catalogue(night, tmp_path):
    manifest = lp.read_manifest(night.manifest([night.frame('a')]))
    with pytest.raises(OSError):
        lp.verify_files(manifest, tmp_path / 'absent')


def test_a_dry_run_spools_nothing(night, database, capsys, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError('a dry run writes no file')
    monkeypatch.setattr(catalog_reader.CatalogData, 'spool', refuse)
    assert run(capsys, night.manifest([night.frame('a')]))[0] == 0


@pytest.mark.parametrize('known, cuid, puid, outdated, gone, expected', [
    (None, 'c', 'p', False, set(), 'load'),
    (None, 'c', 'p', True, set(), 'no sources (older manifest)'),
    (None, 'c', 'p', False, {'c'}, 'no sources (superseded later)'),
    (None, 'c', 'p', False, {'p'}, 'no sources (superseded later)'),
    ({'sources_loaded': True, 'frozen': False}, 'c', 'p', False, set(),
     'already loaded'),
    ({'sources_loaded': False, 'frozen': False}, 'c', 'p', False, set(),
     'load'),
    ({'sources_loaded': False, 'frozen': True}, 'c', 'p', False, set(),
     'already loaded'),
    ({'sources_loaded': False, 'frozen': False}, 'c', 'p', True, set(),
     'already loaded'),
])
def test_catalog_action(known, cuid, puid, outdated, gone, expected):
    assert lp.catalog_action(known, cuid, puid, outdated, gone) == expected


def test_a_catalogue_listed_twice(night, database):
    frames = [night.frame('a'), night.frame('b', catalog=False)]
    frames[1]['catalog'] = frames[0]['catalog']
    plan = plan_of(night.manifest(frames), database)
    assert [c['action'] for c in plan.catalogs] == [
        'load', 'skip (bad entry)']
    (bad,) = plan.issues['bad_entries']
    assert bad['problem'] == 'the catalogue uuid is listed twice'


def test_the_catalogue_columns_of_the_header(tmp_path):
    path = tmp_path / 'a_cat.fits'
    write_catalog(path, new_uuid())
    table = lp.build_processed('dev').processed_catalog
    values = lp.catalog_values(table, parse(path).cards)
    assert set(values) <= set(table.c.keys())
    assert (values['zp'], values['zpinst'], values['zpaper'],
            values['photomet'], values['zpsurfo'], values['imnaxis2'],
            values['exptime'], values['fluxunit']) == (
        25.123456, 20.0, '6.0', True, 2, 201, 60.0, 'electron')
    assert values['zpsf'] == [0.011, -0.007, 0.004, -0.002, 0.006]
    assert values['apcor'] == [-0.31, -0.12, -0.04, 0.0, None]
    assert values['apcore'] == [0.004, None, None, None, None]
    empty = lp.catalog_values(table, {})
    assert set(empty.values()) == {None}


@pytest.mark.parametrize('night_, expected', [
    (date(2025, 11, 7),
     ('processed_source_202511', date(2025, 11, 1), date(2025, 12, 1))),
    (date(2025, 12, 31),
     ('processed_source_202512', date(2025, 12, 1), date(2026, 1, 1))),
    (date(2026, 1, 1),
     ('processed_source_202601', date(2026, 1, 1), date(2026, 2, 1))),
])
def test_partition_of(night_, expected):
    assert lp.partition_of(night_) == expected


def test_source_tablespace():
    assert lp.source_tablespace({}) == 'pg_default'
    assert lp.source_tablespace({'processed': {}}) == 'pg_default'
    assert lp.source_tablespace(
        {'processed': {'source_tablespace': 'lnapgdb_proc'}}) == 'lnapgdb_proc'
    for name in ('/ssdsto1/pg', "x'; DROP", 5):
        with pytest.raises(lp.UsageError):
            lp.source_tablespace({'processed': {'source_tablespace': name}})


def test_copy_sources_adds_the_loader_columns(tmp_path):
    copied = []

    class Cursor:
        def copy_expert(self, statement, buffer):
            copied.append((statement, buffer.read().decode()))

        def close(self):
            pass

    class Connection:
        class connection:
            cursor = Cursor
    path = tmp_path / 'x.csv'
    path.write_bytes(b'1,2\n3,4\n')
    lp.copy_sources(Connection(), 'dev', 'u', date(2025, 11, 7), 9, path)
    ((statement, body),) = copied
    assert body == 'u,2025-11-07,9,1,2\nu,2025-11-07,9,3,4\n'
    assert statement.startswith(
        'COPY dev.processed_source ("cat_uuid", "night", "frame_id", '
        '"number", "RA_deg", "DEC_deg", ')
    path.write_bytes(b'')
    lp.copy_sources(Connection(), 'dev', 'u', date(2025, 11, 7), 9, path)
    assert len(copied) == 1


def test_a_copy_error_does_not_name_the_server():
    import psycopg2
    assert lp.describe_error(psycopg2.OperationalError('host secret')) == (
        'OperationalError')


# -- the spool ---------------------------------------------------------------

def devices(root, spool):
    """A stat that puts / on device `root` and the rest on `spool`."""
    return lambda path: SimpleNamespace(st_dev=root if path == '/' else spool)


@pytest.mark.parametrize('spool, kind, expected', [
    (1, 'ext4', 'is on the filesystem of /'),
    (2, 'ext4', None),
    (2, None, None),
    (2, 'tmpfs', 'is held in memory'),
    (2, 'ramfs', 'is held in memory'),
])
def test_spool_refusal(spool, kind, expected):
    assert SPOOL_REFUSAL('/spool', devices(1, spool),
                         lambda path: kind) == expected


def test_the_system_disk_is_refused_for_real():
    assert SPOOL_REFUSAL('/') == 'is on the filesystem of /'


def test_the_type_of_a_filesystem():
    assert lp.filesystem_type('/proc') == 'proc'


@pytest.mark.parametrize('target', ['night', 'manifest', 'absent'])
def test_a_load_refuses_the_system_disk(night, capsys, monkeypatch, target):
    path = night.manifest([night.frame('a')])
    chosen = {'night': night.dir, 'manifest': path,
              'absent': night.dir / 'none.json'}[target]
    monkeypatch.setattr(lp, 'spool_refusal', SPOOL_REFUSAL)
    monkeypatch.setattr(tempfile, 'tempdir', '/')

    def refuse():
        raise AssertionError('a refused load connects to nothing')
    monkeypatch.setattr(lp, 'make_engine', refuse)
    assert lp.main([str(chosen)]) == 2
    err = capsys.readouterr().err
    assert 'The spool directory / is on the filesystem of /' in err
    assert 'set TMPDIR' in err


def test_a_dry_run_needs_no_spool(night, capsys, monkeypatch):
    monkeypatch.setattr(lp, 'spool_refusal', lambda path: 'is refused')
    assert run(capsys, night.manifest([night.frame('a')]))[0] == 0


@pytest.fixture
def spool(tmp_path, monkeypatch):
    path = tmp_path / 'spool'
    path.mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(path))
    return path


def test_only_the_spools_of_this_process_are_removed(spool):
    mine = spool / f'{lp.spool_prefix()}abc'
    other = spool / f'load_processed_{os.getpid() + 1}_abc'
    for path in (mine, other):
        path.mkdir()
        (path / '0.csv').write_text('x')
    lp.remove_spools()
    assert list(spool.iterdir()) == [other]


@pytest.mark.parametrize('error', [KeyboardInterrupt, SystemExit, RuntimeError])
def test_no_spool_is_left_however_a_load_ends(night, database, spool,
                                              monkeypatch, error):
    def fail(*args):
        Path(tempfile.mkdtemp(prefix=lp.spool_prefix()), '0.csv').touch()
        raise error('stop')
    monkeypatch.setattr(lp, 'load_one', fail)
    night.manifest([night.frame('a')])
    with pytest.raises(error):
        lp.load(night.dir, None, False, {})
    assert list(spool.iterdir()) == []


@pytest.mark.parametrize('number', [signal.SIGTERM, signal.SIGHUP])
def test_a_stop_signal_becomes_an_exit(number):
    before = signal.getsignal(number)
    with pytest.raises(SystemExit) as stopped:
        with lp.exit_on_signals():
            os.kill(os.getpid(), number)
            time.sleep(1)
    assert stopped.value.code == 128 + number
    assert signal.getsignal(number) == before


# -- polarimetry -------------------------------------------------------------

def one_sequence(night, database, entry, **top):
    """(plan, item of the sequence) of a manifest with that one sequence."""
    path = night.manifest([], sequences=[entry], **top)
    plan = plan_of(path, database)
    return plan, plan.sequences[0]


def csv_rows(data, name):
    return [dict(zip(lp.COPY_COLUMNS[name], row)) for row in csv.reader(
        data.csv(name).decode().splitlines())]


def test_a_sequence_product_is_read(night, database):
    plan, item = one_sequence(night, database, night.sequence())
    data = item['data']
    assert data.counts == {'POLSRC': 3, 'POLAPER': 6, 'POLPOS': 48,
                           'POLFRAME': 8}
    assert data.missing == [] and data.cards['POLSIGN'] == -1
    assert (item['action'], item['current'], item['children']) == (
        'insert', True, 'load')
    assert item['raw_ids'] == list(range(1000, 1008))
    assert plan.issues == {}

    assert [f['frame'] for f in data.frames] == list(range(8))
    frame = data.frames[1]
    assert (frame['rawfile'], frame['psi'], frame['position'], frame['used'],
            frame['dy']) == ('obj1.fits', 22.5, 1, True, None)

    source = csv_rows(data, 'POLSRC')[0]
    assert (source['pair_id'], source['target'], source['v'], source['ra'],
            source['dec']) == ('1', 't', '', '', '')
    # NOTE: big-endian in the file; every digit of a double comes back
    assert float(source['q']) == pol_true(1, 0)[0]
    assert float(source['x_upper']) == 70.0
    bad = [r for r in csv_rows(data, 'POLPOS') if r['flux_e'] == '']
    assert [(r['pair_id'], r['aper_px'], r['frame'], r['in_k'], r['z'],
             r['sky_o'], r['sky_e']) for r in bad] == [
        ('3', '3.0', '7', 'f', '', '', '10.5')]


def test_a_failed_product_has_empty_tables(night, database):
    plan, item = one_sequence(night, database, night.sequence(n_pairs=0))
    assert item['data'].counts == {'POLSRC': 0, 'POLAPER': 0, 'POLPOS': 0,
                                   'POLFRAME': 8}
    assert item['data'].csv('POLPOS') == b'' and item['current']
    assert plan.issues.get('bad_files') is None


def test_absent_columns_are_null(night, database):
    entry = night.sequence(drop=('POLSRC.ra', 'POLFRAME.rawfile',
                                 'POLPOS.sky_e'))
    plan, item = one_sequence(night, database, entry)
    assert item['data'].missing == ['POLSRC.ra', 'POLPOS.sky_e',
                                    'POLFRAME.rawfile']
    assert csv_rows(item['data'], 'POLSRC')[0]['ra'] == ''
    assert item['data'].frames[0]['rawfile'] is None
    assert item['raw_ids'] == [None] * 8
    assert plan.issues['missing_pol_columns'][0]['uuid'] == entry['uuid']
    assert len(plan.issues['unmapped_polframes'][0]['rawfiles']) == 8


def repeated(night):
    rows = pol_rows(2, [f'obj{i}.fits' for i in range(8)])
    return {'rows': {'POLPOS': rows['POLPOS'] + rows['POLPOS'][:1]}}


@pytest.mark.parametrize('options, message', [
    (lambda n: {'drop': ('POLPOS',)}, 'no POLPOS table'),
    (lambda n: {'drop': ('POLAPER.aper_px',)},
     'POLAPER has no usable column aper_px'),
    (lambda n: {'drop': ('POLSRC.id',)}, 'POLSRC has no usable column id'),
    (repeated, 'POLPOS: repeated rows of id, aper_px, frame'),
], ids=['table', 'aperture', 'id', 'repeated'])
def test_a_bad_sequence_file(night, database, options, message):
    entry = night.sequence(**options(night))
    plan, item = one_sequence(night, database, entry)
    (bad,) = plan.issues['bad_files']
    assert (bad['problem'], bad['request']) == (message, 'sequence')
    assert (item['action'], item['children'], item['data']) == (
        'insert', 'none (bad file)', None)
    assert item['file_state'] is None and item['path'] == entry['path']
    assert [(r['kind'], str(r['uuid']), r['rawpath'])
            for r in plan.requests] == [('sequence', entry['uuid'], None)]


def test_a_sequence_without_a_uuid_is_not_requested(night, database):
    entry = {**night.sequence(), 'uuid': None}
    plan, item = one_sequence(night, database, entry)
    assert (item['action'], item['current']) == ('insert attempt', False)
    assert plan.requests == []
    assert plan.issues['bad_files'][0]['not_requested'] == lp.NO_UUID_REQUEST


def test_named_attempts(night, database):
    entry = night.sequence()
    path = night.manifest([], sequences=[
        {**entry, 'name': 'obj_pol.fits'},
        night.attempt('b', file='b0'), night.attempt('b', file='b8'),
        night.attempt('b', file='b8'), night.attempt(file='obj')])
    plan = plan_of(path, database)
    assert [(s['name'], s['action'], s['current'], s['attempt_no'])
            for s in plan.sequences] == [
        ('obj_pol.fits', 'insert', True, None),
        ('b0_pol.fits', 'insert attempt', True, None),
        ('b8_pol.fits', 'insert attempt', True, None),
        ('obj_pol.fits', 'insert attempt', True, None)]
    assert [i['problem'] for i in plan.issues['bad_entries']] == [
        'the attempt b8_pol.fits is listed twice']
    assert 'notes' not in plan.issues


@pytest.mark.parametrize('entry, expected', [
    ({}, (None, None)),
    ({'name': 'a_pol.fits', 'path': None}, ('a_pol.fits', None)),
    ({'path': '/x/a_pol.fits'}, ('a_pol.fits', None)),
    ({'name': 'a_pol.fits', 'path': '/x/a_pol.fits'}, ('a_pol.fits', None)),
    ({'name': 'b_pol.fits', 'path': '/x/a_pol.fits'},
     ('a_pol.fits', 'b_pol.fits')),
    ({'name': 3, 'path': ''}, (None, None)),
])
def test_the_name_of_a_sequence(entry, expected):
    assert lp.sequence_name(entry) == expected


def test_a_name_that_is_not_that_of_the_path(night, database):
    entry = {**night.sequence(), 'name': 'other_pol.fits'}
    plan, item = one_sequence(night, database, entry)
    assert (item['name'], item['action'], item['children']) == (
        'obj_pol.fits', 'insert', 'load')
    (note,) = plan.issues['notes']
    assert 'other_pol.fits is not the file name of "path"' in note


@pytest.mark.parametrize('key, outdated', [
    (lambda i: 'obj_pol.fits', True),
    (lambda i: ('attempt', 'obj_pol.fits'), True),
    (lambda i: ('unnamed', i), True),
    (lambda i: i, False),
    (lambda i: ('attempt', 'other_pol.fits'), False),
], ids=['product', 'attempt', 'unnamed', 'identity', 'other'])
def test_the_order_guard_of_a_named_attempt(night, database, key, outdated):
    identity = lp.sequence_identity('obj', 'r', None, list(range(8)))
    database.sequences = {key(identity): utc('2025-12-01T00:00:00+00:00')}
    _, item = one_sequence(night, database, night.attempt(file='obj'))
    assert (item['outdated'], item['current']) == (outdated, not outdated)


def test_the_attempts_of_robo43_are_named(night, database, monkeypatch):
    monkeypatch.setattr(sys, 'dont_write_bytecode', True)
    writer = pytest.importorskip('robo43.products.manifest')
    rows = ['status,uuid,product,object,filter,positions,instrume']
    rows += [f'failed,,/x/polarimetry/{stem}_pol.fits,obj,r,"0,1,2,3",'
             'SPLUSINST' for stem in ('obj0', 'obj8')]
    (night.dir / 'polarimetry_status.csv').write_text('\n'.join(rows) + '\n')
    entries = writer._sequence_entries(night.dir)
    if not all('name' in entry for entry in entries):
        pytest.skip('robo43 before contract 1.9.1')
    plan = plan_of(night.manifest([], sequences=entries), database)
    assert [(s['name'], s['action'], s['current'], s['attempt_no'])
            for s in plan.sequences] == [
        ('obj0_pol.fits', 'insert attempt', True, None),
        ('obj8_pol.fits', 'insert attempt', True, None)]


def test_attempts_and_duplicates(night, database):
    entry = night.sequence()
    path = night.manifest([], sequences=[
        entry, entry, night.attempt('b'), night.attempt('b'),
        night.attempt('c', current=entry['uuid'])])
    plan = plan_of(path, database)
    assert [(s['object'], s['action'], s['current'], s['children'],
             s['attempt_no']) for s in plan.sequences] == [
        ('obj', 'insert', True, 'load', None),
        ('b', 'insert attempt', True, None, 0),
        ('b', 'insert attempt', True, None, 1),
        ('c', 'insert attempt', False, None, 0)]
    assert [i['problem'] for i in plan.issues['bad_entries']] == [
        'the sequence uuid is listed twice']
    assert 'never loaded' not in ' '.join(plan.issues['notes'])


@pytest.mark.parametrize('state, data, outdated, gone, earlier, expected', [
    (None, None, False, False, False, 'none (bad file)'),
    (None, 1, True, False, False, 'none (older manifest)'),
    (None, 1, False, True, False, 'none (superseded later)'),
    (None, 1, False, False, False, 'load'),
    (None, 1, False, False, True, 'already loaded'),
    ((False, 'x', False), 1, False, False, False, 'load'),
    ((True, 'x', False), 1, False, False, False, 'already loaded'),
    ((True, 'old', False), 1, False, False, False, 'load'),
    ((True, 'old', True), 1, False, False, False, 'kept (in a release)'),
    ((False, 'old', True), 1, False, False, False, 'load'),
])
def test_what_happens_to_the_rows(state, data, outdated, gone, earlier,
                                  expected):
    if state:
        state = dict(zip(('has_children', 'sha256', 'released'), state))
    assert lp.children_action(state, data, outdated, gone, earlier,
                              'x') == expected


@pytest.mark.parametrize('created, expected', [
    ('2025-11-01T00:00:00+00:00', ('insert', True, 'load')),
    ('2025-12-01T00:00:00+00:00', ('insert', False,
                                   'none (older manifest)'))])
def test_the_order_guard_of_sequences(night, database, created, expected):
    database.sequences = {'obj_pol.fits': utc(created)}
    _, item = one_sequence(night, database, night.sequence())
    assert (item['action'], item['current'], item['children']) == expected


def test_a_newer_current_attempt_outdates_an_attempt(night, database):
    identity = lp.sequence_identity('obj', 'r', None, list(range(8)))
    database.sequences = {identity: utc('2025-12-01T00:00:00+00:00')}
    _, item = one_sequence(night, database, night.attempt())
    assert (item['current'], item['outdated']) == (False, True)


@pytest.mark.parametrize('released', [False, True])
def test_a_superseded_sequence(night, database, capsys, released):
    old = new_uuid()
    database.known['sequence'][old] = {'uuid': old, 'is_current': True}
    if released:
        database.released_seqs = {old}
    path = night.manifest([], superseded=[
        {'uuid': old, 'kind': 'sequence', 'path': '/a_pol.fits',
         'sha256': 'x', 'file_state': 'deleted'}])
    plan = plan_of(path, database)
    assert plan.superseded[0]['drop_children'] is not released
    assert bool(plan.issues.get('pinned_deleted')) is released
    out = run(capsys, path)[1]
    assert ('rows kept (in a release)' if released
            else 'delete its polarimetry rows') in out


def test_the_dry_run_counts_the_rows_of_each_sequence(night, database,
                                                      capsys):
    entry = night.sequence()
    path = night.manifest([], sequences=[entry, night.attempt('b')])
    status, out = run(capsys, path)
    assert status == 0
    assert ('Sequences: 2 (insert 1, insert attempt 1); to load: 8 polframe, '
            '3 polsrc, 6 polaper, 48 polpos') in out
    assert (f'  {entry["uuid"]} [insert; rows: load]: 8 polframe, 3 polsrc, '
            '6 polaper, 48 polpos') in out
    assert '  attempt b r [insert attempt]' in out


def test_a_product_of_robo43(night, database, monkeypatch):
    monkeypatch.setattr(sys, 'dont_write_bytecode', True)
    uid = new_uuid()
    path = night.dir / 'polarimetry' / 'obj_pol.fits'
    write_robo43_pol(path, uid)
    entry = {**night.attempt(), **entry_of(path, uid), 'current_uuid': uid}
    plan, item = one_sequence(night, database, entry)
    data = item['data']
    assert data.counts == {'POLSRC': 2, 'POLAPER': 6, 'POLPOS': 48,
                           'POLFRAME': 8}
    assert data.missing == [] and plan.issues.get('bad_files') is None
    positions = [{k: None if v == '' else float(v)
                  for k, v in row.items() if k != 'in_k'}
                 for row in csv_rows(data, 'POLPOS')]
    for source in csv_rows(data, 'POLSRC'):
        q, u, n = stokes_from(
            [r for r in positions
             if (r['pair_id'], r['aper_px']) == (float(source['pair_id']),
                                                 float(source['aper_px']))],
            float(source['k']))
        assert n == int(source['n_pos'])
        assert abs(q - QINST - float(source['q'])) < 1e-9
        assert abs(u - UINST - float(source['u'])) < 1e-9


# -- pipeline versions -------------------------------------------------------

def identity(**values):
    """A processed_pipeline identity; the values not given are None."""
    return tuple(values.get(name) for name in lp.PIPELINE_CARDS)


def old_stamps(uid, stamps, state='deleted', moved=None):
    """The superseded entries of the two stamps of the product `uid`."""
    return [{'uuid': uid, 'kind': 'stamp', 'path': stamps[name]['path'],
             'sha256': stamps[name]['sha256'], 'file_state': state,
             **({'moved_to': moved[name]} if moved else {})}
            for name in lp.STAMPS]


FRAME_IDENTITY = identity(
    pipename='robo43', pipemode='photometry', pipever='0.6.0',
    pipegit='abc1234', pipetag='deliver/abc1234', pipecfg='cfg1',
    instpsha='psha')


@pytest.mark.parametrize('metrics, cards, options, expected', [
    (CODE, None, {}, FRAME_IDENTITY),
    # POLCFG counts for sequences only
    ({**CODE, 'POLCFG': 'p'}, None, {}, FRAME_IDENTITY),
    ({'PIPEVER': '1', 'POLCFG': 'p'}, None, {'polarimetry': True},
     identity(pipever='1', polcfg='p')),
    # before 1.9 there is no PIPEMODE, and none is made up
    ({'PIPEGIT': 'g'}, None, {'mode': 'photometry'}, identity(pipegit='g')),
    ({'PIPEGIT': 'g', 'PIPEMODE': 'polarimetry'}, None,
     {'mode': 'photometry'},
     identity(pipegit='g', pipemode='photometry')),
    # the header where the metrics say nothing
    (None, {'PIPEGIT': 'h', 'PIPECFG': 'c'}, {},
     identity(pipegit='h', pipecfg='c')),
    ({'PIPEGIT': 'm'}, {'PIPEGIT': 'h'}, {}, identity(pipegit='m')),
    # no code named: no row
    (None, None, {}, None),
    ({}, None, {}, None),
    (dict.fromkeys(MASTER_CODE), None, {}, None),
    ({'PIPECFG': 'c', 'INSTPSHA': 's'}, None, {}, None),
    ('not an object', None, {}, None),
])
def test_pipeline_identity(metrics, cards, options, expected):
    assert lp.pipeline_identity(metrics, cards, **options) == expected


def code_night(night):
    """Frames, their catalogues, masters and a sequence of one code."""
    frames = [night.frame('a'), night.frame('b')]
    for frame in frames:
        frame['metrics'] = dict(CODE)
        frame['product'].update(config='/a/configs/cfg1.toml',
                                profile='/a/profiles/psha.toml')
    masters = [{**night.master('new'), 'metrics': dict(MASTER_CODE)},
               {**night.master('old'), 'metrics': None},
               {**night.master('older'),
                'metrics': dict.fromkeys(MASTER_CODE)}]
    sequence = night.sequence()
    sequence['metrics'] = {**CODE, 'PIPEMODE': 'polarimetry', 'POLCFG': 'pol1'}
    return frames, masters, sequence


def test_the_pipeline_rows_of_a_manifest(night, database):
    frames, masters, sequence = code_night(night)
    plan = plan_of(night.manifest(frames, masters=masters,
                                  sequences=[sequence]), database)
    calibration = identity(pipename='robo43', pipemode='calibration',
                           pipever='0.6.0', pipegit='abc1234')
    polarimetry = identity(**{
        **dict(zip(lp.PIPELINE_CARDS, FRAME_IDENTITY)),
        'pipemode': 'polarimetry', 'polcfg': 'pol1'})
    assert set(plan.pipelines) == {FRAME_IDENTITY, calibration, polarimetry}
    assert [f['pipeline'] for f in plan.frames] == [FRAME_IDENTITY] * 2
    assert [c['pipeline'] for c in plan.catalogs] == [FRAME_IDENTITY] * 2
    assert [m['pipeline'] for m in plan.masters] == [calibration, None, None]
    assert plan.sequences[0]['pipeline'] == polarimetry
    assert plan.pipelines[FRAME_IDENTITY] == {
        'config_snapshot': '/a/configs/cfg1.toml',
        'polarimetry_config_snapshot': None,
        'profile_snapshot': '/a/profiles/psha.toml'}
    assert plan.pipelines[polarimetry]['polarimetry_config_snapshot'] == (
        sequence['polarimetry_config'])
    assert set(plan.pipelines[calibration].values()) == {None}
    assert len(plan.new_pipelines()) == 3 and plan.issues == {}


def test_a_polarimetry_frame_has_a_photometry_catalogue(night, database):
    frame = night.frame('a')
    frame['metrics'] = {**CODE, 'PIPEMODE': 'polarimetry'}
    plan = plan_of(night.manifest([frame]), database)
    assert plan.frames[0]['pipeline'][1] == 'polarimetry'
    assert plan.catalogs[0]['pipeline'] == FRAME_IDENTITY
    assert len(plan.pipelines) == 2


def test_rows_that_are_not_written_use_no_pipeline(night, database):
    frame = night.frame('a')
    frame['metrics'] = dict(CODE)
    master = {**night.master(), 'metrics': dict(MASTER_CODE)}
    database.known['master'][master['uuid']] = {'uuid': master['uuid']}
    database.known['catalog'][frame['catalog']['uuid']] = {
        'cat_uuid': frame['catalog']['uuid'], 'sources_loaded': True,
        'frozen': False}
    database.frames = [row(frame['product']['uuid'],
                           created='2025-12-01T00:00:00+00:00')]
    database.frames[0]['rawpath'] = frame['rawpath']
    plan = plan_of(night.manifest([frame], masters=[master]), database)
    assert plan.frames[0]['action'] == 'leave'
    assert plan.pipelines == {}


def test_the_dry_run_names_the_pipeline_rows_to_add(night, database, capsys):
    frame = night.frame('a')
    frame['metrics'] = dict(CODE)
    path = night.manifest([frame])
    out = run(capsys, path)[1]
    assert 'Pipeline versions: 1 used, 1 to add' in out
    assert ('  add robo43 photometry 0.6.0, PIPEGIT abc1234, PIPETAG '
            'deliver/abc1234, PIPECFG cfg1, INSTPSHA psha') in out
    database.pipeline_rows = {FRAME_IDENTITY: {}}
    out = run(capsys, path)[1]
    assert 'Pipeline versions: 1 used, 0 to add' in out
    assert '  add ' not in out


def test_a_version_is_added_once_in_a_night(night, database, capsys):
    frame = night.frame('a', catalog=False)
    frame['metrics'] = dict(CODE)
    night.manifest([frame], archived=True)
    other = night.frame('b', catalog=False)
    other['metrics'] = dict(CODE)
    night.manifest([other], created=LATER)
    out = run(capsys, night.dir)[1]
    assert 'Pipeline versions: 1 used, 1 to add' in out
    assert 'Pipeline versions: 1 used, 0 to add' in out


def test_a_manifest_of_1_8(night, database, capsys):
    """No stamps, no PIPENAME, PIPEMODE or PIPETAG, no master metrics."""
    frame = night.frame('a')
    frame['metrics'] = {'PIPEVER': '0.2.0.dev0', 'PIPEGIT': 'old',
                        'PIPECFG': 'c', 'INSTPSHA': 's'}
    path = night.manifest([frame], masters=[night.master()])
    plan = plan_of(path, database)
    old = identity(pipever='0.2.0.dev0', pipegit='old', pipecfg='c',
                   instpsha='s')
    assert list(plan.pipelines) == [old]
    assert plan.frames[0]['stamps'] == {} and plan.issues == {}
    assert 'Stamp files: none' in run(capsys, path)[1]


# -- stamps ------------------------------------------------------------------

def stamped(night, stem='a'):
    frame = night.frame(stem, catalog=False)
    frame['stamps'] = night.stamps(stem)
    return frame


def test_the_stamps_of_a_frame(night, database, capsys):
    frame = stamped(night)
    path = night.manifest([frame])
    values = plan_of(path, database).frames[0]['stamps']
    for name in lp.STAMPS:
        listed = frame['stamps'][name]
        assert [values[f'{name}_{key}'] for key in (
            'path', 'sha256', 'width', 'height')] == [
            listed[key] for key in ('path', 'sha256', 'width', 'height')]
    assert (values['stamp_stretch'], values['stamp_orientation'],
            values['stamp_file_state']) == ('asinh', 'north-up', 'present')
    out = run(capsys, path)[1]
    assert 'Stamp files: verified 2' in out and 'with 0 issues' in out


def test_stamps_kept_under_superseded(night, database):
    frame = stamped(night)
    moved = night.keep_stamps(frame['product']['uuid'], frame['stamps'])
    values = plan_of(night.manifest([frame]), database).frames[0]['stamps']
    assert values['stamp_file_state'] == 'superseded'
    assert values['thumb_path'] == moved['thumb']


@pytest.mark.parametrize('how, problem', [
    ('missing', 'the file is missing'), ('changed', 'sha256 differs'),
    ('no entry', 'no entry'), ('no sha256', 'the entry has no sha256')])
def test_a_bad_stamp_is_only_an_issue(night, database, capsys, how, problem):
    frame = stamped(night)
    preview = Path(frame['stamps']['preview']['path'])
    if how == 'missing':
        preview.unlink()
    elif how == 'changed':
        preview.write_bytes(b'other')
    elif how == 'no entry':
        del frame['stamps']['preview']
    else:
        frame['stamps']['preview']['sha256'] = None
    path = night.manifest([frame])
    plan = plan_of(path, database)
    (bad,) = plan.issues['bad_stamps']
    assert (bad['uuid'], bad['stamp'], bad['problem']) == (
        frame['product']['uuid'], 'preview', problem)
    assert set(plan.issues) == {'bad_stamps'} and plan.requests == []
    assert plan.frames[0]['action'] == 'insert'
    values = plan.frames[0]['stamps']
    assert values['stamp_file_state'] is None
    assert values['thumb_path'] == frame['stamps']['thumb']['path']
    status, out = run(capsys, path)
    assert status == 0 and 'Stamp files: bad 1, verified 1' in out
    assert 'Bad stamps (no request; report to robo43): 1' in out


def test_stamps_that_are_not_an_object(night, database):
    frame = night.frame('a', catalog=False)
    frame['stamps'] = 'none'
    plan = plan_of(night.manifest([frame]), database)
    assert plan.frames[0]['stamps'] == {}
    assert plan.frames[0]['action'] == 'insert'
    assert 'bad_entries' not in plan.issues
    assert plan.issues['bad_stamps'][0]['problem'] == (
        '"stamps" is not an object')


def test_a_stale_stamp_of_an_older_manifest(night, database):
    frame = stamped(night)
    Path(frame['stamps']['thumb']['path']).write_bytes(b'of a newer version')
    older = night.manifest([frame], archived=True)
    night.manifest([], created=LATER)
    plan = plan_of(older, database)
    assert plan.frames[0]['stamps'] == {} and 'bad_stamps' not in plan.issues
    assert [(i['kind'], i['problem']) for i in plan.issues['stale']] == [
        ('stamp (thumb)', 'sha256 differs')]


def stamp_row(night, database, stem='a', frozen=False):
    """A loaded product with stamps: (uuid, stamps)."""
    uid, stamps = new_uuid(), night.stamps(stem)
    database.known['stamp'][uid] = {
        'produuid': uid, 'is_current': True, 'frozen': frozen,
        'thumb_path': stamps['thumb']['path'],
        'preview_path': stamps['preview']['path']}
    return uid, stamps


@pytest.mark.parametrize('state', ['deleted', 'superseded', 'on-tape'])
def test_a_superseded_stamp(night, database, capsys, state):
    uid, stamps = stamp_row(night, database)
    moved = (night.keep_stamps(uid, stamps) if state == 'superseded'
             else None)
    path = night.manifest([], superseded=old_stamps(uid, stamps, state, moved))
    plan = plan_of(path, database)
    assert 'bad_entries' not in plan.issues and plan.requests == []
    assert [(s['kind'], s['name'], s['moved_to']) for s in plan.superseded] == [
        ('stamp', f'a_proc_{name}.png', moved and moved[name])
        for name in lp.STAMPS]
    out = run(capsys, path)[1]
    assert f'a_proc_thumb.png: stamp_file_state -> {state}' in out
    assert ('path -> ' in out) is (state == 'superseded')


def test_a_moved_stamp_that_does_not_verify(night, database):
    uid, stamps = stamp_row(night, database, frozen=True)
    moved = night.keep_stamps(uid, stamps)
    Path(moved['thumb']).write_bytes(b'damaged')
    path = night.manifest([], superseded=old_stamps(uid, stamps, 'superseded',
                                                    moved))
    plan = plan_of(path, database)
    assert [s['moved_to'] for s in plan.superseded] == [None, moved['preview']]
    assert plan.requests == [] and set(plan.issues) == {'bad_stamps'}
    assert plan.issues['bad_stamps'][0]['problem'] == 'sha256 differs'


def test_a_deleted_pinned_stamp(night, database):
    uid, stamps = stamp_row(night, database, frozen=True)
    plan = plan_of(night.manifest([], superseded=old_stamps(uid, stamps)),
                   database)
    assert len(plan.issues['pinned_deleted']) == 2


def test_superseded_stamps_that_match_nothing(night, database):
    uid, stamps = stamp_row(night, database)
    database.known['stamp'][uid].update(thumb_path=None, preview_path=None)
    unknown = old_stamps(new_uuid(), stamps)[0]
    no_path = {**old_stamps(uid, stamps)[0], 'path': None}
    plan = plan_of(night.manifest([], superseded=[
        *old_stamps(uid, stamps), unknown, no_path]), database)
    assert [s['effect'] for s in plan.superseded] == [
        'no stored stamp a_proc_thumb.png: ignored',
        'no stored stamp a_proc_preview.png: ignored',
        'not in the database: ignored']
    assert plan.issues['bad_entries'][0]['problem'] == 'no "path"'


def test_a_stamp_entry_replaces_no_version(night, database):
    """It has its product's uuid, whose row and sources it must not touch."""
    uid, stamps = stamp_row(night, database)
    path = night.manifest([], superseded=old_stamps(uid, stamps))
    assert lp.superseded_uuids([lp.read_manifest(path)]) == set()
    # the request of a bad moved product still finds its row
    database.known['product'][uid] = {
        'produuid': uid, 'raw_id': 3, 'rawpath': '/raw/a.fits',
        'instrume': 'SPLUSINST', 'frozen': False}
    product = {'uuid': uid, 'kind': 'product', 'path': '/a_proc.fits.fz',
               'sha256': 'x', 'file_state': 'superseded',
               'moved_to': '/gone/a_proc.fits.fz'}
    path = night.manifest([], superseded=[product, *old_stamps(uid, stamps)])
    plan = plan_of(path, database)
    assert [(r['kind'], r['raw_id']) for r in plan.requests] == [('frame', 3)]

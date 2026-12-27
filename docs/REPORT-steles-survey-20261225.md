# Report — STELES (SOAR) raw-header survey, 2026-12-25

Sample: `/mnt/sto01/SOAR/steles` (2.0 GB, 127 files), read only. STELES is a
new SOAR spectrograph but its headers predate the header/documentation
update, so it is treated as **legacy** (model keywords only, unknown keys
ignored). Telescope SOAR, instrument `steles`. Nothing was written to the
sample or to the database.

## Layout

Seven folders named `YYYY-MM-DD` (not `YYYYMMDD`): 2026-09-28, 10-09, 11-23,
11-24, 12-04, 12-05, 12-06. Each holds `raw/` plus pipeline output
(`intermediary_files/`, `products/`, `products_normalized/`, `plots/`,
`reports/`: 59 reduced FITS, 28 PDF, 11 PNG). Only `*/raw/*.fits` are raw:
**29 frames**, no duplicate contents.

- File names are `<target>_<B|R>_<seq>.fits` (e.g. `HD20794_B_0021`,
  `q20w_R_0017`, `ltt1020_thar_R_0049`); the same name recurs on different
  nights (`q20w_B_0010` on 11-23 and 12-04), so FILENAME is not unique —
  `raw_path` is.
- The folder is the night for 24 frames (night = UTC date of the evening,
  from `UTSHUT` converted from Chile local time). Folder `2026-09-28` holds
  5 flats of other nights: `q20w_B_0019/0021/0024` (2026-10-08) and
  `q20w_R_0021/0024` (2026-09-11).

## File structure

Multi-extension: HDU0 has NAXIS=0 (no image) but the full keyword set; HDU1
and HDU2 are the two amplifiers (`A1_LL`, `A2_LR`), 1139×4096 int16 each
(BZERO 32768), with the section keys (DATASEC, BIASSEC, TRIMSEC, DETSEC,
DETSIZE `[1:2048,1:4096]`, AMPID, FPA, DETSER). Every other key has the same
value in HDU0 and the extensions. One file per channel (arm): `ST_CHNNL`
BLUE (13) or RED (16), matching `_B_`/`_R_` in the name.

Header revision `HDR_REV=16.2` in all, but two frames
(`2026-09-28/raw/q20w_R_0021`, `q20w_R_0024`) carry an older, partly
unfilled template: `MJD='TCS_MJD'`, `JD='TCS_JD'`, `DATEOBS='DATEOBS'`
(literal placeholders), extra `CHANNEL='RED'`, `ST_CHNNL='red'`, blank
PROPOSAL with the proposal ID in OBSERVER (`'SO2026V-000'`), no
`CAL_Q20W`/`SEEING`, and AIRMASS, OUTTEMP, ATPRESS, HUMIDITY, INTTEMP,
TELFOCUS all 0.

## Mandatory primary keywords

| keyword | in the header | normalisation |
|---|---|---|
| NAXIS, NAXIS1, NAXIS2 | HDU0 NAXIS=0, no NAXIS1/2 | take them from the extensions (2, 1139, 4096) or the detector (DETSIZE 2048×4096): needs `fits_io.image_header` to handle an empty primary in front of `ImageHDU`s (today it falls back to HDU0) |
| INSTRUME | **missing** — written as `INSTRUM='STELES'` | `INSTRUME='STELES'` |
| PROPID | missing — `PROPOSAL` holds the SOAR ID (`SO2026V-300`, `-034`, `-003`, `-000`), blank in 3 frames | PROPID ← PROPOSAL (blank → `UNKNOWN`; old template: from OBSERVER); PROPOSAL ← `SOAR` |
| OBSTYPE | `OBJECT`, `object`, `FLAT`, `BIAS`, `COMP` | upper case, `BIAS`→`ZERO`; consistent with the lamp flags (COMP frames have `CAL_THAR=T`, `CAL_MIRR=T`) |
| DATE-OBS | **missing** (`DATEOBS` placeholder in 2) | from `UTSHUT`, which is **local time** (its comment says so): convert America/Santiago → UTC. Agrees with the TCS clock (`DATE`+`UT`) within 176 s in all 29 frames |
| RA, DEC | sexagesimal (`03:19:55.328`, `-43:04:17.127`) | already handled by `lnapgdb.coords` (49.9805, −43.0714); flats/arcs point near the zenith (Dec ≈ −30) |
| FILENAME | not a header key | basename (as for the other instruments) |
| CHECKSUM, DATASUM | **missing** | compute when the header is rewritten |

`DataCollector.process_file` today rejects the frame at the first check
(`missing 'INSTRUME' keyword`).

## Optional primary keywords

| primary key | source | note |
|---|---|---|
| TELESCOP | `'SOAR telescope'` | → `SOAR` (original kept as HIERARCH) |
| OBSERVER, OBJECT, EXPTIME | as is | OBSERVER of the old template holds the proposal ID |
| SITEID, OBSLAT, OBSLONG, OBSALT | missing | constants for SOAR, Cerro Pachón (values to confirm) |
| PI-COI | missing | no source in the header |
| UTDATE, UTTIME, MJD-OBS, DATE-END | derived from DATE-OBS (+EXPTIME) | header `MJD` is an integer day (`61380.`) or `'TCS_MJD'`: not usable |
| TCSDATE, TCSHA, LST, EQUINOX | `DATE`, `HA`, `SIDEREAL`, `EPOCH` | |
| EXTTEMP, PRESSURE, HUMIDITY, AIRMASS | `OUTTEMP`, `ATPRESS`, `HUMIDITY`, `AIRMASS` | 0 = not available (2 frames) → NULL; AIRMASS 0 breaks `range:1,inf` |
| TELFOCUS | `TELFOCUS` | negative in 27 of 29 (−1281 … −1028), 0 in 2: breaks the primary `range:0,inf` |
| TIMESYS | — | `UTC` |

## Instrument keywords (proposed `steles` model)

Shared rows: INSTMODE (`SPECTROSCOPY`), DETECTOR (`E2V CCDs`), CCDTEMP
(← `CCDTEM`, −110.2 … −108.7 °C), CCDSERN (`DETSER='1'` for both arms: not a
real serial). Own keys (names to agree): arm/channel (← `ST_CHNNL`, BLUE or
RED, upper-cased), slit width and height (← `ST_SLITW`/`ST_SLITH`, strings
with units `'0.8 arcsec'`, or `'none'`/blank → float arcsec or NULL),
K-prism position (← `ST_KPRSM`, blank in 3), focus relay (← `ST_FOCUS`, mm),
calibration mirror/shutter/halogen/deuterium/ThAr flags (← `CAL_*`,
booleans), binning (← `CCDSUM`, `'1 1'`), number of amplifiers (`NAMPS`=2),
instrument environment temperature (← `TEMPENV`, blank in 1).
`CAL_Q20W` is unreliable (`'lamp_Quartz-20W'` in every frame, comment
"CHECK COMMAND!"). Constant or empty keys left out: SOFTVER (blank),
`ID='_UNDEF_]'`, ZD (always 0), IPA (0), SEEING (−1).

## What ingestion takes

1. Model `models/steles.csv/.json`, `Steles` ORM class, config entry
   (`legacy: true`, `$STELES_PATH`, `$STELES_FAILED_PATH` in
   `credentials/env.sh`), schema sync.
2. A header converter (`resources/adapt_data_steles.py`) applying the
   mappings above: INSTRUME, TELESCOP, PROPID/PROPOSAL, OBSTYPE, DATE-OBS
   from local `UTSHUT`, zero sentinels → removed, CHECKSUM/DATASUM, the
   old-template fixes. Where it writes is open: in place (as T80S, by
   exception) or normalised copies in a separate archive tree (the legacy
   rule keeps sources read-only), which could also put each frame in a
   `YYYYMMDD` night folder taken from DATE-OBS.
3. lnapgdb: multi-extension support in `fits_io.image_header` (empty
   primary + `ImageHDU` extensions → NAXIS from the extensions) and
   discovery limited to `*/raw/*.fits` (or ingestion of the converted tree
   only); the watcher only sees `YYYYMMDD` folders.
4. Primary-model decisions: TELFOCUS range (negative values are legitimate
   at SOAR), NAXIS1/2 per amplifier or per detector.

## Decisions needed

- PROPID from PROPOSAL, and what for `SO2026V-000` and blank;
  PI-COI source (none in the header).
- Converter target: in place or a separate archive tree (and its layout).
- NAXIS1/NAXIS2: amplifier (1139×4096) or full detector (2048×4096).
- TELFOCUS: widen the primary range or keep it only in the instrument table.
- SOAR site constants (latitude, longitude, altitude).
- Names of the STELES-only keywords.

Survey scripts and outputs (`/ssdsto1/data/mnt/steles_survey`) were removed
once this report was written.

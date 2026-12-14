# Interface Control Document: DXU Header Keywords of the Cam4 Camera

## Document control

| Field | Value |
|---|---|
| Document identifier | Not assigned |
| Title | Interface Control Document: DXU Header Keywords of the Cam4 Camera |
| File name | `20261214_ROBOPD_ICD_Cam4-Header-Keywords_v01.md` |
| Version | 01 (matches `v01` in the file name) |
| Status | Draft |
| Author | Herpich F. R. |
| Institution | Brazilian National Laboratory for Astrophysics (LNA) |
| Effective date | 2026-12-14 |
| Review interval | At each change of the DXU header standard, of the Cam4 acquisition software, of the ZE060 sync pipeline or of the Cam4 and primary data models, or at least annually |
| Classification | Internal |
| Related documents | `20261214_ROBOPD_ICD_Cam1-Header-Keywords_v02.md` (ICD of Cam1, whose rules Cam4 shares); `20261214_ROBOPD_ICD_Cam2-Header-Keywords_v01.md` (ICD of Cam2); `20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md` (plan for the Cam1 data model); `20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md` (the ingestion pipeline); `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` (sibling ICD for SPARC4 at PE160); `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` (DXU header standard); `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` (naming standard); `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` (DMS guidelines) |

This document is the interface control document for the FITS header of the
Cam4 photometric camera at OPD. The system code is ROBOPD and not a telescope
code because the camera is not tied to one telescope: Cam1, Cam2 and Cam4
rotate between the BC060 (0.60 m Boller & Chivens) and the ZE060 (0.60 m
Zeiss) telescopes of the Observatorio do Pico dos Dias (OPD). The document
states what a Cam4 file must carry for the LNA DXU ingestion (the `lnapgdb`
package) to accept it, what the Cam4 files found so far contain, and where
Cam4 differs from Cam1. Everything Cam4 shares with Cam1 is referred to the
Cam1 ICD and not repeated here.

## Revision history

| Version | Date | Author | Change description |
|---|---|---|---|
| 01 | 2026-12-14 | Herpich F. R. | Initial issue, draft. |

### Versioning of this document

This document follows the `vNN` rule of section 4 of
`20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md`. A new issue raises the
version to `vNN+1` in both the file name and the Version field of the document
control table, updates the date block of the file name and the effective date,
and adds one row to the revision history. The new issue is uploaded to the DMS
as a new version of the same DMS file, never as a separate document.

## 1. Purpose, scope and conventions

### 1.1 Purpose and scope

This ICD:

- defines the header contract for Cam4 files between the Cam4 data producers
  and the DXU ingestion;
- lists the 19 keywords of the Cam4 instrument model (`models/cam4.json`) and
  the observed value of each in the Cam4 files found; and
- gives a conformance checklist for a Cam4 file.

The ICD covers the Cam4 files found under `/mnt/ze060` and the `cam4` table of
the database. It does not cover the pixel data, and it does not cover the
primary model beyond the differences of section 3.

### 1.2 Conventions

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY have the meaning of
section 1.3 of the Cam1 ICD. Normative statements are the ones in section 7
and the "Mand." column of section 4. Everything else is descriptive.

Table conventions of section 4 follow section 1.3 of the Cam1 ICD: "Mand." is
the `mandatory` flag of the model; "Nullable" is the `nullable` flag, and a
JSON entry without the flag is nullable.

### 1.3 Baseline and survey

| Item | Value |
|---|---|
| `lnapgdb` software | Commit `739c8e1` on branch `dev` added the Cam4 model class and entry |
| `lna-legacy-data-sync` software | Commit `0a53488` on branch `main` |
| Models | `models/cam4.json` (19 keywords) is byte-identical to `models/cam1.json`; `models/primary_table.json` (55 keywords) applies to every instrument |
| Database | Schema `dev`, table `cam4`: 0 rows (read-only count on 2026-12-14) |
| Header survey | 22 files, header reads only (astropy, `ignore_missing_end`), 0 read errors. All 22 are in `/mnt/ze060/Objetos_bonitos` |
| Reference header | `/mnt/ze060/26jul22/Catavento_Austral_b_0009.fits` (a Cam2 frame), used for the keyword comparison of section 5.2 |

The survey is the whole population of Cam4 files found, not a sample. Counts
of this section are therefore exact for that population.

## 2. Instrument and data

### 2.1 Instrument and detector

| Item | Description |
|---|---|
| Instrument | Cam4, "Photometric Camera #4" (`config/config.json`, name CAM4, `legacy: true`, raw directory `$ZE060_PATH`). It is handled by the same rule set as Cam1 and Cam2 (the `lna-legacy-data-sync` README) |
| Telescope | Raw TELESCOP is `Zeiss` on all 22 files. The sync maps `Zeiss` to ZE060 (`bc060_pipeline.py`, telescope table) |
| INSTRUME | `Cam4 + Ixon` on all 22 files. The sync splits it at `+`, strips the spaces, and gives INSTRUME `Cam4` and DETECTOR `Ixon` |
| Detector | One camera: serial 4269 (SERNO) on all 22 files. The raw DETECTOR and HEAD cards hold `DU8201_BV` on every file, which is not used for the model DETECTOR |
| Andor SDK | DLLVER `2.99.30001.0` on all 22 files (Cam1 carries `2.102.30024.0`) |
| Readout | Image mode, 1024 x 1024 pixels, BITPIX 16, NAXIS 2, BZERO 32768, BSCALE 1 on all 22 files. One HDU per file |
| Modes | Single acquisition, Conventional output amplifier, PREAMP `5.1x`, VBIN and HBIN 1, VCLKAMP 0, EMREALGN 0 on all 22 files |

### 2.2 Files found

| Item | Description |
|---|---|
| Location | `/mnt/ze060/Objetos_bonitos`, an outreach folder. It is not a night folder (the ZE060 README lists `Objetos_bonitos` among the folders that are not night folders) |
| Count | 22 FITS files: 20 named `nebulosa lagoa...` or `nebulosa lagoa Sauer_...` and 2 named `saturno_...` |
| Object | The OBJECT card is `HR5459` on all 22 files; the file names do not match it |
| Exposure | EXPTIME and EXPOSURE are decimal-comma text, 10 distinct values from `0,00001` to `40,00000` s |
| Temperature | TEMP is `-80,5` or `-81,2` (decimal-comma text) on all 22 files. UNSTTEMP is `-999` on all 22 files (not available) |
| Pointing | RA, DEC, HA, ST, JD and AIRMASS are present on all 22 files. AIRMASS runs from 1.399 to 8.378 |
| Focus | FOCUSVAL is `0` on some files and `2329` on others |
| Date | DATE-OBS, FRAME and DATE are all on 2000-08-25, between 01:44:41 and 06:36:25. This is the camera clock as found; it is not a verified observation date. The JD card of the same frames gives 2016-08-25 (computed from the JD value, not used by the sync because DATE-OBS parses) |
| Gain and noise | PLATESCL `0.37`, GAIN `0.7`, RDNOISE `5.7` on all 22 files (see section 8) |
| Filter | FILTER is blank on all 22 files. OBSERVER is blank on all 22 files |

### 2.3 Sync and ingestion status

The sync ignores `Objetos_bonitos`, because it is not a night folder (decision
of 2026-12-14). No Cam4 frame is therefore copied to a synced tree and none is
ingested: the `cam4` table of `dev` holds 0 rows. Had the files been synced,
the synced name would have been `<YYYYMMDD>_CAM4_<seq>.fits` in the synced
tree of ZE060, the telescope of the TELESCOP card. The night of such a file
would not follow from DATE-OBS of the camera clock (section 2.2).

## 3. Differences from Cam1

Cam4 and Cam1 share the sync rule set, the primary model, the validation rules
and the checklist structure. The differences found in the 22 files are:

- The raw INSTRUME is `Cam4 + Ixon`, and the detector is `Ixon` (Cam1 has the
  iKon and iXon detectors with their own serials).
- The raw camera serial is 4269, which is not one of the two Cam1 serials
  (13740 and 4335). CCDSERN takes its value from SERNO like Cam1.
- The raw headers carry EXTEND `T`, as Cam1 raw files do.
- W-TEMP, W-BAR and W-HUM are absent, so EXTTEMP, PRESSURE and HUMIDITY are
  NULL (all three are nullable). Cam2 carries them.
- The raw set has 12 keywords fewer than the Cam2 header (section 5.2).
- The Andor SDK version differs (2.99.30001.0 against 2.102.30024.0).
- The date of the 22 files is 2000-08-25 (section 2.2).

## 4. Instrument model keywords (`models/cam4.json`, 19)

`models/cam4.json` is byte-identical to `models/cam1.json`, so the keyword
rules are those of section 4.3 of the Cam1 ICD v02. The table gives the
flags, the raw source of each keyword in the Cam4 files, and the value found
on the 22 files. Blank means the card is blank or absent.

| Keyword | Mand. | Nullable | Datatype | Raw source in Cam4 | Observed on 22 files |
|---|---|---|---|---|---|
| `INSTMODE` | y | yes | string | Computed by the sync from INSTRUME (no POL token) | PHOTOMETRY (22) |
| `FILTER` | y | yes | string | FILTER | Blank (22), so NULL |
| `CCDSERN` | n | yes | string | SERNO (synonym) | 4269 (22) |
| `NFRAMES` | n | yes | integer | FRMCNT (synonym) | 1 (22) |
| `ACQMODE` | n | yes | string | ACQMODE | Single (22) |
| `PREAMP` | n | yes | string | PREAMP | 5.1x (22) |
| `VSHIFT` | n | yes | float | VSHIFT (exponent text) | 12.9E-06, that is 1.29e-05 (22) |
| `EMGAIN` | n | yes | integer | EMREALGN (synonym) | 0 (22) |
| `VBIN` | n | yes | integer | VBIN | 1 (22) |
| `HBIN` | n | yes | integer | HBIN | 1 (22) |
| `CCDTEMP` | n | yes | float | TEMP (synonym; decimal comma) | -80.5 or -81.2 (22) |
| `VCLKAMP` | n | yes | string | VCLKAMP | 0 (22) |
| `GAIN` | n | yes | float | GAIN | 0.7 (22) |
| `RDNOISE` | n | yes | float | RDNOISE | 5.7 (22) |
| `ACSVRSN` | n | yes | string | DLLVER (synonym) | 2.99.30001.0 (22) |
| `DETECTOR` | y | no | string | Token `Ixon` of INSTRUME (sync rule) | Ixon (22) |
| `READMODE` | n | yes | string | READMODE | Image (22) |
| `READTIME` | n | yes | float | READTIME | 1e-06 (22) |
| `PLATESCL` | n | no | float | PLATESCL | 0.37 (22) |

The Cam1 ICD gives the description, the allowed ranges (section 6, rule V7)
and the Cam1 observed values of each keyword.

## 5. Raw header content

### 5.1 Cards

Each file has 96 header cards (COMMENT appears twice) and 95 distinct
keywords, the same set on all 22 files. The file holds one HDU.

### 5.2 Comparison with the Cam2 raw header

The Cam2 reference header (`26jul22/Catavento_Austral_b_0009.fits`) has 108
cards and 107 distinct keywords. Every keyword of the Cam4 files is in it.
The 12 keywords of the Cam2 header that the Cam4 files lack are:
`DIRECTIRISPOS`, `DIRECTIRISPRESENT`, `EXTENDEDDYNAMICRANGE`, `FKSMODE`,
`FKTMODE`, `MILLISECONDS`, `PIVENABLE`, `SIDEIRISPOS`, `SIDEIRISPRESENT`,
`W-BAR`, `W-HUM` and `W-TEMP`. Of these, only `W-BAR`, `W-HUM` and `W-TEMP`
feed a model keyword (PRESSURE, HUMIDITY and EXTTEMP, all nullable), so their
absence gives NULL and no refusal.

### 5.3 Model keywords with no raw card

Of the 55 primary-model keywords, 19 are copied directly from the raw card
(for example SIMPLE, BITPIX, NAXIS, DATE-OBS, EXPTIME, RA, DEC, AIRMASS and
COMMENT), 7 come through a synonym (EXPOSURE for TEXPTIME, FOCUSVAL for
TELFOCUS, JD for MJD-OBS, ST for LST, HA for TCSHA, EPOCH for EQUINOX and
IMAGE for FILENAME, which the sync builds from the file name instead), and 29
have no raw card. The 29 are written by the sync as constants, calendar
values, derived values or blank cards, as in section 5 of the Cam1 ICD. Of the
19 instrument keywords, 18 have a raw card or a synonym; INSTMODE is computed.
EXTTEMP, PRESSURE and HUMIDITY are among the 29 (no W-* card).

## 6. Shared rules

The following are the same for Cam4 as for Cam1, and are not repeated here:

| Topic | Where in the Cam1 ICD v02 |
|---|---|
| Primary model keywords, flags and datatypes | Section 4.2 |
| Keywords that never carry a value (14) | Section 4.4 |
| Out-of-model keywords and their meaning | Section 4.5 |
| Raw to synced mapping and synonyms (`adapt_headers`) | Section 5 |
| Validation rules V1 to V15 (`lnapgdb/data_collector.py`) | Section 6 |
| Conformance checklist and the header self-check | Section 7 |

The validation rules apply to a Cam4 file unchanged, with `Cam4` in place of
`Cam1`: rule V2 is the generic instrument check of
`DataCollector.process_file` (a `cam4` run accepts only INSTRUME `Cam4`,
compared in lower case), the instrument model is `models/cam4.json` and the
target table is `cam4`. The night-folder rule V15 is not applied to Cam4, as
for Cam1.

## 7. Conformance checklist

A Cam4 file is ready for ingestion when every item is true. The status column
is the state of the 22 files found, when they were checked; the files are not
synced, so the sync-side items are checked on the raw headers.

| No. | Check | Needed to ingest | Status on the 22 files |
|---|---|---|---|
| C1 | One readable FITS primary HDU, `.fits` extension, size above 0 bytes | Yes | Met (22 files, one HDU each) |
| C2 | Synced name `<YYYYMMDD>_CAM4_<seq>.fits` under the synced ZE060 tree | Yes (identity is the path) | Not met: not synced (section 2.3) |
| C3 | INSTRUME `Cam4` (any case) | Yes | Met after the sync split of `Cam4 + Ixon` |
| C4 | DETECTOR is a non-blank string | Yes | Met (`Ixon`) |
| C5 | INSTMODE and FILTER cards present | Yes | Met; FILTER is blank (NULL, allowed) |
| C6 | NAXIS, NAXIS1, NAXIS2 integers; PLATESCL a positive float | Yes | Met (2, 1024, 1024; 0.37) |
| C7 | PROPID present (a calendar code or `UNKNOWN`) | Yes | Not met on the raw file; the sync writes `UNKNOWN` only when it syncs the file |
| C8 | OBSTYPE card present | Yes | Not met on the raw file; the sync would write it from the Cam1 rule set (OBJECT `HR5459` gives `OBJECT` on all 22 files) |
| C9 | FILENAME present, non-blank | Yes | Written by the sync from the file name |
| C10 | DATE-OBS as `YYYY-MM-DDTHH:MM:SS.sss` | Yes | Format met; date is the camera clock (2000-08-25) |
| C11 | RA and DEC present, sexagesimal, no placeholder | Yes | Present; 1 RA and 5 DEC values are not zero-padded (section 8) |
| C12 | CHECKSUM and DATASUM written and valid | Yes | Not on the raw file; written by the sync |
| C13 | Numeric keywords are numbers with a decimal point; no sentinel | Out-of-range values become NULL | Met for model keywords; UNSTTEMP `-999` is out of model |
| C14 | Site cards (SITEID, OBSLONG, OBSLAT, OBSALT) | No (nullable) | Not on the raw file; written by the sync |
| C15 | SIMPLE, BITPIX, BSCALE, BZERO, DATE present | No | Met on the raw file (EXTEND is raw here too; Cam1 ICD section 4.6 records that the sync drops it) |
| C16 | TELESCOP is `ZE060` | No (nullable) | Raw is `Zeiss`; the sync maps it to ZE060 |
| C17 | Not a duplicate of an ingested `raw_path` | Yes | Met (no Cam4 row in `dev`) |
| C18 | Night folder equals the DATE-OBS night | Not applied | Not a night folder (section 2.2) |

## 8. Open points

1. Cam4 frames exist only outside the night folders (`Objetos_bonitos`). The
   sync ignores them by decision of 2026-12-14. If Cam4 night data are to be
   synced, the sync must find them in night folders first.
2. PLATESCL 0.37, GAIN 0.7 and RDNOISE 5.7 should be confirmed by the
   instrument team. GAIN and RDNOISE equal the values that Cam1 iXon-type
   frames carry in the database (0.7 and 5.7), so they may be defaults and
   not measurements of this camera.
3. The DATE-OBS of the 22 files (2000-08-25) is the camera clock as found. The
   JD card gives a different date (2016-08-25, computed). Neither is treated
   as the observation date until the instrument team confirms the clock.
4. RA and DEC are zero-padded in most files, but one RA (`18:4:35`, 1 file),
   two DEC (`24:7:0` and `22:30:0`, 1 file each) and one DEC value
   (`-4:36:32`, 3 files) are not in `HH:MM:SS.s` form. Whether rule V13
   converts them was not tested. Checklist item C11 is not met for these.
5. The raw DETECTOR and HEAD cards hold `DU8201_BV`, a value the Cam1 model
   does not use. The sync overwrites the model DETECTOR from INSTRUME. If the
   instrument team wants the model to use the head name, the rule of section 3.2
   of the Cam1 ICD must change.

## 9. References

| Document | File name | Purpose |
|---|---|---|
| Cam1 header ICD | `20261214_ROBOPD_ICD_Cam1-Header-Keywords_v02.md` | Shared rules of section 6 and the primary model |
| Cam2 header ICD | `20261214_ROBOPD_ICD_Cam2-Header-Keywords_v01.md` | Sibling ICD of the other camera on the telescopes |
| Plan for Cam1 data-model compatibility | `20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md` | Gaps between camera, sync and model |
| Header ingestion pipeline | `20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md` | Description of the ingestion pipeline |
| SPARC4 header keyword ICD | `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` | Sibling ICD for SPARC4 at PE160 |
| LNA DXU header standards | `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` | Standard of the primary and instrument header keywords |
| Document Naming Dictionary & Standard | `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` | Naming formula, System and DocType codes |
| Guidelines for the LNA DMS | `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` | Layout of this document and versioning rules |
| Data models | `models/cam4.json`, `models/cam1.json`, `models/primary_table.json`, `config/config.json` (lnapgdb repository) | Source of section 4 |
| Sync pipeline | `bc060_pipeline.py`, `README.md` (lna-legacy-data-sync repository) | Source of sections 2.1, 2.3 and 5 |

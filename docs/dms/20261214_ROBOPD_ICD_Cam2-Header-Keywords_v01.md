# Interface Control Document: DXU Header Keywords of the Cam2 Camera

## Document control

| Field | Value |
|---|---|
| Document identifier | Not assigned |
| Title | Interface Control Document: DXU Header Keywords of the Cam2 Camera |
| File name | `20261214_ROBOPD_ICD_Cam2-Header-Keywords_v01.md` |
| Version | 01 (matches `v01` in the file name) |
| Status | Draft |
| Author | Herpich F. R. |
| Institution | Brazilian National Laboratory for Astrophysics (LNA) |
| Effective date | 2026-12-14 |
| Review interval | At each change of the DXU header standard, of the Cam2 acquisition software, of the ZE060 sync pipeline or of the Cam2 and primary data models, or at least annually |
| Classification | Internal |
| Related documents | `20261214_ROBOPD_ICD_Cam1-Header-Keywords_v02.md` (ICD of Cam1, whose rules Cam2 shares); `20261214_ROBOPD_ICD_Cam4-Header-Keywords_v01.md` (ICD of Cam4); `20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md` (plan for the Cam1 data model); `20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md` (the ingestion pipeline); `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` (sibling ICD for SPARC4 at PE160); `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` (DXU header standard); `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` (naming standard); `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` (DMS guidelines) |

This document is the interface control document for the FITS header of the
Cam2 photometric camera at OPD. The system code is ROBOPD and not a telescope
code because the camera is not tied to one telescope: Cam1, Cam2 and Cam4
rotate between the BC060 (0.60 m Boller & Chivens) and the ZE060 (0.60 m
Zeiss) telescopes of the Observatorio do Pico dos Dias (OPD). The document
states what a Cam2 file must carry for the LNA DXU ingestion (the `lnapgdb`
package) to accept it, what the Cam2 files found so far contain, and where
Cam2 differs from Cam1. Everything Cam2 shares with Cam1 is referred to the
Cam1 ICD and not repeated here.

## Revision history

| Version | Date | Author | Change description |
|---|---|---|---|
| 01 | 2026-12-14 | Herpich F. R. | Initial issue, draft. Corrected the same day: FILTER is blank (not the text `None`) on 106 frames; DETECTOR kept as in the headers (user decision). |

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

- defines the header contract for Cam2 files between the Cam2 data producers
  and the DXU ingestion;
- lists the 19 keywords of the Cam2 instrument model (`models/cam2.json`) and
  the observed value of each in the Cam2 files found; and
- gives a conformance checklist for a Cam2 file.

The ICD covers the Cam2 synced copies under `/mnt/sto01/ze060` and the `cam2`
table of the database. It does not cover the pixel data, which includes three-
dimensional kinetics cubes (section 3), and it does not cover the primary
model beyond the differences of section 3.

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
| `lnapgdb` software | Commit `e653235` on branch `dev` added the Cam2 data model for the ZE060 legacy frames |
| `lna-legacy-data-sync` software | Commit `40922d2` on branch `main` for the initial ZE060 sync; commit `0a53488` for the corrupt-file list |
| Models | `models/cam2.json` (19 keywords) is byte-identical to `models/cam1.json` and to `models/cam4.json`; `models/primary_table.json` (55 keywords) applies to every instrument |
| Database | Schema `dev`, table `cam2`. No `cam2` ingestion run has been made (section 8, point 2) |
| Survey | The synced copies of 2026-12-14, taken after the initial ZE060 sync ended successfully. 27,706 raw files were classified by the sync: 7,982 synced, 19,719 excluded and 5 corrupt (section 2.2) |

The survey is the whole population of Cam2 files found in the night folders
of `/mnt/ze060`, not a sample. Counts of this section are therefore exact for
that population.

## 2. Instrument and data

### 2.1 Instrument and detector

| Item | Description |
|---|---|
| Instrument | Cam2, "Photometric Camera #2" (`config/config.json`, entry `cam2`, `legacy: true`, raw directory `$ZE060_PATH`). It is handled by the same rule set as Cam1 and Cam4 (the `lna-legacy-data-sync` rule table, `RULESET_INSTRUMENTS`) |
| Telescope | Raw TELESCOP is `Zeiss` on all frames. The sync writes TELESCOP `ZE060` on all 7,982 synced copies and keeps the raw string in `TEL TELESCOP` |
| INSTRUME | Raw INSTRUME takes four values: `Cam2+Ikon` (7,381 frames), `Cam2+Ikon29204` (292), `Cam2+Ikon 29204` (264) and `Cam2+Ixon` (45). The sync splits it at `+` and writes INSTRUME `Cam2` on every synced copy |
| DETECTOR | Written by the sync from the INSTRUME token: `Ikon` (7,381), `Ikon29204` (292), `Ikon 29204` (264) and `Ixon` (45). The value is kept as the header gives it; it names the camera model (Ikon or Ixon), and the head is identified by CCDSERN (section 3) |
| CCDSERN | Raw SERNO. Serial 23777 on 4,197 frames and serial 25397 on 3,184, both with DETECTOR `Ikon`; serial 29204 on 556 frames (292 with `Ikon29204` and 264 with `Ikon 29204`); serial 4335 on 45 frames with DETECTOR `Ixon` |
| Detector heads | Three Ikon heads (serials 23777, 25397 and 29204) and one Ixon head (serial 4335). The Ixon head is also used by Cam1 |
| Frame size | 2048 x 2048 on 7,936 frames; 1024 x 1024 on 11; 512 x 512 on 2; 128 x 128 on 32; 101 x 101 on 1 |
| Binning | 1x1 on 7,950 frames and 2x2 on 32 frames |
| Acquisition | ACQMODE `Single` on 7,954 frames and `Kinetics` on 28. Eight of the kinetics frames, all of 20260724 (Ixon), are three-dimensional cubes (NAXIS3 of 10, 30 or 240) |
| Readout | READMODE `Image` on all frames |
| Output amplifier | OUTPTAMP `High Sensitivity` on 5,653 frames, `High Capacity` on 2,284 and `Electron Multiplying` on 45 |
| Preamplifier | PREAMP `1x` on 7,213 frames and `4x` on 769 |
| Gain | GAIN values seen: 1.0, 1.2, 4.2, 4.5, 4.9, 5.2, 6.9 and 20.0 |
| Temperature | CCDTEMP is NULL on 3,417 frames (raw TEMP is the -999 sentinel) and set on 4,565 |

### 2.2 Files found

| Item | Description |
|---|---|
| Location | `/mnt/ze060` (raw source, read-only). The sync reads the night folders only |
| Night folders | 33: 26jun18, 26jun21, 26jun22, 26jun24, 26jul12 to 26jul30, and 26nov17, 26nov19 to 26nov24 and 26nov26 to 26nov28 |
| Folders not read | `Lhires`, `lixo`, `nomes_andor`, `Objetos_bonitos` and `remoto_ZE`, which are not night folders |
| Other cameras | No Cam1 and no Cam4 frame was found in the night folders |
| Outcome | 27,706 files classified: 7,982 SYNCED (all Cam2, file code CAM2), 19,719 EXCLUDED and 5 CORRUPT |

The exclusions are these:

| Rule | Files | Cause |
|---|---|---|
| D1 | 19,679 | Detector `KEPLER KL4040`, a test detector. Every frame of 26jun18 (381), 26jun21 (6,961), 26jun22 (1,043), 26jun24 (2,493), 26jul12 (809), 26jul13 (6,732) and 26jul14 (1,260) is excluded |
| E1 | 23 | OBJECT `teste`, on 26nov17, 26nov20 and 26nov21 |
| E5 | 11 | File name with `foco` (focus) while OBJECT is a target name; the file name overrides OBJECT |
| E4 | 6 | OBJECT `Foco` |

A file name with "test" in it but a real OBJECT is synced.

Five files are corrupt and are not copied: one on 26jul21, one on 26jul22, one
on 26jul23 and two on 26jul25. Their names are listed in
`~/logs/ze060_pipeline/ze060_corrupt_files.tsv`. None is recoverable from the
source.

### 2.3 Sync and ingestion status

The sync copies each synced frame to `/mnt/sto01/ze060/YYYYMMDD/` under the
name `<YYYYMMDD>_CAM2_<seq>.fits` (for example `20260715_CAM2_000020.fits`).
The synced frames per night are these:

| Night | Frames | Night | Frames |
|---|---|---|---|
| 20260715 | 447 | 20260726 | 954 |
| 20260716 | 946 | 20260727 | 595 |
| 20260717 | 310 | 20260728 | 243 |
| 20260718 | 580 | 20260729 | 232 |
| 20260719 | 418 | 20260730 | 979 |
| 20260720 | 344 | 20261117 | 213 |
| 20260721 | 315 | 20261119 | 264 |
| 20260722 | 385 | 20261121 | 70 |
| 20260723 | 278 | 20261122 | 43 |
| 20260724 | 45 | 20261124 | 43 |
| 20260725 | 142 | 20261126 | 45 |
| | | 20261127 | 48 |
| | | 20261128 | 43 |

The 24 nights hold 7,982 frames. The DATE-OBS range is 2026-07-15T21:56 to
2026-11-29T05:02.

The OBSTYPE written by the sync follows the Cam1 rule set (section 3.2 of the
Cam1 ICD). The rule codes are those of the rule table of `frame_type_rules.py`:

| OBSTYPE | Frames | Rules |
|---|---|---|
| OBJECT | 6,617 | O1 |
| FLAT | 774 | C3 (768) and F3 (6) |
| ZERO | 569 | C1 (568) and F1 (1) |
| DARK | 22 | C2 |

FILTER is blank on 106 frames, all ZERO frames of 20261119, 20261122,
20261124, 20261126 and 20261127; the sync writes it as NULL. A FILTER of the
text `None` would also be written as NULL (sync sentinel); no Cam2 frame
carries it.

The `lnapgdb` model is `cam2`, with table `dev.cam2`. A dry validation of 430
synced copies (20260722 and 20260724) with `process_file` and
`expected_instrument='cam2'` passed, with only blank-value warnings. No `cam2`
ingestion run has been made.

Cam2 and Cam4 share the synced root `/mnt/sto01/ze060` (`$ZE060_PATH` of the
ingestion). A per-instrument run therefore rejects the other instrument's
frames. This is open point L-18 of the
ingestion pipeline ICD (section 12 of
`20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md`).

## 3. Differences from Cam1

Cam2 and Cam1 share the sync rule set, the instrument model and the validation
rules. The differences found in the Cam2 files are:

- The detector heads differ. Cam2 carries three Ikon heads (serials 23777,
  25397 and 29204) and the Ixon head of serial 4335. Cam1 carries the serials
  13740 and 4335 (section 2.1 of the Cam1 ICD).
- The telescope is the ZE060 on every Cam2 frame found. Cam1 is used on both
  BC060 and ZE060.
- The data include kinetics acquisitions. Eight kinetics frames, all of
  20260724, are three-dimensional cubes. Reduction of these cubes is out of
  scope of this ICD.
- DETECTOR keeps the header text, which names the camera model, not the
  head: more than one Ikon head is in use (serials 23777 and 25397 both give
  `Ikon`), and the observers wrote serial 29204 both as `Ikon29204` and as
  `Ikon 29204`. These spellings are not corrected. CCDSERN identifies the
  head.

## 4. Instrument model keywords (`models/cam2.json`, 19)

`models/cam2.json` is byte-identical to `models/cam1.json`, so the keyword
rules are those of section 4.3 of the Cam1 ICD v02. The table gives the
flags, the raw source of each keyword in the Cam2 files, and the values found
on the synced copies (section 2). Blank means the card is blank or absent.

| Keyword | Mand. | Nullable | Datatype | Raw source in Cam2 | Observed on the synced copies |
|---|---|---|---|---|---|
| `INSTMODE` | y | yes | string | Computed by the sync from INSTRUME (no POL token) | PHOTOMETRY (all 7,982); no raw INSTRUME value has a POL token |
| `FILTER` | y | yes | string | FILTER | Clear (7,130); I (478); R (109); b (44); y#1 (37); b#1 (35); v (18); y (14); v#2 (11); blank, written as NULL (106) |
| `CCDSERN` | n | yes | string | SERNO (synonym) | 23777 (4,197) and 25397 (3,184), with DETECTOR `Ikon`; 29204 (556), with `Ikon29204` and `Ikon 29204`; 4335 (45), with `Ixon` |
| `NFRAMES` | n | yes | integer | FRMCNT (synonym) | 1 (all 7,982), also on the 8 kinetics cubes |
| `ACQMODE` | n | yes | string | ACQMODE | Single (7,954); Kinetics (28) |
| `PREAMP` | n | yes | string | PREAMP | 1x (7,213); 4x (769) |
| `VSHIFT` | n | yes | float | VSHIFT (exponent text) | 76.95 (7,937); 1.29e-05 (45, Ixon) |
| `EMGAIN` | n | yes | integer | EMREALGN (synonym) | 0 (all 7,982) |
| `VBIN` | n | yes | integer | VBIN | 1 (7,950); 2 (32) |
| `HBIN` | n | yes | integer | HBIN | 1 (7,950); 2 (32) |
| `CCDTEMP` | n | yes | float | TEMP (synonym; decimal comma) | NULL on 3,417 frames (raw -999); set on 4,565 |
| `VCLKAMP` | n | yes | string | VCLKAMP | `0` (all 7,982) |
| `GAIN` | n | yes | float | GAIN | 4.9 (3,873); 4.2 (1,989); 4.5 (982); 1.0 (556); 5.2 (295); 1.2 (213); 20.0 (45); 6.9 (29) |
| `RDNOISE` | n | yes | float | RDNOISE | 11.6 (5,862); 22.6 (982); 5.9 (556); 24.4 (295); 7.0 (213); 33.9 (45); 38.6 (29) |
| `ACSVRSN` | n | yes | string | DLLVER (synonym) | 2.102.30024.0 (all 7,982) |
| `DETECTOR` | y | no | string | Token of INSTRUME after `+` (sync rule) | Ikon (7,381); Ikon29204 (292); Ikon 29204 (264); Ixon (45) |
| `READMODE` | n | yes | string | READMODE | Image (all 7,982) |
| `READTIME` | n | yes | float | READTIME | 1e-06 (6,676); 3.333333e-07 (1,277); 2e-07 (29) |
| `PLATESCL` | n | no | float | PLATESCL | 0.37 (all 7,982) |

The Cam1 ICD gives the description, the allowed ranges (section 6, rule V7)
and the Cam1 observed values of each keyword. The range of CCDTEMP is -180 to
25 and the range of EMGAIN starts at 0, as in the model.

## 5. Raw header content

### 5.1 Cards

Each synced file has 154 to 161 header cards. The set holds 164 distinct
keywords over all files. The survey read the primary header of every file
without error.

### 5.2 Header content found in the survey

The raw-to-synced mapping is the one of section 5 of the Cam1 ICD. The
survey found these cases that the mapping does not cover in the same way on
every frame:

| Case | Frames | Effect |
|---|---|---|
| RA, DEC and EQUINOX blank | 18 (17 on 20260719, 1 on 20260721) | Checklist item C11 is not met for these frames |
| AIRMASS blank | 605 | Model value NULL (nullable) |
| JD card absent | 585 | MJD-OBS is recomputed from DATE-OBS (section 5, rule 5 of the Cam1 ICD) |
| IRAF WCS cards (WCSDIM, LTM and WAT cards) and no DATATYPE | 1 (20260727) | The card set differs from the other frames; no model effect is stated |
| PROPID set | All | Set from the ZE060 column of the proposal calendar |
| SITE card | None | SITEID, OBSLONG, OBSLAT and OBSALT are set on all files; no SITE card was found |
| NFRAMES on kinetics cubes | 8 (20260724) | NFRAMES is 1 although NAXIS3 is 10, 30 or 240 |

## 6. Shared rules

The following are the same for Cam2 as for Cam1, and are not repeated here:

| Topic | Where in the Cam1 ICD v02 |
|---|---|
| Primary model keywords, flags and datatypes | Section 4.2 |
| Keywords that never carry a value (14) | Section 4.4, except OBSTYPE, which the sync writes on every Cam2 frame |
| Out-of-model keywords and their meaning | Section 4.5 |
| Raw to synced mapping and synonyms (`adapt_headers`) | Section 5 |
| Validation rules V1 to V15 (`lnapgdb/data_collector.py`) | Section 6 |
| Conformance checklist and the header self-check | Section 7 |

The validation rules apply to a Cam2 file unchanged, with `Cam2` in place of
`Cam1`: rule V2 is the generic instrument check of `DataCollector.process_file`
(a `cam2` run accepts only INSTRUME `Cam2`, compared in lower case), the
instrument model is `models/cam2.json` and the target table is `cam2`. The
night-folder rule V15 is not applied to Cam2, as for Cam1.

## 7. Conformance checklist

A Cam2 file is ready for ingestion when every item is true. The status column
is the state of the synced copies at the survey of 2026-12-14.

| No. | Check | Needed to ingest | Status on the synced copies |
|---|---|---|---|
| C1 | One readable FITS primary HDU, `.fits` extension, size above 0 bytes | Yes | Met: the primary header of all 7,982 files was read without error; the dry validation of 430 copies (20260722 and 20260724) passed |
| C2 | Synced name `<YYYYMMDD>_CAM2_<seq>.fits` under the synced ZE060 tree | Yes (identity is the path) | Met on 7,982 files |
| C3 | INSTRUME `Cam2` (any case) | Yes | Met after the sync split of `Cam2+Ikon`, `Cam2+Ikon29204`, `Cam2+Ikon 29204` and `Cam2+Ixon` |
| C4 | DETECTOR is a non-blank string | Yes | Met on 7,982 files (section 4, DETECTOR) |
| C5 | INSTMODE and FILTER cards present | Yes | Met; the FILTER card is present on all 7,982 files, blank (NULL) on 106 |
| C6 | NAXIS, NAXIS1, NAXIS2 integers; PLATESCL a positive float | Yes | Met on 7,982 files (PLATESCL 0.37) |
| C7 | PROPID present (a calendar code or `UNKNOWN`) | Yes | Met; set on all files |
| C8 | OBSTYPE card present | Yes | Met on 7,982 files (section 2.3) |
| C9 | FILENAME present, non-blank | Yes | Met on 7,982 files |
| C10 | DATE-OBS as `YYYY-MM-DDTHH:MM:SS.sss` | Yes | Met on 7,982 files |
| C11 | RA and DEC present, sexagesimal, no placeholder | Yes | Not met on the 18 frames with RA, DEC and EQUINOX blank (section 5.2) |
| C12 | CHECKSUM and DATASUM written and valid | Yes | Present on 7,982 files (section 5, rule 6 of the Cam1 ICD); validity not checked in the survey |
| C13 | Numeric keywords are numbers with a decimal point; no sentinel | Out-of-range values become NULL | CCDTEMP -999 is NULL on 3,417 frames; the values of section 4 hold no other sentinel |
| C14 | Site cards (SITEID, OBSLONG, OBSLAT, OBSALT) | No (nullable) | Met on 7,982 files |
| C15 | SIMPLE, BITPIX, BSCALE, BZERO, DATE present | No | Met on 7,982 files |
| C16 | TELESCOP is `ZE060` | No (nullable) | Met on all synced files |
| C17 | Not a duplicate of an ingested `raw_path` | Yes | Not checked; no `cam2` ingestion has been made |
| C18 | Night folder equals the DATE-OBS night | Not applied | Not applied, as for Cam1 |

## 8. Open points

1. Eight kinetics frames are three-dimensional cubes. Header ingestion accepts
   them. Their reduction is out of scope of this ICD.
2. No `cam2` ingestion unit exists yet. Cam2 and Cam4 share the synced root
   `/mnt/sto01/ze060`, which is open point L-18 of the ingestion pipeline ICD. A
   per-instrument run rejects the other instrument's frames.
3. Five corrupt files are listed in
   `~/logs/ze060_pipeline/ze060_corrupt_files.tsv`. None of them can be
   recovered from the source.

## 9. References

| Document | File name | Purpose |
|---|---|---|
| Cam1 header ICD | `20261214_ROBOPD_ICD_Cam1-Header-Keywords_v02.md` | Shared rules of section 6 and the primary model |
| Cam4 header ICD | `20261214_ROBOPD_ICD_Cam4-Header-Keywords_v01.md` | Sibling ICD of the other camera on the telescopes |
| Plan for Cam1 data-model compatibility | `20261214_ROBOPD_PLA_Cam1-Data-Model-Compatibility_v02.md` | Gaps between camera, sync and model |
| Header ingestion pipeline | `20261214_ROBOPD_INF_Header-Ingestion-Pipeline_v02.md` | Description of the ingestion pipeline; open point L-18 |
| SPARC4 header keyword ICD | `20261210_PE160_ICD_SPARC4-Header-Keywords_v01.md` | Sibling ICD for SPARC4 at PE160 |
| LNA DXU header standards | `20260903_ROBOPD_STD_LNA-DXU-Header-Standards_v01.xlsx` | Standard of the primary and instrument header keywords |
| Document Naming Dictionary & Standard | `00000000_LNACONV_REF_Document-Naming-Dictionary_v02.md` | Naming formula, System and DocType codes |
| Guidelines for the LNA DMS | `20261020_LNACONV_POL_DMS-Usage-Guidelines_v01.md` | Layout of this document and versioning rules |
| Data models | `models/cam2.json`, `models/primary_table.json`, `config/config.json` (lnapgdb repository) | Source of section 4 |
| Sync pipeline | `bc060_pipeline.py`, `README.md`, `frame_type_rules.py` (lna-legacy-data-sync repository) | Source of sections 2 and 5 and of the rule codes |

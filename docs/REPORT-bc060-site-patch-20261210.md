# REPORT — BC060 site coordinates patched in place (2026-12-10)

## Why
The 2026-12-09 re-sync left SITEID/OBSLONG/OBSLAT/OBSALT NULL for every BC060
(Cam1) frame: raw /mnt/bc060 headers carry no site cards. User decision
(2026-12-10): restore the OPD values in the sync pipeline and patch the files
already synced in place (no full re-sync for the dev schema).

Values (constant `BC060_SITE` in lna-legacy-data-sync/bc060_pipeline.py, the
same ones the previous pipeline version wrote):
SITEID `OPD`, OBSLONG -45.5825, OBSLAT -22.534444444444446, OBSALT 1864.0.

## What was done
1. bc060_pipeline.py writes BC060_SITE on every frame (new syncs from the
   15:00 timer run onward).
2. /mnt/sto01/bc060: 70,617 files patched in place by a one-off script
   (systemd unit bc060-sitepatch, 10:45–12:12, 8 processes). Only the
   values of the existing four site cards changed; CHECKSUM was recomputed
   from the unchanged DATASUM. Header length, data unit, file size and mtime
   are unchanged (mtime kept so the lnapgdb watcher does not re-ingest).
   lnapgdb-ingest@cam1 was stopped during the patch and restarted after.
3. dev.primary_table: one transaction set the four site columns and the new
   CHECKSUM for the 70,617 Cam1 rows, joined on raw_path (dry run first,
   then commit; count check patched == updated).

## Verification
- Test on 3 scratch copies before the run: data bytes (md5 of the data
  unit) and data offset identical, astropy full checksum verification
  clean, header diff = 4 site cards + CHECKSUM only, re-run reports
  `already` (idempotent).
- Run result: 70,617/70,617 patched, 0 errors, 0 OOM kills; no sto01 file
  with mtime newer than the patch start.
- 40 random patched files: full checksum verification (header and data)
  clean, site values correct, on-disk CHECKSUM == dev CHECKSUM.
- dev: all 70,617 Cam1 rows now ('OPD', -45.5825, -22.534444444444446, 1864.0).
- cam1 watcher resumed from its saved state and ingested nothing.

## Notes
- astropy re-stamps CHECKSUM on flush, so the value stored in dev is read
  back from the file after writing, not taken from the in-memory header.
- The DATASUM card's comment timestamp also changed (value unchanged).
- Scratch (/ssdsto1/data/mnt/bc060_sitepatch) removed after this report.

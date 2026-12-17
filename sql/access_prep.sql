-- Preparation of the lnapgdb schema for user access (2026-12-17).
-- Run as the table owner, once per schema, BEFORE the web application's
-- backend/database/lnapgdb/archive_views.sql and before deploying the new
-- application:
--
--   psql -d lnapgdb -f sql/access_prep.sql                      (schema dev)
--   psql -d lnapgdb -v schema=cyc -f sql/access_prep.sql        (another schema)
--   psql -d lnapgdb -v force_drop_stray=on -f sql/access_prep.sql
--
-- Idempotent: a second run changes nothing. It does two things, in one
-- transaction (do not run it with psql -1):
--
-- 1. Drops DISPELEM, ARCFILE, PROCSOFT, REFERENC and PROVi from <schema>.sparc4.
--    They were added to the SPARC4 model by mistake and are already absent from
--    models/sparc4.json; the live table kept them because the schema sync
--    (model.sync_schema) never drops columns. If any of them holds a non-null
--    value the script stops with an exception: save the values first, or
--    accept the loss with -v force_drop_stray=on.
--
-- 2. Adds primary_table.public_id: the uuid that replaces the internal id in
--    everything the web application shows. NOT NULL with a volatile default
--    makes PostgreSQL rewrite the whole table under an ACCESS EXCLUSIVE lock
--    (ingestion and readers wait; about as long as a VACUUM FULL of the table).
--    Stop ingestion first.
--
-- psql variables:
--   schema           schema name, default dev
--   force_drop_stray on to drop the stray columns even when they hold values,
--                    default off
\if :{?schema}
\else
    \set schema dev
\endif
\if :{?force_drop_stray}
\else
    \set force_drop_stray off
\endif
\set ON_ERROR_STOP on

BEGIN;

SELECT set_config('access_prep.schema', :'schema', true) AS ignored,
       set_config('access_prep.force', :'force_drop_stray', true) AS ignored2 \gset

DO $stray$
DECLARE
    src text := current_setting('access_prep.schema');
    force boolean := lower(current_setting('access_prep.force')) IN ('on', 'true', 'yes', '1', 't');
    stray text[] := ARRAY['DISPELEM', 'ARCFILE', 'PROCSOFT', 'REFERENC', 'PROVi'];
    col text;
    n bigint;
BEGIN
    IF to_regclass(format('%I.sparc4', src)) IS NULL THEN
        RAISE NOTICE '%.sparc4 does not exist: nothing to drop', src;
        RETURN;
    END IF;

    FOREACH col IN ARRAY stray LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_attribute a
                        WHERE a.attrelid = to_regclass(format('%I.sparc4', src))
                          AND a.attname = col AND a.attnum > 0 AND NOT a.attisdropped) THEN
            CONTINUE;
        END IF;

        EXECUTE format('SELECT count(%I) FROM %I.sparc4', col, src) INTO n;
        IF n > 0 AND NOT force THEN
            RAISE EXCEPTION '%', format(
                '%I.sparc4.%I holds %s non-null value(s): save them first (for example \copy (SELECT id, %I FROM %I.sparc4 WHERE %I IS NOT NULL) TO sparc4_%s.csv CSV HEADER), then re-run with -v force_drop_stray=on to drop them',
                src, col, n, col, src, col, col);
        END IF;

        EXECUTE format('ALTER TABLE %I.sparc4 DROP COLUMN %I', src, col);
        RAISE NOTICE 'dropped %.sparc4.% (% non-null value(s))', src, col, n;
    END LOOP;
END
$stray$;

ALTER TABLE :"schema".primary_table
    ADD COLUMN IF NOT EXISTS public_id uuid NOT NULL DEFAULT gen_random_uuid();

-- Same name as the constraint that lnapgdb/model.py creates on a new
-- deployment (unique=True on public_id), so the two never coexist.
CREATE UNIQUE INDEX IF NOT EXISTS primary_table_public_id_key
    ON :"schema".primary_table (public_id);

COMMIT;

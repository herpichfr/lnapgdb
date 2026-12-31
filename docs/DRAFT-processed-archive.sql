-- =====================================================================
--  DRAFT - NOT TO BE RUN - phase 9 proposal, 2026-12-31
--  Never executed or parsed by PostgreSQL. Review and test first.
--  Kept in lnapgdb/docs until production; then it moves to the portal
--  repository (owned by the LNAWUI session).
-- =====================================================================
-- Views, functions and grants that would expose the processed data and
-- the stamps. See PLAN-processed-exposure.md.
--
-- Proposed home: wuilna-observations,
--   backend/database/lnapgdb/archive_processed.sql,
-- included from archive_views.sql with \ir AFTER its $grants$ block and
-- BEFORE its COMMIT. Placed earlier, the grant loop of archive_views.sql
-- would give wuilna_sql every view, including the portal-only ones.
--
-- No BEGIN/COMMIT of its own. The source schema is the one archive_views.sql
-- sets (archive_views.schema, from psql -v schema=..., default dev).
-- Needs the functions archive.is_released and archive.night_end.
--
-- Rules: views join base tables only, never another archive view (the DROP
-- loop of archive_views.sql has no order). No path, internal id, FITS card
-- JSON or error text in any view. wuilna_sql gets the public tier only.

-- Guard: remove this block when the draft is approved.
DO $draft$
BEGIN
    RAISE EXCEPTION 'DRAFT-processed-archive.sql is a draft: not to be run';
END
$draft$;

-- ---------------------------------------------------------------- views
DO $views$
DECLARE
    src text := current_setting('archive_views.schema');
    member boolean;
    sfx text;
    vis text;
    seq_vis text;
    release_at text;
    seq_extra text;
    from_frame text;
    frame_cols text;
    cat_cols text;
    seq_cols text;
    v record;
BEGIN
    IF to_regclass(format('%I.processed_table', src)) IS NULL THEN
        RAISE NOTICE 'no processed tables in %: nothing to build', src;
        RETURN;
    END IF;

    -- Only deliveries from a committed robo43 (load.frozen) are shown, so a
    -- --allow-test load in dev never reaches the web.
    from_frame := format($q$
        FROM %1$I.processed_table t
        JOIN %1$I.processed_load l
          ON l.manifest_uuid = t.manifest_uuid AND l.frozen
        LEFT JOIN %1$I.primary_table p ON p.id = t.raw_id
        LEFT JOIN %1$I.processed_pipeline pl ON pl.pipeline_id = t.pipeline_id$q$,
        src);

    frame_cols := $q$
        t.produuid, p.public_id AS raw_public_id, t.instrume, t.night,
        t.rawfile, t.instmode,
        p."OBJECT", p."OBSTYPE", p."DATE-OBS", p."PROPID",
        t.proc_status, t.failflag, t.config_hash,
        t.stage_reduce, t.stage_astrometry, t.stage_photometry, t.date_proc,
        COALESCE(t.file_state IN ('present', 'superseded'), false)
            AS file_available,
        pl.pipename, pl.pipemode, pl.pipever, pl.pipegit, pl.pipetag,
        pl.pipecfg, pl.instpsha, t.instprof, t.instpver,
        t.bias_uuid, t.dark_uuid, t.flat_uuid, t.mask_uuid,
        t.nbadcol, t.bunit, t.gain_e_adu, t.read_noise_e, t.oscan_level,
        t.med_raw, t.med_bias, t.med_dark, t.med_flat, t.cr_npix, t.cr_frac,
        t.calib_fallback, t.astrsolv, t.astrrms, t.astrnmat, t.astrscl,
        t.airmass, t.fwhm_arcsec, t.sky_level, t.sky_rms, t.nsources,
        t.nsatur$q$;

    cat_cols := $q$
        c.cat_uuid, t.produuid, p.public_id AS raw_public_id, t.instrume,
        c.night, p."OBJECT", p."OBSTYPE", p."DATE-OBS", p."PROPID",
        c.n_sources, c.sources_loaded,
        COALESCE(c.file_state IN ('present', 'superseded'), false)
            AS file_available,
        c.fluxunit, c.exptime, c.imnaxis1, c.imnaxis2, c.ra_cen, c.dec_cen,
        c.zpmeth, c.magsys, c.photomet, c.zpinst, c.zp, c.zperr, c.zprms,
        c.zpnstar, c.zpnxp, c.zpband, c.zpaper, c.zpcolnm, c.zpcolb,
        c.zpcolc0, c.zpsurfo, c.zpsf, c.zppsf, c.zppsferr, c.zppsfn,
        c.zppcolb, c.zppcolc0, c.zpps, c.aperd, c.aperr, c.apcor, c.apcore,
        c.apcorn, c.apcormt, c.limmag5, c.psfnstar, c.psffwhm, c.psfchi2,
        c.psfhs$q$;

    seq_cols := $q$
        q.uuid AS seq_uuid, q.name, q.night, q.instrume, q.object, q.filter,
        q.channel, q.retarder, q.positions, q.n_frames, q.n_pairs,
        q.beam_dx, q.beam_dy, q.beam_scatter, q.theta0_deg, q.status,
        q.failflag, q.config_hash, q.polcfg, q.fluxunit, q.ebeam,
        q.qinst, q.uinst, q.qinsterr, q.uinsterr, q.th0err, q.polsign,
        q.quref, q.th0ref,
        COALESCE(q.file_state IN ('present', 'superseded'), false)
            AS file_available,
        pl.pipename, pl.pipemode, pl.pipever, pl.pipegit, pl.pipetag$q$;

    FOREACH member IN ARRAY ARRAY[false, true] LOOP
        sfx := CASE WHEN member THEN '_member' ELSE '' END;
        -- Public: the frame must have a raw row that is released. No raw row
        -- means unknown embargo, so it is hidden (fail closed).
        vis := CASE WHEN member THEN 'true' ELSE
            $q$p.id IS NOT NULL
               AND archive.is_released(p."OBSTYPE", p."DATE-OBS")$q$ END;
        release_at := CASE WHEN member THEN
            $q$, ((archive.night_end(p."DATE-OBS") AT TIME ZONE 'UTC')
                  + interval '18 months') AT TIME ZONE 'UTC' AS release_at$q$
            ELSE '' END;

        EXECUTE format($q$
            CREATE VIEW archive.processed_table%1$s
                WITH (security_barrier = true) AS
            SELECT %2$s %3$s %4$s
             WHERE t.is_current AND t.produuid IS NOT NULL
               AND t.proc_status <> 'failed' AND %5$s$q$,
            sfx, frame_cols, release_at, from_frame, vis);

        EXECUTE format($q$
            CREATE VIEW archive.processed_catalog%1$s
                WITH (security_barrier = true) AS
            SELECT %2$s %3$s %4$s
              JOIN %6$I.processed_catalog c
                ON c.frame_id = t.id AND c.is_current
             WHERE t.is_current AND t.produuid IS NOT NULL AND %5$s$q$,
            sfx, cat_cols, release_at, from_frame, vis, src);

        -- Releases: the members, whatever is_current says now. The embargo
        -- still applies (decision 2). Read from the membership tables, so no
        -- dependency on the release_<name>_* views of phase 8.
        EXECUTE format($q$
            CREATE VIEW archive.processed_release_frame%1$s
                WITH (security_barrier = true) AS
            SELECT r.name AS release, m.cat_uuid, %2$s %3$s %4$s
              JOIN %6$I.processed_release_member m ON m.frame_id = t.id
              JOIN %6$I.processed_release r
                ON r.release_id = m.release_id AND r.frozen_at IS NOT NULL
             WHERE %5$s$q$,
            sfx, frame_cols, release_at, from_frame, vis, src);

        EXECUTE format($q$
            CREATE VIEW archive.processed_release_catalog%1$s
                WITH (security_barrier = true) AS
            SELECT r.name AS release, %2$s %3$s %4$s
              JOIN %6$I.processed_release_member m ON m.frame_id = t.id
              JOIN %6$I.processed_release r
                ON r.release_id = m.release_id AND r.frozen_at IS NOT NULL
              JOIN %6$I.processed_catalog c ON c.cat_uuid = m.cat_uuid
             WHERE %5$s$q$,
            sfx, cat_cols, release_at, from_frame, vis, src);

        -- A sequence is public only when EVERY input frame is mapped and
        -- released. COALESCE: a NULL PROPID or date must not pass.
        seq_vis := CASE WHEN member THEN 'true' ELSE format($q$
            EXISTS (SELECT 1 FROM %1$I.processed_polframe f
                     WHERE f.seq_id = q.seq_id)
            AND NOT EXISTS (
                SELECT 1 FROM %1$I.processed_polframe f
                  LEFT JOIN %1$I.primary_table p ON p.id = f.raw_id
                 WHERE f.seq_id = q.seq_id
                   AND (p.id IS NULL OR NOT COALESCE(
                        archive.is_released(p."OBSTYPE", p."DATE-OBS"), false)))
            $q$, src) END;
        -- Member tier: release_at is that of the last frame (NULL if unknown),
        -- propids holds NULL for an unmapped frame, so "propids <@ mine"
        -- fails for it.
        seq_extra := CASE WHEN member THEN format($q$,
            (SELECT CASE WHEN bool_or(p.id IS NULL
                             OR archive.night_end(p."DATE-OBS") IS NULL)
                    THEN NULL ELSE max(
                        ((archive.night_end(p."DATE-OBS") AT TIME ZONE 'UTC')
                         + interval '18 months') AT TIME ZONE 'UTC') END
               FROM %1$I.processed_polframe f
               LEFT JOIN %1$I.primary_table p ON p.id = f.raw_id
              WHERE f.seq_id = q.seq_id) AS release_at,
            (SELECT array_agg(DISTINCT p."PROPID"::text)
               FROM %1$I.processed_polframe f
               LEFT JOIN %1$I.primary_table p ON p.id = f.raw_id
              WHERE f.seq_id = q.seq_id) AS propids$q$, src) ELSE '' END;

        EXECUTE format($q$
            CREATE VIEW archive.processed_polseq%1$s
                WITH (security_barrier = true) AS
            SELECT %2$s %3$s
              FROM %4$I.processed_polseq q
              JOIN %4$I.processed_load l
                ON l.manifest_uuid = q.manifest_uuid AND l.frozen
              LEFT JOIN %4$I.processed_pipeline pl
                ON pl.pipeline_id = q.pipeline_id
             WHERE q.is_current AND q.uuid IS NOT NULL
               AND q.path IS NOT NULL AND %5$s$q$,
            sfx, seq_cols, seq_extra, src, seq_vis);

        EXECUTE format($q$
            CREATE VIEW archive.processed_release_polseq%1$s
                WITH (security_barrier = true) AS
            SELECT r.name AS release, %2$s %3$s
              FROM %4$I.processed_release_polseq rq
              JOIN %4$I.processed_release r
                ON r.release_id = rq.release_id AND r.frozen_at IS NOT NULL
              JOIN %4$I.processed_polseq q ON q.seq_id = rq.seq_id
              JOIN %4$I.processed_load l
                ON l.manifest_uuid = q.manifest_uuid AND l.frozen
              LEFT JOIN %4$I.processed_pipeline pl
                ON pl.pipeline_id = q.pipeline_id
             WHERE q.uuid IS NOT NULL AND %5$s$q$,
            sfx, seq_cols, seq_extra, src, seq_vis);

        -- Children of current or released sequences. POLPOS stays internal
        -- (download the _pol.fits). product_path, raw_name, rawfile dropped.
        FOR v IN SELECT * FROM (VALUES
            ('processed_polframe', 'processed_polframe',
             $q$f.frame, f.position, f.psi, f.dx, f.dy, f.exptime, f.used,
                f.product_uuid,
                (SELECT p.public_id FROM %1$I.primary_table p
                  WHERE p.id = f.raw_id) AS raw_public_id$q$),
            ('processed_polsrc', 'processed_polsrc',
             $q$f.pair_id, f.x_lower, f.y_lower, f.x_upper, f.y_upper, f.ra,
                f.dec, f.aper_px, f.q, f.u, f.v, f.sigma_q, f.sigma_u,
                f.sigma_v, f.p, f.p_err, f.p_debiased, f.theta, f.theta_err,
                f.k, f.n_pos, f.sigma_fit, f.sigma_photon, f.sigma_z_photon,
                f.flux_e, f.flux_o, f.snr, f.flags, f.r_centre, f.target$q$),
            ('processed_polaper', 'processed_polaper',
             $q$f.pair_id, f.aper_px, f.q, f.u, f.v, f.sigma_q, f.sigma_u,
                f.sigma_v, f.p, f.p_err, f.p_debiased, f.theta, f.theta_err,
                f.k, f.n_pos, f.sigma_fit, f.sigma_photon, f.sigma_z_photon,
                f.flux_e, f.flux_o, f.snr, f.flags$q$)
        ) AS u(view_name, table_name, cols)
        LOOP
            EXECUTE format($q$
                CREATE VIEW archive.%1$I WITH (security_barrier = true) AS
                SELECT q.uuid AS seq_uuid, %2$s
                  FROM %3$I.%4$I f
                  JOIN %3$I.processed_polseq q ON q.seq_id = f.seq_id
                  JOIN %3$I.processed_load l
                    ON l.manifest_uuid = q.manifest_uuid AND l.frozen
                 WHERE q.uuid IS NOT NULL
                   AND (q.is_current OR EXISTS (
                        SELECT 1 FROM %3$I.processed_release_polseq rq
                          JOIN %3$I.processed_release r
                            ON r.release_id = rq.release_id
                           AND r.frozen_at IS NOT NULL
                         WHERE rq.seq_id = q.seq_id))
                   AND %5$s$q$,
                v.view_name || sfx, format(v.cols, src), src, v.table_name,
                seq_vis);
        END LOOP;
    END LOOP;

    -- Calibration masters: no embargo, as raw ZERO/BIAS/FLAT/DARK frames.
    EXECUTE format($q$
        CREATE VIEW archive.processed_master WITH (security_barrier = true) AS
        SELECT ms.uuid, ms.cal_type, ms.instrume, ms.filter, ms.flat_kind,
               ms.exptime, ms.ccd_temp, ms.readout, ms.night, ms.source_nights,
               ms.n_combine, ms.n_rejected, ms.comb_method, ms.gain_e_adu,
               ms.read_noise_e, ms.oscan_level, ms.n_cold, ms.frac_cold,
               ms.is_current, pl.pipename, pl.pipever, pl.pipegit, pl.pipetag
          FROM %1$I.processed_master ms
          JOIN %1$I.processed_load l
            ON l.manifest_uuid = ms.manifest_uuid AND l.frozen
          LEFT JOIN %1$I.processed_pipeline pl
            ON pl.pipeline_id = ms.pipeline_id
         WHERE ms.file_state IN ('present', 'kept', 'superseded')$q$, src);

    EXECUTE format($q$
        CREATE VIEW archive.processed_master_input
            WITH (security_barrier = true) AS
        SELECT mi.master_uuid, p.public_id AS raw_public_id, mi.accepted
          FROM %1$I.processed_master_input mi
          JOIN %1$I.processed_master ms ON ms.uuid = mi.master_uuid
          JOIN %1$I.processed_load l
            ON l.manifest_uuid = ms.manifest_uuid AND l.frozen
          JOIN %1$I.primary_table p ON p.id = mi.raw_id
         WHERE archive.is_released(p."OBSTYPE", p."DATE-OBS")$q$, src);

    -- selection (jsonb) and release_id stay internal.
    EXECUTE format($q$
        CREATE VIEW archive.processed_release
            WITH (security_barrier = true) AS
        SELECT r.name, r.description, r.created_at, r.frozen_at
          FROM %1$I.processed_release r
         WHERE r.frozen_at IS NOT NULL$q$, src);

    -- Stamps are public (user decision): no embargo filter. Processed stamp
    -- paths are not here: they sit beside the FITS products, and the backend
    -- gets them from archive.processed_file.
    EXECUTE format($q$
        CREATE VIEW archive.processed_stamp_portal
            WITH (security_barrier = true) AS
        SELECT t.produuid, p.public_id AS raw_public_id, t.is_current,
               t.stamp_stretch, t.stamp_orientation,
               t.thumb_width, t.thumb_height, t.thumb_sha256,
               t.preview_width, t.preview_height, t.preview_sha256
          FROM %1$I.processed_table t
          JOIN %1$I.processed_load l
            ON l.manifest_uuid = t.manifest_uuid AND l.frozen
          LEFT JOIN %1$I.primary_table p ON p.id = t.raw_id
         WHERE t.produuid IS NOT NULL
           AND t.stamp_file_state IN ('present', 'superseded')$q$, src);

    -- Raw stamps: paths relative to the stamps root, which Apache may serve.
    IF to_regclass(format('%I.raw_stamp', src)) IS NOT NULL THEN
        EXECUTE format($q$
            CREATE VIEW archive.raw_stamp_portal
                WITH (security_barrier = true) AS
            SELECT p.public_id, st.thumb_path, st.preview_path,
                   st.thumb_sha256, st.preview_sha256,
                   st.thumb_width, st.thumb_height,
                   st.preview_width, st.preview_height
              FROM %1$I.raw_stamp st
              JOIN %1$I.primary_table p ON p.id = st.raw_id
             WHERE st.status = 'ok'$q$, src);
    END IF;
END
$views$;

-- --------------------------------------------------------------- functions
-- DROP then CREATE: CREATE OR REPLACE cannot change a return type. They are
-- SECURITY DEFINER (owner mypguser), static SQL only, fixed search_path.
-- A SET statement_timeout clause would not bound the running statement; the
-- limit is the one of the roles (15 s on wuilna_ro and wuilna_sql today).
--
-- Index, made by lnapgdb (processed_model.py), not here: since 2026-12-31
-- ix_processed_source_zone, zones of 1 arcmin in declination:
--   ((floor("DEC_deg" * 60.0)::integer), "RA_deg")
-- The zone term below must stay written as that expression, or the index
-- cannot bound RA (docs/REPORT-cone-index-20261231.md).
DO $funcs$
DECLARE
    src text := current_setting('archive_views.schema');
BEGIN
    DROP FUNCTION IF EXISTS archive.processed_cone(
        double precision, double precision, double precision, integer, text);
    DROP FUNCTION IF EXISTS archive.processed_cone_member(
        double precision, double precision, double precision, integer, text,
        boolean, text[]);
    DROP FUNCTION IF EXISTS archive.processed_cone_any(
        double precision, double precision, double precision, integer, text,
        boolean, text[]);
    DROP FUNCTION IF EXISTS archive.processed_file(
        text, uuid, boolean, text[]);

    IF to_regclass(format('%I.processed_source', src)) IS NULL THEN
        RETURN;
    END IF;

    EXECUTE format($q$
CREATE FUNCTION archive.processed_cone_any(
    p_ra double precision, p_dec double precision,
    p_radius_arcsec double precision, p_max_rows integer, p_release text,
    p_all boolean, p_propids text[])
RETURNS TABLE (
    cat_uuid uuid, produuid uuid, raw_public_id uuid, night date,
    date_obs text, number integer, ra_deg double precision,
    dec_deg double precision, dist_arcsec double precision,
    ra_err_arcsec real, dec_err_arcsec real,
    flux_auto real, fluxerr_auto real, mag_auto_cal real,
    flux_psf real, fluxerr_psf real, mag_psf_cal real,
    flux_aper real[], fluxerr_aper real[], mag_aper_cal real[],
    fwhm real, ellipticity real, snr real, flags integer, flags_psf integer,
    imaflags_iso integer, gaia_source_id bigint)
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, pg_temp AS $body$
#variable_conflict use_column
DECLARE
    v_max integer := least(greatest(COALESCE(p_max_rows, 1000), 1), 5000);
    v_r double precision;
    v_dra double precision;
    v_zones integer[];
    v_lo1 double precision := 0;  v_hi1 double precision := 360;
    v_lo2 double precision := 1;  v_hi2 double precision := 0;  -- empty
BEGIN
    -- NaN fails these comparisons too.
    IF p_ra IS NULL OR p_dec IS NULL OR p_radius_arcsec IS NULL
       OR NOT (p_ra >= 0 AND p_ra < 360 AND p_dec >= -90 AND p_dec <= 90
               AND p_radius_arcsec > 0 AND p_radius_arcsec <= 300) THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE =
            'cone search: 0 <= ra < 360, -90 <= dec <= 90, radius 0-300 arcsec';
    END IF;
    v_r := p_radius_arcsec / 3600.0;
    v_zones := ARRAY(SELECT generate_series(
        floor((p_dec - v_r) * 60.0)::integer,
        floor((p_dec + v_r) * 60.0)::integer));
    IF abs(p_dec) + v_r < 90 THEN
        v_dra := asind(least(1.0, sind(v_r) / cosd(p_dec)));
        v_lo1 := p_ra - v_dra;
        v_hi1 := p_ra + v_dra;
        IF v_lo1 < 0 THEN
            v_lo2 := v_lo1 + 360;  v_hi2 := 360;  v_lo1 := 0;
        ELSIF v_hi1 >= 360 THEN
            v_lo2 := 0;  v_hi2 := v_hi1 - 360;  v_hi1 := 360;
        END IF;
    END IF;

    RETURN QUERY
    SELECT so.cat_uuid, t.produuid, p.public_id, so.night,
           p."DATE-OBS"::text, so.number, so."RA_deg", so."DEC_deg",
           d.dist * 3600.0, so."RA_ERR_arcsec", so."DEC_ERR_arcsec",
           so."FLUX_AUTO", so."FLUXERR_AUTO", so."MAG_AUTO_CAL",
           so."FLUX_PSF", so."FLUXERR_PSF", so."MAG_PSF_CAL",
           ARRAY[so."FLUX_APER_1", so."FLUX_APER_2", so."FLUX_APER_3",
                 so."FLUX_APER_4", so."FLUX_APER_5"],
           ARRAY[so."FLUXERR_APER_1", so."FLUXERR_APER_2",
                 so."FLUXERR_APER_3", so."FLUXERR_APER_4",
                 so."FLUXERR_APER_5"],
           ARRAY[so."MAG_APER_CAL_1", so."MAG_APER_CAL_2",
                 so."MAG_APER_CAL_3", so."MAG_APER_CAL_4",
                 so."MAG_APER_CAL_5"],
           so."FWHM", so."ELLIPTICITY", so."SNR", so."FLAGS", so."FLAGS_PSF",
           so."IMAFLAGS_ISO", so."GAIA_SOURCE_ID"
      FROM %1$I.processed_source so
      JOIN %1$I.processed_catalog c ON c.cat_uuid = so.cat_uuid
      JOIN %1$I.processed_table t ON t.id = c.frame_id
      JOIN %1$I.processed_load l
        ON l.manifest_uuid = t.manifest_uuid AND l.frozen
      LEFT JOIN %1$I.primary_table p ON p.id = t.raw_id
     CROSS JOIN LATERAL (SELECT 2.0 * asind(least(1.0, sqrt(
            power(sind((so."DEC_deg" - p_dec) / 2.0), 2)
            + cosd(p_dec) * cosd(so."DEC_deg")
              * power(sind((so."RA_deg" - p_ra) / 2.0), 2)))) AS dist) d
     WHERE so."DEC_deg" BETWEEN p_dec - v_r AND p_dec + v_r
       AND floor(so."DEC_deg" * 60.0)::integer = ANY (v_zones)
       AND (so."RA_deg" BETWEEN v_lo1 AND v_hi1
            OR so."RA_deg" BETWEEN v_lo2 AND v_hi2)
       AND d.dist <= v_r
       AND CASE WHEN p_release IS NULL THEN c.is_current AND t.is_current
                ELSE EXISTS (
                    SELECT 1 FROM %1$I.processed_release_member m
                      JOIN %1$I.processed_release r
                        ON r.release_id = m.release_id
                     WHERE r.name = p_release AND r.frozen_at IS NOT NULL
                       AND m.frame_id = t.id AND m.cat_uuid = c.cat_uuid)
           END
       AND (p_all OR (p.id IS NOT NULL AND (
                archive.is_released(p."OBSTYPE", p."DATE-OBS")
                OR p."PROPID" = ANY (COALESCE(p_propids, '{}'::text[])))))
     ORDER BY d.dist, so.night, so.cat_uuid, so.number
     LIMIT v_max;
END
$body$ $q$, src);

    -- Public cone: released frames only.
    EXECUTE $q$
CREATE FUNCTION archive.processed_cone(
    p_ra double precision, p_dec double precision,
    p_radius_arcsec double precision, p_max_rows integer DEFAULT 1000,
    p_release text DEFAULT NULL)
RETURNS TABLE (
    cat_uuid uuid, produuid uuid, raw_public_id uuid, night date,
    date_obs text, number integer, ra_deg double precision,
    dec_deg double precision, dist_arcsec double precision,
    ra_err_arcsec real, dec_err_arcsec real,
    flux_auto real, fluxerr_auto real, mag_auto_cal real,
    flux_psf real, fluxerr_psf real, mag_psf_cal real,
    flux_aper real[], fluxerr_aper real[], mag_aper_cal real[],
    fwhm real, ellipticity real, snr real, flags integer, flags_psf integer,
    imaflags_iso integer, gaia_source_id bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $body$
    SELECT * FROM archive.processed_cone_any(
        p_ra, p_dec, p_radius_arcsec, p_max_rows, p_release, false, NULL)
$body$ $q$;

    -- Staff (p_all) and project members (p_propids). The portal decides
    -- (EmbargoPolicy), as it does for primary_table_member.
    EXECUTE $q$
CREATE FUNCTION archive.processed_cone_member(
    p_ra double precision, p_dec double precision,
    p_radius_arcsec double precision, p_max_rows integer DEFAULT 1000,
    p_release text DEFAULT NULL, p_all boolean DEFAULT false,
    p_propids text[] DEFAULT NULL)
RETURNS TABLE (
    cat_uuid uuid, produuid uuid, raw_public_id uuid, night date,
    date_obs text, number integer, ra_deg double precision,
    dec_deg double precision, dist_arcsec double precision,
    ra_err_arcsec real, dec_err_arcsec real,
    flux_auto real, fluxerr_auto real, mag_auto_cal real,
    flux_psf real, fluxerr_psf real, mag_psf_cal real,
    flux_aper real[], fluxerr_aper real[], mag_aper_cal real[],
    fwhm real, ellipticity real, snr real, flags integer, flags_psf integer,
    imaflags_iso integer, gaia_source_id bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $body$
    SELECT * FROM archive.processed_cone_any(
        p_ra, p_dec, p_radius_arcsec, p_max_rows, p_release,
        COALESCE(p_all, false), p_propids)
$body$ $q$;

    -- One file by opaque id. The only place a path leaves the database.
    -- kinds: product, catalog, polseq (embargoed); master, thumb, preview
    -- (public). The portal must still check the path is under the data root.
    EXECUTE format($q$
CREATE FUNCTION archive.processed_file(
    p_kind text, p_uuid uuid, p_all boolean DEFAULT false,
    p_propids text[] DEFAULT NULL)
RETURNS TABLE (path text, sha256 text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $body$
    (SELECT CASE p_kind WHEN 'thumb' THEN t.thumb_path
                        WHEN 'preview' THEN t.preview_path
                        ELSE t.product_path END,
            CASE p_kind WHEN 'thumb' THEN t.thumb_sha256
                        WHEN 'preview' THEN t.preview_sha256
                        ELSE t.checksum_sha256 END
       FROM %1$I.processed_table t
       JOIN %1$I.processed_load l
         ON l.manifest_uuid = t.manifest_uuid AND l.frozen
       LEFT JOIN %1$I.primary_table p ON p.id = t.raw_id
      WHERE p_kind IN ('product', 'thumb', 'preview')
        AND t.produuid = p_uuid
        AND CASE WHEN p_kind = 'product'
                 THEN t.file_state IN ('present', 'superseded')
                 ELSE t.stamp_file_state IN ('present', 'superseded') END
        AND (t.is_current OR EXISTS (
                SELECT 1 FROM %1$I.processed_release_member m
                  JOIN %1$I.processed_release r
                    ON r.release_id = m.release_id AND r.frozen_at IS NOT NULL
                 WHERE m.frame_id = t.id))
        AND (p_kind IN ('thumb', 'preview') OR p_all
             OR (p.id IS NOT NULL AND (
                    archive.is_released(p."OBSTYPE", p."DATE-OBS")
                    OR p."PROPID" = ANY (COALESCE(p_propids, '{}'::text[])))))
      ORDER BY t.is_current DESC, t.id DESC
      LIMIT 1)
    UNION ALL
    SELECT c.path, c.sha256
      FROM %1$I.processed_catalog c
      JOIN %1$I.processed_table t ON t.id = c.frame_id
      JOIN %1$I.processed_load l
        ON l.manifest_uuid = t.manifest_uuid AND l.frozen
      LEFT JOIN %1$I.primary_table p ON p.id = t.raw_id
     WHERE p_kind = 'catalog' AND c.cat_uuid = p_uuid
       AND c.file_state IN ('present', 'superseded')
       AND ((c.is_current AND t.is_current) OR EXISTS (
                SELECT 1 FROM %1$I.processed_release_member m
                  JOIN %1$I.processed_release r
                    ON r.release_id = m.release_id AND r.frozen_at IS NOT NULL
                 WHERE m.cat_uuid = c.cat_uuid))
       AND (p_all OR (p.id IS NOT NULL AND (
                archive.is_released(p."OBSTYPE", p."DATE-OBS")
                OR p."PROPID" = ANY (COALESCE(p_propids, '{}'::text[])))))
    UNION ALL
    SELECT ms.path, ms.sha256
      FROM %1$I.processed_master ms
      JOIN %1$I.processed_load l
        ON l.manifest_uuid = ms.manifest_uuid AND l.frozen
     WHERE p_kind = 'master' AND ms.uuid = p_uuid
       AND ms.file_state IN ('present', 'kept', 'superseded')
    UNION ALL
    SELECT q.path, q.sha256
      FROM %1$I.processed_polseq q
      JOIN %1$I.processed_load l
        ON l.manifest_uuid = q.manifest_uuid AND l.frozen
     WHERE p_kind = 'polseq' AND q.uuid = p_uuid
       AND q.file_state IN ('present', 'superseded')
       AND (q.is_current OR EXISTS (
                SELECT 1 FROM %1$I.processed_release_polseq rq
                  JOIN %1$I.processed_release r
                    ON r.release_id = rq.release_id
                   AND r.frozen_at IS NOT NULL
                 WHERE rq.seq_id = q.seq_id))
       AND (p_all OR (
            EXISTS (SELECT 1 FROM %1$I.processed_polframe f
                     WHERE f.seq_id = q.seq_id)
            AND NOT EXISTS (
                SELECT 1 FROM %1$I.processed_polframe f
                  LEFT JOIN %1$I.primary_table p ON p.id = f.raw_id
                 WHERE f.seq_id = q.seq_id
                   AND (p.id IS NULL OR NOT COALESCE(
                        archive.is_released(p."OBSTYPE", p."DATE-OBS")
                        OR p."PROPID" = ANY (COALESCE(p_propids, '{}'::text[])),
                        false)))))
$body$ $q$, src);
END
$funcs$;

-- ------------------------------------------------------------------ grants
-- archive_views.sql has already revoked everything on the source schema
-- (tables, partitions, release views) and on schema archive from both roles.
DO $grants$
DECLARE
    v record;
    -- What the SQL console reads: the public tier, no sources, no pol
    -- source tables, no stamps, no functions.
    console text[] := ARRAY[
        'processed_table', 'processed_catalog', 'processed_master',
        'processed_master_input', 'processed_polseq', 'processed_polframe',
        'processed_release', 'processed_release_frame',
        'processed_release_catalog', 'processed_release_polseq'];
    fn record;
BEGIN
    FOR v IN SELECT c.relname FROM pg_class c
              JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'archive' AND c.relkind = 'v'
               AND (c.relname LIKE 'processed\_%' OR c.relname = 'raw_stamp_portal')
    LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wuilna_ro') THEN
            EXECUTE format('GRANT SELECT ON archive.%I TO wuilna_ro', v.relname);
        END IF;
        IF v.relname = ANY (console)
           AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wuilna_sql') THEN
            EXECUTE format('GRANT SELECT ON archive.%I TO wuilna_sql', v.relname);
        END IF;
    END LOOP;

    FOR fn IN SELECT p.oid::regprocedure::text AS sig, p.proname
               FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
              WHERE n.nspname = 'archive'
                AND p.proname IN ('processed_cone', 'processed_cone_member',
                                  'processed_cone_any', 'processed_file')
    LOOP
        -- New functions are executable by PUBLIC until revoked.
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', fn.sig);
        IF fn.proname <> 'processed_cone_any'
           AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wuilna_ro') THEN
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO wuilna_ro', fn.sig);
        END IF;
    END LOOP;
END
$grants$;

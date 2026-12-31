#!/usr/bin/env python3
"""
The tables of the processed data delivered by robo43, and the view that tells
it which files must be kept (docs/DESIGN-processed-loader.md, sections 3, 8).

They are SQLAlchemy Core tables on their own MetaData, not part of
build_models: --reset-db and create_all of the raw models can then never drop
or touch them, and no JSON model is needed (its types lack real and bigint).

primary_table belongs to lnapgdb.model. It is only referred to, through a stub
on a MetaData of its own, so that create_all and drop_all here never see it.

Columns that come from the FITS files or the robo43 contract keep their names,
case included.
"""

from types import SimpleNamespace

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey,
    Identity, Index, Integer, MetaData, PrimaryKeyConstraint, SmallInteger,
    Table, Text, UniqueConstraint, text,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import (
    ARRAY, DOUBLE_PRECISION, JSONB, REAL, UUID,
)

PINNED_VIEW = 'processed_pinned'
# The views of a frozen release: release_<name>_<suffix>.
RELEASE_VIEWS = ('frames', 'sources', 'sequences')


def _cols(type_, names, **kwargs):
    """One column of `type_` for each of the space-separated `names`."""
    return [Column(name, type_, **kwargs) for name in names.split()]


def _primary_table_id(schema):
    """The column the raw_id foreign keys point to, on a throwaway MetaData."""
    stub = Table('primary_table', MetaData(),
                 Column('id', Integer, primary_key=True), schema=schema)
    return stub.c.id


def _one_of(table, column, values):
    """CHECK that `column` is one of `values`."""
    listed = ', '.join(f"'{value}'" for value in values.split())
    return CheckConstraint(f'{column} IN ({listed})',
                           name=f'ck_{table}_{column}')


def _pipeline_id(schema):
    """The column that names the code behind a product, master or sequence."""
    # NOTE: RESTRICT: this is provenance, which a released row keeps for good.
    return Column('pipeline_id', Integer,
                  ForeignKey(f'{schema}.processed_pipeline.pipeline_id',
                             ondelete='RESTRICT'))


def _source_columns():
    """The catalogue columns that are stored (design section 3)."""
    numbered = {stem: ' '.join(f'{stem}_{i}' for i in range(1, 6))
                for stem in ('FLUX_APER', 'FLUXERR_APER', 'MAG_APER_CAL')}
    return [
        *_cols(DOUBLE_PRECISION, 'RA_deg DEC_deg'),
        *_cols(REAL, 'X_IMAGE Y_IMAGE ERRX_IMAGE ERRY_IMAGE '
                     'RA_ERR_arcsec DEC_ERR_arcsec'),
        *_cols(REAL, f'FLUX_AUTO FLUXERR_AUTO {numbered["FLUX_APER"]} '
                     f'{numbered["FLUXERR_APER"]} FLUX_PSF FLUXERR_PSF'),
        *_cols(REAL, f'MAG_AUTO_CAL {numbered["MAG_APER_CAL"]} MAG_PSF_CAL '
                     'ZPSRC ZPSRC_PSF BP_RP_ZP'),
        *_cols(REAL, 'CHI2_CORE CHI2_STAMP SKY_FIT SPREAD_PSF BACKGROUND '
                     'FLUX_MAX FWHM_IMAGE FWHM A_IMAGE B_IMAGE THETA_IMAGE '
                     'ELONGATION ELLIPTICITY FLUX_RADIUS KRON_RADIUS '
                     'ISOAREA_IMAGE SNR'),
        *_cols(Integer, 'FLAGS FLAGS_PSF IMAFLAGS_ISO NIMAFLAGS_ISO'),
        Column('NSRC_FIT', SmallInteger),
        Column('GAIA_SOURCE_ID', BigInteger),
        *_cols(REAL, 'GAIA_SEP_ARCSEC REFMAG REFMAGERR'),
    ]


def _stokes_columns():
    """The Stokes columns shared by POLSRC and POLAPER, typed as their TFORM."""
    return [
        *_cols(DOUBLE_PRECISION,
               'q u v sigma_q sigma_u sigma_v p p_err p_debiased theta '
               'theta_err k'),
        Column('n_pos', Integer),
        *_cols(DOUBLE_PRECISION,
               'sigma_fit sigma_photon sigma_z_photon flux_e flux_o snr'),
        Column('flags', Integer),
    ]


def build_processed(schema):
    """
    Build the processed-data tables of `schema`. Each call makes its own
    MetaData. Returns a namespace with `schema`, `metadata`, `tables`
    ({name: Table}) and one attribute per table.
    """
    metadata = MetaData(schema=schema)
    primary_id = _primary_table_id(schema)

    def table(name, *items, **kwargs):
        return Table(name, metadata, *items, **kwargs)

    def ref(column, **kwargs):
        return ForeignKey(f'{schema}.{column}', **kwargs)

    def raw_id(**kwargs):
        # NOTE: SET NULL, not CASCADE: a raw re-sync must not delete products.
        return Column('raw_id', Integer,
                      ForeignKey(primary_id, ondelete='SET NULL'),
                      nullable=True, **kwargs)

    def seq_id():
        return Column('seq_id', BigInteger,
                      ref('processed_polseq.seq_id', ondelete='CASCADE'),
                      nullable=False)

    # NOTE: manifest_uuid, night, loaded_at and status are read by robo43.
    load = table(
        'processed_load',
        Column('manifest_uuid', UUID(as_uuid=True), primary_key=True),
        Column('night', Date, nullable=False),
        Column('loaded_at', DateTime(timezone=True), nullable=False),
        Column('status', Text, nullable=False),
        Column('kind', Text, server_default='night'),
        Column('frozen', Boolean),
        *_cols(Text, 'delivery_tag staging_dir manifest_schema manifest_path '
                     'manifest_sha256'),
        Column('created_utc', DateTime(timezone=True)),
        *_cols(Text, 'outdir instrume telescop'),
        *_cols(JSONB, 'pipeline run'),
        *_cols(Integer, 'n_frames n_masters n_sequences'),
        Column('n_sources', BigInteger),
        Column('error', Text),
        Column('issues', JSONB),
        Column('loader_version', Text),
        _one_of('processed_load', 'status', 'loaded rejected'),
    )
    Index('ix_processed_load_night', load.c.night)

    # NOTE: one row per code and settings (contract section 8a), written by
    # the loader only. polcfg is null except for sequences.
    pipeline = table(
        'processed_pipeline',
        Column('pipeline_id', Integer, Identity(), primary_key=True),
        *_cols(Text, 'pipename pipemode pipever pipegit pipetag pipecfg '
                     'polcfg instpsha config_snapshot '
                     'polarimetry_config_snapshot profile_snapshot'),
        Column('first_manifest_uuid', UUID(as_uuid=True)),
        Column('first_seen_at', DateTime(timezone=True)),
    )
    # NOTE: the tag, the config hashes and the profile can be null, and nulls
    # must compare equal.
    Index('uq_processed_pipeline_identity', pipeline.c.pipename,
          pipeline.c.pipemode, pipeline.c.pipever, pipeline.c.pipegit,
          pipeline.c.pipetag, pipeline.c.pipecfg, pipeline.c.polcfg,
          pipeline.c.instpsha, unique=True,
          postgresql_nulls_not_distinct=True)

    # NOTE: raw_id, rawpath, config_hash, proc_status and is_current are read
    # by robo43.
    product = table(
        'processed_table',
        Column('id', BigInteger, Identity(), primary_key=True),
        raw_id(),
        Column('instrume', Text, nullable=False),
        Column('night', Date, nullable=False),
        Column('rawfile', Text, nullable=False),
        Column('rawpath', Text, nullable=False),
        Column('instmode', Text),
        Column('produuid', UUID(as_uuid=True)),
        Column('supersedes', UUID(as_uuid=True)),
        Column('manifest_uuid', UUID(as_uuid=True),
               ref('processed_load.manifest_uuid'), nullable=False),
        Column('manifest_created', DateTime(timezone=True), nullable=False),
        Column('config_hash', Text, nullable=False),
        Column('proc_status', Text, nullable=False),
        Column('failflag', BigInteger, nullable=False),
        Column('is_current', Boolean, nullable=False),
        *_cols(Text, 'stage_reduce stage_astrometry stage_photometry error '
                     'product_path checksum_sha256 file_state '
                     'pipeline_version git_sha instprof instpver instpsha '
                     'config_snapshot profile_snapshot'),
        Column('date_proc', DateTime(timezone=True)),
        *_cols(UUID(as_uuid=True), 'bias_uuid dark_uuid flat_uuid mask_uuid'),
        Column('nbadcol', SmallInteger),
        Column('bunit', Text),
        *_cols(REAL, 'gain_e_adu read_noise_e oscan_level med_raw med_bias '
                     'med_dark med_flat'),
        Column('cr_npix', Integer),
        Column('cr_frac', REAL),
        *_cols(Boolean, 'calib_fallback astrsolv'),
        Column('astrrms', REAL),
        Column('astrnmat', Integer),
        *_cols(REAL, 'astrscl airmass fwhm_arcsec sky_level sky_rms'),
        *_cols(Integer, 'nsources nsatur'),
        Column('metrics', JSONB),
        Column('frozen', Boolean, nullable=False, server_default=text('false')),
        # NOTE: new columns go last, where ALTER TABLE adds them.
        _pipeline_id(schema),
        Column('thumb_path', Text),
        Column('thumb_sha256', Text),
        *_cols(Integer, 'thumb_width thumb_height'),
        Column('preview_path', Text),
        Column('preview_sha256', Text),
        *_cols(Integer, 'preview_width preview_height'),
        *_cols(Text, 'stamp_stretch stamp_orientation stamp_file_state'),
        _one_of('processed_table', 'proc_status',
                'reduced reduced_degraded failed'),
    )
    # NOTE: a frozen row keeps its PRODUUID when an in-place re-stage adds a
    # new row with the same one.
    Index('uq_processed_table_produuid', product.c.produuid, unique=True,
          postgresql_where=~product.c.frozen)
    Index('uq_processed_table_attempt', product.c.manifest_uuid,
          product.c.rawpath, unique=True,
          postgresql_where=product.c.produuid.is_(None))
    Index('uq_processed_table_current', product.c.rawpath, unique=True,
          postgresql_where=product.c.is_current)
    Index('ix_processed_table_raw_config', product.c.raw_id,
          product.c.config_hash, postgresql_where=product.c.is_current)
    Index('ix_processed_table_raw_id', product.c.raw_id)
    Index('ix_processed_table_night_instrume', product.c.night,
          product.c.instrume)
    Index('ix_processed_table_pipeline_id', product.c.pipeline_id)

    catalog = table(
        'processed_catalog',
        Column('cat_uuid', UUID(as_uuid=True), primary_key=True),
        Column('frame_id', BigInteger,
               ref('processed_table.id', ondelete='CASCADE'), nullable=False),
        Column('is_current', Boolean, nullable=False),
        Column('frozen', Boolean, nullable=False, server_default=text('false')),
        *_cols(Text, 'path sha256 file_state'),
        Column('night', Date),
        Column('n_sources', Integer),
        Column('sources_loaded', Boolean),
        Column('fluxunit', Text),
        Column('exptime', REAL),
        *_cols(Integer, 'imnaxis1 imnaxis2'),
        *_cols(DOUBLE_PRECISION, 'ra_cen dec_cen'),
        *_cols(Text, 'zpmeth magsys'),
        Column('photomet', Boolean),
        *_cols(REAL, 'zpinst zp zperr zprms'),
        *_cols(Integer, 'zpnstar zpnxp'),
        *_cols(Text, 'zpband zpaper zpcolnm'),
        *_cols(REAL, 'zpcolb zpcolc0'),
        Column('zpsurfo', SmallInteger),
        Column('zpsf', ARRAY(REAL)),
        *_cols(REAL, 'zppsf zppsferr'),
        Column('zppsfn', Integer),
        *_cols(REAL, 'zppcolb zppcolc0'),
        *_cols(ARRAY(REAL), 'zpps aperd aperr apcor apcore'),
        Column('apcorn', Integer),
        Column('apcormt', Text),
        Column('limmag5', REAL),
        Column('psfnstar', Integer),
        *_cols(REAL, 'psffwhm psfchi2'),
        Column('psfhs', Integer),
        Column('cards', JSONB),
        _pipeline_id(schema),
    )
    Index('ix_processed_catalog_pipeline_id', catalog.c.pipeline_id)
    Index('uq_processed_catalog_current', catalog.c.frame_id, unique=True,
          postgresql_where=catalog.c.is_current)
    Index('ix_processed_catalog_dec_ra', catalog.c.dec_cen, catalog.c.ra_cen)

    # NOTE: the parent only; the monthly partitions are made by the loader.
    # No foreign key (bulk-load cost): the loader deletes the rows itself.
    source = table(
        'processed_source',
        Column('cat_uuid', UUID(as_uuid=True), nullable=False),
        Column('number', Integer, nullable=False),
        Column('night', Date, nullable=False),
        Column('frame_id', BigInteger, nullable=False),
        *_source_columns(),
        PrimaryKeyConstraint('cat_uuid', 'number', 'night'),
        postgresql_partition_by='RANGE (night)',
    )
    # NOTE: declination zones of 1 arcmin, then RA: a cone reads its own zones
    # only. A cone query must write the zone term as this expression
    # (docs/REPORT-cone-index-20261231.md).
    Index('ix_processed_source_zone',
          text('(floor("DEC_deg" * 60.0)::integer)'), source.c.RA_deg)
    Index('ix_processed_source_gaia', source.c.GAIA_SOURCE_ID,
          postgresql_where=source.c.GAIA_SOURCE_ID.isnot(None))

    master = table(
        'processed_master',
        Column('uuid', UUID(as_uuid=True), primary_key=True),
        Column('cal_type', Text, nullable=False),
        *_cols(Text, 'path sha256 file_state instrume filter flat_kind'),
        *_cols(REAL, 'exptime ccd_temp'),
        *_cols(Text, 'readout config_key'),
        Column('night', Date),
        Column('source_nights', ARRAY(Date)),
        Column('reused', Boolean),
        *_cols(Integer, 'n_combine n_rejected'),
        Column('comb_method', Text),
        *_cols(REAL, 'gain_e_adu read_noise_e oscan_level'),
        Column('n_cold', Integer),
        Column('frac_cold', REAL),
        Column('is_current', Boolean, nullable=False),
        Column('manifest_uuid', UUID(as_uuid=True)),
        _pipeline_id(schema),
        _one_of('processed_master', 'cal_type',
                'bias dark flat mask dark_current'),
    )
    Index('ix_processed_master_pipeline_id', master.c.pipeline_id)
    Index('ix_processed_master_instrume_type_night', master.c.instrume,
          master.c.cal_type, master.c.night)

    master_input = table(
        'processed_master_input',
        Column('master_uuid', UUID(as_uuid=True),
               ref('processed_master.uuid', ondelete='CASCADE'),
               nullable=False),
        Column('rawfile', Text, nullable=False),
        raw_id(),
        Column('accepted', Boolean),
        PrimaryKeyConstraint('master_uuid', 'rawfile'),
    )
    Index('ix_processed_master_input_raw_id', master_input.c.raw_id)

    polseq = table(
        'processed_polseq',
        Column('seq_id', BigInteger, Identity(), primary_key=True),
        Column('uuid', UUID(as_uuid=True)),
        Column('current_uuid', UUID(as_uuid=True)),
        Column('is_current', Boolean, nullable=False),
        Column('supersedes', UUID(as_uuid=True)),
        Column('manifest_uuid', UUID(as_uuid=True)),
        Column('night', Date),
        *_cols(Text, 'path sha256 file_state instrume object filter'),
        Column('channel', Integer),
        Column('retarder', Text),
        Column('positions', ARRAY(Integer)),
        *_cols(Integer, 'n_frames n_pairs'),
        *_cols(REAL, 'beam_dx beam_dy beam_scatter theta0_deg'),
        Column('status', Text),
        Column('failflag', BigInteger),
        *_cols(Text, 'git_sha instpsha config_snapshot polcfg_snapshot '
                     'profile_snapshot config_hash polcfg fluxunit ebeam'),
        *_cols(REAL, 'qinst uinst qinsterr uinsterr th0err'),
        Column('polsign', SmallInteger),
        *_cols(Text, 'quref th0ref'),
        Column('cards', JSONB),
        # NOTE: numbers the rows without a uuid or a name that a manifest
        # cannot tell apart (same object, filter, channel, positions); else
        # NULL.
        Column('attempt_no', Integer),
        _pipeline_id(schema),
        # NOTE: the product's file name (contract 1.9.1); with the night it
        # identifies a sequence. NULL for an older attempt without a file.
        Column('name', Text),
        UniqueConstraint('uuid'),
    )
    Index('ix_processed_polseq_pipeline_id', polseq.c.pipeline_id)
    # NOTE: one current product per night and file name. Attempts have no
    # path and are left out: one can be current while an older product is.
    Index('uq_processed_polseq_current', polseq.c.night, polseq.c.name,
          unique=True,
          postgresql_where=polseq.c.is_current & polseq.c.path.isnot(None))
    Index('uq_processed_polseq_attempt_name', polseq.c.manifest_uuid,
          polseq.c.name, unique=True,
          postgresql_where=polseq.c.uuid.is_(None) & polseq.c.name.isnot(None))
    # NOTE: the attempts of manifests before 1.9.1, which name no file.
    Index('uq_processed_polseq_attempt', polseq.c.manifest_uuid,
          polseq.c.object, polseq.c.filter, polseq.c.channel,
          polseq.c.positions, polseq.c.attempt_no, unique=True,
          postgresql_nulls_not_distinct=True,
          postgresql_where=polseq.c.uuid.is_(None) & polseq.c.name.is_(None))
    Index('ix_processed_polseq_object', polseq.c.object)

    polframe = table(
        'processed_polframe',
        seq_id(),
        Column('frame', Integer, nullable=False),
        Column('position', Integer),
        *_cols(DOUBLE_PRECISION, 'psi dx dy'),
        *_cols(Text, 'raw_name product_path rawfile product_uuid'),
        Column('exptime', DOUBLE_PRECISION),
        Column('used', Boolean),
        raw_id(),
        PrimaryKeyConstraint('seq_id', 'frame'),
    )

    # NOTE: pair_id is the column `id` of POLSRC, POLAPER and POLPOS.
    polsrc = table(
        'processed_polsrc',
        seq_id(),
        Column('pair_id', Integer, nullable=False),
        *_cols(DOUBLE_PRECISION,
               'x_lower y_lower x_upper y_upper ra dec aper_px'),
        *_stokes_columns(),
        Column('r_centre', DOUBLE_PRECISION),
        Column('target', Boolean),
        PrimaryKeyConstraint('seq_id', 'pair_id'),
    )
    Index('ix_processed_polsrc_dec_ra', polsrc.c.dec, polsrc.c.ra)

    polaper = table(
        'processed_polaper',
        seq_id(),
        Column('pair_id', Integer, nullable=False),
        Column('aper_px', DOUBLE_PRECISION, nullable=False),
        *_stokes_columns(),
        PrimaryKeyConstraint('seq_id', 'pair_id', 'aper_px'),
    )

    polpos = table(
        'processed_polpos',
        seq_id(),
        Column('pair_id', Integer, nullable=False),
        Column('aper_px', DOUBLE_PRECISION, nullable=False),
        Column('frame', Integer, nullable=False),
        Column('position', Integer),
        *_cols(DOUBLE_PRECISION, 'psi flux_e err_e flux_o err_o z'),
        Column('in_k', Boolean),
        Column('flags', Integer),
        *_cols(REAL, 'sky_e sky_o'),
        PrimaryKeyConstraint('seq_id', 'pair_id', 'aper_px', 'frame'),
    )

    # NOTE: robo43 reads the pending rows; only the loader closes them.
    reproc = table(
        'processed_reproc',
        Column('id', BigInteger, Identity(), primary_key=True),
        Column('kind', Text, nullable=False),
        Column('rawpath', Text),
        raw_id(),
        Column('uuid', UUID(as_uuid=True)),
        Column('night', Date, nullable=False),
        *_cols(Text, 'instrume reason'),
        Column('manifest_uuid', UUID(as_uuid=True),
               ref('processed_load.manifest_uuid')),
        Column('requested_at', DateTime(timezone=True)),
        Column('status', Text, nullable=False),
        Column('done_manifest', UUID(as_uuid=True)),
        Column('done_at', DateTime(timezone=True)),
        _one_of('processed_reproc', 'kind', 'frame master sequence'),
        _one_of('processed_reproc', 'status', 'pending done cancelled'),
    )
    # NOTE: rawpath is null for masters and sequences, so nulls must compare
    # equal or the same request could be queued twice.
    Index('uq_processed_reproc_pending', reproc.c.kind, reproc.c.rawpath,
          reproc.c.uuid, unique=True, postgresql_nulls_not_distinct=True,
          postgresql_where=reproc.c.status == 'pending')
    Index('ix_processed_reproc_status_night', reproc.c.status, reproc.c.night)

    # NOTE: keyed by raw_path, which a raw re-sync keeps, unlike the id.
    table(
        'raw_problem',
        Column('raw_path', Text, primary_key=True),
        raw_id(),
        Column('status', Text, nullable=False),
        Column('reason', Text),
        Column('failflag', BigInteger),
        Column('detected_by', Text),
        Column('manifest_uuid', UUID(as_uuid=True)),
        *_cols(DateTime(timezone=True), 'detected_at checked_at'),
        _one_of('raw_problem', 'status', 'suspect corrupted cleared'),
    )

    table(
        'processed_release',
        Column('release_id', Integer, Identity(), primary_key=True),
        Column('name', Text, nullable=False),
        Column('description', Text),
        Column('selection', JSONB),
        *_cols(DateTime(timezone=True), 'created_at frozen_at'),
        UniqueConstraint('name'),
    )

    # NOTE: no ON DELETE on the members: what is released cannot be deleted.
    table(
        'processed_release_member',
        Column('release_id', Integer, ref('processed_release.release_id'),
               nullable=False),
        Column('frame_id', BigInteger, ref('processed_table.id'),
               nullable=False),
        Column('cat_uuid', UUID(as_uuid=True),
               ref('processed_catalog.cat_uuid')),
        PrimaryKeyConstraint('release_id', 'frame_id'),
    )

    table(
        'processed_release_polseq',
        Column('release_id', Integer, ref('processed_release.release_id'),
               nullable=False),
        Column('seq_id', BigInteger, ref('processed_polseq.seq_id'),
               nullable=False),
        PrimaryKeyConstraint('release_id', 'seq_id'),
    )

    tables = {item.name: item for item in metadata.sorted_tables}
    return SimpleNamespace(schema=schema, metadata=metadata, tables=tables,
                           **tables)


def pinned_view_sql(schema):
    """
    CREATE OR REPLACE VIEW <schema>.processed_pinned(produuid, cat_uuid): every
    product that is a member of any release, with its catalogue when it has
    one. robo43 reads it before it replaces a delivered file.

    Unfrozen releases count too, since a deletion cannot be undone, and so do
    the polarimetry sequences, which have no catalogue.
    """
    s = postgresql.dialect().identifier_preparer.quote_schema(schema)
    return (
        f'CREATE OR REPLACE VIEW {s}.{PINNED_VIEW} (produuid, cat_uuid) AS\n'
        f'SELECT t.produuid, m.cat_uuid\n'
        f'FROM {s}.processed_release_member AS m\n'
        f'JOIN {s}.processed_table AS t ON t.id = m.frame_id\n'
        f'WHERE t.produuid IS NOT NULL\n'
        f'UNION\n'
        f'SELECT q.uuid, CAST(NULL AS uuid)\n'
        f'FROM {s}.processed_release_polseq AS p\n'
        f'JOIN {s}.processed_polseq AS q ON q.seq_id = p.seq_id\n'
        f'WHERE q.uuid IS NOT NULL'
    )


def release_view_name(name, kind):
    """The view of `kind` (RELEASE_VIEWS) of the release `name`."""
    return f'release_{name}_{kind}'


def release_view_sql(schema, name, release_id, sequences, nights=()):
    """
    [(view name, CREATE VIEW statement)] of one release, made when it is
    frozen: its frames with their catalogues, the sources of those catalogues
    and, with `sequences`, its polarimetry sequences. They select the members
    of the release, whatever is_current says later.

    `nights` are those of the released catalogues. The sources view names
    them, so that only their partitions of processed_source are read.

    Left out are the columns that still change in a released row, but for
    those that say where a file is (path, file_state, stamp columns) and
    raw_id, the link to the raw row.
    """
    processed = build_processed(schema)
    quote = postgresql.dialect().identifier_preparer.quote
    s = postgresql.dialect().identifier_preparer.quote_schema(schema)
    release_id = int(release_id)

    def columns(table, alias, *left_out):
        return [f'{alias}.{quote(column.name)}' for column in table.columns
                if column.name not in left_out]

    product = processed.processed_table
    frames = ['t.id AS frame_id',
              *columns(product, 't', 'id', 'is_current', 'frozen'),
              'm.cat_uuid']
    for column in processed.processed_catalog.columns:
        if column.name in ('cat_uuid', 'frame_id', 'is_current', 'frozen',
                           'night', 'sources_loaded'):
            continue
        # NOTE: the names the product has too.
        label = (f'cat_{column.name}' if column.name in product.c
                 or column.name in ('path', 'sha256') else column.name)
        frames.append(f'c.{quote(column.name)} AS {quote(label)}')

    member = f'{s}.processed_release_member AS m'
    listed_nights = ', '.join(f"DATE '{night.isoformat()}'"
                              for night in sorted(set(nights)))
    pruned = (f'\n  AND s.night = ANY (ARRAY[{listed_nights}])'
              if listed_nights else '')
    catalog = f'{s}.processed_catalog AS c'
    views = [
        ('frames', frames,
         f'FROM {member}\n'
         f'JOIN {s}.processed_table AS t ON t.id = m.frame_id\n'
         f'LEFT JOIN {catalog} ON c.cat_uuid = m.cat_uuid\n'
         f'WHERE m.release_id = {release_id}'),
        # NOTE: night, the partition key, is joined too: a condition on the
        # night of the view then reads that partition only.
        ('sources',
         ['m.frame_id',
          *columns(processed.processed_source, 's', 'frame_id')],
         f'FROM {member}\n'
         f'JOIN {catalog} ON c.cat_uuid = m.cat_uuid\n'
         f'JOIN {s}.processed_source AS s\n'
         f'  ON s.cat_uuid = c.cat_uuid AND s.night = c.night\n'
         f'WHERE m.release_id = {release_id}{pruned}')]
    if sequences:
        views.append((
            'sequences',
            columns(processed.processed_polseq, 'q', 'is_current',
                    'current_uuid'),
            f'FROM {s}.processed_release_polseq AS p\n'
            f'JOIN {s}.processed_polseq AS q ON q.seq_id = p.seq_id\n'
            f'WHERE p.release_id = {release_id}'))
    statements = []
    for kind, listed, source in views:
        view = release_view_name(name, kind)
        statements.append((view, f'CREATE VIEW {s}.{view} AS\nSELECT '
                                 + ',\n       '.join(listed) + f'\n{source}'))
    return statements

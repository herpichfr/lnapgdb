#!/bin/python3

"""
This module defines the LNA DB architeture, which is a representation of the
default JSON files located in the data directory in this repository.
The JSON files are loaded on an upstream script and passed to the definitions
on this modue as arguments.
This definition is based on a postgreSQL database, and is used to create the
database, and tables in the database, as well as to define the relationships
between the tables. The relations must be such that canscading deletion is
possible, and that the tables are normalized to the third normal form.

Copyright (c) 2025, LNA DB Team. All rights reserved.

This code is licensed under the LNA License v1.0. The code is provided "as is",
without warranty of any kind, express or implied. In no event shall the authors
or copyright holders be liable for any claim, damages or other liability,
whether in an action of contract, tort or otherwise, arising from, out of or in
connection with the code or the use or other dealings in the code.
"""
# NOTE: Authentication to the database depends on psycopg2 and
# pg_hba.conf settings.

import os
import argparse
from types import SimpleNamespace
from json import load
from datetime import datetime, timezone
from sqlalchemy import (
    create_engine, func, Column, Integer, String, Float,
    ForeignKey, Date, DateTime, Boolean, Numeric, Index, text,
    SmallInteger, Text, PrimaryKeyConstraint
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.engine import URL
from sqlalchemy.ext.declarative import declarative_base

try:
    from .log_utils import ensure_not_root
    from .coords import ra_to_degrees, dec_to_degrees
except ImportError:
    # Allow running this file directly without the package having been
    # installed, by putting the repo root on sys.path and importing lnapgdb
    # as a regular top-level package instead.
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from lnapgdb.log_utils import ensure_not_root
    from lnapgdb.coords import ra_to_degrees, dec_to_degrees


def build_models(db_schema):
    """
    Build a fresh declarative Base and the PrimaryTable/Sparc4/Echarpe/
    Robocam/Cam1/Cam2/Cam4/Cam3/Coude/Cassegrain/LhiresIII/Meade40/Musicos/
    CamIV/SplusInst/Steles/Eucalyptus classes bound to the given schema. Each call creates its own Base,
    so calling this more than once (e.g. with different schemas) does not
    collide with a previous call's table/mapper registry.
    NotArchived, the list of files that were not ingested, is built too: it
    is a stand-alone table, not an instrument.
    """
    Base = declarative_base()

    class PrimaryTable(Base):
        __tablename__ = 'primary_table'
        # Schema for DB. Use public for local testing, and cyc, dev, prod for deployment.
        __table_args__ = (
            Index('ix_primary_table_ra_deg', 'ra_deg'),
            Index('ix_primary_table_dec_deg', 'dec_deg'),
            {'schema': db_schema},
        )

        id = Column(Integer, primary_key=True, nullable=False)

        # NOTE: Add columns that needs special handling here

        # NOTE: Define FILENAME column. It is NOT unique: legacy data
        # legitimately repeats the card (X.fits and X.001.fits both carry
        # FILENAME 'X.fits'); the identity of an ingested file is its raw_path.
        # This definition is also included in the datamodel for documentation
        # purposes, but added here to ensure it is always present in the table.
        filename = Column('FILENAME', String, nullable=False,
                          info={'description': 'Original filename'})
        # Add column instrume for polymorphic identity
        instrume = Column('INSTRUME', String, nullable=False,
                          info={'description': 'Instrument used'})

        # NOTE: Out-of-model columns
        # NOTE: raw_path is unique: it is the identity of an ingested file.
        raw_path = Column(String, nullable=False, unique=True,
                          info={'description': 'Path to raw file'})
        date_insert = Column(DateTime(timezone=True),
                             server_default=func.now(),
                             default=lambda: datetime.now(timezone.utc),
                             nullable=False,
                             info={'description': 'Date of insertion into the DB'})
        status_code = Column(Integer, nullable=True, default=0,
                             info={'description': 'Status code of ingestion'})
        user_comment = Column(String, nullable=True,
                              info={'description': 'User comment on the ingestion process'})
        ra_deg = Column(Float, nullable=True,
                        info={'description': 'Right ascension in decimal degrees '
                                             '(J2000.0), derived from RA'})
        dec_deg = Column(Float, nullable=True,
                         info={'description': 'Declination in decimal degrees '
                                              '(J2000.0), derived from DEC'})
        # NOTE: public_id is what the web application shows instead of id.
        # It is filled by the database (never by the ingestion), so it is not
        # in the JSON models. Existing schemas get it from sql/access_prep.sql,
        # which creates the same unique index name as unique=True does here;
        # sync_schema does not touch it (adding a NOT NULL volatile default
        # rewrites the table under a lock: a decision for the owner).
        public_id = Column(UUID(as_uuid=True), server_default=text('gen_random_uuid()'),
                           nullable=False, unique=True,
                           info={'description': 'Public identifier of the frame '
                                                '(uuid), replaces id in the web views'})

        # NOTE: Model columns are added dynamically from the JSON files

        # Polymorphic identity for inheritance
        __mapper_args__ = {
            'polymorphic_identity': 'primary_table',
            'polymorphic_on': instrume
        }

    class Sparc4(PrimaryTable):
        __tablename__ = 'sparc4'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                    ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'sparc4',
        }

    class Echarpe(PrimaryTable):
        __tablename__ = 'echarpe'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                    ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'echarpe',
        }

    class Robocam(PrimaryTable):
        __tablename__ = 'robocam'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'robocam'
        }

    class Cam1(PrimaryTable):
        __tablename__ = 'cam1'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'cam1'
        }

    class Cam2(PrimaryTable):
        __tablename__ = 'cam2'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'cam2'
        }

    class Cam4(PrimaryTable):
        __tablename__ = 'cam4'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'cam4'
        }

    class Cam3(PrimaryTable):
        __tablename__ = 'cam3'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'cam3'
        }

    class Coude(PrimaryTable):
        __tablename__ = 'coude'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'coude'
        }

    class Cassegrain(PrimaryTable):
        __tablename__ = 'cassegrain'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'cassegrain'
        }

    class LhiresIII(PrimaryTable):
        __tablename__ = 'lhiresiii'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'lhiresiii'
        }

    class Meade40(PrimaryTable):
        __tablename__ = 'meade40'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'meade40'
        }

    class Musicos(PrimaryTable):
        __tablename__ = 'musicos'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'musicos'
        }

    class Eucalyptus(PrimaryTable):
        __tablename__ = 'eucalyptus'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'eucalyptus'
        }

    class CamIV(PrimaryTable):
        __tablename__ = 'camiv'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'camiv'
        }

    class SplusInst(PrimaryTable):
        __tablename__ = 'splusinst'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'splusinst'
        }

    class Steles(PrimaryTable):
        __tablename__ = 'steles'
        __table_args__ = {'schema': db_schema}

        id = Column(Integer, ForeignKey(f'{db_schema}.primary_table.id',
                                        ondelete='CASCADE'), primary_key=True)

        __mapper_args__ = {
            'polymorphic_identity': 'steles'
        }

    # NOTE: not an instrument table: no id, no foreign key, no JSON model. It
    # is filled by lnapgdb.not_archived and is not part of the archive views.
    class NotArchived(Base):
        __tablename__ = 'not_archived'
        __table_args__ = (
            PrimaryKeyConstraint('location', 'name'),
            {'schema': db_schema},
        )

        name = Column(Text, nullable=False)
        location = Column(Text, nullable=False)
        year = Column(SmallInteger, nullable=True)
        month = Column(SmallInteger, nullable=True)
        day = Column(SmallInteger, nullable=True)
        reason = Column(Text, nullable=False)

    return SimpleNamespace(
        Base=Base,
        PrimaryTable=PrimaryTable,
        Sparc4=Sparc4,
        Echarpe=Echarpe,
        Robocam=Robocam,
        Cam1=Cam1,
        Cam2=Cam2,
        Cam4=Cam4,
        Cam3=Cam3,
        Coude=Coude,
        Cassegrain=Cassegrain,
        LhiresIII=LhiresIII,
        Meade40=Meade40,
        Musicos=Musicos, Eucalyptus=Eucalyptus,
        CamIV=CamIV,
        SplusInst=SplusInst,
        Steles=Steles,
        NotArchived=NotArchived,
    )


def map_type_to_sqlalchemy(type_str):
    type_mapping = {
        'integer': Integer,
        'Integer': Integer,
        'int': Integer,
        'int4': Integer,
        'string': String,
        'String': String,
        'str': String,
        'varchar': String,
        'text': String,
        'boolean': Boolean,
        'Boolean': Boolean,
        'bool': Boolean,
        'numeric': Numeric,
        'float': Float,
        'Float': Float,
        'float4': Float,
        'float8': Float,
        'date': Date,
        'timestamp': DateTime,
        'datetime': DateTime,
    }
    return type_mapping.get(type_str.lower(), String)


def get_db_credentials():
    """Get DB credentials from the the credentials config file."""
    cred_dir = os.path.join(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))), 'credentials')

    with open(os.path.join(f'{cred_dir}/db_config.json'), 'r') as f:
        data = load(f)
    return data['db']


def add_columns_from_json(table_class):
    if not hasattr(table_class, '__tablename__'):
        raise ValueError("Provided class must have a __tablename__ attribute.")

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    json_path = os.path.join(
        base_dir,
        'models',
        f'{table_class.__tablename__.lower()}.json'
    )
    # Fail gracefully if a JSON model doesn't exist for a table yet
    if not os.path.exists(json_path):
        print(f"Warning: No JSON model found for {table_class.__tablename__} at {json_path}")
        return

    with open(json_path) as f:
        table_cols = load(f)

    for col in table_cols:
        colname = col['colname']
        # NOTE: Colname INSTRUME is reserved for the polymorphic identity, but
        # it needs to be defined in the JSON files either way. However, if it
        # is defined in the JSON file, it will be ignored and not added as a
        # column to the table. Same happens with FILENAME, which is defined
        # in the PrimaryTable, but is also included in the JSON files for
        # documentation purposes.
        if colname.upper() in ['INSTRUME', 'FILENAME']:
            continue

        # NOTE: 'mandatory' has no DDL effect (nullable decides NOT NULL); it
        # is enforced at validation, see data_collector.validate_data.
        # Map SQLAlchemy type
        type_class = map_type_to_sqlalchemy(col['datatype'])
        new_column = Column(
            type_class,
            nullable=col.get('nullable', True),
            default=col.get('default_value', None),
            unique=col.get('unique', False),
            info={
                'allowed_values': col.get('allowed_values', None),
                'description': col.get('description', '')
            }
        )

        setattr(table_class, colname, new_column)
        table_class.__table__.append_column(new_column)


def _quote_ident(name):
    """Double-quote a SQL identifier read back from the catalogs."""
    return '"' + name.replace('"', '""') + '"'


def _single_column_unique(conn, db_schema, column):
    """
    ([constraint names], [index names]) of the UNIQUE constraints and of the
    stand-alone unique indexes of primary_table that cover exactly the one
    column `column`, looked up in the pg catalogs (nothing is assumed about
    their names). The primary key, multi-column, partial and expression
    indexes, and the index behind a constraint, are never returned.
    """
    params = {'schema': db_schema, 'col': column}
    constraints = conn.execute(text(
        'SELECT con.conname FROM pg_constraint con '
        'JOIN pg_class rel ON rel.oid = con.conrelid '
        'JOIN pg_namespace ns ON ns.oid = rel.relnamespace '
        'JOIN pg_attribute att ON att.attrelid = rel.oid AND att.attname = :col '
        "WHERE ns.nspname = :schema AND rel.relname = 'primary_table' "
        "AND con.contype = 'u' AND con.conkey = ARRAY[att.attnum] "
        'ORDER BY con.conname'), params).scalars().all()
    indexes = conn.execute(text(
        'SELECT idx.relname FROM pg_index i '
        'JOIN pg_class tbl ON tbl.oid = i.indrelid '
        'JOIN pg_namespace ns ON ns.oid = tbl.relnamespace '
        'JOIN pg_class idx ON idx.oid = i.indexrelid '
        'JOIN pg_attribute att ON att.attrelid = tbl.oid AND att.attname = :col '
        "WHERE ns.nspname = :schema AND tbl.relname = 'primary_table' "
        'AND i.indisunique AND NOT i.indisprimary AND i.indnatts = 1 '
        'AND i.indkey[0] = att.attnum AND i.indpred IS NULL '
        'AND i.indexprs IS NULL '
        'AND NOT EXISTS (SELECT 1 FROM pg_constraint c '
        'WHERE c.conindid = i.indexrelid) '
        'ORDER BY idx.relname'), params).scalars().all()
    return list(constraints), list(indexes)


def _sync_file_identity(conn, db_schema):
    """
    Make raw_path, not FILENAME, the unique identity of an ingested file, on
    the open transaction `conn`:

    1. if raw_path has no unique constraint or unique index yet, check that
       no raw_path value is repeated; if any is, raise RuntimeError (the
       caller's transaction rolls the whole sync back, nothing is changed);
    2. drop every unique constraint and then every stand-alone unique index
       that covers "FILENAME" alone, whatever its name;
    3. add the unique constraint primary_table_raw_path_key on raw_path, unless
       raw_path already has a unique constraint or index.

    Idempotent: a second run finds nothing to drop and nothing to add.
    """
    table = f'{db_schema}.primary_table'
    raw_constraints, raw_indexes = _single_column_unique(
        conn, db_schema, 'raw_path')
    raw_is_unique = bool(raw_constraints or raw_indexes)

    if not raw_is_unique:
        repeated = conn.execute(text(
            f'SELECT raw_path, count(*) AS n FROM {table} '
            f'GROUP BY raw_path HAVING count(*) > 1 '
            f'ORDER BY n DESC, raw_path LIMIT 10')).fetchall()
        if repeated:
            total = conn.execute(text(
                f'SELECT count(*) FROM (SELECT 1 FROM {table} '
                f'GROUP BY raw_path HAVING count(*) > 1) d')).scalar()
            examples = '; '.join(f"{r[0]} (x{r[1]})" for r in repeated[:3])
            raise RuntimeError(
                f"Cannot make raw_path unique: {total} raw_path value(s) "
                f"occur in more than one row of {table} (e.g. {examples}). "
                f"Nothing was changed (the whole schema sync was rolled "
                f"back). Delete or correct the duplicate rows, then re-run "
                f"--sync-schema.")

    constraints, _ = _single_column_unique(conn, db_schema, 'FILENAME')
    for name in constraints:
        statement = f'ALTER TABLE {table} DROP CONSTRAINT {_quote_ident(name)};'
        print(f"Executing: {statement}")
        conn.execute(text(statement))
    # Re-read: dropping a constraint also drops the index behind it.
    _, indexes = _single_column_unique(conn, db_schema, 'FILENAME')
    for name in indexes:
        statement = f'DROP INDEX {db_schema}.{_quote_ident(name)};'
        print(f"Executing: {statement}")
        conn.execute(text(statement))
    if not (constraints or indexes):
        print('"FILENAME" has no unique constraint or index: nothing to drop.')

    if raw_is_unique:
        print("raw_path is already unique: nothing to add.")
    else:
        statement = (f'ALTER TABLE {table} ADD CONSTRAINT '
                     f'primary_table_raw_path_key UNIQUE (raw_path);')
        print(f"Executing: {statement}")
        conn.execute(text(statement))


def _sync_ccdtemp(conn, db_schema):
    """
    Retype "CCDTEMP" to double precision, on the open transaction `conn`, in
    every base table of db_schema where it is still an integer type
    (smallint/integer/bigint). The table set is read from
    information_schema, not hardcoded: sparc4, cam1 and echarpe qualify today.
    A column that is already double precision/real/numeric is not touched.

    Idempotent: a second run finds no integer "CCDTEMP" and executes nothing.
    """
    tables = conn.execute(text(
        'SELECT c.table_name FROM information_schema.columns c '
        'JOIN information_schema.tables t '
        'ON t.table_schema = c.table_schema AND t.table_name = c.table_name '
        "WHERE c.table_schema = :schema AND t.table_type = 'BASE TABLE' "
        "AND c.column_name = 'CCDTEMP' "
        "AND c.data_type IN ('smallint', 'integer', 'bigint') "
        'ORDER BY c.table_name'), {'schema': db_schema}).scalars().all()
    for name in tables:
        statement = (f'ALTER TABLE {db_schema}.{_quote_ident(name)} '
                     f'ALTER COLUMN "CCDTEMP" TYPE double precision '
                     f'USING "CCDTEMP"::double precision;')
        print(f"Executing: {statement}")
        conn.execute(text(statement))
    if not tables:
        print('No integer "CCDTEMP" column found: nothing to retype.')


def _sync_telfocus(conn, db_schema):
    """
    Retype "TELFOCUS" to double precision, on the open transaction `conn`, in
    every base table of db_schema where it is still an integer type
    (smallint/integer/bigint). The table set is read from information_schema,
    not hardcoded. A column that is already double precision/real/numeric is
    not touched.

    Idempotent: a second run finds no integer "TELFOCUS" and executes nothing.
    """
    tables = conn.execute(text(
        'SELECT c.table_name FROM information_schema.columns c '
        'JOIN information_schema.tables t '
        'ON t.table_schema = c.table_schema AND t.table_name = c.table_name '
        "WHERE c.table_schema = :schema AND t.table_type = 'BASE TABLE' "
        "AND c.column_name = 'TELFOCUS' "
        "AND c.data_type IN ('smallint', 'integer', 'bigint') "
        'ORDER BY c.table_name'), {'schema': db_schema}).scalars().all()
    for name in tables:
        statement = (f'ALTER TABLE {db_schema}.{_quote_ident(name)} '
                     f'ALTER COLUMN "TELFOCUS" TYPE double precision '
                     f'USING "TELFOCUS"::double precision;')
        print(f"Executing: {statement}")
        conn.execute(text(statement))
    if not tables:
        print('No integer "TELFOCUS" column found: nothing to retype.')


def _sync_platescl(conn, db_schema):
    """
    Drop NOT NULL from "PLATESCL", on the open transaction `conn`, in every
    base table of db_schema where it is still NOT NULL. The table set is read
    from information_schema, not hardcoded: cam1, cam2 and cam4 qualify today.

    Idempotent: a second run finds no NOT NULL "PLATESCL" and executes nothing.
    """
    tables = conn.execute(text(
        'SELECT c.table_name FROM information_schema.columns c '
        'JOIN information_schema.tables t '
        'ON t.table_schema = c.table_schema AND t.table_name = c.table_name '
        "WHERE c.table_schema = :schema AND t.table_type = 'BASE TABLE' "
        "AND c.column_name = 'PLATESCL' "
        "AND c.is_nullable = 'NO' "
        'ORDER BY c.table_name'), {'schema': db_schema}).scalars().all()
    for name in tables:
        statement = (f'ALTER TABLE {db_schema}.{_quote_ident(name)} '
                     f'ALTER COLUMN "PLATESCL" DROP NOT NULL;')
        print(f"Executing: {statement}")
        conn.execute(text(statement))
    if not tables:
        print('No NOT NULL "PLATESCL" column found: nothing to change.')


def sync_schema(engine, db_schema):
    """
    Idempotently bring an existing primary_table up to date with the models,
    without touching anything else. Safe to re-run against an already-synced,
    populated dev/cyc/prod schema:

    - add the ra_deg/dec_deg columns and their indexes;
    - retype "UTDATE" from double precision to varchar. It was declared Float
      before bb8ed55 but holds a YYYY-MM-DD date, and create_all never alters
      an existing column. The -99 placeholder becomes NULL rather than the
      text '-99.0'. Skipped if the column is already varchar.
    - drop NOT NULL from "EQUINOX". It became nullable in the model on
      2026-12-09: a legacy frame taken without telescope pointing data has
      blank RA/DEC/EPOCH, so it has no equinox, and the NOT NULL column
      rejected the whole file. Idempotent.
    - make raw_path the unique identity of an ingested file instead of
      "FILENAME": legacy data legitimately repeats FILENAME (X.fits and
      X.001.fits both carry 'X.fits'), so whatever unique constraint or
      unique index covers "FILENAME" alone is dropped (found in the pg
      catalogs, not by name) and a unique constraint on raw_path is added if
      raw_path has none. It refuses, with a RuntimeError that rolls the whole
      sync back, when raw_path values are repeated. Idempotent.
    - retype "CCDTEMP" to double precision in every table of the schema where
      it is still an integer type (sparc4, cam1, echarpe). The models declare
      it float (range -180,25) since 978d08a, but create_all never alters an
      existing column. Values are preserved; the tables are found in
      information_schema, not hardcoded. Skipped per table if the column is
      already double precision/real/numeric.
    - add the boolean "FOCEXP" column (focal expander used) to primary_table:
      nullable and without a database default, as create_all made "FOCRED".
      Idempotent.
    - drop NOT NULL from "PLATESCL" in every table of the schema where it is
      still NOT NULL (cam1, cam2, cam4): the models made it nullable. The
      tables are found in information_schema, not hardcoded. Idempotent.
    - retype "TELFOCUS" to double precision: the model made it float without
      a range on 2026-12-26 because SOAR (STELES) writes negative, fractional
      focus values (e.g. -1279.47); values preserved; idempotent.
    """
    alter_statements = [
        f'ALTER TABLE {db_schema}.primary_table ADD COLUMN IF NOT EXISTS ra_deg  double precision;',
        f'ALTER TABLE {db_schema}.primary_table ADD COLUMN IF NOT EXISTS dec_deg double precision;',
        f'DO $$ BEGIN '
        f'IF EXISTS (SELECT 1 FROM information_schema.columns '
        f"WHERE table_schema = '{db_schema}' AND table_name = 'primary_table' "
        f"AND column_name = 'UTDATE' AND data_type = 'double precision') THEN "
        f'ALTER TABLE {db_schema}.primary_table ALTER COLUMN "UTDATE" TYPE varchar '
        f'USING CASE WHEN "UTDATE" = -99 THEN NULL ELSE "UTDATE"::text END; '
        f'END IF; END $$;',
        f'ALTER TABLE {db_schema}.primary_table ALTER COLUMN "EQUINOX" DROP NOT NULL;',
        f'ALTER TABLE {db_schema}.primary_table ADD COLUMN IF NOT EXISTS "FOCEXP" boolean;',
    ]
    index_statements = [
        f'CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_primary_table_ra_deg  ON {db_schema}.primary_table (ra_deg);',
        f'CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_primary_table_dec_deg ON {db_schema}.primary_table (dec_deg);',
    ]

    with engine.begin() as conn:
        for statement in alter_statements:
            print(f"Executing: {statement}")
            conn.execute(text(statement))
        _sync_file_identity(conn, db_schema)
        _sync_ccdtemp(conn, db_schema)
        _sync_platescl(conn, db_schema)
        _sync_telfocus(conn, db_schema)

    # NOTE: CREATE INDEX CONCURRENTLY cannot run inside a transaction block,
    # so it needs a connection with autocommit rather than the default
    # transactional one used above for the ALTER TABLE statements.
    autocommit_engine = engine.execution_options(isolation_level="AUTOCOMMIT")
    with autocommit_engine.connect() as conn:
        for statement in index_statements:
            print(f"Executing: {statement}")
            conn.execute(text(statement))

    print("Schema sync complete: ra_deg/dec_deg columns and indexes are present, UTDATE is varchar, EQUINOX is nullable, "
          "FILENAME is not unique, raw_path is unique, CCDTEMP is double precision, FOCEXP is present, "
          "PLATESCL is nullable, TELFOCUS is double precision.")


def backfill_coords(engine, db_schema, batch_size=5000):
    """
    Recompute ra_deg/dec_deg for rows that predate the ra_deg/dec_deg
    columns, in batches, committing per batch. Each coordinate is converted
    independently, matching the ingestion path: a row with an unparseable
    RA but a valid DEC still gets its dec_deg filled in. A value that is
    already present is never overwritten, and anything that cannot be
    parsed is left NULL and reported as skipped. Safe to re-run: a second
    pass reports 0 rows converted.
    """
    # NOTE: "RA"/"DEC" are created case-sensitively by add_columns_from_json
    # and must be double-quoted; ra_deg/dec_deg are lowercase and must not be.
    select_sql = text(
        f'SELECT id, "RA", "DEC", ra_deg, dec_deg '
        f'FROM {db_schema}.primary_table '
        f'WHERE ((ra_deg IS NULL AND "RA" IS NOT NULL) '
        f'    OR (dec_deg IS NULL AND "DEC" IS NOT NULL)) '
        f'  AND id > :last_id '
        f'ORDER BY id LIMIT :batch_size'
    )
    # NOTE: COALESCE keeps an already-populated column untouched, so passing
    # None for one coordinate only ever leaves that column as it was.
    update_sql = text(
        f'UPDATE {db_schema}.primary_table '
        f'SET ra_deg = COALESCE(ra_deg, :ra_deg), '
        f'    dec_deg = COALESCE(dec_deg, :dec_deg) WHERE id = :id'
    )

    converted = 0
    skipped = 0
    last_id = 0

    while True:
        with engine.begin() as conn:
            rows = conn.execute(
                select_sql, {'last_id': last_id, 'batch_size': batch_size}
            ).fetchall()
            if not rows:
                break

            updates = []
            for row in rows:
                ra_deg = ra_to_degrees(row.RA) if row.ra_deg is None else None
                dec_deg = (dec_to_degrees(row.DEC)
                           if row.dec_deg is None else None)

                if row.ra_deg is None and row.RA is not None and ra_deg is None:
                    print(f"Warning: row id={row.id} RA={row.RA!r} could not "
                          f"be converted to decimal degrees; leaving NULL.")
                if (row.dec_deg is None and row.DEC is not None
                        and dec_deg is None):
                    print(f"Warning: row id={row.id} DEC={row.DEC!r} could not "
                          f"be converted to decimal degrees; leaving NULL.")

                if ra_deg is None and dec_deg is None:
                    skipped += 1
                else:
                    updates.append({'id': row.id, 'ra_deg': ra_deg,
                                    'dec_deg': dec_deg})
                    converted += 1

            if updates:
                conn.execute(update_sql, updates)

            last_id = rows[-1].id
            print(f"Backfilled batch of {len(rows)} rows "
                  f"({len(updates)} converted, up to id={last_id}).")

    print(f"Backfill complete: {converted} rows converted, "
          f"{skipped} rows skipped (left NULL).")


def main():
    ensure_not_root()

    parser = argparse.ArgumentParser(
        description='Create LNA DB tables and add columns from JSON files.')
    parser.add_argument('--db_schema', '-s', default=None,
                        help='Database schema to use (default: DB_SCHEMA env '
                             'var, or public if that is not set either).')
    parser.add_argument('--reset-db', action='store_true',
                        help='Drop all tables before creating (DANGEROUS)')
    parser.add_argument('--sync-schema', action='store_true',
                        help='Idempotently add the ra_deg/dec_deg columns and '
                             'indexes to an existing primary_table')
    parser.add_argument('--backfill-coords', action='store_true',
                        help='Recompute ra_deg/dec_deg for existing rows that '
                             'predate the ra_deg/dec_deg columns')
    args = parser.parse_args()

    db_schema = args.db_schema or os.getenv('DB_SCHEMA', 'public')
    print(f"Using database schema: {db_schema}")

    models = build_models(db_schema)

    creds = get_db_credentials()

    # Use SQLAlchemy's secure URL builder instead of f-strings
    db_url = URL.create(
        drivername=creds.get('driver', 'postgresql'),
        username=creds.get('user') or creds.get('username'),
        password=creds['password'],
        host=creds['host'],
        port=creds['port'],
        database=creds['database']
    )

    engine = create_engine(db_url)

    if args.reset_db:
        user_input = input(
            f"WARNING: You are about to drop all tables from schema {db_schema}. "
            "This action is irreversible. Are you sure you want to continue?[y/N]: ")
        if user_input.lower() != 'y':
            print("Aborting operation.")
            return

        print("Dropping all tables")  # Drop existing tables
        models.Base.metadata.drop_all(engine)

    # Add columns from JSON files to each table class
    for table_class in [models.PrimaryTable, models.Sparc4, models.Echarpe,
                        models.Robocam, models.Cam1, models.Cam2, models.Cam4,
                        models.Cam3, models.Coude, models.Cassegrain,
                        models.LhiresIII, models.Meade40, models.Musicos,
                        models.CamIV, models.SplusInst, models.Steles,
                        models.Eucalyptus]:
        add_columns_from_json(table_class)
        print(f"Added columns from JSON for table: {table_class.__tablename__}")

    models.Base.metadata.create_all(engine)  # Create tables with new columns
    print("Database schema successfully generated and applied.")

    if args.sync_schema:
        sync_schema(engine, db_schema)

    if args.backfill_coords:
        backfill_coords(engine, db_schema)


if __name__ == '__main__':
    main()

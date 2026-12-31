#!/usr/bin/env python3
"""
The raw_stamp table: one row per raw frame that has, or could not get, its PNG
stamps (docs/DESIGN-raw-stamps.md, section 2).

It is a SQLAlchemy Core table on its own MetaData, as the processed tables are:
--reset-db and create_all of the raw models can then never drop or touch it,
and primary_table is not changed, so no archive view is dropped.

primary_table belongs to lnapgdb.model. It is only referred to, through stubs
on MetaDatas of their own, so that create_all and drop_all here never see it.
"""

from types import SimpleNamespace

from sqlalchemy import (
    BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer,
    MetaData, SmallInteger, Table, Text,
)
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION

STATUSES = ('ok', 'error', 'missing', 'no_image')


def build_stamps(schema):
    """
    Build the raw_stamp table of `schema`. Each call makes its own MetaData.
    Returns a namespace with `schema`, `metadata`, `raw_stamp` and `primary`,
    a stub of primary_table (id, raw_path) for queries.
    """
    metadata = MetaData(schema=schema)
    primary = Table('primary_table', MetaData(),
                    Column('id', Integer, primary_key=True),
                    Column('raw_path', Text), schema=schema)
    listed = ', '.join(f"'{status}'" for status in STATUSES)
    stamp = Table(
        'raw_stamp', metadata,
        Column('raw_path', Text, primary_key=True),
        # NOTE: SET NULL, not CASCADE: a raw re-sync must not lose the stamps.
        Column('raw_id', Integer,
               ForeignKey(primary.c.id, ondelete='SET NULL'), nullable=True),
        Column('status', Text, nullable=False),
        Column('error', Text),
        Column('attempts', SmallInteger, nullable=False),
        Column('thumb_path', Text),
        Column('preview_path', Text),
        Column('thumb_sha256', Text),
        Column('preview_sha256', Text),
        Column('thumb_width', SmallInteger),
        Column('thumb_height', SmallInteger),
        Column('preview_width', SmallInteger),
        Column('preview_height', SmallInteger),
        Column('black', DOUBLE_PRECISION),
        Column('white', DOUBLE_PRECISION),
        Column('recipe', SmallInteger, nullable=False),
        Column('src_path', Text),
        Column('src_size', BigInteger),
        Column('src_mtime', DateTime(timezone=True)),
        Column('made_at', DateTime(timezone=True), nullable=False),
        CheckConstraint(f'status IN ({listed})', name='ck_raw_stamp_status'),
    )
    Index('ix_raw_stamp_raw_id', stamp.c.raw_id)
    return SimpleNamespace(schema=schema, metadata=metadata, raw_stamp=stamp,
                           primary=primary)

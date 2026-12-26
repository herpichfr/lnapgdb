"""
sync_schema(): the DDL of the FOCEXP and PLATESCL steps, on a stand-in engine
that answers the catalog queries and records every statement (no database).
"""

import contextlib

from sqlalchemy import Boolean

from lnapgdb.model import add_columns_from_json, build_models, sync_schema

SCHEMA = 'scratch'
ADD_FOCEXP = ('ALTER TABLE scratch.primary_table ADD COLUMN IF NOT EXISTS '
              '"FOCEXP" boolean;')


def drop_not_null(table):
    return (f'ALTER TABLE scratch."{table}" ALTER COLUMN "PLATESCL" '
            f'DROP NOT NULL;')


class Result:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def scalars(self):
        return self

    def all(self):
        return self.rows


class FakeEngine:
    """
    Engine and connection at once. raw_path is already unique, nothing else
    needs syncing, and "PLATESCL" is NOT NULL in the tables `not_null`.
    """

    def __init__(self, not_null):
        self.not_null = set(not_null)
        self.statements = []
        self.queries = []

    def execute(self, statement, params=None):
        sql = str(statement)
        if "c.column_name = 'PLATESCL'" in sql:
            assert params == {'schema': SCHEMA}
            self.queries.append(sql)
            return Result(sorted(self.not_null))
        if sql.startswith('SELECT'):
            unique_raw_path = (params.get('col') == 'raw_path'
                               and 'pg_constraint con' in sql)
            return Result(['primary_table_raw_path_key']
                          if unique_raw_path else [])
        self.statements.append(sql)
        if 'ALTER COLUMN "PLATESCL" DROP NOT NULL' in sql:
            self.not_null.discard(sql.split('"')[1])
        return Result()

    @contextlib.contextmanager
    def begin(self):
        yield self

    connect = begin

    def execution_options(self, **kwargs):
        return self


def platescl_statements(engine):
    return [s for s in engine.statements if 'PLATESCL' in s]


def test_sync_adds_focexp_and_drops_platescl_not_null():
    engine = FakeEngine(not_null=['cam1', 'cam2', 'cam4'])
    sync_schema(engine, SCHEMA)
    assert engine.statements.count(ADD_FOCEXP) == 1
    assert platescl_statements(engine) == [
        drop_not_null(t) for t in ('cam1', 'cam2', 'cam4')]
    query, = engine.queries
    assert "c.is_nullable = 'NO'" in query
    assert "t.table_type = 'BASE TABLE'" in query


def test_sync_second_run_leaves_platescl_alone():
    engine = FakeEngine(not_null=['cam1'])
    sync_schema(engine, SCHEMA)
    engine.statements.clear()
    sync_schema(engine, SCHEMA)
    assert platescl_statements(engine) == []
    # NOTE: idempotent in the database, by IF NOT EXISTS.
    assert ADD_FOCEXP in engine.statements


def test_added_focexp_column_matches_the_model():
    """The model column is a nullable boolean with no database default."""
    table_class = build_models(SCHEMA).PrimaryTable
    add_columns_from_json(table_class)
    for name in ('FOCRED', 'FOCEXP'):
        column = table_class.__table__.c[name]
        assert isinstance(column.type, Boolean)
        assert column.nullable
        assert column.default is None and column.server_default is None
        assert not column.unique

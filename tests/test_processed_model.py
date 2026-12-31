"""
lnapgdb.processed_model and the --create-tables command of
lnapgdb.load_processed (no database).
"""

import json
from contextlib import contextmanager

import pytest
from sqlalchemy import BigInteger, create_mock_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from lnapgdb import load_processed as lp
from lnapgdb.model import build_models
from lnapgdb.processed_model import build_processed, pinned_view_sql

TABLES = {
    'processed_load', 'processed_table', 'processed_catalog',
    'processed_source', 'processed_master', 'processed_master_input',
    'processed_polseq', 'processed_polframe', 'processed_polsrc',
    'processed_polaper', 'processed_polpos', 'processed_reproc',
    'raw_problem', 'processed_release', 'processed_release_member',
    'processed_release_polseq', 'processed_pipeline',
}


@pytest.fixture(autouse=True)
def _no_database(monkeypatch):
    """libpq does not go through the socket guard of conftest."""
    def refuse():
        raise AssertionError('tests must not connect to the database')
    monkeypatch.setattr(lp, 'make_engine', refuse)


@pytest.fixture(scope='module')
def processed():
    return build_processed('dev')


def ddl(item):
    return str(item.compile(dialect=postgresql.dialect()))


def table_ddl(table):
    return ddl(CreateTable(table))


def index_ddl(table):
    return {index.name: ddl(CreateIndex(index)) for index in table.indexes}


def test_the_tables_are_those_of_the_design(processed):
    assert set(processed.tables) == TABLES
    assert {t.name for t in processed.metadata.tables.values()} == TABLES
    assert not TABLES & {
        t.name for t in build_models('dev').Base.metadata.tables.values()}


@pytest.mark.parametrize('name', sorted(TABLES))
def test_ddl_compiles(processed, name):
    table = processed.tables[name]
    assert f'CREATE TABLE dev.{name} ' in table_ddl(table)
    assert all(index_ddl(table).values())


def test_create_all_leaves_primary_table_alone(processed):
    statements = []
    engine = create_mock_engine(
        'postgresql://', lambda sql, *args, **kwargs: statements.append(
            str(sql.compile(dialect=engine.dialect))))
    processed.metadata.create_all(engine, checkfirst=False)
    created = [s for s in statements if 'CREATE TABLE' in s]
    assert len(created) == len(TABLES)
    assert not any('CREATE TABLE dev.primary_table' in s for s in created)
    assert any('REFERENCES dev.primary_table (id) ON DELETE SET NULL' in s
               for s in created)


@pytest.mark.parametrize('name', [
    'processed_table', 'processed_master_input', 'processed_polframe',
    'processed_reproc', 'raw_problem'])
def test_raw_id_is_set_null(processed, name):
    (key,) = processed.tables[name].c.raw_id.foreign_keys
    assert key.column.table.fullname == 'dev.primary_table'
    assert key.ondelete == 'SET NULL'


def test_source_is_partitioned_by_night(processed):
    text = table_ddl(processed.processed_source)
    assert 'PARTITION BY RANGE (night)' in text
    assert 'PRIMARY KEY (cat_uuid, number, night)' in text
    assert 'REFERENCES' not in text
    assert '"RA_deg" DOUBLE PRECISION' in text
    assert '"MAG_APER_CAL_5" REAL' in text
    assert '"GAIA_SOURCE_ID" BIGINT' in text


@pytest.mark.parametrize('name, columns', [
    ('processed_table',
     'raw_id rawpath config_hash proc_status is_current'),
    ('processed_load', 'manifest_uuid night loaded_at status'),
    ('processed_reproc',
     'id kind rawpath raw_id uuid night instrume reason manifest_uuid '
     'requested_at status done_manifest done_at'),
    ('raw_problem',
     'raw_path raw_id status reason failflag detected_by manifest_uuid '
     'detected_at checked_at'),
])
def test_names_promised_to_robo43(processed, name, columns):
    assert set(columns.split()) <= set(processed.tables[name].c.keys())


@pytest.mark.parametrize('name, check', [
    ('processed_load', "status IN ('loaded', 'rejected')"),
    ('processed_table',
     "proc_status IN ('reduced', 'reduced_degraded', 'failed')"),
    ('processed_master',
     "cal_type IN ('bias', 'dark', 'flat', 'mask', 'dark_current')"),
    ('processed_reproc', "kind IN ('frame', 'master', 'sequence')"),
    ('processed_reproc', "status IN ('pending', 'done', 'cancelled')"),
    ('raw_problem', "status IN ('suspect', 'corrupted', 'cleared')"),
])
def test_check_values(processed, name, check):
    assert check in table_ddl(processed.tables[name])


@pytest.mark.parametrize('name', [
    'processed_table', 'processed_polseq', 'raw_problem'])
def test_failflag_is_64_bit(processed, name):
    assert isinstance(processed.tables[name].c.failflag.type, BigInteger)


def test_file_state_has_no_check(processed):
    holders = [t for t in processed.tables.values() if 'file_state' in t.c]
    assert {t.name for t in holders} == {
        'processed_table', 'processed_catalog', 'processed_master',
        'processed_polseq'}
    for table in holders:
        assert not any(line.strip().startswith('CONSTRAINT')
                       and 'file_state' in line
                       for line in table_ddl(table).splitlines())


def test_partial_and_unique_indexes(processed):
    indexes = index_ddl(processed.processed_table)
    assert indexes['uq_processed_table_produuid'].endswith(
        '(produuid) WHERE NOT frozen')
    assert indexes['uq_processed_table_attempt'].endswith(
        '(manifest_uuid, rawpath) WHERE produuid IS NULL')
    assert indexes['uq_processed_table_current'].endswith(
        '(rawpath) WHERE is_current')
    assert indexes['ix_processed_table_raw_config'].endswith(
        '(raw_id, config_hash) WHERE is_current')
    assert index_ddl(processed.processed_catalog)[
        'uq_processed_catalog_current'].endswith('(frame_id) WHERE is_current')
    polseq = index_ddl(processed.processed_polseq)
    assert polseq['uq_processed_polseq_current'].endswith(
        '(night, name) WHERE is_current AND path IS NOT NULL')
    assert polseq['uq_processed_polseq_attempt_name'].endswith(
        '(manifest_uuid, name) WHERE uuid IS NULL AND name IS NOT NULL')
    assert polseq['uq_processed_polseq_attempt'].endswith(
        '(manifest_uuid, object, filter, channel, positions, attempt_no) '
        'NULLS NOT DISTINCT WHERE uuid IS NULL AND name IS NULL')
    pending = index_ddl(processed.processed_reproc)[
        'uq_processed_reproc_pending']
    assert pending.startswith('CREATE UNIQUE INDEX')
    assert "NULLS NOT DISTINCT WHERE status = 'pending'" in pending


def test_a_pipeline_row_is_unique_with_nulls(processed):
    index = index_ddl(processed.processed_pipeline)[
        'uq_processed_pipeline_identity']
    assert index.startswith('CREATE UNIQUE INDEX')
    assert index.endswith(
        '(pipename, pipemode, pipever, pipegit, pipetag, pipecfg, polcfg, '
        'instpsha) NULLS NOT DISTINCT')


@pytest.mark.parametrize('name', [
    'processed_table', 'processed_catalog', 'processed_master',
    'processed_polseq'])
def test_rows_point_to_their_pipeline_version(processed, name):
    table = processed.tables[name]
    (key,) = table.c.pipeline_id.foreign_keys
    assert key.column.table.fullname == 'dev.processed_pipeline'
    assert key.ondelete == 'RESTRICT' and table.c.pipeline_id.nullable
    assert index_ddl(table)[f'ix_{name}_pipeline_id'].endswith('(pipeline_id)')


def test_the_stamp_columns_come_last(processed):
    """Where ALTER TABLE adds them on a schema of before 1.9."""
    assert processed.processed_table.c.keys()[-12:] == [
        'pipeline_id', 'thumb_path', 'thumb_sha256', 'thumb_width',
        'thumb_height', 'preview_path', 'preview_sha256', 'preview_width',
        'preview_height', 'stamp_stretch', 'stamp_orientation',
        'stamp_file_state']
    for name in ('processed_catalog', 'processed_master'):
        assert processed.tables[name].c.keys()[-1] == 'pipeline_id'
    # NOTE: `name` came after it, with 1.9.1.
    assert processed.processed_polseq.c.keys()[-2:] == ['pipeline_id', 'name']


def test_pinned_view_lists_release_members():
    sql = pinned_view_sql('dev')
    assert sql.startswith(
        'CREATE OR REPLACE VIEW dev.processed_pinned (produuid, cat_uuid) AS')
    assert 'SELECT t.produuid, m.cat_uuid' in sql
    assert 'FROM dev.processed_release_member AS m' in sql
    assert 'JOIN dev.processed_table AS t ON t.id = m.frame_id' in sql
    assert 'FROM dev.processed_release_polseq AS p' in sql
    assert 'frozen' not in sql


def columns_of(processed, name):
    return set(processed.tables[name].c.keys())


def test_a_table_lacking_a_column_is_refused(processed):
    existing = {'processed_table':
                columns_of(processed, 'processed_table') - {'config_hash'}}
    assert lp.missing_columns(processed.tables, existing) == {
        'processed_table': ['config_hash']}


def test_exact_extra_and_absent_tables_are_accepted(processed):
    existing = {'processed_load': columns_of(processed, 'processed_load'),
                'raw_problem': columns_of(processed, 'raw_problem') | {'new'}}
    assert lp.missing_columns(processed.tables, existing) == {}
    assert lp.missing_columns(processed.tables, {}) == {}


class FakeInspector:
    def __init__(self, tables, views=()):
        self.tables, self.views = tables, list(views)

    def has_table(self, name, schema=None):
        return name in self.tables

    def get_columns(self, name, schema=None):
        return [{'name': column} for column in self.tables[name]]

    def get_view_names(self, schema=None):
        return self.views


class UntouchableConnection:
    """Fails if create_tables executes anything."""
    def execute(self, *args, **kwargs):
        raise AssertionError('nothing may be executed')


class FakeEngine:
    @contextmanager
    def begin(self):
        yield UntouchableConnection()


def existing_schema(processed):
    tables = {name: columns_of(processed, name) for name in TABLES}
    tables['primary_table'] = {'id'}
    return tables


def test_a_second_run_changes_nothing(processed, monkeypatch, capsys):
    inspector = FakeInspector(existing_schema(processed), ['processed_pinned'])
    monkeypatch.setattr(lp, 'inspect', lambda conn: inspector)
    assert lp.create_tables(FakeEngine(), 'dev') == 0
    assert 'Nothing was changed' in capsys.readouterr().out


@pytest.mark.parametrize('broken, message', [
    ('processed_table', 'dev.processed_table lacks: config_hash'),
    ('primary_table', 'dev.primary_table does not exist'),
])
def test_refusal_executes_nothing(processed, monkeypatch, capsys, broken,
                                  message):
    tables = existing_schema(processed)
    if broken == 'primary_table':
        del tables[broken]
    else:
        tables[broken].remove('config_hash')
    monkeypatch.setattr(lp, 'inspect', lambda conn: FakeInspector(tables))
    assert lp.create_tables(FakeEngine(), 'dev') == 2
    assert message in capsys.readouterr().out


def test_allowed_schemas(config):
    assert lp.allowed_schemas(config) == ['dev']
    assert lp.allowed_schemas({}) == ['dev']
    assert lp.schema_allowed('dev', {})
    assert not lp.schema_allowed('public', {})
    assert lp.schema_allowed('cyc', {'processed': {'schemas': ['cyc']}})
    assert not lp.schema_allowed('dev', {'processed': {'schemas': []}})
    assert not lp.schema_allowed('a;b', {'processed': {'schemas': ['a;b']}})


@pytest.mark.parametrize('schema', ['public', 'prod'])
def test_a_schema_not_allowed_is_refused(schema, capsys):
    assert lp.main(['--create-tables', '-s', schema]) == 2
    assert 'is not allowed' in capsys.readouterr().err


@pytest.mark.parametrize('argv', [
    [], ['--create-tables'], ['-s', 'dev'], ['--dry-run'], ['--resolve'],
    ['--create-tables', '-s', 'dev', '--dry-run'],
    ['--status', '--resolve', '-s', 'dev'], ['--status', '2025-11-07'],
    ['--resolve', '-s', 'dev', 'manifest.json'],
    ['night', '--create-tables', '-s', 'dev']])
def test_incomplete_command_lines(argv):
    with pytest.raises(SystemExit) as error:
        lp.main(argv)
    assert error.value.code == 2


def test_the_config_file_has_no_path_in_processed(config):
    assert '/' not in json.dumps(config['processed'])

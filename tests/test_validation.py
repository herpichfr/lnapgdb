"""Behavioural checks of DataCollector.validate_data on in-memory models."""

import logging

import pytest
from astropy.io import fits

import lnapgdb.data_collector as dc
from lnapgdb.data_collector import DataCollector


def col(datatype, **fields):
    """Minimal model entry; `nullable` defaults to True as in the real models."""
    return {'datatype': datatype, 'mandatory': 'n', **fields}


def validate(header, primary=None, instrument=None, logger=None):
    """validate_data with empty models standing in for the unused branch."""
    return DataCollector.validate_data(
        header, primary or {}, instrument or {},
        logger or logging.getLogger('lnapgdb.tests'))


def levels(caplog):
    return {record.levelno for record in caplog.records}


BRANCHES = ['primary', 'instrument']


def run_in_branch(branch, header, model, logger=None):
    """Validate `header` against `model` placed in the given branch.

    Returns (ok, stored_dict_of_that_branch).
    """
    if branch == 'primary':
        ok, primary, _ = validate(header, primary=model, logger=logger)
        return ok, primary
    ok, _, instrument = validate(header, instrument=model, logger=logger)
    return ok, instrument


@pytest.mark.parametrize('branch', BRANCHES)
def test_nullable_out_of_range_becomes_none(branch):
    """Case 1 (primary) and 6 (instrument): out-of-range on a nullable column is nulled."""
    model = {'X': col('float', allowed_values='range:0,10')}
    ok, stored = run_in_branch(branch, {'X': 99.0}, model)
    assert ok and stored == {'X': None}


@pytest.mark.parametrize('branch', BRANCHES)
def test_non_nullable_out_of_range_fails(branch):
    """Case 2 (primary) and 7 (instrument): out-of-range on a non-nullable column fails the file."""
    model = {'X': col('float', allowed_values='range:0,10', nullable=False)}
    ok, _ = run_in_branch(branch, {'X': 99.0}, model)
    assert not ok


def test_out_of_range_with_default_uses_default():
    """Case 3: out-of-range on a non-nullable column with a default stores the default."""
    model = {'X': col('float', allowed_values='range:0,10', nullable=False,
                      default_value='5')}
    ok, primary, _ = validate({'X': 99.0}, primary=model)
    assert ok and primary == {'X': 5.0}


def test_integer_enum_accepts_legal_int():
    """Case 4: an integer enumeration accepts a legal int (was rejected as str vs int)."""
    model = {'CHANNEL': col('integer', allowed_values='1,2,3,4')}
    ok, _, instrument = validate({'CHANNEL': 2}, instrument=model)
    assert ok and instrument == {'CHANNEL': 2}


def test_float_enum_accepts_legal_float():
    """Case 5: a float enumeration accepts a legal float."""
    model = {'READRATE': col('float', allowed_values='0.1,1.0,2.5')}
    ok, _, instrument = validate({'READRATE': 2.5}, instrument=model)
    assert ok and instrument == {'READRATE': 2.5}


def test_boolean_F_is_false():
    """Case 8: the FITS logical 'F' is parsed to False, not truthiness-cast to True."""
    model = {'FLAG': col('boolean')}
    ok, primary, _ = validate({'FLAG': 'F'}, primary=model)
    assert ok and primary['FLAG'] is False


def test_none_into_string_column_stays_none():
    """Case 9: None in a string column is stored as None, not the string 'None'."""
    model = {'NAME': col('string')}
    ok, primary, _ = validate({'NAME': None}, primary=model)
    assert ok and primary['NAME'] is None


def test_sexagesimal_obslong_is_converted_to_decimal():
    """Case 10: OBSLONG '-45:34:57' is stored as its decimal-degree value."""
    model = {'OBSLONG': col('float', allowed_values='range:-180,180')}
    ok, primary, _ = validate({'OBSLONG': '-45:34:57'}, primary=model)
    assert ok and primary['OBSLONG'] == pytest.approx(-45.5825)


def test_none_into_non_nullable_float_fails():
    """Case 11: None in a non-nullable float column fails the file."""
    model = {'X': col('float', nullable=False)}
    ok, _, _ = validate({'X': None}, primary=model)
    assert not ok


def test_enum_violation_on_nullable_column_becomes_none():
    """Case 12: a value outside the enumeration on a nullable column is nulled."""
    model = {'MODE': col('string', allowed_values='SYNC,ASYNC')}
    ok, primary, _ = validate({'MODE': 'OTHER'}, primary=model)
    assert ok and primary == {'MODE': None}


def test_uncastable_value_on_nullable_column_becomes_none():
    """Case 13: a value that cannot be cast to the datatype is nulled on a nullable column."""
    model = {'X': col('float')}
    ok, primary, _ = validate({'X': 'abc'}, primary=model)
    assert ok and primary == {'X': None}


def test_missing_non_nullable_column_with_default_gets_default():
    """Case 14: a missing non-nullable column with a default takes the default."""
    model = {'ORIGIN': col('string', nullable=False, default_value='LNA')}
    ok, primary, _ = validate({}, primary=model)
    assert ok and primary == {'ORIGIN': 'LNA'}


def test_missing_non_nullable_column_without_default_fails():
    """Case 15: a missing non-nullable column with no default fails the file."""
    model = {'ORIGIN': col('string', nullable=False)}
    ok, _, _ = validate({}, primary=model)
    assert not ok


def test_enum_containing_substring_range_is_not_a_bound():
    """Case 16: enumerated values containing the letters 'range' are not parsed as a range."""
    model = {'COLOR': col('string', allowed_values='orange,strange')}
    allowed, _, minmax = DataCollector.get_allowed_values(model, 'COLOR')
    assert not minmax and allowed == ['orange', 'strange']
    ok, primary, _ = validate({'COLOR': 'orange'}, primary=model)
    assert ok and primary == {'COLOR': 'orange'}
    ok, primary, _ = validate({'COLOR': 'blue'}, primary=model)
    assert ok and primary == {'COLOR': None}


def test_sexagesimal_obslong_beyond_90_degrees_is_kept():
    """Case 17: OBSLONG '-120:30:00' (a valid longitude) is converted, not nulled."""
    model = {'OBSLONG': col('float', allowed_values='range:-180,180')}
    ok, primary, _ = validate({'OBSLONG': '-120:30:00'}, primary=model)
    assert ok and primary['OBSLONG'] == pytest.approx(-120.5)


def test_blank_into_nullable_string_becomes_none():
    """Case 18: '' in a nullable string column is absent, stored as None."""
    ok, primary, _ = validate({'S': ''}, primary={'S': col('string')})
    assert ok and primary == {'S': None}


def test_blank_into_non_nullable_string_fails():
    """Case 19: '' in a non-nullable string column fails the file."""
    ok, _, _ = validate({'S': ''}, primary={'S': col('string', nullable=False)})
    assert not ok


def test_whitespace_into_nullable_string_becomes_none():
    """Case 20: whitespace-only text in a nullable string column is stored as None."""
    ok, primary, _ = validate({'S': '   '}, primary={'S': col('string')})
    assert ok and primary == {'S': None}


def test_undefined_card_into_nullable_string_becomes_none():
    """Case 21: an undefined FITS card in a nullable string column is stored as None."""
    ok, primary, _ = validate({'S': fits.card.Undefined()},
                              primary={'S': col('string')})
    assert ok and primary == {'S': None}


def test_blank_into_nullable_float_is_warning_not_error(caplog):
    """Case 22: '' in a nullable float column is nulled and logged at WARNING only."""
    with caplog.at_level(logging.DEBUG, logger='lnapgdb.tests'):
        ok, primary, _ = validate({'X': ''}, primary={'X': col('float')})
    assert ok and primary == {'X': None}
    assert logging.WARNING in levels(caplog)
    assert not any(level >= logging.ERROR for level in levels(caplog))


def test_blank_into_non_nullable_float_fails():
    """Case 23: '' in a non-nullable float column fails the file."""
    ok, _, _ = validate({'X': ''}, primary={'X': col('float', nullable=False)})
    assert not ok


def test_blank_into_non_nullable_integer_takes_declared_default():
    """Case 24: '' in a non-nullable integer column with a default stores the default."""
    model = {'N': col('integer', nullable=False, default_value='3')}
    ok, primary, _ = validate({'N': ''}, primary=model)
    assert ok and primary == {'N': 3}


def test_blank_declared_default_is_treated_as_no_default():
    """Case 25: a whitespace default_value on the model is no default; the column is nulled."""
    model = {'S': col('string', default_value='   ')}
    ok, primary, _ = validate({'S': ''}, primary=model)
    assert ok and primary == {'S': None}


def test_garbage_into_non_nullable_float_fails_and_logs_error(caplog):
    """Case 26: 'abc' in a non-nullable float column fails and is logged at ERROR."""
    with caplog.at_level(logging.DEBUG, logger='lnapgdb.tests'):
        ok, _, _ = validate({'X': 'abc'},
                            primary={'X': col('float', nullable=False)})
    assert not ok
    assert logging.ERROR in levels(caplog)


def test_blank_obslong_is_none_without_sexagesimal_attempt(monkeypatch):
    """Case 27: '' in OBSLONG is None and the sexagesimal fallback is never tried."""
    def fail(value):
        raise AssertionError('angle_to_degrees must not be called for a blank')
    monkeypatch.setattr(dc, 'angle_to_degrees', fail)
    model = {'OBSLONG': col('float', allowed_values='range:-180,180')}
    ok, primary, _ = validate({'OBSLONG': ''}, primary=model)
    assert ok and primary == {'OBSLONG': None}

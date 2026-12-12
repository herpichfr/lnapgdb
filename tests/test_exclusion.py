"""Exclusion rules: resolve_exclusion_rules() and exclusion_reason()."""

import logging

import pytest
from astropy.io import fits

from lnapgdb.data_collector import exclusion_reason, resolve_exclusion_rules


@pytest.fixture(scope='module')
def rules(config):
    return resolve_exclusion_rules(config)


def test_only_instruments_with_an_exclude_entry_have_rules(rules):
    """In config.json only sparc4 declares rules; cam1 and the others are absent."""
    assert set(rules) == {'sparc4'}
    assert [rule['label'] for rule in rules['sparc4']] == [
        'focus frame', 'test frame']


@pytest.mark.parametrize('header, label', [
    ({'OBSTYPE': 'FOCUS', 'OBJECT': 'HD 10038'}, 'focus frame'),
    ({'OBSTYPE': 'focus ', 'OBJECT': 'HD 10038'}, 'focus frame'),
    ({'OBSTYPE': 'OBJECT', 'OBJECT': 'foco'}, 'focus frame'),
    ({'OBSTYPE': 'OBJECT', 'OBJECT': 'FOCUS star'}, 'focus frame'),
    ({'OBSTYPE': 'OBJECT', 'OBJECT': 'TEST OBJECT'}, 'test frame'),
    ({'OBSTYPE': 'OBJECT', 'OBJECT': 'test pol'}, 'test frame'),
    ({'OBSTYPE': 'OBJECT', 'OBJECT': 'teste'}, 'test frame'),
], ids=['obstype-FOCUS', 'obstype-padded-lowercase', 'object-foco',
        'object-focus', 'object-TEST-OBJECT', 'object-test-pol',
        'object-teste'])
def test_sparc4_frames_that_are_excluded(rules, header, label):
    """Focus and test frames are excluded, and the reason names the matching rule."""
    reason = exclusion_reason(header, 'sparc4', rules)
    assert reason is not None and reason.startswith(f'{label} (')


def test_obstype_focus_reason_names_the_obstype(rules):
    """The reason for an OBSTYPE match is '<label> (OBSTYPE <value>)'."""
    reason = exclusion_reason({'OBSTYPE': 'FOCUS'}, 'sparc4', rules)
    assert reason == 'focus frame (OBSTYPE FOCUS)'


def test_object_match_reason_names_object_and_pattern(rules):
    """The reason for an OBJECT match quotes the value and the pattern."""
    reason = exclusion_reason({'OBJECT': 'foco'}, 'sparc4', rules)
    assert reason == "focus frame (OBJECT 'foco' matches 'foco|focus')"


@pytest.mark.parametrize('header', [
    {'OBSTYPE': 'OBJECT', 'OBJECT': 'HD 10038'},
    {'OBSTYPE': 'ZERO', 'OBJECT': 'ZERO'},
    {'OBSTYPE': 'FLAT', 'OBJECT': 'DOMEFLAT'},
    {},
], ids=['HD-10038', 'ZERO', 'DOMEFLAT', 'empty-header'])
def test_sparc4_science_and_calibration_frames_are_kept(rules, header):
    """Science, bias and flat frames are not excluded."""
    assert exclusion_reason(header, 'sparc4', rules) is None


@pytest.mark.parametrize('header', [
    {'OBSTYPE': 'FOCUS', 'OBJECT': 'foco'},
    {'OBSTYPE': 'OBJECT', 'OBJECT': 'TEST OBJECT'},
], ids=['focus-header', 'test-header'])
def test_instrument_without_rules_is_never_excluded(rules, header):
    """cam1 has no rules, so even focus- and test-looking headers are kept."""
    assert exclusion_reason(header, 'cam1', rules) is None


@pytest.mark.parametrize('rules_arg', [None, {}], ids=['none', 'empty'])
def test_no_rules_excludes_nothing(rules_arg):
    """exclusion_reason with None or empty rules returns None."""
    assert exclusion_reason({'OBJECT': 'foco'}, 'sparc4', rules_arg) is None


def test_astropy_header_is_accepted(rules):
    """exclusion_reason reads any .get() object, including an astropy Header."""
    header = fits.Header()
    header['OBJECT'] = 'test pol'
    assert exclusion_reason(header, 'sparc4', rules).startswith('test frame')


def test_single_object_spec_and_default_label():
    """A bare object (not a list) is accepted and an unlabelled rule gets the default label."""
    resolved = resolve_exclusion_rules({'instruments': {
        'Cam': {'exclude': {'obstype': ['bias']}}}})
    assert exclusion_reason({'OBSTYPE': 'BIAS'}, 'cam', resolved) == \
        'excluded frame (OBSTYPE BIAS)'


def test_invalid_pattern_is_dropped_with_warning(caplog):
    """An invalid regex is ignored with a WARNING and the rule survives on its other criteria."""
    config = {'instruments': {'cam': {'exclude': [
        {'obstype': ['FOCUS'], 'object_patterns': ['(unclosed']}]}}}
    with caplog.at_level(logging.WARNING, logger='lnapgdb'):
        resolved = resolve_exclusion_rules(config)
    assert any('(unclosed' in r.getMessage() for r in caplog.records)
    assert resolved['cam'][0]['patterns'] == []
    assert exclusion_reason({'OBSTYPE': 'FOCUS'}, 'cam', resolved) is not None


def test_rule_with_no_criteria_is_dropped():
    """A rule with neither OBSTYPE values nor patterns is dropped, leaving no entry."""
    config = {'instruments': {'cam': {'exclude': [{'label': 'empty'}]}}}
    assert resolve_exclusion_rules(config) == {}

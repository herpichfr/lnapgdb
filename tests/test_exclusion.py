"""Exclusion rules: resolve_exclusion_rules() and exclusion_reason()."""

import logging

import pytest
from astropy.io import fits

from lnapgdb.data_collector import exclusion_reason, resolve_exclusion_rules


FOCUS_RULE = {'instruments': {'sparc4': {'exclude': [
    {'label': 'focus frame', 'obstype': ['FOCUS']}]}}}


@pytest.fixture(scope='module')
def rules(config):
    return resolve_exclusion_rules(config)


def test_config_has_no_exclusion_rules(config, rules):
    """No instrument in config.json has an exclude entry, so no rules resolve."""
    assert rules == {}
    assert not any('exclude' in inst for inst in config['instruments'].values())


@pytest.mark.parametrize('header', [
    {'OBSTYPE': 'FOCUS'},
    {'OBSTYPE': 'focus '},
], ids=['obstype-FOCUS', 'obstype-padded-lowercase'])
def test_obstype_rule_excludes_and_names_the_obstype(header):
    """An OBSTYPE match is excluded, and the reason is '<label> (OBSTYPE <value>)'."""
    reason = exclusion_reason(header, 'sparc4', resolve_exclusion_rules(FOCUS_RULE))
    assert reason == 'focus frame (OBSTYPE FOCUS)'


@pytest.mark.parametrize('header', [
    {'OBSTYPE': 'OBJECT', 'OBJECT': 'foco'},
    {'OBSTYPE': 'OBJECT', 'OBJECT': 'TEST OBJECT'},
    {'OBJECT': 'focus'},
], ids=['object-foco', 'object-TEST-OBJECT', 'object-focus-no-obstype'])
def test_object_is_never_used(header):
    """OBJECT never excludes a frame, even when it reads like a focus or test frame."""
    assert exclusion_reason(header, 'sparc4', resolve_exclusion_rules(FOCUS_RULE)) is None


@pytest.mark.parametrize('header', [
    {'OBSTYPE': 'OBJECT', 'OBJECT': 'HD 10038'},
    {'OBSTYPE': 'ZERO', 'OBJECT': 'ZERO'},
    {'OBSTYPE': 'FLAT', 'OBJECT': 'DOMEFLAT'},
    {},
], ids=['HD-10038', 'ZERO', 'DOMEFLAT', 'empty-header'])
def test_sparc4_science_and_calibration_frames_are_kept(header):
    """Science, bias and flat frames are not excluded."""
    assert exclusion_reason(header, 'sparc4', resolve_exclusion_rules(FOCUS_RULE)) is None


@pytest.mark.parametrize('header', [
    {'OBSTYPE': 'FOCUS'},
    {'OBSTYPE': 'OBJECT', 'OBJECT': 'TEST OBJECT'},
], ids=['focus-header', 'test-header'])
def test_instrument_without_rules_is_never_excluded(header):
    """cam1 has no rules, so even focus- and test-looking headers are kept."""
    assert exclusion_reason(header, 'cam1', resolve_exclusion_rules(FOCUS_RULE)) is None


@pytest.mark.parametrize('rules_arg', [None, {}], ids=['none', 'empty'])
def test_no_rules_excludes_nothing(rules_arg):
    """exclusion_reason with None or empty rules returns None."""
    assert exclusion_reason({'OBSTYPE': 'FOCUS'}, 'sparc4', rules_arg) is None


def test_astropy_header_is_accepted():
    """exclusion_reason reads any .get() object, including an astropy Header."""
    header = fits.Header()
    header['OBSTYPE'] = 'FOCUS'
    reason = exclusion_reason(header, 'sparc4', resolve_exclusion_rules(FOCUS_RULE))
    assert reason.startswith('focus frame')


def test_single_object_spec_and_default_label():
    """A bare object (not a list) is accepted and an unlabelled rule gets the default label."""
    resolved = resolve_exclusion_rules({'instruments': {
        'Cam': {'exclude': {'obstype': ['bias']}}}})
    assert exclusion_reason({'OBSTYPE': 'BIAS'}, 'cam', resolved) == \
        'excluded frame (OBSTYPE BIAS)'


def test_object_patterns_are_ignored_with_a_warning(caplog):
    """object_patterns is ignored with a WARNING; the OBSTYPE part of the rule survives."""
    config = {'instruments': {'cam': {'exclude': [
        {'obstype': ['FOCUS'], 'object_patterns': ['foco']}]}}}
    with caplog.at_level(logging.WARNING, logger='lnapgdb'):
        resolved = resolve_exclusion_rules(config)
    assert any('object_patterns ignored' in r.getMessage() for r in caplog.records)
    assert resolved['cam'][0] == {'label': 'excluded frame', 'obstype': {'FOCUS'}}
    assert exclusion_reason({'OBJECT': 'foco'}, 'cam', resolved) is None
    assert exclusion_reason({'OBSTYPE': 'FOCUS'}, 'cam', resolved) is not None


def test_rule_with_no_criteria_is_dropped():
    """A rule with no OBSTYPE values is dropped, leaving no entry."""
    config = {'instruments': {'cam': {'exclude': [{'label': 'empty'}]}}}
    assert resolve_exclusion_rules(config) == {}


def test_rule_with_only_object_patterns_is_dropped():
    """A rule whose only criterion is object_patterns is dropped, leaving no entry."""
    config = {'instruments': {'cam': {'exclude': [{'object_patterns': ['test']}]}}}
    assert resolve_exclusion_rules(config) == {}

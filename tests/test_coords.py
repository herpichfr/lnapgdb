"""RA/DEC to degrees: 0/0 is a real position; only void or non-conformant values give None."""

import math

import pytest

from lnapgdb.coords import dec_to_degrees, ra_to_degrees


@pytest.mark.parametrize('ra, dec', [
    ('00:00:00', '00:00:00'),
    ('00:00:00', '+00:00:00'),
    ('00:00:00', '-00:00:00'),
    ('00:00:00.00', '00:00:00.00'),
    (0, 0),
    ('0', '0'),
], ids=['sexagesimal', 'plus-zero-dec', 'minus-zero-dec', 'with-fraction',
        'numeric', 'bare-strings'])
def test_zero_position_is_kept_as_zero(ra, dec):
    """A header 0/0 is conformant and gives 0.0/0.0 (never -0.0, never None)."""
    ra_deg, dec_deg = ra_to_degrees(ra), dec_to_degrees(dec)
    assert ra_deg == 0.0 and dec_deg == 0.0
    assert math.copysign(1.0, ra_deg) == 1.0
    assert math.copysign(1.0, dec_deg) == 1.0


@pytest.mark.parametrize('value', [None, '', '   ', 'N/A', '15:39:3,', '19:51:54,', 'abc'],
                         ids=['none', 'empty', 'blank', 'sentinel', 'comma-ra',
                              'comma-dec', 'text'])
def test_void_or_non_conformant_gives_none(value):
    """Only a void or non-conformant value gives None."""
    assert ra_to_degrees(value) is None
    assert dec_to_degrees(value) is None


def test_real_position_converts():
    """A pointed frame converts as before."""
    assert ra_to_degrees('18:42:07.70') == pytest.approx(280.5320833)
    assert dec_to_degrees('-15:01:32.90') == pytest.approx(-15.0258056)

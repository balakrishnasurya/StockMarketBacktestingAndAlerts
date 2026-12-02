"""Offline tests for the shared scalar helpers in ``services.common``."""
from __future__ import annotations

from services.common import to_float


def test_to_float_coerces_plain_values():
    assert to_float("123.5") == 123.5
    assert to_float(7) == 7.0
    assert to_float(1.25) == 1.25
    assert to_float(None) is None


def test_to_float_returns_default_for_uncoercible_values():
    assert to_float("abc", 1.5) == 1.5
    assert to_float({}, 0.0) == 0.0
    assert to_float([], -1.0) == -1.0


def test_to_float_guards_non_finite_numbers():
    assert to_float(float("nan")) is None
    assert to_float(float("inf")) is None
    assert to_float(float("-inf"), 0.0) == 0.0
    assert to_float("inf", 2.0) == 2.0


def test_to_float_guards_huge_ints():
    """A legal-but-huge JSON integer must not raise OverflowError (A3 helper)."""
    huge = 10**400
    assert to_float(huge) is None
    assert to_float(huge, 0.0) == 0.0
    assert to_float(-huge, 1.0) == 1.0
    assert to_float("9" * 400, 3.0) == 3.0

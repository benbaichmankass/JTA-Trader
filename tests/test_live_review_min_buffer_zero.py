"""LTR-MIN-BUFFER-ZERO-MEANS-NONE: min_buffer_atr 0 means NO floor (it silently read as 1.0 before)."""
import pytest

from src.runtime import live_review_intent as lri
from tests.test_live_review_apply import _decide, _intent


@pytest.mark.parametrize("raw,want", [(0, 0.0), (0.0, 0.0), ("0", 0.0), (1e-06, 1e-06), (0.5, 0.5), (1.0, 1.0), (2, 2.0)])
def test_zero_and_small_values_are_kept(raw, want):
    assert lri.min_buffer_atr_from({"min_buffer_atr": raw}) == want


@pytest.mark.parametrize("raw", [None, -1, -0.0001, "x", float("nan"), float("inf"), False, True])
def test_absent_negative_or_invalid_is_the_default(raw):
    cfg = {} if raw is None else {"min_buffer_atr": raw}
    assert lri.min_buffer_atr_from(cfg) == lri.DEFAULT_MIN_BUFFER_ATR


def test_a_missing_key_is_the_default():
    assert lri.min_buffer_atr_from({}) == lri.DEFAULT_MIN_BUFFER_ATR


def test_floor_zero_lets_a_tight_tighten_through_where_the_default_clips_it():
    # short, mark 0.2000, atr 0.0040, stop 0.2200; a stop 0.25 ATR beyond the mark
    tight = dict(new_sl=0.2010)
    default = _decide(_intent(**tight, min_buffer_atr=lri.DEFAULT_MIN_BUFFER_ATR))
    assert default.verdict == "clip" and abs(default.level - 0.2040) < 1e-9          # clipped to 1 ATR beyond the mark
    none = _decide(_intent(**tight, min_buffer_atr=lri.min_buffer_atr_from({"min_buffer_atr": 0})))
    assert (none.verdict, none.level, none.reason) == ("approve", 0.2010, "within_bounds")


def test_an_accounts_own_floor_still_applies_when_the_global_is_zero():
    v = _decide(_intent(new_sl=0.2010, min_buffer_atr=0.0), own=1.0)
    assert v.verdict == "clip" and abs(v.level - 0.2040) < 1e-9

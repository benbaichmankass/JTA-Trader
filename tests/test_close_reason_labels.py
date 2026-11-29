import pytest

from src.web.api.close_reasons import close_reason_label, raw_close_reason
from src.web.api.routers.strategies import _normalise_exit_reason


@pytest.mark.parametrize("raw,label", [
    ("live_review_close", "Closed by live trade review"),
    ("sl", "Stop loss hit"),
    ("e4_time_stop_24h", "24h time stop"),
    ("exit_coverage_no_strategy", "Closed: no strategy owned the exit"),
    ("reconciler_weird", "Reconciler: Weird"),
    ("some_future_reason", "Some future reason"),
])
def test_labels(raw, label):
    assert close_reason_label(raw) == label


def test_null_is_none_never_other():
    for v in (None, "", "  "):
        assert close_reason_label(v) is None and raw_close_reason(v) is None
        assert _normalise_exit_reason(v) == "—"


def test_never_other_and_strategies_agree():
    for r in ("live_review_close", "max_hold", "stale_stop", "new_thing"):
        assert "other" not in close_reason_label(r).lower()
        assert _normalise_exit_reason(r) == r
    assert _normalise_exit_reason("SL_cross") == "sl"

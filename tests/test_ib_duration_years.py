"""IB refuses a day-count durationStr above 365; a long daily ask must go out as years (MES 1d limit 245 returned no_data)."""
from src.exchange.ib_connector import _duration_str


def test_duration_str_days_up_to_365():
    assert _duration_str("1d", 240) == "361 D"


def test_duration_str_years_above_365_days():
    assert _duration_str("1d", 245) == "2 Y"
    assert _duration_str("1d", 1000) == "5 Y"


def test_duration_str_intraday_unchanged():
    assert _duration_str("2h", 215).endswith(" D")
    assert int(_duration_str("2h", 215).split()[0]) <= 30

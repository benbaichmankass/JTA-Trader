"""MACRO-LIMIT-WAIT-VISIBILITY: a limit waiting for its touch has an observable state (status file served as diag log_file)."""
import json
from datetime import datetime, timedelta, timezone

from src.units.strategies import claude_desk as cd

AT = datetime(2026, 12, 3, 13, 0, tzinfo=timezone.utc)


def _pkg(did="DMB-1/T1", sym="BTCUSDT"):
    row = {"at": AT.isoformat(), "decision_id": did, "intent_id": "MI-1", "source": "desk_macro",
           "proposal": {"symbol": sym, "side": "long", "timeframe": "1h", "horizon_bars": 5,
                        "entry": {"type": "limit", "level": 50500.0, "good_till_bars": 12},
                        "stop": {"level": 49000.0, "basis": "atr"}, "tp": {"level": 53000.0, "basis": "atr", "p_hit": 0.4}}}
    return cd.order_package({}, row)


def _read(p):
    return json.loads(p.read_text())


def test_a_waiting_limit_is_visible_with_level_price_and_expiry(tmp_path):
    p = tmp_path / "w.json"
    pkg = _pkg()
    out, why = cd.limit_touch(pkg, 51200.0, AT)
    assert out is None and cd.note_limit_wait(pkg, 51200.0, why, AT, touched=False, path=p)
    e = _read(p)["waiting"]["DMB-1/T1"]
    assert (e["intent_id"], e["symbol"], e["level"], e["last_price"]) == ("MI-1", "BTCUSDT", 50500.0, 51200.0)
    assert e["expires_at"] == (AT + timedelta(hours=12)).isoformat() and e["why"].startswith(cd.R_LIMIT_WAIT)


def test_an_unreadable_price_is_null_not_zero(tmp_path):
    p = tmp_path / "w.json"
    pkg = _pkg()
    cd.note_limit_wait(pkg, None, f"{cd.R_LIMIT_WAIT}:price_could_not_look", AT, path=p)
    assert _read(p)["waiting"]["DMB-1/T1"]["last_price"] is None


def test_touch_clears_only_that_entry_and_stale_entries_drop(tmp_path):
    p = tmp_path / "w.json"
    a, b = _pkg("A/T1", "BTCUSDT"), _pkg("B/T1", "ETHUSDT")
    cd.note_limit_wait(a, 51000.0, "w", AT, path=p)
    cd.note_limit_wait(b, 3000.0, "w", AT + timedelta(minutes=1), path=p)
    cd.note_limit_wait(a, 50400.0, "touched", AT + timedelta(minutes=2), touched=True, path=p)
    assert list(_read(p)["waiting"]) == ["B/T1"]
    cd.note_limit_wait(a, 51000.0, "w", AT + timedelta(minutes=2 + cd.WAITING_STALE_S // 60 + 1), path=p)
    assert list(_read(p)["waiting"]) == ["A/T1"]            # B was not refreshed: dropped


def test_never_raises_and_diag_serves_it(tmp_path):
    assert cd.note_limit_wait({"meta": {}}, 1.0, "w", AT, path=tmp_path / "x.json") is False   # no decision id
    assert cd.note_limit_wait(_pkg(), 1.0, "w", AT, path=tmp_path / "nodir" / "x" / "y.json") is True
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/web/api/routers/diag.py").read_text()   # diag imports need the full env
    assert '"desk_limit_waiting": _DESK_LIMIT_WAITING' in src and '"limit_waiting.json"' in src


def test_a_broken_status_file_or_odd_meta_never_blocks_the_touch(tmp_path):
    """The status write sits in the real-money limit path: a naive checked_at already in the file, a garbage entry, a non-dict file or an
    odd meta value must not raise, and limit_touch's package is unaffected."""
    p = tmp_path / "w.json"
    p.write_text(json.dumps({"waiting": {"X": {"checked_at": "2026-12-03T13:00:00"},          # naive: now - it would be a TypeError
                                         "Y": "garbage", "Z": {"checked_at": None}}}))
    pkg = _pkg()
    out, why = cd.limit_touch(pkg, 50400.0, AT)
    assert why == "touched" and out["entry"] == 50400.0
    assert cd.note_limit_wait(pkg, 50400.0, why, AT, touched=True, path=p) in (True, False)       # never raises
    p.write_text("[1, 2, 3]")                                                                      # not a dict
    assert cd.note_limit_wait(pkg, 51000.0, "w", AT, path=p) in (True, False)
    odd = dict(pkg, meta=dict(pkg["meta"], accepted_at=12345, timeframe=object(), good_till_bars="x"))
    assert cd.note_limit_wait(odd, 51000.0, "w", AT, path=tmp_path / "o.json") in (True, False)
    # force the exception path itself
    class Boom(dict):
        def get(self, *a, **k):
            raise TypeError("boom")
    assert cd.note_limit_wait({"meta": Boom(decision_id="D")}, 1.0, "w", AT, path=tmp_path / "b.json") is False

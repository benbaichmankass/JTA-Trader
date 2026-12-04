"""DESK-20: the no_trade / watch_note baseline label (design 8.1), priced point-in-time on real candles."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "scripts" / "ci", ROOT / "scripts" / "ops", ROOT / "tests"):
    sys.path.insert(0, str(p))

import check_desk_records as cdr  # noqa: E402
import desk_outcomes as dout  # noqa: E402

CUT = datetime(2026, 10, 26, 13, 0, tzinfo=timezone.utc)
H = 3600


def _bars(n_before=40, n_after=60, drift=0.5):
    """1h bars: n_before closed bars ending exactly at CUT, then n_after bars drifting up by `drift` per bar."""
    out, px = [], 100.0
    for i in range(-n_before, n_after):
        o = px
        px = px + (drift if i >= 0 else 0.1 * (1 if i % 2 else -1))
        out.append({"time": CUT.timestamp() + i * H, "open": o, "high": max(o, px) + 0.2, "low": min(o, px) - 0.2, "close": px})
    return out


def _decision(alts, did="DD-20261026T1300Z-scan-1h-1"):
    return {"schema_version": 2, "decision_id": did, "packet_id": "DP-20261026T1300Z-scan-1h", "role": "entry_generation",
            "action": "no_trade", "judged_at": "2026-10-26T13:10:00Z", "info_cutoff_at": CUT.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "alternatives": alts}


def _alt(sym="ETHUSDT", side="long", mean_r=0.3, n=500):
    return {"action": "propose_entry", "chosen": False, "symbol": sym, "side": side, "level": 100.0,
            "source": "base_rate", "n": n, "mean_r": mean_r, "sd_r": 1.0}


def _packet(mean_r=0.3, h=4, sym="ETHUSDT", side="long"):
    return {"history": {"rows": [{"symbol": sym, "timeframe": "1h", "side": side, "horizon_bars": h, "n": 500, "mean_r": mean_r}]}}


def test_pick_is_the_packets_best_positive_ev_alternative_else_flat():
    d = _decision([{"action": "no_trade", "chosen": True, "mean_r": 0.0}, _alt(mean_r=0.3), _alt(sym="SOLUSDT", mean_r=0.1)])
    pk = dout.baseline_pick(d, _packet(0.3))
    assert (pk["symbol"], pk["side"], pk["horizon_bars"], pk["timeframe"]) == ("ETHUSDT", "long", 4, "1h")
    assert dout.baseline_pick(_decision([_alt(mean_r=-0.2)]), _packet(-0.2)) is None          # nothing positive: flat
    assert dout.baseline_pick(_decision([_alt(mean_r=0.9, n=40)]), _packet(0.9)) is None      # below the n floor: not a pick


def test_pick_that_cannot_be_tied_to_a_history_row_is_an_error_not_a_zero():
    import pytest
    with pytest.raises(ValueError):
        dout.baseline_pick(_decision([_alt(mean_r=0.3)]), {"history": {"rows": []}})


def test_replay_is_the_base_rate_quantity_and_waits_for_the_forward_close():
    bars = _bars()
    pick = {"symbol": "ETHUSDT", "side": "long", "timeframe": "1h", "horizon_bars": 4, "base_rate_mean_r": 0.3}
    now = CUT + timedelta(hours=30)
    res = dout.baseline_replay(pick, CUT, bars, now)
    assert res["kind"] == "replayed" and res["bars_held"] == 4 and res["close_reason"] == "baseline_h4"
    assert res["net_r"] > 0                                   # an up-drift pays a long
    short = dout.baseline_replay({**pick, "side": "short"}, CUT, bars, now)
    assert short["net_r"] < 0 and short["net_r"] < res["net_r"]
    assert dout.baseline_replay(pick, CUT, bars, CUT + timedelta(hours=2)) is None   # close[t+h] not closed yet


def test_run_baseline_appends_valid_replayed_rows_and_never_edits_the_old_row(tmp_path):
    d1 = _decision([_alt(mean_r=0.3)])
    d2 = _decision([_alt(mean_r=-0.2)], did="DD-20261026T1300Z-scan-1h-2")
    decisions, outcomes, packets = tmp_path / "decisions.jsonl", tmp_path / "outcomes.jsonl", tmp_path / "packets"
    packets.mkdir()
    (packets / "DP-20261026T1300Z-scan-1h.json").write_text(json.dumps(_packet(0.3)))
    decisions.write_text("".join(json.dumps(d) + "\n" for d in (d1, d2)))
    old = [dout.outcome_row(d, {"kind": "not_computable", "reason": dout.NO_TRADE_REASON}, CUT + timedelta(hours=1), None)
           for d in (d1, d2)]
    outcomes.write_text("".join(json.dumps(r) + "\n" for r in old))
    before = outcomes.read_text()
    now = CUT + timedelta(days=3)
    res = dout.run_baseline(decisions, outcomes, packets, lambda s, tf: _bars(), now)
    assert res["state"] == "ok" and res["written"] == 2 and res["by_kind"] == {"replayed": 2}
    assert outcomes.read_text().startswith(before)             # append-only
    rows = [json.loads(line) for line in outcomes.read_text().splitlines()][2:]
    assert {r["outcome_id"][-3:] for r in rows} == {"-bl"}
    flat = next(r for r in rows if r["decision_id"].endswith("-2"))
    assert flat["net_r"] == 0.0 and flat["close_reason"] == "baseline_flat" and flat["net_of_full_cost_stack"] is True
    schema = json.loads(cdr.DECISION_SCHEMA.read_text())
    dmap = {d["decision_id"]: {**d, "order_package_id": None} for d in (d1, d2)}
    for r in rows:   # the guard's own verdict on what this script wrote, not a hand-written expectation
        assert cdr.outcome_problems(r, schema, dmap) == []
    again = dout.run_baseline(decisions, outcomes, packets, lambda s, tf: _bars(), now)
    assert again["written"] == 0                               # idempotent: a replayed row now exists

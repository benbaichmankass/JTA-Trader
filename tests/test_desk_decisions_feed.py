"""DESK-DECISIONS-CONSOLE-DIGEST (operator 2026-12-03 ~18:10Z: "let's do a console page and a daily digest")."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from src.runtime import desk_decisions_feed as F

ROW = {"decision_id": "DD-20261203T1730Z-scan-15m-TLT-liquidity_sweep-1", "packet_id": "DP-20261203T1730Z-scan-15m-TLT-liquidity_sweep",
       "packet_kind": "scan", "role": "entry_generation", "judged_at": "2026-12-03T17:35:22Z", "trigger_event": "liquidity_sweep",
       "action": "no_trade", "proposal": None, "confidence": "suggestive", "basis": "ev_positive",
       "rationale": "us_etf liquidity sweep DOWN on TLT 15m. Every history row is negative net of the full cost stack. No trade.",
       "alternatives": [{"action": "no_trade", "chosen": True, "symbol": None, "side": None, "source": "base_rate", "n": 984, "mean_r": 0.0},
                        {"action": "propose_entry", "chosen": False, "symbol": "TLT", "side": "long", "source": "base_rate", "n": 984, "mean_r": -0.424407},
                        {"action": "propose_entry", "chosen": False, "symbol": "TLT", "side": "short", "source": "base_rate", "n": 960, "mean_r": -0.20159}]}
PACKET = {"meta": {"trigger": {"kind": "liquidity_sweep", "symbol": "TLT", "bar": "2026-12-03T17:30Z", "detail": {"area": "us_etf"}}}}


def test_a_no_trade_row_carries_symbol_best_alternative_reason_and_packet_link():
    r = F.feed_row(ROW, PACKET, verdict="not_dispatchable", detail="label_source_shadow", seen_at="2026-12-03T17:35:59+00:00")
    assert (r["action"], r["symbol"], r["area"], r["side"]) == ("no_trade", "TLT", "us_etf", None)
    assert r["best_alt"] == {"action": "propose_entry", "symbol": "TLT", "side": "short", "mean_r": -0.2016, "n": 960, "source": "base_rate"}
    assert r["chosen_mean_r"] == 0.0 and r["reason"].startswith("us_etf liquidity sweep") and r["verdict"] == "not_dispatchable"
    assert r["packet_path"] == "comms/desk/packets/DP-20261203T1730Z-scan-15m-TLT-liquidity_sweep.json" and r["packet_branch"] == "desk/decisions"


def test_symbol_falls_back_to_the_decision_id_and_no_alternatives_is_none_not_zero():
    bare = {k: v for k, v in ROW.items() if k != "alternatives"}
    r = F.feed_row(bare, None, verdict="could_not_look", detail="packet unreadable", seen_at="x")
    assert r["symbol"] == "TLT" and r["best_alt"] is None and r["area"] is None
    assert F.best_alternative({"alternatives": [{"chosen": True, "mean_r": 1.0}, {"chosen": False, "mean_r": None}]}) is None


def test_a_proposal_names_its_symbol_and_side_and_long_reasons_are_capped():
    row = dict(ROW, action="propose_entry", proposal={"symbol": "SLV", "side": "long"}, rationale="x" * 900)
    r = F.feed_row(row, PACKET, verdict="accepted", detail=None, seen_at="x")
    assert (r["symbol"], r["side"]) == ("SLV", "long") and len(r["reason"]) == F.REASON_MAX + 1 and r["reason"].endswith("…")


def test_macro_rows():
    brief = {"brief_id": "DMB-20261203T1258Z", "judged_at": "2026-12-03T12:58:00Z", "packet_path": "comms/desk/macro/packets/x.json"}
    trade = {"proposal": {"symbol": "BTCUSDT", "side": "long", "expected_r_net": 0.31, "thesis": "level 50500 bounce"}, "confidence": "med"}
    m = F.macro_feed_row(brief, trade, 0, decision_id="DMB-20261203T1258Z/T1", verdict="accepted", detail=None, seen_at="x")
    assert (m["packet_kind"], m["area"], m["symbol"], m["side"], m["chosen_mean_r"], m["reason"]) == ("macro", "macro", "BTCUSDT", "long", 0.31, "level 50500 bounce")
    n = F.macro_no_trade_row(dict(brief, no_trade_reason="no edge net of costs"), seen_at="x")
    assert n["action"] == "no_trade" and n["decision_id"] == "DMB-20261203T1258Z#no_trade" and n["reason"] == "no edge net of costs"


def test_append_is_once_per_decision_and_read_states_are_explicit(tmp_path):
    p = tmp_path / "f.jsonl"
    assert F.read_feed(path=p)["read_state"] == "empty"
    e = F.feed_row(ROW, PACKET, verdict="v", detail=None, seen_at="2026-12-03T17:35:59+00:00")
    assert F.append_feed(e, p) is True and F.append_feed(e, p) is False                       # the same decision_id is not written twice
    e2 = dict(e, decision_id="DD-2", judged_at="2026-12-03T18:00:00Z")
    assert F.append_feed(e2, p) is True
    got = F.read_feed(path=p)
    assert got["read_state"] == "read" and got["total"] == 2 and [r["decision_id"] for r in got["rows"]][0] == "DD-2"      # newest first
    assert len(F.read_feed(path=p, since="2026-12-03T17:50:00Z")["rows"]) == 1
    p.write_text(p.read_text() + "{not json\n")
    assert F.read_feed(path=p)["unparseable_lines"] == 1 and F.read_feed(path=p)["total"] == 2
    assert F.append_feed(e, tmp_path / "no" / "such" / "\0bad") is False                         # never raises


def test_daily_digest_line_counts_and_top_near_miss():
    rows = [dict(F.feed_row(ROW, PACKET, verdict="v", detail=None, seen_at="x")),
            dict(F.feed_row(dict(ROW, decision_id="DD-B", alternatives=[{"chosen": True, "mean_r": 0}, {"chosen": False, "action": "propose_entry", "side": "short", "mean_r": 0.42, "n": 977}]),
                            {"meta": {"trigger": {"symbol": "SLV", "detail": {"area": "commodities_energy"}}}}, verdict="v", detail=None, seen_at="x")),
            dict(F.feed_row(dict(ROW, decision_id="DD-C", action="propose_entry", proposal={"symbol": "SLV", "side": "long"}), PACKET, verdict="accepted", detail=None, seen_at="x"))]
    line = F.daily_digest_line(rows, "2026-12-03")
    assert "3 decisions" in line and "2 no_trade" in line and "1 propose_entry" in line and "us_etf 2" in line and "commodities_energy 1" in line
    assert "Top near-miss: SLV short +0.42R net (n 977)" in line and "\n" not in line
    assert "no decisions recorded" in F.daily_digest_line(rows, "2026-12-04")                    # said as such, never a silent zero


def test_daily_digest_sends_once_per_day_and_a_missed_day_goes_late(tmp_path):
    feed, st, sent = tmp_path / "f.jsonl", tmp_path / "s.json", []
    F.append_feed(F.feed_row(ROW, PACKET, verdict="v", detail=None, seen_at="x"), feed)
    send = lambda m: sent.append(m) or True                                                      # noqa: E731
    d = lambda h, day=3: datetime(2026, 12, day, h, 5, tzinfo=timezone.utc)                      # noqa: E731
    assert F.run_daily_digest(d(12), feed=feed, state_path=st, send=send)["reason"] == "not_due"     # fresh state, before the hour: nothing owed
    r = F.run_daily_digest(d(21), feed=feed, state_path=st, send=send)
    assert r["sent"] is True and r["day"] == "2026-12-03" and len(sent) == 1 and "1 decisions" in sent[0]
    assert F.run_daily_digest(d(22), feed=feed, state_path=st, send=send)["reason"] == "already_sent" and len(sent) == 1
    late = F.run_daily_digest(d(3, 5), feed=feed, state_path=st, send=send)                      # 12-05 03:05Z: 12-04 was never sent -> sent once, late
    assert late["sent"] is True and late["day"] == "2026-12-04" and len(sent) == 2 and "no decisions recorded" in sent[1]
    assert json.loads(st.read_text())["last_sent_day"] == "2026-12-04"
    bad = F.run_daily_digest(d(21, 6), feed=feed, state_path=st, send=lambda m: False)
    assert bad["sent"] is False and json.loads(st.read_text())["last_sent_day"] == "2026-12-04"     # a failed send is retried, not marked sent


def test_router_serves_the_feed(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.web.api.routers import desk_decisions as R
    p = tmp_path / "f.jsonl"
    F.append_feed(F.feed_row(ROW, PACKET, verdict="v", detail=None, seen_at="x"), p)
    monkeypatch.setattr(F, "feed_path", lambda: p)
    app = FastAPI()
    app.include_router(R.router)
    j = TestClient(app).get("/api/bot/desk/decisions?limit=5").json()
    assert j["read_state"] == "read" and j["rows"][0]["symbol"] == "TLT" and j["counts"]["by_action"] == {"no_trade": 1}
    monkeypatch.setattr(F, "feed_path", lambda: tmp_path / "missing.jsonl")
    assert TestClient(app).get("/api/bot/desk/decisions").json()["read_state"] == "empty"

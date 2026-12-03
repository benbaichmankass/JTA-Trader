"""DESK-DECISIONS-CONSOLE-DIGEST backfill: the one-shot loads history into the feed with backfilled:true, joins the intake verdict, never invents one, is idempotent."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ddb", REPO / "scripts/ops/desk_decisions_backfill.py")
B = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(B)

ROW = {"decision_id": "DD-20261203T1730Z-scan-15m-TLT-liquidity_sweep-1", "packet_id": "DP-1", "packet_kind": "scan", "role": "entry_generation",
       "judged_at": "2026-12-03T17:35:22Z", "action": "no_trade", "rationale": "no edge",
       "alternatives": [{"action": "no_trade", "chosen": True, "mean_r": 0.0},
                        {"action": "propose_entry", "chosen": False, "symbol": "TLT", "side": "short", "mean_r": -0.2, "n": 9}]}
PKT = {"meta": {"trigger": {"symbol": "TLT", "detail": {"area": "us_etf"}}}}
BRIEF_T = {"brief_id": "DMB-1", "judged_at": "2026-12-03T12:58:00Z", "packet_path": "p.json", "trades": [{"proposal": {"symbol": "BTCUSDT", "side": "long", "expected_r_net": 0.3, "thesis": "t"}}]}
BRIEF_N = {"brief_id": "DMB-2", "judged_at": "2026-12-03T13:00:00Z", "packet_path": "q.json", "trades": [], "no_trade_reason": "no edge"}


def _wire(monkeypatch):
    def fake_git(*a, **k):
        if a[0] == "show" and a[1].endswith("decisions.jsonl"):
            return 0, json.dumps(ROW) + "\n" + json.dumps(ROW) + "\n"      # the same decision_id twice: added once
        if a[0] == "show" and "packets/DP-1.json" in a[1]:
            return 0, json.dumps(PKT)
        return 1, "absent"
    monkeypatch.setattr(B.di, "_git", fake_git)
    monkeypatch.setattr(B.di, "macro_briefs", lambda root=None: [BRIEF_T, BRIEF_N])


def test_build_adds_scan_and_macro_rows_flagged_backfilled_and_joins_verdicts(monkeypatch):
    _wire(monkeypatch)
    v = {ROW["decision_id"]: {"verdict": "not_dispatchable", "detail": "label_source_shadow"}}
    rows = B.build("ref", True, v, set())
    ids = [r["decision_id"] for r in rows]
    assert ids == [ROW["decision_id"], "DMB-1/T1", "DMB-2#no_trade"] and all(r["backfilled"] is True for r in rows)
    scan = rows[0]
    assert (scan["symbol"], scan["area"], scan["verdict"], scan["seen_at"]) == ("TLT", "us_etf", "not_dispatchable", ROW["judged_at"])
    assert scan["best_alt"]["mean_r"] == -0.2 and rows[1]["verdict"] is None and rows[1]["symbol"] == "BTCUSDT"      # no recorded verdict -> null, not invented


def test_idempotent_and_skips_existing(monkeypatch, tmp_path):
    _wire(monkeypatch)
    assert B.build("ref", True, {}, {ROW["decision_id"], "DMB-1/T1"}) == [r for r in B.build("ref", True, {}, set()) if r["decision_id"] == "DMB-2#no_trade"]
    feed = tmp_path / "f.jsonl"
    monkeypatch.setattr(B.dfeed, "feed_path", lambda: feed)
    monkeypatch.setattr(B.di, "log_dir", lambda: tmp_path)
    assert B.main(["--ref", "ref"]) == 0
    first = feed.read_text()
    assert len(first.splitlines()) == 3
    assert B.main(["--ref", "ref"]) == 0 and feed.read_text() == first                       # a re-run adds nothing
    assert B.main(["--ref", "ref", "--dry-run"]) == 0


def test_intake_verdicts_reads_the_last_line_and_ignores_book_suffixed_ids(tmp_path):
    p = tmp_path / "intake.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in [
        {"decision_id": "D1", "verdict": "retrying"}, {"decision_id": "D1", "verdict": "dispatched", "detail": "ok"},
        {"decision_id": "D1#real_money", "verdict": "held_for_operator"}]) + "\nnot json\n")
    assert B.intake_verdicts(p) == {"D1": {"verdict": "dispatched", "detail": "ok"}}
    assert B.intake_verdicts(tmp_path / "missing.jsonl") == {}

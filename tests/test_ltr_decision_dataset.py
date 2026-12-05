"""ltr_decision_v1: one row per review, LEFT joins with explicit nulls and read_state, validation."""
from __future__ import annotations

import json
from pathlib import Path

from scripts.ops import ltr_decision_dataset as d


def _w(p: Path, rows):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))


def _repo(tmp: Path) -> Path:
    _w(tmp / "comms/live_review/reviews.jsonl", [
        {"review_id": "R1", "order_package_id": "p1", "leg": "L", "features_at_review": {"peak_r": 1.0, "open_r": 0.5},
         "options": [{"action": "hold"}, {"action": "close"}], "recommendation": {"action": "hold"}, "applied": False, "disposition": {"route": "recommended"}},
        {"review_id": "R2", "order_package_id": "p2", "leg": "L", "features_at_review": {}, "recommendation": {}}])
    _w(tmp / "comms/live_review/outcomes.jsonl", [
        {"review_id": "R1", "computed_at": "2026-01-01", "net_r": 1.0, "pnl_provenance": "estimated"},
        {"review_id": "R1", "computed_at": "2026-01-02", "net_r": 2.0, "pnl_provenance": "measured"},
        {"review_id": "GONE", "computed_at": "2026-01-02", "net_r": 9.0}])
    _w(tmp / "comms/live_review/option_pricing.jsonl", [
        {"review_id": "R1", "option_class": "hold", "option_state": "priced", "delta_r": 0.0},
        {"review_id": "R1", "option_class": "close", "option_state": "could_not_price", "reason": "replay_mismatch"}])
    _w(tmp / "comms/research/am_close_now_labels/labels.jsonl", [{"review_id": "R1", "price_state": "could_not_price"}])
    return tmp


def test_one_row_per_review_latest_outcome_wins(tmp_path):
    rows, src = d.build(_repo(tmp_path))
    assert [r["review_id"] for r in rows] == ["R1", "R2"]
    r1, r2 = rows
    assert r1["outcome"]["net_r"] == 2.0 and r1["read_state"]["outcome"] == "present"
    assert r1["pricing_priced"] == 1 and r1["pricing_could_not"] == 1
    assert r1["menu_actions"] == ["close", "hold"] and r1["read_state"]["menu"] == "present"


def test_missing_parts_are_explicit_null_with_read_state(tmp_path):
    _, r2 = d.build(_repo(tmp_path))[0]
    assert r2["outcome"] is None and r2["pricing"] is None and r2["close_now_label"] is None and r2["menu_n"] is None
    assert r2["read_state"] == {"menu": "absent", "peak_r": "absent", "applied": "never_populated", "outcome": "absent",
                                "pricing": "absent", "close_now_label": "absent"}
    assert r2["features"]["peak_r"] is None  # null, never 0


def test_validate_counts_unjoined_and_ok(tmp_path):
    rows, src = d.build(_repo(tmp_path))
    v = d.validate(rows, src)
    assert v["ok"] and v["rows"] == 2 and v["unjoined"]["outcomes"] == 1


def test_main_writes_files_and_never_halts(tmp_path):
    out = tmp_path / "o"
    assert d.main(["--repo-dir", str(_repo(tmp_path / "r")), "--out", str(out)]) == 0
    assert len((out / "ltr_decision_v1.jsonl").read_text().splitlines()) == 2
    assert json.loads((out / "ltr_decision_v1.summary.json").read_text())["ok"] is True

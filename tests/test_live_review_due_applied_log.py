"""LTR-CLI-APPLY-ROW-WRITEBACK: a live_review_apply.py CLI apply writes its record only to the VM's applied.jsonl, never to a row on
live-review/rows, so the due index never saw it, the package's judgement_cadence slot stayed open and the next LTR wake re-asked for a review of a
package touched minutes earlier (MEASURED 2026-12-03 22:05Z by DESK-OPS-W49: jobs OPS-20261203T212940Z-exec-aa7422 and OPS-20261203T214926Z-exec-400a4e,
tightens on bybit_2 ETH/ADA/BTC/SOL, then 22:04Z wakes for BTC/ETH/ADA/XRP). The due index now ALSO reads the applied log (read only): an APPLIED record
counts as that package's last review time, like any review row; a review row for the same review_id wins (never double-counted)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from src.runtime import live_review_due as lrd

NOW = datetime(2026, 12, 3, 22, 4, tzinfo=timezone.utc)


def rec(rid, pkg, at, applied=True, **kw):
    r = {"at": at.isoformat(), "review_id": rid, "order_package_id": pkg, "applied": applied, "action": "tighten_sl",
         "disposition": {"route": "auto_applied" if applied else "recommended", "applied_at": at.isoformat() if applied else None}, "flags": []}
    r.update(kw)
    return r


def _log(tmp_path, *recs, junk=()):
    p = tmp_path / "applied.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in recs) + "".join(j + "\n" for j in junk))
    return str(p)


def test_an_applied_record_becomes_a_review_row_for_the_due_index(tmp_path):
    p = _log(tmp_path, rec("LR-1", "pkg-eth", NOW - timedelta(minutes=35)), junk=("not json", ""))
    got = lrd.read_applied_rows(p)
    assert got["state"] == "read" and got["bad_lines"] == 1 and len(got["rows"]) == 1
    r = got["rows"][0]
    assert r["review_id"] == "LR-1" and r["order_package_id"] == "pkg-eth" and r["reviewed_at"] == (NOW - timedelta(minutes=35)).isoformat()
    assert r["source"] == "applied_log" and r["trigger"]["event"] == "cli_apply"


def test_only_APPLIED_records_count_a_recommended_or_refused_run_is_not_a_review_done(tmp_path):
    p = _log(tmp_path, rec("LR-1", "p1", NOW - timedelta(minutes=5), applied=False), rec("LR-2", "p2", NOW - timedelta(minutes=5)),
             {"at": NOW.isoformat(), "order_package_id": "p3"},                       # no review_id
             {"at": NOW.isoformat(), "review_id": "LR-4", "applied": True})           # no package
    assert [r["review_id"] for r in lrd.read_applied_rows(p)["rows"]] == ["LR-2"]


def test_absent_and_unreadable_are_stated_never_read_as_no_applies(tmp_path):
    assert lrd.read_applied_rows(str(tmp_path / "nope.jsonl")) == {"state": "absent", "rows": [], "bad_lines": 0}
    d = tmp_path / "dir.jsonl"
    d.mkdir()
    assert lrd.read_applied_rows(str(d))["state"] == "could_not_look"


def test_only_the_tail_of_a_long_log_is_read(tmp_path):
    p = _log(tmp_path, *[rec(f"LR-{i}", "pkg", NOW - timedelta(days=9, minutes=i)) for i in range(50)])
    assert len(lrd.read_applied_rows(p, tail=10)["rows"]) == 10


def test_merged_read_adds_applied_rows_deduped_by_review_id_and_survives_a_failed_read(tmp_path):
    main = tmp_path / "main.jsonl"
    main.write_text(json.dumps({"review_id": "LR-1", "order_package_id": "p", "reviewed_at": NOW.isoformat()}) + "\n")
    ap = lambda: {"state": "read", "rows": [{"review_id": "LR-1", "order_package_id": "p"}, {"review_id": "LR-2", "order_package_id": "p"}]}  # noqa: E731
    none = lambda: {"state": "absent", "rows": []}  # noqa: E731
    rv = lrd.read_reviews_merged(str(main), none, none, ap)
    assert [r["review_id"] for r in rv["rows"]] == ["LR-1", "LR-2"] and rv["applied_added"] == 1 and rv["applied_state"] == "read"
    bad = lambda: {"state": "could_not_look", "rows": [], "reason": "x"}  # noqa: E731
    rv2 = lrd.read_reviews_merged(str(main), none, none, bad)
    assert [r["review_id"] for r in rv2["rows"]] == ["LR-1"] and rv2["applied_state"] == "could_not_look" and rv2["applied_added"] == 0
    rv3 = lrd.read_reviews_merged(str(main), none, none)                       # callers that pass no reader (packet, attention_watch) are unchanged
    assert rv3["applied_added"] == 0 and rv3["applied_state"] == "not_requested"


def test_THE_DONE_CONDITION_an_apply_resets_the_judgement_cadence_for_that_package(tmp_path):
    """Without the applied row the slot is open (a wake would re-ask); with it the package is not due again until the NEXT 4h slot."""
    cfg = lrd.load_config()
    tf = 3600
    slot = lrd.bar_start(NOW, 4 * 3600)
    apply_at = max(slot, NOW - timedelta(minutes=35)) if slot < NOW - timedelta(minutes=35) else slot + timedelta(minutes=1)
    old = {"review_id": "LR-old", "order_package_id": "pkg-eth", "reviewed_at": (slot - timedelta(hours=5)).isoformat(), "trigger": {"event": "x"}}
    before = lrd._review_index([old])["pkg-eth"]
    assert lrd.judgement_cadence_event(before, cfg, NOW, tf) is not None                 # the measured bug: a re-ask of a package
    applied = lrd.read_applied_rows(_log(tmp_path, rec("LR-cli", "pkg-eth", apply_at)))["rows"]
    after = lrd._review_index([old, *applied])["pkg-eth"]
    assert lrd.judgement_cadence_event(after, cfg, NOW, tf) is None                      # reset by the CLI apply
    nxt = slot + timedelta(hours=4, minutes=1)
    assert lrd.judgement_cadence_event(after, cfg, nxt, tf) is not None                  # due again in the next 4h slot, not before

"""DESK-WAKE-SKIP-ALL-NEGATIVE (operator 2026-12-03: "if we know that the evidence is going to produce no trade, then there's no point in wasting the
capacity. But we do need to make sure that the packets are being filed correctly"): an all-negative packet is landed WITH an automatic no_trade row and
does not wake; any could-not-look part, thin or unpriced history, or a positive row still wakes."""
from __future__ import annotations

import base64
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from scripts.ops import desk_branch
from scripts.ops import desk_intake as di
from src.runtime import desk_auto_skip as A
from src.runtime import desk_event_trigger as det
from src.runtime import desk_packet_wake as dpw

cdr = di.cdr
dw = cdr.desk_write
ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads(cdr.DECISION_SCHEMA.read_text())
NOW = datetime(2026, 10, 27, 10, 30, 5, tzinfo=timezone.utc)


STANDING = ["universe.SOLUSDT.funding: no route", "universe.light_tier: no venue-listing read"]


def _packet(means=(-0.2, -0.05), n=1500, missing=None, read_state="read"):
    p = copy.deepcopy(cdr.GOOD_SCAN)
    rows = [dict(p["history"]["rows"][0], horizon_bars=2 + i, mean_r=m, n=n) for i, m in enumerate(means)]
    p["history"] = dict(p["history"], rows=rows, read_state=read_state)
    p["meta"]["missing_inputs"] = list(STANDING + (missing if missing is not None else []))
    p["features_at_review"] = cdr.project_scan_features(p)
    return p


def test_all_negative_with_no_defect_skips_and_names_the_rows():
    a = A.assess(_packet())
    assert a["skip"] is True and a["reason"] == A.REASON and a["defects"] == [] and a["rows"] == 2 and a["best_mean_r"] == -0.05


def test_any_positive_row_wakes():
    assert A.assess(_packet(means=(-0.2, 0.01)))["skip"] is False


def test_every_could_not_look_part_wakes_so_the_skip_never_hides_a_defect():
    cases = {
        "near signals not read": _packet(missing=["system_book.near_signals: 27 of 272 rostered leg x symbol pairs unread"]),
        "ml missing": _packet(missing=["ml: empty"]),
        "history unread": _packet(read_state="could_not_look"),
        "price read missing": _packet(missing=["universe.ETHUSDT.last_close: no closed 1h candles before the cutoff"]),
        "unpriced row": _packet(means=(-0.2, None)),
        "below the n floor": _packet(n=10),
    }
    for name, p in cases.items():
        a = A.assess(p)
        assert a["skip"] is False and a["defects"], name
    p = _packet()
    p["history"]["net_of_full_cost_stack"] = False
    assert A.assess(p)["skip"] is False
    p = _packet()
    p["system_book"] = {"read_state": "could_not_look", "items": []}
    assert A.assess(p)["skip"] is False and any("system_book" in d for d in A.assess(p)["defects"])
    assert A.assess(_packet(missing=[]))["skip"] is True                                   # standing gaps are not defects


ML_LINE = "ml: served heads are not read by the scan builder yet"


def test_the_standing_ml_gap_does_not_block_the_skip_but_the_reason_says_ml_was_not_read():
    """Manager 12-03c decision 2(a): only that ONE named line is standing; the row's reason must never look as if ML was seen."""
    p = _packet(missing=[ML_LINE])
    a = A.assess(p)
    assert a["skip"] is True and a["ml_not_read"] is True and a["defects"] == []
    ptr = {"packet_id": p["meta"]["packet_id"], "packet_sha": cdr.packet_sha(p)}
    row = A.compile_row(p, ptr, SCHEMA, now=NOW)
    assert "ml not read (standing gap, row DESK-PACKET-ML-SCHEMA)" in row["rationale"] and A.REASON in row["rationale"]
    q = _packet()
    qptr = {"packet_id": q["meta"]["packet_id"], "packet_sha": cdr.packet_sha(q)}
    assert A.assess(q)["ml_not_read"] is False and "ml not read" not in A.compile_row(q, qptr, SCHEMA, now=NOW)["rationale"]
    # any OTHER ml message, or any other defect beside it, still wakes
    assert A.assess(_packet(missing=[ML_LINE, "system_book.near_signals: unread"]))["skip"] is False
    assert A.assess(_packet(missing=["ml: empty"]))["skip"] is False


def test_the_automatic_row_compiles_and_passes_the_records_guard(tmp_path):
    p = _packet()
    ptr = {"packet_id": p["meta"]["packet_id"], "packet_sha": cdr.packet_sha(p), "path": f"comms/desk/packets/{p['meta']['packet_id']}.json"}
    row = A.compile_row(p, ptr, SCHEMA, now=NOW)
    assert (row["label_source"], row["model"], row["action"], row["session"]) == ("auto", "auto", "no_trade", "auto-skip")
    assert row["training"] == {"train_eligible": False, "gate_eligible": False, "exclusion_reasons": ["auto_skip"]}
    assert row["intent_id"] is None and row["disposition"] == {"route": "none", "per_account": []} and A.REASON in row["rationale"]
    pk = tmp_path / "packets"
    pk.mkdir()
    (pk / f"{p['meta']['packet_id']}.json").write_text(json.dumps(p))
    assert cdr.decision_problems(row, SCHEMA, pk) == [] and dw.row_problems(row, p, SCHEMA) == []
    # intake treats an auto row like any record-only row: never dispatched
    verdict, detail, plan = di.classify(row, problems=[], packet=p, gate=None, leg_rostered=True, leg_symbols=None, carrying=[])
    assert verdict == "not_dispatchable" and detail == "label_source_auto" and plan is None


def test_a_forged_training_marker_on_an_auto_row_is_refused_by_the_guard(tmp_path):
    p = _packet()
    ptr = {"packet_id": p["meta"]["packet_id"], "packet_sha": cdr.packet_sha(p)}
    row = A.compile_row(p, ptr, SCHEMA, now=NOW)
    bad = copy.deepcopy(row)
    bad["training"] = {"train_eligible": True, "gate_eligible": True, "exclusion_reasons": []}
    pk = tmp_path / "pk"
    pk.mkdir()
    (pk / f"{p['meta']['packet_id']}.json").write_text(json.dumps(p))
    assert any("training marker" in x for x in cdr.decision_problems(bad, SCHEMA, pk))
    assert any("training marker" in x for x in dw.row_problems(bad, p, SCHEMA))


# ───────────────────────────── commit: the row rides in the packet's own commit ─────────────────────────────
class _GH:
    """A minimal fake of the git data API: one branch, decisions.jsonl content, optional 422 on the first ref update."""

    def __init__(self, decisions="{\"decision_id\":\"DD-0\"}\n", fail_first=False):
        self.decisions, self.fail_first, self.trees, self.blobs, self.updates = decisions, fail_first, [], {}, 0

    def __call__(self, method, url, body, auth):
        b = json.loads(body) if body else None
        if method == "GET" and "/git/ref/heads/" in url:
            return 200, {"object": {"sha": "H1"}}
        if method == "GET" and "/git/commits/" in url:
            return 200, {"tree": {"sha": "T0"}}
        if method == "GET" and "/contents/" in url:
            return 200, {"content": base64.b64encode(self.decisions.encode()).decode()}
        if method == "POST" and url.endswith("/git/blobs"):
            sha = f"B{len(self.blobs)}"
            self.blobs[sha] = base64.b64decode(b["content"]).decode()
            return 201, {"sha": sha}
        if method == "POST" and url.endswith("/git/trees"):
            self.trees.append(b["tree"])
            return 201, {"sha": "T1"}
        if method == "POST" and url.endswith("/git/commits"):
            return 201, {"sha": "C1"}
        if method == "PATCH":
            self.updates += 1
            if self.fail_first and self.updates == 1:
                self.decisions += "{\"decision_id\":\"DD-other\"}\n"        # someone appended first
                return 422, {}
            return 200, {}
        return 404, {}


def _stage(tmp_path, packet):
    st = tmp_path / "stage"
    assert desk_branch.publish(packet, st, det.TRIGGER_POINTER)["state"] == "ok"
    return st


def test_commit_packet_appends_the_row_to_decisions_in_the_same_commit_and_survives_a_moved_branch(tmp_path):
    p = _packet()
    st = _stage(tmp_path, p)
    row = {"decision_id": "DD-auto", "action": "no_trade"}
    gh = _GH(fail_first=True)
    sha, code = dpw.commit_packet(st, p["meta"]["packet_id"], "tok", gh, pointer_path=det.TRIGGER_POINTER, decision_row=row)
    assert sha == "C1" and code is None and gh.updates == 2
    paths = [[e["path"] for e in t] for t in gh.trees]
    assert all(dpw.DECISIONS_PATH in x and len(x) == 3 for x in paths)                      # packet + pointer + decisions.jsonl, every attempt
    final = [v for v in gh.blobs.values() if "DD-auto" in v][-1]
    assert final.splitlines() == ['{"decision_id":"DD-0"}', '{"decision_id":"DD-other"}', json.dumps(row, separators=(", ", ": "))]    # nobody's line lost
    gh2 = _GH()
    dpw.commit_packet(st, p["meta"]["packet_id"], "tok", gh2, pointer_path=det.TRIGGER_POINTER)
    assert all(dpw.DECISIONS_PATH not in [e["path"] for e in t] for t in gh2.trees)       # without a row the commit is unchanged
    assert dpw.commit_packet(st, p["meta"]["packet_id"], "tok", lambda *a: (500, None), pointer_path=det.TRIGGER_POINTER,
                             decision_row=row) == (None, 500)


# ───────────────────────────── the trigger pass ─────────────────────────────
class _Http:
    def __init__(self):
        self.posts = []

    def __call__(self, method, url, body, auth):
        self.posts.append((method, url))
        return 201, {"html_url": "u"}


def _pass(tmp_path, packet, monkeypatch):
    from src.runtime import wake_toggles as wt
    monkeypatch.setenv("RUNTIME_STATE_DIR", str(tmp_path / "_wt_state"))
    monkeypatch.setenv("RUNTIME_LOGS_DIR", str(tmp_path / "_wt_logs"))
    monkeypatch.delenv("WAKE_TOGGLES_REMOTE", raising=False)
    for k in wt.TOGGLES:
        wt.set_toggle(k, True, "test")
    cfg = yaml.safe_load((ROOT / "config/desk_triggers.yaml").read_text())
    for blk in (cfg.get("detectors") or {}).values():
        if isinstance(blk, dict):
            blk.pop("wake", None)
    packet["meta"]["trigger"] = {"kind": "atr_burst", "symbol": "ETHUSDT", "bar": "b", "detail": {}}
    st = _stage(tmp_path, packet)
    seen, http, logs = [], _Http(), tmp_path / "logs"
    t0 = int(NOW.timestamp()) - 300 * 80
    bars, c = [], 100.0
    for i in range(80):
        o, c = c, c
        bars.append({"time": t0 + 300 * i, "open": o, "high": o + 0.5, "low": o - 0.5, "close": c})
    bars[-1] = dict(bars[-1], open=100.0, high=104.0, low=99.8, close=103.9)

    def commit(stage, pid, auth, http_, pointer_path=None, decision_row=None):
        seen.append(decision_row)
        return "c" * 40, None

    res = det.run_once(cfg=cfg_for(cfg), now_fn=lambda: NOW, bars_fn=lambda s, tf, n: {"AVAXUSDT": bars}, auth_fn=lambda: "tok",
                       fetch=lambda url, auth: (404, None), http=http, pr_fn=lambda: 7, build_fn=lambda f, cfg_, text: (st, None),
                       commit_fn=commit, calendar_fn=None, logs=logs, receipt=tmp_path / "r.json")
    labels = [json.loads(x) for x in (logs / "trigger_labels.jsonl").read_text().splitlines()]
    return res, labels, seen, http


def cfg_for(cfg):
    return cfg


def test_an_all_negative_trigger_packet_is_landed_with_its_row_and_no_marker_and_is_counted(tmp_path, monkeypatch):
    res, labels, seen, http = _pass(tmp_path, _packet(), monkeypatch)
    assert res["state"] == "auto_skipped" and res["auto_skips_today"] == 1 and http.posts == []                # no wake marker
    assert len(seen) == 1 and seen[0]["label_source"] == "auto" and seen[0]["decision_id"] == res["decision_id"]
    lab = next(x for x in labels if x["disposition"] == "auto_skipped")
    assert lab["reason"] == A.REASON and lab["rows"] == 2 and lab["packet_id"] == res["packet_id"]
    assert res["cost"]["wakes_today"] == 0                                                                    # a skip spends no wake


def test_a_packet_with_a_could_not_look_part_or_a_positive_row_still_wakes(tmp_path, monkeypatch):
    for k, pkt in enumerate((_packet(missing=["system_book.near_signals: unread"]), _packet(means=(-0.2, 0.3)))):
        sub = tmp_path / f"c{k}"
        sub.mkdir()
        res, labels, seen, http = _pass(sub, pkt, monkeypatch)
        assert res["state"] == "posted" and seen == [None] and len(http.posts) == 1


def test_a_failed_compile_wakes_not_skips(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "compile_row", lambda *a, **k: (_ for _ in ()).throw(ValueError("refused")))
    res, labels, seen, http = _pass(tmp_path, _packet(), monkeypatch)
    assert res["state"] == "posted" and seen == [None]


# ───────────────────── DESK-WAKE-THRESHOLD: the trigger-scoped wake score ─────────────────────
def _trig_packet(own=(-0.3, -0.1), other=0.8, near_gap=True):
    """A 15m ETHUSDT trigger packet: own-symbol 15m rows `own`, plus a positive 4h drift row on ETHUSDT and a positive 15m row on another symbol."""
    p = _packet(means=own)
    p["meta"]["packet_id"] = "DP-20261026T0900Z-scan-15m-ETHUSDT-atr_burst"
    p["meta"]["trigger"] = {"kind": "atr_burst", "symbol": "ETHUSDT", "bar": "b", "detail": {}}
    for r in p["history"]["rows"]:
        r["timeframe"] = "15m"
    base = p["history"]["rows"][0]
    p["history"]["rows"] += [dict(base, timeframe="4h", mean_r=other), dict(base, symbol="SOLUSDT", mean_r=other)]
    if near_gap:
        p["meta"]["missing_inputs"].append("system_book.near_signals: 27 of 272 unread")
    p["features_at_review"] = cdr.project_scan_features(p)
    return p


def test_the_plain_rule_wakes_on_a_drift_row_but_the_trigger_score_does_not():
    p = _trig_packet()
    assert A.assess(p)["skip"] is False                       # a positive 4h / other-symbol row keeps the all-rows rule awake
    a = A.assess_trigger(p)
    assert a["skip"] is True and a["rows"] == 2 and a["best_mean_r"] == -0.1 and a["reason"] == A.TRIGGER_REASON


def test_a_net_positive_own_row_or_a_real_defect_still_wakes():
    assert A.assess_trigger(_trig_packet(own=(-0.3, 0.05)))["skip"] is False
    assert A.assess_trigger(_trig_packet(), theta=-0.2)["skip"] is False                  # theta is the declared bar, not a hidden constant
    p = _trig_packet()
    p["meta"]["missing_inputs"].append("history.15m.ETHUSDT: not read")
    assert A.assess_trigger(p)["skip"] is False                                           # a gap on its own rows is a defect
    p = _trig_packet()
    del p["meta"]["trigger"]
    assert A.assess_trigger(p)["skip"] is False                                           # no trigger scope: doubt wakes


def test_canary_is_deterministic_and_about_one_in_n():
    hits = sum(A.canary(f"ETHUSDT|atr_burst|{i}", 20) for i in range(4000))
    assert 130 < hits < 270 and A.canary("k", 20) == A.canary("k", 20) and not A.canary("k", 0)


def test_the_scored_pass_skips_below_threshold_off_by_default_and_the_canary_wakes(tmp_path, monkeypatch):
    global cfg_for
    old = cfg_for
    try:
        def cfg_for(c):
            return dict(c, wake_score={"enabled": True, "theta_net_r": 0.0, "canary_every": 0})
        res, labels, seen, http = _pass(tmp_path / "on", _trig_packet(), monkeypatch)
        assert res["state"] == "auto_skipped" and http.posts == [] and seen[0]["label_source"] == "auto"
        assert next(x for x in labels if x["disposition"] == "auto_skipped")["reason"] == A.TRIGGER_REASON
        def cfg_for(c):
            return dict(c, wake_score={"enabled": True, "canary_every": 1})
        res, labels, seen, http = _pass(tmp_path / "canary", _trig_packet(), monkeypatch)
        assert res["state"] == "posted" and next(x for x in labels if x["disposition"] == "posted")["wake_score_canary"] is True
        cfg_for = old
        res, labels, seen, http = _pass(tmp_path / "off", _trig_packet(), monkeypatch)                     # no wake_score block: unchanged
        assert res["state"] == "posted"
    finally:
        cfg_for = old


# DESK-SCAN-ROWS-OVERLAP-EFFECTIVE-N: a positive mean inside the overlap noise (low t_eff) does not keep the desk awake once min_t is set.
def _with_t(means, ts):
    p = _packet(means=means)
    for r, t in zip(p["history"]["rows"], ts):
        r["t_eff"] = t
        r["n_eff"] = 40
    return p


def test_without_min_t_the_rule_is_unchanged_a_positive_row_still_wakes():
    assert A.assess(_with_t((-0.2, 0.3), (None, 0.4)))["skip"] is False


def test_a_positive_row_with_low_t_eff_is_noise_and_skips_when_min_t_is_set():
    p = _with_t((-0.2, 0.3), (-1.0, 0.4))
    assert A.assess(p, min_t=2.0)["skip"] is True


def test_a_positive_row_with_high_t_eff_still_wakes():
    assert A.assess(_with_t((-0.2, 0.3), (-1.0, 2.5)), min_t=2.0)["skip"] is False


def test_an_unreadable_t_eff_on_a_positive_row_wakes_doubt_wakes():
    p = _with_t((-0.2, 0.3), (-1.0, None))
    assert A.assess(p, min_t=2.0)["skip"] is False


def test_keeper_boundary_and_theta():
    assert A.keeper({"mean_r": 0.1, "t_eff": 2.0}, 0.0, 2.0) is True
    assert A.keeper({"mean_r": 0.1, "t_eff": 1.99}, 0.0, 2.0) is False
    assert A.keeper({"mean_r": 0.05}, 0.1, None) is False
    assert A.keeper({"mean_r": None}, 0.0, 2.0) is True


def test_min_t_from_config_reads_wake_score_or_none(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "ROOT", tmp_path)
    (tmp_path / "config").mkdir()
    assert A.min_t_from_config() is None
    (tmp_path / "config" / "desk_triggers.yaml").write_text("wake_score:\n  min_t_eff: 2.5\n")
    assert A.min_t_from_config() == 2.5

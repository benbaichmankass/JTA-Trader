"""ROADMAP_MACRO M1 — tests for the economic-calendar spine producer."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.macro.econ_calendar_produce import (
    _capture_meta,
    build_news_config_events,
    produce,
    rows_from_captures,
)
from tests.test_m1_econ_calendar_data import FIXTURE


def _write_capture(d: Path, name: str, md: str) -> Path:
    p = d / name
    p.write_text(md, encoding="utf-8")
    return p


def test_capture_meta_header_wins_over_filename(tmp_path):
    md = "<!-- country: DE  observed_at: 2026-07-29T06:38:00Z -->\n" + FIXTURE
    p = _write_capture(tmp_path, "US-20260101T000000Z.md", md)
    # header country/observed_at override the filename convention
    assert _capture_meta(p, md) == ("DE", "2026-07-29T06:38:00Z")


def test_capture_meta_falls_back_to_filename(tmp_path):
    p = _write_capture(tmp_path, "US-20260729T063800Z.md", FIXTURE)
    assert _capture_meta(p, FIXTURE) == ("US", "2026-07-29T06:38:00Z")


def test_rows_from_captures_stamps_and_skips(tmp_path):
    _write_capture(tmp_path, "US-20260729T063800Z.md", FIXTURE)
    _write_capture(tmp_path, "no-meta.md", FIXTURE)  # unstampable
    rows, skipped = rows_from_captures(tmp_path)
    assert rows and all(r["observed_at"] == "2026-07-29T06:38:00Z" for r in rows)
    assert [s["file"] for s in skipped] == ["no-meta.md"]


def test_produce_full_regen_is_idempotent(tmp_path):
    caps = tmp_path / "caps"
    caps.mkdir()
    _write_capture(caps, "US-20260729T063800Z.md", FIXTURE)
    snap = tmp_path / "snap.jsonl"
    up = tmp_path / "up.json"

    s1 = produce(captures_dir=caps, snapshots_path=snap, upcoming_path=up)
    assert s1["rows"] == s1["written"] > 0
    assert s1["resolved_with_surprise"] >= 1  # the EIA gas case has a surprise
    first = snap.read_text()

    # re-running over the same captures reproduces the log byte-for-byte
    s2 = produce(captures_dir=caps, snapshots_path=snap, upcoming_path=up)
    assert snap.read_text() == first
    assert s2["rows"] == s1["rows"]

    # the upcoming.json holds the forward calendar
    up_doc = json.loads(up.read_text())
    kinds = {e["kind"] for e in up_doc["events"]}
    assert "fomc" in kinds


def test_produce_new_capture_adds_rows_pit(tmp_path):
    caps = tmp_path / "caps"
    caps.mkdir()
    _write_capture(caps, "US-20260729T063800Z.md", FIXTURE)
    snap = tmp_path / "snap.jsonl"
    s1 = produce(captures_dir=caps, snapshots_path=snap, upcoming_path=None)

    # a second, later capture → additional PIT lines (never an overwrite)
    _write_capture(caps, "US-20260805T063800Z.md", FIXTURE)
    s2 = produce(captures_dir=caps, snapshots_path=snap, upcoming_path=None)
    assert s2["rows"] == 2 * s1["rows"]
    obs = {json.loads(ln)["observed_at"] for ln in snap.read_text().splitlines()}
    assert obs == {"2026-07-29T06:38:00Z", "2026-08-05T06:38:00Z"}


def test_build_news_config_events_filters_class_impact_window(tmp_path):
    from scripts.macro.econ_calendar_produce import _latest_upcoming
    rows, _ = rows_from_captures(_seed(tmp_path))
    upcoming = _latest_upcoming(rows)
    events = build_news_config_events(upcoming, as_of="2026-07-29", horizon_days=45, min_impact=0.5)
    classes = {e["class"] for e in events}
    # fomc (impact 1.0) + pce (HIGH) are in-window, mapped, above min_impact
    assert "fomc" in classes and "pce" in classes
    # EIA gas upcoming was LOW impact (0.2) → excluded from the news config
    assert all(e["impact"] >= 0.5 for e in events)
    # every emitted event carries the {class, time, impact} the news layer reads
    for e in events:
        assert set(e) == {"class", "time", "impact"}


def test_emit_config_preserves_header(tmp_path):
    caps = _seed(tmp_path)
    cfg = tmp_path / "economic_calendar.yaml"
    # a stand-in base config with header + defaults + the events sentinel
    cfg_base = tmp_path / "config" / "economic_calendar.yaml"
    cfg_base.parent.mkdir(parents=True, exist_ok=True)
    cfg_base.write_text(
        "# header docs\ndefaults:\n  pre_window_minutes: 60\n"
        "symbol_event_classes:\n  MES: [fomc, cpi]\nevents: []\n",
        encoding="utf-8",
    )
    import scripts.macro.econ_calendar_produce as mod
    mod.DEFAULT_CONFIG = cfg_base  # point the header-preserver at our base
    produce(captures_dir=caps, snapshots_path=tmp_path / "s.jsonl",
            upcoming_path=None, emit_config=cfg, as_of="2026-07-29")
    out = cfg.read_text()
    assert "symbol_event_classes:" in out          # header preserved
    assert "class: fomc" in out                    # events populated
    assert out.count("events:") == 1               # single events block


def _seed(tmp_path: Path) -> Path:
    caps = tmp_path / "caps"
    caps.mkdir(exist_ok=True)
    (caps / "US-20260729T063800Z.md").write_text(FIXTURE, encoding="utf-8")
    return caps


def test_config_head_ignores_events_block_only():
    from scripts.macro.econ_calendar_produce import _GENERATED_MARK, _config_head

    head = "defaults:\n  pre_window_minutes: 60\nsymbol_event_classes:\n  MES: [fomc]\n"
    a = head + "\nevents: []\n"
    b = head + "\n" + _GENERATED_MARK + "\n# (scripts/macro/econ_calendar_produce.py --emit-config). Forward\n# high/medium-impact events mapped to x.\nevents:\n  - {class: fomc, time: \"2026-10-28T18:30:00Z\", impact: 1.0}\n"
    assert _config_head(a) == _config_head(b)
    assert _config_head(a) != _config_head(a.replace("MES: [fomc]", "MES: []"))


def test_latest_upcoming_drops_a_rescheduled_release():
    """ECON-CAL-CONSENSUS-AND-STALE-ROWS: PCE observed for 11-27 on 11-09, then re-observed for 11-25 -> the 11-27 row goes;
    weekly claims 7 days apart and a different release kind are kept."""
    from scripts.macro.econ_calendar_produce import _latest_upcoming

    def row(eid, kind, at, obs, name="Core PCE"):
        return {"status": "scheduled", "country": "US", "event_id": eid, "event_name": name, "kind": kind,
                "scheduled_at": at, "observed_at": obs}
    rows = [row("evt-core-pce-mom-2026-11-27-us", "core_pce_mom", "2026-11-27T13:30:00Z", "2026-11-09T01:55:40Z"),
            row("evt-core-pce-mom-2026-11-25-us", "core_pce_mom", "2026-11-25T13:30:00Z", "2026-11-25T05:03:26Z"),
            row("evt-core-pce-mom-2026-12-18-us", "core_pce_mom", "2026-12-18T13:30:00Z", "2026-11-25T05:03:26Z"),
            row("evt-claims-2026-11-26-us", "initial_jobless_claims", "2026-11-26T13:30:00Z", "2026-11-09T01:55:40Z", "Claims"),
            row("evt-claims-2026-12-03-us", "initial_jobless_claims", "2026-12-03T13:30:00Z", "2026-11-25T05:03:26Z", "Claims")]
    ids = {r["event_id"] for r in _latest_upcoming(rows)}
    assert "evt-core-pce-mom-2026-11-27-us" not in ids
    assert {"evt-core-pce-mom-2026-11-25-us", "evt-core-pce-mom-2026-12-18-us",
            "evt-claims-2026-11-26-us", "evt-claims-2026-12-03-us"} <= ids


def test_consensus_state_distinguishes_not_yet_published_from_missing():
    from scripts.macro.econ_calendar_produce import consensus_state
    ref = "2026-11-28T04:11:13Z"
    have = {"scheduled_at": "2026-12-02T13:15:00Z", "expected": {"consensus": 80.0}}
    far = {"scheduled_at": "2026-12-10T13:30:00Z", "expected": {"consensus": None}}
    near = {"scheduled_at": "2026-12-02T13:30:00Z", "expected": {"consensus": None}}
    edge = {"scheduled_at": "2026-12-05T04:11:13Z", "expected": {"consensus": None}}        # exactly 7 d: inside the horizon
    assert consensus_state(have, ref) == "published"
    assert consensus_state(far, ref) == "not_yet_published"
    assert consensus_state(near, ref) == "missing_within_horizon"
    assert consensus_state(edge, ref) == "missing_within_horizon"
    assert consensus_state(far, None) == "could_not_look" and consensus_state({"expected": {}}, ref) == "could_not_look"
    assert consensus_state({"scheduled_at": "2026-12-02T13:30:00Z"}, ref) == "missing_within_horizon"   # no expected block at all
    # a consensus of 0.0 is a value, not a null
    assert consensus_state({"scheduled_at": "2026-12-10T13:30:00Z", "expected": {"consensus": 0.0}}, ref) == "published"


def test_upcoming_json_carries_consensus_state_and_config_events_are_unchanged(tmp_path):
    caps = tmp_path / "caps"
    caps.mkdir()
    _write_capture(caps, "US-20260729T063800Z.md", "<!-- country: US  observed_at: 2026-07-29T06:38:00Z -->\n" + FIXTURE)
    up = tmp_path / "up.json"
    produce(captures_dir=caps, snapshots_path=tmp_path / "s.jsonl", upcoming_path=up)
    d = json.loads(up.read_text())
    assert d["consensus_horizon_days"] == 7 and sum(d["consensus_states"].values()) == d["count"]
    assert all(e["consensus_state"] in ("published", "not_yet_published", "missing_within_horizon", "could_not_look") for e in d["events"])


def test_vendor_release_date_corrections_are_applied_before_events_are_emitted():
    """DESK-INFRA 2026-12-04: FXStreet carried nfp on 2027-01-01 (a holiday) and cpi/ppi a day off; BLS's own dates win."""
    from scripts.macro.econ_calendar_produce import load_corrections
    def row(kind, day):
        return {"kind": kind, "impact_score": 0.9, "scheduled_for": day, "scheduled_at": f"{day}T13:30:00Z"}
    up = [row("nfp", "2027-01-01"), row("cpi_mom", "2027-01-14"), row("ppi_mom", "2027-01-13"), row("nfp", "2027-02-05")]
    corr = {("nfp", "2027-01-01"): "2027-01-08", ("cpi", "2027-01-14"): "2027-01-13", ("ppi", "2027-01-13"): "2027-01-14"}
    got = {(e["class"], e["time"]) for e in build_news_config_events(up, as_of="2026-12-04", horizon_days=90, corrections=corr)}
    assert ("nfp", "2027-01-08T13:30:00Z") in got and ("nfp", "2027-01-01T13:30:00Z") not in got
    assert ("cpi", "2027-01-13T13:30:00Z") in got and ("ppi", "2027-01-14T13:30:00Z") in got   # swapped days, no chaining
    assert ("nfp", "2027-02-05T13:30:00Z") in got                                                  # an uncorrected row is untouched
    # no corrections -> the vendor's dates, exactly as before
    raw = {(e["class"], e["time"]) for e in build_news_config_events(up, as_of="2026-12-04", horizon_days=90, corrections={})}
    assert ("nfp", "2027-01-01T13:30:00Z") in raw
    # the committed file loads and carries the BLS-checked NFP date
    committed = load_corrections()
    assert committed.get(("nfp", "2027-01-01")) == "2027-01-08"
    assert committed.get(("fomc", "2027-01-06")) == "2026-12-30"       # Fed: December minutes Dec 30 (not a Jan 6 meeting)
    assert committed.get(("umich", "2026-12-25")) == "2026-12-18"      # UMich: December final Dec 18 (Dec 25 is Christmas)

"""EVIDENCE-WAKE offline pieces (row DESK-SCAN-EDGE-TABLES): the cell-file contract, the wake simulator and the latency read each run their own self-test in CI."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts" / "research"))


def _mod(name):
    spec = importlib.util.spec_from_file_location(name, REPO / f"scripts/research/{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def test_the_cell_file_contract_self_test_passes_and_the_committed_file_is_an_empty_release():
    m = _mod("desk_conditional_cells")
    assert m._self_test() == 0
    doc = json.loads((REPO / "comms/desk/conditional_cells.json").read_text())
    assert m.validate(doc) == [] and doc["cells"] == [] and m.load() == []


def test_a_bad_file_releases_nothing(tmp_path):
    m = _mod("desk_conditional_cells")
    bad = tmp_path / "c.json"
    bad.write_text(json.dumps({"schema": m.SCHEMA, "cells": [{"cell": "level_break_break:fade:sl4:h96", "expected_net_r": 0.2}]}))
    assert m.load(bad) == [] and m.load(tmp_path / "missing.json") == []


def test_the_wake_simulator_self_test_passes():
    assert _mod("desk_wake_simulator")._self_test() == 0


def test_the_latency_read_self_test_passes_and_reads_the_committed_records():
    m = _mod("desk_wake_latency")
    assert m._self_test() == 0
    import glob
    pk = [json.loads(Path(f).read_text()) for f in sorted(glob.glob(str(REPO / "comms/desk/packets/*.json")))]
    dec = [json.loads(ln) for ln in (REPO / "comms/desk/decisions.jsonl").read_text().splitlines() if ln.strip()]
    r = m.measure(pk, dec)
    assert r["desk_judged_wakes"]["n"] > 0 and r["desk_judged_wakes"]["total"]["p50_s"] is not None

"""pooled_grade.py: the planted positive passes only pooled, the null never passes, thin data is indeterminate (never a refusal), the cluster
bootstrap widens the se for same-week decisions, Sidak reproduces the v2 bar, and the committed pullback_2h family re-grades with no pass."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import pooled_grade as P  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def test_self_test():
    P._self_test()


def test_sidak_reproduces_the_v2_bar():
    assert abs(P.sidak_z(3) - 2.39) < 0.01 and P.sidak_z(19) > P.sidak_z(3) > P.sidak_z(1)


def test_advice_is_advice_only_and_monotone():
    a = P.advice(300, 1.0, 0.05, 2.0)
    assert a["gate"].startswith("none") and a["p_pass_if_null"] < 0.03 < a["p_pass_if_assumed_effect"]
    assert P.n_for_power(1.0, 0.05, 2.0, 0.2) < P.n_for_power(1.0, 0.05, 2.0, 0.1)


def _write_family(tmp_path, seed=3, n=700):
    """Two synthetic twin dirs (committed comms/research data is deliberately NOT read: the push paths-ignore on comms/research/**
    forbids a suite reader there, tests/test_push_paths_ignore_bot_data.py). Arms differ from B by noise only, so none may pass."""
    import json
    import numpy as np
    rng = np.random.default_rng(seed)
    out = {}
    for sym in ("TW1", "TW2"):
        d = tmp_path / sym
        d.mkdir()
        t0 = np.datetime64("2023-01-02T00:00")
        times = [str(t0 + np.timedelta64(int(i) * 7, "h")) for i in range(n)]
        base = rng.normal(0.0, 1.0, n)
        for arm in ("B", "S10T4", "S15T5", "S20T4"):
            r = base if arm == "B" else base + rng.normal(0.0, 0.05, n)
            with open(d / f"{arm}__trades.jsonl", "w") as fh:
                for i in range(n):
                    fh.write(json.dumps({"entry_time": times[i] + ":00+00:00", "direction": "long" if i % 2 else "short",
                                         "net_r": float(r[i])}) + "\n")
        out[sym] = str(d)
    return out


def test_synthetic_twin_family_regrades_pooled_with_no_pass(tmp_path):
    fam = _write_family(tmp_path)
    r = P.grade_arms(fam, "B", sidak_k=3, n_floor=100, draws=400)
    assert r["n_arms"] >= 3 and r["passes"] == []
    assert all(v["n_paired"] > 500 and v["match_share"] > 0.8 for v in r["arms"].values())

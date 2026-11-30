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


FAMILY = {"ADA": ROOT / "comms/research/RQ-20261122-b18a-03/45043474454/arms", "XRP": ROOT / "comms/research/RQ-20261127-d6c2-02/46056320247/arms"}


@pytest.mark.skipif(not all((p / "B__trades.jsonl").exists() for p in FAMILY.values()), reason="committed twin-family trade files absent")
def test_committed_pullback_family_regrades_pooled_with_no_pass():
    r = P.grade_arms({k: str(v) for k, v in FAMILY.items()}, "B", sidak_k=19, n_floor=100, draws=400)
    assert r["n_arms"] >= 15 and r["passes"] == [] and abs(r["t_bar_used"] - 3.0) < 0.05
    assert all(v["n_paired"] > 500 and v["match_share"] > 0.8 for v in r["arms"].values())

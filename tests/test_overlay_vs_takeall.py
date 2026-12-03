"""overlay_vs_takeall (RQ-20261203-3c7d-01): d = (m_base - 1) x net_R / m_applied per order package; superiority is read on the CUT packages."""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ops"))
import overlay_cusum_join as J  # noqa: E402


def _r(pkg, m, net_R, strategy="trend_donchian_eth_4h", acct="bybit_2"):
    return {"order_package_id": pkg, "multiplier": m, "net_R": net_R, "strategy": strategy, "account": acct}


def test_cut_of_a_loser_is_positive_and_cut_of_a_winner_is_negative():
    out = J.overlay_vs_takeall([_r("a", 0.5, -1.0), _r("b", 0.5, 2.0), _r("c", 1.0, 5.0)], set())
    cut, allp = out["cut_packages"], out["all_packages"]
    assert cut["n"] == 2 and abs(cut["mean_r"] - ((0.5 + -1.0) / 2)) < 1e-9          # d = -0.5 x R: +0.5 (loser cut), -1.0 (winner cut)
    assert allp["n"] == 3 and abs(allp["mean_r"] - ((0.5 - 1.0 + 0.0) / 3)) < 1e-4    # the m = 1 package contributes d = 0


def test_reduce_leg_realised_r_already_carries_the_cut():
    # reduce leg: realised net_R = -0.5 (a -1R trade cut to half); take-all R = -1.0; overlay R = -0.5; d = +0.5
    out = J.overlay_vs_takeall([_r("a", 0.5, -0.5, strategy="xrp4h")], {"xrp4h"})
    assert abs(out["cut_packages"]["mean_r"] - 0.5) < 1e-9


def test_dedupes_one_row_per_package_and_leaves_out_missing_r():
    rows = [_r("a", 0.5, -1.0, acct="bybit_2"), _r("a", 0.5, -1.0, acct="bybit_portfolio"), _r("b", 0.5, None), _r("c", 0.5, 1.0)]
    out = J.overlay_vs_takeall(rows, set())
    assert out["cut_packages"]["n"] == 2 and out["skipped"] == {"no_net_R": 1, "duplicate_package": 1}


def test_lb_is_one_sided_95_normal_and_empty_is_none():
    out = J.overlay_vs_takeall([_r(f"p{i}", 0.5, -1.0 if i % 2 else 0.4) for i in range(10)], set())
    v = [0.5 * 1.0 if i % 2 else -0.5 * 0.4 for i in range(10)]
    m = sum(v) / 10
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / 9)
    assert abs(out["cut_packages"]["lb95_one_sided_r"] - round(m - 1.645 * sd / math.sqrt(10), 4)) < 1e-9
    assert J.overlay_vs_takeall([], set())["cut_packages"] == {"n": 0, "mean_r": None, "lb95_one_sided_r": None}

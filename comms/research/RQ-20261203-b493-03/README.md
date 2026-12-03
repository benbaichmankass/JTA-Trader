# RQ-20261203-b493-03 — gap-fill A/B, paper crypto pullback legs (2h)

HARNESS-PULLBACK-GAPFILL: the SAME forming-bar corpus run twice per leg, arm 'old' = stop/target filled at the level (env JTA_PULLBACK_GAP_FILL=0), arm 'open' = filled at the bar open when it opens beyond the level (the harness default after PR 31261). Rule registered before the run (unit RQ-20261203-b493-03): per-leg RULE-D1 (net_r_oos > 0 net of the full cost stack), pass -> fail flips are flagged; no whole-unit grade. Run 47167003854. All paper legs; none is on a real-money roster.

| leg | net_r_oos old fill | net_r_oos open fill | delta | n | RULE-D1 old -> new |
|---|---|---|---|---|---|
| avax_pullback_2h | -15.7394 | -17.7219 | -1.9825 | 95 | fail -> fail |
| eth_pullback_2h | +1.3856 | -0.8084 | -2.1940 | 83 | pass -> fail |
| eth_pullback_prop_2h | -6.5740 | -6.5740 | +0.0000 | 81 | fail -> fail |
| htf_pullback_trend_2h | -23.3732 | -24.0939 | -0.7207 | 105 | fail -> fail |
| sol_pullback_2h | +3.1859 | +3.1859 | +0.0000 | 34 | pass -> pass |
| xrp_pullback_2h | — | — | — | — | — -> — |

- xrp_pullback_2h: not applicable (decision_bar closed, nothing forming to model; the forming regen refuses it).
- The old-fill arm reproduces the committed records exactly (avax -15.7394, eth +1.3856, eth_prop -6.574, htf -23.3732, sol +3.1859), so the A/B isolates the fill rule.
- eth_pullback_2h FLIPS pass -> fail (+1.3856 -> -0.8084, n 83): a 24/7 crypto leg is not immune on 2h bars. sol_pullback_2h and eth_pullback_prop_2h are unchanged (0.0 delta).

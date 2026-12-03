# RQ-20261203-b493-04 — gap-fill A/B, US ETF pullback legs

HARNESS-PULLBACK-GAPFILL: the SAME forming-bar corpus run twice per leg, arm 'old' = stop/target filled at the level (env JTA_PULLBACK_GAP_FILL=0), arm 'open' = filled at the bar open when it opens beyond the level (the harness default after PR 31261). Rule registered before the run (unit RQ-20261203-b493-04): per-leg RULE-D1 (net_r_oos > 0 net of the full cost stack), pass -> fail flips are flagged; no whole-unit grade. Run 47167009253. All paper legs; none is on a real-money roster.

| leg | net_r_oos old fill | net_r_oos open fill | delta | n | RULE-D1 old -> new |
|---|---|---|---|---|---|
| qqq_pullback_1h | +7.2188 | +3.5442 | -3.6746 | 51 | pass -> pass |
| spy_pullback_1h | -10.5025 | -15.8210 | -5.3185 | 70 | fail -> fail |
| gld_pullback_1h | — | — | — | — | — -> — |
| tlt_pullback_1d | -6.9567 | -8.4283 | -1.4716 | 45 | fail -> fail |
| slv_pullback_1d | -0.2438 | -0.4239 | -0.1801 | 1 | fail -> fail |
| gld_pullback_1d | +1.0928 | +1.0253 | -0.0675 | 6 | pass -> pass |
| ief_pullback_1d | -2.0715 | -2.2042 | -0.1327 | 2 | fail -> fail |
| gdx_pullback_1d | +0.2551 | +0.0102 | -0.2449 | 4 | pass -> pass |
| iaum_pullback_1d | +1.2088 | +0.9987 | -0.2101 | 6 | pass -> pass |

- gld_pullback_1h: producer failed (build_strategy_evidence exited 2), not measured; the unit says nothing about it.
- The old-fill arm reproduces the committed forming-bar records (qqq +7.2188, tlt_1d -6.9567); spy_pullback_1h's old arm (-10.5025) differs from its committed closed-bar record (-8.5535) because both arms here model the FORMING bar.
- Legs below n 10 (slv n1, gld_1d n6, ief n2, gdx n4, iaum n6) carry no RULE-D1 claim (indeterminate); their deltas are shown for the direction only.
- qqq_pullback_1h keeps passing but loses about half its net R (+7.2188 -> +3.5442, n 51).

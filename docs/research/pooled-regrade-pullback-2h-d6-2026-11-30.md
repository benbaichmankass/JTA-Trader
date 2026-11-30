# Pooled re-grade of the pullback_2h twin family: the D6 static-bracket ceiling (2026-11-30)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · Gates this adds or changes: none (a measurement; P(PASS) is advice, operator Q2 2026-11-29).

First worked family for `scripts/research/pooled_grade.py` (row `REFOCUS-POOLED-GRADER`, RESEARCH-REFOCUS W3). The question asked of each leg separately was "does ANY static
entry bracket (atr_stop_mult x tp_r) beat the declared bracket": ADA `RQ-20261122-b18a-03` (FAIL) and XRP four times (`b18a-04`, `11d7-18`, `cf48-02`, `d6c2-02`, all FAIL).

## Population and method
- **Members:** ADA from `comms/research/RQ-20261122-b18a-03/45043474454/arms/` and XRP from the latest XRP run, `comms/research/RQ-20261127-d6c2-02/46056320247/arms/` (committed
  `<ARM>__trades.jsonl`, 2020-07 to 2026-10, net of the full cost stack). The three earlier XRP runs repeat the same question and are not added (they would count one population twice).
- **Arms:** the 18 non-base arms present in BOTH members' directories (each directory holds 19; the two sets differ by one cell each), against the declared bracket `B`.
- **Pairing:** by (entry_time, direction), dR = arm net_r - B net_r. Match share is 0.92 to 0.98 per arm (entries mostly coincide).
- **Statistic:** pooled mean dR over the two symbols; se from a 4,000-draw cluster bootstrap over ISO weeks; t bar = two-sided Sidak z for 19 comparisons = 3.00 (so the best of many arms is not read as if it were the only one);
  PASS also needs the arm to out-earn B in 3 of 4 chronological pooled folds. Per-symbol means are reported, never gating.

## Result: no arm clears; every pooled mean is negative
| arm | pooled n | match | mean dR (R/trade) | t_boot | ADA | XRP |
|---|---|---|---|---|---|---|
| S10T6 | 810 | 0.9643 | -0.0106 | -0.20 | +0.0468 | -0.0766 |
| S10T5 | 809 | 0.9631 | -0.0148 | -0.27 | +0.0393 | -0.0769 |
| S25T4 | 741 | 0.9802 | -0.0086 | -0.30 | -0.0160 | -0.0020 |
| S25T5 | 739 | 0.9788 | -0.0125 | -0.43 | -0.0132 | -0.0119 |
| S25T6 | 739 | 0.9788 | -0.0136 | -0.47 | -0.0131 | -0.0141 |
| S10T4 | 814 | 0.969 | -0.0374 | -0.71 | -0.0087 | -0.0700 |
| S20T4 | 760 | 0.919 | -0.0243 | -0.78 | +0.0101 | -0.0592 |
| S20T6 | 755 | 0.9174 | -0.0258 | -0.78 | +0.0111 | -0.0633 |
| S20T5 | 756 | 0.9186 | -0.0261 | -0.80 | +0.0084 | -0.0611 |
| S30T3 | 674 | 0.9629 | -0.0284 | -0.80 | -0.0286 | -0.0282 |
| S30T4 | 672 | 0.9628 | -0.0290 | -0.82 | -0.0187 | -0.0389 |
| S30T6 | 671 | 0.9613 | -0.0315 | -0.89 | -0.0182 | -0.0443 |
| S30T5 | 671 | 0.9613 | -0.0322 | -0.91 | -0.0182 | -0.0457 |
| S20T3 | 767 | 0.9186 | -0.0317 | -1.04 | +0.0028 | -0.0675 |
| S15T6 | 813 | 0.9679 | -0.0500 | -1.50 | -0.0117 | -0.0953 |
| S15T5 | 817 | 0.9726 | -0.0505 | -1.65 | -0.0074 | -0.1013 |
| S10T3 | 815 | 0.9702 | -0.0924 | -1.75 | -0.0944 | -0.0902 |
| S15T3 | 821 | 0.9774 | -0.0806 | -2.56 | -0.0476 | -0.1192 |

- **No arm passes** at the Sidak bar 3.00. All 18 pooled means are below zero; the best by t (S10T6) is -0.0106 R/trade, t_boot -0.20, 80% interval [-0.078, +0.057] (chosen as best-by-t, so the interval is optimistic).
- **Pooled power:** the pooled se is about 0.053 R on 810 decisions (sd of the per-decision difference about 1.5 R). At the Sidak bar an arm needs a pooled mean of about +0.16 R/trade to pass; the pool
  excludes a static-bracket gain of that size and cannot see one of a few hundredths.
- **Against the single-leg grades:** the pooled read agrees with the five single-leg FAILs. What it adds is the size of what was ruled out, which one leg at n of 400 could not state.
- **Not shown here:** whether a better bracket exists outside the 18 static cells (the units' own ceiling is the static grid only).

Reproduce: `python3 scripts/research/pooled_grade.py arms --base B --arms-dir ADA=comms/research/RQ-20261122-b18a-03/45043474454/arms --arms-dir XRP=comms/research/RQ-20261127-d6c2-02/46056320247/arms --sidak-k 19 --n-floor 100 --draws 4000`.

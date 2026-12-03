#!/usr/bin/env python3
# wiring: research/queue/RQ-20261124-f1x0-0{1..5}.yaml (ML-ENTRY fix arms, lane ML-PRIMARY 2026-11-24); diagnosis docs/research/ml-entry-review-2026-11-24.md
"""ml_entry FIX ARMS: five diagnosed, one-factor fixes for the live ml_entry failure, each against the registered recipe on the
8 dev folds and each with a matched control, net of the full cost stack (Tier-1 research; changes no served model, config or
order path).

Diagnosis (docs/research/ml-entry-review-2026-11-24.md; RQ-20261124-e1a7-02 measurement): the side is set by a market-wide
contrarian rule on btc_ret24 / btc_vol24; on the dev folds the registered recipe's LONG side is net -0.0063 R/decision (n 25,793)
vs SHORT +0.0082 (n 45,541); the policy averages 11.8 same-bar entries, bar-level max DD 1,604 R at full risk per entry.

Arms (``--arm``, one per queue unit; each graded by its own registered rule, written to <out>/verdict.json):

  long_mute     SIDE ASYMMETRY. The long side is unavailable when BTC's 7d log return < 0 AND BTC vol24 sits at or above its 90d
                median (btc_vol_pct90d >= 0.5): the "buy the panic inside a downtrend" cell the review measured. The short side is
                unchanged (a muted long may still trade short if the short prediction clears tau). Control: the same share of
                long candidates muted at RANDOM (100 seeded draws). Reported, not graded: short-only and a long-side tau of 0.20.
  bar_split     BAR RISK SPLIT. Identical decisions; each decision bar's k entries share 1R (weight 1/k) instead of 1R each.
                Statistic: net R per 1R deployed, bar Sharpe and bar max drawdown at matched mean risk. Control: random
                Dirichlet(1) weights per bar summing to 1 (100 draws). A risk lever, so its rule is non-inferiority + risk.
  regime_heads  REGIME-CONDITIONED HEADS. The long and short regressors are fit separately in the BTC 7d up (btc_ret168 >= 0)
                and down cells, and a row is scored by its cell's pair. Placebo: the same split on a seeded coin per timestamp
                with the train up-share (prices halving each head's training set).
  book_feats    BOOK / RECENCY INPUTS, policy-independent and point-in-time: the symbol's own long / short bracket outcome of the
                decision 24 h earlier (closed by bar t's close), and across the universe at t-24 h the mean long net R and the
                long / short stop-out shares. Placebo: the same 5 columns with their timestamps shuffled (seeded).
  fund_feats    FUNDING INPUTS (new information; every bracket / entry-order arm landed within +-0.007 R of its comparator, f1a0-14/17/21/22/27):
                the symbol's last funding rate, its 9-print (3 d) mean and 90-print z-score, and the universe-mean funding, all as-of bar t's
                CLOSE (Binance Vision monthly fundingRate, the prop_ml_leg.f1_features convention). Placebo: the same 4 columns with their
                timestamps shuffled (seeded, shuffle_ts). Graded vs the registered recipe on the same rows (rows lacking funding history dropped
                from BOTH sides before any fit).
  oi_feats      POSITIONING INPUTS (f1a0-29 funding INDETERMINATE -0.0093; its fail_action): open-interest change / z, top-trader and global
                long-short ratios and taker buy/sell flow (prop_ml_leg F1_OI_COLS via f1_features, as-of bar t's CLOSE) from the Binance Vision DAILY
                metrics files, which exist only from 2021-12. Every row is kept: before 2021-12 the columns are NaN (LightGBM routes NaN natively),
                so early folds train mostly without them and later folds with them; the test rows (2022-01..) all carry them. Placebo: the same
                columns timestamp-shuffled AMONG THE ROWS THAT HAVE THEM (NaN rows stay NaN). Graded vs the registered recipe on the same rows.
  sl_wide       SL PLACEMENT. Same predictions; the bracket is SL 3 / TP 4.5 ATR14 (same 1.5 reward:risk, 24 h stop) instead of
                SL 2 / TP 3, each decision in its own R (sizing is by risk). Control (reported, attributes the gain): random-side
                entries on the same rows under both brackets.

  h8_retrain    HORIZON LEVER (registered fail_action of f1a0-31/33: a 4 h or 8 h horizon with the cost stack re-scaled): the registered
                SL 2 / TP 3 ATR14 bracket with an 8 h time-stop instead of 24 h; labels recomputed on that bracket (canonical cost stack
                per trade via M._cost_r, so funding shrinks with the shorter hold) and the recipe refit on them; graded vs the registered
                recipe (base). Control: random-side entries under both brackets (reported, not gating), as sl_xwide_h48_retrain.
  clf_target    TARGET LEVER (registered fail_action of f1a0-29/31: every input arm landed within noise, so the next lever is the LABEL):
                per side a LightGBM CLASSIFIER of P(net R > 0) on the same features / rows / folds replaces the net-R regressor; a side is
                traded iff its probability clears that side's TRAINING breakeven p* = mean|loss| / (mean win + mean|loss|) (EV > 0 at the side's
                average win and loss sizes, point-in-time), the better side by p - p*. Control: the base policy thinned at random to the arm's
                per-side take rate (100 draws), as ev_calib. Comparator: the registered recipe (base). Same LEVER rule.

  ev_calib      CALIBRATED EV (iteration 2, from the 2026-11-24 dev calibration read: on 477,6xx dev rows the LONG head's realised net R is
                negative in EVERY prediction decile, top decile pred +0.28 -> realised -0.044; the SHORT head is positive only for preds 0.03-0.22
                and its top decile loses). Each side's regressor gets a cross-fitted isotonic map pred -> realised net R (CALIB_BLOCKS time blocks
                of the training window, purged by the label horizon); the policy trades the better CALIBRATED side iff its calibrated EV > 0.
                Control: the base policy thinned at random to the arm's per-side take rate (100 draws).
  ev_cap3       ev_calib plus at most CAP_K entries per decision bar, ranked by calibrated EV; control: a random CAP_K-of-k pick from the same
                calibrated candidates (100 draws).

  ev_calib_recent ITERATION 3 of the calibration lever (ev_calib INDETERMINATE -0.0099: the whole-window isotonic map is non-stationary across
                folds; a short-side max calibrated EV of +0.02 in some folds and a side switched off in another): the same cross-fitted OOF
                predictions, but the isotonic map is fit ONLY on the most recent training block (the one nearest the test fold), so the side EVs
                track the current regime. Control: random thinning at the arm's per-side take rate (100 draws), as ev_calib.
  volsl_retrain REGIME ARM 2 (f1a0-12's pre-named next form): the SL 4 / TP 6 recipe with the bracket WIDTH set by the regime: SL = 3 + 2 x
                BTC vol24 percentile over 90 d (3..5 ATR14), TP = 1.5 x SL, 24 h; refit on those labels. Graded vs the fixed SL 4 / TP 6 / 24 h refit
                (the one factor is the vol scaling); random-side entries under both reported.
  rsz_xwide     REGIME-CONDITIONED SIZING (REGIME-PROGRAM R4): the SL 4 / TP 6 / 24 h refit's decisions, each sized by
                clip(train-median BTC vol24 / BTC vol24 at the bar, 0.5, 2) normalised to mean 1 (vol parity across regimes; keeps every decision,
                so no power loss). Statistic as bar_split: net R per 1R deployed (non-inferiority), bar Sharpe and bar max DD vs the same decisions
                unweighted; control: the same weights permuted across bars.
  lim_xwide     PULLBACK LIMIT ENTRY (cost per R is the binding constraint: gross ~ +0.067 vs cost ~ 0.064 R/decision on the registered recipe).
                The SL 4 / TP 6 / 24 h refit's OWN decisions, each entered by a post-only limit LIM_K ATR14 better than the decision price (bar t+1
                open), resting LIM_W hours; STRICT fill iff a bar trades LIM_TICK_BPS through the limit; fill at the limit; maker fee on entry
                (MAKER_BPS) and the taker convention on the exit (TAKER_BPS + half the 3 bps slippage), funding as usual; the bracket is measured
                from the fill (24 bars from the fill bar; on the fill bar a stop touch counts, a target touch does not). An unfilled decision is
                0 R and keeps the symbol busy for the window. Graded per DECISION vs the same decisions entered at market (the one factor is the
                entry order); control: the market outcomes of the same decisions thinned AT RANDOM to the arm's fill rate (100 draws), so a pass
                means the fill SELECTION + price beats random thinning, not just fewer trades.
  lim_paired    ITERATION 2 of lim_xwide (f1a0-17 INDETERMINATE +0.0052 vs market, t 0.64; +0.0088 vs random thinning, t 1.97; fill ~65%; cost
                0.037 -> 0.017 R/decision): lim_xwide's arm took MORE decisions than the market arm (an unfilled order frees the symbol after LIM_W
                hours, not 24), which adds noise unrelated to the entry order. lim_paired scores the limit entry on EXACTLY the market arm's taken
                decisions (same rows, same sides; unfilled = 0 R), so the one factor is the entry order and the comparison is paired per decision.
                Control: the same rows' market outcomes thinned at random to the arm's fill rate (100 draws).
  lim_fallback  ITERATION 3 of the limit entry (f1a0-21 lim_paired INDETERMINATE +0.0068, t 0.92; vs random thinning +0.0121, t 2.48): every
                fold showed ADVERSE SELECTION, the decisions that filled were market losers (-0.05..-0.17 R) and the unfilled were winners (+0.12..+0.37
                R), so the limit's ~0.125 R price gain on fills was spent on forfeited winners. lim_fallback keeps the limit and, when it is still
                unfilled after LIM_W hours, enters at MARKET at the next bar's open (taker fee, full slippage): fills keep their price, winners are
                kept at a worse price. Scored on exactly the market arm's decisions (paired, as lim_paired).
  lim_choose    ITERATION 4 of the limit entry (f1a0-22 lim_fallback INDETERMINATE -0.0027: re-entering the unfilled winners at market gave back
                more than the limit saved). The limit is a SELECTIVE thinning (it beat random thinning by +0.012 R on f1a0-21) whose value flips by
                fold: positive where the market arm loses, negative where it wins. lim_choose learns that per decision: a LightGBM regressor
                (huber, LIMC_PARAMS, per fold on TRAIN decisions only, both sides as rows with a side feature) on delta = limit net R - market net R
                (unfilled = 0 R) from M.FEATURES, and on the market arm's taken decisions uses the LIMIT only where the predicted delta > 0, else
                MARKET. Paired, scored on exactly those decisions. Control: the same choice made at RANDOM at the arm's limit share (100 draws).
  rsw_xwide_h48 REGIME ARM (operator 2026-11-24: regime classification is a standing lever). The sl_xwide_h48_retrain recipe with every
                training row WEIGHTED by a Gaussian kernel of its BTC regime-state distance (RSW_STATE: 30d return, distance from the 1200 h mean,
                vol percentile; standardized on the training window) to the mean state of the RSW_REF_DAYS before the test fold; weights normalized
                to mean 1. Graded against the SAME recipe with uniform weights (the one factor); control: the same weighting with the regime states
                permuted across timestamps (placebo). Per-regime-cell net R (BTC 30d trend sign x vol above/below median) reported for each arm.
  sl_xwide_h48_retrain ITERATION 4 of the bracket / cost lever (sl_xwide_retrain INDETERMINATE +0.0087, t 0.59, cost 0.037 R; with a 4-ATR stop
                the 24 h time stop ends most trades): SL 4 / TP 6 labels and trading with a 48 h horizon (H48). The training purge (7-day embargo)
                exceeds the 48 h label; the base stays the registered 24 h SL-2 recipe.
  sl_xwide_retrain ITERATION 3 of the bracket / cost lever (11 arms: gross ~ +0.067 R/decision vs cost ~ 0.064 R; sl_wide_retrain cut cost to
                0.045 at a neutral delta, positive 2024-25): the recipe refit on SL 4 / TP 6 ATR14 labels and traded under that bracket.
  sl_wide_retrain  ITERATION 2 of sl_wide (FAIL: the SL-2-trained predictions lose more gross edge under SL 3 than the cost they save): the recipe
                REFIT on SL 3 / TP 4.5 labels per fold and traded under that bracket, vs the SL-2 recipe under SL 2. Control (reported): random-side
                entries under both brackets, as sl_wide.

    python3 scripts/research/ml_entry_fix_arms.py --arm long_mute --cache /tmp/ml_entry_klines --fetch --run-date 2026-11-22 --out /tmp/o
    python3 scripts/research/ml_entry_fix_arms.py --self-test
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import ml_decision_entry as M  # noqa: E402

ARMS = ["h8_retrain", "clf_target", "meta_rule_linear", "meta_rule_gbdt", "meta_rule_linear_base", "meta_rule_gbdt_holdout", "xs_rank_ridge", "xs_rank_gbdt", "long_mute", "long_trend_gate", "side_tau_1p5", "side_tau_2", "combo_w49", "combo_w49_btc", "base_regime_cells", "base_window_dist", "base_margin", "ev_lcb", "cost_sym", "bar_split", "regime_heads", "book_feats", "sl_wide", "ev_calib", "ev_cap3", "sl_wide_retrain", "ev_calib_recent", "sl_xwide_retrain", "sl_xwide_h48_retrain", "rsw_xwide_h48", "volsl_retrain", "rsz_xwide", "lim_xwide", "lim_paired", "lim_fallback", "lim_choose", "fund_feats", "oi_feats", "abstain_state", "mlp_rank", "resid_pair", "resid_pair_q95"]
CALIB_BLOCKS = 4                      # time blocks of the training window for the cross-fitted calibration map
EV_TAU = 0.0                          # ev_calib / ev_cap3 trade iff the CALIBRATED expected net R (full cost stack) > 0
CAP_K = 3
#: lim_choose's delta regressor: fixed before any run (a smaller, more regularised copy of M.LGB_PARAMS; the target is a noisy per-decision difference)
LIMC_PARAMS = {"n_estimators": 200, "learning_rate": 0.03, "num_leaves": 15, "min_child_samples": 1000, "subsample": 0.8, "subsample_freq": 1,
               "colsample_bytree": 0.8, "reg_lambda": 10.0, "random_state": 20261125, "verbose": -1, "deterministic": True, "force_row_wise": True}
DRAWS = 100                           # matched-random draws (research-queue-design-fields-guard minimum)
TAU = 0.10
SEED = 20261124
OI_FEATURES = ["oi_chg24", "oi_z", "ls_top_cnt", "ls_top_pos", "ls_all", "taker_ratio", "taker_ratio_ma24"]   # == prop_ml_leg.F1_OI_COLS
FUND_FEATURES = ["fund", "fund_ma3d", "fund_z", "xs_fund_mean"]
BOOK_FEATURES = ["own_prev_net_long", "own_prev_net_short", "xs_prev_net_long", "xs_prev_stop_long", "xs_prev_stop_short"]
SL_WIDE, TP_WIDE = 3.0, 4.5
SL_XWIDE, TP_XWIDE = 4.0, 6.0          # sl_xwide_retrain: cost per R ~ half of SL 2 at the same 1.5 reward:risk
RSW_STATE = ["btc_ret720", "btc_dist_sma1200", "btc_vol_pct90d"]   # rsw_xwide_h48: the causal 2-axis BTC regime state (trend, vol)
RSW_BW = 1.0                          # Gaussian kernel bandwidth in train-standardized state units (fixed, no grid)
RSW_REF_DAYS = 7                      # the reference state = mean state over the last 7 days BEFORE the test fold (point-in-time)
VOLSL_LO, VOLSL_HI = 3.0, 5.0         # volsl_retrain: SL = 3 + 2 x BTC vol percentile (ATR14 multiples), TP = 1.5 x SL, 24 h
RSZ_CAP = (0.5, 2.0)                   # rsz_xwide: per-decision weight = clip(train-median BTC vol24 / BTC vol24 at the bar), then mean 1
RSZ_RULE = {"id": "RULE-ML-ENTRY-FIX-ARMS-20261124", "noninferiority_margin_r": 0.0068, "min_t": 2.0, "min_bars": 3000,
            "max_dd_ratio": 0.85, "min_folds_sharpe_better": 5}
#: W4 (programme node P2-PR1202-mlentry-W4, registered 2026-12-02 before any run): a LONG needs predicted net R > SIDE_TAU_K x TAU, shorts keep TAU.
#: A muted long scores -inf so the symbol falls back to its short iff that clears TAU (as long_trend_gate). Rule = LEVER at +0.02, Bonferroni t over 2 arms.
COMBO_ARMS = ("combo_w49", "combo_w49_btc")      # W2 and its W3-style variant (gate on BTC ret_168 instead of the symbol's own ret_72)
SIDE_TAU_ARMS = {"side_tau_1p5": 1.5, "side_tau_2": 2.0}
W_RULE = {"id": "RULE-RQ20261202-W4-SIDE-TAU", "min_n": 3000, "min_delta_r": 0.02, "min_t": 2.24, "min_folds_better": 6, "min_years_same_sign": 3,
          "fail_delta_r": 0.0068, "fail_k_se": 2.0}


#: W2 (programme node P2-PR1202-mlentry-W2, registered 2026-12-02 before any run; EDIT of the node text by PROGRAMME-REVIEW-20261202, the
#: node names three components, THIS arm has TWO): combo_w49 = rsw_xwide_h48's regime-weighted scores on the xwide H48 book + the
#: long_trend_gate mute (ret_72 <= 0 mutes the long score). lim_paired is DROPPED (smallest marginal; a no-H48 limit exit confounds an H48 book);
#: it returns as its own arm priced under H48 only if this combo PASSES. Graded vs the REGISTERED base book; the unweighted-xwide-H48
#: book, the gate-only and the rsw-only books are emitted under the same policy for the marginals.
W2_RULE = {"id": "RULE-RQ20261202-W2-COMBO-W49", "min_n": 3000, "min_delta_r": 0.03, "min_t": 2.0, "min_folds_better": 6, "min_years_same_sign": 3,
           "fail_delta_r": 0.0068, "fail_k_se": 2.0}


#: W2B (registered 2026-12-03 before any run, ML-PRIMARY, replacement path for the served ml-decision-entry-v1 after ENTRY_LIVE_NEGATIVE):
#: combo_w49_btc = the W2 combo with the long mute keyed on BTC ret_168 > 0 (the W3 market-wide trend) instead of the symbol's own ret_72.
#: Same bar as W2 but t >= 2.24 (Sidak k = 2 gate variants against the same base), thresholds fixed before the run.
W2B_RULE = {"id": "RULE-RQ20261203-W2B-COMBO-BTC", "min_n": 3000, "min_delta_r": 0.03, "min_t": 2.24, "min_folds_better": 6, "min_years_same_sign": 3,
            "fail_delta_r": 0.0068, "fail_k_se": 2.0}


#: REGIME-CELL DEV READ (registered 2026-12-03 BEFORE ANY RUN, ML-PRIMARY; manager 12-03a: set the bar against what is material on dev, not the
#: live -0.70 gap). The REGISTERED BASE book (no arm) on the 8 dev folds, split by the BTC slow-regime cell at the decision bar: bear =
#: btc_ret720 < 0 AND btc_dist_sma1200 < 0. Question: is the long net R in bear hours materially lower than in non-bear hours, i.e. is the
#: deficit a slow-regime effect a slow-regime feature could recover? Materiality: the best dev arms lifted LONGS by +0.03..+0.05 R (d5c1-01 /
#: e2b1-01 gate/rsw), so a gap of +0.05 R is the size that justifies BUILDING a slow-regime arm; a gap below +0.02 R cannot.
#: PASS iff n_long_bear >= 3000 AND n_long_nonbear >= 3000 AND mean_long_bear < 0 AND gap = mean_nonbear - mean_bear >= +0.05 AND
#:   gap / se_gap >= 1.645 (ONE-sided: the direction is the registered prediction; at cell se ~0.04-0.05 a two-sided 2.0 would need a gap >= ~0.12, far above the materiality floor) AND gap > 0 in >= 6 of 8 folds AND gap > 0 in >= 3 of 4 years. se_gap = hypot(se_bear, se_nonbear) (week-clustered cells).
#: FAIL iff both floors met AND (gap + 2 se_gap < +0.02 OR mean_long_bear >= 0). INDETERMINATE otherwise. Shorts and all-side cells are reported, not graded.
REGIME_DEV_RULE = {"id": "RULE-RQ20261203-DEV-REGIME-CELLS-V1", "min_cell_n": 3000, "pass_gap_r": 0.05, "pass_t": 1.645, "min_folds_pos": 6,
                   "min_years_pos": 3, "fail_gap_r": 0.02, "fail_k_se": 2.0}


def regime_dev_verdict(bear: dict, nonbear: dict, folds_pos: int, years_pos: int, rule: dict = REGIME_DEV_RULE) -> tuple[str, str, dict]:
    """``bear`` / ``nonbear``: {"n", "mean", "se_wk"} of the base book's LONGS in each cell, pooled over the dev folds."""
    if min(bear.get("n", 0), nonbear.get("n", 0)) < rule["min_cell_n"] or bear.get("se_wk") is None or nonbear.get("se_wk") is None:
        return "indeterminate", f"a long cell has n < {rule['min_cell_n']} (bear {bear.get('n')}, nonbear {nonbear.get('n')})", {}
    gap = nonbear["mean"] - bear["mean"]
    se_gap = float(np.hypot(bear["se_wk"], nonbear["se_wk"]))
    t = gap / se_gap if se_gap > 0 else None
    st = {"gap": gap, "se_gap": se_gap, "t": t, "folds_gap_positive": folds_pos, "years_gap_positive": years_pos}
    if (bear["mean"] < 0 and gap >= rule["pass_gap_r"] and t is not None and t >= rule["pass_t"]
            and folds_pos >= rule["min_folds_pos"] and years_pos >= rule["min_years_pos"]):
        return "pass", f"bear long {bear['mean']:+.4f} vs non-bear {nonbear['mean']:+.4f}; gap {gap:+.4f} t {t:.2f}; folds {folds_pos}; years {years_pos}", st
    if gap + rule["fail_k_se"] * se_gap < rule["fail_gap_r"] or bear["mean"] >= 0:
        return "fail", f"gap {gap:+.4f} se {se_gap:.4f}; bear long mean {bear['mean']:+.4f}", st
    return "indeterminate", f"gap {gap:+.4f} t {t if t is None else round(t, 2)}; folds {folds_pos}; years {years_pos}", st


#: WINDOW DISTRIBUTION (registered 2026-12-03 BEFORE ANY RUN, ML-PRIMARY; Manager 12-03b GO): DESCRIPTIVE, no PASS/FAIL. How often does a rolling
#: 24-day window of the dev base book, restricted to decisions on the 5 symbols the live ml_entry book trades taken in slow-bear hours
#: (btc_ret720 < 0 AND btc_dist_sma1200 < 0), read a mean net R at or below -0.30 (all sides) / -0.70 (longs)? That is the base rate for the live
#: window's reads (all-side -0.30, longs -0.70, n 100 / 53 over 24 days). Windows step 7 days over the dev folds; a window counts only with
#: n_all >= 25 (n_long >= 12 for the long statistic).
WINDOW_DAYS, WINDOW_STEP_DAYS, WINDOW_MIN_N, WINDOW_MIN_N_LONG = 24, 7, 25, 12
WINDOW_LIVE5 = ("BTCUSDT", "ETHUSDT", "XRPUSDT", "ADAUSDT", "SOLUSDT")


#: MARGIN DISTRIBUTION (registered 2026-12-03 BEFORE ANY RUN, ML-PRIMARY; Manager 12-03b: pre-register the side-selection read). DESCRIPTIVE, no
#: PASS/FAIL. The registered base book picks the better-scoring side and trades it iff its predicted net R > tau 0.10. margin = (chosen side score) -
#: (other side score) >= 0. Does a LONG picked at a small margin lose more than a long picked at a large one, and more than a SHORT at the same margin?
#: Margin terciles are cut on ALL taken decisions of the run (so shared edges); reported pooled and for the live-5 symbols in slow-bear hours.
def margin_distribution(b: pd.DataFrame) -> dict:
    x = b.assign(margin=(b.pred - b.pred_other).to_numpy(float))
    edges = [float(v) for v in np.quantile(x.margin.to_numpy(), [1 / 3, 2 / 3])]
    x = x.assign(tercile=np.digitize(x.margin.to_numpy(), edges))     # 0 = small margin, 2 = large margin

    def cut(df):
        out = {}
        for tcl in (0, 1, 2):
            g = df[df.tercile == tcl]
            lg, sh = g[g.side == "long"], g[g.side == "short"]
            out[str(tcl)] = {"n": int(len(g)), "n_long": int(len(lg)), "long_share": (len(lg) / len(g)) if len(g) else None,
                             "long_mean_net_r": float(lg.net_r.mean()) if len(lg) else None, "short_mean_net_r": float(sh.net_r.mean()) if len(sh) else None,
                             "long_se_wk": M._wk_se(lg.net_r.to_numpy(float), lg.wk.to_numpy()) if len(lg) > 1 else None,
                             "short_se_wk": M._wk_se(sh.net_r.to_numpy(float), sh.wk.to_numpy()) if len(sh) > 1 else None}
        return out
    live5 = x[x.symbol.isin(WINDOW_LIVE5) & (x.cell == "bear")]
    return {"margin_edges_terciles": edges, "margin_quantiles": {str(p): float(np.quantile(x.margin, p)) for p in (0.05, 0.25, 0.5, 0.75, 0.95)},
            "pooled_all": cut(x), "live5_bear": cut(live5), "bear_all": cut(x[x.cell == "bear"]), "nonbear_all": cut(x[x.cell == "nonbear"])}


def window_distribution(b: pd.DataFrame) -> dict:
    """``b``: taken decisions (ts, side, net_r, symbol, cell). Rolling-window means over the live-5 bear-hour decisions."""
    x = b[b.symbol.isin(WINDOW_LIVE5) & (b.cell == "bear")].copy()
    if x.empty:
        return {"n_decisions": 0, "windows": 0}
    ts = pd.to_datetime(x.ts, utc=True)
    t0, t1 = ts.min().normalize(), ts.max()
    rows = []
    start = t0
    while start + pd.Timedelta(days=WINDOW_DAYS) <= t1 + pd.Timedelta(days=1):
        end = start + pd.Timedelta(days=WINDOW_DAYS)
        w = x[(ts >= start) & (ts < end)]
        lg = w[w.side == "long"]
        rows.append({"start": str(start.date()), "n_all": int(len(w)), "mean_all": float(w.net_r.mean()) if len(w) else None,
                     "n_long": int(len(lg)), "mean_long": float(lg.net_r.mean()) if len(lg) else None})
        start += pd.Timedelta(days=WINDOW_STEP_DAYS)
    ok_a = [r for r in rows if r["n_all"] >= WINDOW_MIN_N]
    ok_l = [r for r in rows if r["n_long"] >= WINDOW_MIN_N_LONG]
    q = lambda v, p: float(np.quantile(v, p)) if v else None   # noqa: E731
    va, vl = [r["mean_all"] for r in ok_a], [r["mean_long"] for r in ok_l]
    return {"n_decisions": int(len(x)), "windows": len(rows), "windows_all": len(ok_a), "windows_long": len(ok_l),
            "share_all_le_m030": (sum(v <= -0.30 for v in va) / len(va)) if va else None,
            "share_all_le_m070": (sum(v <= -0.70 for v in va) / len(va)) if va else None,
            "share_long_le_m070": (sum(v <= -0.70 for v in vl) / len(vl)) if vl else None,
            "share_long_le_m030": (sum(v <= -0.30 for v in vl) / len(vl)) if vl else None,
            "quantiles_all": {str(p): q(va, p) for p in (0.05, 0.25, 0.5, 0.75, 0.95)},
            "quantiles_long": {str(p): q(vl, p) for p in (0.05, 0.25, 0.5, 0.75, 0.95)},
            "min_all": min(va) if va else None, "min_long": min(vl) if vl else None, "rows": rows}


#: REDESIGN U1 `ev_lcb` + U2 `cost_sym` (registered 2026-12-03 BEFORE ANY RUN, ML-PRIMARY; Manager 12-03b GO). Operator direction: decide like the review desk,
#: an explicit EV per option net of cost with uncertainty, act only when it clearly beats the alternative. Dev folds only, NO holdout read.
#: Shared bar (Sidak k = 2 graded arms): PASS iff n >= 3000 AND delta vs the registered recipe >= +0.010 R/decision AND week-clustered t >= 2.24 AND
#:   folds_better >= 6 of 8 AND years_positive >= 3 of 4 [AND, for ev_lcb only, delta vs its matched-random thinning control >= +0.010 AND the CALIBRATION
#:   clause below]. FAIL iff n >= 3000 AND delta + 2.24 se < +0.010. INDETERMINATE otherwise.
#: ev_lcb: per side, K_SEEDS = 5 LightGBM refits (random_state SEED + 0..4; seed 0 is the base fit) -> mu_ens (mean) and sigma_ens (sd across seeds); the
#:   cross-fitted time-block isotonic map (the ev_calib machinery) gives the calibrated EV iso(mu); the week-clustered se of the out-of-fold realised net R
#:   inside each OOF score decile is the CALIBRATION-DRIFT uncertainty. LCB = iso(mu_ens) - LCB_Z x sqrt(se_decile^2 + sigma_cal^2), sigma_cal = (iso(mu+sigma)
#:   - iso(mu-sigma))/2; the better side by LCB is traded iff LCB > 0 (EV_TAU, net of the full cost stack). LCB_Z = 1.645 fixed now. Marginals reported:
#:   `calib_k0` (the same calibrated EV with z = 0, i.e. ev_calib on the ensemble mean) and `ens_mean` (the raw ensemble mean under the recipe's tau).
#: CALIBRATION CLAUSE (on the arm's own taken decisions, 10 deciles of `pred` = LCB): Spearman(decile index, decile mean realised net R) >= 0.6 AND the
#:   top decile's mean realised net R > 0. Calibration is part of the grade: a PASS without it is INDETERMINATE.
#: cost_sym: labels re-costed per symbol-month (spread + sqrt-impact, `recost`, Bybit snapshot 2026-11-01 specs) on the symbols that have a cost table; BOTH books
#:   are graded on the per-symbol net R of those rows; base = the recipe trained on the FLAT-cost labels (netf_*), arm = the recipe trained on per-symbol labels.
LCB_Z, K_SEEDS = 1.645, 5
EV_LCB_RULE = {"id": "RULE-RQ20261203-REDESIGN-U1-EV-LCB", "min_n": 3000, "min_delta_r": 0.010, "min_t": 2.24, "min_folds_better": 6,
               "min_years_same_sign": 3, "min_vs_control_r": 0.010, "fail_delta_r": 0.010, "fail_k_se": 2.24, "calib_spearman_min": 0.6}
COST_SYM_RULE = {"id": "RULE-RQ20261203-REDESIGN-U2-COST-SYM", "min_n": 3000, "min_delta_r": 0.010, "min_t": 2.24, "min_folds_better": 6,
                 "min_years_same_sign": 3, "fail_delta_r": 0.010, "fail_k_se": 2.24}
COST_SYM_SPECS = "comms/research/ML-ENTRY-UNIVERSE/local-20261101T1830Z/bybit_specs_20261101.json"
COST_SYM_SNAPSHOT_DAY = "2026-11-01"


def calibration_clause(taken: pd.DataFrame, rule: dict = EV_LCB_RULE) -> dict:
    """Decile reliability of the arm's own taken decisions: ``pred`` (the LCB) deciles vs the mean realised net R."""
    if len(taken) < 100:
        return {"ok": False, "n": int(len(taken)), "why": "fewer than 100 taken decisions"}
    from scipy.stats import spearmanr
    q = pd.qcut(taken.pred.rank(method="first"), 10, labels=False)
    dec = taken.assign(d=q).groupby("d").net_r.agg(["mean", "count"])
    rho = float(spearmanr(dec.index.to_numpy(float), dec["mean"].to_numpy(float))[0])
    top = float(dec["mean"].iloc[-1])
    return {"ok": bool(rho >= rule["calib_spearman_min"] and top > 0), "n": int(len(taken)), "spearman": rho, "top_decile_mean_net_r": top,
            "decile_mean_net_r": [float(v) for v in dec["mean"]], "decile_n": [int(v) for v in dec["count"]]}


def lcb_verdict(diffs: dict, folds_better: int, years_same: int, calib: dict, rule: dict = EV_LCB_RULE) -> tuple[str, str]:
    d, c = diffs["vs_base"], diffs.get("vs_control") or {}
    if d.get("delta") is None or d["n_a"] < rule["min_n"]:
        return "indeterminate", f"arm n={d.get('n_a')} < {rule['min_n']} or no delta"
    vs_ctl_ok = c.get("delta") is not None and c["delta"] >= rule["min_vs_control_r"]
    if (d["delta"] >= rule["min_delta_r"] and d["t"] is not None and d["t"] >= rule["min_t"] and folds_better >= rule["min_folds_better"]
            and years_same >= rule["min_years_same_sign"] and vs_ctl_ok and calib.get("ok")):
        return "pass", (f"delta {d['delta']:+.4f} t {d['t']:.2f}; folds {folds_better}; years {years_same}; vs control {c['delta']:+.4f}; "
                        f"calibration spearman {calib['spearman']:.2f}, top decile {calib['top_decile_mean_net_r']:+.4f}")
    if d["delta"] + rule["fail_k_se"] * d["se_week_clustered"] < rule["fail_delta_r"]:
        return "fail", f"delta {d['delta']:+.4f} + {rule['fail_k_se']} se {d['se_week_clustered']:.4f} < {rule['fail_delta_r']}"
    return "indeterminate", (f"delta {d['delta']:+.4f}, t {d['t']}; folds {folds_better}; years {years_same}; vs control "
                             f"{c.get('delta')}; calibration ok {calib.get('ok')} (spearman {calib.get('spearman')}, top {calib.get('top_decile_mean_net_r')})")


def fit_seed_ensemble(train: pd.DataFrame, test: pd.DataFrame, pl0: np.ndarray, ps0: np.ndarray, n_jobs: int | None = None,
                      k: int = K_SEEDS) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(mu_l, sd_l, mu_s, sd_s) over ``k`` seeds; seed 0 is the supplied base fit (random_state SEED), seeds 1..k-1 refit the same recipe."""
    import lightgbm as lgb
    preds = {"long": [pl0], "short": [ps0]}
    for sd in range(1, k):
        params = {**M.LGB_PARAMS, "random_state": SEED + sd, **({"n_jobs": n_jobs} if n_jobs is not None else {})}
        for side in ("long", "short"):
            m = lgb.LGBMRegressor(**params)
            m.fit(train[M.FEATURES], train[f"net_{side}"])
            # provenance: predict -- LGBMRegressor.predict is the regressed net R of that side (seed ensemble member), not a probability
            preds[side].append(m.predict(test[M.FEATURES]))
    a, b = np.vstack(preds["long"]), np.vstack(preds["short"])
    return a.mean(0), a.std(0, ddof=1), b.mean(0), b.std(0, ddof=1)


def lcb_predict(train: pd.DataFrame, mu: dict, sd: dict, n_jobs: int | None = None, blocks: int = CALIB_BLOCKS, z: float = LCB_Z) -> tuple[dict, dict]:
    """Calibrated EV and its lower bound per side. Reuses the ev_calib cross-fit (OOF single-seed predictions -> isotonic map); the per-decile
    week-clustered se of the OOF realised net R is the calibration-drift term."""
    from sklearn.isotonic import IsotonicRegression
    tr = train.sort_values("ts")
    edges = np.array_split(np.arange(len(tr)), blocks)
    hz = pd.Timedelta(hours=M.HORIZON_H + 1)
    oof = {"long": np.full(len(tr), np.nan), "short": np.full(len(tr), np.nan)}
    for idx in edges:
        if len(idx) == 0:
            continue
        t0, t1 = tr.ts.iloc[idx[0]], tr.ts.iloc[idx[-1]]
        a, b = M.fit_predict(tr[(tr.ts < t0 - hz) | (tr.ts > t1 + hz)], tr.iloc[idx], None, n_jobs)
        oof["long"][idx], oof["short"][idx] = a, b
    wk = pd.to_datetime(tr.ts, utc=True).dt.strftime("%G-W%V").to_numpy()
    cal, lcb, info = {}, {}, {}
    for side in ("long", "short"):
        y, o = tr[f"net_{side}"].to_numpy(), oof[side]
        ok = np.isfinite(o)
        iso = IsotonicRegression(increasing=True, out_of_bounds="clip").fit(o[ok], y[ok])
        qs = np.quantile(o[ok], np.linspace(0, 1, 11))
        bins = np.clip(np.searchsorted(qs[1:-1], o[ok], side="right"), 0, 9)
        se_bin = np.array([M._wk_se(y[ok][bins == k], wk[ok][bins == k]) or 0.0 for k in range(10)])
        m_, s_ = mu[side], sd[side]
        mu_cal = iso.predict(m_)                                                   # provenance: predict -- isotonic map to calibrated expected net R (R units)
        sig_cal = (iso.predict(m_ + s_) - iso.predict(m_ - s_)) / 2.0              # provenance: predict -- the same map on mu +- sigma_ens (R units)
        se_t = se_bin[np.clip(np.searchsorted(qs[1:-1], m_, side="right"), 0, 9)]
        cal[side] = mu_cal
        lcb[side] = mu_cal - z * np.sqrt(se_t ** 2 + sig_cal ** 2)
        info[side] = {"oof_n": int(ok.sum()), "se_decile": [float(v) for v in se_bin], "mean_sigma_ens": float(np.mean(s_)),
                      "mean_sigma_cal": float(np.mean(sig_cal)), "mean_se_decile_at_test": float(np.mean(se_t)),
                      "share_test_lcb_pos": float(np.mean(lcb[side] > EV_TAU)), "share_test_calibrated_ev_pos": float(np.mean(mu_cal > EV_TAU))}
    return cal, lcb | {"_info": info}


def cost_sym_table(cache: Path, symbols: list[str]) -> tuple[pd.DataFrame, dict]:
    """The dev table with per-symbol-month net R (netf_* keeps the flat-cost labels); only symbols with a cost table stay."""
    import ml_decision_entry as _M
    specs = json.loads(Path(COST_SYM_SPECS).read_text())
    tab = M.build_table(cache, symbols, recost_inputs=True)
    costs, dropped = {}, {}
    for sym in symbols:
        sp = specs.get(sym)
        if not sp or sp.get("status") != "Trading" or sp.get("contractType") != "LinearPerpetual":
            dropped[sym] = "not a Trading LinearPerpetual in the snapshot"
            continue
        qv = _M._binance_day_quote_volume(sym, COST_SYM_SNAPSHOT_DAY)
        tv = float(sp.get("turnover24h") or 0)
        if not qv or not tv or sp.get("spread_bps") is None:
            dropped[sym] = "no turnover ratio or quoted spread"
            continue
        costs[sym] = _M.cost_table(pd.read_pickle(cache / f"{sym}.pkl"), float(sp["tickSize"]), tv / qv, quoted_spread_bps=sp["spread_bps"])
    tab = tab[tab.symbol.isin(list(costs))].reset_index(drop=True)
    for side in ("long", "short"):
        tab[f"netf_{side}"] = tab[f"net_{side}"]
    rc = _M.recost(tab, costs)
    ok = rc.cost_ok.to_numpy()
    return rc[ok].reset_index(drop=True), {"costed_symbols": sorted(costs), "dropped": dropped, "rows_without_cost": int((~ok).sum())}


def w_verdict(diffs: dict, folds_better: int, years_same: int, rule: dict = W_RULE) -> tuple[str, str]:
    """W2/W4 verdict (programme review 2026-12-02): PASS iff n >= min_n AND delta(arm - base) >= min_delta_r AND week-clustered t >= min_t AND
    folds_better >= min_folds_better AND years_same_sign >= min_years_same_sign. FAIL iff n ok and delta + fail_k_se x se < fail_delta_r (a
    lower bar than the PASS margin). INDETERMINATE otherwise. The matched-random control is reported beside, never gating."""
    d = diffs["vs_base"]
    if d.get("delta") is None or d["n_a"] < rule["min_n"]:
        return "indeterminate", f"arm n={d.get('n_a')} < {rule['min_n']} or no delta"
    if (d["delta"] >= rule["min_delta_r"] and d["t"] is not None and d["t"] >= rule["min_t"]
            and folds_better >= rule["min_folds_better"] and years_same >= rule["min_years_same_sign"]):
        return "pass", f"delta {d['delta']:+.4f} t {d['t']:.2f}; folds {folds_better}; years {years_same}"
    if d["delta"] + rule["fail_k_se"] * d["se_week_clustered"] < rule["fail_delta_r"]:
        return "fail", f"delta {d['delta']:+.4f} + {rule['fail_k_se']} se {d['se_week_clustered']:.4f} < {rule['fail_delta_r']}"
    return "indeterminate", f"delta {d['delta']:+.4f}, t {d['t']}; folds {folds_better}; years {years_same}"


LIM_K, LIM_W = 0.5, 4                 # lim_xwide: limit LIM_K x ATR14 better than bar t+1's open, resting LIM_W 1h bars (fixed, no grid)
LIM_TICK_BPS = 1.0                    # strict fill: the bar must trade 1 bp THROUGH the limit (queue position)
DECISION_SINK: list | None = None     # opt-in: ml_entry_limit_fillmodel.py sets a list to receive the lim_paired market arm's taken rows per fold; None = unchanged
MAKER_BPS, TAKER_BPS = 2.0, 5.5       # Bybit linear per side, the same constants as ml_entry_maker_replay.py (delta_F: 5.5 - 2.0 if filled)
H48 = 48                              # sl_xwide_h48_retrain: the label / time-stop horizon in 1h bars (registered 24)
H8 = 8                                # h8_retrain: the SHORT horizon form (registered fail_action of f1a0-31/33), registered 2/3 ATR bracket
LEVER = dict(M.LEVER_RULE, id="RULE-ML-ENTRY-FIX-ARMS-20261124")
#: ML-ENTRY-REDESIGN R1 (docs/research/ml-entry-redesign-2026-11-28.md § 2.1 / § 3, registered 2026-11-28 before any run): a
#: fixed causal rule picks the SIDE (sign of ret_168); the model only decides take/skip. Graded vs taking the rule's trade
#: every time ("rule_always") and a random take at the same rate. Bar: +0.010 R/decision, t >= 2.24 (Sidak k = 2 graded arms).
META_RULE = dict(LEVER, id="RULE-ML-ENTRY-REDESIGN-R1-20261128", min_delta_r=0.010, min_t=2.24)
META_P = 0.5                           # take iff P(net R of the rule side > 0) > 0.5 (fixed, not tuned)
META_ARMS = ("meta_rule_linear", "meta_rule_gbdt", "meta_rule_linear_base")
#: R1b (RQ-20261128-a1e0-03, from a1e0-01's diagnosis): the SAME elastic-net, taking iff P(net R of the rule side > 0) exceeds the TRAIN
#: prevalence of that label (one number from the training rows, never tuned) instead of the fixed 0.5, which a base rate < 0.5 and a
#: heavily regularised fit can never clear (a1e0-01 linear: take rate 0.0 in 6 of 8 folds, n 349).
META_BASE_ARM = "meta_rule_linear_base"


#: ML-ENTRY-REDESIGN R2 (design § 2.1): a market-neutral cross-sectional book. Once a day (00:00 UTC bars) rank the
#: universe by the model's score; long the top XS_K (their net_long bracket R) and short the bottom XS_K (net_short).
#: Each leg row carries leg R / XS_K so a bar's rows sum to the book R. Baseline: the same book ranked by raw ret_24 with
#: its sign (momentum vs reversal) chosen on the TRAIN fold only. Control: random ranks. Same META_RULE bar.
XS_ARMS = ("xs_rank_ridge", "xs_rank_gbdt")
XS_K = 5

#: ML-ENTRY-REDESIGN v2 arm V2-A (docs/research/ml-entry-redesign-v2-2026-11-29.md, amended 2026-11-29): the model never picks a
#: side or a symbol. The rule side (sign of ret_168) is taken on every row EXCEPT when a ridge model on MARKET-STATE features only
#: (one number per decision bar, the same for every symbol) predicts that bar's mean rule-side net R <= 0. Label: per train bar, the
#: mean over the bar's rows of the rule-side net R (labels only, no model score, so no in-sample leakage). Graded vs taking the rule's
#: trade every time ("rule_always") and a random abstain at the same take rate. Sidak k = 3 graded v2 arms => t >= 2.39.
ABSTAIN_ARMS = ("abstain_state",)
ABSTAIN_STATE = ["btc_ret24", "btc_vol24", "btc_ret168", "btc_vol_pct90d", "breadth_up24"]
ABSTAIN_RULE = dict(META_RULE, id="RULE-ML-ENTRY-V2A-20261129", min_t=2.39)


#: ML-ENTRY-REDESIGN v2 arm V2-B (docs/research/ml-entry-redesign-v2-2026-11-29.md): FAMILY ONLY. The registered recipe's target (per-side
#: bracket net R), features, tau policy and sequencing are unchanged; LightGBM is replaced by a small MLP (2 x 64, weight decay, fixed
#: 60 epochs, no early stop so nothing is tuned on a fold) on per-bar cross-sectionally rank-gaussianised features. Graded vs the registered
#: recipe refit per fold ("base") and vs a PLACEBO control: the same MLP fit on train labels shuffled across rows (what an MLP that
#: learns nothing from these features would earn through the same policy). Sidak k = 3 graded v2 arms => t >= 2.39.
MLP_ARMS = ("mlp_rank",)
MLP_RULE = dict(META_RULE, id="RULE-ML-ENTRY-V2B-20261129", min_t=2.39)


def mlp_predict(train: pd.DataFrame, test: pd.DataFrame, placebo_seed: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(p_long, p_short): MLP-predicted net R per side from rank-gaussianised features, fit on train rows only. placebo_seed: shuffle the
    train labels across rows first (the control)."""
    from sklearn.neural_network import MLPRegressor  # noqa: PLC0415
    feats = list(M.FEATURES)
    xtr, xte = _xs_rank_gauss(train, feats), _xs_rank_gauss(test, feats)
    out = []
    for side in ("long", "short"):
        y = train[f"net_{side}"].to_numpy(float)
        if placebo_seed is not None:
            y = np.random.default_rng(placebo_seed).permutation(y)
        m = MLPRegressor(hidden_layer_sizes=(64, 64), alpha=1e-3, learning_rate_init=1e-3, max_iter=60, batch_size=512,
                         early_stopping=False, random_state=SEED, shuffle=True)
        m.fit(xtr.to_numpy(), y)
        out.append(m.predict(xte.to_numpy()))
    return out[0], out[1]


RESID_ARMS = ("resid_pair", "resid_pair_q95")
RESID_RULE = dict(META_RULE, id="RULE-ML-ENTRY-V2C-20261129", min_t=2.39)
RESID_RULE_D = dict(META_RULE, id="RULE-ML-ENTRY-V2D-20261130", min_t=2.49)   # Sidak over FOUR v2 arms tried (A, B, C, C-q95): 1-(0.95)**(1/4) two-sided z = 2.49
RESID_QS = {"resid_pair": 0.80, "resid_pair_q95": 0.95}   # V2-D: the SAME pair and ridge at a higher cut, because the V2-C pair paid 0.160 R/decision cost against +0.052 gross
RESID_Q = RESID_QS["resid_pair"]        # tau = this quantile of |in-sample prediction| on the TRAIN rows (fixed on the train span, never on test)
BETA_BARS, BETA_MIN_BARS = 720, 360     # trailing 30 d of hourly returns; fewer than 15 d of history = no beta = the row is dropped
BETA_CLIP = (0.0, 3.0)
RESID_DROP = ("BTCUSDT",)               # a BTC leg hedged by BTC is zero gross for twice the cost: not a pair


def resid_beta(r_coin: np.ndarray, r_btc: np.ndarray, window: int = BETA_BARS, min_periods: int = BETA_MIN_BARS) -> np.ndarray:
    """Trailing-window beta of the coin's hourly returns on BTC's, at every bar. The value at index k uses returns up to and including k
    only (entry is the NEXT bar's open), so it never sees the pair's own forward window. NaN where there is too little history."""
    a, b = pd.Series(r_coin), pd.Series(r_btc)
    beta = a.rolling(window, min_periods=min_periods).cov(b) / b.rolling(window, min_periods=min_periods).var()
    return beta.clip(BETA_CLIP[0], BETA_CLIP[1]).to_numpy()


def pair_labels(cache: Path, symbols: list[str], tab: pd.DataFrame) -> pd.DataFrame:
    """V2-C labels joined to ``tab`` on (symbol, ts): the PAIR of a coin leg and an opposite BTC hedge leg of beta x the coin's notional, held
    the recipe's horizon (24 h, a time stop: no SL/TP on a pair). Risk unit = the recipe's own (SL_ATR x ATR14 of the coin), so a pair R is
    on the recipe's scale. gross_long = long coin + short BTC; gross_short is its negative. BOTH legs pay the full cost stack: the hedge leg
    pays beta x the coin leg's cost (the stack is flat bps of notional). ``resid_gross_long`` is the ridge target (24 h forward return of the
    coin minus beta x BTC's, over the risk unit)."""
    btc = M.regrid_hourly(pd.read_pickle(cache / "BTCUSDT.pkl").reset_index(drop=True)).set_index("ts")
    rows = []
    for sym in symbols:
        df = M.regrid_hourly(pd.read_pickle(cache / f"{sym}.pkl").reset_index(drop=True))
        o, h, lo, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
        pc = np.r_[np.nan, c[:-1]]
        tr = np.nanmax(np.vstack([h - lo, np.abs(h - pc), np.abs(lo - pc)]), axis=0)
        atr = pd.Series(tr).rolling(M.ATR_N, min_periods=M.ATR_N).mean().to_numpy()
        ts = df["ts"]
        close_hour = (ts + pd.Timedelta(hours=1)).dt.hour.to_numpy()
        H, N = M.HORIZON_H, len(df)
        cand = np.where((close_hour % M.DECISION_EVERY_H == 0) & ~np.isnan(atr))[0]
        cand = cand[cand + H < N]
        t_ns = ts.to_numpy().astype("datetime64[ns]").astype("int64")
        cand = cand[(t_ns[cand + H] - t_ns[cand]) == H * 3_600_000_000_000]
        bo = btc["open"].reindex(ts).to_numpy(float)
        bc = btc["close"].reindex(ts).to_numpy(float)
        beta = resid_beta(pd.Series(c).pct_change().to_numpy(), pd.Series(bc).pct_change().to_numpy())[cand]
        entry, px, b_in, b_out = o[cand + 1], c[cand + H], bo[cand + 1], bc[cand + H]
        risk = M.SL_ATR * atr[cand]
        gross_long = ((px - entry) - beta * entry * (b_out / b_in - 1.0)) / risk
        fee, slip, fund = M._cost_r(entry, px, risk, t_ns[cand + 1] / 1e9, t_ns[cand + H] / 1e9 + 3600.0)
        cost = (fee + slip + fund) * (1.0 + beta)
        out = {"symbol": sym, "ts": ts.to_numpy()[cand], "resid_gross_long": gross_long, "beta": beta}
        for name, sgn in (("long", 1.0), ("short", -1.0)):
            g = sgn * gross_long
            out |= {f"net_{name}": g - cost, f"gross_{name}": g, f"cost_{name}": cost,
                    f"reason_{name}": np.zeros(len(cand), dtype=int), f"bars_{name}": np.full(len(cand), H)}
        rows.append(pd.DataFrame(out))
    lab = pd.concat(rows, ignore_index=True)
    lab["ts"] = pd.to_datetime(lab["ts"], utc=True)
    m = tab[["symbol", "ts"]].reset_index().merge(lab, on=["symbol", "ts"], how="left").set_index("index")
    return m.drop(columns=["symbol", "ts"])


def resid_predict(train: pd.DataFrame, test: pd.DataFrame, y_train: np.ndarray, q: float = RESID_Q) -> tuple[np.ndarray, float]:
    """(pred, tau): ridge on per-bar rank-gaussianised features predicting the pair's long-side gross R, fit on train rows only; tau is the
    RESID_Q quantile of |in-sample prediction| on the TRAIN rows. The caller trades |pred| > tau on the side sign(pred)."""
    from sklearn.linear_model import RidgeCV  # noqa: PLC0415
    feats = list(M.FEATURES)
    ok = np.isfinite(y_train)
    xtr, xte = _xs_rank_gauss(train, feats), _xs_rank_gauss(test, feats)
    m = RidgeCV(alphas=[1.0, 10.0, 100.0, 1000.0]).fit(xtr.to_numpy()[ok], y_train[ok])
    tau = float(np.quantile(np.abs(m.predict(xtr.to_numpy()[ok])), q))
    return m.predict(xte.to_numpy()), tau


def abstain_scores(train: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    """Predicted mean rule-side net R of each TEST row's decision bar from market-state features only, fit on train bars only.
    A test row whose state is missing scores -inf (abstain), counted by the caller via the take rate, never silently taken."""
    from sklearn.linear_model import RidgeCV  # noqa: PLC0415
    y_row = np.where(train.ret_168.to_numpy() > 0, train.net_long.to_numpy(), train.net_short.to_numpy())
    bars = pd.DataFrame({"ts": train.ts.to_numpy(), "y": y_row}).join(train[ABSTAIN_STATE].reset_index(drop=True))
    bars = bars.groupby("ts", sort=True).agg({"y": "mean", **{c: "first" for c in ABSTAIN_STATE}}).dropna()
    if len(bars) < 50:
        return np.full(len(test), -np.inf)
    mu, sd = bars[ABSTAIN_STATE].mean(), bars[ABSTAIN_STATE].std().replace(0.0, 1.0)
    m = RidgeCV(alphas=[1.0, 10.0, 100.0, 1000.0]).fit(((bars[ABSTAIN_STATE] - mu) / sd).to_numpy(), bars["y"].to_numpy())
    x = (test[ABSTAIN_STATE] - mu) / sd
    out = np.full(len(test), -np.inf)
    ok = x.notna().all(axis=1).to_numpy()
    if ok.any():
        out[ok] = m.predict(x[ok].to_numpy())
    return out
XS_HOUR = 23   # `ts` is the decision bar's OPEN time; the 00:00 UTC decision closes the bar opened at 23:00 (a1e0-02 read 0 trades with XS_HOUR 0)


def _xs_rank_gauss(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Per-decision-bar cross-sectional rank of each feature, mapped to N(0,1) quantiles (missing -> 0, the median)."""
    from scipy.stats import norm  # noqa: PLC0415
    g = df.groupby("ts")[cols]
    r = g.rank(method="average")
    n = g.transform("count")
    z = norm.ppf(((r - 0.5) / n).clip(1e-6, 1 - 1e-6))
    return pd.DataFrame(z, index=df.index, columns=cols).fillna(0.0)


def xs_scores(train: pd.DataFrame, test: pd.DataFrame, ridge: bool) -> np.ndarray:
    """Score each test row by its predicted cross-sectionally demeaned directional payoff ((net_long - net_short) / 2 minus
    the bar mean), fit on train rows only. ridge: RidgeCV on rank-gaussianised features; else a LightGBM twin (descriptive)."""
    feats = list(M.FEATURES)
    y = (train.net_long.to_numpy() - train.net_short.to_numpy()) / 2.0
    y = y - pd.Series(y, index=train.index).groupby(train.ts).transform("mean").to_numpy()
    xtr, xte = _xs_rank_gauss(train, feats), _xs_rank_gauss(test, feats)
    if ridge:
        from sklearn.linear_model import RidgeCV  # noqa: PLC0415
        return RidgeCV(alphas=[1.0, 10.0, 100.0, 1000.0]).fit(xtr, y).predict(xte)
    import lightgbm as lgb  # noqa: PLC0415
    m = lgb.LGBMRegressor(n_estimators=300, learning_rate=0.03, num_leaves=31, min_child_samples=500, subsample=0.8,
                          subsample_freq=1, colsample_bytree=0.8, random_state=SEED, verbose=-1)
    return m.fit(xtr, y).predict(xte)


def xs_book(test: pd.DataFrame, score: np.ndarray, k: int = XS_K, hour: int = XS_HOUR) -> pd.DataFrame:
    """The daily market-neutral book: per 00:00 UTC DECISION (ts.hour == XS_HOUR 23: the bar opened at 23:00 closes at 00:00) with >= 2k symbols, long top-k / short bottom-k by score."""
    t = test.assign(_s=score)
    t = t[pd.to_datetime(t.ts, utc=True).dt.hour == hour]
    rows = []
    for ts, g in t.groupby("ts", sort=True):
        if len(g) < 2 * k:
            continue
        g = g.sort_values("_s", kind="stable")
        for side, sub, col in (("long", g.tail(k), "net_long"), ("short", g.head(k), "net_short")):
            for _, r in sub.iterrows():
                rows.append({"symbol": r["symbol"], "ts": ts, "side": side, "net_r": float(r[col]) / k,
                             "gross_r": float(r[col.replace("net", "gross")]) / k if col.replace("net", "gross") in r else np.nan,
                             "cost_r": float(r[col.replace("net", "cost")]) / k if col.replace("net", "cost") in r else np.nan,
                             "reason": 0, "pred": float(r["_s"])})
    return pd.DataFrame(rows, columns=["symbol", "ts", "side", "net_r", "gross_r", "cost_r", "reason", "pred"])


def meta_take_proba(train: pd.DataFrame, test: pd.DataFrame, linear: bool) -> np.ndarray:
    """P(net R of the RULE side > 0) for each test row, fit on train rows only. linear: elastic-net logistic regression on
    quantile-normalised features, penalty chosen on 3 time-ordered inner folds of the training span; else a LightGBM
    classifier twin (descriptive). Missing values take the TRAIN median."""
    side_tr = train.ret_168.to_numpy() > 0
    y = (np.where(side_tr, train.net_long.to_numpy(), train.net_short.to_numpy()) > 0).astype(int)
    med = train[M.FEATURES].median()
    xtr, xte = train[M.FEATURES].fillna(med), test[M.FEATURES].fillna(med)
    if linear:
        from sklearn.linear_model import LogisticRegressionCV  # noqa: PLC0415
        from sklearn.model_selection import TimeSeriesSplit  # noqa: PLC0415
        from sklearn.preprocessing import QuantileTransformer  # noqa: PLC0415
        order = np.argsort(train.ts.to_numpy(), kind="stable")
        qt = QuantileTransformer(n_quantiles=1000, output_distribution="normal", random_state=SEED).fit(xtr)
        clf = LogisticRegressionCV(Cs=[0.01, 0.1, 1.0], penalty="elasticnet", solver="saga", l1_ratios=[0.5],
                                   cv=TimeSeriesSplit(n_splits=3), max_iter=300, random_state=SEED, n_jobs=-1)
        clf.fit(qt.transform(xtr.iloc[order]), y[order])
        return clf.predict_proba(qt.transform(xte))[:, 1]
    import lightgbm as lgb  # noqa: PLC0415
    clf = lgb.LGBMClassifier(n_estimators=300, learning_rate=0.03, num_leaves=31, min_child_samples=500, subsample=0.8,
                             subsample_freq=1, colsample_bytree=0.8, random_state=SEED, verbose=-1)
    clf.fit(xtr, y)
    return clf.predict_proba(xte)[:, 1]
#: R1c (RQ-20261128-a1e0-04, authorized by Manager 28e 2026-11-28): ONE read of the gbdt meta arm on the sealed ml-entry window. The dev folds
#: CHOSE the arm (a1e0-01 descriptive twin: delta +0.0572, t 2.67, 6/8 folds, 4/4 years); the held-out window GRADES it. This read SPENDS
#: the window for R1. Rule fixed before any run; FAIL closes R1 with no second look.
HOLDOUT_ARM = "meta_rule_gbdt_holdout"
HOLDOUT_END = "2026-11-20"
HOLDOUT_RULE = {"id": "RULE-ML-ENTRY-R1C-HOLDOUT-20261128", "min_n": 3000, "min_delta_r": 0.010,
                "statistic": "week-clustered paired delta of mean net R per decision, arm (take iff gbdt P(rule side nets > 0) > META_P 0.5) minus "
                             "rule_always, over the window; control = random take at the arm's own take rate (100 draws)",
                "pass": "n_arm >= 3000 AND delta(arm - rule_always) >= +0.010 AND t >= the M13 point bar holdout_lock.bar_for(N).point_t_min "
                        "(N = ledger read count at claim time, >= 33) AND delta(arm - control) >= +0.010",
                "fail": "n_arm >= 3000 AND the 80% upper bound delta + 1.2816 x se < +0.010 (the held-out evidence EXCLUDES the dev floor)",
                "indeterminate": "n_arm < 3000, OR n_arm >= 3000 with neither PASS nor FAIL (the window cannot decide at its power); R1 stays open, "
                                 "this window is NOT re-read"}


def holdout_verdict(diffs: dict, bar: dict, rule: dict = HOLDOUT_RULE) -> tuple[str, str]:
    """The registered held-out rule as a pure function: PASS / FAIL / INDETERMINATE and the reason, from the two paired diffs and the
    M13 bar the ledger returned at claim time."""
    base, ctl = diffs["vs_base"], diffs["vs_control"]
    n = int(base.get("n_a") or 0)
    if n < rule["min_n"] or base.get("delta") is None:
        return "indeterminate", f"arm n {n} < {rule['min_n']} (or no delta); the window is spent"
    tmin = float(bar["point_t_min"])
    t = base.get("t")
    ok = {"delta": base["delta"] >= rule["min_delta_r"], "t": t is not None and t >= tmin,
          "control": ctl.get("delta") is not None and ctl["delta"] >= rule["min_delta_r"]}
    why = (f"delta {base['delta']:+.4f} (need >= {rule['min_delta_r']:+.3f}), t {t if t is None else round(t, 3)} (need >= {tmin} at N={bar['n_tries']}), "
           f"vs control {ctl.get('delta') if ctl.get('delta') is None else round(ctl['delta'], 4)} (need >= {rule['min_delta_r']:+.3f}), n {n}")
    if all(ok.values()):
        return "pass", why
    se = base.get("se_week_clustered")
    if se is not None and base["delta"] + 1.2816 * se < rule["min_delta_r"]:
        return "fail", why + f"; 80% upper bound {base['delta'] + 1.2816 * se:+.4f} < {rule['min_delta_r']:+.3f}"
    return "indeterminate", why + "; neither PASS nor an 80%-upper-bound FAIL (underpowered window)"


def run_holdout_meta(tab: pd.DataFrame, unit: str, reader: str, ledger: Path | None = None) -> dict:
    import holdout_lock as HL
    a = pd.Timestamp(M.HOLDOUT_START, tz="UTC")
    b = pd.Timestamp(HOLDOUT_END, tz="UTC") + pd.Timedelta(days=1)
    test = tab[(tab.ts >= a) & (tab.ts < b - pd.Timedelta(hours=M.HORIZON_H + 1))]
    train = M.purge_train(tab[tab.ts < a], a)
    # the fit reads TRAIN rows only and the test FEATURES only (no held-out outcome); the read is claimed BEFORE any outcome is touched
    refusal = HL.empty_scope_refusal(len(test), f"ENTRY-v1-{unit} test rows {M.HOLDOUT_START}..{HOLDOUT_END}")
    if refusal is not None:
        return {"arm": HOLDOUT_ARM, "verdict": "indeterminate", "why": refusal["why"], "n": 0, "rule": HOLDOUT_RULE, "holdout_claim": refusal,
                "n_train_rows": int(len(train)), "n_test_rows": 0, "read_state": "no_data"}
    proba = meta_take_proba(train, test, linear=False)
    claim = HL.claim_read(f"ENTRY-v1-{unit}", M.HOLDOUT_START, HOLDOUT_END, unit, reader, ledger or HL.LEDGER,
                          train_end=str((a - pd.Timedelta(days=1)).date()))
    side_te = test.ret_168.to_numpy() > 0
    ones = np.ones(len(test))
    rule_l, rule_s = np.where(side_te, ones, -np.inf), np.where(~side_te, ones, -np.inf)
    seq = Seq(test)
    take = proba > META_P
    rate = float(take.mean()) if len(take) else 0.0
    rng = np.random.default_rng(SEED)
    tk = {"rule_always": seq.run(rule_l, rule_s),
          "arm": seq.run(np.where(take, rule_l, -np.inf), np.where(take, rule_s, -np.inf))}
    tk["control"] = pd.concat([seq.run(np.where(r, rule_l, -np.inf), np.where(r, rule_s, -np.inf))
                               for r in (rng.random(len(take)) < rate for _ in range(DRAWS))], ignore_index=True)
    diffs = {"vs_base": M.arm_diff(tk["arm"], tk["rule_always"]), "vs_control": M.arm_diff(tk["arm"], tk["control"])}
    v, why = holdout_verdict(diffs, claim["bar"])
    q = lambda df: {str(k): round(float(g.net_r.mean()), 4) for k, g in df.groupby(pd.to_datetime(df.ts, utc=True).dt.to_period("Q"))}  # noqa: E731
    return {"arm": HOLDOUT_ARM, "diffs": diffs, "verdict": v, "why": why, "n": diffs["vs_base"]["n_a"], "rule": HOLDOUT_RULE,
            "holdout_claim": claim, "take_rate": rate, "n_train_rows": int(len(train)), "n_test_rows": int(len(test)),
            "descriptive_by_quarter": {"arm": q(tk["arm"]), "rule_always": q(tk["rule_always"])},
            "populations": {"chose_the_arm": f"dev folds {M.DEV_FOLDS[0]}..{M.HOLDOUT_START}", "grades_it": f"{M.HOLDOUT_START}..{HOLDOUT_END}"}}


def meta_train_prevalence(train: pd.DataFrame) -> float:
    """Share of TRAIN rows whose RULE side nets > 0 (the label meta_take_proba fits): the threshold of the R1b arm."""
    side_tr = train.ret_168.to_numpy() > 0
    return float((np.where(side_tr, train.net_long.to_numpy(), train.net_short.to_numpy()) > 0).mean())


SPLIT_RULE = {"id": "RULE-ML-ENTRY-FIX-ARMS-20261124", "noninferiority_margin_r": 0.0068, "min_t": 2.0, "min_bars": 3000,
              "max_dd_ratio": 0.7, "min_folds_sharpe_better": 5}


# ------------------------------------------------------------------------------------------------ fast sequential policy
class Seq:
    """One fold's test rows in (symbol, i) order with the arrays the sequential policy needs; built once, reused by every draw."""

    def __init__(self, test: pd.DataFrame, label_cols: pd.DataFrame | None = None):
        order = np.lexsort((test["i"].to_numpy(), test["symbol"].to_numpy()))
        self.idx = test.index.to_numpy()[order]
        t = test.loc[self.idx] if label_cols is None else test.loc[self.idx].assign(**{c: label_cols.loc[self.idx, c] for c in label_cols})
        self.t = t
        self.order = order
        self.sym = t["symbol"].to_numpy()
        self.i = t["i"].to_numpy()
        self.bars = {s: t[f"bars_{s}"].to_numpy() for s in ("long", "short")}
        starts = np.r_[0, np.flatnonzero(self.sym[1:] != self.sym[:-1]) + 1, len(self.sym)]
        self.groups = list(itertools.pairwise(starts))

    def run(self, pl: np.ndarray, ps: np.ndarray, tau: float = TAU) -> pd.DataFrame:
        """pl / ps in the ORIGINAL test order. Same rule as M.policy: better side, > tau, symbol busy until its exit bar."""
        pl, ps = pl[self.order], ps[self.order]
        is_long = pl >= ps
        p = np.where(is_long, pl, ps)
        take = []
        for a, b in self.groups:
            busy = -1
            for j in range(a, b):
                if self.i[j] <= busy or not p[j] > tau:
                    continue
                take.append(j)
                busy = self.i[j] + self.bars["long" if is_long[j] else "short"][j]
        take = np.asarray(take, dtype=int)
        lg = is_long[take]
        t = self.t
        pick = lambda k: np.where(lg, t[f"{k}_long"].to_numpy()[take], t[f"{k}_short"].to_numpy()[take])  # noqa: E731
        return pd.DataFrame({"symbol": self.sym[take], "ts": t["ts"].to_numpy()[take], "side": np.where(lg, "long", "short"),
                             "net_r": pick("net"), "gross_r": pick("gross"), "cost_r": pick("cost"),
                             "reason": pick("reason").astype(int), "pred": p[take],
                             "pred_other": np.where(is_long, ps, pl)[take]})   # the NOT-chosen side's score: margin = pred - pred_other


# ------------------------------------------------------------------------------------------------ statistics
def wdiff(a: pd.DataFrame, wa: np.ndarray, b: pd.DataFrame, wb: np.ndarray) -> dict:
    """Weighted mean net R of a minus that of b, week-clustered influence se (the weighted analogue of M.arm_diff)."""
    def infl(x, w):
        r = x.net_r.to_numpy(float)
        m = float((w * r).sum() / w.sum())
        wk = pd.to_datetime(x.ts, utc=True).dt.strftime("%G-%V").to_numpy()
        return m, pd.Series(w * (r - m) / w.sum()).groupby(wk).sum()
    ma, ia = infl(a, wa)
    mb, ib = infl(b, wb)
    se = float(np.sqrt((ia.sub(ib, fill_value=0.0) ** 2).sum()))
    d = ma - mb
    return {"n_a": len(a), "n_b": len(b), "mean_a": ma, "mean_b": mb, "delta": d, "se_week_clustered": se, "t": d / se if se > 0 else None}


def bar_series(taken: pd.DataFrame, w: np.ndarray) -> pd.Series:
    return pd.Series(w * taken.net_r.to_numpy(float)).groupby(pd.to_datetime(taken.ts, utc=True).to_numpy()).sum().sort_index()


def sharpe(b: pd.Series) -> float | None:
    sd = float(b.std(ddof=1)) if len(b) > 1 else 0.0
    return float(b.mean() / sd) if sd > 0 else None


def max_dd(b: pd.Series) -> float:
    eq = np.concatenate([[0.0], b.cumsum().to_numpy()])
    return float((np.maximum.accumulate(eq) - eq).max())


def split_weights(taken: pd.DataFrame, rng: np.random.Generator | None = None) -> np.ndarray:
    ts = pd.to_datetime(taken.ts, utc=True).to_numpy()
    if rng is None:
        k = pd.Series(1.0, index=range(len(ts))).groupby(ts).transform("sum").to_numpy()
        return 1.0 / k
    g = rng.exponential(1.0, len(ts))
    return g / pd.Series(g).groupby(ts).transform("sum").to_numpy()


def split_verdict(d: dict, sh: dict, dd: dict, folds_sh: int, rule: dict = SPLIT_RULE) -> tuple[str, str]:
    """PASS iff n_bars >= min AND delta - 2se > -margin (non-inferior per 1R deployed) AND bar Sharpe split > base AND split Sharpe >
    the random-weight control's AND maxDD(split) <= 0.7 x maxDD(base at matched mean risk) AND split Sharpe better in >= 5 of 8 folds.
    FAIL iff delta + 2se < -margin OR bar Sharpe split <= base. INDETERMINATE otherwise."""
    m, t = rule["noninferiority_margin_r"], rule["min_t"]
    if sh["n_bars"] < rule["min_bars"] or d["delta"] is None:
        return "indeterminate", f"bars {sh['n_bars']} < {rule['min_bars']}"
    lo, hi = d["delta"] - t * d["se_week_clustered"], d["delta"] + t * d["se_week_clustered"]
    sb, ss, sr = sh["base"], sh["split"], sh["random"]
    why = (f"delta/1R {d['delta']:+.4f} [{lo:+.4f},{hi:+.4f}]; sharpe split {ss} base {sb} random {sr}; "
           f"dd ratio {dd['ratio']:.3f}; folds sharpe better {folds_sh}")
    if hi < -m or (ss is not None and sb is not None and ss <= sb):
        return "fail", why
    if lo > -m and ss > sb and (sr is None or ss > sr) and dd["ratio"] <= rule["max_dd_ratio"] and folds_sh >= rule["min_folds_sharpe_better"]:
        return "pass", why
    return "indeterminate", why


# ------------------------------------------------------------------------------------------------ columns
def book_columns(tab: pd.DataFrame) -> pd.DataFrame:
    """BOOK_FEATURES per row: outcomes of the decision 24 h earlier (its 24-bar window ends at bar t, so it is closed by t's close)."""
    prev = tab[["symbol", "ts", "net_long", "net_short", "reason_long", "reason_short"]].copy()
    prev["ts"] = prev["ts"] + pd.Timedelta(hours=M.HORIZON_H)
    own = tab[["symbol", "ts"]].merge(prev[["symbol", "ts", "net_long", "net_short"]], on=["symbol", "ts"], how="left")
    xs = prev.groupby("ts").agg(xs_prev_net_long=("net_long", "mean"),
                                xs_prev_stop_long=("reason_long", lambda r: float((r == 1).mean())),
                                xs_prev_stop_short=("reason_short", lambda r: float((r == 1).mean())))
    out = pd.DataFrame({"own_prev_net_long": own["net_long"].to_numpy(), "own_prev_net_short": own["net_short"].to_numpy()})
    x = xs.reindex(pd.to_datetime(tab["ts"], utc=True)).reset_index(drop=True)
    return pd.concat([out, x], axis=1)[BOOK_FEATURES]


def oi_columns(cache: Path, syms: list[str], tab: pd.DataFrame) -> pd.DataFrame:
    """OI_FEATURES per decision row: prop_ml_leg.f1_features on each symbol's full HOURLY klines (so the 24 h change and 168 h z are in hours),
    as-of bar t's close, joined to the decision rows on (symbol, ts). NaN where the metrics have no history (before 2021-12) or a day is missing."""
    import prop_ml_leg as P
    met = P.fetch_metrics(cache, syms)
    parts = []
    for sym in syms:
        kl = pd.read_pickle(cache / f"{sym}.pkl").reset_index(drop=True)
        if not len(kl):
            continue
        f = P.f1_features(kl[["ts"]].assign(ts=pd.to_datetime(kl["ts"], utc=True)), pd.DataFrame(), met.get(sym, pd.DataFrame()))
        for c in OI_FEATURES:
            if c not in f:
                f[c] = np.nan
        parts.append(f[["ts"] + OI_FEATURES].assign(symbol=sym))
    lut = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["ts", "symbol"] + OI_FEATURES)
    key = pd.DataFrame({"symbol": tab["symbol"].to_numpy(), "ts": pd.to_datetime(tab["ts"], utc=True).reset_index(drop=True)})
    lut["ts"] = pd.to_datetime(lut["ts"], utc=True)
    out = key.merge(lut.drop_duplicates(["symbol", "ts"]), on=["symbol", "ts"], how="left", validate="many_to_one")
    return out[OI_FEATURES].astype(float).reset_index(drop=True)


def fund_asof(fund: pd.DataFrame, close_ts: pd.Series) -> pd.DataFrame:
    """fund / fund_ma3d / fund_z as-of each ``close_ts`` (last print stamped <= close_ts); NaN before the first print."""
    out = pd.DataFrame(index=range(len(close_ts)), columns=["fund", "fund_ma3d", "fund_z"], dtype=float)
    if not len(fund):
        return out
    f = fund.set_index("ts")["last_funding_rate"].astype(float).sort_index()
    f = f[~f.index.duplicated(keep="last")]
    cols = {"fund": f, "fund_ma3d": f.rolling(9).mean(), "fund_z": (f - f.rolling(90).mean()) / f.rolling(90).std()}
    idx = f.index.searchsorted(pd.DatetimeIndex(close_ts), side="right") - 1
    for k, ser in cols.items():
        v = ser.to_numpy()[np.clip(idx, 0, None)]
        out[k] = np.where(idx >= 0, v, np.nan)
    return out


def fund_columns(cache: Path, syms: list[str], tab: pd.DataFrame) -> pd.DataFrame:
    """FUND_FEATURES per decision row, as-of bar t's CLOSE (ts + 1 h): own funding (fund_asof) and the universe-mean last funding at that close."""
    import concurrent.futures as cfu
    import prop_ml_leg as P
    with cfu.ThreadPoolExecutor(8) as ex:
        fund = dict(zip(syms, ex.map(lambda s: P.fetch_funding(cache, [s])[s], syms)))
    close_ts = pd.to_datetime(tab["ts"], utc=True) + pd.Timedelta(hours=1)
    out = pd.DataFrame(index=tab.index, columns=FUND_FEATURES, dtype=float)
    for sym, g in tab.groupby("symbol"):
        out.loc[g.index, ["fund", "fund_ma3d", "fund_z"]] = fund_asof(fund.get(sym, pd.DataFrame()), close_ts.loc[g.index]).to_numpy()
    uniq = pd.DatetimeIndex(np.sort(close_ts.unique()))
    per = np.vstack([fund_asof(fund[s], pd.Series(uniq))["fund"].to_numpy() for s in syms if s in fund]) if fund else np.full((1, len(uniq)), np.nan)
    with np.errstate(all="ignore"):
        xs = pd.Series(np.nanmean(per, axis=0), index=uniq)
    out["xs_fund_mean"] = xs.reindex(pd.DatetimeIndex(close_ts)).to_numpy()
    return out[FUND_FEATURES]


def shuffle_ts(tab: pd.DataFrame, cols: pd.DataFrame, seed: int = SEED) -> pd.DataFrame:
    """Placebo: each timestamp's values are moved to another (seeded) timestamp; distribution kept, timing destroyed."""
    ts = pd.to_datetime(tab["ts"], utc=True)
    uniq = np.sort(ts.unique())
    perm = np.random.default_rng(seed).permutation(len(uniq))
    src = pd.Series(uniq[perm], index=uniq)
    key = pd.DataFrame({"symbol": tab["symbol"].to_numpy(), "ts": ts.to_numpy()})
    lut = pd.concat([key, cols.reset_index(drop=True)], axis=1).drop_duplicates(["symbol", "ts"]).set_index(["symbol", "ts"])
    want = pd.MultiIndex.from_arrays([key["symbol"], src.reindex(key["ts"]).to_numpy()])
    xs_cols = [c for c in cols if c.startswith("xs_")]
    xs = pd.concat([key[["ts"]], cols[xs_cols].reset_index(drop=True)], axis=1).drop_duplicates("ts").set_index("ts")
    own = lut.reindex(want)[[c for c in cols if not c.startswith("xs_")]].reset_index(drop=True)
    return pd.concat([own, xs.reindex(src.reindex(key["ts"]).to_numpy()).reset_index(drop=True)], axis=1)[list(cols.columns)]


def alt_labels(cache: Path, symbols: list[str], tab: pd.DataFrame, sl=SL_WIDE, tp=TP_WIDE, horizon: int | None = None) -> pd.DataFrame:
    """label_symbol's arithmetic with a different bracket (risk = sl x ATR14), joined to ``tab`` on (symbol, ts). ``sl`` may be a callable
    ts_array -> per-row SL multiple (then TP = ``tp`` x SL, ``tp`` read as a reward:risk ratio)."""
    rows = []
    for sym in symbols:
        df = M.regrid_hourly(pd.read_pickle(cache / f"{sym}.pkl").reset_index(drop=True))
        o, h, lo, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
        pc = np.r_[np.nan, c[:-1]]
        tr = np.nanmax(np.vstack([h - lo, np.abs(h - pc), np.abs(lo - pc)]), axis=0)
        atr = pd.Series(tr).rolling(M.ATR_N, min_periods=M.ATR_N).mean().to_numpy()
        ts = df["ts"]
        close_hour = (ts + pd.Timedelta(hours=1)).dt.hour.to_numpy()
        H, N = (horizon or M.HORIZON_H), len(df)
        cand = np.where((close_hour % M.DECISION_EVERY_H == 0) & ~np.isnan(atr))[0]
        cand = cand[cand + H < N]
        t_ns = ts.to_numpy().astype("datetime64[ns]").astype("int64")
        cand = cand[(t_ns[cand + H] - t_ns[cand]) == H * 3_600_000_000_000]
        win = cand[:, None] + np.arange(1, H + 1)[None, :]
        Ob, Hh, Lb, Cb = o[win], h[win], lo[win], c[win]
        entry, a = Ob[:, 0], atr[cand]
        sl_r = np.asarray(sl(ts.to_numpy()[cand]), float) if callable(sl) else sl
        tp_r = tp * sl_r if callable(sl) else tp
        risk = sl_r * a
        out = {"symbol": sym, "ts": ts.to_numpy()[cand]}
        for name, side in (("long", 1), ("short", -1)):
            px, j, reason = M.bracket_outcome(Ob, Hh, Lb, Cb, entry, a, side, sl_atr=sl_r, tp_atr=tp_r)
            gross = side * (px - entry) / risk
            fee, slip, fund = M._cost_r(entry, px, risk, t_ns[cand + 1] / 1e9, t_ns[cand + j] / 1e9 + 3600.0)
            out |= {f"net_{name}": gross - fee - slip - fund, f"gross_{name}": gross, f"cost_{name}": fee + slip + fund,
                    f"reason_{name}": reason, f"bars_{name}": j}
        rows.append(pd.DataFrame(out))
    alt = pd.concat(rows, ignore_index=True)
    alt["ts"] = pd.to_datetime(alt["ts"], utc=True)
    m = tab[["symbol", "ts"]].reset_index().merge(alt, on=["symbol", "ts"], how="left").set_index("index")
    return m.drop(columns=["symbol", "ts"])


# ------------------------------------------------------------------------------------------------ regime-similarity weights
def lim_labels(cache: Path, symbols: list[str], tab: pd.DataFrame, k: float = LIM_K, lw: int = LIM_W, sl: float = SL_XWIDE,
               tp: float = TP_XWIDE, fallback: bool = False) -> pd.DataFrame:
    """Per decision row and side: the outcome of a post-only limit entry ``k`` ATR14 better than bar t+1's open, resting ``lw`` bars, then the
    SL ``sl`` / TP ``tp`` ATR14 bracket measured from the fill for M.HORIZON_H bars (the fill bar counts as the first: its low/high may stop
    the trade, its target side never counts). Unfilled: net = gross = cost = 0, reason -1, bars = lw (busy while the order rests).
    ``fallback`` (lim_fallback): an order still unfilled after ``lw`` bars is replaced by a MARKET entry at the next bar's open (bar t+lw+1),
    taker fee on both sides and the full slippage, the same bracket measured from that entry for M.HORIZON_H bars; reason = 10 + bracket reason."""
    from src.runtime.execution_costs import FUNDING_WINDOW_HOURS, resolve_cost_policy
    slip_bps, fund_bps = resolve_cost_policy("BTCUSDT")
    rows = []
    for sym in symbols:
        df = M.regrid_hourly(pd.read_pickle(cache / f"{sym}.pkl").reset_index(drop=True))
        o, h, lo, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
        pc = np.r_[np.nan, c[:-1]]
        tr = np.nanmax(np.vstack([h - lo, np.abs(h - pc), np.abs(lo - pc)]), axis=0)
        atr = pd.Series(tr).rolling(M.ATR_N, min_periods=M.ATR_N).mean().to_numpy()
        ts = df["ts"]
        close_hour = (ts + pd.Timedelta(hours=1)).dt.hour.to_numpy()
        H, N = M.HORIZON_H, len(df)
        span = lw + H + (1 if fallback else 0)
        cand = np.where((close_hour % M.DECISION_EVERY_H == 0) & ~np.isnan(atr))[0]
        cand = cand[cand + span < N]
        t_ns = ts.to_numpy().astype("datetime64[ns]").astype("int64")
        cand = cand[(t_ns[cand + span] - t_ns[cand]) == span * 3_600_000_000_000]
        a = atr[cand]
        p0 = o[cand + 1]
        out = {"symbol": sym, "ts": ts.to_numpy()[cand]}
        for name, side in (("long", 1), ("short", -1)):
            lim = p0 - side * k * a
            wf = cand[:, None] + np.arange(1, lw + 1)[None, :]
            through = (lo[wf] <= (lim * (1 - LIM_TICK_BPS / 1e4))[:, None]) if side > 0 else (h[wf] >= (lim * (1 + LIM_TICK_BPS / 1e4))[:, None])
            filled = through.any(1)
            jf = np.where(filled, through.argmax(1) + 1, lw)          # offset of the fill bar from the decision bar (1..lw)
            net = np.zeros(len(cand))
            gross = np.zeros(len(cand))
            cost = np.zeros(len(cand))
            reason = np.full(len(cand), -1, dtype=np.int64)
            bars = np.full(len(cand), lw, dtype=np.int64)
            f = np.flatnonzero(filled)
            if len(f):
                fb = cand[f] + jf[f]                                   # absolute index of the fill bar
                win = fb[:, None] + np.arange(0, H)[None, :]
                Ob, Hh, Lb, Cb = o[win].copy(), h[win].copy(), lo[win].copy(), c[win].copy()
                e = lim[f]
                Ob[:, 0] = e
                if side > 0:
                    Hh[:, 0] = e                                       # no target credit on the fill bar
                else:
                    Lb[:, 0] = e
                px, j, rs = M.bracket_outcome(Ob, Hh, Lb, Cb, e, a[f], side, sl_atr=sl, tp_atr=tp)
                risk = sl * a[f]
                g = side * (px - e) / risk
                per_r = ((np.abs(e) + np.abs(px)) / 2.0) / risk
                w = FUNDING_WINDOW_HOURS * 3600.0
                t_in, t_out = t_ns[fb] / 1e9, t_ns[fb + j - 1] / 1e9 + 3600.0
                nwin = np.floor(t_out / w) - np.floor(t_in / w)
                cst = per_r * (MAKER_BPS + TAKER_BPS + slip_bps / 2.0 + fund_bps * nwin) / 1e4
                gross[f], cost[f], net[f] = g, cst, g - cst
                reason[f], bars[f] = rs.astype(np.int64), jf[f] + j - 1
            u = np.flatnonzero(~filled) if fallback else np.array([], dtype=int)
            if len(u):
                eb = cand[u] + lw + 1                                  # market fallback at the open of the bar after the window
                win = eb[:, None] + np.arange(0, H)[None, :]
                e = o[eb]
                px, j, rs = M.bracket_outcome(o[win], h[win], lo[win], c[win], e, a[u], side, sl_atr=sl, tp_atr=tp)
                risk = sl * a[u]
                g = side * (px - e) / risk
                per_r = ((np.abs(e) + np.abs(px)) / 2.0) / risk
                w = FUNDING_WINDOW_HOURS * 3600.0
                t_in, t_out = t_ns[eb] / 1e9, t_ns[eb + j - 1] / 1e9 + 3600.0
                nwin = np.floor(t_out / w) - np.floor(t_in / w)
                cst = per_r * (2 * TAKER_BPS + slip_bps + fund_bps * nwin) / 1e4
                gross[u], cost[u], net[u] = g, cst, g - cst
                reason[u], bars[u] = 10 + rs.astype(np.int64), lw + j
            out |= {f"net_{name}": net, f"gross_{name}": gross, f"cost_{name}": cost, f"reason_{name}": reason, f"bars_{name}": bars}
        rows.append(pd.DataFrame(out))
    alt = pd.concat(rows, ignore_index=True)
    alt["ts"] = pd.to_datetime(alt["ts"], utc=True)
    m = tab[["symbol", "ts"]].reset_index().merge(alt, on=["symbol", "ts"], how="left").set_index("index")
    return m.drop(columns=["symbol", "ts"])


def regime_weights(train: pd.DataFrame, test_start: pd.Timestamp, placebo_seed: int | None = None, bw: float = RSW_BW) -> tuple[np.ndarray, dict]:
    """Gaussian-kernel weights of each training row's regime state to the state just before the test fold. Point-in-time: the reference uses
    only rows strictly before test_start (the last RSW_REF_DAYS of the training window). ``placebo_seed``: states permuted across timestamps."""
    st = train[RSW_STATE].astype(float)
    mu, sd = st.mean(), st.std(ddof=0).replace(0, 1.0)
    z = ((st - mu) / sd).to_numpy()
    ts = pd.to_datetime(train["ts"], utc=True)
    if placebo_seed is not None:                       # permute WHOLE timestamps (all symbols share the market state at a ts)
        uts = np.sort(ts.unique())
        perm = pd.Series(np.random.default_rng(placebo_seed).permutation(uts), index=uts)
        lut = pd.DataFrame(z, columns=RSW_STATE).assign(ts=ts.to_numpy()).drop_duplicates("ts").set_index("ts")
        z = lut.reindex(perm.reindex(ts.to_numpy()).to_numpy()).to_numpy()
    ref_mask = (ts >= test_start - pd.Timedelta(days=RSW_REF_DAYS)).to_numpy()
    ref = np.nanmean(((st[ref_mask] - mu) / sd).to_numpy(), axis=0) if ref_mask.any() else np.zeros(len(RSW_STATE))
    d2 = np.nansum((z - ref) ** 2, axis=1)
    w = np.exp(-d2 / (2.0 * bw * bw))
    w = np.where(np.isfinite(w), w, 0.0)
    w = w / w.mean() if w.mean() > 0 else np.ones(len(w))
    return w, {"ref_state": dict(zip(RSW_STATE, np.round(ref, 4).tolist())), "eff_n_share": float((w.sum() ** 2 / (w ** 2).sum()) / len(w))}


def fit_predict_w(train: pd.DataFrame, test: pd.DataFrame, w: np.ndarray, n_jobs: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    """M.fit_predict with per-row sample weights (same FEATURES and LGB_PARAMS)."""
    import lightgbm as lgb
    params = M.LGB_PARAMS if n_jobs is None else {**M.LGB_PARAMS, "n_jobs": n_jobs}
    out = []
    for side in ("long", "short"):
        m = lgb.LGBMRegressor(**params)
        m.fit(train[M.FEATURES], train[f"net_{side}"], sample_weight=w)
        # provenance: predict -- LGBMRegressor.predict is the regressed net R of that side, not a probability
        out.append(m.predict(test[M.FEATURES]))
    return out[0], out[1]


def regime_cells(taken: pd.DataFrame, test: pd.DataFrame) -> dict:
    """Net R per BTC regime cell (30d trend sign x vol percentile above / below 0.5) of the taken decisions. Reported, never gating."""
    if taken.empty:
        return {}
    st = test.drop_duplicates("ts").set_index("ts")[["btc_ret720", "btc_vol_pct90d"]]
    s = st.reindex(pd.to_datetime(taken.ts, utc=True))
    cell = np.where(s.btc_ret720.to_numpy() > 0, "up", "down").astype(object) + np.where(s.btc_vol_pct90d.to_numpy() >= 0.5, "_hivol", "_lovol")
    g = pd.Series(taken.net_r.to_numpy()).groupby(cell)
    return {k: {"n": int(v.count()), "mean_net_r": float(v.mean())} for k, v in g}


# ------------------------------------------------------------------------------------------------ calibration
def calibrated_predict(train: pd.DataFrame, pl: np.ndarray, ps: np.ndarray, n_jobs: int | None = None,
                       blocks: int = CALIB_BLOCKS, recent_only: bool = False) -> tuple[np.ndarray, np.ndarray, dict]:
    """Cross-fitted isotonic calibration: the training window is cut into ``blocks`` time blocks; each block is scored by the recipe fitted on the
    other blocks (rows within the label horizon of the block's edges are dropped from that fit), the out-of-fold predictions are mapped to realised
    net R by an increasing isotonic fit per side, and the map is applied to the full-train predictions ``pl`` / ``ps`` of the test rows."""
    from sklearn.isotonic import IsotonicRegression
    tr = train.sort_values("ts")
    edges = np.array_split(np.arange(len(tr)), blocks)
    hz = pd.Timedelta(hours=M.HORIZON_H + 1)
    oof = {"long": np.full(len(tr), np.nan), "short": np.full(len(tr), np.nan)}
    for idx in edges:
        if len(idx) == 0:
            continue
        t0, t1 = tr.ts.iloc[idx[0]], tr.ts.iloc[idx[-1]]
        fit = tr[(tr.ts < t0 - hz) | (tr.ts > t1 + hz)]
        a, b = M.fit_predict(fit, tr.iloc[idx], None, n_jobs)
        oof["long"][idx], oof["short"][idx] = a, b
    out, info = [], {}
    for side, p in (("long", pl), ("short", ps)):
        y = tr[f"net_{side}"].to_numpy()
        ok = np.isfinite(oof[side])
        if recent_only:                       # ev_calib_recent: fit the map on the last time block only (nearest the test fold)
            last = np.zeros(len(tr), bool)
            last[edges[-1]] = True
            ok &= last
        iso = IsotonicRegression(increasing=True, out_of_bounds="clip").fit(oof[side][ok], y[ok])
        # provenance: predict -- IsotonicRegression.predict maps a regressed net R to the calibrated expected net R (R units), not a probability
        out.append(iso.predict(p))
        # provenance: predict -- the same isotonic map on the out-of-fold regressed net R: calibrated expected net R in R units
        info[side] = {"oof_n": int(ok.sum()), "max_calibrated": float(np.max(iso.predict(oof[side][ok]))),
                      "share_test_ev_pos": float(np.mean(out[-1] > EV_TAU))}
    return out[0], out[1], info


# ------------------------------------------------------------------------------------------------ the fold loop
def years_and_folds(cat: dict, folds: list[dict], arm: str, ref: str = "base") -> tuple[int, dict, int]:
    fb = sum(1 for f in folds if f.get(arm) and f[arm]["all"]["mean_net_r"] is not None and f[ref]["all"]["mean_net_r"] is not None
             and f[arm]["all"]["mean_net_r"] > f[ref]["all"]["mean_net_r"])
    yearly = {}
    for y in sorted({pd.Timestamp(f["test_start"]).year for f in folds}):
        a_ = cat[arm][pd.to_datetime(cat[arm].ts, utc=True).dt.year == y]
        b_ = cat[ref][pd.to_datetime(cat[ref].ts, utc=True).dt.year == y]
        yearly[str(y)] = float(a_.net_r.mean() - b_.net_r.mean()) if len(a_) and len(b_) else None
    return fb, yearly, sum(1 for v in yearly.values() if v is not None and v > 0)


def fit_lim_chooser(train: pd.DataFrame, fixed: pd.DataFrame, lim: pd.DataFrame, n_jobs: int | None = None):
    """lim_choose's delta regressor, fitted on TRAIN decisions only: one row per (decision, side) with M.FEATURES + side (+1 long / -1 short),
    target = limit net R - market net R for that side (an unfilled limit is 0 R), rows with a missing label dropped."""
    import lightgbm as lgb
    X0 = train[list(M.FEATURES)].to_numpy(float)
    Xs, ys = [], []
    for sd, sg in (("long", 1.0), ("short", -1.0)):
        y = lim[f"net_{sd}"].to_numpy(float) - fixed[f"net_{sd}"].to_numpy(float)
        ok = np.isfinite(y)
        Xs.append(np.column_stack([X0[ok], np.full(ok.sum(), sg)]))
        ys.append(y[ok])
    m = lgb.LGBMRegressor(objective="huber", n_jobs=n_jobs or 4, **LIMC_PARAMS)
    m.fit(np.vstack(Xs), np.concatenate(ys))
    return m


def choose_rows(mk: pd.DataFrame, lim_df: pd.DataFrame, use: np.ndarray) -> pd.DataFrame:
    """Per decision: the limit outcome where ``use`` else the market outcome (same rows, same sides)."""
    out = mk.copy()
    for c in ("net_r", "gross_r", "cost_r", "reason"):
        out[c] = np.where(use, lim_df[c].to_numpy(), mk[c].to_numpy())
    return out


def clf_predict(train: pd.DataFrame, test: pd.DataFrame, n_jobs: int | None = None) -> tuple[np.ndarray, np.ndarray, dict]:
    """clf_target: per side P(net R > 0) from a LightGBM classifier (M.LGB_PARAMS, M.FEATURES), returned as EDGE scores p - p* so the
    sequential policy's 'better side, > tau' rule with tau 0 trades a side iff p > p* (its training breakeven probability)."""
    import lightgbm as lgb
    params = M.LGB_PARAMS if n_jobs is None else {**M.LGB_PARAMS, "n_jobs": n_jobs}
    out, info = [], {}
    for side in ("long", "short"):
        y = train[f"net_{side}"].to_numpy()
        win, loss = y[y > 0], y[y <= 0]
        p_star = float(np.mean(np.abs(loss)) / (np.mean(win) + np.mean(np.abs(loss)))) if len(win) and len(loss) else 1.0
        m = lgb.LGBMClassifier(**params)
        m.fit(train[M.FEATURES], (y > 0).astype(int))
        # provenance: predict -- LGBMClassifier.predict_proba[:, 1] is P(net R > 0) of that side; the score is that probability minus p*
        p = m.predict_proba(test[M.FEATURES])[:, 1]
        out.append(p - p_star)
        info[side] = {"p_star": round(p_star, 4), "train_win_rate": round(float((y > 0).mean()), 4), "test_share_above_p_star": round(float((p > p_star).mean()), 4)}
    return out[0], out[1], info


def weekly_series(cat: dict[str, pd.DataFrame]) -> dict:
    """Per-configuration per-ISO-week SUM of net R (the T x N matrix PBO/CSCV needs; design
    docs/research/measure-read-ledger-pbo-design-2026-11-28.md § 4, row MEASURE-READ-LEDGER-PBO).

    One column per taken-trade set in ``cat`` that is ONE configuration. Pooled random-control draws
    (``control``, DRAWS concatenated) are not a configuration and are left out. Week = ISO week of the
    entry ``ts`` (the se_week_clustered unit). A week where a configuration took no trade is 0.0 R,
    stated in ``zero_fill``; a configuration absent from the run is absent, never zero-filled."""
    cols = {k: v for k, v in cat.items() if k != "control" and isinstance(v, pd.DataFrame) and "net_r" in v and "ts" in v}
    weeks: set[str] = set()
    per: dict[str, pd.Series] = {}
    for k, v in cols.items():
        ts = pd.to_datetime(v["ts"], utc=True)
        iso = ts.dt.isocalendar()
        key = iso["year"].astype(str) + "-W" + iso["week"].astype(str).str.zfill(2)
        per[k] = v["net_r"].groupby(key.to_numpy()).sum()
        weeks |= set(per[k].index)
    order = sorted(weeks)
    return {"schema": "weekly_net_r/1", "period": "iso_week_of_entry", "zero_fill": "a week with no trade for a config is 0.0",
            "configs": sorted(per), "weeks": order,
            "matrix": {k: [round(float(per[k].get(w, 0.0)), 6) for w in order] for k in sorted(per)},
            "n_trades": {k: int(len(cols[k])) for k in sorted(per)}}


def run_arm(tab: pd.DataFrame, arm: str, alt: pd.DataFrame | None = None, n_jobs: int | None = None, folds_lim: int | None = None) -> dict:
    bounds = [pd.Timestamp(x, tz="UTC") for x in M.DEV_FOLDS] + [pd.Timestamp(M.HOLDOUT_START, tz="UTC")]
    dev = tab[tab.ts < bounds[-1]]
    pooled: dict[str, list] = {}
    folds, extra = [], []
    for fi, (a, b) in enumerate(itertools.pairwise(bounds)):
        if folds_lim is not None and fi >= folds_lim:
            break
        test = dev[(dev.ts >= a) & (dev.ts < b - pd.Timedelta(hours=M.HORIZON_H + 1))]
        if test.empty:
            continue
        train = M.purge_train(dev, a)
        base_train = train.assign(net_long=train["netf_long"], net_short=train["netf_short"]) if arm == "cost_sym" else train
        pl, ps = M.fit_predict(base_train, test, None, n_jobs)
        seq = Seq(test)
        tk = {"base": seq.run(pl, ps)}
        rng = np.random.default_rng(SEED + fi)
        info: dict = {"test_start": str(a.date())}
        if arm == "long_mute":
            mute = (test.btc_ret168.to_numpy() < 0) & (test.btc_vol_pct90d.to_numpy() >= 0.5)
            cand = (pl >= ps) & (pl > TAU)
            rate = float(mute[cand].mean()) if cand.any() else 0.0
            tk["arm"] = seq.run(np.where(mute, -np.inf, pl), ps)
            tk["control"] = pd.concat([seq.run(np.where(rng.random(len(pl)) < rate, -np.inf, pl), ps) for _ in range(DRAWS)], ignore_index=True)
            tk["short_only"] = seq.run(np.full(len(pl), -np.inf), ps)
            tk["long_tau_020"] = seq.run(np.where(pl > 0.20, pl, -np.inf), ps)
            info |= {"mute_rate_of_long_candidates": rate, "rows_in_mute_cell": float(mute.mean())}
        elif arm in META_ARMS:
            side_te = test.ret_168.to_numpy() > 0
            ones = np.ones(len(test))
            rule_l, rule_s = np.where(side_te, ones, -np.inf), np.where(~side_te, ones, -np.inf)
            tk["rule_always"] = seq.run(rule_l, rule_s)
            proba = meta_take_proba(train, test, linear=arm != "meta_rule_gbdt")
            thr = meta_train_prevalence(train) if arm == META_BASE_ARM else META_P
            take = proba > thr
            tk["arm"] = seq.run(np.where(take, rule_l, -np.inf), np.where(take, rule_s, -np.inf))
            rate = float(take.mean()) if len(take) else 0.0
            tk["control"] = pd.concat([seq.run(np.where(r, rule_l, -np.inf), np.where(r, rule_s, -np.inf))
                                       for r in (rng.random(len(take)) < rate for _ in range(DRAWS))], ignore_index=True)
            info |= {"take_rate": rate, "rule_long_share": float(side_te.mean()), "take_threshold": float(thr),
                     "proba_max": float(np.max(proba)) if len(proba) else None, "proba_median": float(np.median(proba)) if len(proba) else None}
        elif arm in MLP_ARMS:
            ml_l, ml_s = mlp_predict(train, test)
            tk["arm"] = seq.run(ml_l, ml_s)
            pb_l, pb_s = mlp_predict(train, test, placebo_seed=SEED + fi)
            tk["control"] = seq.run(pb_l, pb_s)
            info |= {"mlp_pred_std_long": float(np.std(ml_l)), "mlp_pred_std_short": float(np.std(ml_s))}
        elif arm in RESID_ARMS:
            # V2-C: the coin + opposite-BTC-hedge pair (labels `alt`, risk unit = the recipe's), ridge on the long-side pair gross R; trade
            # |pred| > tau (train-span quantile) on side sign(pred). Control: the SAME entries, a random side. Baseline: the recipe (`base`).
            pred, tau = resid_predict(train, test, alt.loc[train.index, "resid_gross_long"].to_numpy(float), q=RESID_QS[arm])
            seq_pair = Seq(test, alt.loc[test.index])
            tk["arm"] = seq_pair.run(pred, -pred, tau=tau)
            absp = np.abs(pred)
            tk["control"] = pd.concat([seq_pair.run(np.where(r, absp, -absp), np.where(r, -absp, absp), tau=tau)
                                       for r in (rng.random(len(pred)) < 0.5 for _ in range(DRAWS))], ignore_index=True)
            info |= {"tau": tau, "take_rate": float((absp > tau).mean()) if len(absp) else 0.0,
                     "beta_median": float(np.nanmedian(alt.loc[test.index, "beta"])), "pred_std": float(np.std(pred))}
        elif arm in ABSTAIN_ARMS:
            side_te = test.ret_168.to_numpy() > 0
            ones = np.ones(len(test))
            rule_l, rule_s = np.where(side_te, ones, -np.inf), np.where(~side_te, ones, -np.inf)
            tk["rule_always"] = seq.run(rule_l, rule_s)
            take = abstain_scores(train, test) > 0.0
            tk["arm"] = seq.run(np.where(take, rule_l, -np.inf), np.where(take, rule_s, -np.inf))
            rate = float(take.mean()) if len(take) else 0.0
            tk["control"] = pd.concat([seq.run(np.where(r, rule_l, -np.inf), np.where(r, rule_s, -np.inf))
                                       for r in (rng.random(len(take)) < rate for _ in range(DRAWS))], ignore_index=True)
            info |= {"take_rate": rate, "rule_long_share": float(side_te.mean())}
        elif arm in XS_ARMS:
            # train-only sign of the raw ret_24 baseline (momentum +1 / reversal -1), chosen on the TRAIN book's net R
            tr_mom = xs_book(train, train.ret_24.to_numpy())
            sign = 1.0 if (tr_mom.net_r.sum() if len(tr_mom) else 0.0) >= 0 else -1.0
            tk["xs_baseline"] = xs_book(test, sign * test.ret_24.to_numpy())
            tk["arm"] = xs_book(test, xs_scores(train, test, ridge=arm == "xs_rank_ridge"))
            tk["control"] = pd.concat([xs_book(test, rng.random(len(test))) for _ in range(DRAWS)], ignore_index=True)
            info |= {"baseline_sign": sign, "book_bars": int(tk["arm"].ts.nunique()) if len(tk["arm"]) else 0}
        elif arm == "long_trend_gate":
            # P2-PR1125-D3 (registered 2026-11-28, RQ-20261128-d3e1-01): a LONG is taken only when the symbol's own 4h
            # trend is aligned (ret_72 > 0: the trailing ~18 four-hour bars are up); shorts unchanged. Control: the same
            # share of long candidates muted at random (as long_mute), so the arm must beat muting that many arbitrary longs.
            mute = ~(test.ret_72.to_numpy() > 0)
            cand = (pl >= ps) & (pl > TAU)
            rate = float(mute[cand].mean()) if cand.any() else 0.0
            tk["arm"] = seq.run(np.where(mute, -np.inf, pl), ps)
            tk["control"] = pd.concat([seq.run(np.where(rng.random(len(pl)) < rate, -np.inf, pl), ps) for _ in range(DRAWS)], ignore_index=True)
            info |= {"mute_rate_of_long_candidates": rate, "rows_trend_not_aligned": float(mute.mean())}
        elif arm in SIDE_TAU_ARMS:
            # W4: long tau = k x TAU (k 1.5 / 2.0), short tau unchanged. Control: the same share of long candidates muted at random.
            tau_l = SIDE_TAU_ARMS[arm] * TAU
            mute = ~(pl > tau_l)
            cand = (pl >= ps) & (pl > TAU)
            rate = float(mute[cand].mean()) if cand.any() else 0.0
            tk["arm"] = seq.run(np.where(mute, -np.inf, pl), ps)
            tk["control"] = pd.concat([seq.run(np.where(rng.random(len(pl)) < rate, -np.inf, pl), ps) for _ in range(DRAWS)], ignore_index=True)
            info |= {"long_tau": tau_l, "short_tau": TAU, "mute_rate_of_long_candidates": rate}
        elif arm == "regime_heads":
            up_tr = train.btc_ret168.to_numpy() >= 0
            up_te = test.btc_ret168.to_numpy() >= 0
            share = float(up_tr.mean())
            coin = lambda d: (pd.util.hash_pandas_object(pd.Series(pd.to_datetime(d.ts, utc=True).astype("int64")), index=False)  # noqa: E731
                              .to_numpy() % 10_000 / 10_000.0) < share
            arms_p = {}
            for name, (mtr, mte) in {"arm": (up_tr, up_te), "control": (coin(train), coin(test))}.items():
                ql, qs = np.zeros(len(test)), np.zeros(len(test))
                for cell in (True, False):
                    if (mte == cell).any():
                        l_, s_ = M.fit_predict(train[mtr == cell], test[mte == cell], None, n_jobs)
                        ql[mte == cell], qs[mte == cell] = l_, s_
                arms_p[name] = (ql, qs)
                tk[name] = seq.run(ql, qs)
            info |= {"train_up_share": share, "test_up_share": float(up_te.mean())}
        elif arm in ("book_feats", "fund_feats", "oi_feats"):
            fcols = {"book_feats": BOOK_FEATURES, "fund_feats": FUND_FEATURES, "oi_feats": OI_FEATURES}[arm]
            info |= {"feature_coverage_train": float(train[fcols].notna().all(axis=1).mean()) if len(train) else None,
                     "feature_coverage_test": float(test[fcols].notna().all(axis=1).mean()) if len(test) else None}
            for name, cols in {"arm": fcols, "control": [f"pb_{c}" for c in fcols]}.items():
                ql, qs = M.fit_predict(train, test, M.FEATURES + cols, n_jobs)
                tk[name] = seq.run(ql, qs)
        elif arm == "sl_wide":
            seq_alt = Seq(test, alt.loc[test.index])
            tk["arm"] = seq_alt.run(pl, ps)
            rb, ra = [], []
            for _ in range(DRAWS):
                side_long = rng.random(len(pl)) < 0.5
                fl, fs = np.where(side_long, 1.0, -1.0), np.where(side_long, -1.0, 1.0)
                rb.append(seq.run(fl, fs, tau=0.0))
                ra.append(seq_alt.run(fl, fs, tau=0.0))
            tk["control_base_bracket"], tk["control"] = pd.concat(rb, ignore_index=True), pd.concat(ra, ignore_index=True)
        elif arm in ("sl_wide_retrain", "sl_xwide_retrain", "sl_xwide_h48_retrain", "h8_retrain"):
            lab = [c for c in alt.columns if c.split("_")[0] in ("net", "gross", "cost", "reason", "bars")]
            tr_alt = train.assign(**{c: alt.loc[train.index, c] for c in lab})
            al, as_ = M.fit_predict(tr_alt, test, None, n_jobs)
            seq_alt = Seq(test, alt.loc[test.index])
            tk["arm"] = seq_alt.run(al, as_)
            rb, ra = [], []
            for _ in range(DRAWS):
                side_long = rng.random(len(pl)) < 0.5
                fl, fs = np.where(side_long, 1.0, -1.0), np.where(side_long, -1.0, 1.0)
                rb.append(seq.run(fl, fs, tau=0.0))
                ra.append(seq_alt.run(fl, fs, tau=0.0))
            tk["control_base_bracket"], tk["control"] = pd.concat(rb, ignore_index=True), pd.concat(ra, ignore_index=True)
        elif arm in ("volsl_retrain", "rsz_xwide"):
            alt_f, alt2 = alt   # never rebind `alt`: it is the per-run (fixed, vol) pair every fold unpacks (f1a0-14 run 45532031095 died at fold 2)
            lab = [c for c in alt_f.columns if c.split("_")[0] in ("net", "gross", "cost", "reason", "bars")]
            tr_fix = train.assign(**{c: alt_f.loc[train.index, c] for c in lab})
            seq_fix = Seq(test, alt_f.loc[test.index])
            fl_, fs_ = M.fit_predict(tr_fix, test, None, n_jobs)
            tk["fixed"] = seq_fix.run(fl_, fs_)
            if arm == "volsl_retrain":
                tr_v = train.assign(**{c: alt2.loc[train.index, c] for c in lab})
                seq_v = Seq(test, alt2.loc[test.index])
                vl, vs = M.fit_predict(tr_v, test, None, n_jobs)
                tk["arm"] = seq_v.run(vl, vs)
                rb, ra = [], []
                for _ in range(DRAWS):
                    side_long = rng.random(len(pl)) < 0.5
                    fl, fs = np.where(side_long, 1.0, -1.0), np.where(side_long, -1.0, 1.0)
                    rb.append(seq_fix.run(fl, fs, tau=0.0))
                    ra.append(seq_v.run(fl, fs, tau=0.0))
                tk["control_base_bracket"], tk["control"] = pd.concat(rb, ignore_index=True), pd.concat(ra, ignore_index=True)
                info["regime_cells"] = {k: regime_cells(tk[k], test) for k in ("fixed", "arm")}
            else:
                fx = tk["fixed"]
                vol = test.drop_duplicates("ts").set_index("ts")["btc_vol24"].reindex(pd.to_datetime(fx.ts, utc=True)).to_numpy()
                med = float(np.nanmedian(train.btc_vol24))
                w = np.clip(med / np.where(np.isfinite(vol) & (vol > 0), vol, med), *RSZ_CAP)
                w = w / w.mean() if len(w) else w
                perms = [w[rng.permutation(len(w))] for _ in range(DRAWS)]     # DRAWS permuted-weight controls (same weights, random bars)
                bs, bb = bar_series(fx, w), bar_series(fx, np.ones(len(fx)))
                info |= {"sharpe_split": sharpe(bs), "sharpe_base": sharpe(bb),
                         "sharpe_random_mean": float(np.nanmean([sharpe(bar_series(fx, pw)) or np.nan for pw in perms]))}
                extra.append((fx, w, perms))
        elif arm in ("lim_paired", "lim_fallback"):
            fixed, lim = alt
            lab = [c for c in fixed.columns if c.split("_")[0] in ("net", "gross", "cost", "reason", "bars")]
            tr_fix = train.assign(**{c: fixed.loc[train.index, c] for c in lab})
            fl_, fs_ = M.fit_predict(tr_fix, test, None, n_jobs)
            mk = Seq(test, fixed.loc[test.index]).run(fl_, fs_)
            tk["fixed"] = mk
            if DECISION_SINK is not None:
                DECISION_SINK.append(mk.assign(fold=fi))
            key = test[["symbol", "ts"]].assign(**{c: lim.loc[test.index, c].to_numpy() for c in lab})
            key["ts"] = pd.to_datetime(key.ts, utc=True)
            m = mk.assign(ts=pd.to_datetime(mk.ts, utc=True)).merge(key, on=["symbol", "ts"], how="left", validate="one_to_one")
            lg = (m.side == "long").to_numpy()
            pick = lambda k: np.where(lg, m[f"{k}_long"].to_numpy(), m[f"{k}_short"].to_numpy())  # noqa: E731
            arm_df = mk.copy()
            arm_df["net_r"], arm_df["gross_r"], arm_df["cost_r"], arm_df["reason"] = pick("net"), pick("gross"), pick("cost"), pick("reason").astype(int)
            tk["arm"] = arm_df
            fill = float(((arm_df.reason >= 0) & (arm_df.reason < 10)).mean()) if len(arm_df) else 0.0
            ctl = []
            for _ in range(DRAWS):
                keep = rng.random(len(mk)) < fill
                c = mk.copy()
                c.loc[~keep, ["net_r", "gross_r", "cost_r"]] = 0.0
                ctl.append(c)
            tk["control"] = pd.concat(ctl, ignore_index=True)
            filled = arm_df[(arm_df.reason >= 0) & (arm_df.reason < 10)]
            info |= {"fill_rate": fill, "filled_mean_net_r": float(filled.net_r.mean()) if len(filled) else None,
                     "market_mean_net_r_same_rows_when_filled": float(mk.net_r.to_numpy()[((arm_df.reason >= 0) & (arm_df.reason < 10)).to_numpy()].mean()) if len(filled) else None,
                     "market_mean_net_r_same_rows_when_unfilled": float(mk.net_r.to_numpy()[((arm_df.reason < 0) | (arm_df.reason >= 10)).to_numpy()].mean())
                     if ((arm_df.reason < 0) | (arm_df.reason >= 10)).any() else None,
                     "fallback_mean_net_r": float(arm_df.net_r[arm_df.reason >= 10].mean()) if (arm_df.reason >= 10).any() else None}
        elif arm == "lim_choose":
            fixed, lim = alt
            lab = [c for c in fixed.columns if c.split("_")[0] in ("net", "gross", "cost", "reason", "bars")]
            tr_fix = train.assign(**{c: fixed.loc[train.index, c] for c in lab})
            fl_, fs_ = M.fit_predict(tr_fix, test, None, n_jobs)
            mk = Seq(test, fixed.loc[test.index]).run(fl_, fs_)
            tk["fixed"] = mk
            chooser = fit_lim_chooser(train, fixed.loc[train.index], lim.loc[train.index], n_jobs)
            key = test[["symbol", "ts"] + list(M.FEATURES)].assign(**{c: lim.loc[test.index, c].to_numpy() for c in lab})
            key["ts"] = pd.to_datetime(key.ts, utc=True)
            m = mk.assign(ts=pd.to_datetime(mk.ts, utc=True)).merge(key, on=["symbol", "ts"], how="left", validate="one_to_one")
            lg = (m.side == "long").to_numpy()
            pick = lambda k: np.where(lg, m[f"{k}_long"].to_numpy(), m[f"{k}_short"].to_numpy())  # noqa: E731
            lim_df = mk.copy()
            lim_df["net_r"], lim_df["gross_r"], lim_df["cost_r"], lim_df["reason"] = pick("net"), pick("gross"), pick("cost"), pick("reason").astype(int)
            # provenance: predict -- the chooser's predicted (limit - market) net R for the side the market arm took; > 0 -> use the limit
            pd_ = chooser.predict(np.column_stack([m[list(M.FEATURES)].to_numpy(float), np.where(lg, 1.0, -1.0)])) if len(m) else np.zeros(0)
            use = pd_ > 0
            tk["arm"] = choose_rows(mk, lim_df, use)
            share = float(use.mean()) if len(use) else 0.0
            tk["control"] = pd.concat([choose_rows(mk, lim_df, rng.random(len(mk)) < share) for _ in range(DRAWS)], ignore_index=True)
            realised = lim_df.net_r.to_numpy() - mk.net_r.to_numpy()
            info |= {"limit_share": share, "pred_delta_mean": float(pd_.mean()) if len(pd_) else None,
                     "corr_pred_realised_delta": float(np.corrcoef(pd_, realised)[0, 1]) if len(pd_) > 2 and np.std(pd_) > 0 else None,
                     "realised_delta_where_limit": float(realised[use].mean()) if use.any() else None,
                     "realised_delta_where_market": float(realised[~use].mean()) if (~use).any() else None,
                     "all_limit_delta": float(realised.mean()) if len(realised) else None}
        elif arm == "lim_xwide":
            fixed, lim = alt
            lab = [c for c in fixed.columns if c.split("_")[0] in ("net", "gross", "cost", "reason", "bars")]
            tr_fix = train.assign(**{c: fixed.loc[train.index, c] for c in lab})
            fl_, fs_ = M.fit_predict(tr_fix, test, None, n_jobs)
            tk["fixed"] = Seq(test, fixed.loc[test.index]).run(fl_, fs_)
            tk["arm"] = Seq(test, lim.loc[test.index]).run(fl_, fs_)
            fill = float((tk["arm"].reason != -1).mean()) if len(tk["arm"]) else 0.0
            fx = fixed.loc[test.index, lab]
            ctl = []
            for _ in range(DRAWS):
                keep = rng.random(len(fx)) < fill
                cc = fx.copy()
                for sd in ("long", "short"):
                    for col in ("net", "gross", "cost"):
                        cc.loc[~keep, f"{col}_{sd}"] = 0.0
                    cc.loc[~keep, f"reason_{sd}"] = -1
                    cc.loc[~keep, f"bars_{sd}"] = LIM_W
                ctl.append(Seq(test, cc).run(fl_, fs_))
            tk["control"] = pd.concat(ctl, ignore_index=True)
            filled = tk["arm"][tk["arm"].reason != -1]
            info |= {"fill_rate": fill, "filled_mean_net_r": float(filled.net_r.mean()) if len(filled) else None,
                     "filled_mean_cost_r": float(filled.cost_r.mean()) if len(filled) else None}
        elif arm in COMBO_ARMS:
            lab = [c for c in alt.columns if c.split("_")[0] in ("net", "gross", "cost", "reason", "bars")]
            tr_alt = train.assign(**{c: alt.loc[train.index, c] for c in lab})
            seq_alt = Seq(test, alt.loc[test.index])
            ul, us = M.fit_predict(tr_alt, test, None, n_jobs)
            w, winfo = regime_weights(tr_alt, a)
            wl, ws = fit_predict_w(tr_alt, test, w, n_jobs)
            pw, _ = regime_weights(tr_alt, a, placebo_seed=SEED + fi)
            ql, qs = fit_predict_w(tr_alt, test, pw, n_jobs)
            mute = ~((test.btc_ret168 if arm == "combo_w49_btc" else test.ret_72).to_numpy() > 0)   # d3e1-01 gate (own ret_72) or the W3 market gate (btc_ret168); a long is muted unless > 0; shorts unchanged
            gate = lambda pl_: np.where(mute, -np.inf, pl_)           # noqa: E731
            tk["uniform_xwide_h48"] = seq_alt.run(ul, us)             # marginal 0: the bracket/horizon change alone
            tk["rsw_only"] = seq_alt.run(wl, ws)                      # marginal 1: + regime weights
            tk["gate_only"] = seq_alt.run(gate(ul), us)               # marginal 2: + long gate on the unweighted heads
            tk["arm"] = seq_alt.run(gate(wl), ws)                     # the combo
            tk["control"] = seq_alt.run(gate(ql), qs)                 # placebo regime weights (permuted states) with the same gate
            info |= {"regime_weights": winfo, "rows_trend_not_aligned": float(mute.mean()),
                     "regime_cells": {k: regime_cells(tk[k], test) for k in ("uniform_xwide_h48", "arm", "control")}}
        elif arm == "rsw_xwide_h48":
            lab = [c for c in alt.columns if c.split("_")[0] in ("net", "gross", "cost", "reason", "bars")]
            tr_alt = train.assign(**{c: alt.loc[train.index, c] for c in lab})
            seq_alt = Seq(test, alt.loc[test.index])
            ul, us = M.fit_predict(tr_alt, test, None, n_jobs)
            w, winfo = regime_weights(tr_alt, a)
            wl, ws = fit_predict_w(tr_alt, test, w, n_jobs)
            pw, _ = regime_weights(tr_alt, a, placebo_seed=SEED + fi)
            ql, qs = fit_predict_w(tr_alt, test, pw, n_jobs)
            tk["uniform"], tk["arm"], tk["control"] = seq_alt.run(ul, us), seq_alt.run(wl, ws), seq_alt.run(ql, qs)
            info |= {"regime_weights": winfo, "regime_cells": {k: regime_cells(tk[k], test) for k in ("uniform", "arm", "control")}}
        elif arm == "clf_target":
            cl, cs, cinfo = clf_predict(train, test, n_jobs)
            info["classifier"] = cinfo
            tk["arm"] = seq.run(cl, cs, tau=0.0)
            nb = tk["base"].side.value_counts()
            na = tk["arm"].side.value_counts()
            rate = {sd: min(1.0, float(na.get(sd, 0)) / float(nb[sd])) if nb.get(sd, 0) else 0.0 for sd in ("long", "short")}
            info["take_rate_vs_base"] = rate
            tk["control"] = pd.concat([seq.run(np.where(rng.random(len(pl)) < rate["long"], pl, -np.inf),
                                               np.where(rng.random(len(ps)) < rate["short"], ps, -np.inf)) for _ in range(DRAWS)], ignore_index=True)
        elif arm in ("ev_calib", "ev_cap3", "ev_calib_recent"):
            cl, cs, cinfo = calibrated_predict(train, pl, ps, n_jobs, recent_only=arm == "ev_calib_recent")
            info["calibration"] = cinfo
            if arm in ("ev_calib", "ev_calib_recent"):
                tk["arm"] = seq.run(cl, cs, tau=EV_TAU)
                nb = tk["base"].side.value_counts()
                na = tk["arm"].side.value_counts()
                rate = {sd: min(1.0, float(na.get(sd, 0)) / float(nb[sd])) if nb.get(sd, 0) else 0.0 for sd in ("long", "short")}
                info["take_rate_vs_base"] = rate
                tk["control"] = pd.concat([seq.run(np.where(rng.random(len(pl)) < rate["long"], pl, -np.inf),
                                                   np.where(rng.random(len(ps)) < rate["short"], ps, -np.inf)) for _ in range(DRAWS)], ignore_index=True)
            else:
                tk["arm"] = M.policy_bar_topk(test, cl, cs, EV_TAU, CAP_K)
                tk["control"] = pd.concat([M.policy_bar_topk(test, cl, cs, EV_TAU, CAP_K, rng=rng) for _ in range(DRAWS)], ignore_index=True)
                tk["calib_uncapped"] = seq.run(cl, cs, tau=EV_TAU)
        elif arm == "ev_lcb":
            mu_l, sd_l, mu_s, sd_s = fit_seed_ensemble(train, test, pl, ps, n_jobs)
            cal, lcb = lcb_predict(train, {"long": mu_l, "short": mu_s}, {"long": sd_l, "short": sd_s}, n_jobs)
            info["lcb"] = lcb.pop("_info")
            tk["arm"] = seq.run(lcb["long"], lcb["short"], tau=EV_TAU)
            tk["calib_k0"] = seq.run(cal["long"], cal["short"], tau=EV_TAU)          # marginal: z = 0 (ev_calib on the ensemble mean)
            tk["ens_mean"] = seq.run(mu_l, mu_s)                                      # marginal: the raw ensemble mean under the recipe's tau
            nb, na = tk["base"].side.value_counts(), tk["arm"].side.value_counts()
            rate = {sd: min(1.0, float(na.get(sd, 0)) / float(nb[sd])) if nb.get(sd, 0) else 0.0 for sd in ("long", "short")}
            info["take_rate_vs_base"] = rate
            tk["control"] = pd.concat([seq.run(np.where(rng.random(len(pl)) < rate["long"], pl, -np.inf),
                                               np.where(rng.random(len(ps)) < rate["short"], ps, -np.inf)) for _ in range(DRAWS)], ignore_index=True)
        elif arm == "cost_sym":
            al, as_ = M.fit_predict(train, test, None, n_jobs)                       # trained on the per-symbol-cost labels (net_*)
            tk["arm"] = seq.run(al, as_)
            tk["control"] = tk["base"]
        elif arm in ("base_regime_cells", "base_window_dist", "base_margin"):
            tk["arm"] = tk["base"]
            tk["control"] = tk["base"]
            info["fold_index"] = fi
        elif arm == "bar_split":
            base = tk["base"]
            w = split_weights(base)
            ctl_w = [split_weights(base, rng) for _ in range(DRAWS)]
            bs, bb = bar_series(base, w), bar_series(base, np.ones(len(base)))
            info |= {"sharpe_split": sharpe(bs), "sharpe_base": sharpe(bb),
                     "sharpe_random_mean": float(np.nanmean([sharpe(bar_series(base, cw)) or np.nan for cw in ctl_w]))}
            extra.append((base, w, ctl_w))
        for k, v in tk.items():
            pooled.setdefault(k, []).append(v)
            info[k] = M.split_by_side(v)
        folds.append(info)
        print(json.dumps({"fold": info["test_start"]} | {k: (info[k]["all"]["n"], info[k]["all"]["mean_net_r"]) for k in tk}), flush=True)
    cat = {k: pd.concat(v, ignore_index=True) for k, v in pooled.items()}
    res = {"arm": arm, "folds": folds, "pooled": {k: M.split_by_side(v) | {"bar_risk": M.bar_risk(v)} for k, v in cat.items()},
           "_series": weekly_series(cat)}
    if arm in ("base_regime_cells", "base_window_dist", "base_margin"):
        st = dev.drop_duplicates("ts").set_index("ts")[["btc_ret720", "btc_dist_sma1200"]]
        b = cat["base"].copy()
        sx = st.reindex(pd.to_datetime(b.ts, utc=True))
        ok = sx.btc_ret720.notna().to_numpy() & sx.btc_dist_sma1200.notna().to_numpy()
        b = b.assign(cell=np.where((sx.btc_ret720.to_numpy() < 0) & (sx.btc_dist_sma1200.to_numpy() < 0), "bear", "nonbear"),
                     wk=pd.to_datetime(b.ts, utc=True).dt.strftime("%G-W%V"), yr=pd.to_datetime(b.ts, utc=True).dt.year)[ok]
        # fold index by DatetimeIndex comparison (an int64 view is unit-dependent: pandas 3 holds ms, Timestamp.value is ns, so every row landed in fold 0)
        fold_of = pd.Series(np.searchsorted(pd.DatetimeIndex(bounds[1:-1]), pd.DatetimeIndex(pd.to_datetime(b.ts, utc=True)), side="right"), index=b.index)
        b = b.assign(fold=fold_of)

        def cell(df):
            r = df.net_r.to_numpy()
            return {"n": int(len(r)), "mean": float(r.mean()) if len(r) else None, "se_wk": M._wk_se(r, df.wk.to_numpy())}
        cells = {sd: {c: cell(b[(b.side == sd) & (b.cell == c)]) for c in ("bear", "nonbear")} for sd in ("long", "short")}

        def gap_pos(col):
            out = {}
            for k, g in b[b.side == "long"].groupby(col):
                lo, hi = g[g.cell == "bear"], g[g.cell == "nonbear"]
                if len(lo) >= 30 and len(hi) >= 30:
                    out[str(k)] = float(hi.net_r.mean() - lo.net_r.mean())
            return out
        fgap, ygap = gap_pos("fold"), gap_pos("yr")
        # DESCRIPTIVE, never graded: per-symbol cells + the long share of taken decisions in each cell, pooled over the 5 symbols the live
        # ml_entry book trades (bybit_2 / bybit_portfolio) and over every symbol (b8d2-01: is the live 53%-long-in-bear a recipe property?)
        live5 = ["BTCUSDT", "ETHUSDT", "XRPUSDT", "ADAUSDT", "SOLUSDT"]

        def mix(df):
            out = {}
            for c in ("bear", "nonbear"):
                g = df[df.cell == c]
                nl = int((g.side == "long").sum())
                out[c] = {"n": int(len(g)), "n_long": nl, "long_share": (nl / len(g)) if len(g) else None,
                          "long_mean_net_r": float(g[g.side == "long"].net_r.mean()) if nl else None,
                          "short_mean_net_r": float(g[g.side == "short"].net_r.mean()) if (len(g) - nl) else None}
            return out
        by_symbol = {sym: mix(g) for sym, g in b.groupby("symbol")}
        mix_live5, mix_all = mix(b[b.symbol.isin(live5)]), mix(b)
        v, why, gstats = regime_dev_verdict(cells["long"]["bear"], cells["long"]["nonbear"], sum(1 for x in fgap.values() if x > 0),
                                            sum(1 for x in ygap.values() if x > 0))
        if arm == "base_margin":
            md = margin_distribution(b)
            res |= {"margin_dist": md, "verdict": "indeterminate", "why": "DESCRIPTIVE: grades nothing (RULE-RQ20261203-DEV-MARGIN-DIST-DESCRIPTIVE)",
                    "n": int(len(b)), "rule": {"id": "RULE-RQ20261203-DEV-MARGIN-DIST-DESCRIPTIVE"}, "control_gates": False, "diffs": {},
                    "folds_better": 0, "n_folds": len(folds), "years_positive": 0, "cells": cells}
            return res
        if arm == "base_window_dist":
            wd = window_distribution(b)
            res |= {"window_dist": wd, "verdict": "indeterminate", "why": "DESCRIPTIVE: grades nothing (RULE-RQ20261203-DEV-WINDOW-DIST-DESCRIPTIVE)",
                    "n": wd.get("n_decisions", 0), "rule": {"id": "RULE-RQ20261203-DEV-WINDOW-DIST-DESCRIPTIVE"}, "control_gates": False, "diffs": {},
                    "folds_better": 0, "n_folds": len(folds), "years_positive": 0, "cells": cells}
            return res
        res |= {"cells": cells, "gap_stats": gstats, "mix_live5": mix_live5, "mix_all": mix_all, "mix_by_symbol": by_symbol, "fold_gap": fgap, "year_gap": ygap, "rows_without_regime_state": int((~ok).sum()),
                "verdict": v, "why": why, "n": int((b.side == "long").sum()), "rule": REGIME_DEV_RULE, "control_gates": False,
                "diffs": {}, "folds_better": sum(1 for x in fgap.values() if x > 0), "n_folds": len(folds), "years_positive": sum(1 for x in ygap.values() if x > 0)}
        return res
    if arm in ("bar_split", "rsz_xwide"):
        base = cat["base"] if arm == "bar_split" else cat["fixed"]
        w = np.concatenate([e[1] for e in extra])
        ctl = pd.concat([e[0] for e in extra for _ in range(DRAWS)], ignore_index=True)
        ctl_w = np.concatenate([cw for e in extra for cw in e[2]]) / DRAWS
        d = wdiff(base, w, base, np.ones(len(base)))
        bs, bb = bar_series(base, w), bar_series(base, np.ones(len(base)))
        mean_k = float(len(base) / len(bb))
        rnd = [sharpe(bar_series(e[0], cw)) for e in extra for cw in e[2]]
        sh = {"n_bars": len(bb), "split": sharpe(bs), "base": sharpe(bb), "random": float(np.nanmean([x for x in rnd if x is not None]))}
        dd = {"split_max_dd_r": max_dd(bs), "base_max_dd_r_full": max_dd(bb), "base_max_dd_r_matched_mean_risk": max_dd(bb / mean_k),
              "mean_entries_per_bar": mean_k}
        dd["ratio"] = dd["split_max_dd_r"] / dd["base_max_dd_r_matched_mean_risk"] if dd["base_max_dd_r_matched_mean_risk"] > 0 else float("inf")
        folds_sh = sum(1 for f in folds if f["sharpe_split"] is not None and f["sharpe_base"] is not None and f["sharpe_split"] > f["sharpe_base"])
        v, why = split_verdict(d, sh, dd, folds_sh, SPLIT_RULE if arm == "bar_split" else RSZ_RULE)
        _ = ctl, ctl_w
        res |= {"diffs": {"split_vs_base_per_1R": d}, "bar_sharpe": sh, "drawdown": dd, "folds_sharpe_better": folds_sh,
                "verdict": v, "why": why, "n": len(bb), "rule": SPLIT_RULE if arm == "bar_split" else RSZ_RULE}
        return res
    ref = "rule_always" if arm in META_ARMS + ABSTAIN_ARMS else "xs_baseline" if arm in XS_ARMS else "uniform" if arm == "rsw_xwide_h48" else ("fixed" if arm in ("volsl_retrain", "lim_xwide", "lim_paired", "lim_fallback", "lim_choose") else "base")      # rsw: the one factor is the weighting, so the comparator is the same recipe unweighted
    diffs = {"vs_base": M.arm_diff(cat["arm"], cat[ref]), "vs_control": M.arm_diff(cat["arm"], cat["control"])}
    if arm == "rsw_xwide_h48":
        diffs["uniform_vs_registered_base"] = M.arm_diff(cat["uniform"], cat["base"])
    if arm in ("sl_wide", "sl_wide_retrain", "sl_xwide_retrain", "sl_xwide_h48_retrain", "volsl_retrain", "h8_retrain"):
        diffs["control_alt_vs_base_bracket"] = M.arm_diff(cat["control"], cat["control_base_bracket"])
    fb, yearly, ys = years_and_folds(cat, folds, "arm", ref)
    ctl_gates = arm not in ("sl_wide", "sl_wide_retrain", "sl_xwide_retrain", "sl_xwide_h48_retrain", "volsl_retrain", "lim_fallback", "h8_retrain")
    rule = MLP_RULE if arm in MLP_ARMS else (RESID_RULE if arm == "resid_pair" else RESID_RULE_D) if arm in RESID_ARMS else ABSTAIN_RULE if arm in ABSTAIN_ARMS else META_RULE if arm in META_ARMS + XS_ARMS else LEVER
    if arm in COMBO_ARMS:
        diffs["marginals_vs_base"] = {k: M.arm_diff(cat[k], cat["base"]) for k in ("uniform_xwide_h48", "rsw_only", "gate_only")}
        diffs["arm_vs_uniform_xwide_h48"] = M.arm_diff(cat["arm"], cat["uniform_xwide_h48"])
        rule = W2B_RULE if arm == "combo_w49_btc" else W2_RULE
        ctl_gates = False
        v, why = w_verdict(diffs, fb, ys, rule)
    elif arm == "ev_lcb":
        for k in ("calib_k0", "ens_mean"):
            diffs[f"{k}_vs_base"] = M.arm_diff(cat[k], cat["base"])
        calib = calibration_clause(cat["arm"])
        diffs["calibration_clause"] = calib
        ctl_gates, rule = False, EV_LCB_RULE
        v, why = lcb_verdict(diffs, fb, ys, calib)
    elif arm == "cost_sym":
        ctl_gates, rule = False, COST_SYM_RULE
        v, why = w_verdict(diffs, fb, ys, COST_SYM_RULE)
    elif arm in SIDE_TAU_ARMS:
        ctl_gates, rule = False, W_RULE
        v, why = w_verdict(diffs, fb, ys)
    else:
        v, why = M.lever_verdict(diffs, fb, ys, rule=rule, control="vs_control" if ctl_gates else None)
    res |= {"diffs": diffs, "folds_better": fb, "n_folds": len(folds), "yearly_delta": yearly, "years_positive": ys,
            "verdict": v, "why": why, "n": diffs["vs_base"]["n_a"], "rule": rule, "control_gates": ctl_gates}
    return res


def build(cache: Path, arm: str) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    syms = M.universe()
    if arm == "cost_sym":
        ctab, cinfo = cost_sym_table(cache, syms)
        print(json.dumps({"cost_sym": {k: (v if k != "dropped" else len(v)) for k, v in cinfo.items() if k != "costed_symbols"} | {"n_costed": len(cinfo["costed_symbols"])}}), flush=True)
        return ctab, None
    tab = M.build_table(cache, syms)
    alt = None
    if arm in ("long_mute", "regime_heads", "abstain_state"):
        tab = pd.concat([tab.reset_index(drop=True), M.regime_columns(cache, syms, tab)[M.REGIME_FEATURES]], axis=1)
        tab = tab.dropna(subset=["btc_ret168", "btc_vol_pct90d"]).reset_index(drop=True)
    if arm == "oi_feats":
        tab = tab.reset_index(drop=True)
        oc = oi_columns(cache, syms, tab)
        have = oc.notna().any(axis=1).to_numpy()
        pb = pd.DataFrame(np.nan, index=oc.index, columns=OI_FEATURES)
        if have.any():
            sub = tab[have].reset_index(drop=True)
            pb.loc[have, OI_FEATURES] = shuffle_ts(sub, oc[have].reset_index(drop=True)).to_numpy()
        tab = pd.concat([tab, oc, pb.add_prefix("pb_")], axis=1)
    if arm == "fund_feats":
        tab = tab.reset_index(drop=True)
        fc = fund_columns(cache, syms, tab)
        ok = fc[["fund", "fund_ma3d", "fund_z"]].notna().all(axis=1).to_numpy()
        tab, fc = tab[ok].reset_index(drop=True), fc[ok].reset_index(drop=True)
        tab = pd.concat([tab, fc, shuffle_ts(tab, fc).add_prefix("pb_")], axis=1)
    if arm == "book_feats":
        bc = book_columns(tab)
        pb = shuffle_ts(tab, bc).add_prefix("pb_")
        tab = pd.concat([tab.reset_index(drop=True), bc, pb], axis=1)
    if arm in ("volsl_retrain", "rsz_xwide"):
        tab = pd.concat([tab.reset_index(drop=True), M.regime_columns(cache, syms, tab)[M.REGIME_FEATURES]], axis=1)
        tab = tab.dropna(subset=["btc_vol_pct90d"]).reset_index(drop=True)
        fixed = alt_labels(cache, syms, tab, SL_XWIDE, TP_XWIDE)
        vp = tab.drop_duplicates("ts").set_index(pd.to_datetime(tab.drop_duplicates("ts").ts, utc=True))["btc_vol_pct90d"]

        def sl_of(ts_arr, _vp=vp):
            v = _vp.reindex(pd.to_datetime(ts_arr, utc=True)).to_numpy()
            return VOLSL_LO + (VOLSL_HI - VOLSL_LO) * np.where(np.isfinite(v), v, 0.5)
        volsl = alt_labels(cache, syms, tab, sl_of, TP_XWIDE / SL_XWIDE) if arm == "volsl_retrain" else fixed
        ok = (fixed["net_long"].notna() & fixed["net_short"].notna() & volsl["net_long"].notna() & volsl["net_short"].notna()).to_numpy()
        return tab[ok], (fixed[ok], volsl[ok])
    if arm in ("lim_xwide", "lim_paired", "lim_fallback", "lim_choose"):
        fixed = alt_labels(cache, syms, tab, SL_XWIDE, TP_XWIDE)
        lim = lim_labels(cache, syms, tab, fallback=arm == "lim_fallback")
        ok = (fixed["net_long"].notna() & fixed["net_short"].notna() & lim["net_long"].notna() & lim["net_short"].notna()).to_numpy()
        return tab[ok], (fixed[ok], lim[ok])
    if arm in ("rsw_xwide_h48", "base_regime_cells", "base_window_dist", "base_margin") + COMBO_ARMS:
        tab = pd.concat([tab.reset_index(drop=True), M.regime_columns(cache, syms, tab)[M.REGIME_FEATURES]], axis=1)
        tab = tab.dropna(subset=RSW_STATE).reset_index(drop=True)
    if arm in RESID_ARMS:
        tab = tab[~tab.symbol.isin(RESID_DROP)].reset_index(drop=True)
        alt = pair_labels(cache, [x for x in syms if x not in RESID_DROP], tab)
        ok = alt["net_long"].notna() & alt["net_short"].notna() & alt["resid_gross_long"].notna()
        return tab[ok.to_numpy()], alt[ok]
    if arm in ("sl_wide", "sl_wide_retrain", "sl_xwide_retrain", "sl_xwide_h48_retrain", "rsw_xwide_h48", "h8_retrain") + COMBO_ARMS:
        tab = tab.reset_index(drop=True)
        sl_tp = ((SL_XWIDE, TP_XWIDE) if arm in ("sl_xwide_retrain", "sl_xwide_h48_retrain", "rsw_xwide_h48") + COMBO_ARMS
                 else (M.SL_ATR, M.TP_ATR) if arm == "h8_retrain" else (SL_WIDE, TP_WIDE))
        hz = H48 if arm in ("sl_xwide_h48_retrain", "rsw_xwide_h48") + COMBO_ARMS else H8 if arm == "h8_retrain" else None
        alt = alt_labels(cache, syms, tab, *sl_tp, horizon=hz)
        ok = alt["net_long"].notna() & alt["net_short"].notna()
        tab, alt = tab[ok.to_numpy()], alt[ok]
    return tab, alt


def cache_fingerprint(cache: Path, symbols: list[str], fetch_report: dict | None = None) -> dict:
    """What the run READ (PI-20261124-LDATAEND-0001: two runs with the same --run-date built tables of 72,996 vs 73,236 decisions). sha256 over
    each symbol's (rows, first bar, last bar, close checksum), plus the archives fetch_through could not get (404 / not yet published), so a
    re-run that read different data is visible in its verdict instead of silently differing."""
    import hashlib
    h, per, missing = hashlib.sha256(), {}, {}
    for sym in symbols:
        f = cache / f"{sym}.pkl"
        if not f.exists():
            per[sym] = None
            continue
        df = pd.read_pickle(f)
        key = (len(df), str(df.ts.min()), str(df.ts.max()), round(float(df.close.sum()), 6))
        per[sym] = key
        h.update(repr((sym,) + key).encode())
    for sym, rep in (fetch_report or {}).items():
        if rep.get("missing"):
            missing[sym] = rep["missing"]
    return {"sha256": h.hexdigest(), "n_symbols": sum(v is not None for v in per.values()), "missing_archives": missing,
            "provenance": "MEASURED (read from the klines cache this run used)"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices=ARMS)
    ap.add_argument("--cache", default="/tmp/ml_entry_klines")
    ap.add_argument("--out", default="/tmp/ml_entry_fix_arms")
    ap.add_argument("--unit", default="")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--run-date", default="2026-11-22")
    ap.add_argument("--folds", type=int, default=None, help="diagnostic only: first N dev folds (never for a registered read)")
    ap.add_argument("--emit-series", action="store_true",
                    help="also write <out>/series.json: per-config per-ISO-week net R (the PBO/CSCV input); off by default")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        _self_test()
        return 0
    if not a.arm:
        ap.error("--arm is required")
    from datetime import date

    import ml_entry_retrain as R
    cache, out = Path(a.cache), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    fetch_report = R.fetch_through(cache, M.universe(), R.plan(date.fromisoformat(a.run_date))) if a.fetch else None
    data_fp = cache_fingerprint(cache, M.universe(), fetch_report)
    tab, alt = build(cache, a.arm)
    if a.arm == HOLDOUT_ARM:
        res = run_holdout_meta(tab, a.unit or "unregistered-run", "lane ML-PRIMARY (research-script-run)")
    else:
        res = run_arm(tab, a.arm, alt, folds_lim=a.folds)
    series = res.pop("_series", None)
    if a.emit_series and series is not None:
        (out / "series.json").write_text(json.dumps(series | {"arm": a.arm, "unit": a.unit}) + "\n")
    pop = (f"gbdt meta arm trained on rows before {M.HOLDOUT_START} (purged), scored ONCE on the sealed window {M.HOLDOUT_START}..{HOLDOUT_END} "
           f"(60-perp frozen universe, {tab.symbol.nunique()} symbols, {len(tab)} rows); dev folds chose the arm, this window grades it"
           if a.arm == HOLDOUT_ARM else
           f"registered recipe refit per dev fold {M.DEV_FOLDS[0]}..{M.HOLDOUT_START} (60-perp frozen universe, {tab.symbol.nunique()} symbols, "
           f"{len(tab)} rows), tau {TAU}, net R fee {M.FEE_BPS}+slip 3+funding 1 bps/8h, week-clustered se; arm {a.arm}"
           + (f"; DIAGNOSTIC first {a.folds} folds only" if a.folds else ""))
    res |= {"data_fingerprint": data_fp, "schema": "ml_entry_fix_arms/1", "unit": a.unit, "git_sha": M._git_sha(), "population": pop, "elapsed_s": round(time.time() - t0),
            "read_state": res.get("read_state", "measured")}
    (out / "summary.json").write_text(json.dumps(res, indent=1, default=str) + "\n")
    verdict = res["verdict"] if not a.folds else "indeterminate"
    vj = {"verdict": verdict, "read_state": "measured", "n": res["n"], "note": res["why"], "population": pop, "arm": a.arm,
          "rule": res["rule"], "data_window": {"klines_cache_sha256": data_fp["sha256"], "n_symbols": data_fp["n_symbols"],
                                               "missing_archives": data_fp["missing_archives"]},
          "measurement": {k: v for k, v in res.items() if k not in ("folds",)}}
    (out / "verdict.json").write_text(json.dumps(vj, indent=1, default=str) + "\n")
    print(json.dumps({"arm": a.arm, "verdict": verdict, "why": res["why"]}), flush=True)
    return 0


def _self_test() -> None:
    ts = pd.to_datetime(["2025-01-01 00:00"] * 3 + ["2025-01-01 04:00"], utc=True)
    test = pd.DataFrame({"symbol": ["A", "B", "C", "A"], "i": [0, 0, 0, 4], "ts": ts,
                         "net_long": [1.0, -1.0, 0.5, 2.0], "net_short": [0.3] * 4, "gross_long": [1.0, -1.0, 0.5, 2.0],
                         "gross_short": [0.3] * 4, "cost_long": [0.0] * 4, "cost_short": [0.0] * 4, "reason_long": [2, 1, 0, 2],
                         "reason_short": [0] * 4, "bars_long": [24] * 4, "bars_short": [2] * 4}, index=[10, 11, 12, 13])
    pl, ps = np.array([0.5, 0.9, 0.05, 0.6]), np.array([0.0, 0.0, 0.2, 0.0])
    ref = M.policy(test, pl, ps, TAU)
    got = Seq(test).run(pl, ps)
    assert list(got.symbol) == list(ref.symbol) and np.allclose(got.net_r, ref.net_r), (got, ref)   # identical to the registered policy
    mute = Seq(test).run(np.where([True, False, False, False], -np.inf, pl), ps)
    assert list(mute.symbol) == ["A", "B", "C"] and list(mute.side) == ["long", "long", "short"] and str(mute.ts[0])[11:16] == "04:00", mute   # A muted at 00:00 -> free at 04:00
    w = split_weights(ref)
    assert np.allclose(w, [1 / 3] * 3), w
    rw = split_weights(ref, np.random.default_rng(0))
    assert abs(rw.sum() - 1.0) < 1e-12
    d = wdiff(ref, w, ref, np.ones(len(ref)))
    assert abs(d["delta"]) < 1e-12                                     # equal weights within one bar: same mean per 1R
    bad = {"delta": -0.05, "se_week_clustered": 0.01}
    assert split_verdict(bad, {"n_bars": 5000, "split": 0.1, "base": 0.05, "random": 0.0}, {"ratio": 0.5}, 8)[0] == "fail"
    good = {"delta": 0.0, "se_week_clustered": 0.002}
    assert split_verdict(good, {"n_bars": 5000, "split": 0.1, "base": 0.05, "random": 0.0}, {"ratio": 0.5}, 6)[0] == "pass"
    assert split_verdict(good, {"n_bars": 5000, "split": 0.04, "base": 0.05, "random": 0.0}, {"ratio": 0.5}, 6)[0] == "fail"
    tab = pd.DataFrame({"symbol": ["A", "A", "B", "B"], "ts": pd.to_datetime(["2025-01-01 00:00", "2025-01-02 00:00"] * 2, utc=True),
                        "net_long": [1.0, 2.0, -1.0, 0.0], "net_short": [-1.0, -2.0, 1.0, 0.0], "reason_long": [2, 0, 1, 0], "reason_short": [1, 0, 2, 0]})
    bc = book_columns(tab)
    assert np.isnan(bc.own_prev_net_long[0]) and bc.own_prev_net_long[1] == 1.0 and bc.own_prev_net_long[3] == -1.0
    assert bc.xs_prev_net_long[1] == 0.0 and bc.xs_prev_stop_long[1] == 0.5 and bc.xs_prev_stop_short[1] == 0.5
    sh = shuffle_ts(tab, bc)
    assert sh.shape == bc.shape and sorted(sh.own_prev_net_long.fillna(9)) == sorted(bc.own_prev_net_long.fillna(9))
    # regime_weights: mean 1; rows whose state matches the pre-test reference weigh most; the placebo permutes whole timestamps
    tsr = pd.date_range("2024-01-01", periods=40, freq="1D", tz="UTC")
    tr = pd.DataFrame({"ts": np.repeat(tsr, 2), "btc_ret720": np.repeat(np.r_[np.full(30, -0.2), np.full(10, 0.2)], 2),
                       "btc_dist_sma1200": np.repeat(np.r_[np.full(30, -0.1), np.full(10, 0.1)], 2),
                       "btc_vol_pct90d": np.repeat(np.r_[np.full(30, 0.9), np.full(10, 0.2)], 2)})
    w, wi = regime_weights(tr, tsr[-1] + pd.Timedelta(days=1))
    assert abs(w.mean() - 1.0) < 1e-9 and w[-1] > w[0] and 0 < wi["eff_n_share"] <= 1.0, (w[:3], w[-3:], wi)
    wp, _ = regime_weights(tr, tsr[-1] + pd.Timedelta(days=1), placebo_seed=1)
    assert abs(wp.mean() - 1.0) < 1e-9 and not np.allclose(wp, w)
    assert np.allclose(wp[0::2], wp[1::2])            # both symbols at one timestamp share a weight under the placebo too
    # lim_labels: flat 100 +- 0.5 bars (ATR 1): a long limit at 99.5 never fills strictly; one bar dipping to 99.0 fills it at 99.5, and the
    # flat path then time-exits at 100 -> gross +0.5 / (4 x 1) = +0.125 R, cost 25 x (2 + 5.5 + 1.5 + funding) bps >= 0.0225 R; the short side (limit 100.5, never traded through) stays unfilled
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        n_b = 120
        tsb = pd.date_range("2025-01-01", periods=n_b, freq="1h", tz="UTC")
        lo_b = np.full(n_b, 99.5)
        k_dip = 60
        lo_b[k_dip] = 99.0
        pd.DataFrame({"ts": tsb, "open": 100.0, "high": 100.5, "low": lo_b, "close": 100.0, "volume": 1.0}).to_pickle(Path(td) / "A.pkl")
        dec = [i for i in range(n_b) if (tsb[i] + pd.Timedelta(hours=1)).hour % M.DECISION_EVERY_H == 0]
        tabl = pd.DataFrame({"symbol": "A", "ts": tsb[dec]})
        lab = lim_labels(Path(td), ["A"], tabl)
        hit = [j for j, i in enumerate(dec) if k_dip - LIM_W <= i < k_dip and lab.net_long.notna().iloc[j]]
        miss = [j for j, i in enumerate(dec) if i < k_dip - LIM_W and lab.net_long.notna().iloc[j]]
        assert hit and miss, (hit, miss)
        assert all(lab.reason_long.iloc[j] == -1 and lab.net_long.iloc[j] == 0.0 for j in miss)
        assert all(lab.reason_long.iloc[j] == 0 and abs(lab.gross_long.iloc[j] - 0.125) < 1e-9 for j in hit), lab.iloc[hit]
        assert all(0.0225 <= lab.cost_long.iloc[j] < 0.03 for j in hit) and (lab.reason_short.dropna() == -1).all()
        fb = lim_labels(Path(td), ["A"], tabl, fallback=True)
        okfb = fb.net_long.notna().to_numpy()
        assert all(fb.reason_long.iloc[j] == 10 and abs(fb.gross_long.iloc[j]) < 1e-9 and fb.cost_long.iloc[j] > lab.cost_long.iloc[hit[0]]
                   for j in miss if okfb[j]), fb.iloc[miss]   # flat path: a market fallback earns 0 gross and pays the full taker cost
        assert (fb.reason_short.dropna() == 10).all()
    # lim_choose: the chooser learns a delta that follows a feature (limit pays when ret_24 > 0, market otherwise), and choose_rows picks per row
    rg = np.random.default_rng(3)
    n_c = 6000
    trc = pd.DataFrame({f: rg.normal(size=n_c) for f in M.FEATURES})
    fx = pd.DataFrame({"net_long": rg.normal(size=n_c), "net_short": rg.normal(size=n_c)})
    sig = np.where(trc.ret_24.to_numpy() > 0, 0.5, -0.5)
    lm = pd.DataFrame({"net_long": fx.net_long + sig + rg.normal(0, 0.3, n_c), "net_short": fx.net_short + sig + rg.normal(0, 0.3, n_c)})
    ch = fit_lim_chooser(trc, fx, lm, 2)
    te = pd.DataFrame({f: rg.normal(size=400) for f in M.FEATURES})
    pr = ch.predict(np.column_stack([te[list(M.FEATURES)].to_numpy(float), np.ones(400)]))
    assert ((pr > 0) == (te.ret_24.to_numpy() > 0)).mean() > 0.9
    mk_ = pd.DataFrame({"net_r": [1.0, 2.0], "gross_r": [1.0, 2.0], "cost_r": [0.0, 0.0], "reason": [1, 1]})
    li_ = pd.DataFrame({"net_r": [5.0, 6.0], "gross_r": [5.0, 6.0], "cost_r": [0.0, 0.0], "reason": [0, -1]})
    out_ = choose_rows(mk_, li_, np.array([True, False]))
    assert out_.net_r.tolist() == [5.0, 2.0] and out_.reason.tolist() == [0, 1]
    # fund_feats: as-of join is causal (a print stamped AFTER the close is not seen; one AT the close is), and the rolling windows are the documented ones
    fts = pd.date_range("2024-01-01", periods=120, freq="8h", tz="UTC")
    fdf = pd.DataFrame({"ts": fts, "last_funding_rate": np.arange(120, dtype=float) * 1e-5})
    q = fund_asof(fdf, pd.Series([fts[100] - pd.Timedelta(minutes=1), fts[100], fts[0] - pd.Timedelta(hours=1)]))
    assert abs(q.fund.iloc[0] - 99e-5) < 1e-12 and abs(q.fund.iloc[1] - 100e-5) < 1e-12 and np.isnan(q.fund.iloc[2])
    assert abs(q.fund_ma3d.iloc[1] - np.mean(np.arange(92, 101)) * 1e-5) < 1e-12 and np.isfinite(q.fund_z.iloc[1])
    assert fund_asof(pd.DataFrame(), pd.Series(fts[:2])).isna().all().all()
    # oi_feats: hourly features joined to decision rows; a row before the metrics start is NaN; the join is on (symbol, ts) with tz-aware keys
    import prop_ml_leg as P
    with tempfile.TemporaryDirectory() as td2:
        kts = pd.date_range("2021-11-20", periods=24 * 40, freq="1h", tz="UTC")
        pd.DataFrame({"ts": kts, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}).to_pickle(Path(td2) / "AUSDT.pkl")
        mts = pd.date_range("2021-12-01", periods=12 * 24 * 25, freq="5min", tz="UTC")
        met = pd.DataFrame({"ts": mts, "sum_open_interest": 1.0, "sum_open_interest_value": np.linspace(100, 200, len(mts)),
                            "count_toptrader_long_short_ratio": 1.5, "sum_toptrader_long_short_ratio": 1.2, "count_long_short_ratio": 0.9,
                            "sum_taker_long_short_vol_ratio": 1.1})
        real = P.fetch_metrics
        P.fetch_metrics = lambda cache, syms: {"AUSDT": met}
        try:
            tabo = pd.DataFrame({"symbol": ["AUSDT", "AUSDT"], "ts": [kts[24], kts[24 * 30]]})
            oc = oi_columns(Path(td2), ["AUSDT"], tabo)
        finally:
            P.fetch_metrics = real
        assert list(oc.columns) == OI_FEATURES and oc.iloc[0].isna().all(), oc
        assert abs(oc.taker_ratio.iloc[1] - np.log(1.1)) < 1e-9 and oc.oi_chg24.iloc[1] > 0
    print("self-test ok")


if __name__ == "__main__":
    sys.exit(main())

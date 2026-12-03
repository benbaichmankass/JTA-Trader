# Desk macro vs scan, 2026-12-03, ARM A: macro-desk-style trade scan

> **Doc status:** `live` · category `evidence` · last verified `2026-12-03` · lane DESK-MACRO-VS-SCAN-TEST, arm A (record-only)

**Info cutoff:** 2026-12-03T19:15:00Z. **Record-only:** no `desk_macro_write.py write`, nothing written under `comms/desk/macro/`, nothing released to any venue or account. **Gates this adds or changes:** none.

**Wall time:** 19:05:39Z to ~19:24Z, about 19 min, of which the packet build took 5m36s (it stalled ~2 min on a `git fetch origin desk/decisions` that hangs in the container). **Session cost:** not measured. The session exposes no cost meter, so this is a guess: one Opus session of about 45 tool calls, well under the $15 ceiling. No Anthropic API credits were spent. Bigdata.com spent nothing either, because its credits were already exhausted.

## What I looked at, and how

| Step | What ran | Result |
|---|---|---|
| 0 latency / 1 grade | skipped (trade-scan only, per dispatch) | prior-outcome summary read from the packet instead: n=7 rows, 2 replayed, hit 0.50, mean net R +0.54, Brier 0.28 (thin) |
| 2 packet | `desk_macro_packet.py --check`, then a build with `--out-dir` set to the scratchpad (NOT `comms/`) → `20261203T1906Z.json` (built 19:06–19:11Z) | prices **partial** (192/193; SIX has only 17 closed bars), calendar measured (13 with consensus, 0 schedule-unconfirmed), priors / COT / valuation / crypto OI + funding / book / outcomes / screen / tradability all measured |
| 3 analysis | `desk_macro_analysis.py --packet` (nowcasts + RV screen), then `--candidates` (20 candidates) | 8 nowcasts, RV screen over the panel, 19 of 20 priors measured (MGC: 0 daily bars → could_not_look) |
| 3b own studies | close-to-close event study on the bar API: next 1/3/5/10-day move after a ≥2-ATR crypto down day and after a ≥1-ATR gold/silver/miner up day | BTC n=4, ETH n=5, XRP n=4, BNB n=6, SOL n=3 (thin); GLD n=128, SLV n=118, GDX n=96 |
| 3c intraday | 1h candles from `/api/bot/candles` for 20 symbols, bars closing ≤ 19:00Z (retrieved 19:12–19:13Z) | the closed daily bars stop at 12-02, so TODAY's moves (BTC -12%, gold +2.6%) are NOT in the packet's daily stats; I read them from these 1h bars |
| 4 search | Bigdata.com first (economic calendar + news search) → **could_not_look: credits exhausted** (19:07Z). Then free sources (Trading Economics for ISM), then open web (WebSearch / WebFetch) | 8 web searches, 5 fetches (1 got HTTP 403, from Axios) |
| 5 candidates | 20 candidates over 19 symbols, holding periods 1–10 daily bars | 10 positive EV net of cost, 10 not_released |

### Sources (S-ids cited per trade)

| id | source | published | retrieved_at | step served |
|---|---|---|---|---|
| S1 | packet `20261203T1906Z.json` (prices/ATR, 14d calendar + consensus, COT 11-20, valuation 12-03 09:17Z, Binance Vision OI/funding for 12-02, roster book, screen, tradability) | built 19:11Z | 19:11Z | repo pipeline |
| S2 | analysis files `analysis-20261203T191149Z` (nowcasts, RV) and `analysis-20261203T191441Z` (candidate priors) | 19:11Z / 19:14Z | same | repo pipeline |
| S3 | tradingnews.com, "Wall Street slips as bitcoin crashes on quantum warning…" (intraday 10:42 ET): BTC 53,115 −10.8%, intraday low <51k; 10y 5.05%; DXY 104.88, a 21-month high (12-02); gold 3,767 +2.4%; WTI 84.94 −2.4%; Brent ~92 | 12-03 ~17:00Z | ~19:10Z | open web (single source, not independently confirmed) |
| S4 | cnttrading.substack.com daily recap for 12-02: 10y 5.08%, 2y 4.84%, DXY 104.92, CME FedWatch 91.2% for +25bp / 8.8% for +50bp on 12-09, Jan ~74%, VIX 18.38, XLU +1.39, XLV +1.69, SMH −2.51, WTI 86.99, Brent 95.33, JOLTS at a 2-yr high | 12-03 | ~19:10Z | open web (low-reliability aggregator; consistent with S3) |
| S5 | swissinfo (Bloomberg) NFP preview: consensus ~90k, UR 4.1%, Fed seen hiking at 12-08/09 | 11-29 17:54 | ~19:08Z | open web |
| S6 | Trading Economics, US non-manufacturing PMI: **Nov ISM services 55.8 vs 54.5 consensus** | 12-03 15:00Z | ~19:15Z (at the cutoff; the figure was published at 15:00Z) | free source |
| S7 | `/api/bot/candles` 1h bars for 20 symbols, closing ≤ 19:00Z | — | 19:12–19:13Z | repo bar API |
| S8 | investinglive.com headline (search snippet only): "US 10-year yield tops 5% as odds of a 50 bp Fed hike rise to 11.1%" | 12-02/03 | ~19:09Z | open web (headline only) |
| S9 | own close-to-close event studies (bar API, last 1000 daily bars) | — | 19:16Z | own analysis |
| — | Bigdata.com events calendar + search | — | 19:07Z | **could_not_look: "You've used up your credits"** |

Open-web searches for BTC price/ETF flows, gold record, and today's ISM returned only stale (2025 / mid-2026) pages. The BTC quantum story rests on S3 alone, and its narrative was **not** confirmed by a second dated source. The search for "BTC quantum NSA" turned up undated, older stories.

### Regime read (as of the cutoff)
- **Rates/Fed:** 10y about 5.05–5.08% (S3/S4), 2y 4.84%, 10y real yield 2.88% (valuation part, 99th pct "rich"). The 12-09 +25bp hike is about 91% priced, with ~9% for +50bp; January about 74%. Labour is hot: JOLTS at a 2-yr high, ISM services 55.8 against 54.5 consensus.
- **Dollar:** DXY at a 21-month high, 104.9 (12-02).
- **Equities:** flat to mixed. Rotation into defensives on 12-02 (XLU/XLV/XLP up, semis down 2.5%). SPY about flat today and QQQ about +0.6% at 18:00Z (S7). VIX ~18.
- **Crypto:** a quantum-security scare. BTC −12% (58,901 → ~51,825 at the 18:00Z bar, low 50,815), through its 20d low of 55,100. BNB/XRP −9%, ETH/SOL/ADA −4 to −5%. On 12-02 (pre-crash) top-trader L/S was 3.6 on BTC and 4.5 on ETH, BTC OI +3.2%, and estimated funding near 0. So longs were crowded going in, and shorts are not crowded now.
- **Gold:** +2.4% (GLD +2.6%, ≈ +1.1 ATR) despite the strong dollar and high real yields: a haven rotation away from "digital gold". GLD spec COT sits at the 16th pct ("cheap").
- **Oil:** −2.4% today after a +7% week; Iran headline risk runs both ways.

### Own forecasts (nowcasts from the analysis file) vs consensus

| release | when | own point [80%] | model RMSE vs naive | consensus (source) | gap_z |
|---|---|---|---|---|---|
| NFP (k) | 12-04 13:30Z | 138.7 [−11.7, 289.1] | 117.4 vs 136.4 (beats naive) | 90 (packet calendar; S5) | +0.41 |
| Avg hourly earnings m/m (%) | 12-04 13:30Z | 0.251 [0.086, 0.415] | 0.128 vs 0.185 (beats naive) | 0.3 (packet calendar) | −0.39 |
| Unemployment rate (%) | 12-04 13:30Z | 4.149 [3.988, 4.310] | 0.126 vs 0.113 (**does not beat naive**) | 4.1 (S5) | +0.39 (do not trust) |
| Initial claims | next Thu | 180.2k [168.9k, 191.4k] | 8.78k vs 8.90k (≈ naive) | 195k (packet calendar) | −1.69 (but the model ≈ naive) |
| Core CPI m/m (%) | 12-10 | 0.274 [0.150, 0.398] | 0.097 vs 0.112 | could_not_look (not in calendar; no search hit) | — |

The net labour read is a strong headline with softer wages. No single gap is large enough (|gap_z| < 1 on the series where the model beats naive) to carry a release trade alone. So the rates trade (C12) is a small-EV lean, not a gap trade.

## Ranked trade list (all 20 candidates)

How the score is built: `tp_p_hit` and the gross mean R come from `desk_macro_analysis.py --candidates`, which tests the same ATR geometry on the symbol's own daily history (stop-first on a both-touch bar, gross of cost). I use the conditional sample when n ≥ 30 and the all-sample otherwise. The gross mean is shrunk by n/(n+30) toward zero. Then I add an explicit overlay (my judgment, ≤ ±0.15R, reason stated) and subtract `cost_r` from `desk_scan_packet.cost_policy`: fee + slippage bps × entry / risk, plus crypto funding of 1 bps per 8h over half the horizon. **expected_r_net = shrunk gross mean + overlay − cost_r.** Release rule (routine prompt): positive EV only. Entries are at market as of the 18:00Z bar unless stated (C01/C03/C06/C07 are sell-the-bounce limits). ATR is the packet's closed-bar ATR14 as of 12-02.

| rank | id | symbol | side | entry | stop | TP | stop/TP ATR | horizon | prior sample | tp.p_hit | judge_prior | cost R | **E[R] net** | release |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | C10 | SLV | long | 41.8 | 39.2 | 45.6 | 1.51/2.2 | swing up to 10d | all n=186 | 0.4516 | 0.42 | 0.008 | 0.2133 | positive_ev |
| 2 | C08 | GLD | long | 344.0 | 333.5 | 359.0 | 1.37/1.96 | swing up to 10d | all n=136 | 0.4412 | 0.44 | 0.0164 | 0.1648 | positive_ev |
| 3 | C03 | ETHUSDT | short | 1600 | 1740 | 1410 | 1.47/2.0 | swing 1-7d | conditional n=149 | 0.2685 | 0.27 | 0.028 | 0.1614 | positive_ev |
| 4 | C16 | XLU | long | 44.68 | 43.8 | 45.9 | 1.51/2.09 | swing up to 10d | conditional n=169 | 0.355 | 0.35 | 0.0254 | 0.1284 | positive_ev |
| 5 | C05 | XRPUSDT | long | 0.845 | 0.77 | 0.94 | 1.47/1.86 | tactical 1-5d | all n=34 | 0.4412 | 0.4 | 0.0242 | 0.1283 | positive_ev |
| 6 | C07 | SOLUSDT | short | 68.5 | 74.5 | 60.5 | 1.45/1.93 | swing 1-7d | conditional n=161 | 0.236 | 0.24 | 0.028 | 0.0521 | positive_ev |
| 7 | C20 | XLV | long | 181.7 | 176.4 | 188.7 | 1.51/1.99 | swing up to 10d | conditional n=74 | 0.3919 | 0.38 | 0.0171 | 0.051 | positive_ev |
| 8 | C14 | SPY | short | 738.0 | 758.0 | 712.0 | 1.49/1.94 | swing 1-5d | conditional n=103 | 0.2621 | 0.26 | 0.0185 | 0.0307 | positive_ev |
| 9 | C12 | TLT | short | 79.94 | 81.2 | 78.0 | 1.53/2.36 | swing 1-5d | conditional n=113 | 0.115 | 0.13 | 0.0317 | 0.0155 | positive_ev |
| 10 | C17 | USO | short | 140.7 | 147.5 | 132.0 | 1.4/1.79 | swing up to 7d | all n=132 | 0.3258 | 0.33 | 0.0103 | 0.0125 | positive_ev |
| 11 | C02 | BTCUSDT | long | 51800 | 48000 | 56000 | 1.36/1.51 | tactical/swing 1-5d | all n=6 | 0.8333 | 0.45 | 0.0293 | -0.0036 | not_released |
| 12 | C11 | GDX | long | 81.75 | 76.5 | 89.0 | 1.5/2.08 | swing up to 10d | conditional n=55 | 0.3636 | 0.37 | 0.0078 | -0.0061 | not_released |
| 13 | C18 | EWA | short | 28.75 | 29.4 | 27.9 | 1.57/2.06 | tactical 1-5d | conditional n=93 | 0.2151 | 0.21 | 0.0221 | -0.0133 | not_released |
| 14 | C04 | ETHUSDT | long | 1578 | 1440 | 1760 | 1.45/1.92 | tactical 1-5d | conditional n=80 | 0.1375 | 0.15 | 0.0246 | -0.0182 | not_released |
| 15 | C13 | TLT | long | 79.94 | 78.7 | 81.9 | 1.51/2.38 | swing 1-5d | conditional n=113 | 0.115 | 0.1 | 0.0322 | -0.0384 | not_released |
| 16 | C19 | QQQ | short | 670.5 | 699.0 | 633.0 | 1.51/1.99 | swing 1-5d | conditional n=105 | 0.1714 | 0.17 | 0.0118 | -0.0442 | not_released |
| 17 | C15 | SMH | short | 465.0 | 505.0 | 415.0 | 1.48/1.85 | swing 1-5d | conditional n=63 | 0.1429 | 0.14 | 0.0058 | -0.108 | not_released |
| 18 | C01 | BTCUSDT | short | 53500 | 57400 | 47900 | 1.4/2.01 | swing 1-7d | all n=56 | 0.1607 | 0.22 | 0.0336 | -0.217 | not_released |
| 19 | C06 | BNBUSDT | short | 520 | 556 | 470 | 1.48/2.06 | swing 1-7d | all n=96 | 0.1042 | 0.1 | 0.0354 | -0.4189 | not_released |
| 20 | C09 | MGC | long | 3765 | 3640 | 3940 | 1.11/1.56 | swing up to 10d | — n=0 | — | — | 0.0376 | — | not_released |
**Portfolio note:** C10 (SLV) and C08 (GLD) are one gold theme, and C03/C07 are one crypto-downside theme, against C05 (XRP long), a contrarian bounce. If only one per theme is taken: SLV (or GLD for lower vol), ETH short, XLU long.

### Per-trade reasoning
**1. C10 SLV long** (swing up to 10d): Long ~41.8, stop 39.2 (1.51 ATR), TP 45.6 (2.2 ATR). All-sample n=186 p_tp 0.45 mean +0.26R gross. Industrial-metal sensitivity to a hawkish Fed is the risk.
- Catalyst: Silver +3.8% today, +9.2% 5d; high-beta gold; own study after >=1 ATR SLV up days +0.50 ATR at 5d (n=118).
- Invalidation: Close below 39.2.
- Sources: S1, S2, S4, S7, S9

**2. C08 GLD long** (swing up to 10d): Long ~344, stop 333.5 (1.37 ATR), TP 359 (1.96 ATR; below 20d high 380 and SMA50). All-sample prior n=136 p_tp 0.44 mean +0.16R gross (conditional n=5 too thin). Headwind: 10y real yield 2.88% 'rich' for gold (99th pct). Net small positive.
- Catalyst: Gold +2.4% (GLD +2.6%, ~+1.1 ATR) on the crypto-quantum haven rotation despite a 21-month-high dollar and 5%+ 10y; COT spec positioning cheap (16th pct, 11-20); own study: after >=1 ATR GLD up days, +0.61 ATR at 5d, 61% up (n=128).
- Invalidation: Close below 333.5 (gives back the whole breakout leg, back under Dec-2 close minus 0.25 ATR); or NFP 12-04 strong with AHE >= 0.4% driving real yields up.
- Sources: S1, S2, S3, S4, S7, S9

**3. C03 ETHUSDT short** (swing 1-7d): Sell a bounce to 1,600, stop 1,740 (1.47 ATR), TP 1,410 (2.0 ATR). Conditional prior n=149 p_tp 0.27, mean +0.17R gross: in ETH's own downtrend (dS50 -4.45 ATR) this geometry has paid. Laggard catch-down risk to BTC's move adds a small overlay.
- Catalyst: ETH held better (-4% vs BTC -12%) but shares the ECDSA exposure; Dec-2 top-trader L/S 4.5 (most crowded in panel), OI +3.0%; broke 20d low 1,536 intraday (1,478).
- Invalidation: Close above 1,740 (back above SMA20 area).
- Sources: S1, S2, S3, S7

**4. C16 XLU long** (swing up to 10d): Long ~44.68, stop 43.8 (1.51 ATR), TP 45.9 (2.09 ATR). Conditional n=169 p_tp 0.355, mean +0.22R gross: the best-measured edge in the list. -0.03 overlay: 5% 10y is a valuation headwind for bond proxies.
- Catalyst: Utilities at a 20d high (dS20 +1.54, dS50 +3.79 ATR), +1.4% on 12-02 and +0.8% today: defensive rotation as the tape de-rates high-multiple tech.
- Invalidation: Close below 43.8 (back under SMA20 area).
- Sources: S1, S2, S4, S7

**5. C05 XRPUSDT long** (tactical 1-5d): Long ~0.845, stop 0.77 (1.47 ATR), TP 0.94 (1.86 ATR, back to Dec-2 close area). All-sample prior n=34 p_tp 0.44, mean +0.29R gross; shrunk to ~+0.15.
- Catalyst: XRP -8.8% on contagion; XRP taker L/S 2.1 (aggressive buyers) Dec-2; historically the fastest mean-reverter after >=2 ATR crypto down days (close-to-close n=4: +0.48 ATR at 5d, 75% up).
- Invalidation: Close below 0.77 (below the 20d low 0.859 by >1.5 ATR).
- Sources: S1, S2, S7, S9

**6. C07 SOLUSDT short** (swing 1-7d): Short a bounce to 68.5, stop 74.5 (1.45 ATR), TP 60.5 (1.94 ATR). Conditional prior n=161 p_tp 0.24 mean +0.06R gross.
- Catalyst: SOL -4.8%, broke 20d low 64.81 intraday (62.27); downtrend dS50 -3.96 ATR.
- Invalidation: Close above 74.5.
- Sources: S1, S2, S7

**7. C20 XLV long** (swing up to 10d): Long ~181.7, stop 176.4 (1.51 ATR), TP 188.7 (1.99 ATR). Conditional n=74 p_tp 0.39 mean +0.10R gross.
- Catalyst: Health care led 12-02 (+1.7%) in the defensive rotation; -0.7% today gives a better entry.
- Invalidation: Close below 176.4.
- Sources: S1, S2, S4, S7

**8. C14 SPY short** (swing 1-5d): Short ~738, stop 758 (1.49 ATR), TP 712 (1.94 ATR). Conditional n=103 p_tp 0.26, mean +0.06R gross. VIX ~18 and Dow on a 7-day win streak argue against; small.
- Catalyst: 10y 5.05-5.08%, hike priced for 12-09 and ~74% for January; equal-weight/defensives leading (risk-off rotation); SPY dS50 -1.23 ATR.
- Invalidation: Close above 758 (back above the late-Nov highs region, ~1.5 ATR).
- Sources: S1, S2, S3, S4, S7

**9. C12 TLT short** (swing 1-5d): Short ~79.94, stop 81.2 (1.53 ATR), TP 78.0 (2.36 ATR, below the 20d low 79.12). Conditional n=113 p_tp 0.115, mean +0.06R gross (horizon exits carry it). Offset: IEF spec COT at 2nd pct (crowded short, squeeze risk) and own AHE nowcast 0.25 below 0.30 consensus (gap_z -0.39) = softer wages. Overlay 0.
- Catalyst: Hawkish labor data: JOLTS 2-yr high (12-01), ISM services 55.8 vs 54.5 (12-03), own NFP nowcast 139k vs 90k consensus (gap_z +0.42), own claims nowcast 180k vs 195k; 12-09 hike ~91% priced.
- Invalidation: Close above 81.2; or NFP < 50k.
- Sources: S1, S2, S4, S5, S6, S8

**10. C17 USO short** (swing up to 7d): Short ~140.7, stop 147.5 (1.4 ATR), TP 132 (1.79 ATR). Conditional n=29 (<30, so all-sample n=132 used: p_tp 0.33 mean +0.03R). Thin.
- Catalyst: Crude -2.4% today (WTI ~$85, Brent ~$92) after a +7% week; Iran headline risk both ways.
- Invalidation: Close above 147.5.
- Sources: S1, S2, S3, S7

**11. C02 BTCUSDT long** (tactical/swing 1-5d): Buy at market ~51,800, stop 48,000 (1.36 ATR), TP 56,000 (back into the broken range just above 55,100). Geometry prior n=6 p_tp 0.83 (fill days after >2.5 ATR drops) but tiny; shrunk by n/(n+30). Close-to-close study contradicts (continuation). -0.10 overlay for trapped-long supply overhead.
- Catalyst: Capitulation bounce: -12% day (-2.5 ATR on Dec-2 ATR), funding ~0 (no short crowding), narrative not backed by an actual cryptographic break (agencies: 'no immediate and widespread threat').
- Invalidation: Close below 48,000 (new capitulation leg) or quantum headlines escalating to a concrete exploit claim.
- Sources: S1, S2, S3, S7, S9

**12. C11 GDX long** (swing up to 10d): Long ~81.75, stop 76.5 (1.5 ATR), TP 89 (2.07 ATR). Conditional n=55 p_tp 0.36 mean ~0R. Extended already; weak.
- Catalyst: Gold miners +11% 5d, +2.8% today with gold.
- Invalidation: Close below 76.5.
- Sources: S1, S2, S7

**13. C18 EWA short** (tactical 1-5d): Mean-reversion short ~28.75. Conditional n=93 p_tp 0.22 mean ~0R. The RV z alone does not carry an edge on this geometry.
- Catalyst: Relative-value screen: EWA 5d residual z +2.26 vs SPY beta (largest in panel).
- Invalidation: Close above 29.4.
- Sources: S1, S2

**14. C04 ETHUSDT long** (tactical 1-5d): Long at market; conditional prior n=80 p_tp 0.14, mean ~0R gross. No edge; listed for the record.
- Catalyst: Relative strength vs BTC on the quantum day.
- Invalidation: Close below 1,440.
- Sources: S1, S2, S7

**15. C13 TLT long** (swing 1-5d): Long ~79.94; prior n=113 p_tp 0.115 mean ~0R. Rejected.
- Catalyst: Crowded-short squeeze in duration (IEF COT 2nd pct).
- Invalidation: Close below 78.7.
- Sources: S1, S2

**16. C19 QQQ short** (swing 1-5d): Short ~670.5; conditional n=105 p_tp 0.17 mean -0.04R. Rejected.
- Catalyst: High-multiple tech under 5% yields.
- Invalidation: Close above 699.
- Sources: S1, S2, S7

**17. C15 SMH short** (swing 1-5d): Short ~465; conditional n=63 p_tp 0.14 mean -0.15R. Rejected.
- Catalyst: Semis led the 12-02 selloff (SOX -2.6%) on rates; bounced +2% today.
- Invalidation: Close above 505.
- Sources: S1, S2, S4, S7

**18. C01 BTCUSDT short** (swing 1-7d): Sell the first retest of the broken 20d low (entry 53,500 above market, good-till 2 bars). Empirical geometry prior is poor (all n=56 p_tp 0.16, mean -0.51R gross) because entries that deep below the prior close historically mean-revert; my own close-to-close study (n=4 days <= -2 ATR) shows continuation (-1.65 ATR at 5d, 25% up). +0.15R overlay for crowded positioning; still negative EV.
- Catalyst: Quantum-security narrative (NSA guidance 12-02 + big-tech joint statement) broke BTC through its 20d low 55,100 to a 21-month low; Dec-2 top-trader L/S 3.6 and OI +3.2% into the drop = trapped longs; Fed hike 12-09 fully priced, DXY 21-month high.
- Invalidation: Daily close back above 57,400 (prior breakdown zone) or a credible rebuttal (NIST/Core devs) reclaiming 55,100 on volume.
- Sources: S1, S2, S3, S7, S9

**19. C06 BNBUSDT short** (swing 1-7d): Short a bounce to 520; prior n=96 p_tp 0.10, mean -0.50R. Rejected by data.
- Catalyst: BNB -8.9% today.
- Invalidation: Close above 556.
- Sources: S1, S2, S7

**20. C09 MGC long** (swing up to 10d): Futures proxy for GLD; the analysis tool could not fetch MGC daily history (0 bars from /api/bot/candles for a 1000-bar request) so it has no empirical prior: could_not_look, not scored. Use C08 instead.
- Catalyst: Same as C08 (micro gold future).
- Invalidation: Close below 3,640.
- Sources: S1, S3

**Management (one line, per dispatch):** each trade is closed-daily-bar managed. Watch NFP/AHE at 12-04 13:30Z (a strong print hurts gold/XLU/XLV, helps the TLT short), FOMC at 12-09 19:00Z, and CPI at 12-10. For crypto, any authoritative rebuttal of the quantum headline is the main risk to C03/C07, and a fresh exploit claim is the main risk to C05.

## Packet parts missing, broken or hand-fixed

- **Hand-fixed: none.** No packet JSON was edited. The one deliberate change was `--out-dir` pointing at the scratchpad, not `comms/desk/macro/packets/`, so the record-only rule held.
- **prices partial:** SIX has 17 closed bars (< 21). It was not needed.
- **Today is missing from the panel by design:** the packet holds closed daily bars only, so the biggest information of the day (BTC −12%, gold +2.6%, oil −2.4%) is absent from `ret_1d`, the screen and the priors' state conditioning. I added it from 1h bars (S7). This is the main structural gap for an intraday-run macro scan. A "today so far" part (last 1h close vs prior daily close, in ATR) would fix it.
- **Screen artifact:** the `down_5d` list is topped by BIL/SHV/MINT/JPST/FLOT/SHY/VGSH/BSV (−3 to −6 "ATR"). These are T-bill / short-duration ETFs going **ex-distribution at month start** on tiny ATRs, not market moves. The RV screen's negative tail (FLOT/BIL/SHV z ≈ −2) has the same artifact. Both should exclude or dividend-adjust cash-like ETFs.
- **MGC (micro gold):** the analysis tool got 0 daily bars for its 1000-bar history request, so there is no empirical prior. The packet still has 119 closed bars for MGC, so the two fetch paths disagree. Not scored; GLD used instead.
- **book part:** came back `measured`, but only after the `git fetch origin desk/decisions` in it hung for its full 120 s timeout. Separately, a `git fetch origin records` in this session also hung for more than 3 min. Non-main fetches look slow or hanging from cloud containers, which adds about 2 min to every packet build.
- **Bigdata.com:** credits exhausted, so the consensus chain fell through to free sources and the open web, as designed. The packet calendar already carried consensus for 13 events (ISM services 54.5, NFP 90, AHE 0.3/3.0, Michigan 53, claims 195), so that fall-through cost little. No consensus for core CPI (12-10).
- **Open web is poor for "today":** generic searches return stale pages. Usable current-day facts came from two pages (S3, S4) found via specific queries. A scan desk that relies on web search for live prices would be blind; the repo bar API is the reliable live source.

## Files
- `arm-A-trades.json`: all 20 candidates with geometry, the empirical prior (all and conditional), shrink, overlay, cost policy, expected_r_net, judge_prior, catalyst, invalidation, reasoning and source ids.
- `arm-A-packet-20261203T1906Z.json`, `arm-A-analysis-20261203T191149Z.json`, `arm-A-analysis-20261203T191441Z.json`: the inputs, sha-stamped as written by the tools.

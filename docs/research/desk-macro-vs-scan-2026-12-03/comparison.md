# Desk macro vs scan, 2026-12-03: comparison of ARM A and ARM B

> **Doc status:** `live` · category `evidence` · 2026-12-03 ~20:10Z · lane DESK-SCAN-ZERO-PROPOSALS-DIAG (session_01AFoLuMRT6g7jzETxJqmpgK) for Manager Session 2026-12-03c · record-only, Tier 1 · **Gates this adds or changes:** none.

Inputs (read from `records`, not re-run):
- **ARM A:** `arm-A-macro.md` and `arm-A-trades.json` (commit 6f2ded142c).
- **ARM B:** `arm-B-scan.md`, `arm-B-candidates.json`, `arm-B-changes.json` and `arm-B-packet-handfixed.json` (commit a4b2f4b150).
- **Background:** the diagnosis `docs/research/desk-scan-zero-proposals-2026-12-03.md` (records@468fb0548d) and its d35c-01 first read.

I did not read either arm before the manager's go.

## Answer in brief

- **Better support goes to ARM A, but neither arm carries evidence that clears the promotion bar.**
  - ARM A prices each idea on the symbol's own daily history, in the trade's own bracket geometry, often conditioned on the current state (n = 34-186). At daily scale the round trip costs 0.01-0.04 R.
  - ARM B's unmodified packet priced its one trade (ADA short, +0.15 R) on the 1h unconditional "drift" row. On five years of disjoint data, d35c-01 measures following that row at about **−0.14 R** (12h). ARM B's own hand-fixes reverse the trade.
  - ARM A's priors are still **in-sample and unregistered**: the same 1,000 daily bars both pick and price the candidate, a judgement overlay of up to ±0.15 R sits on top, and it has 2 replayed outcomes. That is a ranking, not an edge record.
- **Recommendation: (iii) merge.** Keep one desk with the scan desk's machinery (hourly packet, VM trigger, `desk_write.py`, hand-off, grading), and replace its evidence with ARM A's: daily and 4h bars, holds from hours to days, a state-conditioned geometry prior net of cost, served ML scores and near-signals.
  - Run it at 4 daily wakes plus event wakes, not hourly.
  - Gate any real-money widening on unit **d35c-03** (registered below): a walk-forward test of ARM A's prior.
  - Until d35c-03 reads, ARM A's "+EV" figures are a ranking for a human or desk call, **not** evidence that by itself justifies release.

## 1. How the two arms look at a trade

| | ARM A (macro-style trade scan) | ARM B (scan desk, `desk_scan_packet`) |
|---|---|---|
| Universe | 193 symbols priced (192 with prices), 20 candidates over 19 symbols across crypto, ETFs, gold, oil, rates | 41 packet symbols (six crypto perps, US ETFs, CME micros); proposes only on `claude_desk.symbols` |
| Bars | **closed daily bars** (1,000 per symbol) plus a hand-read of 1h bars for today's move | **1h bars**, the last 999 closed (about 41 days crypto, ~6 months ETFs); hand-fix added 4h and 1d rows |
| Horizon | 1-10 trading days, set per trade | 1 / 4 / 12 / 48 h; `desk_write.py` refuses a hold with no row on the universe timeframe, so a multi-day trade cannot be written |
| Evidence per candidate | the trade's **own geometry** (stop and TP in ATR) tested on its daily history, stop-first on a both-touch bar; **state-conditioned** sample when n ≥ 30 (e.g. "in its own downtrend"); shrunk by n/(n+30); plus an overlay ≤ ±0.15 R (judgement) | **unconditional random-entry** close-to-close forward R per symbol × side × horizon; no setup conditioning; ML and near-signals absent on the live packet (101/101), present only after the hand-fix |
| Cost | `desk_scan_packet.cost_policy` per trade: **0.006-0.035 R** (daily ATR is wide) | same cost policy, but in 1h-ATR units: 0.18-0.26 R (5m/15m packets 0.42-0.62 R) |
| Outside context | packet calendar with consensus, COT, valuation, crypto OI and funding, own nowcasts, 8 web searches, 5 fetches; Bigdata.com was exhausted, so free sources were used | none on the live packet (funding, spread, calendar, regime `could_not_look`); the brief allows web search, but this wake used none |
| How a candidate is priced | `E[R] net = shrunk gross mean + overlay − cost` | "argue why this timing beats that row" (no number for the argument) |
| Output | a ranked list of 20; 10 with positive EV; portfolio note by theme | one row: propose one trade or no_trade |

**The core difference is the unit of evidence.** ARM A conditions on the trade (its geometry and the symbol's state) and works at a scale where cost is small. ARM B conditions on nothing, at a scale where cost is 0.2-0.6 R. That is why ARM B finds only the trailing window's drift (19 of 41 symbols show a positive "short h48" row), while ARM A spreads across both sides and asset classes.

## 2. Overlap and conflict, per symbol

The ML side is the served `ml_entry` v1/v2 scores at the 19:00Z bar (both long above tau on all six perps). Near-signals come from `desk_near_signals.py` (hand-recovered, normally withheld).

| symbol | ARM A | ARM B (pass 2 = unmodified / pass 1 = hand-fixed) | system signals | read |
|---|---|---|---|---|
| ETHUSDT | **short** C03 (+0.161), sell bounce 1,600 | pass 2 weighed short; pass 1 rejected shorts | eth_pullback_2h **short** ×2 (bars 0); ML v1/v2 **long** (pred_long 0.24 / 0.23) | **conflict A vs ML**; A agrees with the pullback legs, so a desk ETH short duplicates them |
| SOLUSDT | **short** C07 (+0.052) | weighed | sol_pullback_2h **short**; ML **long** | same as ETH |
| ADAUSDT | — | pass 2 **short** +0.15 (1h drift row); pass 1 rejects it (4h×3 row −0.05, 1d −0.01) | ML **long** (0.33 / 0.22, the strongest of the six) | **conflict B-pass-2 vs ML and vs its own longer rows**; d35c-01 says the drift row is −EV |
| XRPUSDT | **long** C05 (+0.128), all-sample n = 34 | — | ML **long** | **agree** (A and ML); A's n is thin |
| BTCUSDT | no trade (C02 long −0.004; C01 short −0.217) | weighed both sides | trend_donchian_1h **short** (bars 1); ML **long** | system split; A abstains, sensibly |
| AVAXUSDT | — | — | avax_pullback_2h **short**; ML **long** | system split; neither arm trades |
| SLV / gold | **long** SLV C10 (+0.213), GLD C08 (+0.165) | pass 2 weighed SLV/IAUM **shorts** (1h h48 short +2.35 ATR drift); pass 1 notes IAUM 4h h30 **long** +1.74 | slv_trend_1h **long** (bars 1) | **conflict A vs B-pass-2**; the hand-fixed 4h row and the strategy leg side with A |
| XLU / XLV | **long** C16 (+0.128), C20 (+0.051) | — | — | A only |
| SPY | **short** C14 (+0.031) | notes the desk **holds SPY long** | system holds QLD/TQQQ long | **conflicts with the book**; tiny EV |
| QQQ | short C19 rejected (−0.044) | pass 1 runner-up **long** (dropped for concentration) | QLD/TQQQ long held | B's long would be a third US-beta long |
| TLT | short C12 (+0.016), long C13 rejected | — | TLT longs held (alpaca_paper, ib_paper) | conflicts with the book; ~0 EV |
| USO | short C17 (+0.013) | — | — | A only, ~0 EV |
| EWC | — | pass 1 **long** (+0.08), ~5 sessions; `desk_write.py` would refuse (no row prices a 5-session hold) | — | B only |

**Pattern.** On crypto, ARM A sides with the pullback strategies (short) and against ML (long). ARM B's unmodified packet sides with the drift row (short) against ML and against its own longer rows. Since ML v1's live record on bybit_2 is n 103, mean −0.31 R (se 0.10), the ML long scores are context, not a vote. A crypto short today mostly **duplicates** system legs already firing, which is novelty `duplicates_near_signal`, not the desk's purpose ("find trades the system isn't finding").

## 3. Which candidates are better supported, net of cost

Measures, in order of weight:
1. **Out-of-sample evidence for the pricing method itself.**
   - ARM B pass 2: the 1h unconditional row, tested by d35c-01 on 2021-07..2026-09-15 (first read, local, DEV only): A1-h12 −0.137 R (se 0.039, 41,792 decisions); A2 (the "fade" location) −0.173 R. So the method ARM B's unmodified packet used is measured **negative**.
   - ARM A: its geometry prior has **no** out-of-sample test. The macro desk's own record is 7 rows, 2 replayed (hit 0.50, mean +0.54 R), which is too thin to read.
   - Edge: neither. ARM B's method is measured bad; ARM A's is unmeasured.
2. **Sample behind each candidate.**
   - ARM A: 10 positive-EV candidates. Six of the ten use a state-conditioned n of 74-169; three use all-sample n 132-186; one (XRP) uses n 34.
   - ARM B pass 2: n 973 on overlapping 12-bar windows of one 41-day falling tape (effective n about 80).
   - Edge: ARM A.
3. **Cost share of the expected move.**
   - ARM A: cost is 0.006-0.035 R against gross means of 0.03-0.26 R.
   - ARM B: about 0.20 R against a row of +0.37 R that d35c-01 says is not repeatable.
   - Edge: ARM A, decisively.
4. **Independence from judgement.**
   - ARM A's overlay is ≤ ±0.15 R and stated per trade. On ETH it adds a positive overlay to a geometry prior of +0.17. On XLU it subtracts 0.03.
   - ARM B pass 1 (EWC +0.08) is mostly judgement.
   - Edge: roughly even.
5. **Agreement with the system's other signals.** Mixed both ways (table in § 2).

**Caveats on ARM A that DESK-OPS should weigh before any release:**
- The candidate list is chosen on the same history that prices it: 20 ideas, the top 10 by E[R]. That is a winner's curse, and the shrink n/(n+30) only partly corrects it.
- The top two (SLV, GLD) are one theme, and the gold idea leans on S3, a single unconfirmed open-web source for the day's narrative.
- XRP rests on n = 34.
- The ETH/SOL shorts duplicate system legs firing now.
- Under the macro release rule (expected net R > 0, #31216) these are releasable as stated. As **evidence** they are rankings.

## 4. Cost and time per run

| | ARM A | ARM B | today's scan desk wake |
|---|---|---|---|
| wall time | ~19 min (packet build 5m36s, of which ~2 min was a hanging `git fetch origin desk/decisions`) | ~30 min (hand-fix included) | 2-3 min (MEASURED: e.g. 00:48:40-00:51:21Z) |
| session cost | not measured (no meter in-session); one Opus session of ~45 tool calls | not measured; one session | **$0.40-0.64** MEASURED (`get_session().usage`: 11-19 wake $0.40, 12-03 00:00Z wake $0.64) |
| external spend | Bigdata.com exhausted (0); web search free | 0 | 0 |

ARM A is about 10× the wall time of a scan wake. By the same proportion its cost is likely several dollars per run (ESTIMATED: tool-call count × the scan wake's per-call cost; not measured). Run hourly, that is out of budget; run 2-4 times a day plus on events, it matches the cost of today's ~6 scan wakes plus event wakes.

## 5. Recommendation

### (i) Fix the scan desk: fixes ranked by expected effect on decision quality
1. **Retire the unconditional 1h row as a candidate source** (d35c-01: −0.14 R at h12 when followed). Keep it as context, labelled "base rate, not a signal". Row DESK-PACKET-LOOKBACK-1000: lengthening the window to 3,000 bars changes the window's drift, **not** the row's lack of timing. Fix the packet's "up to 3000" text (it reads 999), but do not expect a longer window to create edge.
2. **Add 4h and 1d rows with holds from hours to ~5 days, keyed by timeframe, so `desk_write.py` can price and write them**, with an ETF time stop counted in sessions (row DESK-MULTI-TIMEFRAME-ROWS). This brings cost from ~0.2 R down to ~0.01-0.04 R. Unconditional rows on those timeframes are still drift, so this fix works only together with fix 3.
3. **Conditional evidence: the trade's own geometry, priced on its symbol's history in the current state** (ARM A's `desk_macro_analysis --candidates` method), net of cost and shrunk. This is the single biggest change in what the desk can argue from.
4. **Serve the ML scores and recovered near-signals in the packet**: a `partial` read state carrying found items, plus each model's live record beside its score. That turns `unverifiable` into `duplicates_near_signal` where the system is already firing.
5. **A "today so far" block** (last 1h close vs the prior daily close, in ATR), so a daily-bar packet sees the day's move (ARM A had to read it by hand).
6. **Exclude or dividend-adjust cash-like ETFs** from screens (the BIL/SHV ex-distribution artifact).

### (ii) Replace with a frequent macro-style trade scan
- **Run** at 4 daily wakes (e.g. 00, 07, 13:30, 20 UTC) plus VM event triggers (a ≥ 2 ATR daily-scale move, a calendar release).
- **Cost:** ESTIMATED several dollars per run, so ~$10-20 a day. Measure it on the first runs from `get_session().usage`; nothing here is measured.
- **Loses** the scan desk's machinery: the VM-landed packet, compare-and-swap writer, hand-off records and per-row grading. The macro desk has its own writer, so the two record schemas would diverge.

### (iii) Merge (recommended)
- **One desk, one writer, one grading path,** with the scan desk's pipeline and ARM A's evidence.
  - Packet: daily and 4h bars, state-conditioned geometry priors, today-so-far, ML and near-signals, the calendar with consensus.
  - Cadence: ~4 scheduled wakes a day plus events.
  - The 1h and 5m packets are kept only for in-trade management and event context.
- **Why merge rather than replace:** it keeps grading and hand-offs, which are the only way the desk's own record ever becomes evidence. It also lets the same run price crypto, ETFs and futures in one schema.
- **Gate:** real-money release of merged-desk proposals uses the brief's live lane plus the macro rule (net EV > 0). A claim of **edge** waits for d35c-03.

### What evidence would settle the choice
- **RQ-20261203-d35c-03 (registered here; authored as a queue unit in the next PR)**: a WALK-FORWARD TEST OF ARM A's PRIOR.
  - Data: daily bars, the 6 crypto perps plus the ARM A ETF set that has ≥ 5 years of history (SPY QQQ IWM GLD SLV GDX TLT XLU XLV USO EWA SMH), weekly cutoffs DEV 2021-07..2026-09-15.
  - Procedure: at each cutoff, run `desk_macro_analysis --candidates`' geometry prior (stop 1.5 ATR, TP 2.0 ATR, horizon 5 and 10 days; state-conditioned when n ≥ 30, else all-sample; shrink n/(n+30)) on history **before** the cutoff, for long and short. Take every candidate with shrunk E[R] − cost > 0. Score the realised bracket net R on the following bars with the certified engine.
  - Rule: PASS iff mean realised net R ≥ +0.10 R with a weekly-cluster one-sided lower bound > 0 at 0.05/2 (Holm over the 2 horizons), n ≥ 100 non-overlapping, and the controls hold. The controls are the realised − predicted calibration slope > 0 and a random-side baseline that does not clear. Out-of-time confirmation on 2026-09-16..2026-11-25, through holdout_lock.
  - Actions: PASS → the merged desk's packet uses this prior as admissible evidence (Tier-3 proposal). FAIL → ARM A's E[R] figures are rankings only, and the desk needs ML or other conditional evidence before claiming edge.
- **d35c-01 (runner run)** confirms or refutes the local first read on the 1h row (§ 3).
- **d35c-02** says whether 5m triggers can ever carry a trade at a cost-aware geometry.
- **Operational:** the first 10 merged-desk wakes' measured cost and wall time (`get_session().usage`).

## Not verified here
- ARM A and ARM B session costs (neither session exposes a meter). The ARM A cost is an estimate.
- Today's market narrative (crypto −12%, gold +2.6%) is as reported by the arms (S3/S4/S7); I did not re-read it.
- d35c-01 figures are a local DEV-only first read; the runner run is the record.
